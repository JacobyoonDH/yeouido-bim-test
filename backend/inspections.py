import json
from datetime import date
from uuid import UUID,uuid4
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field

TEMPLATE_VERSION='inspection-learning-v1'
CHECKLISTS={
 'IfcPipeSegment':[('surface','외관·부식'),('leak','누수 흔적'),('support','지지·고정 상태')],
 'IfcDuctSegment':[('surface','변형·외관'),('joint','이음부 상태'),('support','지지·고정 상태')],
 'IfcValve':[('surface','외관·부식'),('leak','누수 흔적'),('operation','조작 상태')],
 'IfcUnitaryEquipment':[('surface','외함 상태'),('anchor','고정·앵커 상태'),('noise','소음·진동 관찰')],
}
DEFAULT=[('surface','외관 상태'),('connection','접합·주변 상태'),('followup','추가 확인 필요 여부')]

class InspectionRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    client_request_id:UUID
    template_version:Literal['inspection-learning-v1']
    observed_on:date
    notes:str=Field(default='',max_length=4000)
    checks:dict[str,Literal['not_checked','no_issue','attention']]

def template(record):
    return {'version':TEMPLATE_VERSION,'items':[{'key':key,'label':label} for key,label in CHECKLISTS.get(record['class'],DEFAULT)],
            'notice':'학습용 관찰 기록 항목입니다. 법정 점검표·안전등급·내진 성능 판정이 아닙니다.'}

def register_routes(app,db,rep,replay,receipt,fail,dump,now):
    @app.get('/api/v1/representations/{id_}/inspections')
    def list_records(id_:str):
        with db() as c:
            record=rep(c,id_)
            rows=c.execute('SELECT snapshot FROM inspection_record WHERE representation_id=? ORDER BY created_at DESC,id DESC',(id_,)).fetchall()
            return {'template':template(record),'items':[json.loads(r[0]) for r in rows]}

    @app.post('/api/v1/representations/{id_}/inspections',status_code=201)
    def add_record(id_:str,body:InspectionRequest):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            record=rep(c,id_)
            op='inspection:'+id_
            previous,key,digest=replay(c,op,body)
            if previous:return previous
            spec=template(record)
            if set(body.checks)!={i['key'] for i in spec['items']}:fail(422,'invalid_checklist','점검 항목이 객체의 점검표와 일치하지 않습니다.')
            result=body.model_dump(mode='json',exclude={'client_request_id'})|{'id':str(uuid4()),'representation_id':id_,
                'dataset_version_id':record['dataset_version_id'],'source_id':record['source_id'],'created_at':now(),
                'template':spec,'attention_count':sum(v=='attention' for v in body.checks.values()),
                'not_checked_count':sum(v=='not_checked' for v in body.checks.values()),'record_kind':'manual_observation'}
            c.execute('INSERT INTO inspection_record VALUES(?,?,?,?)',(result['id'],id_,result['created_at'],dump(result)))
            receipt(c,op,key,digest,result)
            return result
