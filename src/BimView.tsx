import {useEffect,useRef,useState} from 'react';
import * as OBC from '@thatopen/components';
import * as THREE from 'three';
import {RenderedFaces,type FragmentsModel} from '@thatopen/fragments';

type Props={selected:string|null;onPick:(id:string)=>void;camera:React.RefObject<any>;homeSignal:number;
 fragmentFile:string;title:string;visibleSources:string[]|null;displayMode:'all'|'isolate'|'ghost';lossColors:Record<string,string>|null};
export default function BimView({selected,onPick,camera,homeSignal,fragmentFile,title,visibleSources,displayMode,lossColors}:Props){
 const host=useRef<HTMLDivElement>(null),model=useRef<FragmentsModel|null>(null),worldRef=useRef<any>(null),fragsRef=useRef<OBC.FragmentsManager|null>(null);
 const pickRef=useRef(onPick);pickRef.current=onPick;
 const selectedRef=useRef(selected);selectedRef.current=selected;
 const focused=useRef<string|null>(camera.current?.selectedSource??null);
 const selectionQueue=useRef(Promise.resolve());
 const lastHome=useRef(homeSignal);
 const scopeKey=visibleSources===null?'*':visibleSources.join('|');
 const colorsKey=JSON.stringify(lossColors);
 const [status,setStatus]=useState(`${title}을 준비하는 중…`),[ready,setReady]=useState(false);
 const fullBox=useRef<THREE.Box3|null>(null);
 useEffect(()=>{
  if(!host.current)return;
  let dead=false,settled=false;const components=new OBC.Components(),abort=new AbortController();
  const container=host.current;let click:((e:MouseEvent)=>void)|undefined;
  const load=async()=>{
   try{
    const worlds=components.get(OBC.Worlds);
    const world=worlds.create<OBC.SimpleScene,OBC.OrthoPerspectiveCamera,OBC.SimpleRenderer>();
    world.scene=new OBC.SimpleScene(components);world.scene.setup();world.scene.three.background=new THREE.Color('#e3e9ed');
    world.renderer=new OBC.SimpleRenderer(components,container);world.camera=new OBC.OrthoPerspectiveCamera(components);
    worldRef.current=world;components.init();
    const fragments=components.get(OBC.FragmentsManager);fragments.init('/vendor/fragments-worker.mjs');fragsRef.current=fragments;
    world.camera.controls.addEventListener('update',()=>{if(!dead)void fragments.core.update();});
    const response=await fetch('/api/v1/files/'+fragmentFile,{signal:abort.signal});
    if(!response.ok)throw new Error('등록된 IFC 파일을 읽을 수 없습니다.');
    const data=new Uint8Array(await response.arrayBuffer());if(dead)return;
    setStatus('변환된 IFC 형상과 객체 정보를 불러오는 중…');
    const loaded=await fragments.core.load(data,{modelId:fragmentFile,camera:world.camera.three});if(dead)return;
    model.current=loaded;loaded.useCamera(world.camera.three);world.scene.three.add(loaded.object);
    const ids=await loaded.getLocalIds();const box=await loaded.getMergedBox(ids);fullBox.current=box;
    if(camera.current){const s=camera.current.lookAt;await world.camera.controls.setLookAt(...s as [number,number,number,number,number,number],false);}
    else{const center=box.getCenter(new THREE.Vector3()),size=box.getSize(new THREE.Vector3()).length();await world.camera.controls.setLookAt(center.x+size*.65,center.y+size*.55,center.z+size*.65,center.x,center.y,center.z,false);}
    if(dead)return;await fragments.core.update(true);if(dead)return;
    click=async(event:MouseEvent)=>{
      try{if(!model.current||dead)return;const canvas=world.renderer!.three.domElement;
       const result=await loaded.raycast({camera:world.camera.three,mouse:new THREE.Vector2(event.clientX,event.clientY),dom:canvas});
       if(result){const [guid]=await loaded.getGuidsByLocalIds([result.localId]);if(guid&&!dead)pickRef.current(guid);}
      }catch(e){if(!dead)setStatus((e as Error).message);}
    };
    container.addEventListener('click',click);setStatus('');setReady(true);
   }catch(e){if(!dead)setStatus(`BIM 표시 오류: ${(e as Error).message}`);}
   finally{settled=true;if(dead)void selectionQueue.current.finally(()=>components.dispose());}
  };
  void load();
  return()=>{dead=true;abort.abort();fragsRef.current?.core.abort(fragmentFile);if(click)container.removeEventListener('click',click);
   const world=worldRef.current;
   if(world){const p=world.camera.controls.getPosition(new THREE.Vector3()),t=world.camera.controls.getTarget(new THREE.Vector3());camera.current={lookAt:[p.x,p.y,p.z,t.x,t.y,t.z],selectedSource:selectedRef.current};}
   model.current=null;worldRef.current=null;fragsRef.current=null;if(settled)void selectionQueue.current.finally(()=>components.dispose());};
 },[]);
 useEffect(()=>{let active=true;const select=async()=>{const m=model.current,w=worldRef.current,f=fragsRef.current;if(!active||!m||!w||!f)return;
  const scope=scopeKey==='*'?await m.getLocalIds():(await m.getLocalIdsByGuids(scopeKey?scopeKey.split('|'):[])).filter((id):id is number=>id!==null);
  const ids=selected?(await m.getLocalIdsByGuids([selected])).filter((id):id is number=>id!==null&&scope.includes(id)):[];
  if(!active)return;await m.resetHighlight();if(!active)return;
  await m.setVisible(undefined,false);if(!active)return;
  const visible=displayMode==='isolate'&&ids.length?ids:scope;
  if(visible.length)await m.setVisible(visible,true);if(!active)return;
  if(displayMode==='ghost'&&ids.length)await m.highlight(scope,{color:new THREE.Color('#9aabb8'),renderedFaces:RenderedFaces.TWO,opacity:0.16,transparent:true});
  for(const [guid,color] of Object.entries(JSON.parse(colorsKey)||{})){
   if(!active)return;
   const targets=(await m.getLocalIdsByGuids([guid])).filter((id):id is number=>id!==null&&visible.includes(id));
   if(targets.length)await m.highlight(targets,{color:new THREE.Color(color as string),renderedFaces:RenderedFaces.TWO,opacity:displayMode==='ghost'&&ids.length?0.16:1,transparent:displayMode==='ghost'&&ids.length>0});
  }
  if(!active)return;if(ids.length){await m.highlight(ids,{color:new THREE.Color('#eea12f'),renderedFaces:RenderedFaces.TWO,opacity:1,transparent:false});if(active&&focused.current!==selected)await w.camera.controls.fitToBox(await m.getMergedBox(ids),true,{paddingTop:2,paddingBottom:2,paddingLeft:2,paddingRight:2});}
  focused.current=selected;
  if(active)await f.core.update(true);
 };selectionQueue.current=selectionQueue.current.then(select).catch(e=>{if(active)setStatus((e as Error).message);});return()=>{active=false;};},[selected,ready,scopeKey,displayMode,colorsKey]);
 useEffect(()=>{if(homeSignal===lastHome.current||!ready)return;lastHome.current=homeSignal;let active=true;selectionQueue.current=selectionQueue.current.then(async()=>{const m=model.current,w=worldRef.current;if(!active||!m||!w)return;const ids=await m.getItemsByVisibility(true);if(active&&ids.length)await w.camera.controls.fitToBox(await m.getMergedBox(ids),true);}).catch(e=>{if(active)setStatus((e as Error).message);});return()=>{active=false;};},[homeSignal,ready]);
 return <><div className="canvas-host" ref={host} aria-label="교육용 IFC 3D 모델"/>{status&&<div className="scene-message" role="status">{status}</div>}<div className="map-caption">{title} · IFC4<br/><span>{visibleSources?.length===0?'조건에 맞는 객체가 없습니다. 표시 초기화를 이용하세요.':'층·유형 필터는 목록과 3D에 함께 적용됩니다.'}</span></div><div className="legend"><i className="selection"/>선택 객체 <span>· 드래그 회전 / 휠 확대</span></div></>;
}
