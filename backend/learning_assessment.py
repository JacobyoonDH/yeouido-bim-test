"""Educational assumed-response loss calculation; no calibrated vulnerability model."""
import csv
import io
import json
import math
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID, uuid4
from typing import Literal
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from backend.analysis_examples import PORTAL_DATASET

VERSION = 'learning-assumptions-v1'
NOTICE = '교육용 가정 계산: 응답·손상함수·단가는 검증되지 않은 학습용 값입니다. 실제 피해·안전등급·견적이 아닙니다.'
STATES = ['DS0 · 무손상 가정', 'DS1 · 국부 보수 가정', 'DS2 · 대규모 보수 가정', 'DS3 · 부재 교체 가정']
PROFILES = {
    'IfcColumn': {'median_drift_percent':[0.3,0.8,1.5], 'beta':0.5, 'state_costs_krw':['0','100000','500000','2000000'], 'replacement_krw':'2000000'},
    'IfcBeam': {'median_drift_percent':[0.4,1.0,2.0], 'beta':0.5, 'state_costs_krw':['0','80000','400000','1500000'], 'replacement_krw':'1500000'},
}


class LearningRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    client_request_id: UUID
    dataset_version_id: Literal['opensees-portal-v1']
    model_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    assumptions_version: Literal['learning-assumptions-v1']
    input_kind: Literal['educational_assumption']
    name: str = Field(default='학습 시나리오', min_length=1, max_length=100)
    assumed_peak_drift_percent: float = Field(ge=0, le=10, allow_inf_nan=False)
    cost_multiplier: Decimal = Field(gt=0, le=10, max_digits=6, decimal_places=3)
    included_source_ids: list[str] = Field(min_length=1, max_length=3)


def state_probabilities(drift, medians, beta):
    if not math.isfinite(drift) or drift < 0 or beta <= 0 or len(medians)!=3 or not 0 < medians[0] < medians[1] < medians[2]:
        raise ValueError('손상함수의 입력 또는 순서를 확인해 주세요.')
    exceed = [0.0]*3 if drift==0 else [0.5*math.erfc(-math.log(drift/m)/(beta*math.sqrt(2))) for m in medians]
    # Common beta and increasing medians guarantee ordered exceedance curves.
    return [1-exceed[0],exceed[0]-exceed[1],exceed[1]-exceed[2],exceed[2]]


def money(value):
    return str(value.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def calculate(body, records):
    included=set(body.included_source_ids)
    if len(included)!=len(body.included_source_ids) or not included.issubset({r['source_id'] for r in records}):
        raise ValueError('평가 객체가 중복되거나 모델에 존재하지 않습니다.')
    rows=[]
    for record in records:
        base={'representation_id':record['id'],'source_id':record['source_id'],'label':record['label'],'class':record['class'], 'quantity':1,'quantity_unit':'객체 1개'}
        if record['source_id'] not in included:
            rows.append(base|{'status':'excluded','reason':'선택한 평가 범위에서 제외','probabilities':None,'expected_cost_krw':None,'replacement_krw':None,'loss_ratio':None})
            continue
        profile=PROFILES.get(record['class'])
        if not profile: raise ValueError('이 객체 유형에는 학습용 함수가 없습니다.')
        probs=state_probabilities(body.assumed_peak_drift_percent,profile['median_drift_percent'],profile['beta'])
        costs=[Decimal(x)*body.cost_multiplier for x in profile['state_costs_krw']]
        expected=Decimal(money(sum((Decimal(str(p))*cost for p,cost in zip(probs,costs)),Decimal(0))))
        replacement=Decimal(money(Decimal(profile['replacement_krw'])*body.cost_multiplier))
        rows.append(base|{'status':'calculated','probabilities':probs,'probability_ds2_or_more':probs[2]+probs[3],
                         'state_costs_krw':[money(c) for c in costs], 'profile':profile,
                         'expected_cost_krw':money(expected),'replacement_krw':money(replacement),'loss_ratio':float(expected/replacement)})
    calculated=[r for r in rows if r['status']=='calculated']
    total=sum((Decimal(r['expected_cost_krw']) for r in calculated),Decimal(0))
    replacement=sum((Decimal(r['replacement_krw']) for r in calculated),Decimal(0))
    return {'notice':NOTICE,'input_kind':'educational_assumption','assumptions_version':VERSION,
            'parameters':body.model_dump(mode='json',exclude={'client_request_id'}),'states':STATES,'rows':rows,
            'summary':{'included_count':len(calculated),'total_count':len(rows),'expected_cost_krw':money(total),
                       'replacement_krw':money(replacement),'loss_ratio':float(total/replacement),
                       'scope_label':'선택한 학습용 부재 범위','currency':'KRW','price_basis':'학습용 임의 금액 · 시장 단가 기준 없음',
                       'cost_scope':'direct_repair_replacement','rounding':'객체별 원 단위 반올림 후 합계'}}


def register_learning_routes(app, db, rep, replay, receipt, fail, dump, now, example_checked):
    @app.get('/api/v1/learning-assessment-config')
    def config():
        example=example_checked()
        return {'dataset_version_id':PORTAL_DATASET,'model_sha256':example['model_sha256'],'assumptions_version':VERSION,
                'notice':NOTICE,'profiles':PROFILES,'states':STATES,
                'formula':'P(DS≥k)=Φ(ln(가정 변위비/중앙값k)/β); E[C]=Σ P(DS=k)×상태별 비용',
                'method_reference':'https://www.fema.gov/sites/default/files/documents/fema_p-58-1-se_volume1_methodology.pdf',
                'reference_note':'확률·손실 계산 개념 참고용. 본 임의 함수·단가는 FEMA 자료에서 가져온 값이 아닙니다.'}

    @app.post('/api/v1/learning-assessment-runs',status_code=201)
    def create_run(body: LearningRequest):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            previous,key,digest=replay(c,'learning-assessment',body)
            if previous: return previous
            if body.model_sha256!=example_checked()['model_sha256']:
                fail(409,'model_mismatch','모델 버전이 달라졌습니다. 새로고침해 주세요.')
            records=[dict(r) for r in c.execute('SELECT id,source_id,label,class FROM representation WHERE dataset_version_id=? ORDER BY source_id',(PORTAL_DATASET,))]
            try: result=calculate(body,records)
            except ValueError as exc: fail(422,'invalid_scope',str(exc))
            run_id=str(uuid4())
            result.update({'id':run_id,'created_at':now(),'name':body.name,'dataset_version_id':PORTAL_DATASET})
            for row in result['rows']: row['id']=str(uuid4())
            c.execute('INSERT INTO learning_assessment_run VALUES(?,?,?,?)',(run_id,PORTAL_DATASET,result['created_at'],dump(result)))
            for row in result['rows']:
                c.execute('INSERT INTO learning_assessment_result VALUES(?,?,?,?)',(row['id'],run_id,row['representation_id'],dump(row)))
            receipt(c,'learning-assessment',key,digest,result)
            return result

    def get_run(c,id_):
        row=c.execute('SELECT snapshot FROM learning_assessment_run WHERE id=?',(id_,)).fetchone()
        if not row: fail(404,'resource_not_found','저장된 가정 계산이 없습니다.')
        return json.loads(row[0])

    @app.get('/api/v1/learning-assessment-runs')
    def list_runs():
        with db() as c:
            rows=c.execute('SELECT id FROM learning_assessment_run ORDER BY created_at DESC LIMIT 30').fetchall()
            return {'items':[{k:v for k,v in get_run(c,r[0]).items() if k in ('id','name','created_at','summary','parameters')} for r in rows]}

    @app.get('/api/v1/learning-assessment-runs/{id_}')
    def read_run(id_:str):
        with db() as c: return get_run(c,id_)

    @app.get('/api/v1/learning-assessment-runs/{id_}/export.csv')
    def export(id_:str):
        with db() as c: result=get_run(c,id_)
        buffer=io.StringIO(newline='')
        writer=csv.writer(buffer)
        writer.writerow(['data_basis','scenario','run_id','model_sha256','assumed_drift_percent','cost_multiplier','object','GlobalId','status','P_DS0','P_DS1','P_DS2','P_DS3','expected_cost_KRW','replacement_KRW','component_loss_ratio','price_basis','assumptions_version','median_drift_percent_DS1_DS2_DS3','beta','state_costs_KRW_DS0_DS1_DS2_DS3','included_count','scope_expected_cost_KRW','scope_replacement_KRW','scope_loss_ratio','rounding','notice'])
        def safe(value):
            s=str(value)
            return "'"+s if s.lstrip().startswith(('=','+','-','@')) else s
        for row in result['rows']:
            p=result['parameters']
            summary=result['summary']
            profile=row.get('profile',{})
            writer.writerow(['EDUCATIONAL_ASSUMPTION',safe(result['name']),id_,p['model_sha256'],p['assumed_peak_drift_percent'],p['cost_multiplier'],safe(row['label']),row['source_id'],row['status'],*(row['probabilities'] or ['']*4),row['expected_cost_krw'],row['replacement_krw'],row['loss_ratio'],summary['price_basis'],result['assumptions_version'],json.dumps(profile.get('median_drift_percent',[])),profile.get('beta',''),json.dumps(row.get('state_costs_krw',[])),summary['included_count'],summary['expected_cost_krw'],summary['replacement_krw'],summary['loss_ratio'],summary['rounding'],result['notice']])
        return Response('\ufeff'+buffer.getvalue(),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="learning-{UUID(id_)}.csv"'})
