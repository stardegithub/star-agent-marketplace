// Shared selection state. Legacy keys are read-only. One entry per asset prevents unrelated changes from overwriting one another.
const starHub=(()=>{
 const cfg=STAR_CONFIG, prefix='fc3:'+cfg.book+':',legacy=new Set(cfg.libraries.map(n=>'footage-stars-'+n));
 const resolve=id=>{for(let i=0;i<64&&Object.hasOwn(cfg.joins,id);i++)id=cfg.joins[id];return id};
 const sid=k=>Object.hasOwn(cfg.keys,k)?resolve(cfg.keys[k]):null;
 const allowed=new Set(Object.values(cfg.keys).map(resolve)),latest=new Set(cfg.latest.map(resolve));
 const isNew=r=>latest.has(sid(r.key)),newCount=data.filter(isNew).length;
 const fresh=button('只看新增',()=>{const on=!onlyNew;reset();onlyNew=on;switchView(false);draw(true)},'',null,'仅看最近一次加入、之前没有的素材');
 fresh.id='fresh';fresh.append(el('small',newCount));fresh.hidden=!newCount||cfg.initial;
 tabs.get('all').after(fresh);
 const stateLine=el('small','正在核对星标…');
 stateLine.style.cssText='display:block;line-height:1.6;color:#355f56;white-space:normal;margin:4px 0';
 stateLine.setAttribute('role','status');
 ($('filters')||$('grid')).before(stateLine);
 const scopeExport=button('导出筛选内星标',()=>csv(filteredStars(),'筛选内星标'),'btn');
 $('outFav').after(scopeExport);
 const filteredStars=()=>shown.filter(r=>stars.has(r.key));
 const recent=data.filter(isNew),recentGroups=new Map();
 for(const r of recent)if(r.group)recentGroups.set(r.group,(recentGroups.get(r.group)||0)+1);
 const inRecentGroup=r=>(recentGroups.get(r.group)||0)>1;
 const favCount=()=>onlyNew?recent.reduce((n,r)=>n+Number(stars.has(r.key)),0):stars.size;
 let previousScope=false;
 function renderCounts(){
  if(onlyNew===previousScope)return;
  previousScope=onlyNew;
  const rows=onlyNew?recent:data;
  for(const [k,,,pred] of sets){
   const tab=tabs.get(k);
   if(!tab||k==='all'||k==='fav')continue;
   const here=rows.filter(pred);
   const n=k==='pair'?new Set(here.map(r=>r.group)).size:here.length;
   tab.lastChild.textContent=n+(k==='pair'?' 组':'');
   tab.hidden=onlyNew&&n===0
  }
  for(const [id,buckets] of [['chap',chapters],['cat',category]]){
   for(const opt of $(id).options){
    if(!opt.value||!buckets.has(opt.value))continue;
    const all=buckets.get(opt.value),n=onlyNew?all.filter(isNew).length:all.length;
    opt.hidden=!n;opt.textContent=opt.value+' · '+n
   }
  }
  if($('batch'))for(const opt of $('batch').options){
   if(opt.value)opt.hidden=onlyNew&&!rows.some(r=>r.origins?.includes(opt.value))
  }
  for(const b of $('chapters').children){
   const key=b.dataset.k,full=chapters.get(key);if(!full)continue;
   const items=onlyNew?full.filter(isNew):full;
   b.hidden=!items.length;
   if(!items.length)continue;
   const text=b.querySelector('small'),cover=b.querySelector('img');
   if(text){
    if(onlyNew){
     text.dataset.original=text.textContent;
     const v=items.filter(movie).length,p=items.length-v;
     text.textContent=[p?p+' 照片':'',v?v+' 视频':''].filter(Boolean).join(' · ')
    }else if(text.dataset.original!==undefined)text.textContent=text.dataset.original;
   }
   if(cover){
    if(onlyNew){
     if(!items.some(r=>r.thumb===cover.getAttribute('src'))){
      const r=items.find(r=>r.featured&&r.thumb)||items.find(r=>r.thumb);
      if(r){cover.dataset.original=cover.getAttribute('src')||'';cover.dataset.rotation=cover.style.transform;cover.src=r.thumb;cover.style.transform=r.flip?'rotate(180deg)':''}
     }
    }else if(cover.dataset.original!==undefined){
     if(cover.dataset.original)cover.src=cover.dataset.original;else cover.removeAttribute('src');
     cover.style.transform=cover.dataset.rotation;delete cover.dataset.original;delete cover.dataset.rotation
    }
   }
  }
  $('chapters').scrollLeft=0
 }
 function reflect(){
  renderCounts();
  overview();
  press(fresh,onlyNew);
  if(location.hash==='#new'&&!onlyNew){
   try{history.replaceState(null,'',location.href.split('#')[0])}catch{}
  }
 }
 const valid=id=>typeof id==='string'&&/^(?:[a-f0-9]{64}|legacy-[a-f0-9]{12})$/.test(id);
 const cache=new Map(),isOn=id=>cache.get(resolve(id))?.on===true;
 const stamp=()=>new Date().toISOString(),display=t=>new Date(t).toLocaleString('zh-CN',{hour12:false});
 let dbp,backup=null,problem='',folderMessage='',folder=null,folderTimer,pipe=Promise.resolve(),initialized=false,remoteTimer,archiveTimer,volatileWarned=false;
 let io=null;
 try{io=new BroadcastChannel(prefix+'updates')}catch{}
 function all(){return [...cache].filter(([id,r])=>r.on).map(([id])=>id).sort()}
 function accept(id,cell){
  if(!valid(id)||typeof cell?.on!=='boolean'||!Number.isFinite(cell.t))return false;
  id=resolve(id);
  const prev=cache.get(id);
  if(prev&&(prev.t>cell.t||(prev.t===cell.t&&prev.on===cell.on)))return false;
  cache.set(id,cell);return true
 }
 function fromLocal(id){
  try{const s=localStorage.getItem(prefix+id);if(s)return accept(id,JSON.parse(s))}
  catch{local=false}return false
 }
 function store(id,cell){
  try{localStorage.setItem(prefix+id,JSON.stringify(cell))}
  catch{local=false;if(!volatileWarned){volatileWarned=true;notify('浏览器存储受限，请另存星标 JSON')}}
 }
 function remember(id,on){
  id=resolve(id);fromLocal(id);
  const prev=cache.get(id);
  if(prev?.on===on)return false;
  const cell={on,t:Math.max(Date.now(),(prev?.t||0)+1)};
  cache.set(id,cell);store(id,cell);return true
 }
 function importBooks(){
  let changed=false;
  // Only fetch matching content from prior catalogues explicitly linked during publication.
  for(const link of cfg.imports||[]){
   for(const k of link.ids){
    const id=resolve(k);if(cache.has(id))continue;
    try{
     const old=JSON.parse(localStorage.getItem('fc3:'+link.book+':'+k)||'null');
     if(!old?.on)continue;
     if(fromLocal(id))changed=true;if(cache.has(id))continue;
     const mark={on:true,t:1};cache.set(id,mark);store(id,mark);changed=true
    }catch{}
   }
  }
  return changed
 }
 function legacyImport(){
  let changed=false;
  for(const key of legacy){
   let old;try{old=JSON.parse(localStorage.getItem(key)||'[]')}catch{continue}
   if(!Array.isArray(old))continue;
   for(const k of old){
    const id=sid(k);if(!id||cache.has(id))continue;
    if(fromLocal(id))changed=true;if(cache.has(id))continue;
    // Low priority seed. Explicit removals and recovered records take precedence.
    const mark={on:true,t:1};cache.set(id,mark);store(id,mark);changed=true
   }
  }
  return changed
 }
 function projectStars(){
  stars=new Set(data.filter(r=>isOn(sid(r.key))).map(r=>r.key))
 }
 function refresh(){
  projectStars();sync();
   overview();
  if(mode==='fav'&&!document.querySelector('#viewer[open],#comparison[open],#burst[open]'))draw();
  if($('options').open)refreshExport()
 }
 function openDB(){
  if(!dbp)dbp=new Promise((ok,fail)=>{
   let req=indexedDB.open('footage-catalog-v3-'+cfg.book,1);
   req.onupgradeneeded=()=>req.result.createObjectStore('book');
   req.onblocked=()=>fail(Error('备份库正在使用'));req.onerror=()=>fail(req.error);
   req.onsuccess=()=>{req.result.onversionchange=()=>{req.result.close();dbp=null};ok(req.result)}
  });
  return dbp
 }
 async function transaction(key,fn){
  const h=await openDB();
  return new Promise((ok,fail)=>{
   const tx=h.transaction('book',fn?'readwrite':'readonly'),s=tx.objectStore('book'),req=s.get(key);
   let val;
   req.onsuccess=()=>{try{val=fn?fn(req.result):req.result;if(fn)s.put(val,key)}catch(e){tx.abort();fail(e)}};
   tx.oncomplete=()=>ok(val);tx.onabort=()=>fail(tx.error||Error('备份中断'))
  })
 }
 function queueBackup(why,writeDisk=true){
  const delta=Object.fromEntries(cache);
  pipe=pipe.then(async()=>{
   let merged=false;
   backup=await transaction('history',raw=>{
    const before=raw||{live:{},history:[],days:[]},live={};
    for(const group of [before.live,delta]){
     for(const [k,v]of Object.entries(group||{})){
      if(!valid(k)||typeof v?.on!=='boolean'||!Number.isFinite(v.t))continue;
      const id=resolve(k);if(!live[id]||live[id].t<=v.t)live[id]=v
     }
    }
    const ids=Object.keys(live).filter(k=>live[k].on).sort(),previous=before.history[0];
    if((previous||ids.length)&&(!previous||previous.ids.length!==ids.length||previous.ids.some((k,i)=>k!==ids[i]))){
     const at=stamp(),record={at,ids,why};
     before.history=[record,...before.history].slice(0,30);
     const day=at.slice(0,10);
     if(!before.days.some(x=>x.at.slice(0,10)===day))before.days=[record,...before.days].slice(0,14)
    }
    return {live,history:before.history,days:before.days}
   });
   for(const [k,v]of Object.entries(backup.live)){
    if(accept(k,v)){merged=true;store(k,v)}
   }
   problem='';initialized=true;
   if(merged)refresh();
   overview();if($('options').open)status();
   if(writeDisk||merged)scheduleFolder()
  }).catch(()=>{problem='浏览器自动备份不可用，请下载 JSON 留存。';initialized=true;dbp=null;overview();if($('options').open)status();notify(problem)});
  return pipe
 }
 function change(ids,value,reason){
  const modified=[];
  for(let id of new Set(ids)){
   if(!id||!valid(id))continue;
   id=resolve(id);if(remember(id,value))modified.push([id,cache.get(id)])
  }
  if(!modified.length)refresh();
  if(modified.length){
   if(folder)folderMessage='文件夹备份待写入';
   refresh();io?.postMessage({changes:modified});queueBackup(reason)
  }
  return modified.length
 }
 function toggle(key){let id=sid(key);if(!id){notify('该素材未建星标索引，请重建目录');return}change([id],!stars.has(key),stars.has(key)?'取消星标':'添加星标')}
 function add(keys){const n=change(keys.map(sid),true,'批量加星');notify('新增 '+n+' 个星标')}
 function report(msg){$('notice').textContent=msg}
 function merge(ids){
  const roots=[...new Set(ids.filter(valid).map(resolve))];
  const n=change(roots,true,'合并备份');
  const elsewhere=roots.filter(k=>!allowed.has(k)).length;
  refreshExport();report('已合并，新增 '+n+' 个星标。'+(elsewhere?'其中 '+elsewhere+' 个暂未收录，已保留。':'')+'已有星标保持不变。')
 }
 function jsonBook(ids){
  return {format:'footage-stars',version:3,collection:cfg.book,savedAt:stamp(),count:ids.length,ids}
 }
 $('save').onclick=()=>download('素材星标_'+stamp().replace(/[:.]/g,'-')+'.json',JSON.stringify(jsonBook(all()),null,2),'application/json');
 $('load').onclick=()=>$('input').click();
 $('input').onchange=async e=>{
  try{
   const file=e.target.files[0];if(!file)return;
   const obj=JSON.parse((await file.text()).replace(/^\uFEFF/,''));
   if(obj.format==='footage-stars'&&obj.version===3&&Array.isArray(obj.ids)&&obj.ids.every(valid)){
    if(obj.collection!==cfg.book&&!obj.ids.some(k=>allowed.has(resolve(k))))throw Error();
    merge(obj.ids)
   }else if(cfg.libraries.includes(obj.library)&&Array.isArray(obj.keys)){
    let ids=obj.keys.map(sid).filter(Boolean);if(!ids.length&&obj.keys.length)throw Error();
    merge(ids);if(ids.length!==obj.keys.length)report($('notice').textContent+' 有 '+(obj.keys.length-ids.length)+' 条旧编号暂未匹配，请保留原备份。')
   }else throw Error()
  }catch{report('无法匹配这份备份。请选本素材库或关联页面导出的星标 JSON。')}
  finally{e.target.value=''}
 };
 function versions(){
  const list=new Map();for(const x of [...(backup?.history||[]),...(backup?.days||[])])list.set(x.at,x);
  return [...list.values()].sort((a,b)=>b.at.localeCompare(a.at))
 }
 $('restoreStars').onclick=()=>{let record=versions().find(x=>x.at===$('snapshots').value);if(record)merge(record.ids)};
 function overview(){
  const disk=folderMessage||(!initialized?'正在核对星标…':folder?'文件夹备份待核对':'未启用文件夹备份');
  stateLine.textContent='当前筛选内星标 '+filteredStars().length+' · 本页 '+stars.size+' · 全库 '+all().length+'　'+(problem||(!local?'浏览器存储受限，请另存 JSON。':disk));
 }
 function status(){
  overview();
  const n=filteredStars().length;
  $('outFav').textContent='本页全部星标 '+stars.size;
  scopeExport.hidden=n===stars.size;scopeExport.disabled=!n;
  scopeExport.textContent='筛选内星标 '+n;
  $('hubCount').textContent='当前筛选内 '+n+' · 本页 '+stars.size+' · 全库 '+all().length;
  $('storage').textContent=(local?'同一浏览器配置下的关联页面共享星标。':'浏览器本地存储受限，请另存 JSON。')+'合并只补回星标，保留当前选择。';
  const list=versions(),menu=$('snapshots'),previous=menu.value;
  menu.replaceChildren(...list.map(x=>new Option(display(x.at)+' · '+x.ids.length+' 个 · '+x.why,x.at)));
  if(list.some(x=>x.at===previous))menu.value=previous;
  if(!list.length)menu.add(new Option('暂无快照',''));
  $('restoreStars').disabled=menu.disabled=!list.length;
  $('autoState').textContent=problem||(!initialized?'正在核对历史星标…':(list.length?'最近保存于 '+display(list[0].at)+'。':'首次加星后自动保存。')+'保留最近 30 次变更及近 14 个有记录日期的快照。清除浏览器数据会移除本地记录。');
  $('folderPick').hidden=!window.showDirectoryPicker;
  $('folderPick').textContent=folder?'更换备份文件夹':'选择备份文件夹';
  $('folderOff').hidden=!folder;
  $('folderAuth').hidden=!folder||!folderMessage.includes('授权');
  $('folderState').textContent=folderMessage||(!window.showDirectoryPicker?'当前浏览器不支持文件夹写入，可下载 JSON。':folder?'已选择 '+folder.name:'可选。授权一次后，改动会自动写入专属子文件夹。建议选在素材目录外。')
 }
 async function readFolder(){
  try{folder=await transaction('folder');if(!folder){folderMessage='';return}
   const yes=await folder.handle.queryPermission({mode:'readwrite'});
   folderMessage=yes==='granted'?'已连接 '+folder.name:'请重新授权 '+folder.name+'，浏览器内备份仍独立运行。'
  }catch{folderMessage='无法读取文件夹权限，请重新选择。'}
 }
 async function flushFolder(){
  const run=async()=>{
   const saved=await transaction('folder');if(!saved)return;
   folder=saved;
   if(await saved.handle.queryPermission({mode:'readwrite'})!=='granted'){folderMessage='请重新授权 '+saved.name+'，浏览器内备份仍独立运行。';return}
   const latest=(await transaction('history'))?.history?.[0];
   if(!latest){folderMessage='已连接 '+saved.name+'，等待首次加星。';return}
   const body=JSON.stringify(jsonBook(latest.ids),null,2);
   const folderHandle=await saved.handle.getDirectoryHandle(saved.name,{create:true});
   for(const file of ['星标_'+latest.at.slice(0,10)+'.json','当前星标.json']){
    const f=await folderHandle.getFileHandle(file,{create:true}),out=await f.createWritable();
    try{await out.write(body);await out.close()}catch(e){try{await out.abort()}catch{}throw e}
   }
   folderMessage='已写入 '+saved.name+' · '+display(latest.at)+' · '+latest.ids.length+' 个星标'
  };
  try{if(navigator.locks)await navigator.locks.request(prefix+'disk',run);else await run()}
  catch{folderMessage='文件夹写入失败，请检查磁盘或重新授权。'}
  overview();if($('options').open)status()
 }
 function scheduleFolder(){if(!folder)return;clearTimeout(folderTimer);folderTimer=setTimeout(flushFolder,350)}
 $('folderPick').onclick=async()=>{
  try{
   const handle=await showDirectoryPicker({mode:'readwrite',id:'footage-star-backups'});
   const name='素材星标备份-'+crypto.randomUUID().slice(0,12);
   await handle.getDirectoryHandle(name,{create:true});
   folder=await transaction('folder',()=>({handle,name}));io?.postMessage({folder:true});await pipe;await flushFolder()
  }catch(e){if(e.name!=='AbortError'){folderMessage='未能连接文件夹，请检查写入权限或下载 JSON。';status()}}
 };
 $('folderOff').onclick=async()=>{
  clearTimeout(folderTimer);await transaction('folder',()=>null);folder=null;folderMessage='已停止写入，已生成的备份文件保留。';io?.postMessage({folder:true});status()
 };
 $('folderAuth').onclick=async()=>{
  if(!folder)return;
  try{if(await folder.handle.requestPermission({mode:'readwrite'})==='granted')await flushFolder()}catch{folderMessage='未能授权，请重新选择文件夹。';status()}
 };
 function scheduleRefresh(){
  clearTimeout(remoteTimer);remoteTimer=setTimeout(refresh,20);
  clearTimeout(archiveTimer);archiveTimer=setTimeout(()=>queueBackup('跨页同步',false),120)
 }
 function ingestLegacy(){
  if(legacyImport()){refresh();queueBackup('合并旧星标')}
 }
 function start(){
  for(const id of new Set([...allowed,...Object.keys(cfg.joins)]))fromLocal(id);
  const inherited=importBooks();const migrated=legacyImport()||inherited;projectStars();
  onlyNew=location.hash==='#new'&&!fresh.hidden;
  if(io)io.onmessage=async e=>{
   if(e.data?.folder){await readFolder();overview();if($('options').open)status();return}
   let changed=false;
   for(const [id,c]of e.data?.changes||[])if(accept(id,c))changed=true;
   if(changed)scheduleRefresh()
  };
  addEventListener('storage',e=>{
   if(legacy.has(e.key)){ingestLegacy();return}
   if(!e.key?.startsWith(prefix)||!e.newValue){
    if(e.key?.startsWith('fc3:')&&(cfg.imports||[]).some(o=>e.key.startsWith('fc3:'+o.book+':'))&&importBooks()){refresh();queueBackup('合并旧星标')}
    return
   }
   if(fromLocal(e.key.slice(prefix.length)))scheduleRefresh()
  });
  addEventListener('focus',()=>{ingestLegacy();let changed=false;for(const id of allowed)if(fromLocal(id))changed=true;if(changed)scheduleRefresh()});
  addEventListener('hashchange',()=>{if(location.hash==='#new'&&!fresh.hidden){reset();onlyNew=true;switchView(false);draw(true)}});
  addEventListener('pagehide',()=>{if(folder)flushFolder()});
  queueBackup(migrated?'合并旧星标':'打开素材库',migrated);
  readFolder().then(()=>{if(folder)pipe.then(scheduleFolder);overview();if($('options').open)status()})
 }
 return {start,status,reflect,isNew,toggle,add,favCount,inRecentGroup};
})();
