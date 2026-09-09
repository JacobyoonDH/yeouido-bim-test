"""Read-only, version-bound published response examples (not a damage solver)."""
import hashlib
import json
import math
from pathlib import Path

PORTAL_DATASET = 'opensees-portal-v1'
PORTAL_DIR = Path(__file__).resolve().parents[1]/'data/portal'


def load_example():
    example = json.loads((PORTAL_DIR/'response.json').read_text(encoding='utf-8'))
    index = json.loads((PORTAL_DIR/'portal_index.json').read_text(encoding='utf-8'))
    digest = hashlib.sha256((PORTAL_DIR/'portal.ifc').read_bytes()).hexdigest()
    if example['dataset_version_id'] != PORTAL_DATASET or example['model_sha256'] != digest or index['sha256'] != digest:
        raise ValueError('예제 응답과 IFC 모델 버전이 일치하지 않습니다.')
    records = {r['source_id']:r for r in index['records']}
    seen = set()
    nodes = set()
    for response in example['responses']:
        if response['node_id'] in nodes:
            raise ValueError('중복 절점 응답입니다.')
        nodes.add(response['node_id'])
        metric_keys = set()
        for m in response['metrics']:
            key = (m['quantity'],m['direction'])
            expected_unit = {('displacement','X'):'in',('displacement','Y'):'in',('rotation','RZ'):'rad'}.get(key)
            if expected_unit != m['unit'] or key in metric_keys or not math.isfinite(m['value']):
                raise ValueError('예제 응답의 단위·방향·값을 확인해 주세요.')
            metric_keys.add(key)
    for mapping in example['mappings']:
        guid = mapping['source_id']
        if guid not in records or guid in seen:
            raise ValueError('잘못되거나 중복된 IFC 객체 대응입니다.')
        seen.add(guid)
        props = records[guid]['psets']['Learning_AnalysisMapping']
        if (props['AnalysisElement'] != mapping['analysis_element_id'] or
            [props['StartNode'],props['EndNode']] != mapping['node_ids'] or
            mapping['response_node_id'] not in mapping['node_ids'] or mapping['response_node_id'] not in nodes):
            raise ValueError('IFC 객체와 해석 요소의 연결 절점이 다릅니다.')
    if example['statistic'] != 'final_state':
        raise ValueError('이 예제는 종료 시점 응답만 지원합니다.')
    return example


def summary(example):
    return {k:v for k,v in example.items() if k not in ('responses','mappings')} | {
        'mapped_object_count':len(example['mappings']), 'total_object_count':3, 'damage_ready':False}


def object_response(example, guid):
    mapping = next((m for m in example['mappings'] if m['source_id']==guid),None)
    if mapping is None:
        return {'status':'missing','scenario':summary(example),'message':'이 객체에 연결된 공개 응답이 없습니다. 미평가는 0이 아닙니다.','metrics':[]}
    node = next(r for r in example['responses'] if r['node_id']==mapping['response_node_id'])
    metrics = [m | {'display_value':m['value']*25.4 if m['unit']=='in' else m['value'],
                     'display_unit':'mm' if m['unit']=='in' else 'rad'} for m in node['metrics']]
    return {'status':'available','scenario':summary(example),'mapping':mapping,'metrics':metrics}
