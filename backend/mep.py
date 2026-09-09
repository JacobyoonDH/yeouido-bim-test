import hashlib
import json
from pathlib import Path

DATASET='learning-mep-v1'
DIRECTORY=Path(__file__).resolve().parents[1]/'data/mep'

def load_index():
    index=json.loads((DIRECTORY/'mep_index.json').read_text(encoding='utf-8'))
    if hashlib.sha256((DIRECTORY/'mep.ifc').read_bytes()).hexdigest()!=index['sha256']:
        raise ValueError('설비 IFC와 인덱스 버전이 일치하지 않습니다.')
    sources=[r['source_id'] for r in index['records']]
    if len(sources)!=6 or len(set(sources))!=6: raise ValueError('설비 객체 인덱스가 유효하지 않습니다.')
    return index

def seed(c,uid,dump):
    index=load_index()
    # Register IFC and index hashes together: changed properties require a version.
    manifest={'kind':'bim','count':len(index['records']),'counts':index['counts'],'source':index['source'],
              'file_id':'mep-ifc','sha256':index['sha256'],'index_sha256':hashlib.sha256((DIRECTORY/'mep_index.json').read_bytes()).hexdigest(),
              'schema':'IFC4','note':'교육용 배관·공조 외곽 구성 · 실제 건물·내진 평가와 무관','license_note':index['license_note']}
    old=c.execute('SELECT manifest FROM dataset_version WHERE id=?',(DATASET,)).fetchone()
    if old and json.loads(old[0])!=manifest: raise ValueError('설비 자료 변경 시 새 모델 버전이 필요합니다.')
    c.execute('INSERT OR IGNORE INTO dataset_version VALUES(?,?,?,?)',(DATASET,'educational-mep','배관·공조 학습 모델',dump(manifest)))
    building=uid('asset:'+DATASET)
    c.execute('INSERT OR IGNORE INTO asset VALUES(?,?,?,?,?)',(building,'educational-mep','building',None,'가상 설비실'))
    for p in index['records']:
        aid,rid=uid('asset:'+DATASET+':'+p['source_id']),uid('rep:'+DATASET+':'+p['source_id'])
        c.execute('INSERT OR IGNORE INTO asset VALUES(?,?,?,?,?)',(aid,'educational-mep','equipment',building,p['name']))
        c.execute('INSERT OR IGNORE INTO representation VALUES(?,?,?,?,?,?,?,?)',(rid,aid,DATASET,p['source_id'],p['class'],p['name'],p['storey'],dump(p)))

def checked_file(c,file_id):
    index=load_index()
    registered=json.loads(c.execute('SELECT manifest FROM dataset_version WHERE id=?',(DATASET,)).fetchone()[0])
    if registered['sha256']!=index['sha256'] or registered['index_sha256']!=hashlib.sha256((DIRECTORY/'mep_index.json').read_bytes()).hexdigest():
        raise ValueError('등록된 설비 자료 버전과 일치하지 않습니다.')
    if file_id=='mep-ifc': return DIRECTORY/'mep.ifc'
    meta=json.loads((DIRECTORY/'fragment_manifest.json').read_text(encoding='utf-8'))
    target=DIRECTORY/'mep.frag'
    if meta['source_sha256']!=index['sha256'] or meta['fragment_sha256']!=hashlib.sha256(target.read_bytes()).hexdigest():
        raise ValueError('설비 표시 모델 버전이 일치하지 않습니다.')
    return target
