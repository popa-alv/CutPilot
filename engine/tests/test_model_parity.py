"""Parity tests between studio_model.py (Python) and engine/web/studio-core.js (Node)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parents[1]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from studio_model import compile_timeline, default_empty_config, normalize_config
from studio_paths import NODE


def run_node_core(raw_cfg, media_info):
    script = (
        "const fs = require('node:fs');\n"
        "const vm = require('node:vm');\n"
        "const coreSrc = fs.readFileSync(process.argv[1], 'utf8');\n"
        "const ctx = vm.createContext(Object.create(null));\n"
        "new vm.Script(coreSrc, {filename: 'studio-core.js'}).runInContext(ctx);\n"
        "const payload = JSON.parse(fs.readFileSync(0, 'utf8'));\n"
        "const cfg = ctx.StudioCore.normalizeConfig(payload.cfg, payload.media);\n"
        "const tl = ctx.StudioCore.compileTimeline(cfg);\n"
        "process.stdout.write(JSON.stringify({cfg, tl}));\n"
    )
    proc = subprocess.run(
        [str(NODE), "-e", script, str(ENGINE_DIR / "web/studio-core.js")],
        input=json.dumps({"cfg": raw_cfg, "media": media_info}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(proc.stdout)


def synthetic_media():
    return {
        "/engine-assets/default_logo.png": {"kind": "image", "size": 100, "mtimeNs": "1"},
        "/input/a.mp4": {
            "kind": "video",
            "size": 1000,
            "mtimeNs": "1",
            "frames": 60,
            "videoTicks": 12000000,
            "videoStream": 0,
            "audioStream": 1,
            "samples": 96000,
            "channels": 2,
        },
        "/assets/audio/tone.wav": {
            "kind": "audio",
            "size": 2000,
            "mtimeNs": "1",
            "audioStream": 0,
            "samples": 96000,
            "channels": 2,
        },
    }


def synthetic_v4_config():
    return {
        "schemaVersion": 4,
        "meta": {
            "slug": "synthetic-v4",
            "title": "Synthetic v4 Demo",
            "fps": 30,
            "width": 1920,
            "height": 1080,
            "logoSrc": "/engine-assets/default_logo.png",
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
        "segments": [
            {
                "id": "seg1",
                "source": "/input/a.mp4",
                "srcStartTick": 0,
                "srcEndTick": 6000000,
                "speed": 1,
                "frameCount": 30,
                "transitionOut": {"type": "crossfade", "durationFrames": 6},
            },
            {
                "id": "seg2",
                "source": "/input/a.mp4",
                "srcStartTick": 6000000,
                "srcEndTick": 12000000,
                "speed": 1,
                "frameCount": 30,
                "transitionOut": {"type": "none", "durationFrames": 0},
            },
        ],
        "cards": [
            {
                "id": "card1",
                "mode": 1,
                "segmentId": "seg1",
                "startFrame": 0,
                "endFrame": 24,
                "text": "DEMO CARD",
            }
        ],
        "freeElements": [
            {
                "id": "txt1",
                "type": "text",
                "startFrame": 6,
                "endFrame": 40,
                "text": "Overlay Test",
            },
            {
                "id": "logo1",
                "type": "logo",
                "file": "/engine-assets/default_logo.png",
                "startFrame": 0,
                "endFrame": 30,
            },
        ],
        "audio": {
            "tracks": {
                "game": {
                    "volume": 0.85,
                    "clips": [
                        {"id": "g1", "segmentId": "seg1", "startSample": 0, "endSample": 30 * 1600},
                        {"id": "g2", "segmentId": "seg2", "startSample": 0, "endSample": 30 * 1600},
                    ],
                },
                "bgm": {
                    "volume": 0.3,
                    "clips": [
                        {"id": "b1", "file": "/assets/audio/tone.wav", "startSample": 0, "endSample": 48000, "srcStartSample": 0},
                    ],
                },
                "sfx": {"volume": 0.9, "clips": []},
            }
        },
        "markers": [],
    }


class TestModelParity(unittest.TestCase):
    def test_v4_to_v5_migration_parity(self):
        raw = synthetic_v4_config()
        media = synthetic_media()
        cfg_py = normalize_config(raw, media)
        tl_py = compile_timeline(cfg_py)
        js = run_node_core(raw, media)

        self.assertEqual(cfg_py["schemaVersion"], 5)
        self.assertEqual(cfg_py["meta"]["channelHandle"], "")
        self.assertEqual(cfg_py["meta"]["channelSocials"], "")
        self.assertEqual(tl_py["frames"], 54)
        self.assertEqual(tl_py["samples"], 54 * 1600)
        self.assertEqual(cfg_py, js["cfg"])
        self.assertEqual(tl_py, js["tl"])

    def test_empty_project_parity(self):
        raw = default_empty_config("demo", "Demo")
        media = {"/engine-assets/default_logo.png": {"kind": "image", "size": 100, "mtimeNs": "1"}}
        cfg_py = normalize_config(raw, media)
        tl_py = compile_timeline(cfg_py)
        js = run_node_core(raw, media)

        self.assertEqual(cfg_py["segments"], [])
        self.assertEqual(tl_py["frames"], 0)
        self.assertEqual(tl_py["samples"], 0)
        self.assertEqual(cfg_py, js["cfg"])
        self.assertEqual(tl_py, js["tl"])

    def test_v5_features_text_bg_speed4x_wipe_left(self):
        raw = default_empty_config("feat", "Features")
        raw["segments"] = [
            {
                "id": "seg1",
                "source": "/input/a.mp4",
                "srcStartTick": 0,
                "srcEndTick": 7000000,
                "speed": 3.5,
                "frameCount": 10,
                "transitionOut": {"type": "wipe-left", "durationFrames": 4},
            },
            {
                "id": "seg2",
                "source": "/input/a.mp4",
                "srcStartTick": 7000000,
                "srcEndTick": 9000000,
                "speed": 1,
                "frameCount": 10,
                "transitionOut": {"type": "fade-black", "durationFrames": 4},
            },
        ]
        raw["freeElements"] = [
            {
                "id": "txt1",
                "type": "text",
                "startFrame": 0,
                "endFrame": 10,
                "text": "Hello CutPilot",
                "bg": {"enabled": True, "color": "#0B1020", "alpha": 0.85, "paddingX": 24, "paddingY": 14, "radius": 16},
            }
        ]
        raw["workArea"] = {"inFrame": 2, "outFrame": 12}
        raw["ui"] = {"lockedLanes": ["bgm"], "hiddenLanes": ["element"], "safeGuide": "thirds"}
        media = {
            "/engine-assets/default_logo.png": {"kind": "image", "size": 100, "mtimeNs": "1"},
            "/input/a.mp4": {"kind": "video", "size": 1000, "mtimeNs": "1", "frames": 60, "videoTicks": 12000000, "videoStream": 0, "audioStream": None},
        }
        cfg_py = normalize_config(raw, media)
        tl_py = compile_timeline(cfg_py)
        js = run_node_core(raw, media)

        self.assertEqual(cfg_py, js["cfg"])
        self.assertEqual(tl_py, js["tl"])
        self.assertTrue(cfg_py["freeElements"][0]["bg"]["enabled"])
        self.assertEqual(tl_py["runs"][0]["overlap"], 4)

    def test_gen_overlays_smoke(self):
        with tempfile.TemporaryDirectory(prefix="cutpilot-ov-") as tmp:
            tmp_path = Path(tmp)
            cfg_path = tmp_path / "edit_config.json"
            manifest_path = tmp_path / "manifest.json"
            out_dir = tmp_path / "out"
            cfg_path.write_text(json.dumps(synthetic_v4_config()), encoding="utf-8")
            manifest_path.write_text(json.dumps(synthetic_media()), encoding="utf-8")

            proc = subprocess.run(
                [
                    str(NODE),
                    str(ENGINE_DIR / "gen_overlays.mjs"),
                    "--project", str(tmp_path),
                    "--config", str(cfg_path),
                    "--manifest", str(manifest_path),
                    "--output", str(out_dir),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + "\n" + proc.stdout)
            layout_json = out_dir / "studio-layout.json"
            self.assertTrue(layout_json.is_file())
            data = json.loads(layout_json.read_text(encoding="utf-8"))
            self.assertEqual(data["version"], "cutpilot-5")
            self.assertEqual(len(data["items"]), 3)
            for item in data["items"].values():
                self.assertTrue((out_dir / item["file"]).is_file())


if __name__ == "__main__":
    unittest.main()
