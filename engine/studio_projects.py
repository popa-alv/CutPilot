"""Project management, .cutpilot portable bundles, snapshots, and cache cleanup for CutPilot."""
import json
import os
import re
import shutil
import tempfile
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from studio_model import (
    FPS,
    Invalid,
    atomic_write,
    default_empty_config,
    digest,
    stable,
)
from studio_paths import PROJECTS_DIR, config_path_for

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\Z")
RESERVED_SLUGS = {"_trash", "_index", ".", ".."}
MAX_BUNDLE_FILES = 4000
MAX_BUNDLE_UNCOMPRESSED = 4 * 1024**3  # 4 GiB
ALLOWED_BUNDLE_PREFIXES = ("input/", "assets/", "snapshots/")
ALLOWED_BUNDLE_ROOT_FILES = {"project.json", "edit_config.json", "cutpilot_manifest.json", "src/edit_config.json"}
STORED_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".png", ".jpg", ".jpeg", ".webp", ".aac", ".mp3", ".ogg", ".opus", ".zip"}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def slugify(title: str) -> str:
    norm = unicodedata.normalize("NFKD", str(title or ""))
    ascii_only = norm.encode("ascii", "ignore").decode("ascii").lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-_")
    return cleaned[:64] or "project"


def _copy_tree_smart(src: Path, dst: Path):
    """Copy directory tree using NTFS hardlinks for large immutable media (0 extra bytes),
    falling back transparently to shutil.copy2 on cross-volume or permission errors."""
    if not src.is_dir():
        return
    for root_dir, _, files in os.walk(src):
        rel = Path(root_dir).relative_to(src)
        target_dir = dst / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for fname in files:
            s_file = Path(root_dir) / fname
            d_file = target_dir / fname
            if d_file.exists():
                continue
            try:
                os.link(s_file, d_file)
            except OSError:
                shutil.copy2(s_file, d_file)


def _dir_size_fast(path: Path) -> int:
    total = 0
    if not path.is_dir():
        return 0
    for root_dir, _, files in os.walk(path):
        for fname in files:
            try:
                total += (Path(root_dir) / fname).stat().st_size
            except OSError:
                pass
    return total


def safe_extract_bundle(zip_path: Path, staging_dir: Path):
    """Safely extract a .cutpilot ZIP bundle with anti zip-slip and anti zip-bomb checks."""
    try:
        zf_ctx = zipfile.ZipFile(zip_path, "r")
    except zipfile.BadZipFile as err:
        raise Invalid("The .cutpilot file is not a valid ZIP archive.") from err

    with zf_ctx as zf:
        infos = zf.infolist()
        if len(infos) > MAX_BUNDLE_FILES:
            raise Invalid("The .cutpilot bundle contains too many files.")
        total_size = 0
        staging_res = staging_dir.resolve()
        for info in infos:
            name = info.filename.replace("\\", "/")
            if info.is_dir():
                continue
            if name.startswith("/") or ".." in Path(name).parts or ":" in name:
                raise Invalid(f"Unsafe path in .cutpilot bundle: {name}")
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise Invalid("The .cutpilot bundle cannot contain symbolic links.")
            if name not in ALLOWED_BUNDLE_ROOT_FILES and not name.startswith(ALLOWED_BUNDLE_PREFIXES):
                continue
            total_size += info.file_size
            if total_size > MAX_BUNDLE_UNCOMPRESSED:
                raise Invalid("The .cutpilot bundle exceeds the maximum allowed size (4 GiB).")
            dest = (staging_res / name).resolve()
            if not dest.is_relative_to(staging_res):
                raise Invalid("Path escapes destination in .cutpilot bundle.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src_f, dest.open("wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f, 256 * 1024)


class ProjectManager:
    def __init__(self, projects_dir: Path = PROJECTS_DIR):
        self.projects_dir = Path(projects_dir).resolve()
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        (self.projects_dir / "_trash").mkdir(parents=True, exist_ok=True)

    def safe_project_dir(self, slug: str) -> Path:
        if not isinstance(slug, str) or slug in RESERVED_SLUGS or not SLUG_RE.fullmatch(slug):
            raise Invalid(f"Invalid project slug: {slug!r}")
        candidate = (self.projects_dir / slug).resolve()
        if not candidate.is_relative_to(self.projects_dir) or candidate == self.projects_dir:
            raise Invalid("Project path escapes the projects directory.")
        return candidate

    def unique_slug(self, base: str) -> str:
        clean = slugify(base)
        if not (self.projects_dir / clean).exists():
            return clean
        for n in range(2, 10000):
            cand = f"{clean[:58]}-{n}"
            if not (self.projects_dir / cand).exists():
                return cand
        raise Invalid("Could not generate a unique project slug.")

    def _read_project_summary(self, folder: Path, active_slug: str = None) -> dict | None:
        cfg_path = config_path_for(folder)
        meta_path = folder / "project.json"
        if not meta_path.is_file() and not cfg_path.is_file():
            return None
        slug = folder.name
        meta = {}
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
        cfg = {}
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cfg = {}
        segments = cfg.get("segments") if isinstance(cfg.get("segments"), list) else []
        frames = sum(int(s.get("frameCount", 0)) for s in segments if isinstance(s, dict) and not s.get("disabled"))
        stat_target = cfg_path if cfg_path.is_file() else meta_path
        mtime_iso = datetime.fromtimestamp(stat_target.stat().st_mtime, tz=timezone.utc).astimezone().isoformat(timespec="seconds")
        title = meta.get("title") or (cfg.get("meta") or {}).get("title") or slug
        updated_at = meta.get("updatedAt") or mtime_iso
        created_at = meta.get("createdAt") or mtime_iso
        has_cover = bool(segments) or bool((cfg.get("meta") or {}).get("logoSrc"))
        return {
            "slug": slug,
            "title": str(title),
            "template": meta.get("template", "blank"),
            "updatedAt": updated_at,
            "createdAt": created_at,
            "frames": frames,
            "durationSec": round(frames / FPS, 2),
            "segmentCount": len(segments),
            "hasCover": has_cover,
            "coverUrl": f"/api/projects/thumb/{slug}" if has_cover else None,
            "sizeBytes": _dir_size_fast(folder),
            "isActive": slug == active_slug,
            "legacy": not (folder / "edit_config.json").is_file() and (folder / "src/edit_config.json").is_file(),
        }

    def list_projects(self, active_slug: str = None) -> list[dict]:
        items = []
        if not self.projects_dir.is_dir():
            return items
        for child in self.projects_dir.iterdir():
            if not child.is_dir() or child.name.startswith((".", "_")):
                continue
            summary = self._read_project_summary(child, active_slug=active_slug)
            if summary:
                items.append(summary)
        items.sort(key=lambda x: x["updatedAt"], reverse=True)
        return items

    def get_project(self, slug: str, active_slug: str = None) -> dict:
        folder = self.safe_project_dir(slug)
        if not folder.is_dir():
            raise Invalid(f"Project {slug!r} does not exist.")
        summary = self._read_project_summary(folder, active_slug=active_slug)
        if not summary:
            raise Invalid(f"Folder {slug!r} is not a valid CutPilot project.")
        return summary

    def touch_project_meta(self, project_root: Path, title: str = None):
        meta_path = project_root / "project.json"
        now = now_iso()
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
        else:
            meta = {
                "format": "cutpilot-project",
                "formatVersion": 1,
                "slug": project_root.name,
                "createdAt": now,
                "configFile": "edit_config.json",
                "tags": [],
            }
        meta["updatedAt"] = now
        if title is not None:
            meta["title"] = title
        atomic_write(meta_path, stable(meta))

    def create_project(self, title: str, slug: str = None, template: str = "blank",
                       channel_handle: str = "", channel_socials: str = "") -> dict:
        title = str(title or "").strip()[:120] or "New Project"
        if template not in ("blank", "gameplay", "shorts"):
            template = "blank"
        final_slug = self.unique_slug(slug or title)
        folder = self.safe_project_dir(final_slug)
        for sub in ("input", "assets", "snapshots", "output"):
            (folder / sub).mkdir(parents=True, exist_ok=True)
        cfg = default_empty_config(final_slug, title, template=template,
                                   channel_handle=channel_handle, channel_socials=channel_socials)
        atomic_write(folder / "edit_config.json", stable(cfg))
        now = now_iso()
        meta = {
            "format": "cutpilot-project",
            "formatVersion": 1,
            "slug": final_slug,
            "title": title,
            "template": template,
            "description": "",
            "createdAt": now,
            "updatedAt": now,
            "coverAsset": None,
            "configFile": "edit_config.json",
            "tags": [template] if template != "blank" else [],
        }
        atomic_write(folder / "project.json", stable(meta))
        return self.get_project(final_slug)

    def save_as_project(self, source_slug: str, new_title: str, new_slug: str = None,
                        include_outputs: bool = False) -> dict:
        src_dir = self.safe_project_dir(source_slug)
        if not src_dir.is_dir():
            raise Invalid(f"Source project not found: {source_slug}")
        new_title = str(new_title or "").strip()[:120] or f"{source_slug} copy"
        final_slug = self.unique_slug(new_slug or new_title)
        dst_dir = self.safe_project_dir(final_slug)
        staging = self.projects_dir / f".staging-{uuid.uuid4().hex[:12]}"
        try:
            for sub in ("input", "assets", "snapshots", "output"):
                (staging / sub).mkdir(parents=True, exist_ok=True)
            _copy_tree_smart(src_dir / "input", staging / "input")
            _copy_tree_smart(src_dir / "assets", staging / "assets")
            _copy_tree_smart(src_dir / "snapshots", staging / "snapshots")
            if include_outputs and (src_dir / "output").is_dir():
                for child in (src_dir / "output").iterdir():
                    if child.name == ".studio-cache":
                        continue
                    if child.is_dir():
                        _copy_tree_smart(child, staging / "output" / child.name)
                    else:
                        try:
                            os.link(child, staging / "output" / child.name)
                        except OSError:
                            shutil.copy2(child, staging / "output" / child.name)
            cfg_src = config_path_for(src_dir)
            cfg = json.loads(cfg_src.read_text(encoding="utf-8"))
            cfg.setdefault("meta", {})["slug"] = final_slug
            cfg["meta"]["title"] = new_title
            atomic_write(staging / "edit_config.json", stable(cfg))
            now = now_iso()
            meta = {
                "format": "cutpilot-project",
                "formatVersion": 1,
                "slug": final_slug,
                "title": new_title,
                "template": "copy",
                "description": f"Copy of {source_slug}",
                "createdAt": now,
                "updatedAt": now,
                "coverAsset": None,
                "configFile": "edit_config.json",
                "tags": [],
            }
            atomic_write(staging / "project.json", stable(meta))
            os.replace(staging, dst_dir)
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
        return self.get_project(final_slug)

    def rename_project(self, slug: str, new_title: str, new_slug: str = None) -> dict:
        folder = self.safe_project_dir(slug)
        if not folder.is_dir():
            raise Invalid(f"Project not found: {slug}")
        new_title = str(new_title or "").strip()[:120]
        if not new_title:
            raise Invalid("Project title cannot be empty.")
        target_slug = slug
        target_folder = folder
        if new_slug and new_slug != slug:
            clean = slugify(new_slug)
            cand = self.safe_project_dir(clean)
            if cand.exists():
                raise Invalid(f"A project with slug {clean!r} already exists.")
            os.replace(folder, cand)
            target_slug = clean
            target_folder = cand
        cfg_path = config_path_for(target_folder)
        if cfg_path.is_file():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg.setdefault("meta", {})["title"] = new_title
            cfg["meta"]["slug"] = target_slug
            atomic_write(target_folder / "edit_config.json", stable(cfg))
        meta_path = target_folder / "project.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {
            "format": "cutpilot-project", "formatVersion": 1, "createdAt": now_iso(), "configFile": "edit_config.json"
        }
        meta["slug"] = target_slug
        meta["title"] = new_title
        meta["updatedAt"] = now_iso()
        atomic_write(meta_path, stable(meta))
        return self.get_project(target_slug)

    def trash_project(self, slug: str) -> str:
        folder = self.safe_project_dir(slug)
        if not folder.is_dir():
            raise Invalid(f"Project not found: {slug}")
        trash_root = self.projects_dir / "_trash"
        trash_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = trash_root / f"{slug}-{stamp}"
        n = 1
        while dest.exists():
            dest = trash_root / f"{slug}-{stamp}-{n}"
            n += 1
        shutil.move(str(folder), str(dest))
        return str(dest)

    def export_bundle(self, slug: str, dest_zip: Path, include_outputs: bool = False) -> Path:
        folder = self.safe_project_dir(slug)
        if not folder.is_dir():
            raise Invalid(f"Project not found: {slug}")
        summary = self.get_project(slug)
        cfg_path = config_path_for(folder)
        if not cfg_path.is_file():
            raise Invalid("Project does not contain edit_config.json.")
        dest_zip.parent.mkdir(parents=True, exist_ok=True)
        manifest = {
            "format": "cutpilot-bundle",
            "version": 1,
            "exportedAt": now_iso(),
            "slug": slug,
            "title": summary["title"],
        }
        with zipfile.ZipFile(dest_zip, "w", allowZip64=True) as zf:
            zf.writestr("cutpilot_manifest.json", stable(manifest), compress_type=zipfile.ZIP_DEFLATED)
            if (folder / "project.json").is_file():
                zf.write(folder / "project.json", "project.json", compress_type=zipfile.ZIP_DEFLATED)
            zf.write(cfg_path, "edit_config.json", compress_type=zipfile.ZIP_DEFLATED)
            for sub in ("input", "assets", "snapshots"):
                sub_dir = folder / sub
                if not sub_dir.is_dir():
                    continue
                for root_dir, _, files in os.walk(sub_dir):
                    for fname in files:
                        fpath = Path(root_dir) / fname
                        arc = fpath.relative_to(folder).as_posix()
                        comp = zipfile.ZIP_STORED if fpath.suffix.lower() in STORED_EXTS else zipfile.ZIP_DEFLATED
                        zf.write(fpath, arc, compress_type=comp)
            if include_outputs and (folder / "output").is_dir():
                for child in (folder / "output").iterdir():
                    if child.is_file() and child.suffix.lower() == ".mp4":
                        zf.write(child, f"output/{child.name}", compress_type=zipfile.ZIP_STORED)
        return dest_zip

    def import_bundle(self, zip_path: Path, preferred_slug: str = None) -> dict:
        staging = self.projects_dir / f".import-{uuid.uuid4().hex[:12]}"
        try:
            staging.mkdir(parents=True, exist_ok=True)
            safe_extract_bundle(zip_path, staging)
            cfg_file = staging / "edit_config.json"
            if not cfg_file.is_file() and (staging / "src/edit_config.json").is_file():
                shutil.copy2(staging / "src/edit_config.json", cfg_file)
            if not cfg_file.is_file():
                raise Invalid("The .cutpilot bundle does not contain edit_config.json.")
            cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
            if not isinstance(cfg, dict) or not isinstance(cfg.get("meta"), dict):
                raise Invalid("edit_config.json in the .cutpilot bundle is invalid.")
            meta_file = staging / "project.json"
            meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.is_file() else {}
            base_slug = preferred_slug or meta.get("slug") or cfg["meta"].get("slug") or zip_path.stem
            final_slug = self.unique_slug(base_slug)
            dst_dir = self.safe_project_dir(final_slug)
            for sub in ("input", "assets", "snapshots", "output"):
                (staging / sub).mkdir(parents=True, exist_ok=True)
            cfg["meta"]["slug"] = final_slug
            atomic_write(cfg_file, stable(cfg))
            now = now_iso()
            meta.update({
                "format": "cutpilot-project",
                "formatVersion": 1,
                "slug": final_slug,
                "title": meta.get("title") or cfg["meta"].get("title") or final_slug,
                "updatedAt": now,
                "createdAt": meta.get("createdAt") or now,
                "configFile": "edit_config.json",
            })
            atomic_write(meta_file, stable(meta))
            if (staging / "src").is_dir():
                shutil.rmtree(staging / "src", ignore_errors=True)
            if (staging / "cutpilot_manifest.json").is_file():
                (staging / "cutpilot_manifest.json").unlink()
            os.replace(staging, dst_dir)
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
        return self.get_project(final_slug)

    def import_legacy_folder(self, folder_path: str, new_title: str = None) -> dict:
        src = Path(folder_path).resolve()
        if not src.is_dir():
            raise Invalid(f"Folder does not exist: {src}")
        cfg_src = config_path_for(src)
        if not cfg_src.is_file():
            raise Invalid("Folder does not contain edit_config.json or src/edit_config.json.")
        cfg = json.loads(cfg_src.read_text(encoding="utf-8"))
        title = str(new_title or (cfg.get("meta") or {}).get("title") or src.name).strip()[:120]
        final_slug = self.unique_slug((cfg.get("meta") or {}).get("slug") or src.name)
        dst_dir = self.safe_project_dir(final_slug)
        staging = self.projects_dir / f".legacy-{uuid.uuid4().hex[:12]}"
        try:
            for sub in ("input", "assets", "snapshots", "output"):
                (staging / sub).mkdir(parents=True, exist_ok=True)
            _copy_tree_smart(src / "input", staging / "input")
            _copy_tree_smart(src / "assets", staging / "assets")
            cfg.setdefault("meta", {})["slug"] = final_slug
            cfg["meta"]["title"] = title
            atomic_write(staging / "edit_config.json", stable(cfg))
            now = now_iso()
            meta = {
                "format": "cutpilot-project",
                "formatVersion": 1,
                "slug": final_slug,
                "title": title,
                "template": "imported",
                "description": f"Imported from {src}",
                "createdAt": now,
                "updatedAt": now,
                "coverAsset": None,
                "configFile": "edit_config.json",
                "tags": ["imported"],
            }
            atomic_write(staging / "project.json", stable(meta))
            os.replace(staging, dst_dir)
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
        return self.get_project(final_slug)

    # --- Snapshots ---

    def _snapshots_dir(self, slug: str) -> Path:
        folder = self.safe_project_dir(slug)
        sdir = folder / "snapshots"
        sdir.mkdir(parents=True, exist_ok=True)
        return sdir

    def list_snapshots(self, slug: str) -> list[dict]:
        sdir = self._snapshots_dir(slug)
        out = []
        for path in sorted(sdir.glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                out.append({
                    "id": data.get("id", path.stem),
                    "label": data.get("label", path.stem),
                    "createdAt": data.get("createdAt", ""),
                    "revision": data.get("revision", ""),
                    "frames": int(data.get("frames", 0)),
                })
            except (OSError, ValueError):
                continue
        return out

    def create_snapshot(self, slug: str, label: str = "") -> dict:
        folder = self.safe_project_dir(slug)
        cfg_path = config_path_for(folder)
        raw = cfg_path.read_bytes()
        cfg = json.loads(raw)
        segments = cfg.get("segments") if isinstance(cfg.get("segments"), list) else []
        frames = sum(int(s.get("frameCount", 0)) for s in segments if isinstance(s, dict) and not s.get("disabled"))
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        snap_id = f"{stamp}-{uuid.uuid4().hex[:6]}"
        envelope = {
            "id": snap_id,
            "label": str(label or "").strip()[:120] or f"Snapshot {stamp}",
            "createdAt": now_iso(),
            "revision": digest(raw),
            "frames": frames,
            "config": cfg,
        }
        dest = self._snapshots_dir(slug) / f"{snap_id}.json"
        atomic_write(dest, stable(envelope))
        return {k: envelope[k] for k in ("id", "label", "createdAt", "revision", "frames")}

    def load_snapshot_config(self, slug: str, snap_id: str) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", str(snap_id or "")):
            raise Invalid("Invalid snapshot ID.")
        path = self._snapshots_dir(slug) / f"{snap_id}.json"
        if not path.is_file():
            raise Invalid("Snapshot not found.")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data.get("config"), dict):
            raise Invalid("Snapshot file is corrupted.")
        return data["config"]

    # --- Cache stats & cleanup ---

    def _reclaimable_paths(self, slug: str):
        folder = self.safe_project_dir(slug)
        cache_dir = folder / "output/.studio-cache"
        old_renders = []
        v3_dir = folder / "output/studio-v3"
        keep_revs = set()
        for pointer in ("latest-mp4.json", "latest.json"):
            p = v3_dir / pointer
            if p.is_file():
                try:
                    rev = json.loads(p.read_text(encoding="utf-8")).get("revision")
                    if rev:
                        keep_revs.add(rev)
                except (OSError, ValueError):
                    pass
        if v3_dir.is_dir():
            for child in v3_dir.iterdir():
                if child.is_dir() and re.fullmatch(r"[0-9a-f]{64}", child.name) and child.name not in keep_revs:
                    old_renders.append(child)
        return cache_dir, old_renders

    def cache_stats(self, slug: str) -> dict:
        cache_dir, old_renders = self._reclaimable_paths(slug)
        cache_bytes = _dir_size_fast(cache_dir)
        old_bytes = sum(_dir_size_fast(d) for d in old_renders)
        files_count = 0
        for root_p in ([cache_dir] if cache_dir.is_dir() else []) + old_renders:
            for _, _, files in os.walk(root_p):
                files_count += len(files)
        return {
            "cacheBytes": cache_bytes,
            "oldRendersBytes": old_bytes,
            "totalReclaimableBytes": cache_bytes + old_bytes,
            "filesCount": files_count,
        }

    def clear_cache(self, slug: str) -> dict:
        from render_preview import RENDER_LOCK
        cache_dir, old_renders = self._reclaimable_paths(slug)
        freed = 0
        deleted = 0
        with RENDER_LOCK:
            if cache_dir.is_dir():
                for child in list(cache_dir.iterdir()):
                    if child.name == "edit.lock":
                        continue
                    if child.is_dir():
                        freed += _dir_size_fast(child)
                        for _, _, files in os.walk(child):
                            deleted += len(files)
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        try:
                            freed += child.stat().st_size
                            child.unlink()
                            deleted += 1
                        except OSError:
                            pass
            for d in old_renders:
                freed += _dir_size_fast(d)
                for _, _, files in os.walk(d):
                    deleted += len(files)
                shutil.rmtree(d, ignore_errors=True)
        return {"freedBytes": freed, "deletedFiles": deleted}

    # --- Project cover thumbnail ---

    def project_thumb(self, slug: str) -> Path | None:
        folder = self.safe_project_dir(slug)
        cfg_path = config_path_for(folder)
        if not cfg_path.is_file():
            return None
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        segments = cfg.get("segments") if isinstance(cfg.get("segments"), list) else []
        first_seg = next((s for s in segments if isinstance(s, dict) and not s.get("disabled") and s.get("source")), None)
        if not first_seg:
            return None
        from studio_library import ensure_thumbnail
        try:
            src_frame = int(first_seg.get("srcStartTick", 0)) // 200000
            return ensure_thumbnail(folder, first_seg["source"], frame=src_frame)
        except Exception:
            return None
