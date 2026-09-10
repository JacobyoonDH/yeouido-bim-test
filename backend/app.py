from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL
import hashlib
import base64
import binascii
import json
import os
import secrets
import sqlite3
import tempfile
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from backend.analysis_examples import PORTAL_DATASET, PORTAL_DIR, load_example, summary, object_response
from backend.learning_assessment import register_learning_routes
from backend import mep
from backend.inspections import register_routes as register_inspections
from backend.backups import register_routes as register_backups
from backend.response_imports import register_routes as register_response_imports

ROOT = Path(__file__).resolve().parents[1]
GIS_FILE = ROOT / "data/derived/yeouido_display_20260809.geojson"
IFC_FILE = ROOT / "data/samples/school_str.ifc"
IFC_INDEX = ROOT / "data/samples/school_index.json"
GIS_DATASET = "yeouido-20260809"
BIM_DATASET = "school-structure-v1"


def now():
    return datetime.now(timezone.utc).isoformat()


def uid(value):
    return str(uuid5(NAMESPACE_URL, "yeouido-bim-lab:" + value))


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fail(status, code, message):
    raise HTTPException(status, detail={"code": code, "message": message})


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO schema_version VALUES(1);
CREATE TABLE IF NOT EXISTS dataset_version(id TEXT PRIMARY KEY, context_id TEXT NOT NULL, name TEXT NOT NULL, manifest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS asset(id TEXT PRIMARY KEY, context_id TEXT NOT NULL, kind TEXT NOT NULL, building_asset_id TEXT REFERENCES asset(id), label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS representation(id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES asset(id), dataset_version_id TEXT NOT NULL REFERENCES dataset_version(id), source_id TEXT NOT NULL, class TEXT NOT NULL, label TEXT NOT NULL, address TEXT NOT NULL, properties TEXT NOT NULL, UNIQUE(dataset_version_id, source_id));
CREATE TABLE IF NOT EXISTS repair_candidate(id TEXT PRIMARY KEY, representation_id TEXT NOT NULL REFERENCES representation(id), status TEXT NOT NULL CHECK(status IN ('candidate','excluded')), memo TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1), created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candidate_event(id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL REFERENCES repair_candidate(id), sequence INTEGER NOT NULL, event_type TEXT NOT NULL, snapshot TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(candidate_id,sequence));
CREATE TABLE IF NOT EXISTS request_record(operation TEXT NOT NULL, client_request_id TEXT NOT NULL, payload_hash TEXT NOT NULL, response_snapshot TEXT NOT NULL, PRIMARY KEY(operation,client_request_id));
CREATE TABLE IF NOT EXISTS analysis_example_version(id TEXT PRIMARY KEY, dataset_version_id TEXT NOT NULL REFERENCES dataset_version(id), content_sha256 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS learning_assessment_run(id TEXT PRIMARY KEY, dataset_version_id TEXT NOT NULL REFERENCES dataset_version(id), created_at TEXT NOT NULL, snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS learning_assessment_result(id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES learning_assessment_run(id), representation_id TEXT NOT NULL REFERENCES representation(id), snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candidate_basis(candidate_id TEXT PRIMARY KEY REFERENCES repair_candidate(id), result_id TEXT NOT NULL REFERENCES learning_assessment_result(id));
CREATE TABLE IF NOT EXISTS inspection_record(id TEXT PRIMARY KEY, representation_id TEXT NOT NULL REFERENCES representation(id), created_at TEXT NOT NULL, snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candidate_inspection_basis(candidate_id TEXT PRIMARY KEY REFERENCES repair_candidate(id), inspection_id TEXT NOT NULL REFERENCES inspection_record(id));
CREATE INDEX IF NOT EXISTS idx_inspection_rep ON inspection_record(representation_id,created_at);
CREATE TABLE IF NOT EXISTS response_import(id TEXT PRIMARY KEY, dataset_version_id TEXT NOT NULL REFERENCES dataset_version(id), document_sha256 TEXT NOT NULL, created_at TEXT NOT NULL, snapshot TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_response_import_hash ON response_import(document_sha256);
CREATE INDEX IF NOT EXISTS idx_candidate_rep ON repair_candidate(representation_id,status);
"""


def create_app(db_path=None):
    mode = os.environ.get("BIM_DEPLOYMENT_MODE", "local")
    if mode not in ("local", "test"):
        raise RuntimeError("BIM_DEPLOYMENT_MODE must be local or test")
    shared = mode == "test"
    password = os.environ.get("BIM_TEST_PASSWORD", "")
    if shared and len(password) < 16:
        raise RuntimeError("Test deployment requires BIM_TEST_PASSWORD of at least 16 characters")
    default_db = Path(tempfile.gettempdir()) / "bim-test.sqlite3" if shared else ROOT / "data/runtime/bim.sqlite3"
    db_path = Path(db_path or os.environ.get("BIM_DB_PATH", default_db))
    if shared and db_path.resolve() == (ROOT / "data/runtime/bim.sqlite3").resolve():
        raise RuntimeError("Test deployment must not use the local database")

    @contextmanager
    def db():
        conn = sqlite3.connect(db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def seed():
        db_path.parent.mkdir(parents=True, exist_ok=True)
        gis = json.loads(GIS_FILE.read_text(encoding="utf-8"))
        index = json.loads(IFC_INDEX.read_text(encoding="utf-8")) if IFC_INDEX.exists() else None
        with db() as c:
            c.executescript(SCHEMA)
            datasets = [(GIS_DATASET, "real-yeouido", "여의도 건축물 GIS", {
                "kind":"gis", "count":len(gis["features"]), "positive_height_count":196,
                "source":"VWorld · AL_D010", "source_date":"2026-08-06",
                "file_id":"yeouido-geojson", "sha256":hashlib.sha256(GIS_FILE.read_bytes()).hexdigest(),
                "note":"원천 법정동명으로 추출 · 지형고 미확보", "schema":"GeoJSON"})]
            if index:
                datasets.append((BIM_DATASET,"educational-school","교육용 학교 구조 IFC",{
                    "kind":"bim", "count":len(index["records"]),"counts":index["counts"],
                    "source":"That Open 공식 튜토리얼", "source_url":index["source_url"],
                    "file_id":"school-ifc", "sha256":index["sha256"],"schema":index["schema"],
                    "note":"여의도 실제 건물과 무관 · 배관/공조·해석 응답 없음",
                    "license_note":index["license_note"]}))
            for id_, context, name, manifest in datasets:
                old = c.execute("SELECT manifest FROM dataset_version WHERE id=?",(id_,)).fetchone()
                if old and json.loads(old[0])["sha256"] != manifest["sha256"]:
                    raise RuntimeError(f"Source changed for {id_}; register a new version")
                c.execute("INSERT OR IGNORE INTO dataset_version VALUES(?,?,?,?)",(id_,context,name,dump(manifest)))
            for feature in gis["features"]:
                p = feature["properties"]
                source = str(p["A1"])
                aid, rid = uid("asset:gis:"+source), uid("rep:"+GIS_DATASET+":"+source)
                address = f"{p.get('A4') or ''} {p.get('A5') or ''}".strip()
                label = str(p.get("A24") or ("여의도동 " + str(p.get("A5") or source)))
                c.execute("INSERT OR IGNORE INTO asset VALUES(?,?,?,?,?)",(aid,"real-yeouido","building",None,label))
                c.execute("INSERT OR IGNORE INTO representation VALUES(?,?,?,?,?,?,?,?)",(rid,aid,GIS_DATASET,source,"GISBuilding",label,address,dump(p)))
            if index:
                building = uid("asset:"+BIM_DATASET)
                c.execute("INSERT OR IGNORE INTO asset VALUES(?,?,?,?,?)",(building,"educational-school","building",None,"교육용 학교"))
                for p in index["records"]:
                    source = p["source_id"]
                    aid, rid = uid("asset:bim:"+source),uid("rep:"+BIM_DATASET+":"+source)
                    c.execute("INSERT OR IGNORE INTO asset VALUES(?,?,?,?,?)",(aid,"educational-school","element",building,p["name"]))
                    c.execute("INSERT OR IGNORE INTO representation VALUES(?,?,?,?,?,?,?,?)",(rid,aid,BIM_DATASET,source,p["class"],p["name"],p.get("storey") or "층 미확인",dump(p)))
            portal = json.loads((PORTAL_DIR/'portal_index.json').read_text(encoding='utf-8'))
            example = load_example()
            manifest = {'kind':'bim','count':3,'counts':portal['counts'],'source':'OpenSees 공식 예제 기반 학습용 IFC',
                        'source_url':portal['source_url'],'file_id':'portal-ifc','sha256':portal['sha256'],
                        'schema':'IFC4','note':'공식 예제 축선 재구성 · 여의도/학교와 무관 · 종료 시점 절점 응답만 연결',
                        'license_note':portal['license_note']}
            old = c.execute('SELECT manifest FROM dataset_version WHERE id=?',(PORTAL_DATASET,)).fetchone()
            if old and json.loads(old[0])['sha256'] != manifest['sha256']:
                raise RuntimeError('Portal source changed; register a new version')
            c.execute('INSERT OR IGNORE INTO dataset_version VALUES(?,?,?,?)',(PORTAL_DATASET,'educational-portal','지진 예제 골조',dump(manifest)))
            response_hash = hashlib.sha256(dump(example).encode()).hexdigest()
            existing = c.execute('SELECT content_sha256 FROM analysis_example_version WHERE id=?',(example['id'],)).fetchone()
            if existing and existing[0] != response_hash:
                raise RuntimeError('Published response changed; register a new scenario version')
            c.execute('INSERT OR IGNORE INTO analysis_example_version VALUES(?,?,?)',(example['id'],PORTAL_DATASET,response_hash))
            building = uid('asset:'+PORTAL_DATASET)
            c.execute('INSERT OR IGNORE INTO asset VALUES(?,?,?,?,?)',(building,'educational-portal','building',None,'지진 예제 골조'))
            for p in portal['records']:
                aid,rid = uid('asset:'+PORTAL_DATASET+':'+p['source_id']),uid('rep:'+PORTAL_DATASET+':'+p['source_id'])
                c.execute('INSERT OR IGNORE INTO asset VALUES(?,?,?,?,?)',(aid,'educational-portal','element',building,p['name']))
                c.execute('INSERT OR IGNORE INTO representation VALUES(?,?,?,?,?,?,?,?)',(rid,aid,PORTAL_DATASET,p['source_id'],p['class'],p['name'],p['storey'],dump(p)))
            mep.seed(c,uid,dump)
            c.execute("PRAGMA optimize")

    @asynccontextmanager
    async def lifespan(app):
        seed()
        yield

    app = FastAPI(title="여의도 BIM 연구실", version="0.6.0", lifespan=lifespan)

    @app.middleware("http")
    async def test_access(request: Request, call_next):
        if shared:
            if request.url.path != "/api/v1/health":
                try:
                    scheme, encoded = request.headers.get("authorization", "").split(" ", 1)
                    credentials = base64.b64decode(encoded, validate=True).decode("utf-8")
                    username, supplied = credentials.split(":", 1)
                    valid = (scheme.lower() == "basic" and
                             secrets.compare_digest(username.encode(), b"tester") and
                             secrets.compare_digest(supplied.encode(), password.encode()))
                except (ValueError, UnicodeError, binascii.Error):
                    valid = False
                if not valid:
                    return JSONResponse({"error":{"code":"authentication_required","message":"공유용 계정으로 접속해 주세요."}}, status_code=401,
                                        headers={"WWW-Authenticate":'Basic realm="BIM Test", charset="UTF-8"',"Cache-Control":"no-store"})
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                origin = request.headers.get("origin")
                if origin and urlsplit(origin).netloc != request.headers.get("host"):
                    return JSONResponse({"error":{"code":"origin_rejected","message":"다른 사이트의 저장 요청은 허용하지 않습니다."}}, status_code=403)
        response = await call_next(request)
        if shared:
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "same-origin"
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        detail = exc.detail if isinstance(exc.detail,dict) else {"code":"http_error","message":str(exc.detail)}
        return JSONResponse({"error":detail},status_code=exc.status_code)

    @app.get("/api/v1/health")
    def health():
        return {"status":"ok","application":"yeouido-bim-lab","version":"0.6.0","assessment_ready":False,"learning_assessment_ready":True}

    @app.get("/api/v1/config")
    def config():
        return {"deployment_mode":mode,"shared_records":shared,"ephemeral_storage":shared}

    @app.get("/api/v1/datasets")
    def datasets():
        with db() as c:
            return {"items":[dict(r)|{"manifest":json.loads(r["manifest"])} for r in c.execute("SELECT * FROM dataset_version ORDER BY id")]}

    def rep(c, id_):
        r = c.execute("SELECT r.*,a.context_id FROM representation r JOIN asset a ON r.asset_id=a.id WHERE r.id=?",(id_,)).fetchone()
        if not r: fail(404,"resource_not_found","객체를 찾을 수 없습니다.")
        return dict(r)|{"properties":json.loads(r["properties"])}

    @app.get("/api/v1/representations")
    def representations(dataset_version_id: str, q: str = "", kind: str = "", limit: int = Query(5000,ge=1,le=5000)):
        with db() as c:
            if not c.execute("SELECT 1 FROM dataset_version WHERE id=?",(dataset_version_id,)).fetchone():
                fail(404,"resource_not_found","데이터 버전이 없습니다.")
            rows = c.execute("SELECT r.id,r.asset_id,r.dataset_version_id,r.source_id,r.class,r.label,r.address,a.context_id FROM representation r JOIN asset a ON a.id=r.asset_id WHERE r.dataset_version_id=? ORDER BY r.source_id",(dataset_version_id,)).fetchall()
            rows = [dict(r) for r in rows if (not kind or r["class"]==kind) and (not q or q.casefold() in (r["label"]+' '+r["address"]+' '+r["source_id"]).casefold())]
            return {"items":rows[:limit],"total":len(rows),"truncated":len(rows)>limit}

    @app.get("/api/v1/representations/{id_}")
    def representation(id_: str):
        with db() as c: return rep(c,id_)

    def example_checked():
        try:
            example = load_example()
            with db() as c:
                registered = c.execute('SELECT content_sha256 FROM analysis_example_version WHERE id=?',(example['id'],)).fetchone()
            if not registered or registered[0] != hashlib.sha256(dump(example).encode()).hexdigest():
                raise ValueError('예제 응답이 등록 버전과 다릅니다. 새 시나리오 버전이 필요합니다.')
            return example
        except (ValueError, KeyError, OSError) as exc:
            fail(409,'example_invalid',str(exc))

    @app.get('/api/v1/analysis-scenarios')
    def analysis_scenarios(dataset_version_id: str):
        with db() as c:
            if not c.execute('SELECT 1 FROM dataset_version WHERE id=?',(dataset_version_id,)).fetchone():
                fail(404,'resource_not_found','데이터 버전이 없습니다.')
        return {'items':[summary(example_checked())] if dataset_version_id==PORTAL_DATASET else []}

    @app.get('/api/v1/representations/{id_}/analysis-response')
    def analysis_response(id_: str, scenario_id: str):
        with db() as c: record=rep(c,id_)
        example = example_checked()
        if scenario_id != example['id']: fail(404,'resource_not_found','시나리오가 없습니다.')
        if record['dataset_version_id'] != example['dataset_version_id']:
            fail(409,'model_mismatch','이 시나리오는 선택한 BIM 모델에 대응하지 않습니다.')
        return object_response(example,record['source_id'])

    @app.get("/api/v1/files/{file_id}")
    def files(file_id: str):
        if file_id in ('mep-ifc','mep-fragments'):
            try:
                with db() as c: path=mep.checked_file(c,file_id)
            except (ValueError,KeyError,OSError) as exc:fail(409,'source_changed',str(exc))
            return FileResponse(path,media_type='application/octet-stream')
        if file_id in ('portal-ifc','portal-fragments'):
            example_checked()
            if file_id=='portal-ifc': return FileResponse(PORTAL_DIR/'portal.ifc',media_type='application/octet-stream')
            path=PORTAL_DIR/'portal.frag'
            meta=json.loads((PORTAL_DIR/'fragment_manifest.json').read_text(encoding='utf-8'))
            if meta['source_sha256'] != example_checked()['model_sha256'] or hashlib.sha256(path.read_bytes()).hexdigest()!=meta['fragment_sha256']:
                fail(409,'source_changed','예제 표시 모델의 버전이 일치하지 않습니다.')
            return FileResponse(path,media_type='application/octet-stream')
        if file_id=="school-fragments":
            path=ROOT/"data/samples/school_structure.frag"
            meta_path=ROOT/"data/samples/fragment_manifest.json"
            if not path.exists() or not meta_path.exists(): fail(409,"input_not_ready","표시 모델 변환이 필요합니다.")
            meta=json.loads(meta_path.read_text(encoding="utf-8"))
            with db() as c:
                source=c.execute("SELECT manifest FROM dataset_version WHERE id=?",(BIM_DATASET,)).fetchone()
            if not source or meta["source_sha256"]!=json.loads(source[0])["sha256"] or hashlib.sha256(path.read_bytes()).hexdigest()!=meta["fragment_sha256"]:
                fail(409,"source_changed","표시 모델과 원본의 버전이 일치하지 않습니다.")
            return FileResponse(path,media_type="application/octet-stream")
        mapping={"yeouido-geojson":(GIS_FILE,GIS_DATASET,"application/geo+json"),"school-ifc":(IFC_FILE,BIM_DATASET,"application/octet-stream")}
        if file_id not in mapping: fail(404,"resource_not_found","등록된 파일이 아닙니다.")
        path, ds, media = mapping[file_id]
        with db() as c:
            r=c.execute("SELECT manifest FROM dataset_version WHERE id=?",(ds,)).fetchone()
        if not r or not path.exists(): fail(409,"input_not_ready","파일이 준비되지 않았습니다.")
        if hashlib.sha256(path.read_bytes()).hexdigest()!=json.loads(r[0])["sha256"]:
            fail(409,"source_changed","원천 파일이 변경되었습니다. 새 버전 등록이 필요합니다.")
        return FileResponse(path,media_type=media)

    @app.get("/api/v1/assessment-scopes")
    def scopes():
        return {"items":[],"ready":False,"missing":["IFC에 대응하는 예제 해석결과","검증된 손상 함수","물량·보수/교체 단가"],"cost_scope":"direct_repair_replacement"}

    @app.post("/api/v1/assessment-runs")
    def run():
        fail(409,"input_not_ready","예제 응답·손상 함수·단가를 검증한 뒤 평가할 수 있습니다.")

    def candidate(c, id_):
        row = c.execute("SELECT * FROM repair_candidate WHERE id=?",(id_,)).fetchone()
        if not row: fail(404,"resource_not_found","보수 후보를 찾을 수 없습니다.")
        r=rep(c,row["representation_id"])
        basis_row=c.execute('SELECT lr.id,lr.run_id,lr.snapshot,run.snapshot AS run_snapshot FROM candidate_basis cb JOIN learning_assessment_result lr ON cb.result_id=lr.id JOIN learning_assessment_run run ON run.id=lr.run_id WHERE cb.candidate_id=?',(id_,)).fetchone()
        basis=None
        if basis_row:
            value,run=json.loads(basis_row['snapshot']),json.loads(basis_row['run_snapshot'])
            basis={'result_id':basis_row['id'],'run_id':basis_row['run_id'],'name':run['name'],'input_kind':'educational_assumption','expected_cost_krw':value['expected_cost_krw'],'loss_ratio':value['loss_ratio'],'parameters':run['parameters']}
        inspection_row=c.execute('SELECT ir.snapshot FROM candidate_inspection_basis cb JOIN inspection_record ir ON ir.id=cb.inspection_id WHERE cb.candidate_id=?',(id_,)).fetchone()
        inspection=json.loads(inspection_row[0]) if inspection_row else None
        return dict(row)|{"label":r["label"],"context_id":r["context_id"],"class":r["class"],"source_id":r["source_id"],"dataset_version_id":r["dataset_version_id"],"basis_result_id":basis['result_id'] if basis else None,'basis':basis,'inspection_basis':inspection,'basis_inspection_id':inspection['id'] if inspection else None}

    def replay(c, operation, body):
        key=str(body.client_request_id)
        payload=body.model_dump(mode="json")
        # Preserve v0.3 candidate request hashes when no new inspection basis is used.
        if payload.get('basis_inspection_id','absent') is None:payload.pop('basis_inspection_id')
        digest=hashlib.sha256(dump(payload).encode()).hexdigest()
        old=c.execute("SELECT * FROM request_record WHERE operation=? AND client_request_id=?",(operation,key)).fetchone()
        if old:
            if old["payload_hash"]!=digest: fail(409,"request_reused","같은 요청 ID의 내용이 변경되었습니다.")
            return json.loads(old["response_snapshot"]),key,digest
        return None,key,digest

    def receipt(c,op,key,digest,result):
        c.execute("INSERT INTO request_record VALUES(?,?,?,?)",(op,key,digest,dump(result)))

    @app.post("/api/v1/repair-candidates",status_code=201)
    def add_candidate(body: CandidateCreate):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            result,key,digest=replay(c,"create-candidate",body)
            if result: return result
            rep(c,body.representation_id)
            if body.basis_inspection_id is not None:
                if body.basis_result_id is not None:fail(422,'multiple_basis','후보 하나에는 선정 근거 하나를 연결해 주세요.')
                inspection=c.execute('SELECT representation_id FROM inspection_record WHERE id=?',(body.basis_inspection_id,)).fetchone()
                if not inspection:fail(409,'input_not_ready','선정 근거로 사용할 점검 기록이 없습니다.')
                if inspection['representation_id']!=body.representation_id:fail(409,'basis_mismatch','다른 객체의 점검 기록을 연결할 수 없습니다.')
            if body.basis_result_id is not None:
                basis=c.execute('SELECT representation_id,snapshot FROM learning_assessment_result WHERE id=?',(body.basis_result_id,)).fetchone()
                if not basis: fail(409,'input_not_ready','선정 근거로 사용할 저장 결과가 없습니다.')
                if basis['representation_id'] != body.representation_id: fail(409,'basis_mismatch','다른 객체의 계산 결과를 연결할 수 없습니다.')
                if json.loads(basis['snapshot'])['status']!='calculated': fail(409,'input_not_ready','미평가 객체는 계산 근거로 사용할 수 없습니다.')
            id_,stamp=str(uuid4()),now()
            c.execute("INSERT INTO repair_candidate VALUES(?,?,?,?,?,?,?)",(id_,body.representation_id,"candidate",body.memo,1,stamp,stamp))
            if body.basis_result_id is not None:
                c.execute('INSERT INTO candidate_basis VALUES(?,?)',(id_,body.basis_result_id))
            if body.basis_inspection_id is not None:
                c.execute('INSERT INTO candidate_inspection_basis VALUES(?,?)',(id_,body.basis_inspection_id))
            result=candidate(c,id_)
            c.execute("INSERT INTO candidate_event VALUES(?,?,?,?,?,?)",(str(uuid4()),id_,1,"created",dump(result),stamp))
            receipt(c,"create-candidate",key,digest,result)
            return result

    @app.get("/api/v1/repair-candidates")
    def candidates():
        with db() as c:
            return {"items":[candidate(c,r[0]) for r in c.execute("SELECT id FROM repair_candidate ORDER BY created_at DESC").fetchall()]}

    @app.get("/api/v1/repair-candidates/{id_}")
    def get_candidate(id_:str):
        with db() as c: return candidate(c,id_)

    @app.get("/api/v1/repair-candidates/{id_}/events")
    def events(id_:str):
        with db() as c:
            candidate(c,id_)
            return {"items":[dict(r)|{"snapshot":json.loads(r["snapshot"])} for r in c.execute("SELECT * FROM candidate_event WHERE candidate_id=? ORDER BY sequence",(id_,))]}

    @app.patch("/api/v1/repair-candidates/{id_}")
    def update_candidate(id_:str,body:CandidatePatch):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            op="patch-candidate:"+id_
            result,key,digest=replay(c,op,body)
            if result:return result
            row=candidate(c,id_)
            if row["revision"]!=body.expected_revision:fail(409,"revision_conflict","다른 곳에서 수정되었습니다. 목록을 새로고침해 주세요.")
            if body.memo is None and body.status is None:fail(422,"validation_failed","메모 또는 상태를 입력하세요.")
            stamp=now()
            c.execute("UPDATE repair_candidate SET memo=?,status=?,revision=revision+1,updated_at=? WHERE id=?",(body.memo if body.memo is not None else row["memo"],body.status or row["status"],stamp,id_))
            result=candidate(c,id_)
            c.execute("INSERT INTO candidate_event VALUES(?,?,?,?,?,?)",(str(uuid4()),id_,result["revision"],"updated",dump(result),stamp))
            receipt(c,op,key,digest,result)
            return result

    register_learning_routes(app,db,rep,replay,receipt,fail,dump,now,example_checked)
    register_inspections(app,db,rep,replay,receipt,fail,dump,now)
    register_backups(app,db,rep,candidate,replay,receipt,fail,dump,now)
    register_response_imports(app,db,rep,replay,receipt,fail,dump,now)

    if (ROOT/"dist").exists():
        app.mount("/",StaticFiles(directory=ROOT/"dist",html=True),name="frontend")
    return app


class CandidateCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_request_id:UUID
    representation_id:str
    basis_result_id:str|None=None
    basis_inspection_id:str|None=None
    memo:str=Field(default="",max_length=4000)


class CandidatePatch(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_request_id:UUID
    expected_revision:int=Field(ge=1)
    memo:str|None=Field(default=None,max_length=4000)
    status:Literal["candidate","excluded"]|None=None


app=create_app()
