import {useEffect,useRef,useState} from 'react';
import {api} from './types';
type Check='not_checked'|'no_issue'|'attention';
type Template={version:string;items:{key:string;label:string}[];notice:string};
export type Inspection={id:string;observed_on:string;created_at:string;notes:string;checks:Record<string,Check>;template:Template;attention_count:number;not_checked_count:number};
const labels:Record<Check,string>={not_checked:'미확인',no_issue:'관찰 시 특이사항 없음',attention:'추가 확인 필요'};
function today(){const d=new Date();return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;}
export default function InspectionPanel({representation,onCandidateSaved,refreshSignal=0}:{representation:string;onCandidateSaved:()=>Promise<unknown>;refreshSignal?:number}){
 const [template,setTemplate]=useState<Template|null>(null),[records,setRecords]=useState<Inspection[]>([]),[checks,setChecks]=useState<Record<string,Check>>({}),[date,setDate]=useState(today),[notes,setNotes]=useState('');
 const [error,setError]=useState(''),[busy,setBusy]=useState(false),[saved,setSaved]=useState<string[]>([]),[message,setMessage]=useState('');
 const pending=useRef<{signature:string;id:string}|null>(null),requests=useRef(new Map<string,string>());
 useEffect(()=>{let active=true;api<{template:Template;items:Inspection[]}>(`/representations/${representation}/inspections`).then(r=>{if(active){setTemplate(r.template);setRecords(r.items);setChecks(old=>Object.keys(old).length?old:Object.fromEntries(r.template.items.map(i=>[i.key,'not_checked'])));}}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[representation,refreshSignal]);
 async function save(){if(!template)return;setBusy(true);setError('');setMessage('');try{
  const values={template_version:template.version,observed_on:date,checks,notes},signature=JSON.stringify(values);
  if(pending.current?.signature!==signature)pending.current={signature,id:crypto.randomUUID()};
  const result=await api<Inspection>(`/representations/${representation}/inspections`,{method:'POST',body:JSON.stringify({...values,client_request_id:pending.current.id})});
  pending.current=null;setRecords(old=>[result,...old.filter(r=>r.id!==result.id)]);setMessage('새 점검 기록을 저장했습니다. 기존 기록은 유지됩니다.');
 }catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 async function candidate(record:Inspection){setBusy(true);setError('');try{
  if(!requests.current.has(record.id))requests.current.set(record.id,crypto.randomUUID());
  await api('/repair-candidates',{method:'POST',body:JSON.stringify({client_request_id:requests.current.get(record.id),representation_id:representation,basis_inspection_id:record.id,memo:`${record.observed_on} 관찰 기록을 참고한 수동 선정. 추가 확인 ${record.attention_count}개 / 미확인 ${record.not_checked_count}개.`})});
  setSaved(old=>[...old,record.id]);await onCandidateSaved();
 }catch(e){setError((e as Error).message);}finally{setBusy(false);}}
 return <section className="inspection-panel"><h3>점검 기록</h3><p>직접 관찰한 내용을 기록합니다. 교육용 모델에서 입력하는 내용은 시연 기록입니다.</p>{error&&<p role="alert" className="learning-error">{error}</p>}{message&&<p role="status">{message}</p>}{!template?<p>점검표를 불러오는 중…</p>:<><details><summary>새 점검 기록 작성</summary><p>{template.notice}</p><label>관찰일<input type="date" required value={date} onChange={e=>setDate(e.target.value)}/></label>{template.items.map(item=><label key={item.key}>{item.label}<select value={checks[item.key]||'not_checked'} onChange={e=>setChecks(old=>({...old,[item.key]:e.target.value as Check}))}>{Object.entries(labels).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>)}<textarea aria-label="점검 메모" placeholder="관찰 내용·추가 확인할 사항" value={notes} maxLength={4000} onChange={e=>setNotes(e.target.value)}/><button className="primary" disabled={busy||!date} onClick={save}>새 기록 저장</button></details><details><summary>저장된 점검 {records.length}건</summary>{!records.length&&<p>아직 기록이 없습니다. 미점검은 양호 판정이 아닙니다.</p>}{records.map(r=><article className="inspection-record" key={r.id}><strong>관찰일 {r.observed_on}</strong><p>추가 확인 {r.attention_count}개 · 미확인 {r.not_checked_count}개</p><dl>{r.template.items.map(i=><div key={i.key}><dt>{i.label}</dt><dd>{labels[r.checks[i.key]]}</dd></div>)}</dl><p className="memo">{r.notes||'메모 없음'}</p><small>저장 {new Date(r.created_at).toLocaleString('ko-KR')}</small><button disabled={busy||saved.includes(r.id)} onClick={()=>void candidate(r)}>{saved.includes(r.id)?'후보에 저장됨':'이 기록을 근거로 후보 저장'}</button></article>)}</details></>}</section>;
}
