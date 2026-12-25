"""Validated authored data and deterministic clocks for CutPilot."""
import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from studio_paths import (
    BUILDER,
    ENGINE_ASSETS,
    ENGINE_ROOT,
    FFMPEG,
    FFPROBE,
    NODE,
    PROJECTS_DIR,
    STUDIO_HOME,
    TOOLS,
    config_path_for,
)

ROOT = STUDIO_HOME
FPS, SR, TICKS, FRAME_TICKS, SAMPLES = 30, 48000, 6000000, 200000, 1600
MAX_FRAMES = 86400 * FPS
VERSION = "cutpilot-5"
FULL = dict(x=0, y=0, w=1920, h=1080)
UNIT = dict(x=0, y=0, w=1, h=1)
ANIMS = ("none", "fade", "slide-left", "slide-right", "slide-up", "pop", "zoom")
CUTS = ("none", "crossfade", "flash-orange", "zoom-punch", "fade-black", "fade-white", "wipe-left")
FONTS = ("template", "Segoe UI", "Arial", "Arial Black", "Impact", "Trebuchet MS", "Georgia", "Consolas", "Bahnschrift")
TRACKS = ("game", "bgm", "sfx")
EASES = ("linear", "ease-out", "ease-in-out", "punch")
GRADE = {
    "brightness": (0, -.25, .25), "contrast": (1, .5, 1.5),
    "saturation": (1, 0, 2), "vignette": (0, 0, 1), "blur": (0, 0, 32), "light": (0, 0, 1),
}
KEY_CHANNELS = {"position": None, "scale": (1, .1, 4), "pivot": None}
TITLE_FRAMES, TITLE_W, TITLE_H = 90, 1040, 220
ID = re.compile(r"[A-Za-z0-9_-]{1,96}\Z")
ASSET = re.compile(r"/(?:input|assets|engine-assets)/(?:[^/\\:\x00-\x1f<>|?*]+/)*[^/\\:\x00-\x1f<>|?*]+\Z")


class Invalid(ValueError):
    pass


def fail(path, message):
    raise Invalid(f"{path}: {message}")


def object_(value, p):
    if not isinstance(value, dict):
        fail(p, "expected an object")
    return value


def array(value, p):
    if not isinstance(value, list) or len(value) > 10000:
        fail(p, "expected an array with at most 10000 entries")
    return value


def num(value, p, lo, hi, integer=False):
    if type(value) not in (int, float) or not lo <= value <= hi or (integer and int(value) != value):
        fail(p, f"expected {'an integer' if integer else 'a number'} in [{lo}, {hi}]")
    return int(value) if integer else value


def integer(value, p, lo=0, hi=2**53-1):
    return num(value, p, lo, hi, True)


def string(value, p):
    if not isinstance(value, str) or any(
        ord(c) < 32 and c not in "\r\n\t" or 0xD800 <= ord(c) <= 0xDFFF or ord(c) in (0xFFFE, 0xFFFF)
        for c in value
    ) or len(value.encode("utf-8")) > 16384:
        fail(p, "expected valid UTF-8 text of at most 16384 bytes")
    return value.replace("\r\n", "\n").replace("\r", "\n")


def choice(value, p, options):
    if value not in options:
        fail(p, f"expected one of {', '.join(map(str, options))}")
    return value


def boolean(value, p):
    if type(value) is not bool:
        fail(p, "expected a boolean")
    return value


def identity(value, p):
    if not isinstance(value, str) or not ID.fullmatch(value):
        fail(p, "expected 1–96 ASCII letters, digits, underscores or hyphens")
    return value


def color(value, p):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        fail(p, "expected six-digit hexadecimal color")
    return value.upper()


def asset_id(value, p):
    if (not isinstance(value, str) or not ASSET.fullmatch(value)
        or any(part in (".", "..") or part.endswith((".", " ")) for part in value.split("/")[1:])):
        fail(p, "expected a local asset URL in /input/, /assets/ or /engine-assets/")
    return value


def contained(root, relative):
    root_res = Path(root).resolve()
    candidate = (root_res / relative).resolve()
    if not candidate.is_relative_to(root_res) or candidate.is_relative_to(root_res / "src/snapshots"):
        fail(str(relative), "path leaves the permitted project")
    return candidate


def media_path(root, asset):
    asset_id(asset, "asset")
    if asset.startswith("/engine-assets/"):
        rel = asset[len("/engine-assets/"):]
        result = contained(ENGINE_ASSETS, rel)
        if not result.is_file():
            fail(asset, "shared engine asset is missing")
        return result
    root_res = Path(root).resolve()
    namespace = root_res / asset.split("/")[1]
    result = contained(root_res, asset[1:])
    if not result.is_relative_to(namespace) or not result.is_file():
        fail(asset, "local media is missing or outside its namespace")
    return result


def project_path(value=None):
    if value is not None:
        candidate = Path(value).resolve()
        if not candidate.is_dir():
            fail("--project", f"project directory does not exist: {candidate}")
        return candidate
    return ROOT


def project_parser(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("project_path", nargs="?")
    parser.add_argument("--project")
    return parser


def quant(value):
    value = Fraction(value)
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def seconds(value, rate, p):
    return quant(Fraction(str(num(value, p, -86400, 86400))) * rate)


def stable(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".studio-", delete=False) as file:
            name = file.name
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.isfile(name):
            os.unlink(name)


def media_manifest(root, cfg, cache=None):
    cache = {} if cache is None else cache
    meta = object_(cfg.get("meta"), "meta")
    audio = object_(cfg.get("audio", {}), "audio")
    ids = {}
    logo_val = meta.get("logoSrc")
    if logo_val is not None and logo_val != "":
        ids[asset_id(logo_val, "meta.logoSrc")] = "image"
    version = integer(cfg.get("schemaVersion", 2), "schemaVersion", 2, 5)
    if version < 4:
        ids[asset_id(meta.get("videoSrc"), "meta.videoSrc")] = "video"
    else:
        for i, segment in enumerate(array(cfg.get("segments", []), "segments")):
            p = f"segments[{i}]"
            ids[asset_id(object_(segment, p).get("source"), p + ".source")] = "video"
        for i, layer in enumerate(array(cfg.get("freeElements", []), "freeElements")):
            p = f"freeElements[{i}]"
            layer = object_(layer, p)
            if layer.get("type") == "logo" and layer.get("file"):
                ids[asset_id(layer["file"], p + ".file")] = "image"
    if version == 2:
        if audio.get("bgmSrc"):
            ids[asset_id(audio["bgmSrc"], "audio.bgmSrc")] = "audio"
        for i, clip in enumerate(array(audio.get("sfx", []), "audio.sfx")):
            ids[asset_id(object_(clip, f"audio.sfx[{i}]").get("file"), f"audio.sfx[{i}].file")] = "audio"
    else:
        tracks = object_(audio.get("tracks", {}), "audio.tracks")
        for key in ("bgm", "sfx"):
            clips = array(object_(tracks.get(key, {}), f"audio.tracks.{key}").get("clips", []), f"audio.tracks.{key}.clips")
            for i, clip in enumerate(clips):
                p = f"audio.tracks.{key}.clips[{i}].file"
                ids[asset_id(object_(clip, p).get("file"), p)] = "audio"
    return probe_assets(root, ids, cache)


def probe_assets(root, ids, cache):
    result = {}
    for asset, kind in ids.items():
        path = media_path(root, asset)
        stat = path.stat()
        key = (asset, kind, stat.st_size, stat.st_mtime_ns)
        if key not in cache:
            info = dict(size=stat.st_size, mtimeNs=str(stat.st_mtime_ns), kind=kind)
            if kind != "image":
                run = subprocess.run(
                    [str(FFPROBE), "-v", "error", "-protocol_whitelist", "file",
                     "-show_streams", "-of", "json", str(path)],
                    cwd=root, capture_output=True, check=True, encoding="utf-8",
                    creationflags=getattr(subprocess,"BELOW_NORMAL_PRIORITY_CLASS",0)
                )
                streams = json.loads(run.stdout)["streams"]
                picture = next((s for s in streams if s["codec_type"] == "video"), None)
                sound = next((s for s in streams if s["codec_type"] == "audio"), None)
                if kind == "video":
                    if not picture or Fraction(picture.get("avg_frame_rate", "0/1")) != FPS or Fraction(picture["r_frame_rate"]) != FPS:
                        fail(asset, "source must be normalized to 30 fps CFR")
                    count = int(picture.get("nb_frames", 0))
                    if (not count or (picture["width"], picture["height"]) != (1920, 1080)
                        or picture.get("sample_aspect_ratio", "1:1") not in ("1:1", "N/A")):
                        fail(asset, "source must be 1920x1080 square-pixel media with a frame count")
                    info.update(frames=count, videoTicks=count * FRAME_TICKS, videoStream=picture["index"],
                                color={k: picture[k] for k in ("color_space", "color_primaries", "color_transfer", "color_range") if k in picture})
                if kind == "audio" and not sound:
                    fail(asset, "audio stream is missing")
                info["audioStream"] = sound["index"] if sound else None
                if sound:
                    duration = (Fraction(sound["time_base"]) * int(sound["duration_ts"]) if "duration_ts" in sound
                                else Fraction(sound.get("duration", "0")))
                    info.update(samples=quant(duration * SR), channels=sound["channels"])
            cache[key] = info
        result[asset] = cache[key]
    return result


def box(value, p, crop=False):
    value = object_(value, p)
    if crop:
        w = num(value.get("w"), p + ".w", .125, 1)
        h = num(value.get("h"), p + ".h", .125, 1)
        if abs(w-h) > 1e-9:
            fail(p, "fit to 16:9 by making w and h equal")
        return dict(x=min(1-w, num(value.get("x"), p+".x", 0, 1-w+1e-9)),
                    y=min(1-w, num(value.get("y"), p+".y", 0, 1-w+1e-9)), w=w, h=w)
    return {key: num(value.get(key), p+"."+key, lo, hi)
            for key, lo, hi in (("x",-7680,7680),("y",-4320,4320),("w",.001,7680),("h",.001,4320))}


def window(value, p, size):
    d = object_(value, p)
    length = integer(d.get("length"), p+".length", size)
    return dict(offset=integer(d.get("offset"), p+".offset", 0, length-size), length=length)


def controls(raw, p, cap, volume=1):
    return dict(volume=num(raw.get("volume", volume), p+".volume", 0, 2),
                mute=boolean(raw.get("mute", False), p+".mute"),
                solo=boolean(raw.get("solo", False), p+".solo"),
                **{k: min(cap//2, integer(raw.get(k, 0), p+"."+k)) for k in ("fadeIn", "fadeOut")})


def typography(raw, p, card):
    raw = object_(raw, p)
    shadow = object_(raw.get("shadow", {}), p+".shadow")
    def inherited(k, default, validator):
        value = raw.get(k, None if card else default)
        if card and value is None:
            return None
        return validator(value, p+"."+k)
    return dict(fontFamily=choice(raw.get("fontFamily", "template" if card else "Segoe UI"), p+".fontFamily", FONTS if card else FONTS[1:]),
                bold=inherited("bold", False, boolean),
                italic=boolean(raw.get("italic", False), p+".italic"),
                uppercase=boolean(raw.get("uppercase", False), p+".uppercase"),
                strokeColor=color(raw.get("strokeColor","#000000"), p+".strokeColor"),
                strokeWidth=num(raw.get("strokeWidth",0), p+".strokeWidth",0,16),
                shadow=dict(enabled=boolean(shadow.get("enabled",False), p+".shadow.enabled"),
                            color=color(shadow.get("color","#000000"),p+".shadow.color"),
                            blur=num(shadow.get("blur",0),p+".shadow.blur",0,32),
                            offsetX=num(shadow.get("offsetX",2),p+".shadow.offsetX",-64,64),
                            offsetY=num(shadow.get("offsetY",2),p+".shadow.offsetY",-64,64)),
                align=inherited("align","left",lambda v,k: choice(v,k,("left","center","right"))),
                letterSpacing=inherited("letterSpacing",0,lambda v,k: num(v,k,-4,32)),
                lineHeight=inherited("lineHeight",1.2,lambda v,k: num(v,k,.8,3)))


CARD_COPY = ("topTag","tag","timeStr","deltaStr","stratTitle","footerLeft","footerRight","title1","title2","chip1","chip2")


def keyframes(raw, p, definitions):
    tracks = object_(raw,p)
    if tracks.keys() - definitions.keys():
        fail(p,"unknown animation channel")
    out = {}
    for channel, track in tracks.items():
        limits = definitions[channel]
        points = []
        seen = set()
        for i, value in enumerate(array(track,p+"."+channel)):
            path = f"{p}.{channel}[{i}]"
            key = object_(value,path)
            frame = integer(key.get("frame"),path+".frame",-MAX_FRAMES,MAX_FRAMES)
            if frame in seen:
                fail(path+".frame","duplicate keyframe")
            seen.add(frame)
            v = key.get("value")
            if limits is None:
                v = object_(v,path+".value")
                v = dict(x=num(v.get("x"),path+".value.x",-7680,7680),
                         y=num(v.get("y"),path+".value.y",-4320,4320))
            else:
                v = num(v,path+".value",*limits[1:])
            points.append(dict(frame=frame,value=v,ease=choice(key.get("ease","linear"),path+".ease",EASES)))
        if points:
            out[channel] = sorted(points,key=lambda k:k["frame"])
    return out


def visual(raw, p, card, theme, segments):
    d = object_(raw,p)
    start = integer(d.get("startFrame"),p+".startFrame",0,MAX_FRAMES-1)
    end = integer(d.get("endFrame"),p+".endFrame",start+1,MAX_FRAMES)
    phase = window(d.get("window",dict(offset=0,length=end-start)),p+".window",end-start)
    out = dict(id=identity(d.get("id"),p+".id"),startFrame=start,endFrame=end,
               z=integer(d.get("z",0),p+".z",-2**31,2**31-1),window=phase)
    keys = keyframes(d.get("keyframes",{}),p+".keyframes",KEY_CHANNELS)
    if keys:
        out["keyframes"] = keys
    for phase_name in ("animIn","animOut"):
        a = choice(d.get(phase_name,"none"),p+"."+phase_name,ANIMS)
        n = integer(d.get(phase_name+"Dur",0),p+"."+phase_name+"Dur")
        out.update({phase_name:a,phase_name+"Dur":min(150,phase["length"]//2,n) if a != "none" else 0})
    typ = "card" if card else choice(d.get("type"),p+".type",("text","cue","arrow","logo","hfTitle"))
    if not card:
        out["type"] = typ
    if typ == "hfTitle":
        b = object_(d.get("box",dict(x=96,y=730)),p+".box")
        out.update(box=dict(x=num(b.get("x"),p+".box.x",-7680,7680),
                            y=num(b.get("y"),p+".box.y",-4320,4320),w=TITLE_W,h=TITLE_H),
                   text=string(d.get("text","New Record"),p+".text"),
                   color=color(d.get("color","#83A9FF"),p+".color"),
                   intensity=num(d.get("intensity",.65),p+".intensity",0,1))
        if len(out["text"])>72 or out["text"].count("\n")>1:
            fail(p+".text","expected up to 72 characters and two lines")
        return out
    if typ != "arrow":
        default_box = (dict(x=51,y=153,w=483,h=774) if d.get("mode") == 1 else dict(x=62,y=185,w=556,h=344)) if card else (
            dict(x=640,y=432,w=640,h=216) if typ == "text" else
            dict(x=1512,y=88,w=240,h=240) if typ == "logo" else dict(x=840,y=450,w=240,h=180))
        rotation = num(d.get("rotation",-1.5 if d.get("mode")==2 else 0),p+".rotation",-1e9,1e9)
        out.update(box=box(d.get("box",default_box),p+".box"),
                   rotation=rotation if -180<=rotation<180 else (rotation+180)%360-180)
    if typ in ("card","text"):
        out["fontSize"] = num(d.get("fontSize",21 if d.get("mode")==1 else 24 if card else 48),p+".fontSize",8,240)
        out["typography"] = typography(d.get("typography",{}),p+".typography",card)
    if card:
        mode = integer(d.get("mode"),p+".mode",1,2)
        link = d.get("segmentId")
        if link is not None and identity(link,p+".segmentId") not in segments:
            fail(p+".segmentId","unknown segment")
        out.update(mode=mode,segmentId=link,alpha=num(d.get("alpha",theme["cardAlpha"]),p+".alpha",0,1))
        palette = dict(accentColor=theme["orange"],secondaryColor=theme["cyan"],titleColor="#FFFFFF",
                       bodyColor="#FF9E57" if mode==1 else "#F2F6FF",bgColor=theme["navy"])
        out.update({k:color(d.get(k,v),p+"."+k) for k,v in palette.items()})
        out["lines"] = [string(v,f"{p}.lines[{i}]") for i,v in enumerate(array(d.get("lines",[]),p+".lines"))]
        fields = CARD_COPY[:7] if mode==1 else ("tag","title1","title2","chip1","chip2")
        out.update({k:string(d.get(k,""),p+"."+k) for k in fields})
        if mode==2:
            out.update({k:boolean(d.get(k,k!="hasArrow"),p+"."+k) for k in ("showDrips","showChips","hasArrow")})
            out.update(arrowX=num(d.get("arrowX",625),p+".arrowX",-7680,7680),
                       arrowY=num(d.get("arrowY",345),p+".arrowY",-4320,4320))
    elif typ == "logo":
        out["alpha"] = num(d.get("alpha",1),p+".alpha",0,1)
    else:
        out["color"] = color(d.get("color","#FFFFFF" if typ=="text" else theme["orange"]),p+".color")
        if typ=="text":
            out["text"] = string(d.get("text",""),p+".text")
            bg_raw = object_(d.get("bg", {}), p + ".bg")
            out["bg"] = dict(
                enabled=boolean(bg_raw.get("enabled", False), p + ".bg.enabled"),
                color=color(bg_raw.get("color", theme["navy"]), p + ".bg.color"),
                alpha=num(bg_raw.get("alpha", 0.78), p + ".bg.alpha", 0, 1),
                paddingX=num(bg_raw.get("paddingX", 20), p + ".bg.paddingX", 0, 96),
                paddingY=num(bg_raw.get("paddingY", 12), p + ".bg.paddingY", 0, 64),
                radius=num(bg_raw.get("radius", 12), p + ".bg.radius", 0, 64),
            )
        else:
            out["strokeWidth"] = num(d.get("strokeWidth",8 if typ=="cue" else 10),p+".strokeWidth",1,64)
            if typ=="cue":
                pulse = object_(d.get("pulse",{}),p+".pulse")
                out.update(shape=choice(d.get("shape","ring"),p+".shape",("ring","box")),
                           cornerRadius=num(d.get("cornerRadius",16),p+".cornerRadius",0,256),
                           pulse=dict(enabled=boolean(pulse.get("enabled",False),p+".pulse.enabled"),
                                      periodFrames=integer(pulse.get("periodFrames",30),p+".pulse.periodFrames",4,300),
                                      amplitude=num(pulse.get("amplitude",.08),p+".pulse.amplitude",0,.3)))
            else:
                points = array(d.get("points"),p+".points")
                if len(points)!=3:
                    fail(p+".points","expected three control points")
                out["points"] = [dict(x=num(object_(v,p+".points").get("x"),f"{p}.points[{i}].x",-7680,7680),
                                      y=num(v.get("y"),f"{p}.points[{i}].y",-4320,4320)) for i,v in enumerate(points)]
                out.update(headLength=num(d.get("headLength",36),p+".headLength",2,160),
                           headWidth=num(d.get("headWidth",28),p+".headWidth",2,160))
    return out


def migrate(config, manifest):
    segments, cards = [], []
    previous = 0
    exact = Fraction(0)
    for i, raw in enumerate(array(config.get("segments"),"segments")):
        p = f"segments[{i}]"
        d = object_(raw,p)
        start, end = [seconds(d.get(k),TICKS,p+"."+k) for k in ("srcStart","srcEnd")]
        speed = quant(Fraction(str(num(d.get("speed",1),p+".speed",.25,2))) * 100)
        exact += Fraction(end-start,2000*speed)
        boundary = quant(exact)
        frames = boundary-previous
        previous = boundary
        if frames < 1:
            fail(p,"source span receives no output frames")
        segment = dict(d,srcStartTick=start,srcEndTick=end,frameCount=frames,speed=speed/100)
        for field,kind in (("dockAt","in"),("undockAt","out")):
            if d.get(field) is not None:
                segment["dock"] = dict(kind=kind,atFrame=quant((Fraction(str(d[field]))-Fraction(str(d["tlStart"]))) * FPS),
                                       durationFrames=quant(Fraction(str(d.get("transitionMs",450))) * FPS/1000))
                break
        segments.append(segment)
    for i,d in enumerate(config.get("cards",[])):
        p = f"cards[{i}]"
        cards.append(dict(d,startFrame=seconds(d.get("start"),FPS,p+".start"),
                          endFrame=seconds(d.get("end"),FPS,p+".end"),z=i))
    raw = config.get("audio",{})
    used = {item.get("id") for item in segments+cards}
    def unique(base):
        base = base[:90]
        value, n = base, 1
        while value in used:
            value = f"{base}-{n}"
            n += 1
        used.add(value)
        return value
    has_sound=manifest[config["meta"]["videoSrc"]].get("audioStream") is not None
    game = [dict(id=unique("game-"+identity(d.get("id"),"segments.id")),segmentId=d["id"],
                 startSample=0,endSample=d["frameCount"]*SAMPLES) for d in segments] if has_sound else []
    bgm = []
    if raw.get("bgmSrc"):
        bgm.append(dict(id=unique("bgm-0"),file=raw["bgmSrc"],
                        startSample=seconds(raw.get("bgmStart",0),SR,"audio.bgmStart"),
                        endSample=seconds(raw.get("bgmEnd",previous/FPS),SR,"audio.bgmEnd")))
    sfx = []
    for i,d in enumerate(raw.get("sfx",[])):
        asset = asset_id(d.get("file"),f"audio.sfx[{i}].file")
        if asset not in manifest or not manifest[asset].get("samples"):
            fail(f"audio.sfx[{i}].file","missing decoded audio length")
        start = seconds(d.get("start"),SR,f"audio.sfx[{i}].start")
        sfx.append(dict(id=unique(f"sfx-{i}"),file=asset,startSample=start,
                        endSample=start+manifest[asset]["samples"],volume=d.get("volume",.72)))
    return dict(config,schemaVersion=3,segments=segments,cards=cards,freeElements=[],markers=[],
                audio=dict(tracks=dict(game=dict(clips=game,volume=raw.get("gameVolume",.85)),
                                       bgm=dict(clips=bgm,volume=raw.get("bgmVolume",.34)),sfx=dict(clips=sfx))))


def normalize_config(config, media_info):
    config = object_(config,"$")
    version = integer(config.get("schemaVersion",2),"schemaVersion",2,5)
    if version == 2:
        config = migrate(config,media_info)
    m = object_(config.get("meta"),"meta")
    default_handle = ""
    default_socials = ""
    handle = string(m.get("channelHandle", default_handle), "meta.channelHandle")[:64]
    socials = string(m.get("channelSocials", default_socials), "meta.channelSocials")[:64]
    meta = dict(slug=identity(m.get("slug"),"meta.slug"), title=string(m.get("title",""),"meta.title"),
                fps=integer(m.get("fps",30),"meta.fps",30,30), width=integer(m.get("width",1920),"meta.width",1920,1920),
                height=integer(m.get("height",1080),"meta.height",1080,1080),
                channelHandle=handle, channelSocials=socials)
    raw_logo = m.get("logoSrc")
    if raw_logo is None or raw_logo == "":
        meta["logoSrc"] = None
    else:
        meta["logoSrc"] = asset_id(raw_logo,"meta.logoSrc")
        if media_info.get(meta["logoSrc"],{}).get("kind")!="image":
            fail("meta.logoSrc","expected an image in the media manifest")
    t = object_(config.get("theme",{}),"theme")
    theme = {k:color(t.get(k,v),"theme."+k) for k,v in dict(orange="#FF6B1A",amber="#FFB347",navy="#0B1020",cyan="#00E5FF").items()}
    theme.update(cardAlpha=num(t.get("cardAlpha",.7),"theme.cardAlpha",0,1),dockScale=num(t.get("dockScale",.6828),"theme.dockScale",.01,4),
                 dockX=num(t.get("dockX",561),"theme.dockX",-7680,7680),dockY=num(t.get("dockY",153),"theme.dockY",-4320,4320))
    used = set()
    def register(value,p):
        value = identity(value,p)
        if value in used or len(used)>=10000:
            fail(p,"duplicate ID or record limit reached")
        used.add(value)
        return value
    segments = []
    for i,raw in enumerate(array(config.get("segments", []),"segments")):
        p = f"segments[{i}]"
        d = object_(raw,p)
        sid = register(d.get("id"),p+".id")
        source=asset_id(d.get("source") if version>=4 else m.get("videoSrc"),p+".source")
        info=media_info.get(source,{})
        if info.get("kind")!="video":
            fail(p+".source","expected a video in the media manifest")
        source_limit=info["videoTicks"]
        start = integer(d.get("srcStartTick"),p+".srcStartTick",0,source_limit-1)
        end = integer(d.get("srcEndTick"),p+".srcEndTick",start+1,source_limit)
        speed = num(d.get("speed",1),p+".speed",.25,4)
        if (Fraction(str(speed))*100).denominator != 1:
            fail(p+".speed","use increments of 0.01")
        n = integer(d.get("frameCount"),p+".frameCount",1,MAX_FRAMES)
        ret = object_(d.get("retime",dict(startTick=start,endTick=end,offsetFrame=0,lengthFrames=n)),p+".retime")
        a = integer(ret.get("startTick"),p+".retime.startTick",0,start)
        b = integer(ret.get("endTick"),p+".retime.endTick",end,source_limit)
        L = integer(ret.get("lengthFrames"),p+".retime.lengthFrames",n,MAX_FRAMES)
        offset = integer(ret.get("offsetFrame"),p+".retime.offsetFrame",0,L-n)
        step = quant(Fraction(str(speed))*100)*2000
        if (start != a+offset*step or (end != b if offset+n==L else end != a+(offset+n)*step)
            or abs((b-a)-L*step)>step):
            fail(p+".retime","source bounds do not match the parent slice")
        motion = window(d.get("motionWindow",dict(offset=0,length=n)),p+".motionWindow",n)
        dock = object_(d.get("dock",{}),p+".dock")
        cut = object_(d.get("transitionOut",{}),p+".transitionOut")
        typ = choice(cut.get("type","none"),p+".transitionOut.type",CUTS)
        duration = integer(cut.get("durationFrames",0),p+".transitionOut.durationFrames",0,60)
        grade = object_(d.get("grade",{}),p+".grade")
        zoom = object_(d.get("zoomPan",{}),p+".zoomPan")
        segments.append(dict(id=sid,source=source,label=string(d.get("label",""),p+".label"),
            mode=choice(d.get("mode","fullscreen"),p+".mode",("mode1","fullscreen")),
            srcStartTick=start,srcEndTick=end,speed=speed,frameCount=n,
            disabled=boolean(d.get("disabled",False),p+".disabled"),
            continuityId=identity(d.get("continuityId",sid),p+".continuityId"),
            retime=dict(startTick=a,endTick=b,offsetFrame=offset,lengthFrames=L),motionWindow=motion,
            videoBox=box(d.get("videoBox",FULL),p+".videoBox"),
            dock=dict(kind=choice(dock.get("kind","none"),p+".dock.kind",("none","in","out")),
                      atFrame=integer(dock.get("atFrame",0),p+".dock.atFrame",-MAX_FRAMES,MAX_FRAMES),
                      durationFrames=integer(dock.get("durationFrames",0),p+".dock.durationFrames",0,300)),
            transitionOut=dict(type=typ,durationFrames=duration if typ!="none" else 0),
            grade={k:num(grade.get(k,v),p+".grade."+k,lo,hi) for k,(v,lo,hi) in GRADE.items()},
            zoomPan=dict(enabled=boolean(zoom.get("enabled",False),p+".zoomPan.enabled"),
                         startBox=box(zoom.get("startBox",UNIT),p+".zoomPan.startBox",True),
                         endBox=box(zoom.get("endBox",UNIT),p+".zoomPan.endBox",True))))
        keys = keyframes(d.get("keyframes",{}),p+".keyframes",KEY_CHANNELS|GRADE)
        if keys:
            segments[-1]["keyframes"] = keys
        if "volume" in d:
            segments[-1]["volume"] = num(d["volume"],p+".volume",0,2)
    segmap = {s["id"]:s for s in segments}
    runs, frames = video_timeline(segments)
    if not 0 <= frames <= MAX_FRAMES:
        fail("segments","program duration must be between 0 and 24 hours")
    out = dict(schemaVersion=5,meta=meta,theme=theme,segments=segments)
    for name in ("cards","freeElements"):
        out[name] = []
        for i,d in enumerate(array(config.get(name,[]),name)):
            p = f"{name}[{i}]"
            item = visual(d,p,name=="cards",theme,segmap)
            if name=="freeElements" and d.get("segmentId") is not None:
                link=identity(d["segmentId"],p+".segmentId")
                if link not in segmap:
                    fail(p+".segmentId","unknown segment")
                item["segmentId"]=link
            if item.get("type")=="logo" and "file" in d:
                image=asset_id(d["file"],p+".file")
                if media_info.get(image,{}).get("kind")!="image":
                    fail(p+".file","expected an image in the media manifest")
                item["file"]=image
            register(item["id"],p+".id")
            out[name].append(item)
    out["markers"] = []
    marker_frames = set()
    for i,raw in enumerate(array(config.get("markers",[]),"markers")):
        p = f"markers[{i}]"
        d = object_(raw,p)
        frame = integer(d.get("frame"),p+".frame",0,MAX_FRAMES-1)
        if frame in marker_frames:
            fail(p+".frame","only one marker is allowed per frame")
        marker_frames.add(frame)
        out["markers"].append(dict(id=register(d.get("id"),p+".id"),frame=frame,label=string(d.get("label",""),p+".label"),
                                   color=color(d.get("color",theme["orange"]),p+".color")))
    raw_tracks = object_(object_(config.get("audio",{}),"audio").get("tracks",{}),"audio.tracks")
    tracks = {}
    out["audio"] = dict(tracks=tracks)
    for key,default in zip(TRACKS,(.85,.34,1)):
        base = "audio.tracks."+key
        track = object_(raw_tracks.get(key,{}),base)
        # The authored track envelope can recover after a temporary program trim.
        tracks[key] = dict(controls(track,base,MAX_FRAMES*SAMPLES,default),clips=[])
        for i,raw in enumerate(array(track.get("clips",[]),base+".clips")):
            p = f"{base}.clips[{i}]"
            d = object_(raw,p)
            cap = MAX_FRAMES*SAMPLES
            ref = {}
            if key=="game":
                sid = identity(d.get("segmentId"),p+".segmentId")
                if sid not in segmap:
                    fail(p+".segmentId","unknown segment")
                ref["segmentId"] = sid
                s = segmap[sid]
                cap = s["frameCount"]*SAMPLES
                source_cap = s["retime"]["lengthFrames"]*SAMPLES
            else:
                asset = asset_id(d.get("file"),p+".file")
                info=media_info.get(asset,{})
                source_cap = info.get("samples",0) if info.get("kind")=="audio" else 0
                ref["file"] = asset
            a = integer(d.get("startSample"),p+".startSample",0,cap-1)
            b = integer(d.get("endSample"),p+".endSample",a+1,cap)
            phase = window(d.get("window",dict(offset=0,length=b-a)),p+".window",b-a)
            source = integer(d.get("sourceSample",0),p+".sourceSample",0,max(0,source_cap-1))
            if not source_cap:
                fail(p+".file","asset is absent or has no decoded audio")
            tracks[key]["clips"].append(dict(controls(d,p,phase["length"]),**ref,
                id=register(d.get("id"),p+".id"), startSample=a,endSample=b,sourceSample=source,window=phase))
    wa = object_(config.get("workArea", {}), "workArea")
    in_f = wa.get("inFrame")
    out_f = wa.get("outFrame")
    if in_f is not None:
        in_f = integer(in_f, "workArea.inFrame", 0, MAX_FRAMES)
    if out_f is not None:
        out_f = integer(out_f, "workArea.outFrame", 0, MAX_FRAMES)
    if in_f is not None and out_f is not None and out_f <= in_f:
        in_f, out_f = None, None
    out["workArea"] = dict(inFrame=in_f, outFrame=out_f)
    ui_raw = object_(config.get("ui", {}), "ui")
    valid_lanes = ("segment", "card", "element", "game", "bgm", "sfx")
    valid_guides = ("none", "safe169", "thirds", "hud-smo", "youtube")
    out["ui"] = dict(
        lockedLanes=[choice(x, "ui.lockedLanes", valid_lanes) for x in array(ui_raw.get("lockedLanes", []), "ui.lockedLanes")],
        hiddenLanes=[choice(x, "ui.hiddenLanes", ("card", "element")) for x in array(ui_raw.get("hiddenLanes", []), "ui.hiddenLanes")],
        safeGuide=choice(ui_raw.get("safeGuide", "none"), "ui.safeGuide", valid_guides),
    )
    return out


def video_timeline(segments):
    runs = []
    for s in segments:
        if s["disabled"]:
            continue
        if (not runs or runs[-1]["continuityId"] != s["continuityId"]
            or runs[-1]["source"]!=s["source"] or runs[-1]["sourceTail"]!=s["srcStartTick"]
            or runs[-1]["cut"]["type"] != "none"):
            runs.append(dict(continuityId=s["continuityId"],source=s["source"],length=0,children=[]))
        r = runs[-1]
        r["children"].append(dict(id=s["id"],offset=r["length"],length=s["frameCount"]))
        r["length"] += s["frameCount"]
        r["cut"] = s["transitionOut"]
        r["sourceTail"] = s["srcEndTick"]
    cursor = 0
    for i,r in enumerate(runs):
        size = r["length"]
        cut = r["cut"]
        next_size = runs[i+1]["length"] if i+1<len(runs) else 0
        max_side = min(size//2,next_size//2)
        overlap = min(max_side,cut["durationFrames"]) if cut["type"] in ("crossfade","wipe-left") else 0
        overlap = overlap if overlap>=2 else 0
        half = min(max_side,cut["durationFrames"]//2) if cut["type"] in ("flash-orange","zoom-punch","fade-black","fade-white") else 0
        r.update(start=cursor,end=cursor+size,overlap=overlap,half=half)
        del r["sourceTail"]
        cursor += size-overlap
    return runs,cursor


def compile_timeline(cfg):
    runs,n = video_timeline(cfg["segments"])
    segments = {s["id"]:s for s in cfg["segments"]}
    spans = []
    for i,r in enumerate(runs):
        for child in r["children"]:
            start = r["start"]+child["offset"]
            s = segments[child["id"]]
            spans.append(dict(id=s["id"],source=s["source"],start=start,end=start+child["length"],run=i,offset=child["offset"],
                              sourceStartTick=s["retime"]["startTick"],sourceEndTick=s["retime"]["endTick"],
                              sourceOffset=s["retime"]["offsetFrame"],sourceStep=quant(Fraction(str(s["speed"]))*100)*2000))
    visuals = sorted((dict(id=x["id"],kind=kind,start=x["startFrame"],end=min(n,x["endFrame"]),z=x["z"])
                      for kind,key in (("card","cards"),("element","freeElements")) for x in cfg[key]
                      if x["startFrame"]<n and not segments.get(x.get("segmentId"),{}).get("disabled")),
                     key=lambda x:(x["z"],x["id"]))
    total = n*SAMPLES
    placements = []
    by_id = {s["id"]:s for s in spans}
    for key in TRACKS:
        track = cfg["audio"]["tracks"][key]
        for clip in track["clips"]:
            segment = by_id.get(clip.get("segmentId"))
            if key=="game" and not segment:
                continue
            base = segment["start"]*SAMPLES if segment else 0
            start,end = base+clip["startSample"],min(total,base+clip["endSample"])
            if start>=end:
                continue
            placements.append(dict(id=clip["id"],track=key,start=start,end=end,sourceSample=clip["sourceSample"],
                                   run=segment["run"] if segment else None,segmentId=clip.get("segmentId"),
                                   file=clip.get("file"),enabled=False,solo=clip["solo"],mute=clip["mute"]))
    any_solo = any( p["solo"] or cfg["audio"]["tracks"][p["track"]]["solo"] for p in placements)
    solo_tracks = {p["track"] for p in placements if p["solo"]}
    for p in placements:
        t = cfg["audio"]["tracks"][p["track"]]
        p["enabled"] = (p["solo"] or t["solo"] and p["track"] not in solo_tracks and not p["mute"]
                        if any_solo else not t["mute"] and not p["mute"])
    return dict(version=VERSION,frames=n,samples=total,runs=runs,video=spans,visuals=visuals,audio=placements,
                markers=[m for m in cfg["markers"] if m["frame"]<n])


def configuration(root, path=None, cache=None):
    root_res = Path(root).resolve()
    path = Path(path).resolve() if path else config_path_for(root_res)
    raw = path.read_bytes()
    cfg = object_(json.loads(raw),"$")
    media = media_manifest(root_res,cfg,cache)
    return normalize_config(cfg,media),media,digest(raw)


def default_empty_config(slug, title, template="blank", channel_handle="", channel_socials=""):
    safe_guide = "hud-smo" if template == "gameplay" else "safe169" if template == "shorts" else "none"
    return {
        "schemaVersion": 5,
        "meta": {
            "slug": slug,
            "title": title,
            "fps": 30,
            "width": 1920,
            "height": 1080,
            "logoSrc": "/engine-assets/default_logo.png",
            "channelHandle": channel_handle[:64],
            "channelSocials": channel_socials[:64],
        },
        "theme": {
            "orange": "#FF6B1A",
            "amber": "#FFB347",
            "navy": "#0B1020",
            "cyan": "#00E5FF",
            "cardAlpha": 0.7,
            "dockScale": 0.6828,
            "dockX": 561,
            "dockY": 153,
        },
        "segments": [],
        "cards": [],
        "freeElements": [],
        "markers": [],
        "audio": {
            "tracks": {
                "game": {"volume": 0.85, "mute": False, "solo": False, "fadeIn": 0, "fadeOut": 0, "clips": []},
                "bgm": {"volume": 0.34, "mute": False, "solo": False, "fadeIn": 0, "fadeOut": 0, "clips": []},
                "sfx": {"volume": 1, "mute": False, "solo": False, "fadeIn": 0, "fadeOut": 0, "clips": []},
            }
        },
        "workArea": {"inFrame": None, "outFrame": None},
        "ui": {"lockedLanes": [], "hiddenLanes": [], "safeGuide": safe_guide},
    }
