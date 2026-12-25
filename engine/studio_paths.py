"""Centralized path resolution for CutPilot (engine, projects, shared toolchain)."""
import os
import shutil
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parent
STUDIO_HOME = ENGINE_ROOT.parent


def _load_local_env(env_path: Path) -> None:
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key:
                os.environ.setdefault(key, val)
    except OSError:
        pass


_load_local_env(STUDIO_HOME / ".env.local")

PROJECTS_DIR = Path(os.environ.get("CUTPILOT_PROJECTS_DIR") or (STUDIO_HOME / "projects")).resolve()
WEB_ROOT = ENGINE_ROOT / "web"
ENGINE_ASSETS = ENGINE_ROOT / "assets"
HYPERFRAMES_TEMPLATE = ENGINE_ROOT / "hyperframes/title"

_tools_raw = os.environ.get("CUTPILOT_TOOLCHAIN_DIR", "").strip()
TOOLS = Path(_tools_raw).resolve() if _tools_raw else None


def _resolve_bin(env_var: str, rel_subpath: str, cmd_name: str) -> Path:
    explicit = os.environ.get(env_var, "").strip()
    if explicit:
        return Path(explicit)
    if TOOLS is not None:
        candidate = TOOLS / rel_subpath
        if candidate.is_file():
            return candidate
    found = shutil.which(cmd_name)
    if found:
        return Path(found)
    return Path(cmd_name)


def _resolve_node_pkg(pkg_name: str) -> Path:
    local_pkg = STUDIO_HOME / "node_modules" / pkg_name
    if local_pkg.is_dir():
        return local_pkg
    if TOOLS is not None:
        toolchain_pkg = TOOLS / "sistema/node_modules" / pkg_name
        if toolchain_pkg.is_dir():
            return toolchain_pkg
    return local_pkg


NODE = _resolve_bin("CUTPILOT_NODE_PATH", "sistema/tools/node/node.exe", "node")
FFMPEG = _resolve_bin("CUTPILOT_FFMPEG_PATH", "sistema/tools/ffmpeg/ffmpeg.exe", "ffmpeg")
FFPROBE = _resolve_bin("CUTPILOT_FFPROBE_PATH", "sistema/tools/ffmpeg/ffprobe.exe", "ffprobe")
SHARP_DIR = _resolve_node_pkg("sharp")
HYPERFRAMES_PKG = _resolve_node_pkg("hyperframes")

_builder_raw = os.environ.get("CUTPILOT_CAPCUT_BUILDER", "").strip()
BUILDER = Path(_builder_raw) if _builder_raw else None

APP_DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CutPilot"


def config_path_for(project_root: Path) -> Path:
    """Resolve edit_config.json at project root, falling back to legacy src/edit_config.json."""
    root_cfg = project_root / "edit_config.json"
    if root_cfg.is_file():
        return root_cfg
    legacy_cfg = project_root / "src/edit_config.json"
    if legacy_cfg.is_file():
        return legacy_cfg
    return root_cfg
