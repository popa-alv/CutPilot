"""CutPilot Desktop App (pywebview + WebView2) with single-server multi-project hot-switch."""
import argparse
import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

import webview

APP_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CutPilot"
STATE_FILE = APP_DIR / "app_state.json"
LOW_PRIORITY = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x4000)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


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


def find_workspace() -> Path:
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    for parent in here.parents:
        if (parent / "engine/studio_server.py").is_file():
            return parent
    return Path.cwd()


def resolve_projects_dir(workspace: Path) -> Path:
    _load_local_env(workspace / ".env.local")
    override = os.environ.get("CUTPILOT_PROJECTS_DIR", "").strip()
    return Path(override).resolve() if override else (workspace / "projects").resolve()


def find_python() -> str:
    exe = shutil.which("python")
    if exe and Path(exe).is_file():
        return exe
    for cand in (
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Python/Python313/python.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Python/Python312/python.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Python/Python311/python.exe",
    ):
        if cand.is_file():
            return str(cand)
    return "python"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def load_initial_project(projects_dir: Path) -> Path | None:
    if STATE_FILE.is_file():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            slug = data.get("lastSlug")
            if slug and (projects_dir / slug).is_dir():
                return (projects_dir / slug).resolve()
            p = Path(data.get("lastProject", ""))
            if p.is_dir():
                return p.resolve()
        except Exception:
            pass
    if projects_dir.is_dir():
        for entry in sorted(projects_dir.iterdir()):
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            if (entry / "project.json").is_file() or (entry / "edit_config.json").is_file():
                return entry.resolve()
    return None


class ServerManager:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.proc = None
        self.log_file = None
        self.port = None
        self.python = find_python()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        if self.log_file is not None:
            try:
                self.log_file.close()
            except OSError:
                pass
            self.log_file = None

    def start(self, initial_project: Path | None = None) -> str:
        server_py = self.workspace / "engine/studio_server.py"
        if not server_py.is_file():
            raise RuntimeError(f"Engine server not found at {server_py}")
        self.stop()
        port = free_port()
        APP_DIR.mkdir(parents=True, exist_ok=True)
        self.log_file = (APP_DIR / "desktop-server.log").open("ab")
        cmd = [
            self.python, "-B", str(server_py),
            "--port", str(port),
        ]
        if initial_project:
            cmd.extend(["--project", str(initial_project)])
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(self.workspace),
            stdin=subprocess.DEVNULL,
            stdout=self.log_file,
            stderr=subprocess.STDOUT,
            creationflags=LOW_PRIORITY | NO_WINDOW,
        )
        url = f"http://127.0.0.1:{port}/"
        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("The CutPilot server stopped unexpectedly.")
            try:
                with opener.open(url + "api/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        self.port = port
                        return url
            except OSError:
                time.sleep(0.15)
        self.stop()
        raise RuntimeError("Timed out while starting CutPilot.")


class DesktopApi:
    def __init__(self, workspace: Path, projects_dir: Path):
        self.workspace = workspace
        self.projects_dir = projects_dir
        self.window = None

    def get_app_info(self):
        return {
            "desktop": True,
            "appName": "CutPilot",
            "projectsDir": str(self.projects_dir),
        }

    def set_window_title(self, project_title: str):
        if self.window:
            self.window.set_title(f"CutPilot — {project_title}")
        return True

    def open_output_folder(self, slug: str):
        out = (self.projects_dir / slug / "output").resolve()
        if not out.is_relative_to(self.projects_dir.resolve()):
            return False
        out.mkdir(parents=True, exist_ok=True)
        os.startfile(str(out))
        return True

    def open_projects_folder(self):
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.projects_dir))
        return True

    def pick_folder(self, initial_dir: str = None):
        if not self.window:
            return None
        base = initial_dir or str(self.projects_dir)
        picked = self.window.create_file_dialog(webview.FOLDER_DIALOG, directory=base)
        return picked[0] if picked else None


def main():
    parser = argparse.ArgumentParser(description="CutPilot Desktop")
    parser.add_argument("--project", help="Path to the initial project")
    args = parser.parse_args()

    workspace = find_workspace()
    projects_dir = resolve_projects_dir(workspace)
    initial = Path(args.project).resolve() if args.project else load_initial_project(projects_dir)
    manager = ServerManager(workspace)
    atexit.register(manager.stop)
    url = manager.start(initial)

    api = DesktopApi(workspace, projects_dir)
    title_suffix = initial.name if initial else "Editor"
    window = webview.create_window(
        f"CutPilot — {title_suffix}",
        url,
        width=1480,
        height=920,
        min_size=(1100, 700),
        background_color="#17191D",
        js_api=api,
    )
    api.window = window
    window.events.closed += manager.stop
    webview.start(gui="edgechromium")


if __name__ == "__main__":
    main()
