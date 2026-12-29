"""Stable, offline selection keys and portable UI for native or combined footage catalogues."""
import argparse, hashlib, json, re, uuid, sys
sys.dont_write_bytecode=True
import catalog_store as store
from pathlib import Path

def read_json(p):
    return json.loads(Path(p).read_text(encoding='utf-8-sig'))

def string(v):
    return json.dumps(v,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')

def atomic(path,body):
    store.atomic(path,body)

def payload(s):
    return json.JSONDecoder().raw_decode(s,s.index('const db=')+9)[0]

def content_id(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for data in iter(lambda:f.read(4194304),b''):
            h.update(data)
    return h.hexdigest()

def index_new():
    return dict(version=3,collection=uuid.uuid4().hex,keys={},cache={},joins={},libraries=[],seen=[],latest=[],label='',round=0)

def canonical(k,joins):
    seen=set()
    while k in joins:
        if k in seen:raise ValueError('星标映射成环')
        seen.add(k)
        k=joins[k]
    return k

def collect(index,dbs,baseline=None,label='',cache=None,verify=False):
    if index.get('version')!=3:raise ValueError('星标索引格式不匹配')
    keys=index['keys'];joins=index['joins']
    sources={};links=[];ids=set();prior=set()
    for db in dbs:
        if db['namespace'] not in index['libraries']:index['libraries'].append(db['namespace'])
        for r in db['data']:
            for q in [r,*r.get('others',[])]:
                key=q['key']
                p=Path(q['path'])
                if not q.get("missing"):
                    sources[(key,str(p))]=(p,q.get("digest"))
                ids.add(key)
                if key!=r['key']:links.append((r['key'],key))
        for a,b in db.get('aliasKeys',{}).items():
            if a!=b:links.append((b,a))
    for (key,_),(path,expected) in sources.items():
        try:
            st=path.stat()
            stamp=[st.st_size,st.st_mtime_ns]
            identity=[str(path),st.st_ctime_ns,st.st_dev,st.st_ino]
            rec=(cache or {}).get(key) or index['cache'].get(key)
            if rec and rec[:2]==stamp and rec[3:]==identity and not verify:
                digest=rec[2]
            else:
                digest=content_id(path)
                after=path.stat()
                if stamp!=[after.st_size,after.st_mtime_ns]:raise ValueError('原件在读取过程中变动，请重试 '+path.name)
            if not re.fullmatch('[0-9a-f]{64}',digest):raise ValueError('指纹格式不正确')
            if expected and expected!=digest:raise ValueError('原件已变更，请重新扫描 '+path.name)
            if key in keys and keys[key]!=digest:raise ValueError('原编号对应不同内容，需先核对，不覆盖星标索引 '+path.name)
            keys[key]=digest
            index['cache'][key]=stamp+[digest]+identity
        except OSError:
            if key not in keys:
                # An inaccessible item still has its legacy key. Reconcile once readable.
                continue
    for main,dup in links:
        if main in keys and dup in keys:
            a,b=canonical(keys[main],joins),canonical(keys[dup],joins)
            if a!=b:
                raise ValueError("副本与原件内容不同，未合并星标，请先核对来源 "+main+" / "+dup)
    def cid(key):return canonical(keys.get(key,'legacy-'+key),joins)
    for key in list(index.get('pending',[])):
        if key in keys:joins['legacy-'+key]=cid(key)
    index['pending']=sorted((set(index.get('pending',[]))|ids)-keys.keys())
    active={cid(k)for k in ids}
    old={canonical(k,joins)for k in index['seen']}
    if baseline is not None and not old:
        old.update(cid(k)for k in baseline)
    added=active-old
    if added:
        index['initial']=not bool(old)
        index['round']+=1
        index['latest']=sorted(added)
        index['label']=label or ('首次收录' if not old else '最近一次新增')
    else:index['latest']=sorted({canonical(k,joins)for k in index['latest']})
    index['seen']=sorted(old|active)
    return dict(version=3,book=index['collection'],imports=index.get('imports',[]),keys={k:cid(k)for k in sorted(set(keys)|set(index['pending']))},
                joins=joins,libraries=index['libraries'],latest=index['latest'],label=index['label'],initial=index.get('initial',index['label']=='首次收录'))

def adapt_scope(html):
    html=html.replace("tabs.get('fav').lastChild.textContent=stars.size;", "tabs.get('fav').lastChild.textContent=starHub.favCount();")
    html=html.replace("['group','同组','stack',r=>groups.get(r.group)?.length>1]", "['group','同组','stack',r=>onlyNew?starHub.inRecentGroup(r):groups.get(r.group)?.length>1]")
    return html.replace('function reset(all=true){onlyNew=false;', 'function reset(all=true){if(all)onlyNew=false;')

def enhance(html,conf):
    mark='const STAR_CONFIG='
    cfg=string(conf)
    if mark in html:
        pos=html.index(mark)+len(mark)
        _,end=json.JSONDecoder().raw_decode(html,pos)
        html=html[:pos]+cfg+html[end:]
        runtime=Path(__file__).with_name('star_ui.js').read_text('utf8')
        return adapt_scope(html[:html.index('/*STAR_RUNTIME*/')+len('/*STAR_RUNTIME*/')]+'\n'+runtime+'\n'+html[html.index('/*END_STAR_RUNTIME*/'):])
    def replace(a,b):
        nonlocal html
        if a not in html:raise ValueError('星标组件与模板不匹配 '+a[:60])
        html=html.replace(a,b,1)
    def block(start,stop,b):
        nonlocal html
        i=html.index(start);j=html.index(stop,i)
        html=html[:i]+b+'\n'+html[j:]
    replace('const {data,project}=db;', 'const {data,project}=db;\n'+mark+cfg+';')
    block('try{stars=new Set(JSON.parse(localStorage.getItem(storageKey)', 'const aliases=', 'let onlyNew=false;')
    block('function persist(){','function check(r){',"""function star(r){
  starHub.toggle(r.key)
}""")
    block("$('addStars').onclick=", "const vp=$('video')", """$('addStars').onclick=()=>starHub.add([...chosen]);""")
    block(" $('storage').textContent=", "$('export').onclick=", """ starHub.status()
}""")
    block("$('save').onclick=", "draw();sync()", '/*STAR_RUNTIME*/\n'+Path(__file__).with_name('star_ui.js').read_text('utf8')+'\n/*END_STAR_RUNTIME*/')
    replace('draw();sync()\n</script>',"starHub.start();draw();sync()\n</script>")
    replace("function reset(all=true){", "function reset(all=true){onlyNew=false;")
    replace("let t=button(label,()=>{", "let t=button(label,()=>{if(k==='all'&&onlyNew)reset();")
    replace("shown=data.filter(r=>pred(r)&&fits(r));","shown=data.filter(r=>(!onlyNew||starHub.isNew(r))&&pred(r)&&fits(r));starHub.reflect();")
    if 'if(db.standard)visible=arrange();' in html:
        replace("&&pred(r)&&fits(r));starHub.reflect();","&&pred(r)&&fits(r));")
        replace("if(db.standard)visible=arrange();","if(db.standard)visible=arrange();starHub.reflect();")
    replace("$('clear').hidden=!(", "$('clear').hidden=!(onlyNew||")
    replace("$('active').hidden=!tagFilters.length;", """$('active').hidden=!onlyNew&&!tagFilters.length;
 if(onlyNew)$('active').append(button((STAR_CONFIG.label||'本次新增')+' · 只看新增 ×',()=>{onlyNew=false;draw(true)},'tag'));""")
    replace("for(let [k,t] of tabs)press(t,k===mode);", "for(let [k,t] of tabs)press(t,k===mode&&!(onlyNew&&k==='all'));")
    # Groups must not reintroduce old records when only the newest batch was requested.
    html=html.replace('groups.get(r.group)||[]','(groups.get(r.group)||[]).filter(x=>!onlyNew||starHub.isNew(x))')
    html=html.replace('groups.get(cur.group)', '(groups.get(cur.group)||[]).filter(x=>!onlyNew||starHub.isNew(x))')
    html=html.replace("!\x28groups.get(r.group)?.length>1\x29", "!((groups.get(r.group)||[]).filter(x=>!onlyNew||starHub.isNew(x)).length>1)")
    replace('星标保存在当前浏览器，移动或清理目录前请先备份。','同一浏览器配置内的关联页面共享星标。导出菜单可恢复浏览器快照和启用文件夹备份。换浏览器或清理前请另存 JSON。')
    replace('<h3>备份挑选结果</h3>','<div class="hubLine"><h3>星标同步与备份</h3><small id="hubCount"></small></div>')
    replace('备份星标文件</button>','下载全部星标 JSON</button>')
    replace('合并已备份星标</button>','合并备份文件</button>')
    replace('<p id="notice" role="status"></p>',"""<div class="autoBox">
 <strong>浏览器自动备份</strong><p id="autoState" role="status"></p>
 <div class="row wrap"><select id="snapshots" aria-label="历史星标快照"></select><button id="restoreStars" class="btn">合并此快照</button></div>
 <strong>文件夹自动备份</strong><p id="folderState" role="status"></p>
 <div class="row wrap"><button id="folderPick" class="btn">选择备份文件夹</button><button id="folderAuth" class="btn" hidden>重新授权</button><button id="folderOff" class="link" hidden>停止写入</button></div>
 </div><p id="notice" role="status"></p>""")
    replace('</style>',"""#navline #fresh{font-weight:650;color:#07654f;padding-inline:5px}#fresh[aria-pressed=true]{background:#e8f5ef}#navline #fresh small{color:inherit}
 #navline #fresh[hidden],#options [hidden]{display:none!important}#navline{scrollbar-width:thin}
 #options{max-height:91dvh;overflow:auto}#options .head{position:sticky;top:0;z-index:1;background:white}
 #options .hubLine{display:flex;align-items:baseline;justify-content:space-between;flex-wrap:wrap;gap:6px}
 #options .inside{padding-top:7px}#options .inside p{font-size:13px;line-height:1.6;margin:9px 0}
 .autoBox{margin-top:17px;background:#f1f6f4;border-radius:12px;padding:13px 15px}
 .autoBox strong{display:block;font-size:14px}.autoBox .row+strong{margin-top:15px;padding-top:12px;border-top:1px solid #d9e5e0}
 #snapshots{max-width:100%;min-width:140px;flex:1}#options #notice{color:#0a614b;font-weight:600}#options .btn:disabled{opacity:.5}
 @media(max-width:720px){#navline{gap:12px}#options .inside{padding:4px 14px 14px}#options .btn{font-size:12px;padding:0 9px}#navline #fresh{padding-inline:0}}
 </style>""")
    return adapt_scope(html)

def from_page(html):
    c=json.JSONDecoder().raw_decode(html,html.index('const STAR_CONFIG=')+len('const STAR_CONFIG='))[0]
    index=index_new()
    index.update(collection=c['book'],imports=c.get('imports',[]),keys={k:v for k,v in c['keys'].items() if not v.startswith('legacy-')},
                 seen=list(set(c['keys'].values())),initial=c['initial'],joins=c['joins'],libraries=c['libraries'],latest=c['latest'],label=c['label'])
    return index

def recover(ledger,previous):
    if not Path(ledger).exists():atomic(ledger,string(from_page(previous)))

def bind(ledger,pages,*,baseline=None,label='',cache=None,verify=False,verified_aliases=None):
    """pages maps a Path to generated page text. Preflight all pages before publication."""
    ledger=store.ensure_managed(ledger)
    for f in pages:store.ensure_managed(f)
    index=read_json(ledger) if ledger.is_file() else index_new()
    dbs=[payload(t)for t in pages.values()]
    inputs=[from_page(t)for t in pages.values() if 'const STAR_CONFIG=' in t]
    if not index['seen'] and inputs:
        # Respect a pre-existing group first. With no explicit baseline, first association is an initial union.
        index=max(inputs,key=lambda t:len(t['seen']))
        if baseline is not None or len({z['collection'] for z in inputs})>1:
            index['seen']=[]
            index['latest']=[]
    extra={a['book']:set(a['ids']) for a in index.get('imports',[])}
    for other in inputs:
        if other['collection']!=index['collection']:
            extra.setdefault(other['collection'],set()).update(other['seen'])
        for rec in other.get('imports',[]):
            if rec['book']!=index['collection']:extra.setdefault(rec['book'],set()).update(rec['ids'])
        for name in other['libraries']:
            if name not in index['libraries']:index['libraries'].append(name)
        for key,id0 in other['keys'].items():
            known=index['keys'].get(key)
            if known and canonical(known,index['joins'])!=canonical(id0,index['joins']):
                raise ValueError('历史编号指向不同内容，未覆盖索引 '+key)
            index['keys'].setdefault(key,id0)
        for k,v in other['joins'].items():
            if k not in index['joins'] and canonical(v,index['joins'])!=k:index['joins'][k]=v
    for key,digest in (verified_aliases or {}).items():
        if index['keys'].setdefault(key,digest)!=digest:
            raise ValueError('旧副本编号冲突，请核对 '+key)
    index['imports']=[dict(book=k,ids=sorted(v))for k,v in extra.items() if k!=index['collection']]
    conf=collect(index,dbs,baseline,label,cache,verify)
    outputs={f:enhance(t,conf)for f,t in pages.items()}
    if not ledger.exists() or read_json(ledger)!=index:atomic(ledger,string(index))
    for f,t in outputs.items():atomic(f,t)
    return conf

if __name__=='__main__':
    ap=argparse.ArgumentParser(description='为关联页面更新共享星标和本轮新增范围')
    store.location_args(ap)
    ap.add_argument('ledger',type=Path)
    ap.add_argument('pages',nargs='+',type=Path)
    ap.add_argument('--label',default='')
    ap.add_argument('--verify',action='store_true')
    ap.add_argument('--previous',type=Path,help='首次关联时作为基准的旧页面')
    a=ap.parse_args()
    store.configure_args(ap,a)
    baseline=[r['key']for r in payload(a.previous.read_text('utf-8-sig'))['data']]if a.previous else None
    conf=bind(a.ledger,{p:p.read_text('utf-8-sig')for p in a.pages},baseline=baseline,label=a.label,verify=a.verify)
    print('已关联',len(a.pages),'页，最近一次新增',len(conf['latest']))
