"""Phase 10 final remediation — real execution boundary, quality, API harness."""
from __future__ import annotations

import json
import multiprocessing
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core.config as config
import core.confirmations as cf
import core.critique as critique
import core.panelauth as panelauth
import core.quality_gate as qg
import core.request_intelligence as ri
import core.workflow as wf
from core.tests import trusted_session

PROJECT = "p10-final"


def _consume_worker(queue, payload):
    try:
        import core.panelauth as pauth
        import core.request_intelligence as rmod
        rmod._STORE = Path(payload["store"])
        tok = payload["session"]
        pauth._sessions[tok] = {"exp": 9e18, "csrf": "c", "created": 0}
        result = rmod.consume_execution(
            payload["rid"], project=payload["project"], goal=payload["goal"],
            plan=json.loads(payload["plan"]), session_id=tok)
        queue.put("ok" if result.get("allowed") else result.get("reason"))
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:120])

class Harness:
    """Real server handler methods with deterministic authenticated requests."""

    def __init__(self, body, session=""):
        self.body, self.session = body, session
        self.responses = []

    def _read_json(self):
        return self.body

    def _error(self, code, message):
        self.responses.append((code, message))

    def _json(self, payload):
        self.responses.append((200, payload))

    def _cookie(self, name):
        return self.session

    def last(self):
        return self.responses[-1][1] if self.responses else {}

    def _workflow_result(self, result):
        self._json({"ok": result.get("status") == "PASS", "result": result})

    def _ri_error(self, exc):
        self._error(409, getattr(exc, "message", str(exc)))


class FinalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.session = trusted_session()
        patches = [
            mock.patch.object(ri, "_STORE", self.root / "requests.json"),
            mock.patch.object(cf, "_STORE", self.root / "confirm.json"),
            mock.patch.object(wf, "_STORE", self.root / "workflow.json"),
            mock.patch.object(critique, "_LEDGER", self.root / "critique.json"),
            mock.patch.object(critique, "_FLAGS", self.root / "flags.json"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        (self.root / "requests.json").write_text(json.dumps({
            "schema": ri.STORE_VERSION, "items": {}}), encoding="utf-8")
        (self.root / "confirm.json").write_text(json.dumps({"items": {}}),
                                                encoding="utf-8")
        (self.root / "workflow.json").write_text(json.dumps({"items": {}}),
                                                 encoding="utf-8")
        (self.root / "critique.json").write_text(json.dumps({
            "schema": critique.SCHEMA, "entries": []}), encoding="utf-8")
        d = config.PROJECTS_DIR / PROJECT
        (d / "spec").mkdir(parents=True, exist_ok=True)
        (d / "quality").mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps({
            "name": PROJECT, "version": "1.0.0", "type": "webapp"}),
            encoding="utf-8")

    def _executor(self):
        def run(project, stage, goal):
            p = config.PROJECTS_DIR / project / "spec" / "product.md"
            p.write_text("# real product\n", encoding="utf-8")
            return {"status": "PASS", "artifacts": [
                {"path": "spec/product.md",
                 "sha256": wf.sha256_file("spec/product.md", project)}]}
        return run

    def _approved(self):
        rec = ri.build_plan(ri.intake("ساخت سیستم پرداخت آنلاین وب",
                                      project=PROJECT)["request_id"])
        proposal = ri.approval_proposal(rec["request_id"], self.session)
        return ri.approve(rec["request_id"], proposal["confirm_token"],
                          panelauth.PANEL_PRINCIPAL, project=PROJECT,
                          session_id=self.session)

    def _authorized(self):
        rec = self._approved()
        stored = ri.get(rec["request_id"])
        goal = str(stored.get("goal") or "")
        prop = ri.propose_execution(rec["request_id"], panelauth.PANEL_PRINCIPAL,
            "execute-bounded-plan", PROJECT, goal,
            list(stored["plan"]["steps"]), self.session)
        ri.confirm_execution(rec["request_id"], prop["confirm_token"],
            panelauth.PANEL_PRINCIPAL, "execute-bounded-plan", PROJECT,
            goal, list(stored["plan"]["steps"]), self.session)
        return stored

    def _workflow(self, rid=""):
        goal = str((ri.get(rid) or {}).get("goal") or "") if rid else ""
        plan_hash = str(((ri.get(rid) or {}).get("plan") or {}).get("hash")
                        or "") if rid else ""
        return wf.create(PROJECT, "webapp", goal, request_id=rid,
                         plan_hash=plan_hash,
                         dag=[{"id": "s01", "role": "developer",
                               "title": "produce", "kind": "code",
                               "deps": [], "tool": "text"}])

    # ------------------------------------------------- R1 execution boundary
    def test_r1_boundary_consumes_capability_and_rejects_replay(self):
        rec = self._authorized()
        self._workflow(rec["request_id"])
        first = wf.run_stage(PROJECT, "s01", "tok-1", self._executor(),
                             str(ri.get(rec["request_id"]).get("goal") or ""),
                             rec["request_id"], self.session)
        wfr = wf.by_project(PROJECT)
        self.assertEqual(wfr["status"], wf.AWAIT_REVIEW,
                         "first=%s stage=%s" % (first, wfr["stages"][0]))
        self.assertEqual(ri.get(rec["request_id"])["execution"]["state"],
                         "CONSUMED")
        # Replay with a fresh workflow cannot re-use the consumed capability.
        wf._STORE.write_text(json.dumps({"items": {}}), encoding="utf-8")
        self._workflow(rec["request_id"])
        blocked = wf.run_stage(PROJECT, "s01", "tok-2", self._executor(),
                               rec.get("goal", ""), rec["request_id"],
                               self.session)
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertIn("execution-authorization", blocked["error"])
        self.assertEqual(ri.get(rec["request_id"])["execution"]["state"],
                         "CONSUMED")

    def test_r1_missing_and_mismatched_authorization(self):
        rec = self._approved()                  # no execution capability
        self._workflow(rec["request_id"])
        self.assertEqual(wf.run_stage(PROJECT, "s01", "tok", self._executor(),
            rec.get("goal", ""), rec["request_id"], self.session)["status"],
            "BLOCKED")
        # Wrong project / changed plan / wrong session fail at consume.
        self.assertEqual(ri.consume_execution(rec["request_id"],
            project="other-project", goal=rec.get("goal", ""),
            plan=rec["plan"], session_id=self.session)["allowed"], False)
        tampered = dict(rec["plan"])
        tampered["steps"] = list(tampered.get("steps", [])) + [{"id": "x"}]
        self.assertEqual(ri.consume_execution(rec["request_id"], project=PROJECT,
            goal=rec.get("goal", ""), plan=tampered,
            session_id=self.session)["allowed"], False)

    def test_r1_concurrent_consumption_one_winner(self):
        rec = self._authorized()
        queue = multiprocessing.Queue()

        payload = {"store": str(self.root / "requests.json"),
                   "rid": rec["request_id"], "project": PROJECT,
                   "goal": str(ri.get(rec["request_id"]).get("goal") or ""),
                   "plan": json.dumps(rec["plan"]), "session": self.session}
        procs = [multiprocessing.Process(target=_consume_worker,
                 args=(queue, payload)) for _ in range(4)]
        for p in procs:
            p.start()
        out = [queue.get(timeout=60) for _ in procs]
        for p in procs:
            p.join(timeout=60)
        self.assertEqual(out.count("ok"), 1, out)

    def test_r1_unbound_workflow_keeps_existing_gate(self):
        self._workflow("")                    # legacy, no RI binding
        result = wf.run_stage(PROJECT, "s01", "tok", self._executor(), "goal")
        self.assertEqual(result["status"], "PASS", result)

    # --------------------------------------------- R2 fabricated quality
    def test_r2_fabricated_release_report_rejected(self):
        from core import quality_gate as qg
        report = {"decision": qg.RELEASE, "reasons": ["forged"],
                  "findings": [], "quality_score": 90.0,
                  "coverage": {"tool_calls": {}}}
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT)
        self.assertIn("canonical-quality-evidence", str(ctx.exception))
        # Writing that dict as evidence files is still rejected.
        (config.PROJECTS_DIR / PROJECT / "quality" / "quality-report.json"
         ).write_text(json.dumps(report), encoding="utf-8")
        (config.PROJECTS_DIR / PROJECT / "quality" / "release-evidence.json"
         ).write_text(json.dumps({"decision": qg.RELEASE, "project": PROJECT}),
                      encoding="utf-8")
        with self.assertRaises(ValueError):
            qg.canonical_release_evidence(PROJECT)

    # ------------------------------------------------------- R4 API harness
    def test_r4_api_approval_proposal_confirm_have_no_bypass(self):
        from core import server
        h = Harness({"text": "ساخت سیستم پرداخت آنلاین وب",
                     "project": PROJECT}, self.session)
        server.Handler._api_requests_intake(h)
        rid = h.last()["request"]["request_id"]
        h = Harness({"request_id": rid}, self.session)
        server.Handler._api_requests_plan(h)
        h = Harness({"request_id": rid}, self.session)
        server.Handler._api_requests_approval_token(h)
        token = h.last()["approval"]["confirm_token"]
        h = Harness({"request_id": rid, "token": token,
                     "project": PROJECT, "actor": panelauth.PANEL_PRINCIPAL,
                     "session_id": self.session}, self.session)
        server.Handler._api_requests_approve(h)
        self.assertEqual(h.last()["request"]["status"], "APPROVED")
        # forged token cannot approve a second request
        bad = Harness({"request_id": rid, "token": "forged",
                       "project": PROJECT, "actor": panelauth.PANEL_PRINCIPAL,
                       "session_id": self.session}, self.session)
        try:
            server.Handler._api_requests_approve(bad)
            self.assertTrue(bad.responses and bad.responses[-1][0] != 200,
                            bad.responses)
        except ri.RequestError:
            pass   # canonical gate rejected the forged/replayed approval

    def test_r4_api_workflow_run_consumes_at_boundary(self):
        from core import server
        rec = self._authorized()
        self._workflow(rec["request_id"])
        h = Harness({"project": PROJECT, "stage": "s01",
                     "request_id": rec["request_id"],
                     "goal": str(ri.get(rec["request_id"]).get("goal") or "")},
                    self.session)
        with mock.patch.object(wf, "run_stage", wraps=wf.run_stage) as wrapped:
            server.Handler._api_workflow_run(h)
            self.assertTrue(wrapped.called)
        self.assertEqual(ri.get(rec["request_id"])["execution"]["state"],
                         "CONSUMED")


if __name__ == "__main__":
    unittest.main()
