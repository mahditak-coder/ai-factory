"""Phase 10 — REAL HTTP requests through the running server (auth + CSRF).

Starts the actual ThreadingHTTPServer/Handler on a free localhost port with a
temporary project root, then drives real HTTP using urllib. No handler methods
are called directly and production authentication is never weakened.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import core.config as config
import core.confirmations as cf
import core.critique as critique
import core.panelauth as panelauth
import core.request_intelligence as ri
import core.workflow as wf
from core import server

PROJECT = "p10-http"


def request(base, path, body=None, headers=None, cookies=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, data=data)
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    if cookies:
        req.add_header("Cookie", "; ".join(
            "%s=%s" % (k, v) for k, v in cookies.items()))
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw[:200]}


class HttpBoundaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.patches = [
            mock.patch.object(config, "PROJECT_ROOT", root),
            mock.patch.object(config, "PROJECTS_DIR", root / "projects"),
            mock.patch.object(server, "PROJECT_ROOT", root),
            mock.patch.object(server, "PROJECTS_DIR", root / "projects"),
            mock.patch.object(server, "LOG_FILE", root / "server.log"),
            mock.patch.object(server, "ERROR_LOG_FILE", root / "error.log"),
            mock.patch.object(server, "PID_FILE", root / "server.pid"),
            mock.patch.object(server, "DASHBOARD_DIR",
                              Path(__file__).resolve().parents[2] / ".." /
                              "dashboard"),
        ]
        for patcher in cls.patches:
            patcher.start()
        (root / "projects" / PROJECT / "spec").mkdir(parents=True,
                                                     exist_ok=True)
        (root / "projects" / PROJECT / "quality").mkdir(parents=True,
                                                        exist_ok=True)
        (root / "projects" / PROJECT / "meta.json").write_text(json.dumps({
            "name": PROJECT, "type": "webapp", "version": "1.0.0"}),
            encoding="utf-8")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.httpd.daemon_threads = True
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        for patcher in reversed(cls.patches):
            patcher.stop()
        cls.tmp.cleanup()

    def setUp(self):
        root = Path(self.tmp.name)
        self.patches = [
            mock.patch.object(ri, "_STORE", root / "requests.json"),
            mock.patch.object(cf, "_STORE", root / "confirm.json"),
            mock.patch.object(wf, "_STORE", root / "workflow.json"),
            mock.patch.object(critique, "_LEDGER", root / "critique.json"),
            mock.patch.object(critique, "_FLAGS", root / "flags.json"),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        (root / "requests.json").write_text(json.dumps({
            "schema": ri.STORE_VERSION, "items": {}}), encoding="utf-8")
        (root / "confirm.json").write_text(json.dumps({"items": {}}),
                                           encoding="utf-8")
        (root / "workflow.json").write_text(json.dumps({"items": {}}),
                                            encoding="utf-8")
        (root / "critique.json").write_text(json.dumps({
            "schema": critique.SCHEMA, "entries": []}), encoding="utf-8")
        panelauth._sessions.clear()
        admin_patch = mock.patch.object(panelauth, "_ADMIN_FILE",
                                        root / "panel_admin.json")
        admin_patch.start()
        self.addCleanup(admin_patch.stop)
        admin_file = root / "panel_admin.json"
        if admin_file.exists():
            admin_file.unlink()
        status, data = request(self.base, "/api/panel/init",
                               {"password": "http-test-password-123"})
        self.assertEqual(status, 200, data)
        self.cookies = {}
        for value in data.get("__cookies", []):
            for part in value.split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    if k in (panelauth.SESSION_COOKIE, panelauth.CSRF_COOKIE):
                        self.cookies[k] = v
        if not self.cookies:
            # Read Set-Cookie headers from a fresh login.
            req = urllib.request.Request(self.base + "/api/panel/login",
                data=json.dumps({"password": "http-test-password-123"}).encode())
            req.add_header("Content-Type", "application/json")
            with urllib.request.urlopen(req, timeout=10) as resp:
                cookies = resp.headers.get_all("Set-Cookie") or []
            for value in cookies:
                for part in value.split(";"):
                    if "=" in part:
                        k, v = part.strip().split("=", 1)
                        if k in (panelauth.SESSION_COOKIE,
                                 panelauth.CSRF_COOKIE):
                            self.cookies[k] = v
        self.session = self.cookies[panelauth.SESSION_COOKIE]
        self.csrf = self.cookies[panelauth.CSRF_COOKIE]
        self.headers = {"X-Panel-CSRF": self.csrf}

    def post(self, path, body):
        return request(self.base, path, body, self.headers, self.cookies)

    def get(self, path):
        return request(self.base, path, None, None, self.cookies)

    def test_01_missing_session_and_csrf_rejected(self):
        status, data = request(self.base, "/api/requests/intake",
                               {"text": "test", "project": PROJECT})
        self.assertEqual(status, 401, data)
        status, data = request(self.base, "/api/requests/intake",
                               {"text": "test", "project": PROJECT},
                               cookies=self.cookies)   # session, no CSRF
        self.assertEqual(status, 403, data)
        status, data = request(self.base, "/api/requests/intake",
                               {"text": "test", "project": PROJECT},
                               {"X-Panel-CSRF": "wrong"}, self.cookies)
        self.assertEqual(status, 403, data)

    def test_02_full_http_path_and_replay_rejected(self):
        status, data = self.post("/api/requests/intake",
            {"text": "ساخت سیستم پرداخت آنلاین وب", "project": PROJECT})
        self.assertEqual(status, 200, data)
        rid = data["request"]["request_id"]
        status, data = self.post("/api/requests/plan", {"request_id": rid})
        self.assertEqual(status, 200, data)
        status, data = self.post("/api/requests/approval-token",
                                 {"request_id": rid})
        self.assertEqual(status, 200, data)
        token = data["approval"]["confirm_token"]
        status, data = self.post("/api/requests/approve", {
            "request_id": rid, "token": token, "project": PROJECT,
            "actor": panelauth.PANEL_PRINCIPAL, "session_id": self.session})
        self.assertEqual(status, 200, data)
        replay = self.post("/api/requests/approve", {
            "request_id": rid, "token": token, "project": PROJECT,
            "actor": panelauth.PANEL_PRINCIPAL, "session_id": self.session})
        self.assertNotEqual(replay[0], 200)
        status, data = self.post("/api/requests/execution/proposal",
                                 {"request_id": rid, "project": PROJECT})
        self.assertEqual(status, 200, data)
        # Confirmation uses the SERVER-STORED token (empty token in body).
        status, data = self.post("/api/requests/execution/confirm", {
            "request_id": rid, "project": PROJECT})
        self.assertEqual(status, 200, data)
        self.assertEqual(ri.get(rid)["execution"]["state"], "AUTHORIZED")

    def test_03_workflow_http_positive_path_and_replay(self):
        status, data = self.post("/api/requests/intake",
            {"text": "ساخت سیستم پرداخت آنلاین وب", "project": PROJECT})
        self.assertEqual(status, 200, data)
        rid = data["request"]["request_id"]
        self.assertEqual(self.post("/api/requests/plan",
            {"request_id": rid})[0], 200)
        token = self.post("/api/requests/approval-token",
            {"request_id": rid})[1]["approval"]["confirm_token"]
        self.assertEqual(self.post("/api/requests/approve", {
            "request_id": rid, "token": token, "project": PROJECT,
            "actor": panelauth.PANEL_PRINCIPAL,
            "session_id": self.session})[0], 200)
        self.assertEqual(self.post("/api/requests/execution/proposal",
            {"request_id": rid, "project": PROJECT})[0], 200)
        self.assertEqual(self.post("/api/requests/execution/confirm",
            {"request_id": rid, "project": PROJECT})[0], 200)
        rec = ri.get(rid)
        self.assertEqual(rec["execution"]["state"], "AUTHORIZED")
        # REAL canonical binding: exact id/project/goal/plan hash.
        wf.create(PROJECT, "webapp", str(rec.get("goal") or ""),
                  request_id=rid,
                  plan_hash=str(rec["plan"]["hash"]),
                  dag=[{"id": "s01", "role": "developer", "title": "produce",
                        "kind": "code", "deps": [], "tool": "text"}])
        def producer(project, stage, goal):
            path = config.PROJECTS_DIR / project / "spec" / "product.md"
            path.write_text("# real HTTP artifact\n", encoding="utf-8")
            return {"status": "PASS", "artifacts": [
                {"path": "spec/product.md",
                 "sha256": wf.sha256_file("spec/product.md", project)}]}
        from core import workflow_executor
        with mock.patch.object(workflow_executor, "run", producer):
            status, data = self.post("/api/workflow/run", {
                "project": PROJECT, "stage": "s01", "request_id": rid,
                "goal": str(rec.get("goal") or "")})
        self.assertTrue(data.get("ok"), data)
        self.assertEqual(wf.by_project(PROJECT)["status"], wf.AWAIT_REVIEW)
        self.assertEqual(ri.get(rid)["execution"]["state"], "CONSUMED")
        # Replay: same HTTP execution with a fresh workflow cannot re-consume.
        (Path(self.tmp.name) / "workflow.json").write_text(json.dumps({}),
            encoding="utf-8")
        wf.create(PROJECT, "webapp", str(rec.get("goal") or ""),
                  request_id=rid, plan_hash=str(rec["plan"]["hash"]),
                  dag=[{"id": "s01", "role": "developer", "title": "produce",
                        "kind": "code", "deps": [], "tool": "text"}])
        status, data = self.post("/api/workflow/run", {
            "project": PROJECT, "stage": "s01", "request_id": rid,
            "goal": str(rec.get("goal") or "")})
        self.assertFalse(data.get("ok", True), data)
        self.assertIn("execution-authorization", str(data))

    def test_03b_http_negative_bindings(self):
        status, data = self.post("/api/workflow/run", {
            "project": PROJECT, "stage": "s01", "request_id": "missing",
            "goal": ""})
        self.assertFalse(data.get("ok", True), data)
        status, data = request(self.base, "/api/requests/intake",
            {"text": "x" * 100, "project": PROJECT},
            self.headers, self.cookies)   # valid auth, malformed request
        self.assertIn(status, (200, 400))

    def test_04_critique_confirmation_requires_auth(self):
        status, data = request(self.base,
            "/api/workflow/critique/confirmation",
            {"project": PROJECT, "stage": "s01", "review_id": "missing"})
        self.assertEqual(status, 401, data)
        status, data = self.post("/api/workflow/critique/confirmation",
            {"project": PROJECT, "stage": "s01", "review_id": "missing"})
        self.assertEqual(status, 409, data)


if __name__ == "__main__":
    unittest.main()
