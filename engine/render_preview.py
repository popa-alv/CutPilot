"""Canonical CutPilot picture, PCM, MP4 and QA renderer."""
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
from bisect import bisect_right
from contextlib import contextmanager
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from studio_model import (
    FFMPEG, FFPROBE, NODE, VERSION, ROOT, FULL, FPS, SR, SAMPLES, TICKS, FRAME_TICKS, GRADE, KEY_CHANNELS,
    atomic_write, compile_timeline, configuration, contained, digest, media_manifest, media_path,
    project_parser, project_path, quant, stable,
)
from studio_paths import ENGINE_ROOT, WEB_ROOT
from studio_title import template_stamp, title_cache, title_index


class RenderCanceled(RuntimeError):
    pass

W, H = FULL["w"], FULL["h"]
COLOR = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
BT709_SETPARAMS = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
AVC_COLOR = "h264_metadata=video_full_range_flag=0:colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1"
ARTIFACTS = "output/studio-v3"
MP4_LATEST = f"{ARTIFACTS}/latest-mp4.json"
LEGACY_MP4 = "output/preview.mp4"
LEGACY_QA = "qa/qa_sheet_3x3.png"
CACHE = "output/.studio-cache"
RENDER_LOCK = threading.RLock()
LOW_PRIORITY = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
_ENCODER_CACHE = None


def video_encode_args():
    global _ENCODER_CACHE
    if _ENCODER_CACHE is not None:
        return list(_ENCODER_CACHE)
    try:
        probe_res = subprocess.run(
            [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             "testsrc=duration=0.1:size=320x180:rate=30", "-c:v", "h264_amf", "-f", "null", "-"],
            capture_output=True, check=False, creationflags=LOW_PRIORITY,
        )
        if probe_res.returncode == 0:
            _ENCODER_CACHE = ("-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "18", "-qp_p", "18", "-qp_b", "20")
            return list(_ENCODER_CACHE)
    except OSError:
        pass
    _ENCODER_CACHE = ("-c:v", "libx264", "-preset", "fast", "-crf", "15", "-threads", "2")
    return list(_ENCODER_CACHE)


def command(args, cwd, **options):
    args = [str(a) for a in args]
    if len(subprocess.list2cmdline(args).encode("utf-16-le")) > 48000:
        raise RuntimeError("Encoded command line exceeds its process budget")
    if LOW_PRIORITY and "creationflags" not in options:
        options["creationflags"] = LOW_PRIORITY
    result = subprocess.run(args, cwd=cwd, check=False, **options)
    if result.returncode:
        details = getattr(result,"stderr",b"") or b""
        if isinstance(details,bytes):
            details = details.decode("utf-8","replace")
        raise RuntimeError(f"{Path(args[0]).name} failed ({result.returncode})\n{details[-5000:]}")
    return result


def ff(args, cwd, **options):
    return command([FFMPEG,"-hide_banner","-loglevel","error","-nostdin","-y","-filter_threads","2",
                    "-filter_complex_threads","2",*args],cwd,stderr=subprocess.PIPE,**options)


def graph_filter(cwd, expressions):
    graph = cwd / "graph.ffscript"
    graph.write_text(";\n".join(expressions),encoding="utf-8")
    return ["-/filter_complex",graph]


def decimal(n):
    return f"{n:.12f}".rstrip("0").rstrip(".") or "0"


def progress_at(n,d):
    return f"clip(({n})/{d},0,1)"


def default_mp4_rel(cfg):
    slug = (cfg.get("meta") or {}).get("slug") or "video"
    return f"output/{slug}_preview.mp4"


def revision_key(cfg, media):
    stamp = [digest((ENGINE_ROOT / p).read_bytes()) for p in ("studio_model.py", "render_preview.py", "gen_overlays.mjs", "web/studio-core.js")]
    if any(item["type"] == "hfTitle" for item in cfg["freeElements"]):
        stamp += [template_stamp(), digest((ENGINE_ROOT / "studio_title.py").read_bytes())]
    cfg_for_hash = {k: v for k, v in cfg.items() if k not in ("ui", "workArea")}
    return digest(stable({"config": cfg_for_hash, "media": media, "renderer": VERSION, "code": stamp}))


def signature(value):
    return digest(stable(value))[:32]


def media_signature(root,asset,info):
    return dict(asset=asset,**info,version=VERSION)


@contextmanager
def workspace(root, area=CACHE):
    base = contained(root,area)
    base.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="job-",dir=base,ignore_cleanup_errors=True) as directory:
        yield Path(directory)


def from_cache(root,kind,key,extension,produce):
    dest = contained(root,f"{CACHE}/{kind}/{key}.{extension}")
    if dest.is_file():
        return dest
    with RENDER_LOCK:
        if not dest.is_file():
            with workspace(root) as job:
                staged = job / ("stage."+extension)
                produce(job,staged)
                dest.parent.mkdir(parents=True,exist_ok=True)
                os.replace(staged,dest)
    return dest


def tick_sample(tick):
    return quant(Fraction(tick,125))


def tempo(speed):
    if speed == 1:
        return []
    filters = []
    rem = float(speed)
    while rem < 0.5:
        filters.append("atempo=0.5")
        rem *= 2.0
    while rem > 2.0:
        filters.append("atempo=2.0")
        rem /= 2.0
    filters.append(f"atempo={decimal(rem)}")
    return filters


def retime_id(video,segment,media):
    parent = {k:v for k,v in segment["retime"].items() if k!="offsetFrame"}
    return "game-"+signature(dict(video=video,media=media[video],speed=segment["speed"],parent=parent,version=VERSION))


def prepare_pcm(root,asset,media,segment=None):
    info = media[asset]
    result_id = retime_id(asset,segment,media) if segment else signature(media_signature(root,asset,info))
    def write(job,dest):
        af = ["aresample=48000","aformat=sample_fmts=flt:channel_layouts=stereo"]
        if segment:
            parent = segment["retime"]
            length = parent["lengthFrames"]*SAMPLES
            if info["audioStream"] is None:
                ff(["-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-af",f"atrim=end_sample={length}",
                    "-c:a","pcm_f32le",dest],job)
                return
            a,b = map(tick_sample,(parent["startTick"],parent["endTick"]))
            af.extend([f"atrim=start_sample={a}:end_sample={b}","asetpts=N/SR/TB",*tempo(segment["speed"]),
                       f"apad=whole_len={length}",f"atrim=end_sample={length}","asetpts=N/SR/TB"])
        ff(["-i",media_path(root,asset),"-map",f"0:{info['audioStream']}","-af",",".join(af),
            "-c:a","pcm_f32le","-ac","2","-ar",str(SR),dest],job)
    return from_cache(root,"pcm",result_id,"wav",write)


def envelope(length,fade_in,fade_out,offset=0):
    index=f"(n+{offset})"
    terms=[]
    if fade_in:
        terms.append(f"clip({index}/{fade_in},0,1)")
    if fade_out:
        terms.append(f"clip(({length}-{index})/{fade_out},0,1)")
    return terms


def fade_filter(gain,terms):
    gain=decimal(gain)
    if not terms:
        return f"volume={gain}"
    coeff="*".join([gain,*terms])
    return f"aeval=exprs='val(0)*{coeff}|val(1)*{coeff}':c=stereo"


def mix_audio(root,cfg,media,timeline,dest,job):
    tracks=cfg["audio"]["tracks"]
    clip_index={c["id"]:c for t in tracks.values() for c in t["clips"]}
    segments={s["id"]:s for s in cfg["segments"]}
    groups={}
    for p in timeline["audio"]:
        if p["enabled"]:
            groups.setdefault((p["track"],p["run"]),[]).append(p)
    inputs, graph, within = [], [], {}
    clip_inputs={}
    for group,items in groups.items():
        for p in items:
            segment=segments.get(p["segmentId"])
            path=prepare_pcm(root,segment["source"] if segment else p["file"],media,segment)
            clip_inputs.setdefault(path,[]).append(p)
    for idx,(path,items) in enumerate(clip_inputs.items()):
        inputs.extend(["-i",path])
        labels=[f"ai{idx}_{i}" for i in range(len(items))]
        if len(labels)>1:
            graph.append(f"[{idx}:a]asplit={len(labels)}"+"".join(f"[{l}]" for l in labels))
        else:
            labels=[f"{idx}:a"]
        for label,p in zip(labels,items):
            group=(p["track"],p["run"])
            raw=clip_index[p["id"]]
            out=f"clip{idx}_{len(graph)}"
            local=p["start"]-(timeline["runs"][p["run"]]["start"]*SAMPLES if p["run"] is not None else 0)
            length=p["end"]-p["start"]
            start=raw["sourceSample"]
            gain=raw["volume"]*segments.get(p["segmentId"],{}).get("volume",1)
            amp=fade_filter(gain,envelope(raw["window"]["length"],raw["fadeIn"],raw["fadeOut"],raw["window"]["offset"]))
            graph.append(f"[{label}]atrim=start_sample={start}:end_sample={start+length},asetpts=N/SR/TB,{amp},"
                         f"adelay={local}S:all=1[{out}]")
            within.setdefault(group,[]).append(out)
    def bus(labels,n,out):
        bed=out+"bed"
        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=end_sample={n},aformat=sample_fmts=flt[{bed}]")
        if not labels:
            graph.append(f"[{bed}]anull[{out}]")
            return
        sources="".join(f"[{l}]" for l in [bed,*labels])
        graph.append(f"{sources}amix=inputs={len(labels)+1}:duration=first:normalize=0:dropout_transition=0[{out}]")
    total=timeline["samples"]
    last=None
    for i,r in enumerate(timeline["runs"]):
        label=f"run{i}"
        bus(within.get(("game",i),[]),r["length"]*SAMPLES,label)
        if last:
            overlap=timeline["runs"][i-1]["overlap"]*SAMPLES
            effect=f"acrossfade=ns={overlap}:c1=tri:c2=tri:o=1" if overlap else "concat=n=2:v=0:a=1"
            graph.append(f"[{last}][{label}]{effect}[joined{i}]")
            label=f"joined{i}"
        last=label
    branches=[]
    for key in ("game","bgm","sfx"):
        label=last if key=="game" else key
        if key!="game":
            bus(within.get((key,None),[]),total,key)
        track=tracks[key]
        gain=fade_filter(track["volume"],envelope(total,min(total//2,track["fadeIn"]),min(total//2,track["fadeOut"])))
        graph.append(f"[{label}]{gain}[mix{key}]")
        branches.append(f"mix{key}")
    bus(branches,total,"master")
    graph.append(f"[master]atrim=end_sample={total},asetpts=N/SR/TB,aeval=exprs='clip(val(0),-1,1)|clip(val(1),-1,1)':c=stereo[a]")
    ff([*inputs,*graph_filter(job,graph),"-map","[a]","-c:a","pcm_f32le",dest],job)
    result=probe(dest,job)["streams"][0]
    if result.get("duration_ts")!=total or result.get("sample_rate")!="48000" or result.get("channels")!=2:
        raise RuntimeError("The PCM mix did not produce the compiled sample count")


def get_mix(root,cfg,media,timeline=None):
    timeline=timeline or compile_timeline(cfg)
    key=revision_key(cfg,media)
    return from_cache(root,"mix",key,"wav",lambda job,dest:mix_audio(root,cfg,media,timeline,dest,job))


def probe(path,job):
    result=command([FFPROBE,"-v","error","-show_streams","-of","json",path],job,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    return json.loads(result.stdout)


def animated_grade(s):
    return bool(s["grade"]["blur"] or s["grade"]["light"] or GRADE.keys() & s.get("keyframes",{}).keys())


def picture_filters(s,info):
    r=s["retime"]
    a,b=r["startTick"],r["endTick"]
    step=2000*quant(Fraction(str(s["speed"]))*100)
    i,j=a//FRAME_TICKS,(b-1)//FRAME_TICKS+1
    offset=r["offsetFrame"]
    color=info["color"]
    matrix=color.get("color_space","bt709")
    primaries=color.get("color_primaries","bt709")
    trc=color.get("color_transfer","bt709")
    value_range={"tv":"tv","pc":"pc"}.get(color.get("color_range"),"tv")
    filters=[
        f"trim=start_frame={i}:end_frame={j}",
        "tpad=stop_mode=clone:stop=2","settb=1/30",
        f"setpts=ceil((PTS*{FRAME_TICKS}-{a})/{step})",
        "fps=30:start_time=0:round=near","tpad=stop_mode=clone:stop_duration=1",
        f"trim=end_frame={r['lengthFrames']}",
        f"trim=start_frame={offset}:end_frame={offset+s['frameCount']}","settb=1/30","setpts=N",
        (f"colorspace=ispace={matrix}:iprimaries={primaries}:itrc={trc}:irange={value_range}:"
         "space=bt709:primaries=bt709:trc=bt709:range=tv:format=yuv444p"),"setsar=1"
    ]
    g=s["grade"]
    custom=animated_grade(s)
    if not custom and (g["brightness"],g["contrast"],g["saturation"])!=(0,1,1):
        filters.append(f"eq=brightness={decimal(g['brightness'])}:contrast={decimal(g['contrast'])}:saturation={decimal(g['saturation'])}:gamma=1")
    if not custom and g["vignette"]:
        filters.append(f"vignette=angle=PI*{decimal(g['vignette'])}/4:x0=w/2:y0=h/2:mode=forward:eval=init:dither=0:aspect=1")
    z=s["zoomPan"]
    if z["enabled"] and any((z[k]!=dict(x=0,y=0,w=1,h=1)) for k in ("startBox","endBox")):
        motion=s["motionWindow"]
        u=progress_at(f"N+{motion['offset']}",max(1,motion["length"]-1))
        x,y,w,h=[f"({decimal(z['startBox'][k])}+({decimal(z['endBox'][k]-z['startBox'][k])})*{u})" for k in ("x","y","w","h")]
        sx=f"clip(W*{x}+(X+.5)*{w}-.5,0,W-1)"
        sy=f"clip(H*{y}+(Y+.5)*{h}-.5,0,H-1)"
        filters.extend(["format=gbrp","geq=" + ":".join(f"{c}='{c}({sx},{sy})'" for c in "rgb")+":interpolation=bilinear"])
    return filters


def curve(e,t):
    if e=="ease-out":
        return 1-(1-t)**3
    if e=="ease-in-out":
        return t*t*(3-2*t)
    if e=="punch":
        return 1+2.7*(t-1)**3+1.7*(t-1)**2
    return t


def sample(keys,name,frame,default,limits=None):
    track=keys.get(name)
    if not track:
        return default
    i=bisect_right(track,frame,key=lambda point:point["frame"])
    if i==0 or i==len(track):
        return track[max(0,i-1)]["value"]
    a,b=track[i-1:i+1]
    if frame==a["frame"]:
        return a["value"]
    t=curve(b["ease"],(frame-a["frame"])/(b["frame"]-a["frame"]))
    def lerp(x,y,lo,hi):
        return max(lo,min(hi,x+(y-x)*t))
    if limits:
        return lerp(a["value"],b["value"],*limits[1:])
    return {k:lerp(a["value"][k],b["value"][k],-n,n) for k,n in (("x",7680),("y",4320))}


def transform_at(item,frame):
    keys=item.get("keyframes",{})
    zero=dict(x=0,y=0)
    position=sample(keys,"position",frame,zero)
    pivot=sample(keys,"pivot",frame,zero)
    return position["x"],position["y"],sample(keys,"scale",frame,1,KEY_CHANNELS["scale"]),pivot["x"],pivot["y"]


def dock_box(s,frame):
    d=s["dock"]
    phase=s["motionWindow"]["offset"]+frame
    b=s["videoBox"]
    if d["kind"]!="none":
        k=phase-d["atFrame"]
        v=max(0,min(1,k/d["durationFrames"])) if d["durationFrames"] else int(k>=0)
        weight=1-(1-v)**3
        if d["kind"]=="out":
            weight=1-weight
        b={key: FULL[key]+(b[key]-FULL[key])*weight for key in FULL}
    if not s.get("keyframes"):
        return b
    dx,dy,scale,px,py=transform_at(s,phase)
    return dict(x=b["x"]+(b["w"]/2+px)*(1-scale)+dx,y=b["y"]+(b["h"]/2+py)*(1-scale)+dy,
                w=b["w"]*scale,h=b["h"]*scale)


@lru_cache(maxsize=1)
def vignette_mask():
    from PIL import Image
    distance=math.hypot(W,H)/2
    profile=bytes(round(255*min(1,max(0,(math.hypot(x-W/2,y-H/2)/distance-.35)/.65)))
                  for y in range(H) for x in range(W))
    return Image.frombytes("L",(W,H),profile)


def apply_grade(image,grade):
    from PIL import Image, ImageFilter

    brightness,contrast,saturation=(grade[k] for k in ("brightness","contrast","saturation"))
    if (brightness,contrast,saturation)!=(0,1,1):
        weights=(.213,.715,.072)
        bright=1+2*brightness
        offset=127.5*(1-contrast)*bright
        matrix=tuple(a for i in range(3) for a in (
            *(contrast*bright*((1-saturation)*w+(saturation if i==j else 0)) for j,w in enumerate(weights)),offset))
        image=image.convert("RGB",matrix)
    if grade["blur"]:
        image=image.filter(ImageFilter.GaussianBlur(grade["blur"]))
    if grade["light"]:
        amount=grade["light"]*.32
        image=image.point([round(i+(255-i)*amount) for i in range(256)]*3)
    if grade["vignette"]:
        mask=vignette_mask().point(lambda v:round(v*.72*grade["vignette"]))
        image=Image.composite(Image.new("RGB",(W,H)),image,mask)
    return image


def pipe_reader(p, size):
    data=p.stdout.read(size)
    if len(data)!=size:
        raise RuntimeError(f"FFmpeg frame pipe closed after {len(data)} of {size} expected bytes")
    return data


@contextmanager
def pipe_ff(args,job,reader=True):
    with tempfile.TemporaryFile(dir=job) as err:
        p=subprocess.Popen([str(FFMPEG),"-hide_banner","-loglevel","error","-nostdin","-y","-filter_threads","2",
                            "-filter_complex_threads","2",*[str(a) for a in args]],cwd=job,stderr=err,
                           stdout=subprocess.PIPE if reader else subprocess.DEVNULL,stdin=subprocess.DEVNULL if reader else subprocess.PIPE,
                           creationflags=LOW_PRIORITY)
        try:
            yield p
            if reader:
                p.stdout.close()
            else:
                p.stdin.close()
            if p.wait():
                err.seek(0)
                raise RuntimeError(err.read().decode("utf-8","replace")[-5000:])
        finally:
            if p.poll() is None:
                p.kill()
            p.wait()
            if p.stdout:
                p.stdout.close()
            if p.stdin:
                p.stdin.close()


def video_options():
    return ["-an","-c:v","ffv1","-level","3","-threads","2","-g","1","-pix_fmt","gbrp"]


def apply_dock(image,box,masks):
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

    if box==FULL:
        return image
    x,y,w,h=[math.floor(box[k]+.5) for k in ("x","y","w","h")]
    w,h=max(1,w),max(1,h)
    background=image.filter(ImageFilter.GaussianBlur(22))
    background=ImageEnhance.Color(background).enhance(.85).point(lambda t:max(0,t-71))
    left,top,right,bottom=max(0,x),max(0,y),min(W,x+w),min(H,y+h)
    if right<=left or bottom<=top:
        return background
    if w*h>12_000_000:
        local=(left-x,top-y,right-x,bottom-y)
        clip=image.resize((right-left,bottom-top),Image.Resampling.BILINEAR,
                          (local[0]*W/w,local[1]*H/h,local[2]*W/w,local[3]*H/h))
        mask=Image.new("L",clip.size)
        _,polygon=polygon_for(dict(x=x,y=y,w=w,h=h))
        ImageDraw.Draw(mask).polygon([(a-left,b-top) for a,b in polygon],fill=255)
        background.paste(clip,(left,top),mask)
        return background
    f=image.resize((w,h),Image.Resampling.BILINEAR)
    key=(w,h)
    if key not in masks:
        if len(masks)>=12:
            masks.pop(next(iter(masks)))
        c=min(21,w/2,h/2)
        # Supersampling the polygon retains coverage at the chamfer edges.
        mask=Image.new("L",(w,h))
        ImageDraw.Draw(mask).polygon([(c,0),(w-c,0),(w,c),(w,h-c),(w-c,h),(c,h),(0,h-c),(0,c)],fill=255)
        if w*h<=3_000_000:
            mask=mask.filter(ImageFilter.GaussianBlur(.35))
        masks[key]=mask
    background.paste(f,(x,y),masks[key])
    return background


def segment_picture(root,cfg,media,s):
    asset=s["source"]
    info=media[asset]
    key=signature(dict(source=media_signature(root,asset,info),paint={k:s.get(k) for k in (
        "retime","speed","frameCount","motionWindow","videoBox","dock","grade","zoomPan","keyframes")},sourceCode=digest(Path(__file__).read_bytes())))
    def generate(job,dest):
        source=media_path(root,asset)
        filters=picture_filters(s,info)
        effected=animated_grade(s)
        transformed=bool(KEY_CHANNELS.keys() & s.get("keyframes",{}).keys())
        if s["videoBox"]==FULL and not effected and not transformed:
            ff(["-i",source,"-map",f"0:{info['videoStream']}","-vf",",".join(filters),*video_options(),dest],job)
            return
        from PIL import Image
        raw=["-f","rawvideo","-pixel_format","rgb24","-video_size",f"{W}x{H}","-framerate","30"]
        with pipe_ff(["-i",source,"-map",f"0:{info['videoStream']}","-vf",",".join([*filters,"format=rgb24"]),
                      "-an","-pix_fmt","rgb24","-f","rawvideo","-threads","1","pipe:1"],job) as reader:
            with pipe_ff([*raw,"-i","pipe:0",*video_options(),dest],job,False) as writer:
                masks={}
                for frame in range(s["frameCount"]):
                    image=Image.frombytes("RGB",(W,H),pipe_reader(reader,W*H*3))
                    if effected:
                        phase=s["motionWindow"]["offset"]+frame
                        grade={k:sample(s.get("keyframes",{}),k,phase,s["grade"][k],limits) for k,limits in GRADE.items()}
                        image=apply_grade(image,grade)
                    writer.stdin.write(apply_dock(image,dock_box(s,frame),masks).tobytes())
    return from_cache(root,"segments",key,"mkv",generate)


def join_gameplay(root,cfg,media,timeline,job,dest):
    segment_map={s["id"]:s for s in cfg["segments"]}
    paths={}
    for span in timeline["video"]:
        paths[span["id"]]=segment_picture(root,cfg,media,segment_map[span["id"]])
    # Use short project-local aliases so the graph grows independently of process argument length.
    unique=list(dict.fromkeys(paths.values()))
    indices={path:i for i,path in enumerate(unique)}
    refs=[]
    for i,path in enumerate(unique):
        alias=f"v{i}.mkv"
        try:
            os.link(path,job/alias)
        except OSError:
            shutil.copyfile(path,job/alias)
        refs.extend(["-i",alias])
    graphs=[]
    uses={}
    for span in timeline["video"]:
        uses.setdefault(indices[paths[span["id"]]],[]).append(span["id"])
    available={}
    clock="settb=1/30,setpts=N,setsar=1,format=gbrp"
    for i,ids in uses.items():
        labels=[f"v{i}_{j}" for j in range(len(ids))]
        suffix="split="+str(len(ids)) if len(ids)>1 else "null"
        graphs.append(f"[{i}:v]{clock},{suffix}"+"".join(f"[{s}]" for s in labels))
        available.update(zip(ids,labels))
    last=None
    size=0
    for i,r in enumerate(timeline["runs"]):
        children=[available[c["id"]] for c in r["children"]]
        current=f"run{i}"
        cat=f"concat=n={len(children)}:a=0:v=1" if len(children)>1 else "null"
        graphs.append("".join(f"[{c}]" for c in children)+f"{cat},{clock}[{current}]")
        if last:
            overlap=timeline["runs"][i-1]["overlap"]
            prev_cut=timeline["runs"][i-1]["cut"]["type"]
            if overlap:
                xf="wipeleft" if prev_cut=="wipe-left" else "fade"
                effect=f"xfade=transition={xf}:duration={decimal(overlap/FPS)}:offset={decimal((size-overlap)/FPS)}"
            else:
                effect="concat=n=2:v=1:a=0"
            graphs.append(f"[{last}][{current}]{effect},{clock}[joined{i}]")
            current=f"joined{i}"
            size-=overlap
        size+=r["length"]
        last=current
    graphs.append(f"[{last}]trim=end_frame={timeline['frames']},{clock}[v]")
    ff([*refs,*graph_filter(job,graphs),"-map","[v]",*video_options(),dest],job)
    return dest


def get_gameplay(root,cfg,media,timeline):
    # A gain adjustment affects the mix and can reuse the existing gameplay picture.
    segments=[{k:v for k,v in segment.items() if k!="volume"} for segment in cfg["segments"]]
    sources={s["source"]:media[s["source"]] for s in segments}
    key=signature(dict(segments=segments,sources=sources,video=timeline["video"],
                       code=digest(Path(__file__).read_bytes())))
    return from_cache(root,"gameplay",key,"mkv",lambda job,dest:join_gameplay(root,cfg,media,timeline,job,dest))


def animate(item,frame):
    w=item["window"]
    k=w["offset"]+frame-item["startFrame"]
    duration_in,duration_out=item["animInDur"],item["animOutDur"]
    typ,p="none",1
    if w["length"]>1 and duration_in and k<duration_in:
        typ,p=item["animIn"],max(0,k/duration_in)
    elif w["length"]>1 and duration_out and w["length"]-1-k<duration_out:
        typ,p=item["animOut"],max(0,(w["length"]-1-k)/duration_out)
    scale=.75+.25*p if typ=="zoom" else .82+.18*p+.12*math.sin(math.pi*p) if typ=="pop" else 1
    pulse=item.get("pulse")
    if pulse and pulse["enabled"]:
        scale*=1+pulse["amplitude"]*(1-math.cos(2*math.pi*k/pulse["periodFrames"]))/2
    dx,dy,ks,px,py=transform_at(item,k)
    return (p,dx+(-96*(1-p) if typ=="slide-left" else 96*(1-p) if typ=="slide-right" else 0),
            dy+(-72*(1-p) if typ=="slide-up" else 0),scale*ks,px,py)


def polygon_for(box):
    x,y,w,h=[box[k] for k in ("x","y","w","h")]
    c=min(21,w/2,h/2)
    return (x,y,w,h,c),[(x+c,y),(x+w-c,y),(x+w,y+c),(x+w,y+h-c),
                        (x+w-c,y+h),(x+c,y+h),(x,y+h-c),(x,y+c)]


class OverlayFrames:
    def __init__(self,root,cfg,timeline,layout,sprite_dir):
        from PIL import Image
        self.timeline=timeline
        self.root=root
        self.segments={s["id"]:s for s in cfg["segments"]}
        self.items={x["id"]:x for x in cfg["cards"]+cfg["freeElements"]}
        self.entries={}
        self.titles={}
        for id_,entry in layout["items"].items():
            if entry.get("title"):
                self.entries[id_]=entry,None
                continue
            with Image.open(sprite_dir/entry["file"]) as image:
                self.entries[id_]=entry,image.convert("RGBA")
        self.last_key=None
        self.last_frame=None

    def dominant_box(self,frame):
        active=[s for s in self.timeline["video"] if s["start"]<=frame<s["end"]]
        span=active[-1]
        if len(active)==2 and 2*(frame-span["start"]+span["offset"])<self.timeline["runs"][active[0]["run"]]["overlap"]:
            span=active[0]
        return dock_box(self.segments[span["id"]],frame-span["start"])

    def render(self,frame):
        from PIL import Image, ImageDraw
        layers=[]
        for span in self.timeline["visuals"]:
            if not span["start"]<=frame<span["end"]:
                continue
            item=self.items[span["id"]]
            params=animate(item,frame)
            if params[0]>0:
                box=self.dominant_box(frame) if item.get("mode")==1 else None
                w=item["window"]
                title=title_index(w["offset"]+frame-item["startFrame"],w["length"]) if item.get("type")=="hfTitle" else None
                layers.append((item["id"],params,tuple(box.items()) if box else None,title))
        if layers==self.last_key:
            return self.last_frame
        canvas=Image.new("RGBA",(W,H))
        for id_,(alpha,dx,dy,scale,pivot_x,pivot_y),box,title in layers:
            entry,source=self.entries[id_]
            bounds=entry["bounds"]
            ox,oy=bounds["x"],bounds["y"]
            if title is not None:
                if id_ not in self.titles:
                    self.titles[id_]=title_cache(self.root,self.items[id_])
                with Image.open(self.titles[id_]/f"{title:02}.png") as art:
                    source=art.convert("RGBA")
            if box:
                original=source
                source=Image.new("RGBA",(max(source.width,W-ox),max(source.height,H-oy)))
                source.alpha_composite(original)
                item=self.items[id_]
                (x,y,w,h,c),polygon=polygon_for(dict(box))
                border=Image.new("RGBA",source.size)
                draw=ImageDraw.Draw(border)
                local=lambda ps: [(a-ox,b-oy) for a,b in ps]
                draw.line(local(polygon+[polygon[0]]),fill=item["accentColor"]+"EB",width=3,joint="curve")
                draw.line(local([(x,y+min(72,h)),(x,y+c),(x+c,y),(x+min(81,w),y)]),fill=item["secondaryColor"],width=5)
                draw.line(local([(x+w-min(81,w),y+h),(x+w-c,y+h),(x+w,y+h-c),(x+w,y+h-min(78,h))]),fill="#FFB347",width=5)
                source.alpha_composite(border)
            px,py=entry["pivot"]["x"]+pivot_x,entry["pivot"]["y"]+pivot_y
            fx,fy=px+scale*(ox-px)+dx,py+scale*(oy-py)+dy
            x,y=max(0,math.floor(fx)),max(0,math.floor(fy))
            right,bottom=min(W,math.ceil(fx+source.width*scale)),min(H,math.ceil(fy+source.height*scale))
            if x>=right or y>=bottom:
                continue
            if scale==1 and fx==int(fx) and fy==int(fy):
                raster=source.crop((int(x-fx),int(y-fy),int(right-fx),int(bottom-fy)))
            else:
                raster=source.convert("RGBa").transform((right-x,bottom-y),Image.Transform.AFFINE,
                    (1/scale,0,(x-fx)/scale,0,1/scale,(y-fy)/scale),Image.Resampling.BILINEAR).convert("RGBA")
            if alpha!=1:
                raster.putalpha(raster.getchannel("A").point(lambda v: math.floor(v*alpha+.5)))
            canvas.alpha_composite(raster,(x,y))
        self.last_key=layers
        self.last_frame=canvas.tobytes()
        return self.last_frame


def generate_layout(root,cfg,media,job):
    config,manifest=job/"config.json",job/"media.json"
    config.write_bytes(stable(cfg))
    manifest.write_bytes(stable(media))
    sprite_dir=job/"sprites"
    result=command([NODE,ENGINE_ROOT/"gen_overlays.mjs","--engine",ENGINE_ROOT,"--project",root,"--config",config,"--manifest",manifest,
                    "--output",sprite_dir],job,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if result.stdout:
        print(result.stdout.decode("utf-8","replace").rstrip(),flush=True)
    return json.loads((sprite_dir/"studio-layout.json").read_bytes()),sprite_dir


def transitions(timeline, offset=0):
    def strength(r):
        d,c=r["half"],r["end"]
        return f"clip((1-abs(N+{offset}+.5-{c})/{d})/(1-.5/{d}),0,1)"
    graphs=[]
    rgb_cuts = {"flash-orange": (255, 107, 26), "fade-black": (0, 0, 0), "fade-white": (255, 255, 255)}
    by_type={name:[strength(r) for r in timeline["runs"] if r["half"] and r["cut"]["type"]==name]
             for name in ("flash-orange","fade-black","fade-white","zoom-punch")}
    for name,terms in by_type.items():
        if not terms:
            continue
        e="("+"+".join(terms)+")"
        if name in rgb_cuts:
            expr=[f"{ch}='floor({ch}(X,Y)*(1-{e})+{val}*{e}+.5)'" for ch,val in zip("rgb",rgb_cuts[name])]
        else:
            x=f"(W/2+(X+.5-W/2)/(1+.12*{e})-.5)"
            y=f"(H/2+(Y+.5-H/2)/(1+.12*{e})-.5)"
            expr=[f"{ch}='{ch}({x},{y})'" for ch in "rgb"]
        graphs.append("geq="+":".join(expr)+":interpolation=bilinear")
    return graphs


def cached_layout(root,cfg,media):
    skip=("startFrame","endFrame","z","window","animIn","animOut","animInDur","animOutDur","segmentId","keyframes")
    visuals=[{k:v for k,v in item.items() if k not in skip} for item in cfg["cards"]+cfg["freeElements"]]
    images={k:v for k,v in media.items() if v.get("kind")=="image"}
    meta_extra=(cfg["meta"].get("logoSrc"),cfg["meta"].get("channelHandle"),cfg["meta"].get("channelSocials"))
    key=signature([
        visuals,images,meta_extra,VERSION,
        digest((ENGINE_ROOT/"gen_overlays.mjs").read_bytes()),
        digest((WEB_ROOT/"studio-core.js").read_bytes()),
    ])
    folder=contained(root,f"{CACHE}/layout-bundle/{key}")
    manifest=folder/"studio-layout.json"
    if manifest.is_file():
        return json.loads(manifest.read_bytes()),folder
    with RENDER_LOCK:
        if manifest.is_file():
            return json.loads(manifest.read_bytes()),folder
        folder.parent.mkdir(parents=True,exist_ok=True)
        with workspace(root) as job:
            layout,sprites=generate_layout(root,cfg,media,job)
            if not folder.exists():
                os.replace(sprites,folder)
        return json.loads(manifest.read_bytes()),folder


def program_picture(root,cfg,media,timeline,job,dest,layout_data=None):
    layout,sprites=layout_data or cached_layout(root,cfg,media)
    overlays=OverlayFrames(root,cfg,timeline,layout,sprites)
    gameplay=get_gameplay(root,cfg,media,timeline)
    filters=["settb=1/30","setpts=N","format=gbrp",*transitions(timeline),"format=rgb24"]
    graphs=[f"[0:v]{','.join(filters)}[base]","[1:v]settb=1/30,setpts=N[art]",
            "[base][art]overlay=format=rgb:alpha=straight:shortest=1,format=gbrp[v]"]
    with pipe_ff(["-i",gameplay,"-f","rawvideo","-pixel_format","rgba","-video_size",f"{W}x{H}",
                  "-framerate","30","-i","pipe:0",*graph_filter(job,graphs),"-map","[v]",*video_options(),dest],job,False) as p:
        for f in range(timeline["frames"]):
            p.stdin.write(overlays.render(f))


def get_program(root,cfg,media,timeline=None):
    timeline=timeline or compile_timeline(cfg)
    return from_cache(root,"program",revision_key(cfg,media),"mkv",
                      lambda job,dest:program_picture(root,cfg,media,timeline,job,dest))


def verify_picture(path,n,job,streams=None):
    streams=streams if streams is not None else probe(path,job)["streams"]
    video=next(s for s in streams if s["codec_type"]=="video")
    if (video["width"],video["height"],video["avg_frame_rate"],int(video["nb_frames"]),
        video.get("time_base"),video.get("duration_ts"),video.get("start_pts"))!=(W,H,"30/1",n,f"1/{TICKS}",n*FRAME_TICKS,0):
        raise RuntimeError("El MP4 no coincide con el reloj de fotogramas")
    if tuple(video.get(k) for k in ("color_space","color_primaries","color_transfer","color_range"))!=("bt709","bt709","bt709","tv"):
        raise RuntimeError("MP4 is missing BT.709 video-range color signaling")


def verify_audio(streams,codec,samples):
    audio=next(s for s in streams if s["codec_type"]=="audio")
    if (audio.get("codec_name"),audio.get("channels"),audio.get("sample_rate"),
        audio.get("time_base"),audio.get("duration_ts"),audio.get("start_pts",0))!=(codec,2,str(SR),f"1/{SR}",samples,0):
        raise RuntimeError("Audio does not match the timeline 48 kHz stereo sample count")


def make_qa(picture,frames,dest,job):
    from PIL import Image
    indices=[min(frames-1,((2*i+1)*frames)//18) for i in range(9)]
    if len(set(indices))==9:
        selector="+".join(f"eq(n,{i})" for i in indices)
        ff(["-i",picture,"-vf",f"select='{selector}',scale=640:360:flags=lanczos,tile=3x3:margin=12:padding=12:color=0x0B1020",
            "-frames:v","1","-threads","1","-update","1",dest],job)
    else:
        canvas=Image.new("RGB",(1968,1128),(11,16,32))
        for i,frame in enumerate(indices):
            tile=job/"tile.png"
            ff(["-i",picture,"-vf",f"select='eq(n,{frame})',scale=640:360","-frames:v","1","-threads","1","-update","1",tile],job)
            with Image.open(tile) as image:
                canvas.paste(image,(12+(i%3)*652,12+(i//3)*372))
        canvas.save(dest)
    return indices


def ensure_revision(root,cfg,media,status=lambda stage:None,cancel_event=None,register_proc=None):
    if cancel_event and cancel_event.is_set():
        raise RenderCanceled("Export canceled by user")
    timeline=compile_timeline(cfg)
    revision=revision_key(cfg,media)
    folder=contained(root,f"{ARTIFACTS}/{revision}")
    manifest=folder/"render.json"
    with RENDER_LOCK:
        if manifest.is_file():
            data=json.loads(manifest.read_bytes())
            if all((root / data[k]).is_file() for k in ("mix","picture","mp4","qa","canonical")):
                return data
        status("layout and raster")
        with workspace(root) as job:
            folder.mkdir(parents=True,exist_ok=True)
            layout=cached_layout(root,cfg,media)
            status("canonical gameplay and composition")
            canonical=from_cache(root,"program",revision,"mkv",
                lambda stage,dest:program_picture(root,cfg,media,timeline,stage,dest,layout))
            status("sample-accurate PCM mix")
            mix=get_mix(root,cfg,media,timeline)
            status("MP4 and QA")
            picture,mp4,qa=(folder/n for n in ("picture.mp4","preview.mp4","qa_sheet_3x3.png"))
            staged=job/"picture.mp4"
            ff(["-i",canonical,"-map","0:v:0","-vf",f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1,{BT709_SETPARAMS}",
                "-fps_mode","passthrough","-video_track_timescale","6000000",*video_encode_args(),
                *COLOR,"-bsf:v",AVC_COLOR,"-movflags","+faststart+write_colr",staged],job)
            verify_picture(staged,timeline["frames"],job)
            staged_mp4=job/"preview.mp4"
            ff(["-i",staged,"-i",mix,"-map","0:v","-map","1:a","-c:v","copy","-c:a","aac","-b:a","192k",
                "-ac","2","-ar","48000","-video_track_timescale","6000000","-movie_timescale","48000",
                *COLOR,"-movflags","+faststart+write_colr",staged_mp4],job)
            streams=probe(staged_mp4,job)["streams"]
            verify_picture(staged_mp4,timeline["frames"],job,streams)
            verify_audio(streams,"aac",timeline["samples"])
            staged_qa=job/"qa.png"
            indices=make_qa(staged,timeline["frames"],staged_qa,job)
            for a,b in ((staged,picture),(staged_mp4,mp4),(staged_qa,qa)):
                os.replace(a,b)
            durable_mix=folder/"mix.wav"
            if not durable_mix.exists():
                try:
                    os.link(mix,durable_mix)
                except OSError:
                    shutil.copyfile(mix,durable_mix)
            relative=lambda p:p.relative_to(root).as_posix()
            data=dict(revision=revision,compiler=VERSION,frames=timeline["frames"],samples=timeline["samples"],
                      picture=relative(picture),mp4=relative(mp4),qa=relative(qa),canonical=relative(canonical),
                      mix=relative(durable_mix),qaFrames=indices)
            atomic_write(manifest,stable(data))
            return data


def latest_mp4(root):
    path=contained(root,MP4_LATEST)
    if path.is_file():
        return json.loads(path.read_bytes())
    combined=contained(root,f"{ARTIFACTS}/latest.json")
    if combined.is_file():
        old=json.loads(combined.read_bytes())
        if all(old.get(key) and contained(root,old[key]).is_file() for key in ("mp4","qa","picture","mix")):
            return old
    return dict(mp4=LEGACY_MP4 if contained(root,LEGACY_MP4).is_file() else None,
                qa=LEGACY_QA if contained(root,LEGACY_QA).is_file() else None, savedRevision=None)


def publish_mp4(root,render,cfg,media,saved_revision):
    from PIL import Image

    timeline=compile_timeline(cfg)
    frames,samples=timeline["frames"],timeline["samples"]
    revision=revision_key(cfg,media)
    if (render["revision"],render["frames"],render["samples"])!=(revision,frames,samples):
        raise RuntimeError("Generated composition does not match the requested revision")
    expected=contained(root,f"{ARTIFACTS}/{revision}")
    paths={k:contained(root,render[k]) for k in ("picture","mp4","mix","qa")}
    if any(path.parent!=expected for path in paths.values()):
        raise RuntimeError("Export artifacts do not belong to the requested composition")
    # Commit the whole verified set with one atomic pointer to immutable files.
    with RENDER_LOCK, workspace(root) as job:
        verify_picture(paths["picture"],frames,job)
        streams=probe(paths["mp4"],job)["streams"]
        verify_picture(paths["mp4"],frames,job,streams)
        verify_audio(streams,"aac",samples)
        verify_audio(probe(paths["mix"],job)["streams"],"pcm_f32le",samples)
        with Image.open(paths["qa"]) as sheet:
            sheet.verify()
        if media_manifest(root,cfg)!=media:
            raise RuntimeError("Media files changed during export")
        result={**render,"savedRevision":saved_revision,"ticksPerSecond":TICKS,"sampleRate":SR,
                "fps":FPS,"width":W,"height":H,"colorSpace":"bt709"}
        atomic_write(contained(root,MP4_LATEST),stable(result))
        return result


def publish(root,data):
    for src_key,relative in (("mp4",LEGACY_MP4),("qa",LEGACY_QA)):
        with workspace(root) as job:
            src=contained(root,data[src_key])
            staged=job/src.name
            shutil.copyfile(src,staged)
            out=contained(root,relative)
            out.parent.mkdir(parents=True,exist_ok=True)
            os.replace(staged,out)


def frame_proof(root,cfg,media,timeline,frame,job,dest):
    revision=revision_key(cfg,media)
    canonical=contained(root,f"{CACHE}/program/{revision}.mkv")
    if canonical.is_file():
        ff(["-i",canonical,"-vf",f"select='eq(n,{frame})'","-frames:v","1","-threads","1","-update","1",dest],job)
        return
    gameplay=get_gameplay(root,cfg,media,timeline)
    layout,sprites=cached_layout(root,cfg,media)
    overlay=job/"overlay.rgba"
    overlay.write_bytes(OverlayFrames(root,cfg,timeline,layout,sprites).render(frame))
    filters=["settb=1/30","setpts=N",f"trim=start_frame={frame}:end_frame={frame+1}","setpts=0",
             "format=gbrp",*transitions(timeline,frame),"format=rgb24"]
    graph=[f"[0:v]{','.join(filters)}[base]",
           "[1:v]settb=1/30,setpts=N[art]",
           "[base][art]overlay=format=rgb:alpha=straight:shortest=1,format=gbrp[v]"]
    ff(["-i",gameplay,"-f","rawvideo","-pixel_format","rgba","-video_size",f"{W}x{H}","-framerate","30","-i",overlay,
        *graph_filter(job,graph),"-map","[v]","-frames:v","1","-threads","1","-update","1",dest],job)


def _sanitize_mp4_name(name, fallback_slug):
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(str(name or fallback_slug)).stem).strip("._-") or fallback_slug
    return stem[:80] + ".mp4"


def export_mp4(root, cfg, media, saved_revision, options, status=lambda s: None, cancel_event=None, register_proc=None):
    """Export MP4 with optional In/Out range, quality preset (720p_fast/1080p_std/1080p_hq),
    YouTube -14 LUFS loudness normalization, custom filename, and cooperative cancellation."""
    options = options or {}
    quality = options.get("quality", "1080p_std")
    rng = options.get("range")
    norm_lufs = bool(options.get("normalizeLufs", False))
    include_qa = bool(options.get("includeQa", True))
    filename = _sanitize_mp4_name(options.get("filename"), cfg["meta"]["slug"])

    if quality == "1080p_std" and not rng and not norm_lufs:
        render = ensure_revision(root, cfg, media, status, cancel_event=cancel_event, register_proc=register_proc)
        result = publish_mp4(root, render, cfg, media, saved_revision)
        friendly = contained(root, f"output/{filename}")
        shutil.copy2(contained(root, result["mp4"]), friendly)
        result["mp4"] = friendly.relative_to(root).as_posix()
        return result

    if cancel_event and cancel_event.is_set():
        raise RenderCanceled("Export canceled by user")

    timeline = compile_timeline(cfg)
    revision = revision_key(cfg, media)
    status("Preparing canonical composition")
    canonical = from_cache(root, "program", revision, "mkv",
                           lambda stage, dest: program_picture(root, cfg, media, timeline, stage, dest))
    if cancel_event and cancel_event.is_set():
        raise RenderCanceled("Export canceled by user")
    status("Preparar mezcla de audio")
    mix = get_mix(root, cfg, media, timeline)

    in_f = 0
    out_f = timeline["frames"]
    if isinstance(rng, dict):
        in_f = max(0, min(timeline["frames"] - 1, int(rng.get("inFrame", 0))))
        out_f = max(in_f + 1, min(timeline["frames"], int(rng.get("outFrame", timeline["frames"]))))

    vf_parts = []
    if in_f > 0 or out_f < timeline["frames"]:
        vf_parts.append(f"trim=start_frame={in_f}:end_frame={out_f},setpts=PTS-STARTPTS")
    if quality == "720p_fast":
        vf_parts.append(f"scale=1280:720:flags=bilinear:out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1,{BT709_SETPARAMS}")
    else:
        vf_parts.append(f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1,{BT709_SETPARAMS}")

    af_parts = []
    if in_f > 0 or out_f < timeline["frames"]:
        af_parts.append(f"atrim=start_sample={in_f * SAMPLES}:end_sample={out_f * SAMPLES},asetpts=PTS-STARTPTS")
    if norm_lufs:
        af_parts.append("loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000")

    enc = list(video_encode_args())
    if quality == "720p_fast":
        if "h264_amf" in enc:
            enc = ["-c:v", "h264_amf", "-quality", "speed", "-rc", "cqp", "-qp_i", "22", "-qp_p", "22", "-qp_b", "24"]
        else:
            enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads", "2"]
    elif quality == "1080p_hq":
        if "h264_amf" in enc:
            enc = ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "15", "-qp_p", "15", "-qp_b", "17"]
        else:
            enc = ["-c:v", "libx264", "-preset", "medium", "-crf", "13", "-threads", "2"]

    status("Codificar MP4 final")
    with workspace(root) as job:
        staged = job / filename
        args = [
            FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-filter_threads", "2", "-filter_complex_threads", "2",
            "-i", str(canonical), "-i", str(mix),
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", ",".join(vf_parts),
            *enc, *COLOR, "-bsf:v", AVC_COLOR,
            "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", str(SR),
            "-video_track_timescale", "6000000", "-movie_timescale", "48000",
            "-movflags", "+faststart+write_colr",
        ]
        if af_parts:
            args.extend(["-af", ",".join(af_parts)])
        args.append(str(staged))

        proc = subprocess.Popen(
            args, cwd=job, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=LOW_PRIORITY | getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if register_proc:
            register_proc(proc)
        try:
            _, err = proc.communicate()
        finally:
            if register_proc:
                register_proc(None)
        if cancel_event and cancel_event.is_set():
            raise RenderCanceled("Export canceled by user")
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg failed ({proc.returncode})\n{err.decode('utf-8', 'replace')[-3000:]}")

        dest = contained(root, f"output/{filename}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged, dest)
        qa_rel = None
        if include_qa:
            qa_dest = contained(root, LEGACY_QA)
            qa_dest.parent.mkdir(parents=True, exist_ok=True)
            make_qa(dest, out_f - in_f, qa_dest, job)
            qa_rel = qa_dest.relative_to(root).as_posix()

    return {
        "mp4": dest.relative_to(root).as_posix(),
        "qa": qa_rel,
        "frames": out_f - in_f,
        "quality": quality,
        "normalizeLufs": norm_lufs,
        "savedRevision": saved_revision,
    }


def main():
    ap=project_parser("Render the CutPilot program")
    ap.add_argument("--config")
    args=ap.parse_args()
    root=project_path(args.project or args.project_path)
    config=contained(root,args.config) if args.config else None
    cfg,media,saved=configuration(root,config)
    result=ensure_revision(root,cfg,media,lambda stage:print(stage,flush=True))
    result=publish_mp4(root,result,cfg,media,saved)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
