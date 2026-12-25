"""Import and enumerate local Studio media."""
import os
import re
import subprocess
import unicodedata
import uuid
from pathlib import Path

from render_preview import CACHE, RENDER_LOCK, ff, video_encode_args, workspace
from studio_model import FPS, Invalid, contained, digest, media_path, probe_assets, stable
from studio_paths import ENGINE_ASSETS

IMPORT_DIRS = {"video": ("input/imports", ".mp4"), "audio": ("assets/imports", ".wav"),
               "image": ("assets/imports", ".png")}
INPUTS = {
    "video": {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".mts", ".m2ts"},
    "audio": {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"},
    "image": {".jpg", ".jpeg", ".png", ".webp"},
}
FORMATS = "mov,matroska,webm,avi,mpegts,wav,mp3,flac,aac,ogg"
IMAGES = ("JPEG", "PNG", "WEBP")
MAX_UPLOAD = 1024**3


def catalog(root, referenced, cache):
    assets = dict(referenced)
    for kind, (folder, suffix) in (*IMPORT_DIRS.items(), ("audio", ("assets/audio", ".wav"))):
        directory = contained(root, folder)
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*"+suffix)):
            if not path.is_file():
                continue
            asset = "/" + folder + "/" + path.name
            try:
                assets.update(probe_assets(root, {asset: kind}, cache))
            except (Invalid, OSError, subprocess.SubprocessError):
                continue
    engine_audio = ENGINE_ASSETS / "audio"
    if engine_audio.is_dir():
        for path in sorted(engine_audio.glob("*.wav")):
            if not path.is_file():
                continue
            asset = "/engine-assets/audio/" + path.name
            if asset not in assets:
                try:
                    info = probe_assets(root, {asset: "audio"}, cache)[asset]
                    assets[asset] = dict(info, builtin=True)
                except (Invalid, OSError, subprocess.SubprocessError):
                    continue
    return assets


def ensure_thumbnail(root, asset, frame=0):
    """Generate and cache a static 160x90 JPEG thumbnail for a video asset (low CPU)."""
    src = media_path(root, asset)
    stat = src.stat()
    frame = max(0, int(frame))
    sig = digest(stable([asset, stat.st_size, stat.st_mtime_ns, frame]))[:24]
    dest = contained(root, f"{CACHE}/thumbs/{sig}.jpg")
    if dest.is_file():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    ts = f"{frame / FPS:.4f}"
    with workspace(root) as job:
        tmp = job / "thumb.jpg"
        vf = "scale=160:90:force_original_aspect_ratio=decrease,pad=160:90:(ow-iw)/2:(oh-ih)/2:color=0x0E1016"
        ff(["-protocol_whitelist", "file", "-threads", "1", "-ss", ts, "-i", src,
            "-frames:v", "1", "-vf", vf, "-q:v", "4", tmp], job, timeout=30)
        os.replace(tmp, dest)
    return dest


def safe_stem(name):
    stem = unicodedata.normalize("NFKC", Path(name).stem).strip()
    return re.sub(r"[^\w.-]+", "-", stem, flags=re.UNICODE).strip(" .-_")[:80] or "recurso"


def import_media(root, filename, length, stream):
    suffix = Path(filename).suffix.lower()
    kind = next((k for k, extensions in INPUTS.items() if suffix in extensions), None)
    if kind is None:
        raise Invalid("Formato de archivo no admitido")
    folder, ext = IMPORT_DIRS[kind]
    name = safe_stem(filename) + "--" + uuid.uuid4().hex[:12] + ext
    asset = "/" + folder + "/" + name
    dest = contained(root, asset[1:])
    if not dest.is_relative_to(root / folder.split("/")[0]):
        raise Invalid("Import folder escapes the project directory")
    with workspace(root) as job:
        raw = job / ("upload" + suffix)
        with raw.open("wb") as file:
            while length:
                part = stream.read(min(length, 256*1024))
                if not part:
                    raise Invalid("Upload was incomplete")
                file.write(part)
                length -= len(part)
        staged = job / asset[1:]
        staged.parent.mkdir(parents=True)
        with RENDER_LOCK:
            try:
                encode_import(raw, staged, kind, job)
                info = probe_assets(job, {asset: kind}, {})[asset]
            except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                raise Invalid("No se pudo importar el recurso. " + str(error)[-1500:]) from error
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged, dest)
    return dict(asset=asset, info=info)


def encode_import(raw, staged, kind, job):
    if kind == "image":
        from PIL import Image, ImageOps
        with Image.open(raw, formats=IMAGES) as image:
            if image.width*image.height > 64_000_000 or getattr(image,"is_animated",False):
                raise Invalid("Image must be static and up to 64 megapixels")
            image = ImageOps.exif_transpose(image).convert("RGBA")
            image.thumbnail((3840, 3840), Image.Resampling.LANCZOS)
            image.save(staged)
        return
    source = ["-protocol_whitelist", "file", "-format_whitelist", FORMATS, "-threads", "2", "-i", raw]
    if kind == "audio":
        ff([*source, "-map", "0:a:0", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", staged], job, timeout=3600)
    else:
        fit = "scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1"
        filters = fit + ",pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p"
        ff([*source, "-map", "0:v:0", "-map", "0:a:0?", "-vf", filters, *video_encode_args(),
            "-af", "aresample=48000:async=1:first_pts=0", "-ac", "2", "-c:a", "aac",
            "-video_track_timescale", "6000000", "-movflags", "+faststart", staged], job, timeout=3600)
