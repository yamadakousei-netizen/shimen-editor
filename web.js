// ブラウザ版のつなぎ。ファイルはこの端末の中だけで扱い、外へ送らない（index.html の CSP でも外への通信を止めている）。
window.WEB=(()=>{
const base=new URL('./',location.href).href,imgs=new Map();
let pdfjs=null,dir=null,timer=null,canFolder='showDirectoryPicker' in window;
// ---- この端末のブラウザの中の置き場（控えと、保存先のフォルダ）
const db=new Promise((ok,ng)=>{const r=indexedDB.open('shimen',1);r.onupgradeneeded=()=>{r.result.createObjectStore('draft',{keyPath:'name'});r.result.createObjectStore('set')};r.onsuccess=()=>ok(r.result);r.onerror=()=>ng(r.error)});
const tx=async(s,m,f)=>{const d=await db;return new Promise((ok,ng)=>{const t=d.transaction(s,m),q=f(t.objectStore(s));t.oncomplete=()=>ok(q&&q.result);t.onerror=t.onabort=()=>ng(t.error)})};
// ---- 計算（Python）。画面が固まらないように裏側（Worker）で動かす。裏側が使えないブラウザでは、画面の側で動かす
function engine(base){
  let py=null,api=null;const get=async f=>new Uint8Array(await(await fetch(base+f)).arrayBuffer());
  return{
    async init(){
      const{loadPyodide}=await import(base+'py/pyodide.mjs');
      py=await loadPyodide({indexURL:base+'py/'});
      await py.loadPackage(['lxml','fonttools','pillow']);
      py.FS.mkdirTree('/w');
      const L=await(await fetch(base+'app/list.json')).json();
      await Promise.all([...L.py.map(f=>get('app/'+f).then(b=>py.FS.writeFile('/w/'+f,b))),get('py/'+L.pypdf).then(b=>py.FS.writeFile('/w/'+L.pypdf,b)),
        get('font/SourceHanSerifJP-Regular.otf').then(b=>py.FS.writeFile('/w/min.otf',b)),get('font/SourceHanSansJP-Regular.otf').then(b=>py.FS.writeFile('/w/go.otf',b))]);
      py.runPython(`import sys\nsys.path[:0]=["/w","/w/${L.pypdf}"]\nimport web_api`);
      api=py.pyimport('web_api')},
    run:(c,a)=>JSON.parse(api.call(c,JSON.stringify(a||{}))),
    write:(f,b)=>{py.FS.writeFile(f,b)},
    read:f=>py.FS.readFile(f),
    photo:k=>{const p=api.photo(k),r=p.toJs().slice();p.destroy();return r},
    outside:()=>fetch('https://example.com/').then(()=>'出た',()=>'止まった')};
}
// 裏側は blob から作る：こうすると、この頁の「外へ通信しない」設定（CSP）が裏側にも引き継がれる
const src=`const E=(${engine.toString()})(${JSON.stringify(base)});onmessage=async m=>{const[id,f,a]=m.data;try{const r=await E[f](...a);postMessage([id,r],r instanceof Uint8Array?[r.buffer]:[])}catch(e){postMessage([id,null,String(e&&e.message||e)])}}`;
let side=null;const E={};
function worker(){
  const w=new Worker(URL.createObjectURL(new Blob([src],{type:'text/javascript'})),{type:'module'}),jobs=new Map();let n=0;
  w.onmessage=m=>{const[id,r,e]=m.data,j=jobs.get(id);jobs.delete(id);e?j[1](new Error(e)):j[0](r)};
  const die=e=>{const x=new Error('計算の裏側が止まりました。頁を読み込み直し、「控えから続ける」で開いてください'+(e&&e.message?'（'+e.message+'）':''));jobs.forEach(j=>j[1](x));jobs.clear()};w.onerror=die;w.onmessageerror=die;
  return(f,...a)=>new Promise((ok,ng)=>{jobs.set(++n,[ok,ng]);w.postMessage([n,f,a])});
}
const ready=(async()=>{
  try{const w=worker();await w('init');side=true;for(const f of['run','write','read','photo','outside'])E[f]=(...a)=>w(f,...a)}
  catch(e){console.warn('裏側で動かせないので、画面の側で動かす',e);side=false;const x=engine(base);await x.init();for(const f of['run','write','read','photo','outside'])E[f]=async(...a)=>x[f](...a)}
  pdfjs=await import(base+'pdfjs/pdf.min.mjs');pdfjs.GlobalWorkerOptions.workerSrc=base+'pdfjs/pdf.worker.min.mjs';
  dir=await tx('set','readonly',s=>s.get('dir')).catch(()=>null);
})();
const run=(c,a={})=>E.run(c,a);
// ---- 写真：埋め込み PDF などを絵にする
async function paint(k){
  const raw=await E.photo(k);
  let b;
  if(new TextDecoder('latin1').decode(raw.subarray(0,1024)).includes('%PDF')){
    const d=await pdfjs.getDocument({data:raw.slice(),isEvalSupported:false}).promise,g=await d.getPage(1),v=g.getViewport({scale:200/72});
    const c=document.createElement('canvas');c.width=Math.ceil(v.width);c.height=Math.ceil(v.height);
    await g.render({canvasContext:c.getContext('2d'),viewport:v}).promise;b=await new Promise(f=>c.toBlob(f,'image/png'));d.destroy();
  }else b=new Blob([raw]);
  return URL.createObjectURL(b);
}
async function photos(r){
  if(!r.pages)return r;
  const K=[...new Set(r.pages.join('').match(/\/img\/[0-9a-f]{40}/g)||[])];
  for(const u of K)if(!imgs.has(u))imgs.set(u,await paint(u.slice(5)).catch(()=>''));
  r.pages=r.pages.map(h=>h.replace(/\/img\/[0-9a-f]{40}/g,u=>imgs.get(u)));
  return r;
}
// ---- 保存
const two=n=>String(n).padStart(2,'0');
const stamp=()=>{const d=new Date();return`${d.getFullYear()}${two(d.getMonth()+1)}${two(d.getDate())}_${two(d.getHours())}${two(d.getMinutes())}${two(d.getSeconds())}`};
const clean=n=>n.replace(/_\d{8}_\d{6}$/,'').replace(/[\\/:*?"<>|\x00-\x1f]/g,'_');
async function folderOK(){
  if(!dir)return false;
  try{return await dir.queryPermission({mode:'readwrite'})=='granted'||await dir.requestPermission({mode:'readwrite'})=='granted'}catch(e){return false}
}
async function put(name,data,type){
  const b=new Blob([data],{type});
  if(dir&&await folderOK()){
    try{const h=await dir.getFileHandle(name,{create:true}),w=await h.createWritable();await w.write(b);await w.close();return`「${dir.name}」フォルダの ${name}`}
    catch(e){console.warn('フォルダに書けない',e)}
  }
  const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
  return`ダウンロードの ${name}`;
}
async function save(){
  const r=await run('save');if(r.error)return r;
  const n=clean(r.name)+'_'+stamp();
  r.saved=await put(n+'.idml',await E.read('/w/save.idml'),'application/vnd.adobe.indesign-idml-package');
  await put(n+'_直しの記録.json',JSON.stringify(r.records,null,1),'application/json');
  await draft();return photos(r);
}
// 自動の控え：直しが止まって2秒後に、この端末のブラウザの中へ。新しい5件まで
async function draft(){
  clearTimeout(timer);timer=null;
  const r=await run('draft');if(r.error)return;const data=await E.read('/w/draft.idml');
  await tx('draft','readwrite',s=>s.put({name:r.name,time:Date.now(),data,log:r.records}));
  const old=(await drafts()).slice(5);if(old.length)await tx('draft','readwrite',s=>{old.forEach(x=>s.delete(x.name))});
}
const later=()=>{clearTimeout(timer);timer=setTimeout(()=>draft().catch(e=>{console.warn(e);say('自動の控えを取れません。こまめに保存してください',true)}),2000)};
const drafts=async()=>((await tx('draft','readonly',s=>s.getAll()))||[]).sort((a,b)=>b.time-a.time);
const listed=async r=>({...r,files:(await drafts().catch(()=>[])).map(x=>({path:x.name,name:x.name+'　'+new Date(x.time).toLocaleString('ja-JP')}))});
// ---- PDF：ブラウザの印刷を使う
function printHtml(r,title,turn=0){          // turn は今見ている向き（0・90・180・270）
  const[w,h]=r.size[0],[W,H]=turn%180?[h,w]:[w,h],mv={0:[0,0],90:[h,0],180:[w,h],270:[0,w]}[turn],css=document.getElementById('pagecss').textContent;
  return`<!doctype html><meta charset=utf-8><title>${title.replace(/[<&]/g,'')}</title><style>${css}@page{margin:0;size:${W+.5}pt ${H+.5}pt}html,body{margin:0;-webkit-print-color-adjust:exact;print-color-adjust:exact}.s{break-after:page;zoom:1.3333333;position:relative;overflow:hidden;contain:strict;width:${W}px;height:${H}px}.s:last-child{break-after:auto}.t{position:absolute;left:0;top:0;transform-origin:0 0;transform:translate(${mv[0]}px,${mv[1]}px) rotate(${turn}deg)}</style>`+r.pages.map(p=>`<div class=s><div class=t>${p}</div></div>`).join('');
}
async function pdf(turn){
  const r=await photos(await run('view')),name=clean(r.name)+'_'+stamp()+'_見本',f=document.createElement('iframe');
  document.getElementById('printer')?.remove();f.id='printer';f.style.cssText='position:fixed;left:-9999px;width:800px;height:800px;border:0';
  const loaded=new Promise(ok=>f.onload=ok);f.srcdoc=printHtml(r,name,turn);document.body.append(f);await loaded;
  const d=f.contentDocument;await d.fonts.ready;await Promise.all([...d.images].map(i=>i.decode().catch(()=>{})));
  const t=document.title;document.title=name;                       // PDF の名前の候補になる
  f.contentWindow.focus();f.contentWindow.print();document.title=t;window.focus();return r;
}
async function call(c,a={},raw){
  await ready;
  if(c=='upload'){await E.write('/w/in.idml',new Uint8Array(await a.arrayBuffer()));return photos(await run('open',{name:raw}))}
  if(c=='open'){const x=await tx('draft','readonly',s=>s.get(a.path));if(!x)return{error:'控えがありません'};await E.write('/w/in.idml',x.data);return photos(await run('open',{name:x.name,log:x.log}))}
  if(c=='src_upload'){await E.write('/w/src.idml',new Uint8Array(await a.arrayBuffer()));return run('src_open',{name:raw})}   // スタイルを取り込む元
  if(c=='src_open'){const x=await tx('draft','readonly',s=>s.get(a.path));if(!x)return{error:'控えがありません'};await E.write('/w/src.idml',x.data);return run('src_open',{name:x.name})}
  if(c=='src_files')return{files:(await listed({})).files};
  if(c=='forget'){await tx('draft','readwrite',s=>s.clear());return listed(await run('view'))}
  if(c=='folder'){dir=a.off?null:await window.showDirectoryPicker({mode:'readwrite',id:'shimen'});await tx('set','readwrite',s=>dir?s.put(dir,'dir'):s.delete('dir')).catch(()=>{});const r=await run('view');return r.open?photos(r):listed(r)}
  if(c=='save')return save();
  if(c=='pdf')return pdf(a.turn||0);
  if(c=='close'){if(timer)await draft();for(const u of imgs.values())URL.revokeObjectURL(u);imgs.clear()}
  const r=await run(c,a);
  if(['op','undo','redo','plan_do','src_do'].includes(c)&&!r.error)later();
  return r.open===false?listed(r):photos(r);
}
if('serviceWorker'in navigator)navigator.serviceWorker.register(base+'sw.js').catch(e=>console.warn(e));
return{call,ready,canFolder,side:()=>side,outside:()=>E.outside(),folder:()=>dir&&dir.name,printHtml,photos,run};
})();
