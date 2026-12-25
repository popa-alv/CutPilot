"""Loopback-only CutPilot multi-project HTTP API with optimistic revisions and cancelable render jobs."""
import base64
import json
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import uuid
from array import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from build_capcut import export_draft, publish_export, write_spec
from studio_library import MAX_UPLOAD, catalog, ensure_thumbnail, import_media
from studio_projects import ProjectManager
from studio_title import title_cache, title_index
from render_preview import (
    CACHE, LEGACY_MP4, LEGACY_QA, command, ensure_revision, ff, from_cache, get_mix,
    latest_mp4, prepare_pcm, publish_mp4, retime_id, revision_key, signature, video_encode_args, workspace,
)
from studio_model import (
    NODE, VERSION, Invalid, atomic_write, configuration, contained, digest, integer,
    media_manifest, media_path, normalize_config, stable,
)
from studio_paths import (
    APP_DATA_DIR, ENGINE_ASSETS, ENGINE_ROOT, PROJECTS_DIR, WEB_ROOT, config_path_for,
)

MAX_BODY = 8 * 1024 * 1024
MAX_BUNDLE_UPLOAD = 2 * 1024**3  # 2 GiB
BLOCK = 128 * 1024
SHA = re.compile(r"[0-9a-f]{64}\Z")
RANGE = re.compile(r"bytes=(\d*)-(\d*)\Z")


def identity_for(studio):
    ctx = studio.active
    return dict(
        service="cutpilot",
        protocol=6,
        activeSlug=ctx.slug,
        activeProject=str(ctx.root),
        engineRoot=str(ENGINE_ROOT),
        projectsDir=str(studio.manager.projects_dir),
        project=digest(os.path.normcase(str(ctx.root)).encode("utf-8")),
    )


class Rejected(Exception):
    def __init__(self, status, message, **extra):
        self.status = status
        self.data = dict(error=message, **extra)


class ProjectContext:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.slug = self.root.name
        self.config = config_path_for(self.root)
        self.saves = threading.RLock()
        self.probes = {}


class Studio:
    def __init__(self, initial_project: Path = None, projects_dir: Path = PROJECTS_DIR, persist_state: bool = None):
        self.manager = ProjectManager(projects_dir)
        self.persist_state = (self.manager.projects_dir == PROJECTS_DIR.resolve()) if persist_state is None else bool(persist_state)
        self.switch_lock = threading.RLock()
        self.jobs_lock = threading.RLock()
        self.jobs = {}
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cutpilot-export")
        self.active = self._resolve_initial_context(initial_project)

    def _resolve_initial_context(self, initial_project: Path = None) -> ProjectContext:
        if initial_project is not None:
            p = Path(initial_project).resolve()
            if p.is_dir():
                return ProjectContext(p)
        state_file = APP_DATA_DIR / "app_state.json"
        if self.persist_state and state_file.is_file():
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
                slug = data.get("lastSlug")
                if slug:
                    cand = self.manager.safe_project_dir(slug)
                    if cand.is_dir():
                        return ProjectContext(cand)
                lp = Path(data.get("lastProject", ""))
                if lp.is_dir() and config_path_for(lp).is_file():
                    return ProjectContext(lp)
            except Exception:
                pass
        projects = self.manager.list_projects()
        if projects:
            return ProjectContext(self.manager.safe_project_dir(projects[0]["slug"]))
        created = self.manager.create_project("Mi primer proyecto", slug="mi-primer-proyecto", template="blank")
        return ProjectContext(self.manager.safe_project_dir(created["slug"]))

    def _persist_last_project(self, ctx: ProjectContext):
        if not self.persist_state:
            return
        try:
            APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
            atomic_write(
                APP_DATA_DIR / "app_state.json",
                stable({"lastSlug": ctx.slug, "lastProject": str(ctx.root)}),
            )
        except OSError:
            pass

    @property
    def root(self) -> Path:
        return self.active.root

    @property
    def config(self) -> Path:
        return self.active.config

    @property
    def saves(self):
        return self.active.saves

    @property
    def probes(self):
        return self.active.probes

    def has_active_render(self) -> bool:
        with self.jobs_lock:
            return any(j["state"] in ("queued", "running") for j in self.jobs.values())

    def switch_project(self, slug: str) -> dict:
        if self.has_active_render():
            raise Rejected(409, "An export is currently running. Cancel it or wait for it to finish before switching projects.")
        with self.switch_lock:
            folder = self.manager.safe_project_dir(slug)
            if not folder.is_dir():
                raise Rejected(404, f"Proyecto no encontrado: {slug}")
            self.active = ProjectContext(folder)
            self._persist_last_project(self.active)
            summary = self.manager.get_project(self.active.slug, active_slug=self.active.slug)
            return {"project": summary, "activeSlug": self.active.slug}

    def normalized(self, raw, ctx: ProjectContext = None):
        ctx = ctx or self.active
        with ctx.saves:
            probed = media_manifest(ctx.root, raw, ctx.probes)
        return normalize_config(raw, probed), probed

    def current(self, ctx: ProjectContext = None):
        ctx = ctx or self.active
        with ctx.saves:
            return configuration(ctx.root, ctx.config, ctx.probes)

    @contextmanager
    def edit_lock(self, ctx: ProjectContext = None):
        ctx = ctx or self.active
        path = contained(ctx.root, f"{CACHE}/edit.lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        with ctx.saves, path.open("a+b") as lock:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def save(self, requested, etag):
        ctx = self.active
        cfg, _ = self.normalized(requested, ctx)
        raw = stable(cfg)
        with self.edit_lock(ctx):
            previous = ctx.config.read_bytes()
            revision = digest(previous)
            if etag != '"' + revision + '"' and raw != previous:
                raise Rejected(412, "Saved edit changed on disk. Reload it or export your changes.", revision=revision)
            if raw != previous:
                target = ctx.root / "edit_config.json"
                atomic_write(target, raw)
                ctx.config = target
                self.manager.touch_project_meta(ctx.root, title=cfg["meta"].get("title"))
        return digest(raw)

    def restore_snapshot(self, snap_id: str, etag: str):
        ctx = self.active
        if etag is None:
            raise Rejected(428, "Se requiere If-Match para restaurar un snapshot.")
        snap_cfg = self.manager.load_snapshot_config(ctx.slug, snap_id)
        cfg, _ = self.normalized(snap_cfg, ctx)
        raw = stable(cfg)
        with self.edit_lock(ctx):
            previous = ctx.config.read_bytes()
            revision = digest(previous)
            if etag != '"' + revision + '"':
                raise Rejected(412, "Project changed before restoring snapshot.", revision=revision)
            self.manager.create_snapshot(ctx.slug, label="Auto-backup antes de restaurar")
            target = ctx.root / "edit_config.json"
            atomic_write(target, raw)
            ctx.config = target
            self.manager.touch_project_meta(ctx.root, title=cfg["meta"].get("title"))
        return cfg, digest(raw)

    def proposal(self, body, condition=None, apply=False):
        ctx = self.active
        base, requested = body.get("baseRevision"), body.get("config")
        if set(body) != {"baseRevision", "config"} or not isinstance(base, str) or not SHA.fullmatch(base):
            raise Rejected(422, "Se requiere un JSON con baseRevision y config")
        if not isinstance(requested, dict) or requested.get("schemaVersion") not in (4, 5):
            raise Rejected(422, "config debe usar schemaVersion 4 o 5")
        if apply and condition is None:
            raise Rejected(428, "Se requiere If-Match para aplicar la propuesta")
        if apply and condition != '"' + base + '"':
            raise Rejected(412, "If-Match header must match baseRevision")
        with ctx.saves:
            previous = ctx.config.read_bytes()
            revision = digest(previous)
            if base != revision:
                raise Rejected(412, "Proposal is based on an older revision.", revision=revision)
            current, _ = self.normalized(json.loads(previous), ctx)
            cfg, media = self.normalized(requested, ctx)
            if cfg["meta"]["slug"] != current["meta"]["slug"]:
                raise Rejected(422, "meta.slug debe identificar este proyecto")
            changed = current != cfg
            result = dict(config=cfg, baseRevision=base, revision=revision, changed=changed, media=media)
        if apply:
            with self.edit_lock(ctx):
                revision = digest(ctx.config.read_bytes())
                if revision != base:
                    raise Rejected(412, "Saved revision changed.", revision=revision)
                if changed:
                    raw = stable(cfg)
                    target = ctx.root / "edit_config.json"
                    atomic_write(target, raw)
                    ctx.config = target
                    self.manager.touch_project_meta(ctx.root, title=cfg["meta"].get("title"))
                    result.update(revision=digest(raw), storedSchema=5)
        return result

    def queue(self, revision, kind, options=None):
        ctx = self.active
        cfg, media, current = self.current(ctx)
        if revision != current:
            raise Rejected(409, "Requested revision is no longer current.", revision=current)
        if not cfg["segments"] or all(s.get("disabled") for s in cfg["segments"]):
            raise Rejected(422, "Add at least one active video clip before exporting.")
        options = options or {}
        key = revision_key(cfg, media)
        with self.jobs_lock:
            jobid = uuid.uuid4().hex
            cancel_event = threading.Event()
            self.jobs[jobid] = dict(
                jobId=jobid,
                slug=ctx.slug,
                revision=revision,
                composition=key,
                kind=kind,
                state="queued",
                stage="En cola",
                _cancel=cancel_event,
                _proc=None,
            )
            self.pool.submit(self.render, jobid, ctx.root, cfg, media, revision, kind, options, cancel_event)
        return dict(jobId=jobid, revision=revision, kind=kind)

    def cancel_job(self, jobid: str) -> dict:
        with self.jobs_lock:
            job = self.jobs.get(jobid)
            if not job:
                raise Rejected(404, "Export job not found.")
            if job["state"] in ("succeeded", "failed", "canceled"):
                return self._public_job(job)
            job["_cancel"].set()
            proc = job.get("_proc")
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            job["state"] = "canceled"
            job["stage"] = "Cancelado"
            return self._public_job(job)

    def _public_job(self, job: dict) -> dict:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def job_update(self, id_, **values):
        with self.jobs_lock:
            if id_ in self.jobs:
                self.jobs[id_].update(values)

    def render(self, id_, project_root: Path, cfg, media, revision, kind, options, cancel_event):
        def status(stage):
            if cancel_event.is_set():
                raise RuntimeError("Export canceled by user")
            self.job_update(id_, state="running", stage=stage)

        def register_proc(proc):
            with self.jobs_lock:
                if id_ in self.jobs:
                    self.jobs[id_]["_proc"] = proc

        try:
            if media_manifest(project_root, cfg) != media:
                raise RuntimeError("Los medios de entrada cambiaron antes de exportar")
            if kind == "kdenlive":
                from build_kdenlive import build_kdenlive_project
                status("Generar proyecto Kdenlive")
                out_path = build_kdenlive_project(project_root, cfg, media)
                result = {"kdenlive": out_path.relative_to(project_root).as_posix(), "savedRevision": revision}
                self.job_update(id_, state="succeeded", stage="complete", output=result)
                return

            if kind == "mp4" and options:
                from render_preview import export_mp4
                result = export_mp4(project_root, cfg, media, revision, options, status,
                                    cancel_event=cancel_event, register_proc=register_proc)
                self.job_update(id_, state="succeeded", stage="complete", output=result)
                return

            render = ensure_revision(project_root, cfg, media, status,
                                     cancel_event=cancel_event, register_proc=register_proc)
            result = dict(render, savedRevision=revision)
            if media_manifest(project_root, cfg) != media:
                raise RuntimeError("Input media changed during export")
            if kind == "mp4":
                status("Validar y publicar MP4")
                result = publish_mp4(project_root, render, cfg, media, revision)
            elif kind == "capcut-spec":
                status("Writing CapCut spec")
                result["spec"] = write_spec(project_root, cfg, media, render).relative_to(project_root).as_posix()
            else:
                result.update(export_draft(project_root, cfg, media, render, status))
                if kind == "legacy":
                    status("Validar y publicar")
                    publish_export(project_root, result)
            self.job_update(id_, state="succeeded", stage="complete", output=result)
        except Exception as error:
            if cancel_event.is_set():
                self.job_update(id_, state="canceled", stage="Canceled", diagnostic="Export canceled by user")
            else:
                self.job_update(id_, state="failed", stage=self.jobs[id_]["stage"], diagnostic=str(error)[-5000:])
        finally:
            register_proc(None)

    def get_job(self, id_):
        with self.jobs_lock:
            if id_ not in self.jobs:
                raise Rejected(404, "Export job not found.")
            return self._public_job(self.jobs[id_])

    def save_annotation(self, frame, data_url):
        ctx = self.active
        frame = integer(frame, "frame", 0)
        if not isinstance(data_url, str):
            raise Rejected(422, "Se requiere imageDataUrl")
        m = re.fullmatch(r"data:image/png;base64,([A-Za-z0-9+/=\s]+)", data_url.strip())
        if not m:
            raise Rejected(422, "Invalid base64 PNG format")
        raw = base64.b64decode(m.group(1))
        folder = contained(ctx.root, f"{CACHE}/annotated")
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"frame_{frame:05d}.png"
        latest = folder / "latest.png"
        atomic_write(dest, raw)
        atomic_write(latest, raw)
        return dict(
            frame=frame,
            path=str(dest),
            latestPath=str(latest),
            relativePath=dest.relative_to(ctx.root).as_posix(),
            projectRoot=str(ctx.root),
            configPath=str(ctx.config),
        )

    def media_ids(self, cfg, media):
        return {
            s["id"]: retime_id(s["source"], s, media)
            for s in cfg["segments"]
            if media[s["source"]]["audioStream"] is not None
        }

    def preview_proxy(self, source):
        ctx = self.active
        st = source.stat()
        key = signature([source.relative_to(ctx.root).as_posix(), st.st_size, st.st_mtime_ns, "proxy-540p-v2"])

        def write(job, dest):
            ff([
                "-i", source, "-vf", "scale=960:540:flags=bilinear,format=yuv420p",
                "-r", "30", *video_encode_args(), "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart", dest,
            ], job)

        try:
            return from_cache(ctx.root, "proxy", key, "mp4", write)
        except Exception:
            return source

    def peaks(self, asset, bucket, first, count):
        ctx = self.active
        cfg, media, _ = self.current(ctx)
        if asset in media and media[asset]["kind"] == "audio":
            path = prepare_pcm(ctx.root, asset, media)
        else:
            ids = self.media_ids(cfg, media)
            segment = next((s for s in cfg["segments"] if ids.get(s["id"]) == asset), None)
            if not segment:
                raise Rejected(404, "Asset is absent from the audio manifest")
            path = prepare_pcm(ctx.root, segment["source"], media, segment)
        key = signature([path.name, path.stat().st_size, path.stat().st_mtime_ns, bucket, VERSION, "peaks-2"])

        def write(job, dest):
            base_bucket = 32

            def extract(stage, output):
                raw = stage / "pcm.bin"
                ff(["-i", path, "-map", "0:a:0", "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "2", "-f", "f32le", raw], stage)
                low, high, total = [], [], 0
                with raw.open("rb") as file:
                    while buf := file.read(base_bucket * 8):
                        values = array("f")
                        values.frombytes(buf)
                        total += len(values) // 2
                        low.append(min(values))
                        high.append(max(values))
                output.write_bytes(stable(dict(totalSamples=total, min=low, max=high)))

            stat = path.stat()
            base = from_cache(ctx.root, "peaks-base", signature([path.name, stat.st_size, stat.st_mtime_ns, VERSION]), "json", extract)
            data = json.loads(base.read_bytes())
            ratio = bucket // base_bucket
            lo, hi = data["min"], data["max"]
            merged = dict(
                totalSamples=data["totalSamples"],
                min=[min(lo[i:i + ratio]) for i in range(0, len(lo), ratio)],
                max=[max(hi[i:i + ratio]) for i in range(0, len(hi), ratio)],
            )
            dest.write_bytes(stable(merged))

        cache = from_cache(ctx.root, "peaks", key, "json", write)
        data = json.loads(cache.read_bytes())
        last = min(first + count, len(data["min"]))
        return dict(
            asset=asset, sampleRate=48000, bucket=bucket, totalSamples=data["totalSamples"],
            firstBucket=first, count=max(0, last - first),
            min=data["min"][first:last], max=data["max"][first:last],
        )

    def layout(self, cfg, media, item_id, frame, generation, proof=False):
        ctx = self.active
        item = next((x for x in cfg["cards"] + cfg["freeElements"] if x["id"] == item_id), None)
        if not item:
            raise Rejected(404, "Visual item does not exist")
        frame = integer(frame, "frame", 0)
        if item.get("type") == "hfTitle":
            folder = title_cache(ctx.root, item)
            bounds = item["box"]
            if not proof:
                return dict(frame=frame, generation=generation, atlas=f"/api/title/{folder.name}/preview-540.png")
            phase = item["window"]
            local = max(0, min(item["endFrame"] - item["startFrame"] - 1, frame - item["startFrame"]))
            index = title_index(phase["offset"] + local, phase["length"])
            png = contained(ctx.root, folder / f"{index:02}.png").read_bytes()
            return dict(frame=frame, generation=generation, bounds=bounds,
                        png="data:image/png;base64," + base64.b64encode(png).decode("ascii"))
        paint = {
            k: v for k, v in item.items()
            if k not in ("id", "z", "window", "startFrame", "endFrame", "animIn", "animOut", "animInDur", "animOutDur", "segmentId", "keyframes")
        }
        from render_preview import RENDER_LOCK
        logo = item.get("file", cfg["meta"]["logoSrc"]) if item.get("mode") == 1 or item.get("type") == "logo" else None
        meta_extra = (cfg["meta"].get("channelHandle"), cfg["meta"].get("channelSocials")) if item.get("mode") == 1 else None
        key = signature([
            paint, media.get(logo), meta_extra, VERSION,
            digest((WEB_ROOT / "studio-core.js").read_bytes()),
            digest((ENGINE_ROOT / "gen_overlays.mjs").read_bytes()),
        ])
        folder = contained(ctx.root, f"{CACHE}/layouts/{key}")
        metadata = folder / "layout.json"
        with RENDER_LOCK:
            if not metadata.is_file():
                with workspace(ctx.root) as job:
                    authorized = job / "config.json"
                    assets = job / "media.json"
                    authorized.write_bytes(stable(cfg))
                    assets.write_bytes(stable(media))
                    result = command(
                        [NODE, ENGINE_ROOT / "gen_overlays.mjs", "--engine", ENGINE_ROOT,
                         "--project", ctx.root, "--config", authorized,
                         "--manifest", assets, "--output", folder, "--item", item_id],
                        job, stdout=-1, stderr=-1,
                    )
                    atomic_write(metadata, result.stdout)
        response = json.loads(metadata.read_bytes())
        png = contained(ctx.root, folder / response["file"]).read_bytes()
        return dict(response, frame=frame, generation=generation,
                    png="data:image/png;base64," + base64.b64encode(png).decode("ascii"))

    def render_frame_file(self, cfg, media, frame):
        from studio_model import compile_timeline
        from render_preview import frame_proof
        ctx = self.active
        timeline = compile_timeline(cfg)
        if timeline["frames"] <= 0:
            raise Rejected(422, "Project has no video frames.")
        frame = integer(frame, "frame", 0, timeline["frames"] - 1)
        rev = revision_key(cfg, media)
        key = signature([rev, frame])

        def generate(job, dest):
            frame_proof(ctx.root, cfg, media, timeline, frame, job, dest)

        return rev, frame, from_cache(ctx.root, "frames", key, "png", generate)

    def frame(self, cfg, media, frame, generation):
        rev, frame, path = self.render_frame_file(cfg, media, frame)
        return dict(
            hash=rev, frame=frame, generation=generation,
            png="data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii"),
        )

    def save_still(self, cfg, media, frame):
        ctx = self.active
        _, frame, path = self.render_frame_file(cfg, media, frame)
        cap_dir = contained(ctx.root, "output/capturas")
        cap_dir.mkdir(parents=True, exist_ok=True)
        fname = f"frame_{frame:05d}.png"
        dest = cap_dir / fname
        shutil.copy2(path, dest)
        return dict(path=str(dest), filename=fname, url=f"/output/capturas/{fname}")

    def freeze_frame(self, cfg, media, frame):
        from studio_model import probe_assets
        ctx = self.active
        _, frame, path = self.render_frame_file(cfg, media, frame)
        imp_dir = contained(ctx.root, "assets/imports")
        imp_dir.mkdir(parents=True, exist_ok=True)
        fname = f"freeze_{frame:05d}_{uuid.uuid4().hex[:8]}.png"
        dest = imp_dir / fname
        shutil.copy2(path, dest)
        asset = f"/assets/imports/{fname}"
        info = probe_assets(ctx.root, {asset: "image"}, ctx.probes)[asset]
        return dict(asset=asset, info=info)


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, initial_project=None, port=8787, projects_dir=PROJECTS_DIR):
        super().__init__(("127.0.0.1", port), Handler)
        self.studio = Studio(initial_project=initial_project, projects_dir=projects_dir)

    def server_close(self):
        super().server_close()
        self.studio.pool.shutdown(wait=True, cancel_futures=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    @property
    def studio(self) -> Studio:
        return self.server.studio

    def json(self, status, data, headers=None):
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def stream(self, path: Path, cache="no-store", extra_headers=None, content_type_override=None):
        if not path.is_file():
            raise Rejected(404, "File not found")
        with path.open("rb") as file:
            size = os.fstat(file.fileno()).st_size
            partial = self.headers.get("Range")
            start, end = 0, size - 1
            if partial:
                parsed = RANGE.fullmatch(partial)
                if not parsed or not any(parsed.groups()) or not size or any(len(x) > 18 for x in parsed.groups()):
                    return self.unsatisfiable(size)
                a, b = parsed.groups()
                if a:
                    start = int(a)
                    if b:
                        end = min(end, int(b))
                else:
                    start = max(0, size - int(b))
                if not 0 <= start <= end < size:
                    return self.unsatisfiable(size)
            self.send_response(206 if partial else 200)
            if content_type_override:
                content_type = content_type_override
            elif path.suffix == ".html":
                content_type = "text/html; charset=utf-8"
            elif path.suffix == ".js":
                content_type = "text/javascript; charset=utf-8"
            elif path.suffix == ".css":
                content_type = "text/css; charset=utf-8"
            else:
                content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            remaining = end - start + 1
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(remaining))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command == "HEAD":
                return
            file.seek(start)
            while remaining and (data := file.read(min(remaining, BLOCK))):
                self.wfile.write(data)
                remaining -= len(data)

    def unsatisfiable(self, size):
        self.json(416, dict(error="Range is unsatisfiable"), {"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"})

    def url(self):
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed.update(("127.0.0.1", "localhost"))
        if host not in allowed:
            raise Rejected(403, "Use the local CutPilot URL")
        parsed = urlsplit(self.path)
        if parsed.scheme or parsed.netloc:
            raise Rejected(400, "Expected a local request path")
        return unquote(parsed.path, errors="strict"), parse_qs(parsed.query, max_num_fields=16)

    def body_length(self, content_type, limit):
        origin = self.headers.get("Origin")
        if (origin and origin != "http://" + self.headers["Host"]) or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            self.close_connection = True
            raise Rejected(403, "Mutation must come from the Studio origin")
        if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != content_type:
            self.close_connection = True
            raise Rejected(415, "Tipo de contenido incorrecto")
        if len(self.headers.get_all("Content-Length", [])) != 1:
            self.close_connection = True
            raise Rejected(411, "One Content-Length is required")
        length = self.headers["Content-Length"]
        if not length.isascii() or not length.isdecimal() or len(length) > 12:
            self.close_connection = True
            raise Rejected(400, "Invalid Content-Length")
        if not 0 < int(length) <= limit:
            self.close_connection = True
            raise Rejected(413, "File or request size exceeds limit")
        return int(length)

    def body(self):
        length = self.body_length("application/json", MAX_BODY)
        self.connection.settimeout(10)
        try:
            data = self.rfile.read(length)
        finally:
            self.connection.settimeout(None)
        if len(data) != length:
            raise Rejected(400, "Truncated JSON request")
        try:
            obj = json.loads(data)
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise Rejected(400, "Malformed JSON request") from exc
        if not isinstance(obj, dict):
            raise Rejected(422, "Expected one JSON object")
        return obj

    def protected(self, operation):
        try:
            operation()
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Rejected as err:
            self.json(err.status, err.data)
        except (Invalid, TypeError, KeyError, RecursionError, UnicodeError, ValueError) as err:
            self.json(422, dict(error=str(err)[-2000:]))
        except Exception as err:
            self.json(500, dict(error=str(err)[-3000:]))

    def do_GET(self):
        self.protected(self.get)

    do_HEAD = do_GET

    def do_POST(self):
        self.protected(self.post)

    def get(self):
        route, query = self.url()
        s = self.studio

        # Static web UI and shared engine assets
        if route == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if route in ("/", "/preview.html"):
            return self.stream(WEB_ROOT / "index.html")
        if route == "/studio.css":
            return self.stream(WEB_ROOT / "studio.css")
        if route.startswith("/web/"):
            p = contained(WEB_ROOT, route[len("/web/"):])
            return self.stream(p)
        if route.startswith("/engine-assets/"):
            p = contained(ENGINE_ASSETS, route[len("/engine-assets/"):])
            return self.stream(p, "private, max-age=31536000, immutable")

        # Health & Projects
        if route == "/api/health":
            return self.json(200, identity_for(s))
        if route == "/api/projects":
            return self.json(200, {
                "activeSlug": s.active.slug,
                "projectsDir": str(s.manager.projects_dir),
                "projects": s.manager.list_projects(active_slug=s.active.slug),
            })
        if route == "/api/projects/export-bundle":
            slug = (query.get("slug") or [s.active.slug])[0]
            inc_out = (query.get("outputs") or ["0"])[0] in ("1", "true", "yes")
            tmp_dir = Path(tempfile.mkdtemp(prefix="cutpilot-exp-"))
            try:
                zip_path = tmp_dir / f"{slug}.cutpilot"
                s.manager.export_bundle(slug, zip_path, include_outputs=inc_out)
                return self.stream(
                    zip_path,
                    cache="no-store",
                    content_type_override="application/octet-stream",
                    extra_headers={"Content-Disposition": f'attachment; filename="{slug}.cutpilot"'},
                )
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        if route.startswith("/api/projects/thumb/"):
            slug = route[len("/api/projects/thumb/"):]
            thumb = s.manager.project_thumb(slug)
            if not thumb or not thumb.is_file():
                self.send_response(204)
                self.end_headers()
                return
            return self.stream(thumb, "private, max-age=300")

        # Snapshots & Cache
        if route == "/api/snapshots":
            return self.json(200, {"snapshots": s.manager.list_snapshots(s.active.slug)})
        if route == "/api/cache/stats":
            return self.json(200, s.manager.cache_stats(s.active.slug))

        # Thumbnails for timeline clips
        if route == "/api/thumb":
            asset_list = query.get("asset", [])
            if len(asset_list) != 1:
                raise Rejected(400, "Se requiere asset")
            frame_raw = (query.get("frame") or ["0"])[0]
            if not frame_raw.isdigit():
                raise Rejected(400, "Invalid frame")
            thumb = ensure_thumbnail(s.root, asset_list[0], int(frame_raw))
            return self.stream(thumb, "private, max-age=31536000, immutable")

        # Existing v4 APIs
        if route == "/api/export/latest":
            return self.json(200, latest_mp4(s.root))
        if route in ("/api/config", "/api/media"):
            try:
                with s.saves:
                    cfg, media, revision = s.current()
                    stored = json.loads(s.config.read_bytes()).get("schemaVersion", 2)
            except (ValueError, KeyError, TypeError) as err:
                raise Rejected(422, "Saved configuration is invalid", detail=str(err)) from err
            data = cfg if route == "/api/config" else dict(assets=catalog(s.root, media, s.probes), game=s.media_ids(cfg, media), storedSchema=stored)
            return self.json(200, data, {"ETag": '"' + revision + '"'})
        if route.startswith("/api/render/"):
            return self.json(200, s.get_job(route.rsplit("/", 1)[-1]))
        if route == "/api/peaks":
            def parameter(k, default):
                value = query.get(k, [str(default)])
                if len(value) != 1 or not re.fullmatch(r"\d{1,12}", value[0]):
                    raise Rejected(400, "Invalid " + k)
                return int(value[0])
            bucket = parameter("bucket", 512)
            if not 32 <= bucket <= 8192 or bucket & (bucket - 1):
                raise Rejected(400, "Bucket must be a power of two from 32 to 8192")
            asset = query.get("asset", [""])
            if len(asset) != 1:
                raise Rejected(400, "One asset ID is required")
            first, count = parameter("firstBucket", 0), parameter("count", 8192)
            if not 1 <= count <= 32768:
                raise Rejected(400, "Count must be from 1 to 32768")
            return self.json(200, s.peaks(asset[0], bucket, first, count))
        if route.startswith(("/input/", "/assets/")):
            try:
                asset_file = media_path(s.root, route)
                if route.startswith("/input/") and asset_file.suffix.lower() == ".mp4":
                    asset_file = s.preview_proxy(asset_file)
                return self.stream(asset_file)
            except Invalid as err:
                raise Rejected(404, "Asset is unavailable") from err
        if route.startswith("/output/capturas/"):
            return self.stream(contained(s.root, route[1:]))
        if route in ("/" + LEGACY_MP4, "/" + LEGACY_QA):
            target = latest_mp4(s.root)["mp4" if route == "/" + LEGACY_MP4 else "qa"]
            if not target:
                raise Rejected(404, "No export available yet")
            return self.stream(contained(s.root, target))
        if route == "/output/studio-v3/latest.json":
            return self.stream(contained(s.root, route[1:]))
        if re.fullmatch(r"/output/studio-v3/[0-9a-f]{64}/(?:picture\.mp4|preview\.mp4|mix\.wav|qa_sheet_3x3\.png|capcut_timeline\.json)", route):
            return self.stream(contained(s.root, route[1:]), "private, max-age=31536000, immutable")
        if re.fullmatch(r"/output/[^/\\]+\.mp4", route):
            return self.stream(contained(s.root, route[1:]))
        if re.fullmatch(r"/api/mix/[0-9a-f]{64}", route):
            p = contained(s.root, f"{CACHE}/mix/{route.rsplit('/', 1)[-1]}.wav")
            return self.stream(p, "private, max-age=31536000, immutable")
        if re.fullmatch(r"/api/title/[0-9a-f]{64}/preview-540\.png", route):
            p = contained(s.root, f"{CACHE}/hf-title/{route.split('/')[3]}/preview-540.png")
            return self.stream(p, "private, max-age=31536000, immutable")
        raise Rejected(404, "Route not found")

    def post(self):
        route, query = self.url()
        s = self.studio

        # Binary uploads: media import & .cutpilot bundle import
        if route == "/api/import":
            filenames = query.get("name", [])
            if len(filenames) != 1 or not 1 <= len(filenames[0]) <= 255 or re.search(r"[/\\\x00-\x1f]", filenames[0]):
                self.close_connection = True
                raise Rejected(400, "Nombre de archivo incorrecto")
            length = self.body_length("application/octet-stream", MAX_UPLOAD)
            self.connection.settimeout(30)
            try:
                result = import_media(s.root, filenames[0], length, self.rfile)
            except Exception:
                self.close_connection = True
                raise
            finally:
                self.connection.settimeout(None)
            return self.json(201, result)

        if route == "/api/projects/import-bundle":
            filenames = query.get("name", ["project.cutpilot"])
            open_now = (query.get("open") or ["1"])[0] in ("1", "true", "yes")
            length = self.body_length("application/octet-stream", MAX_BUNDLE_UPLOAD)
            tmp_dir = Path(tempfile.mkdtemp(prefix="cutpilot-up-"))
            self.connection.settimeout(60)
            try:
                tmp_zip = tmp_dir / "upload.cutpilot"
                remaining = length
                with tmp_zip.open("wb") as f:
                    while remaining > 0:
                        chunk = self.rfile.read(min(remaining, 256 * 1024))
                        if not chunk:
                            raise Rejected(400, "The .cutpilot bundle upload was incomplete.")
                        f.write(chunk)
                        remaining -= len(chunk)
                project = s.manager.import_bundle(tmp_zip, preferred_slug=Path(filenames[0]).stem)
                if open_now and not s.has_active_render():
                    switched = s.switch_project(project["slug"])
                    return self.json(201, switched)
                return self.json(201, {"project": project, "activeSlug": s.active.slug})
            except Exception:
                self.close_connection = True
                raise
            finally:
                self.connection.settimeout(None)
                shutil.rmtree(tmp_dir, ignore_errors=True)

        # Render cancel (can have empty or JSON body)
        m_cancel = re.fullmatch(r"/api/render/([0-9a-f]{32})/cancel", route)
        if m_cancel:
            return self.json(200, s.cancel_job(m_cancel.group(1)))

        # JSON routes
        allowed_json_routes = {
            "/api/projects/create", "/api/projects/open", "/api/projects/save-as",
            "/api/projects/rename", "/api/projects/trash", "/api/projects/import-folder",
            "/api/snapshots/create", "/api/snapshots/restore",
            "/api/cache/clear",
            "/api/save", "/api/proposal/review", "/api/proposal/apply",
            "/api/render", "/api/layout", "/api/proof", "/api/frame",
            "/api/frame/save-still", "/api/frame/freeze",
            "/api/mix", "/api/playback", "/api/annotate/save",
        }
        if route not in allowed_json_routes:
            self.close_connection = True
            raise Rejected(404, "Route not found")

        body = self.body()

        # Project management routes
        if route == "/api/projects/create":
            project = s.manager.create_project(
                title=body.get("title", "Nuevo proyecto"),
                slug=body.get("slug"),
                template=body.get("template", "blank"),
                channel_handle=body.get("channelHandle", ""),
                channel_socials=body.get("channelSocials", ""),
            )
            if body.get("openNow", True):
                return self.json(201, s.switch_project(project["slug"]))
            return self.json(201, {"project": project, "activeSlug": s.active.slug})

        if route == "/api/projects/open":
            return self.json(200, s.switch_project(body.get("slug", "")))

        if route == "/api/projects/save-as":
            project = s.manager.save_as_project(
                source_slug=body.get("sourceSlug") or s.active.slug,
                new_title=body.get("title", ""),
                new_slug=body.get("slug"),
                include_outputs=bool(body.get("includeOutputs", False)),
            )
            if body.get("switchTo", True):
                return self.json(201, s.switch_project(project["slug"]))
            return self.json(201, {"project": project, "activeSlug": s.active.slug})

        if route == "/api/projects/rename":
            slug = body.get("slug") or s.active.slug
            was_active = slug == s.active.slug
            project = s.manager.rename_project(slug, body.get("title", ""), body.get("newSlug"))
            if was_active:
                s.active = ProjectContext(s.manager.safe_project_dir(project["slug"]))
                s._persist_last_project(s.active)
            return self.json(200, {"project": project, "activeSlug": s.active.slug})

        if route == "/api/projects/trash":
            slug = body.get("slug", "")
            if slug == s.active.slug:
                others = [p for p in s.manager.list_projects() if p["slug"] != slug]
                if others:
                    s.switch_project(others[0]["slug"])
                else:
                    created = s.manager.create_project("Nuevo proyecto", template="blank")
                    s.switch_project(created["slug"])
            trashed = s.manager.trash_project(slug)
            return self.json(200, {"ok": True, "trashedTo": trashed, "activeSlug": s.active.slug})

        if route == "/api/projects/import-folder":
            project = s.manager.import_legacy_folder(body.get("path", ""), new_title=body.get("title"))
            if body.get("openNow", True):
                return self.json(201, s.switch_project(project["slug"]))
            return self.json(201, {"project": project, "activeSlug": s.active.slug})

        # Snapshots & Cache
        if route == "/api/snapshots/create":
            snap = s.manager.create_snapshot(s.active.slug, label=body.get("label", ""))
            return self.json(201, {"snapshot": snap})

        if route == "/api/snapshots/restore":
            cfg, rev = s.restore_snapshot(body.get("id", ""), self.headers.get("If-Match"))
            return self.json(200, {"config": cfg, "revision": rev}, {"ETag": '"' + rev + '"'})

        if route == "/api/cache/clear":
            return self.json(200, s.manager.clear_cache(s.active.slug))

        # Editing & Render routes
        if route == "/api/annotate/save":
            return self.json(200, s.save_annotation(body.get("frame", 0), body.get("imageDataUrl")))
        if route == "/api/save":
            condition = self.headers.get("If-Match")
            if condition is None:
                raise Rejected(428, "If-Match is required")
            revision = s.save(body, condition)
            return self.json(200, dict(ok=True, revision=revision), {"ETag": '"' + revision + '"'})
        if route in ("/api/proposal/review", "/api/proposal/apply"):
            result = s.proposal(body, self.headers.get("If-Match"), apply=route.endswith("/apply"))
            return self.json(200, result, {"ETag": '"' + result["revision"] + '"'})
        if route == "/api/render":
            revision = body.get("revision")
            if not isinstance(revision, str) or not SHA.fullmatch(revision):
                raise Rejected(422, "Expected a saved revision")
            kind = body.get("kind", "mp4")
            if kind not in ("mp4", "capcut", "capcut-spec", "kdenlive", "legacy"):
                raise Rejected(422, "Unknown export type")
            opts = {k: body[k] for k in ("filename", "quality", "range", "normalizeLufs", "includeQa") if k in body}
            return self.json(202, s.queue(revision, kind, options=opts or None))

        if not isinstance(body.get("config"), dict):
            raise Rejected(422, "Expected the authored config")
        cfg, media = s.normalized(body["config"])
        generation = integer(body.get("generation", 0), "generation")
        frame = integer(body.get("frame", 0), "frame")
        if route in ("/api/layout", "/api/proof"):
            return self.json(200, s.layout(cfg, media, body.get("id"), frame, generation, proof=route == "/api/proof"))
        if route == "/api/frame":
            return self.json(200, s.frame(cfg, media, frame, generation))
        if route == "/api/frame/save-still":
            return self.json(201, s.save_still(cfg, media, frame))
        if route == "/api/frame/freeze":
            return self.json(201, s.freeze_frame(cfg, media, frame))
        if route == "/api/mix":
            wav = get_mix(s.root, cfg, media)
            return self.json(200, dict(hash=wav.stem, url="/api/mix/" + wav.stem, generation=generation))
        render = ensure_revision(s.root, cfg, media)
        return self.json(200, dict(hash=render["revision"], picture="/" + render["picture"], mix="/" + render["mix"], generation=generation))


def main():
    import argparse
    ap = argparse.ArgumentParser(description="CutPilot loopback server")
    ap.add_argument("project_path", nargs="?")
    ap.add_argument("--project", help="Ruta al proyecto inicial")
    ap.add_argument("--projects-dir", default=str(PROJECTS_DIR), help="Root projects directory")
    ap.add_argument("--port", type=int, default=8787)
    args = ap.parse_args()
    initial = Path(args.project or args.project_path).resolve() if (args.project or args.project_path) else None
    with StudioServer(initial_project=initial, port=args.port, projects_dir=Path(args.projects_dir)) as server:
        print(f"CutPilot http://127.0.0.1:{server.server_port}/ ({server.studio.active.slug})", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
