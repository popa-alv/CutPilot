# CutPilot

Lightweight, **AI-assisted** 2D and gameplay NLE video editor for Windows. Designed for low CPU/RAM usage on laptops, deterministic JSON timelines, and seamless collaboration with AI coding agents.

## Why CutPilot?

- **AI-native editing workflow:** every project is stored as a validated, deterministic `edit_config.json` timeline with Python/JavaScript schema parity (`cutpilot-5`).
- **Draw & Copy AI Prompt (`D`):** sketch directly over any frame in the viewer and copy a structured prompt + annotated screenshot for your AI assistant, then review and apply its `{baseRevision, config}` JSON proposal side-by-side.
- **Fast on laptops:** 540p proxy playback, atomic snapshots, reversible trash, NTFS hardlink project duplication, and cancelable background exports.
- **Multiple export targets:** 720p/1080p30 MP4 (optional In–Out range and −14 LUFS normalization), 3×3 QA contact sheet, Kdenlive (`.kdenlive`), and optional CapCut spec/draft.

## Requirements

- **OS:** Windows 10/11
- **Python:** 3.11+
- **FFmpeg & FFprobe** on `PATH`
- **Node.js:** 20+ (with `npm` for `sharp` and `hyperframes`)
- **Microsoft Edge WebView2** (for the desktop app via `pywebview`)
- **Google Chrome** (optional, required for HyperFrames animated titles)

## Installation & Quick Start

1. Install Python and Node.js dependencies in the repository root:
   ```powershell
   pip install -r requirements.txt
   npm install
   ```
   *(If your portable binaries are not on `PATH`, copy `.env.example` to `.env.local` and configure the override paths.)*

2. Verify the toolchain:
   ```powershell
   python -B engine\launch_studio.py --check
   ```

3. Launch CutPilot:
   - **Browser mode (no build required):**
     ```powershell
     python -B engine\launch_studio.py
     ```
   - **Desktop executable (`.exe`):**
     Install PyInstaller (`pip install pyinstaller`) and run `app\build_exe.ps1` to generate `app\dist\CutPilot.exe` and a Desktop shortcut.
   - **One-click launcher:** double-click `Launch CutPilot.cmd` (launches `app\dist\CutPilot.exe` if built, otherwise opens the local browser).

## Folder Structure

- `projects/` — Local video projects (each containing `project.json`, `edit_config.json`, `input/`, `assets/`, `snapshots/`, and `output/`). Ignored by Git except `.gitkeep`.
- `engine/` — Shared backend and web UI (loopback HTTP server, deterministic timeline model, renderer, HyperFrames title template, and frontend scripts).
- `app/` — Windows desktop shell (`pywebview` + icon generator and PyInstaller build script).

## Project Management

- **Hot-switch projects:** click the project pill in the top bar or press `Ctrl+O`.
- **New project:** `Ctrl+N` (templates: *Blank*, *Gameplay / Speedrun*, and *Quick Clips / Tutorial*).
- **Save As / Duplicate:** `Ctrl+Shift+S` (instant hardlink cloning without duplicating large media files).
- **Portable `.cutpilot` bundles:** export or import complete projects (or drag a `.cutpilot` file into the window).
- **Snapshots & Cache:** create restore points and clear preview caches from **Inspector → Project**.

## Optional CapCut Export

- Generating the timeline specification JSON works out of the box:
  ```powershell
  python -B engine\build_capcut.py --project <path> --spec-only
  ```
- Building a native CapCut draft is optional and requires setting `CUTPILOT_CAPCUT_BUILDER` in `.env.local` to an external builder script.

## Keyboard Shortcuts

- `Space` / `J K L`: Play / Pause / Transport
- `I` / `O` / `Alt+X` / `Shift+L`: In–Out work area and loop
- `V` / `B` / `C` / `Shift+C`: Select, Razor, Split, and Split all
- `Q` / `W` / `Shift+Del`: Trim start/end to playhead and Ripple delete
- `Ctrl+C` / `Ctrl+V` / `Ctrl+Shift+V`: Copy, Paste, and Paste style
- `D`: Draw mode + **Copy AI prompt with screenshot**
- `Ctrl+E`: Export dialog (720p/1080p, In–Out range, −14 LUFS, Kdenlive, CapCut spec)
- `?` or `F1`: In-app shortcuts sheet

## Tests

```powershell
python -m unittest discover -s engine\tests -v
```

## License & Third-Party Notices

Original CutPilot source code is released under the [MIT License](LICENSE).

Vendored assets inside `engine/hyperframes/title/vendor/` keep their respective licenses:
- **Space Grotesk** — SIL Open Font License 1.1 (`Space-Grotesk-OFL.txt`).
- **GSAP 3.15.0** — GreenSock Standard License (`https://gsap.com/standard-license`).
