"""One catalogue home per project or explicitly chosen output directory."""
from pathlib import Path
import os, re, tempfile, html, json, stat

_root = None
_no_location = "没有当前项目时，请先让用户指定素材初筛的保存目录。未创建任何文件。"

def location_args(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--project-root", type=Path, help="当前会话绑定的项目根目录，在其中使用「素材初筛」")
    group.add_argument("--output-root", type=Path, help="用户明确指定的初筛目录，直接在其中使用「选片库」和「临时文件」")

def configure(*, project_root=None, output_root=None):
    """The caller knows the session context. Never infer a project from the shell."""
    global _root
    _root = None
    if project_root is None and output_root is None:
        raise ValueError(_no_location)
    if project_root is not None and output_root is not None:
        raise ValueError("请只传一个位置")
    path = Path(project_root if project_root is not None else output_root)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("请用项目或指定目录的绝对路径")
    if project_root is not None:
        if not path.is_dir():
            raise ValueError("会话项目目录不存在或不可访问，请核对 "+str(path))
        path = path.resolve(strict=True) / "素材初筛"
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("项目内的素材初筛目录是链接，请核对实际保存位置")
    if path.exists() and not path.is_dir():
        raise ValueError("保存位置不是目录 "+str(path))
    _root = path.resolve()
    return _root

def configure_args(parser, opts):
    try:
        return configure(project_root=opts.project_root,output_root=opts.output_root)
    except (OSError, ValueError) as e:
        parser.error(str(e))

def home():
    if _root is None:
        raise ValueError(_no_location)
    return _root

def library():
    return home()/"选片库"

def temporary():
    return home()/"临时文件"

def plain(path):
    """Reject links before moving or replacing a generated file."""
    path=Path(path).absolute()
    if '..' in path.parts:
        raise ValueError("路径越界 "+str(path))
    for p in [path,*path.parents]:
        if p==home():
            break
        try:
            info=p.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
            raise ValueError("生成路径不能经过链接或联接 "+str(p))
    return path

def location(name,trial=False):
    p=Path(name)
    label=p.name
    if not label or label in ('.','..') or re.search(r'[<>:"/\\|?*\x00-\x1f]|[ .]$',label) or p.is_reserved():
        raise ValueError("需要有效的库名")
    if p!=Path(label) and not (p.is_absolute() and p.parent==library()):
        raise ValueError("请使用库名或选片库下的直属目录 "+str(library()))
    work=plain(temporary()/label)
    dst=plain(work/'试跑' if trial else library()/label)
    return dst,work

def ensure_managed(path):
    p=Path(path).absolute()
    if library() not in p.parents and temporary() not in p.parents:
        raise ValueError("请使用本次选定的初筛目录 "+str(home()))
    return plain(p)

def atomic(path,data):
    """Write away from the live tree, commit by same-volume atomic replacement."""
    path=ensure_managed(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    scratch=plain(temporary()/'_写入')
    scratch.mkdir(parents=True,exist_ok=True)
    pending=None
    try:
        with tempfile.NamedTemporaryFile(dir=scratch,delete=False) as stream:
            pending=Path(stream.name)
            stream.write(data if isinstance(data,bytes) else data.encode('utf-8'))
        os.replace(pending,path)
    finally:
        if pending:pending.unlink(missing_ok=True)

def bucket(dst):
    dst=ensure_managed(dst)
    if temporary() in dst.parents:
        return plain(dst.parent/'试跑过程')
    return plain(temporary()/dst.relative_to(library()))

def photo_path(value):
    if not re.fullmatch(r'previews/[0-9a-f]{12}/[0-9]+(?:\.thumb)?\.jpg',value):
        raise ValueError("预览路径不正确 "+str(value))
    return Path(value)

def load_frames(db):
    # Only selected image files are published. A list of sampling times allows
    # candidate frames to be regenerated from source after scratch deletion.
    for r in db["items"]:
        for n,sec in r.pop('sampleTimes',[]):
            r["frames"].append(dict(n=n,time=sec,file=f"previews/{r['key']}/{n:03}.jpg"))
        r["frames"].sort(key=lambda x:x['n'])
    return db

def compact(db,used):
    for r in db['items']:
        missing=[[f['n'],f['time']]for f in r['frames'] if f['file'] not in used]
        if missing:r['sampleTimes']=missing
        else:r.pop('sampleTimes',None)
        r['frames']=[f for f in r['frames']if f['file'] in used]
    return db

def assets(rows):
    return {f for r in rows for f in [r['thumb'],*(s['src']for s in r['shots'])] if f}

def previous(dst):
    page=dst/'index.html'
    if not page.is_file():return set()
    text=page.read_text('utf-8-sig')
    data=json.JSONDecoder().raw_decode(text,text.index('const db=')+9)[0]
    return assets(data['data'])

def release(dst,unused):
    # Retire only exact image names previously owned by this generated page.
    for rel in unused:
        f=plain(dst/photo_path(rel))
        if not f.is_file():continue
        try:
            f.unlink()
            if not any(f.parent.iterdir()):f.parent.rmdir()
        except OSError:
            print("预览文件正被使用，未移除",f)

def portal():
    links=[]
    root=plain(library())
    root.mkdir(exist_ok=True,parents=True)
    for folder in sorted(root.iterdir(),key=lambda x:x.name.casefold()):
        if not folder.is_dir() or not (folder/'index.html').is_file():continue
        plain(folder/'index.html')
        label=html.escape(folder.name)
        href=html.escape((folder/'index.html').relative_to(root).as_posix().replace('%','%25').replace('#','%23'))
        links.append(f'<a href="{href}"><span>{label}</span><b>打开 ›</b></a>')
    page="""<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>素材初筛 · 选片库</title><style>
*{box-sizing:border-box}body{font:16px/1.6 "Microsoft YaHei",sans-serif;margin:auto;background:#f4f7f5;color:#18382e;max-width:830px;padding:9vh 6vw}h1{font-size:30px;letter-spacing:1px;margin:0 0 28px}
a{background:white;color:inherit;display:flex;align-items:center;gap:20px;justify-content:space-between;border:1px solid #dbe5df;border-radius:14px;padding:20px 22px;text-decoration:none;margin-bottom:12px;font-weight:600}a:hover,a:focus{border-color:#19725b;background:#fafffd}b{color:#04614d;white-space:nowrap;font-size:14px}span{overflow-wrap:anywhere}
</style><h1>选片库</h1>"""+'\n'.join(links)+'</html>'
    path=root/'index.html'
    if not path.exists() or path.read_text('utf-8-sig')!=page:atomic(path,page)


def finish(dst,db,extra=False):
    """Keep only unfinished candidates in scratch. Never touch notes or user exports."""
    scratch=bucket(dst)
    (scratch/"扫描进度.json").unlink(missing_ok=True)
    if extra:return
    records={r["key"]:r for r in db["items"]}
    owned=plain(scratch/"previews")
    if owned.is_dir():
        for folder in owned.iterdir():
            if not re.fullmatch("[0-9a-f]{12}",folder.name) or not plain(folder).is_dir():continue
            row=records.get(folder.name)
            published=set() if row is None else {Path(f['file']).name for f in row['frames']}
            for f in folder.iterdir():
                if (not row or row.get("note") or f.name in published) and re.fullmatch(r"[0-9]+[.]jpg",f.name):
                    plain(f).unlink(missing_ok=True)
            if not any(folder.iterdir()):folder.rmdir()
    if all(r.get("note") or r.get("error") for r in db['items']):
        boards=plain(scratch/'图板')
        if boards.is_dir():
            for f in boards.iterdir():
                if re.fullmatch(r"review-[0-9]+[.]jpg",f.name):plain(f).unlink(missing_ok=True)
