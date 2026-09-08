import {useEffect,useRef,useState} from 'react';
import * as C from 'cesium';
import 'cesium/Build/Cesium/Widgets/widgets.css';

(window as any).CESIUM_BASE_URL='/vendor/cesium/';
type Props={selected:string|null;onPick:(id:string)=>void;camera:React.RefObject<any>;homeSignal:number};
const region=C.Rectangle.fromDegrees(126.925,37.514,126.956,37.536);
export default function CityView({selected,onPick,camera,homeSignal}:Props){
  const host=useRef<HTMLDivElement>(null),viewer=useRef<C.Viewer|null>(null),source=useRef<C.GeoJsonDataSource|null>(null);
  const pickRef=useRef(onPick); pickRef.current=onPick;
  const selectedRef=useRef(selected);selectedRef.current=selected;
  const focused=useRef<string|null>(camera.current?.selectedSource??null);
  const [status,setStatus]=useState('여의도 건축물 828개를 불러오는 중…');
  const [ready,setReady]=useState(false);
  const paint=(entity:C.Entity,active:boolean)=>{
    if(!entity.polygon)return;
    const p=entity.properties?.getValue(C.JulianDate.now());
    const h=Number(p?.A16)>0?Number(p.A16):0;
    entity.polygon.material=new C.ColorMaterialProperty(C.Color.fromCssColorString(active?'#ffb343':h?'#258b8b':'#91a4b4').withAlpha(1));
    entity.polygon.outline=new C.ConstantProperty(true);
    entity.polygon.outlineColor=new C.ConstantProperty(C.Color.fromCssColorString(active?'#815015':'#607885'));
    entity.polygon.height=new C.ConstantProperty(0);
    entity.polygon.extrudedHeight=new C.ConstantProperty(h);
  };
  useEffect(()=>{
    if(!host.current)return;
    let dead=false; let v:C.Viewer|undefined;
    const controller=new AbortController();
    try{
      v=new C.Viewer(host.current,{baseLayer:false,baseLayerPicker:false,geocoder:false,homeButton:false,sceneModePicker:false,navigationHelpButton:false,animation:false,timeline:false,fullscreenButton:false,infoBox:false,selectionIndicator:false,skyBox:false,skyAtmosphere:false,requestRenderMode:true});
      viewer.current=v;
      v.scene.backgroundColor=C.Color.fromCssColorString('#d9e2e9');
      v.scene.globe.baseColor=C.Color.fromCssColorString('#d9e2e9');
      v.scene.globe.enableLighting=false;
      v.scene.screenSpaceCameraController.minimumZoomDistance=30;
      if(camera.current)v.camera.setView(camera.current); else v.camera.setView({destination:region});
      v.screenSpaceEventHandler.setInputAction((event:{position:C.Cartesian2})=>{
        const picked=v!.scene.pick(event.position);
        if(picked?.id?.properties){const p=picked.id.properties.getValue(C.JulianDate.now());pickRef.current(String(p.A1));}
      },C.ScreenSpaceEventType.LEFT_CLICK);
      const instance=v;
      fetch('/api/v1/files/yeouido-geojson',{signal:controller.signal}).then(r=>{if(!r.ok)throw new Error('건축물 파일을 읽을 수 없습니다.');return r.json();})
        .then(data=>C.GeoJsonDataSource.load(data)).then(ds=>{
          if(dead)return;
          source.current=ds; for(const e of ds.entities.values)paint(e,false);
          instance.dataSources.add(ds); instance.scene.requestRender();setStatus('');setReady(true);
        }).catch(e=>{if(!dead)setStatus(e.message);});
    }catch(e){setStatus(`3D 초기화 실패: ${(e as Error).message}. WebGL을 지원하는 브라우저를 사용해 주세요.`);}
    return()=>{dead=true;controller.abort();if(v&&!v.isDestroyed()){
      camera.current={destination:C.Cartesian3.clone(v.camera.positionWC),orientation:{heading:v.camera.heading,pitch:v.camera.pitch,roll:v.camera.roll},selectedSource:selectedRef.current};
      v.destroy();}viewer.current=null;source.current=null;};
  },[]);
  useEffect(()=>{
    const v=viewer.current,ds=source.current;if(!v||!ds)return;
    let chosen:C.Entity|undefined;
    for(const entity of ds.entities.values){const yes=String(entity.properties?.A1?.getValue())===selected;paint(entity,yes);if(yes)chosen=entity;}
    if(chosen&&selected&&focused.current!==selected)v.flyTo(chosen,{duration:.55,offset:new C.HeadingPitchRange(0,-.65,650)}).catch(()=>{});
    focused.current=selected;
    v.scene.requestRender();
  },[selected,ready]);
  useEffect(()=>{if(homeSignal&&viewer.current)viewer.current.camera.flyTo({destination:region,duration:.6});},[homeSignal]);
  return <><div ref={host} className="canvas-host" aria-label="여의도 건축물 3D 지도"/>{status&&<div className="scene-message" role="status">{status}</div>}<div className="map-caption">실제 GIS · 평탄한 기준면<br/><span>배경지도·DEM 미적용 / 건물 높이는 원천값</span></div><div className="legend"><i/>원천 높이 <b>196</b><i className="flat"/>높이 미확인 <b>632</b><i className="selection"/>선택</div></>;
}
