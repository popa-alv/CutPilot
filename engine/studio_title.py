"""Local HyperFrames title masters and 540p-derived artwork."""
import json
import os
from pathlib import Path
from pathlib import Path

from studio_model import FFMPEG, NODE, TITLE_FRAMES, TITLE_H, TITLE_W, contained, digest, stable
from studio_paths import HYPERFRAMES_PKG, HYPERFRAMES_TEMPLATE

PACKAGE = HYPERFRAMES_PKG
VERSION = "0.9.33"
COLUMNS = 6
TITLE_FILES = ("index.html", "vendor/gsap.min.js", "vendor/space-grotesk-latin-wght-normal.woff2")


def template_stamp(root=None):
    return [VERSION, *(digest((HYPERFRAMES_TEMPLATE / name).read_bytes()) for name in TITLE_FILES)]


def title_index(phase, length):
    return (2*phase*(TITLE_FRAMES-1)+max(1,length-1))//(2*max(1,length-1))


def local_chrome():
    override = os.environ.get("HYPERFRAMES_BROWSER_PATH")
    candidates = [Path(override)] if override else [
        Path(base)/"Google/Chrome/Application/chrome.exe"
        for key in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA")
        if (base:=os.environ.get(key))
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise RuntimeError("Local Chrome not found. Set HYPERFRAMES_BROWSER_PATH to the browser executable path.")


def title_cache(root, item):
    from PIL import Image
    from render_preview import CACHE, RENDER_LOCK, command, workspace

    params = {k:item[k] for k in ("text","color","intensity")}
    key = digest(stable([template_stamp(root),params]))
    directory = contained(root,f"{CACHE}/hf-title/{key}")
    if directory.is_dir():
        return directory
    with RENDER_LOCK:
        if directory.is_dir():
            return directory
        if not (PACKAGE/"package.json").is_file() or json.loads((PACKAGE/"package.json").read_bytes())["version"] != VERSION:
            raise RuntimeError(f"Title rendering requires local HyperFrames {VERSION} at {PACKAGE}")
        directory.parent.mkdir(parents=True,exist_ok=True)
        with workspace(root) as job:
            captures, staged = job/"frames", job/"title"
            staged.mkdir()
            variables = job/"variables.json"
            variables.write_bytes(stable(params))
            runtime = contained(root,f"{CACHE}/hf-runtime")
            env = dict(os.environ, DO_NOT_TRACK="1", HYPERFRAMES_NO_TELEMETRY="1",
                       HYPERFRAMES_CONFIG_DIR=str(runtime/"config"),HYPERFRAMES_CACHE_DIR=str(runtime/"cache"),
                       HYPERFRAMES_FFMPEG_PATH=str(FFMPEG),HYPERFRAMES_BROWSER_PATH=str(local_chrome()))
            ffmpeg_dir = str(FFMPEG.parent)
            if ffmpeg_dir and ffmpeg_dir != ".":
                env["PATH"] = ffmpeg_dir + os.pathsep + env["PATH"]
            command([NODE,PACKAGE/"bin/hyperframes.mjs","render",HYPERFRAMES_TEMPLATE,"--format","png-sequence",
                     "--fps","30","--workers","1","--no-browser-gpu","--strict-variables",
                     "--variables-file",variables,"--output",captures],job,env=env,stdout=-1,stderr=-1,timeout=180)
            frames = sorted(captures.glob("frame_*.png"))
            if len(frames)!=TITLE_FRAMES:
                raise RuntimeError(f"HyperFrames produced {len(frames)} frames; expected {TITLE_FRAMES}.")
            w,h = TITLE_W//2,TITLE_H//2
            atlas = Image.new("RGBA",(w*COLUMNS,h*((TITLE_FRAMES+COLUMNS-1)//COLUMNS)))
            for i,path in enumerate(frames):
                with Image.open(path) as frame:
                    if frame.size!=(1920,1080) or frame.mode!="RGBA" or frame.getpixel((1919,1079))[3]!=0:
                        raise RuntimeError("HyperFrames did not output the expected transparent RGBA canvas")
                    crop = frame.crop((0,0,TITLE_W,TITLE_H))
                crop.save(staged/f"{i:02}.png")
                atlas.paste(crop.resize((w,h),Image.Resampling.LANCZOS),(i%COLUMNS*w,i//COLUMNS*h))
            atlas.save(staged/"preview-540.png")
            os.replace(staged,directory)
    return directory
