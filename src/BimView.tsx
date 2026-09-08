import {useEffect,useRef,useState} from 'react';
import * as OBC from '@thatopen/components';
import * as THREE from 'three';
import {RenderedFaces,type FragmentsModel} from '@thatopen/fragments';

type Props={selected:string|null;onPick:(id:string)=>void;camera:React.RefObject<any>;homeSignal:number};
export default function BimView({selected,onPick,camera,homeSignal}:Props){
 const host=useRef<HTMLDivElement>(null),model=useRef<FragmentsModel|null>(null),worldRef=useRef<any>(null),fragsRef=useRef<OBC.FragmentsManager|null>(null);
 const pickRef=useRef(onPick);pickRef.current=onPick;
 const selectedRef=useRef(selected);selectedRef.current=selected;
 const focused=useRef<string|null>(camera.current?.selectedSource??null);
 const selectionQueue=useRef(Promise.resolve());
 const [status,setStatus]=useState('교육용 학교 구조 모델을 준비하는 중…'),[ready,setReady]=useState(false);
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
    const response=await fetch('/api/v1/files/school-fragments',{signal:abort.signal});
    if(!response.ok)throw new Error('등록된 IFC 파일을 읽을 수 없습니다.');
    const data=new Uint8Array(await response.arrayBuffer());if(dead)return;
    setStatus('변환된 IFC 형상과 객체 정보를 불러오는 중…');
    const loaded=await fragments.core.load(data,{modelId:'school-structure',camera:world.camera.three});if(dead)return;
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
   finally{settled=true;if(dead)components.dispose();}
  };
  void load();
  return()=>{dead=true;abort.abort();fragsRef.current?.core.abort('school-structure');if(click)container.removeEventListener('click',click);
   const world=worldRef.current;
   if(world){const p=world.camera.controls.getPosition(new THREE.Vector3()),t=world.camera.controls.getTarget(new THREE.Vector3());camera.current={lookAt:[p.x,p.y,p.z,t.x,t.y,t.z],selectedSource:selectedRef.current};}
   model.current=null;worldRef.current=null;fragsRef.current=null;if(settled)components.dispose();};
 },[]);
 useEffect(()=>{let active=true;const select=async()=>{const m=model.current,w=worldRef.current,f=fragsRef.current;if(!active||!m||!w||!f)return;
  await m.resetHighlight();if(!active)return;if(selected){const ids=(await m.getLocalIdsByGuids([selected])).filter((id):id is number=>id!==null);if(!active)return;if(ids.length){await m.highlight(ids,{color:new THREE.Color('#eea12f'),renderedFaces:RenderedFaces.TWO,opacity:1,transparent:false});if(active&&focused.current!==selected)await w.camera.controls.fitToBox(await m.getMergedBox(ids),true,{paddingTop:2,paddingBottom:2,paddingLeft:2,paddingRight:2});}}
  focused.current=selected;
  if(active)await f.core.update(true);
 };selectionQueue.current=selectionQueue.current.then(select).catch(e=>{if(active)setStatus((e as Error).message);});return()=>{active=false;};},[selected,ready]);
 useEffect(()=>{if(homeSignal&&fullBox.current&&worldRef.current)void worldRef.current.camera.controls.fitToBox(fullBox.current,true);},[homeSignal]);
 return <><div className="canvas-host" ref={host} aria-label="교육용 IFC 3D 모델"/>{status&&<div className="scene-message" role="status">{status}</div>}<div className="map-caption">교육용 학교 구조 · IFC4<br/><span>기둥·보 객체 선택 / 배관·공조 및 해석결과 미포함</span></div><div className="legend"><i className="selection"/>선택 객체 <span>· 드래그 회전 / 휠 확대</span></div></>;
}
