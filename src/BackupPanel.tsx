import {useRef,useState} from 'react';
import {api} from './types';
type Review={counts:Record<'learning_runs'|'inspections'|'candidates'|'response_imports',{added:number;existing:number}>;archive_sha256:string;preview:boolean};
const names={learning_runs:'가정 계산',inspections:'점검 기록',candidates:'보수 후보',response_imports:'반입 응답'};
export default function BackupPanel({onRestored}:{onRestored:()=>Promise<unknown>}){
 const [archive,setArchive]=useState<any>(null),[review,setReview]=useState<Review|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[done,setDone]=useState(false),[filename,setFilename]=useState('');
 const request=useRef('');
 async function choose(file:File|undefined){setArchive(null);setReview(null);setDone(false);setError('');setFilename(file?.name||'');if(!file)return;setBusy(true);try{
  if(file.size>8*1024*1024)throw Error('백업은 8 MiB 이하의 JSON 파일만 지원합니다.');
  const data=JSON.parse((await file.text()).replace(/^\uFEFF/,''));request.current=crypto.randomUUID();
  const result=await api<Review>('/records-backup/preview',{method:'POST',body:JSON.stringify({client_request_id:request.current,archive:data})});
  setArchive(data);setReview(result);
 }catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 async function restore(){if(!archive)return;setBusy(true);setError('');try{
  const result=await api<Review>('/records-backup/restore',{method:'POST',body:JSON.stringify({client_request_id:request.current,archive})});
  setReview(result);setDone(true);await onRestored();
 }catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 return <details className="backup-panel"><summary>기록 백업·복원</summary><p>후보·변경 이력·점검·가정 계산·반입 응답을 JSON 파일로 보관합니다. 모델 원본과 로그인 정보는 포함하지 않습니다. 공동 기록과 메모가 포함되므로 파일을 보관할 위치를 확인하세요.</p><a className="export-link" href="/api/v1/records-backup">현재 전체 기록 백업 받기</a><label>복원할 백업 선택<input aria-label="복원할 백업 파일" type="file" accept=".json,application/json" disabled={busy} onChange={e=>void choose(e.target.files?.[0])}/></label><p>같은 모델 버전에서 누락된 기록만 추가합니다. 동일 ID의 내용이 다르면 전체 복원을 취소하며 현재 기록을 덮어쓰지 않습니다.</p>{busy&&<p role="status">백업을 확인하는 중…</p>}{error&&<p className="learning-error" role="alert">{error}</p>}{review&&<><strong>{done?'복원 완료':'복원 미리보기'} · {filename}</strong><ul>{Object.entries(review.counts).map(([key,count])=><li key={key}>{names[key as keyof typeof names]}: {done?'추가됨':'추가 예정'} {count.added}건 / 동일 기록 {count.existing}건</li>)}</ul>{!done&&<button className="primary" disabled={busy} onClick={restore}>검증된 기록 추가 복원</button>}{done&&<p role="status">후보와 점검 기록을 갱신했습니다. 가정 계산 창을 열면 복원된 이전 계산을 선택할 수 있습니다.</p>}</>}</details>;
}
