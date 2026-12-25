"""Smoke tests for CutPilot render engine, new transitions, In/Out range, -14 LUFS, and Kdenlive."""
import json
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parents[1]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from build_kdenlive import build_kdenlive_project
from render_preview import export_mp4, ff, probe
from studio_model import default_empty_config, media_manifest, normalize_config, stable


class TestRenderSmoke(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cutpilot-render-")
        self.root = Path(self.tmp.name)
        (self.root / "input").mkdir()
        (self.root / "assets").mkdir()
        (self.root / "output").mkdir()
        # Generate two short synthetic 2s 1080p30 CFR clips with 440Hz audio
        for name, color in (("a.mp4", "0x203050"), ("b.mp4", "0x402030")):
            dest = self.root / "input" / name
            ff([
                "-f", "lavfi", "-i", f"color=c={color}:s=1920x1080:r=30:d=2",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ac", "2", "-ar", "48000",
                "-video_track_timescale", "6000000", "-threads", "2", dest,
            ], self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _build_cfg(self):
        raw = default_empty_config("smoke", "Smoke Test")
        raw["segments"] = [
            {
                "id": "s1",
                "source": "/input/a.mp4",
                "srcStartTick": 0,
                "srcEndTick": 10000000,
                "speed": 2.5,
                "frameCount": 20,
                "transitionOut": {"type": "wipe-left", "durationFrames": 4},
            },
            {
                "id": "s2",
                "source": "/input/b.mp4",
                "srcStartTick": 0,
                "srcEndTick": 8000000,
                "speed": 1,
                "frameCount": 40,
                "transitionOut": {"type": "fade-black", "durationFrames": 4},
            },
        ]
        raw["freeElements"] = [
            {
                "id": "t1",
                "type": "text",
                "startFrame": 0,
                "endFrame": 30,
                "text": "CutPilot Smoke",
                "bg": {"enabled": True, "color": "#0B1020", "alpha": 0.8, "paddingX": 20, "paddingY": 10, "radius": 12},
            }
        ]
        raw["audio"]["tracks"]["game"]["clips"] = [
            {"id": "g1", "segmentId": "s1", "startSample": 0, "endSample": 20 * 1600},
            {"id": "g2", "segmentId": "s2", "startSample": 0, "endSample": 40 * 1600},
        ]
        media = media_manifest(self.root, raw)
        cfg = normalize_config(raw, media)
        (self.root / "edit_config.json").write_bytes(stable(cfg))
        return cfg, media

    def test_render_std_range_lufs_and_kdenlive(self):
        cfg, media = self._build_cfg()

        # 1. Full 1080p_std with wipe-left, fade-black, 2.5x speed, text+bg
        res = export_mp4(self.root, cfg, media, "0" * 64, {"quality": "1080p_std", "filename": "smoke_full.mp4", "includeQa": False})
        mp4 = self.root / res["mp4"]
        self.assertTrue(mp4.is_file())
        streams = probe(mp4, self.root)["streams"]
        v = next(s for s in streams if s["codec_type"] == "video")
        a = next(s for s in streams if s["codec_type"] == "audio")
        self.assertEqual((v["width"], v["height"], v["avg_frame_rate"]), (1920, 1080, "30/1"))
        self.assertEqual(v.get("color_space"), "bt709")
        self.assertEqual((a["codec_name"], a["channels"], a["sample_rate"]), ("aac", 2, "48000"))

        # 2. Range In/Out (30 frames) + -14 LUFS
        res2 = export_mp4(
            self.root, cfg, media, "0" * 64,
            {"quality": "720p_fast", "filename": "smoke_range.mp4", "range": {"inFrame": 10, "outFrame": 40}, "normalizeLufs": True, "includeQa": False},
        )
        mp4_2 = self.root / res2["mp4"]
        self.assertTrue(mp4_2.is_file())
        v2 = next(s for s in probe(mp4_2, self.root)["streams"] if s["codec_type"] == "video")
        self.assertEqual(int(v2["nb_frames"]), 30)
        self.assertEqual((v2["width"], v2["height"]), (1280, 720))

        # 3. Kdenlive multi-source without BGM
        kpath = build_kdenlive_project(self.root, cfg, media)
        self.assertTrue(kpath.is_file())
        tree = ET.parse(kpath)
        prods = [el.attrib["id"] for el in tree.getroot().findall("producer")]
        self.assertIn("prod_video_0", prods)
        self.assertIn("prod_video_1", prods)


if __name__ == "__main__":
    unittest.main()
