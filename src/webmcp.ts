import {api} from './types';
export function registerSearchTool(){
 const context=(document as any).modelContext;
 if(!context?.registerTool)return()=>{};
 const lifecycle=new AbortController();
 try{Promise.resolve(context.registerTool({name:'search_yeouido_buildings',title:'여의도 건축물 검색',description:'등록된 실제 여의도 GIS에서 이름·지번·ID로 검색합니다. 저장하거나 선택을 변경하지 않습니다.',inputSchema:{type:'object',properties:{query:{type:'string',maxLength:200}},required:['query'],additionalProperties:false},annotations:{readOnlyHint:true,untrustedContentHint:true},async execute(input:unknown){
  if(!input||typeof input!=='object'||Object.keys(input).some(k=>k!=='query')||typeof (input as any).query!=='string'||(input as any).query.length>200)throw new Error('query 문자열(최대 200자)이 필요합니다.');
  return await api('/representations?dataset_version_id=yeouido-20260809&limit=50&q='+encodeURIComponent((input as any).query));
 }},{signal:lifecycle.signal})).catch(()=>{});}catch{}
 return()=>lifecycle.abort();
}
