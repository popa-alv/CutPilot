"""HTTP integration tests for CutPilot ProjectManager & multi-project StudioServer."""
import io
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ENGINE_DIR = Path(__file__).resolve().parents[1]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from studio_server import StudioServer


class TestProjectsApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cutpilot-api-test-")
        self.projects_dir = Path(self.tmp.name) / "projects"
        self.server = StudioServer(initial_project=None, port=0, projects_dir=self.projects_dir)
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = build_opener(ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None, content_type="application/json"):
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = content_type
            hdrs["Content-Length"] = str(len(data))
        r = Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            with self.opener.open(r, timeout=10) as resp:
                raw = resp.read()
                ct = resp.headers.get("Content-Type", "")
                parsed = json.loads(raw) if "application/json" in ct else raw
                return resp.status, parsed, dict(resp.headers)
        except HTTPError as err:
            raw = err.read()
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = raw
            return err.code, parsed, dict(err.headers)

    def test_full_project_lifecycle(self):
        # 1. Health & projects list
        st, health, _ = self.req("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertEqual(health["service"], "cutpilot")
        self.assertEqual(health["protocol"], 6)

        st, listing, _ = self.req("GET", "/api/projects")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(listing["projects"]), 1)

        # 2. Create empty project
        st, created, _ = self.req("POST", "/api/projects/create", {"title": "Video Demo", "template": "gameplay", "openNow": True})
        self.assertEqual(st, 201)
        self.assertEqual(created["activeSlug"], "video-demo")

        st, cfg, hdrs = self.req("GET", "/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(cfg["schemaVersion"], 5)
        self.assertEqual(cfg["segments"], [])
        self.assertEqual(cfg["ui"]["safeGuide"], "hud-smo")
        etag = hdrs.get("ETag")
        self.assertTrue(etag)

        # 3. Save with valid and invalid If-Match
        cfg["meta"]["title"] = "Video Demo Edited"
        st, _, _ = self.req("POST", "/api/save", cfg, headers={"If-Match": '"bad-etag"'})
        self.assertEqual(st, 412)

        st, saved, hdrs2 = self.req("POST", "/api/save", cfg, headers={"If-Match": etag})
        self.assertEqual(st, 200)
        self.assertTrue(saved["ok"])
        _ = hdrs2.get("ETag")

        # 4. Save As
        st, cloned, _ = self.req("POST", "/api/projects/save-as", {"title": "Video Demo Copy", "switchTo": True})
        self.assertEqual(st, 201)
        self.assertEqual(cloned["activeSlug"], "video-demo-copy")
        st, cfg_clone, hdrs_c = self.req("GET", "/api/config")
        self.assertEqual(st, 200)
        self.assertEqual(cfg_clone["meta"]["slug"], "video-demo-copy")

        # 5. Snapshots create + edit + restore
        st, snap_res, _ = self.req("POST", "/api/snapshots/create", {"label": "Before editing"})
        self.assertEqual(st, 201)
        snap_id = snap_res["snapshot"]["id"]

        cfg_clone["meta"]["title"] = "Temporary Title"
        st, _, hdrs_c2 = self.req("POST", "/api/save", cfg_clone, headers={"If-Match": hdrs_c["ETag"]})
        self.assertEqual(st, 200)

        st, restored, _ = self.req("POST", "/api/snapshots/restore", {"id": snap_id}, headers={"If-Match": hdrs_c2["ETag"]})
        self.assertEqual(st, 200)
        self.assertEqual(restored["config"]["meta"]["title"], "Video Demo Copy")

        # 6. Export .cutpilot + Import .cutpilot round-trip + malicious zip-slip rejection
        st, bundle_bytes, _ = self.req("GET", "/api/projects/export-bundle?slug=video-demo-copy")
        self.assertEqual(st, 200)
        self.assertIsInstance(bundle_bytes, bytes)
        self.assertGreater(len(bundle_bytes), 100)

        st, imported, _ = self.req("POST", "/api/projects/import-bundle?name=video-demo-copy.cutpilot&open=0",
                                   body=bundle_bytes, content_type="application/octet-stream")
        self.assertEqual(st, 201)
        self.assertNotEqual(imported["project"]["slug"], "video-demo-copy")

        # Malicious zip-slip
        bad_buf = io.BytesIO()
        with zipfile.ZipFile(bad_buf, "w") as zf:
            zf.writestr("../evil.txt", "boom")
            zf.writestr("edit_config.json", "{}")
        st, _, _ = self.req("POST", "/api/projects/import-bundle?name=evil.cutpilot&open=0",
                            body=bad_buf.getvalue(), content_type="application/octet-stream")
        self.assertIn(st, (400, 422))

        # 7. Trash project
        imported_slug = imported["project"]["slug"]
        st, trashed, _ = self.req("POST", "/api/projects/trash", {"slug": imported_slug})
        self.assertEqual(st, 200)
        self.assertTrue(trashed["ok"])
        st, listing2, _ = self.req("GET", "/api/projects")
        slugs = [p["slug"] for p in listing2["projects"]]
        self.assertNotIn(imported_slug, slugs)

        # 8. Cache stats & clear
        st, stats, _ = self.req("GET", "/api/cache/stats")
        self.assertEqual(st, 200)
        self.assertIn("totalReclaimableBytes", stats)
        st, cleared, _ = self.req("POST", "/api/cache/clear", {})
        self.assertEqual(st, 200)
        self.assertIn("freedBytes", cleared)


if __name__ == "__main__":
    unittest.main()
