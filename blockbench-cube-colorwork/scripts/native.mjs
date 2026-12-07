/** Adapter for the local Blockbench desktop renderer and its installed colour plugins. */
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';

const [command,...words] = process.argv.slice(2);
const args = {};
for (let i=0;i<words.length;i+=2) {
  if (!words[i].startsWith('--') || words[i+1]===undefined) throw Error('Expected --key value');
  args[words[i].slice(2)]=words[i+1];
}
const port=Number(args.port);
if (!Number.isInteger(port)||port<=0||port>65535) throw Error('Supply the port of a local Blockbench session');
const targets=await (await fetch('http://127.0.0.1:'+port+'/json',{signal:AbortSignal.timeout(5000)})).json();
const target=targets.find(t=>t.type==='page' && /^file:/i.test(t.url) && /blockbench|app\.asar/i.test(t.url));
if (!target) throw Error('No Blockbench desktop renderer at this port');
const endpoint=new URL(target.webSocketDebuggerUrl);
if (!['127.0.0.1','localhost','[::1]'].includes(endpoint.hostname)) throw Error('Expected a loopback debugger');
const ws=new WebSocket(endpoint);
await new Promise((ok,fail)=>{ws.onopen=ok;ws.onerror=fail;});
let seq=0;
const pending=new Map();
ws.onmessage=e=>{
  const msg=JSON.parse(e.data), reply=pending.get(msg.id);
  if(!reply)return;
  clearTimeout(reply.timer);pending.delete(msg.id);
  const problem=msg.error?.message||msg.result?.exceptionDetails?.exception?.description||msg.result?.exceptionDetails?.text;
  if(problem) reply.fail(Error(problem));
  else reply.ok(msg.result?.result?.value);
};
function call(fn,...values){
  const expression='('+fn.toString()+')('+values.map(x=>JSON.stringify(x)).join(',')+')';
  return new Promise((ok,fail)=>{
    const id=++seq;
    const timer=setTimeout(()=>{pending.delete(id);fail(Error('Blockbench renderer timed out'));},120000);
    pending.set(id,{ok,fail,timer});
    ws.send(JSON.stringify({id,method:'Runtime.evaluate',params:{expression,returnByValue:true,awaitPromise:true}}));
  });
}
function inspect(){
  return {version:Blockbench.version,projects:ModelProject.all.map(p=>({name:p.name,path:p.save_path,saved:p.saved})),
    dialog:Dialog.open?.id||null,gradient:!!BarItems.colour_gradient_generator,workshop:!!BarItems.open_basecolor_workshop};
}
async function plugin(id,action,file){
  if(!BarItems[action] && file)await new Plugin(id).loadFromFile({name:id+'.js',path:file},false);
  if(!BarItems[action])throw Error('Missing plugin action '+action);
}
function gradient(spec){
  const previous=Array.from(ColorPanel.palette);
  try {
    return spec.map(r=>{
      BarItems.colour_gradient_generator.click();
      const dialog=Dialog.open;
      if(dialog?.id!=='colour_gradient_generator')throw Error('Gradient dialog unavailable');
      try {
        const vm=dialog.content_vue;
        vm.colour=r.low;vm.colour2=r.high;
        Object.assign(vm.data,{colourMode:'double',steps:r.count,huePath:0,bias:0,lightnessCurve:0,replace:true});
        const displayed=Array.from(vm.result.colours);
        dialog.confirm();
        const colours=Array.from(ColorPanel.palette);
        if(colours.length!==r.count || JSON.stringify(colours)!==JSON.stringify(displayed))throw Error('Gradient count or commit mismatch');
        return {name:r.name,colours};
      } finally {if(Dialog.open===dialog) dialog.hide();}
    });
  } finally {ColorPanel.palette.splice(0,ColorPanel.palette.length,...previous);}
}
async function loadProject(source,recipe){
  const file=await new Promise(r=>Blockbench.read([source],{},f=>r(f[0])));
  Codecs.project.load(JSON.parse(file.content),file);
  window.__cubeColorworkProject=Project;
  await Promise.all(Texture.all.map(t=>t.img.decode()));
  if(recipe)Project.basecolor_workshop_recipe=recipe;
}
function stage(refined){
  if(Project!==window.__cubeColorworkProject)throw Error('Working project changed');
  const click=text=>{
    const el=Array.from(document.querySelectorAll('.bt-wizard button')).find(b=>b.textContent.includes(text));
    if(!el)throw Error('Missing workshop step '+text);
    el.click();
    const error=document.querySelector('.bt-status.bt-error');
    if(error)throw Error(error.textContent);
  };
  BarItems.open_basecolor_workshop.click();
  if(refined){
    for(const label of ['已分配完成固有色','下一步 · 烘焙','下一步 · 细化','烘焙细节'])click(label);
  } else {
    click('并未分好固有色');
    const threshold=document.querySelector('.bt-wizard input[type=number]');
    threshold.value=0;threshold.dispatchEvent(new Event('input'));
    for(const label of ['合并近似色','下一步 · 色阶','下一步 · 烘焙','确认烘焙'])click(label);
  }
  const layer=Texture.all[0].layers.find(l=>l.name.includes('光影结果'));
  if(!layer)throw Error('Missing output layer');
  window.__cubeColorworkPixels=layer.canvas.toDataURL('image/png').split(',')[1];
  return window.__cubeColorworkPixels.length;
}
async function picture(direction){
  const project=window.__cubeColorworkProject,preview=Preview.selected;
  if(Project!==project)throw Error('Working project changed');
  for(let n=0;n<60&&!Canvas.scene.getObjectById(project.model_3d.id);n++)
    await new Promise(r=>setTimeout(r,50));
  if(!Canvas.scene.getObjectById(project.model_3d.id))throw Error('Project not attached to preview scene');
  Canvas.scene.updateMatrixWorld(true);
  const bounds=new THREE.Box3();
  for(const c of Cube.all){
    c.mesh.geometry.computeBoundingBox();
    bounds.union(c.mesh.geometry.boundingBox.clone().applyMatrix4(c.mesh.matrixWorld));
  }
  if(bounds.isEmpty())throw Error('Empty Cube project');
  const center=bounds.getCenter(new THREE.Vector3()),diagonal=bounds.getSize(new THREE.Vector3()).length();
  const view=new THREE.OrthographicCamera(-1,1,1,-1,.01,diagonal*8+10);
  view.position.copy(center).addScaledVector(new THREE.Vector3(...direction).normalize(),diagonal*3+1);
  view.lookAt(center);view.updateMatrixWorld(true);
  const size=bounds.clone().applyMatrix4(view.matrixWorldInverse).getSize(new THREE.Vector3());
  const canvas=preview.renderer.domElement,aspect=canvas.width/canvas.height;
  const span=Math.max(size.y,size.x/aspect,.01)*1.15;
  view.top=span/2;view.bottom=-view.top;view.right=view.top*aspect;view.left=-view.right;
  view.updateProjectionMatrix();
  const saved=[],keep=new Set(),background=Canvas.scene.background;
  for(const c of Cube.all){for(let n=c.mesh;n;n=n.parent)keep.add(n);}
  Canvas.scene.traverse(n=>{if(n.isLight)for(let p=n;p;p=p.parent)keep.add(p);});
  try{
    Canvas.scene.traverse(n=>{if(!keep.has(n)&&n.visible){saved.push(n);n.visible=false;}});
    Canvas.scene.background=new THREE.Color(0x36424a);
    preview.renderer.render(Canvas.scene,view);
    const snap=document.createElement('canvas');snap.width=canvas.width;snap.height=canvas.height;
    const ctx=snap.getContext('2d');ctx.drawImage(canvas,0,0);
    const pixels=ctx.getImageData(0,0,snap.width,snap.height).data;
    let count=0;
    for(let i=0;i<pixels.length;i+=4)if(Math.abs(pixels[i]-pixels[0])+Math.abs(pixels[i+1]-pixels[1])+Math.abs(pixels[i+2]-pixels[2])>10)count++;
    if(count<4)return null;
    window.__cubeColorworkPixels=snap.toDataURL('image/png').split(',')[1];
    return {count,length:window.__cubeColorworkPixels.length};
  }finally{for(const n of saved)n.visible=true;Canvas.scene.background=background;preview.render();}
}

const sha=data=>crypto.createHash('sha256').update(data).digest('hex');
const read=p=>JSON.parse(fs.readFileSync(p,'utf8').replace(/^\uFEFF/,''));
let opened=false;
try {
  const state=await call(inspect);
  if(command==='inspect')console.log(JSON.stringify(state));
  else {
    if(state.projects.length||state.dialog)throw Error('Use a dedicated empty Blockbench profile/session');
    if(command==='palette'){
      const spec=read(args.spec);
      if(!Array.isArray(spec)||!spec.length||!spec.every(r=>r.name&&/^#[0-9a-f]{6}$/i.test(r.low)&&/^#[0-9a-f]{6}$/i.test(r.high)&&Number.isInteger(r.count)&&r.count>=2&&r.count<=32))
        throw Error('Invalid gradient spec');
      if(fs.existsSync(args.out))throw Error('Output already exists');
      await call(plugin,'colour_gradient_generator','colour_gradient_generator',args.gradient?path.resolve(args.gradient):null);
      const result=await call(gradient,spec);
      fs.writeFileSync(args.out,JSON.stringify(result,null,2),{flag:'wx'});
      console.log(JSON.stringify({ok:true,ramps:result.length}));
    } else if(command==='views'){
      const dir=path.resolve(args['out-dir']);
      if(fs.existsSync(dir))throw Error('Output directory exists');
      opened=true;await call(loadProject,path.resolve(args.model),null);await new Promise(r=>setTimeout(r,700));
      const images={},foreground={};
      for(const [name,dir] of Object.entries({front:[0,0,-1],back:[0,0,1],right:[1,0,0],oblique:[.65,.35,1]})){
        let info;
        for(let i=0;i<8&&!info;i++){
          info=await call(picture,dir);
          if(!info)await new Promise(r=>setTimeout(r,250));
        }
        if(!info)throw Error('Empty native view: '+name);
        let data='';
        for(let i=0;i<info.length;i+=100000)data+=await call((lo,hi)=>window.__cubeColorworkPixels.slice(lo,hi),i,i+100000);
        images[name]=Buffer.from(data,'base64');foreground[name]=info.count;
      }
      fs.mkdirSync(dir);
      for(const [name,buf] of Object.entries(images))fs.writeFileSync(path.join(dir,name+'.png'),buf,{flag:'wx'});
      console.log(JSON.stringify({ok:true,foreground}));

    } else if(command==='shade'){
      const model=path.resolve(args.model), source=fs.readFileSync(model), cfg=read(args.recipe);
      const dir=path.resolve(args['out-dir']);
      if(fs.existsSync(dir))throw Error('Output directory exists');
      const ramps={};
      for(const [base,r] of Object.entries(cfg.materials)){
        if(!Array.isArray(r)||!r.length)throw Error('Empty material ramp');
        ramps[base]={steps:Array.from({length:8},(_,i)=>r[Math.round(i*(r.length-1)/7)])};
      }
      const recipe={light:(cfg.light||[-1])[0]<=0?'left':'right',ramps,bake:{disabledParts:[]},detail:{ao:46,edge:30,disabledParts:[]}};
      await call(plugin,'basecolor_workshop','open_basecolor_workshop',args.workshop?path.resolve(args.workshop):null);
      opened=true;
      await call(loadProject,model,recipe);
      const images={};
      for(const name of ['basic','refined']){
        const size=await call(stage,name==='refined');
        let data='';
        for(let i=0;i<size;i+=100000)data+=await call((lo,hi)=>window.__cubeColorworkPixels.slice(lo,hi),i,i+100000);
        images[name]=Buffer.from(data,'base64');
      }
      const receipt={source_sha256:sha(source),recipe_sha256:sha(fs.readFileSync(args.recipe)),blockbench:state.version,
        basic_sha256:sha(images.basic),refined_sha256:sha(images.refined)};
      fs.mkdirSync(dir);
      try{
        for(const [name,buf] of Object.entries(images))fs.writeFileSync(path.join(dir,name+'.png'),buf,{flag:'wx'});
        fs.writeFileSync(path.join(dir,'receipt.json'),JSON.stringify(receipt,null,2),{flag:'wx'});
      }catch(e){for(const n of ['receipt.json','basic.png','refined.png'])fs.rmSync(path.join(dir,n),{force:true});fs.rmdirSync(dir);throw e;}
      console.log(JSON.stringify({ok:true,...receipt}));
    } else throw Error('Expected inspect, views, palette or shade');
  }
} finally {
  try{if(opened)await call(async()=>{
    const p=window.__cubeColorworkProject;
    if(p){p.saved=true;await p.close();}
    delete window.__cubeColorworkPixels;delete window.__cubeColorworkProject;
  });}finally{ws.close();}
}


