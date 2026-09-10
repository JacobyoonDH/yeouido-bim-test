"""Portable records only. Transactional, append-only restore with semantic validation."""
import hashlib
import json
import math
import sqlite3
from datetime import datetime
from uuid import UUID
from fastapi import Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool
from backend.learning_assessment import LearningRequest, calculate
from backend.inspections import InspectionRequest, template
from backend.response_imports import prepare as prepare_response

FORMAT='yeouido-bim-records-v2'
MAX_BYTES=8*1024*1024
MAX_RECORDS=5000
CORE=('id','representation_id','status','memo','revision','created_at','updated_at')

class ImportRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    client_request_id:UUID
    archive:dict

def require(condition,message):
    if not condition:raise ValueError(message)

def timestamp(value):
    require(isinstance(value,str),'기록 시간이 올바르지 않습니다.')
    parsed=datetime.fromisoformat(value)
    require(parsed.tzinfo is not None,'기록 시간에 시간대가 없습니다.')
    return parsed

def identifier(value):
    require(isinstance(value,str) and str(UUID(value))==value,'기록 ID가 올바르지 않습니다.')

def exact_keys(value,keys):
    require(isinstance(value,dict) and set(value)==set(keys),'백업 필드 구성이 올바르지 않습니다.')

def equivalent(value,expected):
    # libm can differ by a few ulps between Windows and the Linux test server.
    # Money stays an exact decimal string; only numeric probabilities tolerate rounding.
    if type(value) in (int,float) and type(expected) in (int,float):
        return math.isfinite(value) and math.isclose(value,expected,rel_tol=1e-12,abs_tol=1e-12)
    if type(value)!=type(expected):return False
    if isinstance(value,dict):return value.keys()==expected.keys() and all(equivalent(value[k],expected[k]) for k in value)
    if isinstance(value,list):return len(value)==len(expected) and all(equivalent(v,e) for v,e in zip(value,expected))
    return value==expected

def unique(rows):
    require(isinstance(rows,list) and len(rows)<=MAX_RECORDS,'백업 기록 수 제한을 초과했습니다.')
    ids=[]
    for row in rows:identifier(row['id']);ids.append(row['id'])
    require(len(ids)==len(set(ids)),'백업에 중복 기록 ID가 있습니다.')

def export_archive(c,dump,now):
    runs=[json.loads(r[0]) for r in c.execute('SELECT snapshot FROM learning_assessment_run ORDER BY id')]
    inspections=[json.loads(r[0]) for r in c.execute('SELECT snapshot FROM inspection_record ORDER BY id')]
    imports=[json.loads(r[0]) for r in c.execute('SELECT snapshot FROM response_import ORDER BY id')]
    candidates=[]
    datasets={r['dataset_version_id'] for r in runs+inspections}
    datasets.update(r['document']['dataset_version_id'] for r in imports)
    for row in c.execute('SELECT * FROM repair_candidate ORDER BY id'):
        record=dict(row)
        datasets.add(c.execute('SELECT dataset_version_id FROM representation WHERE id=?',(row['representation_id'],)).fetchone()[0])
        result=c.execute('SELECT result_id FROM candidate_basis WHERE candidate_id=?',(row['id'],)).fetchone()
        inspection=c.execute('SELECT inspection_id FROM candidate_inspection_basis WHERE candidate_id=?',(row['id'],)).fetchone()
        record.update(basis_result_id=result[0] if result else None,basis_inspection_id=inspection[0] if inspection else None,
                      events=[dict(e)|{'snapshot':json.loads(e['snapshot'])} for e in c.execute('SELECT * FROM candidate_event WHERE candidate_id=? ORDER BY sequence',(row['id'],))])
        candidates.append(record)
    versions=[]
    for id_ in sorted(datasets):
        row=c.execute('SELECT context_id,manifest FROM dataset_version WHERE id=?',(id_,)).fetchone()
        manifest=json.loads(row['manifest'])
        versions.append({'id':id_,'context_id':row['context_id'],'sha256':manifest['sha256'],'index_sha256':manifest.get('index_sha256')})
    payload={'datasets':versions,'learning_runs':runs,'inspections':inspections,'candidates':candidates,'response_imports':imports}
    for records in [runs,inspections,candidates,imports]:require(len(records)<=MAX_RECORDS,'백업 기록 수 제한을 초과했습니다.')
    require(sum(len(r['events']) for r in candidates)<=MAX_RECORDS,'후보 이력 수 제한을 초과했습니다.')
    return {'format':FORMAT,'exported_at':now(),'payload':payload,'sha256':hashlib.sha256(dump(payload).encode()).hexdigest()}

def restore(c,archive,rep,candidate,dump,fail):
    exact_keys(archive,['format','exported_at','payload','sha256'])
    require(archive['format'] in (FORMAT,'yeouido-bim-records-v1'),'지원하지 않는 백업 형식입니다.')
    timestamp(archive['exported_at'])
    payload=archive['payload']
    exact_keys(payload,['datasets','learning_runs','inspections','candidates']+(['response_imports'] if archive['format']==FORMAT else []))
    require(hashlib.sha256(dump(payload).encode()).hexdigest()==archive['sha256'],'백업 체크섬이 일치하지 않습니다.')
    require(isinstance(payload['datasets'],list) and len(payload['datasets'])<=100,'모델 버전 목록이 올바르지 않습니다.')
    versions=set()
    for version in payload['datasets']:
        exact_keys(version,['id','context_id','sha256','index_sha256'])
        require(version['id'] not in versions,'중복 모델 버전입니다.')
        registered=c.execute('SELECT context_id,manifest FROM dataset_version WHERE id=?',(version['id'],)).fetchone()
        if not registered:fail(409,'backup_model_mismatch','백업이 참조하는 모델이 이 서버에 없습니다.')
        manifest=json.loads(registered['manifest'])
        if registered['context_id']!=version['context_id'] or manifest['sha256']!=version['sha256'] or manifest.get('index_sha256')!=version['index_sha256']:
            fail(409,'backup_model_mismatch','백업과 서버의 모델 버전이 다릅니다.')
        versions.add(version['id'])
    counts={k:{'added':0,'existing':0} for k in ('learning_runs','inspections','candidates','response_imports')}
    # Only hard-coded call-site table/column names reach these helpers.
    def immutable(table,id_,values):
        old=c.execute(f'SELECT * FROM {table} WHERE id=?',(id_,)).fetchone()
        if old:
            if any(old[k]!=v for k,v in values.items()):fail(409,'backup_conflict','같은 ID의 다른 기록이 있습니다. 기존 기록은 덮어쓰지 않습니다.')
            return False
        columns=','.join(values)
        c.execute(f'INSERT INTO {table} ({columns}) VALUES({",".join("?" for _ in values)})',tuple(values.values()))
        return True
    def record(id_):
        r=rep(c,id_)
        require(r['dataset_version_id'] in versions,'참조 객체의 모델 버전 정보가 누락되었습니다.')
        return r
    for key in counts:unique(payload.get(key,[]))
    for imported in payload.get('response_imports',[]):
        timestamp(imported['created_at'])
        require(imported['document']['dataset_version_id'] in versions,'반입 응답의 모델 버전이 누락되었습니다.')
        expected=prepare_response(c,imported['document'])|{'id':imported['id'],'created_at':imported['created_at']}
        require(equivalent(imported,expected),'반입 응답의 원본과 정규화 결과가 일치하지 않습니다.')
        added=immutable('response_import',imported['id'],{'id':imported['id'],'dataset_version_id':imported['document']['dataset_version_id'],
            'document_sha256':imported['document_sha256'],'created_at':imported['created_at'],'snapshot':dump(imported)})
        counts['response_imports']['added' if added else 'existing']+=1
    for run in payload['learning_runs']:
        timestamp(run['created_at'])
        body=LearningRequest.model_validate(run['parameters']|{'client_request_id':run['id']})
        require(run['dataset_version_id'] in versions,'계산 모델 버전 정보가 누락되었습니다.')
        model=json.loads(c.execute('SELECT manifest FROM dataset_version WHERE id=?',(body.dataset_version_id,)).fetchone()[0])
        require(body.model_sha256==model['sha256'],'계산 모델 해시가 일치하지 않습니다.')
        records=[dict(r) for r in c.execute('SELECT id,source_id,label,class FROM representation WHERE dataset_version_id=? ORDER BY source_id',(body.dataset_version_id,))]
        expected=calculate(body,records)|{'id':run['id'],'created_at':run['created_at'],'name':body.name,'dataset_version_id':body.dataset_version_id}
        unique(run['rows'])
        require(len(run['rows'])==len(expected['rows']),'계산 부재 수가 일치하지 않습니다.')
        for expected_row,row in zip(expected['rows'],run['rows']):expected_row['id']=row['id']
        # Same version means the same function. Recompute probabilities and costs.
        require(equivalent(run,expected),'저장된 계산 결과가 가정 조건·함수와 일치하지 않습니다.')
        added=immutable('learning_assessment_run',run['id'],{'id':run['id'],'dataset_version_id':run['dataset_version_id'],'created_at':run['created_at'],'snapshot':dump(run)})
        for row in run['rows']:
            immutable('learning_assessment_result',row['id'],{'id':row['id'],'run_id':run['id'],'representation_id':row['representation_id'],'snapshot':dump(row)})
        counts['learning_runs']['added' if added else 'existing']+=1
    for inspection in payload['inspections']:
        timestamp(inspection['created_at'])
        r=record(inspection['representation_id'])
        body=InspectionRequest.model_validate({k:inspection[k] for k in ('template_version','observed_on','notes','checks')}|{'client_request_id':inspection['id']})
        spec=template(r)
        require(set(body.checks)=={i['key'] for i in spec['items']},'점검 항목이 객체 유형과 일치하지 않습니다.')
        expected=body.model_dump(mode='json',exclude={'client_request_id'})|{'id':inspection['id'],'representation_id':r['id'],'dataset_version_id':r['dataset_version_id'],
            'source_id':r['source_id'],'created_at':inspection['created_at'],'template':spec,'attention_count':sum(v=='attention' for v in body.checks.values()),
            'not_checked_count':sum(v=='not_checked' for v in body.checks.values()),'record_kind':'manual_observation'}
        require(dump(inspection)==dump(expected),'점검 스냅샷이 항목·관찰 결과와 일치하지 않습니다.')
        added=immutable('inspection_record',inspection['id'],{'id':inspection['id'],'representation_id':r['id'],'created_at':inspection['created_at'],'snapshot':dump(inspection)})
        counts['inspections']['added' if added else 'existing']+=1
    event_ids=set()
    for item in payload['candidates']:
        exact_keys(item,[*CORE,'basis_result_id','basis_inspection_id','events'])
        r=record(item['representation_id'])
        require(item['status'] in ('candidate','excluded') and isinstance(item['memo'],str) and len(item['memo'])<=4000,'후보 상태·메모가 올바르지 않습니다.')
        require(type(item['revision']) is int and 1<=item['revision']<=MAX_RECORDS,'후보 수정 버전이 올바르지 않습니다.')
        require(timestamp(item['created_at'])<=timestamp(item['updated_at']),'후보 시간 순서가 올바르지 않습니다.')
        require(not(item['basis_result_id'] and item['basis_inspection_id']),'선정 근거가 중복되었습니다.')
        for basis,table,column in [('basis_result_id','learning_assessment_result','result_id'),('basis_inspection_id','inspection_record','inspection_id')]:
            if item[basis] is None:continue
            identifier(item[basis])
            value=c.execute(f'SELECT representation_id,snapshot FROM {table} WHERE id=?',(item[basis],)).fetchone()
            require(value is not None and value['representation_id']==r['id'],'선정 근거가 없거나 다른 객체의 기록입니다.')
            if basis=='basis_result_id':require(json.loads(value['snapshot'])['status']=='calculated','미평가 결과는 선정 근거가 될 수 없습니다.')
        added=immutable('repair_candidate',item['id'],{k:item[k] for k in CORE})
        for basis,table,column in [('basis_result_id','candidate_basis','result_id'),('basis_inspection_id','candidate_inspection_basis','inspection_id')]:
            old=c.execute(f'SELECT {column} FROM {table} WHERE candidate_id=?',(item['id'],)).fetchone()
            if not added and (old[0] if old else None)!=item[basis]:fail(409,'backup_conflict','기존 후보의 선정 근거와 다릅니다.')
            if added and item[basis] is not None:c.execute(f'INSERT INTO {table} VALUES(?,?)',(item['id'],item[basis]))
        current=candidate(c,item['id'])
        require(isinstance(item['events'],list) and len(item['events'])==item['revision'],'후보 변경 이력이 누락되었습니다.')
        previous_time=timestamp(item['created_at'])
        for sequence,event in enumerate(item['events'],1):
            exact_keys(event,['id','candidate_id','sequence','event_type','snapshot','created_at'])
            identifier(event['id'])
            require(event['id'] not in event_ids,'중복 변경 이력 ID입니다.');event_ids.add(event['id'])
            require(len(event_ids)<=MAX_RECORDS,'후보 이력 수 제한을 초과했습니다.')
            require(event['candidate_id']==item['id'] and type(event['sequence']) is int and event['sequence']==sequence,'변경 이력 순서가 올바르지 않습니다.')
            require(event['event_type']==('created' if sequence==1 else 'updated'),'변경 이력 종류가 올바르지 않습니다.')
            stamp=timestamp(event['created_at']);require(previous_time<=stamp<=timestamp(item['updated_at']),'변경 이력 시간 순서가 올바르지 않습니다.');previous_time=stamp
            snapshot=event['snapshot']
            require(isinstance(snapshot['memo'],str) and len(snapshot['memo'])<=4000 and snapshot['status'] in ('candidate','excluded'),'이력 메모·상태가 올바르지 않습니다.')
            expected=current|{'revision':sequence,'memo':snapshot['memo'],'status':snapshot['status'],'updated_at':event['created_at']}
            normalized={'basis':None,'basis_inspection_id':None,'inspection_basis':None}|snapshot
            require(dump(normalized)==dump(expected),'변경 이력의 객체·근거·버전이 일치하지 않습니다.')
            if sequence==1:require(event['created_at']==item['created_at'],'최초 기록 시간이 다릅니다.')
            if sequence==item['revision']:require(dump(normalized)==dump(current),'최종 이력과 현재 후보가 다릅니다.')
            immutable('candidate_event',event['id'],event|{'snapshot':dump(snapshot)})
        counts['candidates']['added' if added else 'existing']+=1
    return {'counts':counts,'archive_sha256':archive['sha256'],'policy':'add_only_no_overwrite'}

def register_routes(app,db,rep,candidate,replay,receipt,fail,dump,now):
    @app.get('/api/v1/records-backup')
    def export():
        with db() as c:
            c.execute('BEGIN')
            try:archive=export_archive(c,dump,now)
            except ValueError as exc:fail(413,'backup_limit',str(exc))
        content=dump(archive)
        if len(content.encode())>MAX_BYTES:fail(413,'backup_limit','백업 파일이 8 MiB 제한을 초과했습니다.')
        return Response(content,media_type='application/json',headers={'Content-Disposition':'attachment; filename="yeouido-records.json"','Cache-Control':'private, no-store'})

    async def parse(request):
        chunks=[];size=0
        async for chunk in request.stream():
            size+=len(chunk)
            if size>MAX_BYTES+1024:fail(413,'backup_limit','백업 파일이 8 MiB 제한을 초과했습니다.')
            chunks.append(chunk)
        def pairs(items):
            result={}
            for key,value in items:
                require(key not in result,'중복 JSON 키가 있습니다.');result[key]=value
            return result
        def invalid(value):raise ValueError('유한하지 않은 숫자는 허용하지 않습니다.')
        try:return ImportRequest.model_validate(json.loads(b''.join(chunks),object_pairs_hook=pairs,parse_constant=invalid))
        except (ValueError,UnicodeError,RecursionError):fail(422,'invalid_backup','백업 JSON 형식 또는 크기를 확인해 주세요.')

    def process(body,preview):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if not preview:
                previous,key,digest=replay(c,'restore-backup',body)
                if previous:return previous
            try:result=restore(c,body.archive,rep,candidate,dump,fail)
            except (ValueError,KeyError,TypeError,AttributeError,OverflowError,sqlite3.IntegrityError):
                fail(422,'invalid_backup','백업의 값·참조·변경 이력이 유효하지 않습니다. 복원된 기록은 없습니다.')
            result=result|{'preview':preview}
            if preview:c.rollback()
            else:receipt(c,'restore-backup',key,digest,result)
            return result

    @app.post('/api/v1/records-backup/preview')
    async def preview(request:Request):return await run_in_threadpool(process,await parse(request),True)

    @app.post('/api/v1/records-backup/restore')
    async def restore_backup(request:Request):return await run_in_threadpool(process,await parse(request),False)
