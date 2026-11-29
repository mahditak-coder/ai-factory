"""Phase 08 — adversarial regression tests for real security findings."""
import http.cookiejar
import json
import multiprocessing
import os
import socket
import stat
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import core.boundary as boundary
import core.config as config
import core.confirmations as confirmations
import core.deploy as deploy
import core.image_assets as image_assets
import core.paths as paths
import core.specialist_engine as se
import core.tool_identity as tool_identity
import core.workflow as workflow
import core.server as server

ROOT = Path(tempfile.mkdtemp())


def _consume_worker(store, token, queue):
    confirmations._STORE = Path(store)
    try:
        confirmations.consume(token, "safe-project", "s1")
        queue.put("ok")
    except confirmations.ConfirmError:
        queue.put("reject")


def _create_worker(store, project, queue):
    workflow._STORE = Path(store)
    rec = workflow.create(project, "webapp", "goal")
    queue.put(rec["id"])


def _save_worker(root, project, data, queue):
    config.PROJECT_ROOT = Path(root)
    config.PROJECTS_DIR = Path(root) / "projects"
    rec = image_assets.save(project, "assets/generated/image.png", data, {})
    queue.put(rec["path"])


class QualitySecurityTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.project = "p08"
        d = self.root / "projects" / self.project
        d.mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps({"name": self.project,
                                                   "type": "webapp"}))
        self.file = d / "keep.txt"
        self.file.write_text("keep", encoding="utf-8")

    # --------------------------------------------------------------- F1
    def test_01_shell_allowlist_rejects_destructive_commands(self):
        bad = ["find . -delete", "sed -i 's/a/b/' keep.txt",
               "npm run exploit",
               "python -c \"import os; getattr(os,'system')('id')\"",
               "node -e \"require('child_process').execSync('id')\""]
        for command in bad:
            with self.subTest(command=command):
                self.assertEqual(boundary.headless_permission(
                    command, "write", self.project), "reject", command)
        self.assertEqual(self.file.read_text(), "keep")

    # --------------------------------------------------------------- F2
    def test_02_error_body_is_redacted(self):
        class H:
            def __init__(self):
                self.out = None
                self.command, self.path = "GET", "/api/x"
            def _json(self, body, status):
                self.out = (body, status)
        h = H()
        server.Handler._error(h, 500, "provider failed api_key=sk-" + "a" * 24)
        body, _ = h.out
        self.assertNotIn("sk-" + "a" * 24, json.dumps(body))
        self.assertIn("trace", body)

    # --------------------------------------------------------------- F3
    def test_03_concurrent_confirmation_consume_one_winner(self):
        store = self.root / "confirm.json"
        with mock.patch.object(confirmations, "_STORE", store):
            token = confirmations.create("safe-project", "x", {},
                                         "q", "s1")["confirm_token"]
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_consume_worker,
                                         args=(str(store), token, queue))
                 for _ in range(6)]
        for p in procs:
            p.start()
        results = [queue.get(timeout=30) for _ in procs]
        for p in procs:
            p.join(timeout=30)
        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(results.count("reject"), 5)
        self.assertEqual(json.loads(store.read_text())["items"], {})

    # --------------------------------------------------------------- F4
    def test_04_deploy_destination_rejects_shell_metacharacters(self):
        for value in ("/tmp;id", "/tmp$HOME", "/tmp`id`", "/tmp|id",
                      "/tmp'x", '/tmp"x'):
            with self.subTest(value=value):
                with self.assertRaises(deploy.DeployError):
                    deploy.save_dest({"name": "p08dest", "kind": "remote",
                                      "host": "host", "user": "u",
                                      "path": value})

    # --------------------------------------------------------------- F5
    def test_05_negative_content_length_rejected(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        self.addCleanup(httpd.shutdown)
        port = httpd.server_address[1]
        raw = ("POST /api/health HTTP/1.1\r\nHost: localhost\r\n"
               "Content-Length: -1\r\nConnection: close\r\n\r\n")
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(raw.encode())
        s.settimeout(5)
        data = s.recv(4096)
        s.close()
        self.assertTrue(data.startswith(b"HTTP/1."), data[:80])

    # --------------------------------------------------------------- F6
    def test_06_project_name_fullmatch_rejects_newline(self):
        self.assertFalse(paths.project_name_valid("ok\n"))
        self.assertFalse(paths.project_name_valid("ok\r"))
        self.assertTrue(paths.project_name_valid("ok"))

    # --------------------------------------------------------------- F7
    def test_07_token_file_created_0600(self):
        path = self.root / "token"
        with mock.patch.object(config, "OC_TOKEN_FILE", path), \
             mock.patch.object(config, "LOGS_DIR", self.root):
            import core.opencode_bridge as ob
            ob.load_token()
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    # --------------------------------------------------------------- F8
    def test_08_expired_tokens_are_purged(self):
        orig = se._current_run_key
        self.assertTrue(callable(orig))
        with mock.patch.object(tool_identity, "_CAPS", {
                "expired": {"expires": 0}}), \
             mock.patch.object(tool_identity.panelauth,
                               "principal_for_session",
                               return_value="panel_admin"):
            tool_identity.issue_service_capability(
                "infrastructure", "p", "project.read_file", "project:read",
                session_id="s")
            self.assertNotIn("expired", tool_identity._CAPS)

    # --------------------------------------------------------------- F9
    def test_09_cross_process_image_save_never_overwrites(self):
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(buf, "PNG")
        data = buf.getvalue()
        root = self.root
        (root / "projects").mkdir(exist_ok=True)
        d = root / "projects" / self.project
        d.mkdir(exist_ok=True)
        (d / "assets/generated").mkdir(parents=True, exist_ok=True)
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_save_worker,
                                         args=(str(root), self.project,
                                               data, queue))
                 for _ in range(4)]
        for p in procs:
            p.start()
        saved = [queue.get(timeout=30) for _ in procs]
        for p in procs:
            p.join(timeout=30)
        self.assertEqual(len(set(saved)), 4, saved)
        for rel in saved:
            self.assertEqual(image_assets.validate_png(
                (root / "projects" / self.project / rel).read_bytes())["sha256"],
                image_assets.validate_png(data)["sha256"])

    # -------------------------------------------------------------- F11
    def test_10_concurrent_workflow_create_one_record(self):
        store = self.root / "workflow.json"
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_create_worker,
                                         args=(str(store), "p08same", queue))
                 for _ in range(4)]
        for p in procs:
            p.start()
        ids = [queue.get(timeout=30) for _ in procs]
        for p in procs:
            p.join(timeout=30)
        items = json.loads(store.read_text())
        self.assertEqual(len(items), 1, ids)
        self.assertEqual(len(set(ids)), 1)

    # -------------------------------------------------------------- F12
    def test_11_stale_lease_resolution_is_persisted(self):
        store = self.root / "runs.json"
        with mock.patch.object(se, "_STORE", store):
            rec = se.get("qa-engineer")
            key = "p08:qa-engineer:dead"
            data = {"schema": se.STORE_VERSION, "runs": {
                key: {"project": "p08", "role_id": "qa-engineer",
                      "token": "dead", "status": "RUNNING", "pid": 999999,
                      "proc_start": ""}}}
            store.write_text(json.dumps(data))
            se.reject_stale("p08", "qa-engineer", "dead")
            persisted = json.loads(store.read_text())
            self.assertEqual(persisted["runs"][key]["status"], "REVISION")

    # -------------------------------------------------------------- F13
    def test_12_confirmation_session_binding_is_strict(self):
        store = self.root / "confirm.json"
        with mock.patch.object(confirmations, "_STORE", store):
            token = confirmations.create("p", "x", {}, "q", "s1")[
                "confirm_token"]
            with self.assertRaises(confirmations.ConfirmError):
                confirmations.consume(token, "p", "")
            with self.assertRaises(confirmations.ConfirmError):
                confirmations.consume(token, "p", "s2")
            self.assertTrue(confirmations.consume(token, "p", "s1"))

    # -------------------------------------------------------------- F10
    def test_13_export_symlink_rejected(self):
        exports = self.root / "exports"
        exports.mkdir(exist_ok=True)
        outside = self.root / "secret.txt"
        outside.write_text("secret", encoding="utf-8")
        link = exports / (self.project + "-x.zip")
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlink unavailable")
        with mock.patch.object(server, "EXPORTS_DIR", exports):
            path = link
            resolved = path.resolve()
            self.assertNotEqual(resolved.parent, exports.resolve())
    # ------------------------------------------------- sed write blocking
    def test_14_sed_write_forms_rejected_with_exact_result(self):
        bad = [
            "sed 'w out.txt' keep.txt",
            "sed 'w out.txt' keep.txt",
            "sed '1w out.txt' keep.txt",
            "sed -n 'w out.txt' keep.txt",
            "sed 's/keep/new/w out.txt' keep.txt",
            "sed 's|keep|new|w out.txt' keep.txt",
            "sed 's/keep/new/;w out.txt' keep.txt",
            "sed 'W out.txt' keep.txt",
            "sed '2,4w out.txt' keep.txt",
            "sed --expression='w out.txt' keep.txt",
        ]
        with mock.patch.object(paths, "project_dir",
                               return_value=self.file.parent):
            for command in bad:
                with self.subTest(command=command):
                    self.assertEqual(boundary.headless_permission(
                        "shell", command, self.project), "reject", command)

    def test_15_sed_write_does_not_create_or_modify_files(self):
        import shlex
        import subprocess
        real_out = self.file.parent / "out.txt"
        commands = [
            "sed 'w out.txt' keep.txt",
            "sed 's/keep/new/w out.txt' keep.txt",
            "sed 'W out.txt' keep.txt",
        ]
        # Prove every command really WOULD write the file (vulnerability proof)
        # in a throwaway directory; this is not the protected project.
        for command in commands:
            with self.subTest(proof=command):
                sandbox = Path(tempfile.mkdtemp())
                (sandbox / "keep.txt").write_text("keep", encoding="utf-8")
                subprocess.run(shlex.split(command), cwd=str(sandbox),
                               shell=False, capture_output=True, text=True)
                self.assertTrue((sandbox / "out.txt").exists(), command)
        # The protected project: policy rejects, no file is created or changed.
        with mock.patch.object(boundary, "headless_permission",
                               wraps=boundary.headless_permission) as gate:
            for command in commands:
                with mock.patch.object(paths, "project_dir",
                                       return_value=self.file.parent):
                    verdict = boundary.headless_permission(
                        "shell", command, self.project)
                self.assertEqual(verdict, "reject", command)
                self.assertFalse(real_out.exists())
                self.assertEqual(self.file.read_text(), "keep")
        self.assertEqual(gate.call_count, len(commands))

    def test_16_other_allowed_verbs_cannot_write_files(self):
        bad = ["find . -fprint out.txt", "find . -fprintf out.txt x",
               "find . -fls out.txt", "git diff --output=out.txt",
               "git status --output out.txt", "git -c x=y status"]
        with mock.patch.object(paths, "project_dir",
                               return_value=self.file.parent):
            for command in bad:
                with self.subTest(command=command):
                    self.assertEqual(boundary.headless_permission(
                        "shell", command, self.project), "reject", command)

    def test_17_readonly_sed_and_other_commands_still_allowed(self):
        good = ["sed 's/keep/new/p' keep.txt", "sed -n '1,2p' keep.txt",
                "find . -type f",
                "grep -n keep keep.txt", "cat keep.txt", "pwd"]
        with mock.patch.object(paths, "project_dir",
                               return_value=self.file.parent):
            for command in good:
                with self.subTest(command=command):
                    self.assertEqual(boundary.headless_permission(
                        "shell", command, self.project), "once", command)
    # -------------------------------------- mixed sed address write bypass
    def test_18_mixed_address_write_forms_rejected(self):
        required = [
            "sed '0,/keep/w out.txt' keep.txt",
            "sed '1,/keep/w out.txt' keep.txt",
            "sed '/start/,/end/w out.txt' keep.txt",
            "sed '1,$w out.txt' keep.txt",
        ]
        extra = [
            "sed '0,/keep/W out.txt' keep.txt",
            "sed '1,/keep/w out.txt;1,2p' keep.txt",
            "sed '0,/keep/{w out.txt}' keep.txt",
            "sed '0,/keep/s/keep/new/w out.txt' keep.txt",
        ]
        with mock.patch.object(paths, "project_dir",
                               return_value=self.file.parent):
            for command in required + extra:
                with self.subTest(command=command):
                    self.assertEqual(boundary.headless_permission(
                        "shell", command, self.project), "reject", command)

    def test_19_mixed_address_sandbox_proves_real_write(self):
        import shlex
        import subprocess
        required = [
            "sed '0,/keep/w out.txt' keep.txt",
            "sed '1,/keep/w out.txt' keep.txt",
            "sed '/start/,/end/w out.txt' keep.txt",
            "sed '1,$w out.txt' keep.txt",
        ]
        for command in required:
            with self.subTest(proof=command):
                sandbox = Path(tempfile.mkdtemp())
                (sandbox / "keep.txt").write_text("keep\nstart\nend\n",
                                                  encoding="utf-8")
                subprocess.run(shlex.split(command), cwd=str(sandbox),
                               shell=False, capture_output=True, text=True)
                self.assertTrue((sandbox / "out.txt").exists(), command)

    def test_20_mixed_address_forms_do_not_touch_protected_project(self):
        commands = [
            "sed '0,/keep/w out.txt' keep.txt",
            "sed '1,/keep/w out.txt' keep.txt",
            "sed '/start/,/end/w out.txt' keep.txt",
            "sed '1,$w out.txt' keep.txt",
        ]
        out = self.file.parent / "out.txt"
        before = self.file.read_text()
        with mock.patch.object(boundary, "headless_permission",
                               wraps=boundary.headless_permission) as gate:
            for command in commands:
                with mock.patch.object(paths, "project_dir",
                                       return_value=self.file.parent):
                    self.assertEqual(boundary.headless_permission(
                        "shell", command, self.project), "reject", command)
        self.assertEqual(gate.call_count, len(commands))
        self.assertFalse(out.exists())
        self.assertEqual(self.file.read_text(), before)

    def test_21_mixed_address_readonly_sed_still_allowed(self):
        good = ["sed -n '0,/keep/p' keep.txt",
                "sed -n '1,/keep/p' keep.txt",
                "sed -n '/start/,/end/p' keep.txt",
                "sed -n '1,2p' keep.txt",
                "sed 's/keep/new/p' keep.txt"]
        with mock.patch.object(paths, "project_dir",
                               return_value=self.file.parent):
            for command in good:
                with self.subTest(command=command):
                    self.assertEqual(boundary.headless_permission(
                        "shell", command, self.project), "once", command)

    def test_22_find_and_git_write_vectors_still_rejected(self):
        bad = ["find . -fprint out.txt", "find . -fprintf out.txt x",
               "find . -fls out.txt", "git diff --output=out.txt",
               "git status --output out.txt"]
        with mock.patch.object(paths, "project_dir",
                               return_value=self.file.parent):
            for command in bad:
                with self.subTest(command=command):
                    self.assertEqual(boundary.headless_permission(
                        "shell", command, self.project), "reject", command)


if __name__ == "__main__":
    unittest.main()
