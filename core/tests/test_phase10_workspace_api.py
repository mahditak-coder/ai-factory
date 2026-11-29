"""Phase 10 — Workspace API contract, canonical E2E glue, restart persistence."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core.config as config
import core.confirmations as confirmations
import core.critique as critique
import core.panelauth as panelauth
import core.request_intelligence as ri
import core.workflow as workflow
from core.tests import trusted_session


class WorkspaceApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.session = trusted_session()
        self.project = "p10-api"
        (config.PROJECTS_DIR / self.project / "spec").mkdir(parents=True,
                                                            exist_ok=True)
        (config.PROJECTS_DIR / self.project / "quality").mkdir(parents=True,
                                                               exist_ok=True)
        (config.PROJECTS_DIR / self.project / "meta.json").write_text(
            json.dumps({"name": self.project, "version": "1.0.0"}),
            encoding="utf-8")
        (config.PROJECTS_DIR / self.project / "spec" / "app.md").write_text(
            "# sample\n", encoding="utf-8")
        self.patches = [
            mock.patch.object(ri, "_STORE", self.root / "requests.json"),
            mock.patch.object(confirmations, "_STORE", self.root / "confirm.json"),
            mock.patch.object(workflow, "_STORE", self.root / "workflow.json"),
            mock.patch.object(critique, "_LEDGER", self.root / "critique.json"),
        ]
        (self.root / "requests.json").write_text(json.dumps({
            "schema": ri.STORE_VERSION, "items": {}}), encoding="utf-8")
        (self.root / "confirm.json").write_text(json.dumps({"items": {}}),
                                                encoding="utf-8")
        (self.root / "workflow.json").write_text(json.dumps({"items": {}}),
                                                 encoding="utf-8")
        (self.root / "critique.json").write_text(json.dumps({"entries": []}),
                                                 encoding="utf-8")
        for patcher in self.patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        self.tmp.cleanup()

    def _approved_request(self):
        rec = ri.build_plan(ri.intake(
            "ساخت سیستم پرداخت آنلاین وب", project=self.project)["request_id"])
        proposal = ri.approval_proposal(rec["request_id"], self.session)
        approved = ri.approve(rec["request_id"],
                              proposal["confirm_token"], panelauth.PANEL_PRINCIPAL,
                              project=self.project, session_id=self.session)
        return approved

    def test_01_new_workspace_routes_registered(self):
        from core import server
        get_src = "".join(l for l in self._source(server.Handler.do_GET))
        post_src = "".join(l for l in self._source(server.Handler.do_POST))
        self.assertIn("/api/requests/execution/can", get_src)
        for route in ("/api/requests/execution/proposal",
                      "/api/requests/execution/confirm",
                      "/api/workflow/critique/confirmation"):
            self.assertIn(route, post_src)

    @staticmethod
    def _source(fn):
        import inspect
        return inspect.getsource(fn).splitlines()

    def test_02_execution_authorization_via_canonical_api(self):
        rec = self._approved_request()
        rid = rec["request_id"]
        plan = rec["plan"]
        proposed = ri.propose_execution(
            rid, panelauth.PANEL_PRINCIPAL, "execute-bounded-plan",
            self.project, rec.get("goal", ""), list(plan["steps"]),
            self.session)
        self.assertTrue(proposed["confirm_token"])
        auth = ri.confirm_execution(
            rid, proposed["confirm_token"], panelauth.PANEL_PRINCIPAL,
            "execute-bounded-plan", self.project, rec.get("goal", ""),
            list(plan["steps"]), self.session)
        self.assertEqual(auth.get("state"), "AUTHORIZED")
        self.assertTrue(auth.get("actor_trusted"))
        decision = ri.can_execute(
            rid, self.project, rec.get("goal", ""), plan,
            "execute-bounded-plan", panelauth.PANEL_PRINCIPAL, self.session)
        self.assertTrue(decision.get("allowed"), decision)

    def test_03_workflow_binds_canonical_request_and_plan(self):
        rec = self._approved_request()
        wf = workflow.create(self.project, "webpage", "goal",
                             request_id=rec["request_id"],
                             plan_hash=rec["plan"]["hash"])
        self.assertEqual(wf["request_id"], rec["request_id"])
        self.assertEqual(wf["plan_hash"], rec["plan"]["hash"])
        self.assertEqual(workflow.by_project(self.project)["id"], wf["id"])

    def test_04_critique_confirmation_fail_closed(self):
        with self.assertRaises(critique.CritiqueError):
            critique.propose_decision_confirmation(
                self.project, "stage-1", "missing-review", "")
        with self.assertRaises(critique.CritiqueError):
            critique.propose_decision_confirmation(
                self.project, "stage-1", "missing-review", self.session)

    def test_05_restart_persistence_across_processes(self):
        rec = self._approved_request()
        wf = workflow.create(self.project, "webpage", "goal",
                             request_id=rec["request_id"],
                             plan_hash=rec["plan"]["hash"])
        script = self.root / "restart_reader.py"
        script.write_text('''import json, os, sys
from pathlib import Path
import core.config as config
from core import request_intelligence as ri, workflow as wf
root = Path(os.environ["AF_P10_ROOT"])
ri._STORE = root / "requests.json"
wf._STORE = root / "workflow.json"
rid = os.environ["AF_P10_RID"]
project = os.environ["AF_P10_PROJECT"]
rec = ri.get(rid)
assert rec and rec["status"] == "APPROVED", rec and rec.get("status")
w = wf.by_project(project)
assert w and w["request_id"] == rid, w
print("RESTART_OK")
''', encoding="utf-8")
        env = dict(os.environ, AF_P10_ROOT=str(self.root),
                   AF_P10_RID=rec["request_id"],
                   AF_P10_PROJECT=self.project,
                   PYTHONPATH=str(Path(__file__).resolve().parents[2]))
        proc = subprocess.run([sys.executable, str(script)], env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr[:2000])
        self.assertIn("RESTART_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
