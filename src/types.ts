import type {Inspection} from './InspectionPanel';
export type RecordSummary = {id:string;asset_id:string;source_id:string;label:string;address:string;class:string;context_id:string;dataset_version_id:string};
export type Detail = RecordSummary & {properties:Record<string,any>};
export type Candidate = {inspection_basis?:Inspection|null;id:string;representation_id:string;label:string;class:string;memo:string;context_id:string;dataset_version_id:string;revision:number;status:'candidate'|'excluded';updated_at:string;basis?:{run_id:string;name:string;expected_cost_krw:string;parameters:{assumed_peak_drift_percent:number}}|null};
export async function api<T>(path:string, init?:RequestInit):Promise<T> {
  const response=await fetch('/api/v1'+path,{...init,headers:{'Content-Type':'application/json',...init?.headers}});
  const data=await response.json();
  if(!response.ok) throw new Error(data.error?.message || data.detail?.[0]?.msg || `요청 실패 (${response.status})`);
  return data;
}
