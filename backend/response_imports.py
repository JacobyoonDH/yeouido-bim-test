"""Read-only response linkage. Validation is structural, never engineering approval."""
import hashlib
import json
import math
from typing import Literal
from uuid import UUID,uuid4
from fastapi import Request
from fastapi.responses import Response
from pydantic import BaseModel,ConfigDict,Field,ValidationError,model_validator
from starlette.concurrency import run_in_threadpool

FORMAT='bim-object-response-v1'
LIMIT=2*1024*1024
UNITS={
 'displacement':({'mm':1.,'m':1000.,'in':25.4},'mm',{'X','Y','Z'}),
 'rotation':({'rad':1.},'rad',{'RX','RY','RZ'}),
 'story_drift_ratio':({'%':1.,'ratio':100.},'%',{'X','Y'}),
 'floor_acceleration':({'m/s2':1.,'g':9.80665},'m/s²',{'X','Y','Z'}),
}
NOTICE='모델・객체・형식・단위의 일치만 확인했습니다. 해석 모델·응답·객체 대응의 공학적 타당성은 검증하지 않았으며 손상·안전 판정에 사용하지 않습니다.'

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')

class ResponseRow(Strict):
    source_id:str=Field(min_length=1,max_length=100)
    quantity:Literal['displacement','rotation','story_drift_ratio','floor_acceleration']
    statistic:Literal['absolute_peak','final_state']
    direction:str=Field(max_length=3)
    location:str=Field(min_length=1,max_length=200)
    value:float=Field(ge=-1e9,le=1e9,allow_inf_nan=False,strict=True)
    unit:str=Field(min_length=1,max_length=10)

    @model_validator(mode='after')
    def units(self):
        factors,_,directions=UNITS[self.quantity]
        if self.unit not in factors or self.direction not in directions:raise ValueError('응답 종류와 단위·방향이 일치하지 않습니다.')
        if self.statistic=='absolute_peak' and self.value<0:raise ValueError('절댓값 최대 응답은 음수일 수 없습니다.')
        if not self.location.strip():raise ValueError('응답 위치가 필요합니다.')
        return self

class ResponseDocument(Strict):
    format:Literal['bim-object-response-v1']
    dataset_version_id:str=Field(min_length=1,max_length=100)
    model_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    name:str=Field(min_length=1,max_length=100)
    source_kind:Literal['educational_assumption','user_provided_analysis']
    source_note:str=Field(min_length=1,max_length=1000)
    coordinate_system:str=Field(min_length=1,max_length=500)
    mapping_note:str=Field(min_length=1,max_length=1000)
    rows:list[ResponseRow]=Field(min_length=1,max_length=5000)

    @model_validator(mode='after')
    def metadata(self):
        if any(not v.strip() for v in [self.name,self.source_note,self.coordinate_system,self.mapping_note]):raise ValueError('이름·출처·좌표계·대응 근거를 입력해 주세요.')
        return self

class ImportRequest(Strict):
    client_request_id:UUID
    document:ResponseDocument

def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

def prepare(c,document):
    model=ResponseDocument.model_validate(document)
    row=c.execute('SELECT manifest FROM dataset_version WHERE id=?',(model.dataset_version_id,)).fetchone()
    if not row:raise ValueError('대응 모델 버전이 없습니다.')
    manifest=json.loads(row[0])
    if manifest['kind']!='bim':raise ValueError('이번 반입 형식은 BIM 객체에만 적용합니다.')
    if model.model_sha256!=manifest['sha256']:raise ValueError('모델 해시가 등록된 버전과 다릅니다.')
    records={r['source_id']:dict(r) for r in c.execute('SELECT id,source_id,label FROM representation WHERE dataset_version_id=?',(model.dataset_version_id,))}
    keys=set();matched=set();result=[]
    for i,value in enumerate(model.rows,1):
        if value.source_id not in records:raise ValueError(f'{i}행의 객체 ID가 선택한 모델에 없습니다.')
        key=(value.source_id,value.quantity,value.statistic,value.direction,value.location)
        if key in keys:raise ValueError(f'{i}행에 같은 응답이 중복되었습니다.')
        keys.add(key);matched.add(value.source_id)
        factors,unit,_=UNITS[value.quantity]
        display=value.value*factors[value.unit]
        if not math.isfinite(display):raise ValueError('변환한 응답이 유효하지 않습니다.')
        record=records[value.source_id]
        result.append(value.model_dump()|{'representation_id':record['id'],'label':record['label'],'display_value':display,'display_unit':unit})
    original=model.model_dump(mode='json')
    return {'document':original,'document_sha256':hashlib.sha256(canonical(original).encode()).hexdigest(),
            'rows':result,'validation':{'level':'schema_and_identity_only','assessment_ready':False,
            'matched_objects':len(matched),'total_objects':len(records),'note':NOTICE}}

def register_routes(app,db,rep,replay,receipt,fail,dump,now):
    @app.get('/api/v1/response-import-template')
    def template(dataset_version_id:str):
        with db() as c:
            row=c.execute('SELECT manifest FROM dataset_version WHERE id=?',(dataset_version_id,)).fetchone()
            if not row:fail(404,'resource_not_found','모델 버전이 없습니다.')
            manifest=json.loads(row[0])
            if manifest['kind']!='bim':fail(422,'invalid_model','BIM 모델을 선택해 주세요.')
            records=c.execute('SELECT source_id,label FROM representation WHERE dataset_version_id=? ORDER BY source_id',(dataset_version_id,)).fetchall()
        document={'format':FORMAT,'dataset_version_id':dataset_version_id,'model_sha256':manifest['sha256'],
                  'name':'직접 입력할 응답 이름','source_kind':'educational_assumption','source_note':'출처·해석 프로그램·조건 또는 가정 내용을 기입',
                  'coordinate_system':'응답의 좌표계와 방향 정의를 기입','mapping_note':'해석 위치와 IFC 객체를 연결한 근거를 기입',
                  'rows':[{'source_id':r['source_id'],'quantity':'displacement','statistic':'absolute_peak','direction':'X','location':r['label']+' · 응답 위치 기입','value':None,'unit':'mm'} for r in records]}
        return Response(dump(document),media_type='application/json',headers={'Content-Disposition':'attachment; filename="response-template.json"','Cache-Control':'private, no-store'})

    async def parse(request):
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>LIMIT:fail(413,'response_limit','반입 요청은 2 MiB 이하여야 합니다.')
        def pairs(items):
            result={}
            for key,value in items:
                if key in result:raise ValueError('중복 JSON 키가 있습니다.')
                result[key]=value
            return result
        def invalid(value):raise ValueError('유한한 숫자만 허용합니다.')
        try:return ImportRequest.model_validate(json.loads(raw,object_pairs_hook=pairs,parse_constant=invalid))
        except ValidationError as exc:
            errors=exc.errors(include_input=False,include_url=False)
            message=' / '.join('.'.join(map(str,e['loc']))+': '+e['msg'] for e in errors[:3])
            fail(422,'invalid_response',message)
        except (ValueError,UnicodeError,RecursionError):fail(422,'invalid_response','JSON 형식·중복 키·숫자를 확인해 주세요.')

    def process(body,preview):
        with db() as c:
            c.execute('BEGIN IMMEDIATE' if not preview else 'BEGIN')
            if not preview:
                previous,key,digest=replay(c,'response-import',body)
                if previous:return previous
            try:result=prepare(c,body.document)
            except ValueError as exc:fail(422,'invalid_response',str(exc))
            if preview:return result|{'preview':True}
            existing=c.execute('SELECT snapshot FROM response_import WHERE document_sha256=?',(result['document_sha256'],)).fetchone()
            if existing:result=json.loads(existing[0])
            else:
                result.update(id=str(uuid4()),created_at=now())
                c.execute('INSERT INTO response_import VALUES(?,?,?,?,?)',(result['id'],body.document.dataset_version_id,result['document_sha256'],result['created_at'],dump(result)))
            receipt(c,'response-import',key,digest,result)
            return result

    @app.post('/api/v1/response-imports/preview')
    async def preview(request:Request):return await run_in_threadpool(process,await parse(request),True)

    @app.post('/api/v1/response-imports',status_code=201)
    async def create(request:Request):return await run_in_threadpool(process,await parse(request),False)

    @app.get('/api/v1/response-imports')
    def list_imports(dataset_version_id:str):
        with db() as c:
            rows=c.execute('SELECT snapshot FROM response_import WHERE dataset_version_id=? ORDER BY created_at DESC LIMIT 30',(dataset_version_id,)).fetchall()
            result=[]
            for row in rows:
                r=json.loads(row[0]);d=r['document']
                result.append({'id':r['id'],'created_at':r['created_at'],'name':d['name'],'source_kind':d['source_kind'],'validation':r['validation']})
            return {'items':result}

    @app.get('/api/v1/response-imports/{id_}/objects/{representation_id}')
    def object_response(id_:str,representation_id:str):
        with db() as c:
            record=rep(c,representation_id)
            row=c.execute('SELECT snapshot FROM response_import WHERE id=?',(id_,)).fetchone()
            if not row:fail(404,'resource_not_found','반입 응답이 없습니다.')
            result=json.loads(row[0])
            if result['document']['dataset_version_id']!=record['dataset_version_id']:fail(409,'model_mismatch','다른 모델에 반입한 응답입니다.')
            metrics=[r for r in result['rows'] if r['representation_id']==representation_id]
            return {'id':id_,'document':{k:v for k,v in result['document'].items() if k!='rows'},'validation':result['validation'],
                    'status':'available' if metrics else 'missing','rows':metrics}
