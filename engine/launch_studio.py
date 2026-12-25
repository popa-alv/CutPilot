"""Launch CutPilot in the local browser or verify toolchain dependencies (--check)."""
import argparse
import sys
import webbrowser
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from studio_paths import FFMPEG, FFPROBE, HYPERFRAMES_PKG, NODE, PROJECTS_DIR, SHARP_DIR
from studio_server import StudioServer
from studio_title import local_chrome


def check_dependencies() -> bool:
    checks = [
        ("Node.js", NODE.is_file(), str(NODE)),
        ("FFmpeg", FFMPEG.is_file(), str(FFMPEG)),
        ("FFprobe", FFPROBE.is_file(), str(FFPROBE)),
        ("Sharp", SHARP_DIR.is_dir(), str(SHARP_DIR)),
        ("HyperFrames", HYPERFRAMES_PKG.is_dir(), str(HYPERFRAMES_PKG)),
    ]
    ok = True
    for name, present, path in checks:
        print(f"[{'OK' if present else 'MISSING'}] {name}: {path}")
        if not present:
            ok = False
    try:
        chrome = local_chrome()
        print(f"[OK] Chrome: {chrome}")
    except RuntimeError as err:
        print(f"[WARN] Chrome: {err}")
    return ok


def main():
    ap = argparse.ArgumentParser(description="CutPilot launcher")
    ap.add_argument("--check", action="store_true", help="Check dependencies and exit")
    ap.add_argument("--project", help="Initial project slug or path")
    ap.add_argument("--port", type=int, default=8787)
    args = ap.parse_args()

    if args.check:
        sys.exit(0 if check_dependencies() else 1)

    initial = None
    if args.project:
        cand = Path(args.project)
        initial = cand.resolve() if cand.is_dir() else (PROJECTS_DIR / args.project).resolve()

    with StudioServer(initial_project=initial, port=args.port, projects_dir=PROJECTS_DIR) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"CutPilot running at {url} (project: {server.studio.active.slug})", flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
