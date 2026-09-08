import { cp, mkdir, readdir } from 'node:fs/promises';
import path from 'node:path';
const dest = 'public/vendor';
await mkdir(dest, {recursive:true});
for (const folder of ['Assets','Widgets','Workers','ThirdParty']) {
  await cp(`node_modules/cesium/Build/Cesium/${folder}`, `${dest}/cesium/${folder}`, {recursive:true});
}
await mkdir(`${dest}/ifc`,{recursive:true});
for(const file of await readdir('node_modules/web-ifc')) if(file.endsWith('.wasm')) {
  await cp(path.join('node_modules/web-ifc',file),`${dest}/ifc/${file}`);
}
await cp('node_modules/@thatopen/fragments/dist/Worker/worker.mjs',`${dest}/fragments-worker.mjs`);
console.log('Cesium assets, IFC WASM and Fragments worker prepared locally.');
