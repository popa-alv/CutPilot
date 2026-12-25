<p align="center">
  <img src="docs/banner.svg" alt="CutPilot — Lightweight, AI-Assisted 2D and Gameplay NLE for Windows" width="100%">
</p>

<p align="center">
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows%2010%2F11-83A9FF?style=flat-square&logo=windows&logoColor=white">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="Node.js" src="https://img.shields.io/badge/Node.js-20%2B-339933?style=flat-square&logo=node.js&logoColor=white">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-00E5FF?style=flat-square">
</p>

**CutPilot** is a lightweight, **AI-assisted** 2D and gameplay NLE video editor for Windows. It combines low CPU/RAM laptop performance with a deterministic JSON timeline (`edit_config.json`) designed for seamless collaboration with AI coding agents.

> [!NOTE]
> **Personal Project · Work in Progress** — CutPilot is a personal project shared openly as-is while it continues to evolve. Features may change over time, and regular updates or ongoing maintenance are not guaranteed, though feedback and forks are always welcome.

---

## Interface Preview

<p align="center">
  <img src="docs/screenshot-editor.png" alt="CutPilot Editor Interface with synthetic demo project" width="100%">
  <br>
  <sub>Live capture of CutPilot using a 100% synthetic demo project (540p proxy playback, Solar Drip HUD overlay, subtitle layer, and multi-track timeline).</sub>
</p>

---

## AI Co-Editing Workflow

Every project lives in a single validated schema (`cutpilot-5`) with Python/JavaScript parity. Sketch directly on a frame, hand the prompt to your AI assistant, and review proposed edits visually before committing them:

```mermaid
flowchart LR
    A["Edit & Sketch<br/>(Draw Mode · D)"] --> B["Copy AI Prompt<br/>+ Annotated Frame"]
    B --> C["AI Agent Edits<br/>edit_config.json"]
    C --> D["Visual Proposal Diff<br/>(If-Match Guard)"]
    D --> E["Apply Atomically<br/>& Snapshot"]
    E --> F["Export MP4 / 3x3 QA<br/>Kdenlive / CapCut Spec"]
```

---

## System Architecture

```mermaid
flowchart TD
    UI["Desktop Shell (pywebview) / Local Browser"] <-->|"Loopback HTTP API + ETag"| SRV["engine/studio_server.py"]
    SRV <--> MODEL["Dual Schema Parity<br/>studio_model.py &harr; studio-core.js"]
    MODEL --> OV["gen_overlays.mjs<br/>(Sharp PNG Overlays)"]
    MODEL --> HF["studio_title.py<br/>(HyperFrames Titles)"]
    MODEL --> RND["render_preview.py<br/>(FFmpeg 540p Proxy &amp; 1080p30 Master)"]
    RND --> OUT["MP4 &middot; 3x3 QA &middot; Kdenlive &middot; CapCut Spec"]
```

---

## Key Features

- **AI-native timeline:** validated, deterministic `edit_config.json` with optimistic revision checks (`If-Match`) and side-by-side JSON proposal review.
- **Draw & Copy AI Prompt (`D`):** annotate any frame with pen, arrow, or rectangle tools and copy a ready-to-paste prompt with the screenshot.
- **Built for laptops:** 540p proxy playback, NTFS hardlink project duplication (0 extra bytes for large media), atomic snapshots, reversible trash, and cancelable background exports.
- **Rich templates & overlays:** built-in text/subtitle/lower-third presets, Solar Drip analysis/gameplay cards, Bezier arrows, callouts, and optional HyperFrames animated titles.
- **Multiple export targets:** 720p/1080p30 MP4 (optional In–Out range and −14 LUFS loudness normalization), 3×3 QA contact sheet, Kdenlive (`.kdenlive`), and optional CapCut timeline spec/draft.

---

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
- `docs/` — README banner and synthetic UI preview screenshot.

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

| Shortcut | Action |
| :--- | :--- |
| `Space` / `J` `K` `L` | Play / Pause / Reverse / Stop / Forward |
| `I` / `O` / `Alt+X` / `Shift+L` | Mark In / Out, clear work area, loop In–Out |
| `V` / `B` / `C` / `Shift+C` | Select, Razor, Split, and Split all tracks |
| `Q` / `W` / `Shift+Del` | Trim start/end to playhead and Ripple delete |
| `Ctrl+C` / `Ctrl+V` / `Ctrl+Shift+V` | Copy, Paste, and Paste style |
| `D` | Draw mode + **Copy AI prompt with screenshot** |
| `Ctrl+E` | Export dialog (720p/1080p, In–Out, −14 LUFS, Kdenlive, CapCut spec) |
| `?` or `F1` | In-app shortcuts sheet |

## Tests

```powershell
python -m unittest discover -s engine\tests -v
```

## License & Third-Party Notices

Original CutPilot source code is released under the [MIT License](LICENSE).

Vendored assets inside `engine/hyperframes/title/vendor/` keep their respective licenses:
- **Space Grotesk** — SIL Open Font License 1.1 (`Space-Grotesk-OFL.txt`).
- **GSAP 3.15.0** — GreenSock Standard License (`https://gsap.com/standard-license`).
