"""Prepare local previews and render a catalogue from supplied annotations."""
from pathlib import Path
import argparse
import csv
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True
import catalog_store as store
import star_sync

from PIL import Image, ImageDraw, ImageFont, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
IMAGES = set("jpg jpeg jfif png webp heic heif avif tif tiff bmp gif dng arw nef cr2 cr3 raf rw2 orf".split())
MOVIES = set("mp4 mov m4v mkv avi mpg mpeg webm mts m2ts ts 3gp mxf wmv insv flv".split())
TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "catalog.html"


def write_file(path, data):
    store.atomic(path,data)


def dump(path, obj):
    write_file(path, json.dumps(obj, ensure_ascii=False, indent=2))


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def clock(t):
    h, r = divmod(round(t * 10), 36000)
    m, s = divmod(r, 600)
    return (f"{h:02d}:" if h else "") + f"{m:02d}:{s/10:04.1f}"


def ffmpeg():
    exe = os.environ.get("IMAGEIO_FFMPEG_EXE") or shutil.which("ffmpeg")
    if not exe:
        try:
            from imageio_ffmpeg import get_ffmpeg_exe
            exe = get_ffmpeg_exe()
        except (ImportError, RuntimeError):
            raise RuntimeError("缺少 FFmpeg。请设置 IMAGEIO_FFMPEG_EXE、将 ffmpeg 加入 PATH 或在当前 Python 环境安装 imageio-ffmpeg。")
    return exe


def run_ff(path, t=None, info=False):
    cmd = [ffmpeg(), "-hide_banner", "-nostdin", "-protocol_whitelist", "file,pipe"]
    if t is not None:
        cmd.extend(["-ss", f"{t:.3f}"])
    cmd.extend(["-threads","3","-i", str(path)])
    if not info:
        cmd.extend(["-map", "0:v:0", "-an", "-sn", "-frames:v", "1", "-vf",
                    "scale=1024:1024:force_original_aspect_ratio=decrease:force_divisible_by=2",
                    "-c:v", "mjpeg", "-q:v", "3", "-f", "image2pipe", "pipe:1"])
    proc = subprocess.run(cmd, capture_output=True, timeout=55,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    err = proc.stderr.decode("utf-8", "replace")
    if info:
        match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
        if not match or not re.search(r"Stream #.*?Video:", err):
            raise ValueError("无法读取视频时长或未找到画面")
        h, m, s = map(float, match.groups())
        duration = h * 3600 + m * 60 + s
        line = next((x for x in err.splitlines() if "Stream #" in x and "Video:" in x and "attached pic" not in x), "")
        if not line or duration <= 0:
            raise ValueError("没有带有效时长的视频轨")
        dims = re.search(r"(\d{2,6})x(\d{2,6})\b", line)
        fps = re.search(r"([\d.]+) fps", line)
        creation = re.search(r"creation_time\s*:\s*([\dT:.\-]+)", err)
        return dict(duration=duration, codec=line.split("Video: ")[1].split()[0].strip(","),
                    size=list(map(int,dims.groups())) if dims else [], fps=fps[1] if fps else "",
                    creation=creation[1] if creation else "")
    if proc.returncode or not proc.stdout:
        raise ValueError("画面解码失败 " + " ".join(err.strip().splitlines()[-2:])[:140])
    return proc.stdout


def probe(path, item):
    if item["type"] == "照片":
        try:
            with Image.open(path) as im:
                exif = im.getexif()
                size = list(im.size)
                if exif.get(274, 1) in (5,6,7,8):
                    size.reverse()
                item["size"] = size
                dt = exif.get_ifd(34665).get(36867) or exif.get(306)
                if dt:
                    item["taken"] = datetime.strptime(dt[:19],"%Y:%m:%d %H:%M:%S").isoformat(" ")
        except (OSError,ValueError,KeyError,TypeError,AttributeError,SyntaxError):
            pass
        return
    meta = run_ff(path,info=True)
    item.update(meta)
    for ext in (".LRF",".lrf"):
        alt=path.with_suffix(ext)
        if alt.is_file() and not alt.is_symlink():
            try:
                proxy=run_ff(alt,info=True)
                if abs(proxy["duration"]-item["duration"]) > .16:
                    continue
                if proxy["creation"] and meta["creation"]:
                    if abs((datetime.fromisoformat(meta["creation"])-datetime.fromisoformat(proxy["creation"])).total_seconds())>2:
                        continue
                if meta["size"] and proxy["size"]:
                    w,h=meta["size"]
                    x,y=proxy["size"]
                    if abs(w*y/(x*h)-1)>.03:
                        continue
                item["proxy"]=alt.name
                break
            except (ValueError, OSError, subprocess.TimeoutExpired):
                continue


def get_photo(path):
    try:
        with Image.open(path) as source:
            source.draft("RGB", (1280, 1280))
            img = ImageOps.exif_transpose(source)
            img.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=88)
            return buf.getvalue()
    except (OSError, ValueError):
        return run_ff(path)


def extract(dst, path, item, times):
    frames = item["frames"]
    for t in sorted({round(t, 3) for t in times}):
        if any(abs(f["time"] - t) < .001 for f in frames):
            continue
        try:
            if item.get("proxy"):
                try:
                    data = run_ff(path.with_name(item["proxy"]), t)
                except (ValueError, OSError, subprocess.TimeoutExpired):
                    data = run_ff(path, t)
            else:
                data = run_ff(path, t)
        except (ValueError, subprocess.TimeoutExpired) as e:
            item.setdefault("warnings", []).append(f"{clock(t)} {e}")
            continue
        n = max((f["n"] for f in frames), default=0) + 1
        name = f"previews/{item['key']}/{n:03}.jpg"
        write_file(dst / name, data)
        frames.append({"n": n, "time": t, "file": name})


def prepare(dst, path, item, count):
    (dst / "previews" / item["key"]).mkdir(parents=True, exist_ok=True)
    probe(path,item)
    if item["type"] == "照片":
        name = f"previews/{item['key']}/001.jpg"
        write_file(dst / name, get_photo(path))
        item["frames"] = [{"file": name, "n": 1, "time": None}]
        return
    duration = item["duration"]
    if duration <= 0:
        raise ValueError("视频时长无效")
    item["duration"] = duration
    n = count or min(30, max(4, 4 + math.ceil(duration / 7)))
    n = min(n, max(1, math.ceil(duration * 4)))
    edge = min(.6, duration * .075)
    times = [duration * .5] if n == 1 else [edge + (duration-2*edge) * i/(n-1) for i in range(n)]
    extract(dst, path, item, times)
    if not item["frames"]:
        raise ValueError("未能读取任何截图")


def fingerprint(path):
    """Hash on explicit scans. Windows can preserve every stat field across writes."""
    def stamp():
        st = path.stat()
        return [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_dev, st.st_ino]
    before = stamp()
    digest = star_sync.content_id(path)
    if before != stamp():
        raise ValueError("扫描期间原件有改动，请重试 "+str(path))
    return [before, digest]


def reconcile(dst, root, files, old, opts, checkpoint):
    """One row per content, with separate source locations and permanent annotation keys."""
    ledger = dst/"星标索引.json"
    saved = read(ledger) if ledger.exists() else {}
    keys = dict(saved.get("keys", {}))
    if not keys and (dst/"index.html").is_file():
        text = (dst/"index.html").read_text("utf-8-sig")
        if "const STAR_CONFIG=" in text:
            keys.update(star_sync.from_page(text)["keys"])
    previous = {}
    for item in old["items"]:
        digest = item.get("digest") or keys.get(item["key"])
        if digest:
            previous.setdefault(digest, []).append(item)
            keys[item["key"]] = digest
    partial = {}
    if checkpoint.is_file():
        progress = read(checkpoint)
        if progress.get("root")==str(root):
            for r in progress["items"]:
                if (r.get("digest") and not r.get("error") and not r.get("note")
                        and not r.get("missing") and r["frames"]
                        and all((checkpoint.parent/store.photo_path(f["file"])).is_file() for f in r["frames"])):
                    partial[r["digest"]] = r
    files_by_digest = {}
    cache = {}
    for i,(path, kind) in enumerate(files,1):
        rel = path.relative_to(root).as_posix()
        if i==1 or i%25==0:print("核对内容",i,"/",len(files),flush=True)
        stamp,digest = fingerprint(path)
        cache[rel] = [stamp,digest]
        files_by_digest.setdefault(digest, []).append((rel,kind))
    # Without an old fingerprint we cannot prove a match, even at the same path.
    unmatched = [r for r in old["items"] if r["key"] not in keys]
    for r in unmatched:r["identityPending"]=True
    items = []
    reserved = set(keys) | {r["key"] for r in unmatched}
    for digest,locations in files_by_digest.items():
        prior = previous.pop(digest,[])
        prior.sort(key=lambda r:(not bool(r.get("note")), bool(r.get("error")), r.get("id",0)))
        item = prior[0] if prior else partial.get(digest,{})
        names = dict(locations)
        rel = item.get("name") if item.get("name") in names else locations[0][0]
        if not item:
            key = digest[:12]
            i=0
            while key in reserved:
                i+=1
                key=hashlib.sha256(f"{digest}/{i}".encode()).hexdigest()[:12]
            item = dict(key=key,frames=[])
        reserved.add(item["key"])
        if item.get("name") and item["name"]!=rel:
            if not item.get("originalTime"):
                item["originalTime"]=list(capture(item))
            item["formerNames"]=sorted(set(item.get("formerNames",[])+[item["name"]]))
            item.pop("proxy",None)
            if item["type"]=="视频":item.pop("size",None)
        former=set(item.get("formerNames",[])+item.get("copies",[]))-set(names)
        if former:item["formerNames"]=sorted(former)
        else:item.pop("formerNames",None)
        if len(prior)>1:
            history=item.setdefault("merged",[])
            for other in prior[1:]:
                history.append(dict(digest=digest,**{k:other[k] for k in ("id","key","name","note") if k in other}))
                history.extend(other.get("merged",[]))
        kind=item.get("type",names[rel])
        if item.pop("error",None) and not item.get("note"):
            item["frames"]=[]
        item.pop("missing",None)
        stamp=cache[rel][0]
        item.update(name=rel,type=kind,digest=digest,bytes=stamp[0],
                    modified=datetime.fromtimestamp(stamp[1]/1e9).isoformat(" ",timespec="seconds"),
                    copies=[n for n in names if n!=rel])
        items.append(item)
    # Missing files stay in the manifest. Their published frames remain owned.
    for r in [*unmatched,*(r for group in previous.values() for r in group)]:
        r["missing"]=True
        if r.get("copies"):
            r["formerNames"]=sorted(set(r.get("formerNames",[])+r["copies"]))
        r["copies"]=[]
        if r["key"] in keys:r["digest"]=keys[r["key"]]
        items.append(r)
    return items,cache


def scan(dst, opts):
    root = opts.source.resolve(strict=True)
    if not root.is_dir() or root == store.home() or store.home() in root.parents:
        raise ValueError("请选择初筛目录以外的原片文件夹")
    manifest = dst / "catalog.json"
    if dst.exists() and not manifest.exists() and any(f.name!="星标索引.json" for f in dst.iterdir()):
        raise ValueError("目标不是空目录或已建的素材目录，请选一个新的输出目录")
    old = read(manifest) if manifest.exists() else {"root": str(root), "version": 1, "items": []}
    if old.get("version") != 1 or Path(old["root"]) != root:
        raise ValueError("此索引属于其他源目录或版本，请另选输出目录")
    dst.mkdir(parents=True, exist_ok=True)
    work = store.bucket(dst)
    work.mkdir(exist_ok=True,parents=True)
    checkpoint=work/"扫描进度.json"
    store.load_frames(old)
    db = {"root": str(root), "version": 1, "items": []}
    if "project" in old:
        db["project"] = old["project"]
    skipped = Counter()
    files = []
    def fail(e):
        raise e
    for folder, dirs, names in os.walk(root, onerror=fail, followlinks=False):
        p = Path(folder)
        # When the user selects their project root as the source, exclude all generated data.
        dirs[:] = sorted(d for d in dirs if (p/d).resolve() != store.home() and not (p/d).is_symlink()
                         and not getattr(p/d, "is_junction", lambda: False)())
        for name in sorted(names, key=str.casefold):
            path = p / name
            ext = path.suffix[1:].lower()
            if path.is_symlink() or not path.is_file():
                continue
            # Sony M4ROOT/THMBNL/CxxxxT01.JPG is a video companion, not an independent photo.
            if (ext in ("jpg","jpeg") and p.name.upper()=="THMBNL" and p.parent.name.upper()=="M4ROOT"
                    and re.fullmatch(r"C\d+T\d+\.JPE?G",name,re.I)
                    and (p.parent/"CLIP"/(re.split("T",path.stem,flags=re.I)[0]+".MP4")).is_file()):
                skipped["视频配套 JPG"]+=1
                continue
            if ext in MOVIES | IMAGES:
                files.append((path, "视频" if ext in MOVIES else "照片"))
            elif ext:
                skipped[ext] += 1
    if opts.limit:
        if len(old["items"]) > opts.limit:
            raise ValueError("不能用试跑数量截断已有目录，请使用新目录")
        groups = [[f for f in files if f[1] == kind] for kind in ("照片", "视频")]
        files = [g[i] for i in range(min(opts.limit, len(files))) for g in groups if i < len(g)][:opts.limit]
    if not files and not old["items"]:
        raise ValueError("未找到支持的文件。未识别的扩展名 " + ", ".join(sorted(skipped)))
    db["other_extensions"] = sorted(skipped)
    db["ignored"] = dict(skipped)
    db["items"],db["files"] = reconcile(dst,root,files,old,opts,checkpoint)
    dump(checkpoint, db)
    def task(pair):
        idx,rec=pair
        item=dict(rec)
        path=root/item["name"]
        if item.get("missing"):
            return idx,item
        try:
            if not item["frames"]:
                prepare(work,path,item,opts.frames)
            elif "size" not in item or (item.get("proxy") and not path.with_name(item["proxy"]).is_file()):
                item.pop("proxy",None)
                probe(path,item)
        except (OSError,ValueError,RuntimeError,subprocess.TimeoutExpired,Image.DecompressionBombError) as e:
            item["error"]=str(e)[:240]
        return idx,item
    # Only the main thread commits completed items. An interrupted scan can resume safely.
    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        for idx,item in pool.map(task,enumerate(db["items"])):
            db["items"][idx]=item
            if idx%10==0 or idx==len(db["items"])-1:
                dump(checkpoint,db)
                print(f"{idx+1}/{len(db['items'])}  {item['name']}",flush=True)
    return db


def frame_source(dst,db,r,f):
    rel=store.photo_path(f["file"])
    if rel.parts[1]!=r["key"]:raise ValueError("帧不属于当前素材")
    ready=store.plain(dst/rel)
    if ready.is_file():return ready
    p=store.plain(store.bucket(dst)/rel)
    if p.is_file():return p
    source=Path(db["root"])/r["name"]
    if r.get("missing") or not source.is_file():raise ValueError("恢复缺失的候选帧需要原件 "+str(source))
    if r["type"]=="照片":
        body=get_photo(source)
    else:
        alt=source.with_name(r["proxy"]) if r.get("proxy") else None
        try:body=run_ff(alt if alt and alt.is_file() else source, f["time"])
        except (OSError, ValueError,subprocess.TimeoutExpired):body=run_ff(source,f["time"])
    write_file(p,body)
    return p


def sheets(dst, db):
    pending = [r for r in db["items"] if "note" not in r and not r.get("missing") and not r.get("error") and r["frames"]]
    if not pending:
        print("没有待看预览。")
        return
    photos = pending[0]["type"] == "照片"
    group = [r for r in pending if r["type"] == pending[0]["type"]][:(9 if photos else 3)]
    tiles = []
    for r in group:
        print(r["key"], r["name"], "时长 " + clock(r["duration"]) if not photos else "", r.get("warnings",""))
        for f in sorted(r["frames"], key=lambda f: f["time"] or 0):
            label = r["key"] if photos else f"{r['key']}   #{f['n']}   {clock(f['time'])}"
            tiles.append((label, frame_source(dst,db,r,f)))
    font = ImageFont.load_default(size=18)
    for page, start in enumerate(range(0, len(tiles), 12), 1):
        chunk = tiles[start:start+12]
        canvas = Image.new("RGB", (3*440, math.ceil(len(chunk)/3)*336), "#13171c")
        pen = ImageDraw.Draw(canvas)
        for i, (label, name) in enumerate(chunk):
            x, y = i%3*440, i//3*336
            with Image.open(name) as im:
                im.thumbnail((432, 295))
                canvas.paste(im, (x+(440-im.width)//2, y+3+(295-im.height)//2))
            pen.text((x+10, y+302), label, fill="white", font=font)
        out = store.bucket(dst) / "图板" / f"review-{page}.jpg"
        out.parent.mkdir(exist_ok=True,parents=True)
        canvas.save(out, quality=91)
        print(out)


def annotate(db, notes):
    items = {r["key"]: r for r in db["items"]}
    if not isinstance(notes, list) or not notes:
        raise ValueError("标注文件需为非空 JSON 数组")
    seen = set()
    def valid(s):
        return isinstance(s, str) and bool(s.strip())
    def words(values):
        if not isinstance(values,list) or not all(map(valid,values)):
            raise ValueError("检索词应为非空文本组成的数组")
        return list(dict.fromkeys(" ".join(v.split()) for v in values))
    for note in notes:
        key = note["key"]
        if key in seen or key not in items:
            raise ValueError(f"{key} 编号重复或不存在")
        seen.add(key)
        r = items[key]
        if r.get("error") or r.get("missing") or not r["frames"]:
            raise ValueError(f"{key} 预览不可用")
        if not all(valid(note.get(k)) for k in ("title","category","scene","summary")):
            raise ValueError(f"{key} 需要标题、分类、场景和简介，无法辨认可写待核")
        tags = note.get("tags")
        if not isinstance(tags, list) or not tags or not all(map(valid,tags)):
            raise ValueError(f"{key} 需要标签数组")
        picks = note.get("picks", [])
        if not isinstance(picks, list) or (r["type"] == "视频") != bool(picks):
            raise ValueError(f"{key} 只有视频需要截图编号和说明")
        frames = {f["n"]:f for f in r["frames"]}
        terms = {}
        selected = []
        for pick in picks:
            if not isinstance(pick,list) or len(pick) not in (2,3):
                raise ValueError(f"{key} 每个画面需要帧号、描述和可选检索词")
            n,desc=pick[:2]
            if type(n) is not int or n not in frames or not valid(desc):
                raise ValueError(f"{key} 截图编号或说明错误")
            selected.append([n,desc.strip()])
            if len(pick)==3:
                terms[str(n)] = words(pick[2])
        picks=selected
        if len(set(n for n,_ in picks)) != len(picks):
            raise ValueError(f"{key} 截图重复")
        extra = {k:note[k].strip() for k in ("title","chapter","group","quality","scene")
                 if isinstance(note.get(k),str) and note[k].strip()}
        if terms:extra["terms"]=terms
        elif "terms" in note:
            if not isinstance(note["terms"],dict):raise ValueError("帧检索词格式不正确")
            extra["terms"]={str(n):words(note["terms"][str(n)]) for n,_ in picks if str(n) in note["terms"]}
        if note.get("keywords"):extra["keywords"]=words(note["keywords"])
        if note.get("date_uncertain") is True:extra["date_uncertain"]=True
        if "cover" in note:
            if note["cover"] not in [n for n,_ in picks]:
                raise ValueError(f"{key} 封面须选用已标注帧")
            extra["cover"]=note["cover"]
        if note.get("flip") is True:
            extra["flip"]=True
        if note.get("featured"):
            extra["featured"]=True
        if picks:extra.setdefault("cover",min(picks,key=lambda p:frames[p[0]]["time"])[0])
        r["note"] = dict(category=note["category"].strip(), summary=note["summary"].strip(), tags=words(tags),
                         picks=sorted(picks, key=lambda p: frames[p[0]]["time"]), **extra)


def protect(s):
    return "'" + s if str(s).lstrip().startswith(("=", "+", "-", "@")) else s


def capture(item):
    if item.get("originalTime"):return tuple(item["originalTime"])
    if item.get("taken"):
        return item["taken"],"EXIF"
    stem=Path(item["name"]).stem
    m=re.search(r"(?<!\d)((?:19|20)\d{6})[-_ ]?(\d{6})(?!\d)",stem)
    if m:
        try:
            return datetime.strptime("".join(m.groups()),"%Y%m%d%H%M%S").isoformat(" "),"文件名"
        except ValueError:
            pass
    if item.get("creation"):
        return item["creation"][:19].replace("T"," "),"媒体时间 UTC"
    return item.get("modified",""),"修改时间"


def assign_ids(db):
    used={q["id"] for r in db["items"] for q in r.get("merged",[]) if q.get("id")}
    for item in db["items"]:
        num=item.get("id")
        if not num or num in used:
            item.pop("id",None)
        else:
            used.add(num)
    for item in db["items"]:
        if "id" in item:
            continue
        match=re.search(r"(?:^|_)(\d{4})(?:_[A-Za-z]+)?$",Path(item["name"]).stem)
        if match:
            num=int(match[1])
            if num and num not in used:
                item["id"]=num
                used.add(num)
    num=1
    for item in db["items"]:
        if "id" not in item:
            while num in used:
                num+=1
            used.add(num)
            item["id"]=num


def thumb(dst,src):
    # Compact covers are loaded lazily.
    file=dst/src
    target=file.with_suffix(".thumb.jpg")
    if not target.exists() or target.stat().st_mtime_ns<file.stat().st_mtime_ns:
        with Image.open(file) as im:
            im.thumbnail((560,560),Image.Resampling.LANCZOS)
            buf=io.BytesIO()
            im.convert("RGB").save(buf,"JPEG",quality=83)
            write_file(target,buf.getvalue())
    return target.relative_to(dst).as_posix()


# A multi-page publisher can collect raw pages first, then bind them together.
RAW_PAGE=False

def check_sources(db):
    # Do not open a replacement under a stale path or reuse its old label.
    verified={}
    for item in db["items"]:
        if item.get("missing"):continue
        path=Path(db["root"])/item["name"]
        try:
            st=path.stat()
        except OSError:
            item["missing"]=True
            continue
        saved=db.get("files",{}).get(item["name"])
        if saved:
            stamp,digest=saved
            if stamp!=[st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_dev,st.st_ino] or digest!=item.get("digest"):
                raise ValueError("原件有变化，请先用 scan 核对 "+item["name"])
            verified[item["key"]]=[*stamp[:2],digest,str(path),*stamp[2:]]
    return verified

def render(dst, db, *, extra=False, verify=False):
    assign_ids(db)
    if not RAW_PAGE:
        verified=check_sources(db)
        old_assets=store.previous(dst)
        # Verify every required source before changing any active page.
        ready=[]
        for record in db['items']:
            frames=record["frames"]
            chosen={n for n,_ in record.get("note",{}).get("picks",[])}
            if frames and not chosen:chosen={frames[0]["n"]}
            if chosen-{f['n']for f in frames}:raise ValueError("选定时间点缺少帧编号")
            for f in frames:
                if f['n'] in chosen:
                    src=frame_source(dst,db,record,f)
                    ready.append((src,dst/store.photo_path(f["file"])))
        for source,target in ready:
            if source!=target:write_file(target,source.read_bytes())
    data=[]
    out=io.StringIO(newline="")
    writer=csv.writer(out)
    columns=["编号","素材","类型","状态","时间","时间来源","时段","标题","分类","场景","同组","中文简介","标签","时长秒","尺寸","截图时间与说明","原文件路径","备注","其他位置","检索词","内容指纹","历史编号"]
    writer.writerow(columns)
    csv_rows=[]
    for item in db["items"]:
        note=item.get("note",{})
        path=Path(db["root"])/item["name"]
        missing=bool(item.get("missing"))
        state="原片缺失" if missing else "读取失败" if item.get("error") else "已整理" if note else "待分析"
        frames={f["n"]:f for f in item["frames"]}
        picks=note.get("picks") or ([(next(iter(frames)),"")] if frames else [])
        cover=note.get("cover",item.get("cover"))
        shots=[]
        for n,desc in picks:
            f=frames[n]
            shots.append(dict(src=f["file"],n=n,sec=f["time"],t=clock(f["time"]) if f["time"] is not None else "",label=desc))
            if not RAW_PAGE:shots[-1]["terms"]=note.get("terms",{}).get(str(n),[])
        idx=next((j for j,x in enumerate(shots) if x["n"]==cover),0)
        small=thumb(dst,shots[idx]["src"]) if shots and note else (shots[0]["src"] if shots else "")
        taken,source=capture(item)
        if not RAW_PAGE and (note.get("date_uncertain") or item.get("date_uncertain") or source=="修改时间"):
            source+=" · 日期待核"
        size=item.get("size",[])
        if frames and not item.get("preview_size"):
            with Image.open(dst/shots[0]["src"]) as im:
                item["preview_size"]=list(im.size)
        w,h=item.get("preview_size",[0,0])
        vertical=h>w
        if w!=h and size and (size[1]>size[0])!=vertical:
            size=size[::-1]
        warn=" · ".join(filter(None,["旧记录身份待核" if item.get("identityPending") else "原片缺失，保留上次记录" if missing else "",item.get("error"),note.get("quality"),*item.get("warnings",[])]))
        group=note.get("group","")
        proxy=path.with_name(item["proxy"]).as_uri() if item.get("proxy") else ""
        title=note.get("title") or (note.get("summary","").split("。")[0][:22] if note else path.name)
        if item.get("error"):
            title="无法读取 · "+path.name
        row=dict(id=str(item["id"]).zfill(4),key=item["key"],name=path.name,rel=item["name"],type=item["type"],
                 state=state,cat=note.get("category",""),desc=note.get("summary",""),tags=note.get("tags",[]),
                 title=title,chapter=note.get("chapter") or taken[:10] or "未分时段",scene=note.get("scene",""),
                 group=group,featured=bool(note.get("featured")),flip=bool(note.get("flip")),cover=idx,thumb=small,shots=shots,
                 duration=item.get("duration",0),url=path.as_uri(),proxy=proxy,path=str(path),warn=warn,
                 vertical=vertical,size=" × ".join(map(str,size)),fps=item.get("fps",""),codec=item.get("codec",""),
                 taken=taken,source=source)
        other=[str(Path(db["root"])/n) for n in item.get("copies",[])]
        previous=[str(v["id"]).zfill(4) for v in item.get("merged",[]) if v.get("id")]
        keywords=list(dict.fromkeys([*note.get("keywords",[]),*(word for shot in shots for word in shot.get("terms",[]))]))
        if not RAW_PAGE:
            row.update(otherPaths=other,formerIds=previous,formerNames=item.get("formerNames",[]),
                       keywords=keywords,missing=missing,digest=item.get("digest",""))
            if missing:row.update(url="",proxy="")
        data.append(row)
        events=" | ".join(f"{x['t']} {x['label']}".strip() for x in shots if x["t"])
        csv_rows.append([protect(x) for x in [row["id"],item["name"],row["type"],state,taken,source,row["chapter"],
                         title,row["cat"],row["scene"],group,row["desc"],"、".join(row["tags"]),row["duration"] or "",
                          row["size"],events,str(path),warn," | ".join(other),"、".join(keywords),item.get("digest","")," | ".join(previous)]])
    writer.writerows(sorted(csv_rows,key=lambda r:(r[4],int(r[0]))))
    project=db.get("project",{})
    payload=dict(data=data,root=db["root"],project=project,ignored=db.get("ignored",{}),
                 namespace=hashlib.sha256(db["root"].encode()).hexdigest()[:16])
    if not RAW_PAGE:
        payload["standard"]=1
        payload["columns"]=columns
        payload["sourceCount"]=sum(1+len(r["otherPaths"]) for r in data if not r["missing"])
        payload["aliasKeys"]={v["key"]:r["key"] for r in db["items"] for v in r.get("merged",[])}
    raw=json.dumps(payload,ensure_ascii=False,separators=(",",":")).replace("<",r"\u003c")
    page=TEMPLATE.read_text(encoding="utf8").replace("/*__CATALOG__*/",raw)
    if not RAW_PAGE:
        used=store.assets(data)
        store.compact(db,used)
        ledger=dst/"星标索引.json"
        old=dst/"index.html"
        if not ledger.exists() and old.exists():
            # If only the manifest has survived, the original page/config can seed the ledger.
            previous=old.read_text(encoding="utf-8-sig")
            if "const STAR_CONFIG=" in previous:
                star_sync.recover(ledger,previous)
        aliases={v["key"]:v["digest"] for r in db["items"] for v in r.get("merged",[])
                 if v.get("digest") and v["digest"]==r.get("digest")}
        star_sync.bind(ledger,{old:page},label=db.get("pending_label",""),cache=verified,verify=verify,verified_aliases=aliases)
        db.pop("pending_label",None)
    else:
        write_file(dst/"index.html",page)
    write_file(dst/"catalog.csv",out.getvalue().encode("utf-8-sig"))
    dump(dst/"catalog.json",db)
    if not RAW_PAGE:
        store.release(dst,old_assets-used)
        try:store.finish(dst,db,extra)
        except OSError as error:print("正式库已发布，临时区稍后可直接清空",error)
        if store.library() in dst.parents:store.portal()
    if not RAW_PAGE:
        print("在位文件",payload["sourceCount"],"独立记录",len(data),"合并副本",sum(len(r["otherPaths"]) for r in data))
    print("  ".join(f"{s} {sum(r['state']==s for r in data)}" for s in ["已整理","待分析","读取失败","原片缺失"]))
    print("照片",sum(x["type"]=="照片" for x in data),"视频",sum(x["type"]=="视频" for x in data),
          "已选视频帧",sum(len(x["shots"]) for x in data if x["type"]=="视频" and x["state"]=="已整理"),
          "其他扩展名",db.get("ignored",db.get("other_extensions")))
    for row in data:
        if row["warn"]:
            print(row["id"],row["name"],row["warn"][:150])
    print(dst/"index.html")


def main():
    ap = argparse.ArgumentParser()
    store.location_args(ap)
    ap.add_argument("catalog", type=Path,help="本次选片库下的单个库名")
    ap.add_argument("--trial",action="store_true",help="在临时文件中试跑，不影响正式入口")
    sub = ap.add_subparsers(dest="op", required=True)
    scan_cmd = sub.add_parser("scan")
    scan_cmd.add_argument("source",type=Path)
    scan_cmd.add_argument("--label",help="新增批次的简短名称，不改变旧素材归属")
    scan_cmd.add_argument("--limit",type=int)
    scan_cmd.add_argument("--frames",type=int,default=0,help="新视频的初始取样数，已收录的视频用 extra 补帧")
    scan_cmd.add_argument("--verify",action="store_true",help="扫描后发布前，再次校验主路径的内容")
    scan_cmd.add_argument("--jobs",type=int,choices=range(1,9),default=2)
    sub.add_parser("paths")
    sub.add_parser("next")
    sub.add_parser("build")
    sub.add_parser("project").add_argument("settings",type=Path)
    sub.add_parser("add").add_argument("notes",type=Path)
    extra = sub.add_parser("extra")
    extra.add_argument("key")
    extra.add_argument("seconds", type=float,nargs="+")
    opts = ap.parse_args()
    store.configure_args(ap,opts)
    trial=opts.trial or getattr(opts,"limit",None) is not None
    dst,_ = store.location(opts.catalog,trial)
    scratch=store.bucket(dst)
    if opts.op=="paths":
        print(json.dumps({"root":str(store.home()),"out":str(dst),"temp":str(scratch)},ensure_ascii=False))
        return
    if dst.exists() and (dst/"index.html").exists() and not (dst/"catalog.json").exists():
        raise ValueError("此目录已有自定义主页，使用原库的重建入口或另选库名")
    if (dst/"index.html").exists():
        current=(dst/"index.html").read_text("utf-8-sig")
        page=star_sync.payload(current)
        if ("multi" in page or any("origins" in r for r in page["data"]) or
                ("const STAR_CONFIG=" in current and len(star_sync.from_page(current)["libraries"])>1)):
            raise ValueError("此目录是联看项目，使用原库的重建入口，避免覆盖共享配置")
    if trial:print("试跑目录",dst)
    manifest = dst / "catalog.json"
    if opts.op == "scan":
        if (opts.limit is not None and opts.limit < 1) or opts.frames < 0:
            ap.error("请指定正数")
        db = scan(dst, opts)
        if opts.label:db["pending_label"]=opts.label
    else:
        db = store.load_frames(read(manifest))
        check_sources(db)
    if opts.op != "scan" and not db.get("items"):
        raise ValueError("索引没有素材")
    if opts.op == "project":
        conf=read(opts.settings)
        if not isinstance(conf,dict) or not isinstance(conf.get("title",""),str):
            raise ValueError("项目配置应为包含 title 的对象")
        aliases=conf.get("aliases",[])
        if not isinstance(aliases,list) or any(not isinstance(g,list) or not g or not all(isinstance(a,str) and a.strip() for a in g) for g in aliases):
            raise ValueError("aliases 应为同义词数组的列表")
        chapters=conf.get("chapters",[])
        if not isinstance(chapters,list) or not all(isinstance(rec,dict) and isinstance(rec.get("name"),str) for rec in chapters):
            raise ValueError("chapters 应包含带 name 的时段记录")
        db["project"]=conf
    if opts.op == "next":
        return sheets(dst, db)
    if opts.op == "add":
        annotate(db, read(opts.notes))
    if opts.op == "extra":
        r = next((x for x in db["items"] if x["key"]==opts.key), None)
        if not r or r.get("missing") or not r.get("duration") or any(not 0<=t<r["duration"] for t in opts.seconds):
            raise ValueError("视频编号或时间不对")
        extract(scratch, Path(db["root"])/r["name"], r, opts.seconds)
        for f in r["frames"]:
            print(f["n"],clock(f["time"]),frame_source(dst,db,r,f))
    render(dst, db, extra=opts.op=="extra",verify=getattr(opts,"verify",False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as e:
        sys.exit(f"未完成：{e}")
