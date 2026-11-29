"""Phase 10 acceptance gate — plan binding, HTTP-boundary and evidence tampering."""
from __future__ import annotations

import json
import os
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

PROJECT = "p10-accept"


class AcceptanceTest(unittest.TestCase):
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
            "name": PROJECT, "type": "webapp", "version": "1.0.0"}),
            encoding="utf-8")
        (d / "spec" / "product.md").write_text("# real product\n",
                                                encoding="utf-8")
        (d / "quality" / "release-evidence.json").write_text(
            "placeholder\n", encoding="utf-8")

    def _approved(self):
        rec = ri.build_plan(ri.intake("ساخت سیستم پرداخت آنلاین وب",
                                      project=PROJECT)["request_id"])
        token = ri.approval_proposal(rec["request_id"],
                                     self.session)["confirm_token"]
        return ri.approve(rec["request_id"], token,
                          panelauth.PANEL_PRINCIPAL, project=PROJECT,
                          session_id=self.session)

    def _authorized(self):
        rec = self._approved()
        goal = str((ri.get(rec["request_id"]) or {}).get("goal") or "")
        token = ri.propose_execution(rec["request_id"], panelauth.PANEL_PRINCIPAL,
            "execute-bounded-plan", PROJECT, goal,
            list(rec["plan"]["steps"]), self.session)["confirm_token"]
        ri.confirm_execution(rec["request_id"], token,
            panelauth.PANEL_PRINCIPAL, "execute-bounded-plan", PROJECT,
            goal, list(rec["plan"]["steps"]), self.session)
        return ri.get(rec["request_id"])

    def _workflow(self, rid, plan_hash=""):
        return wf.create(PROJECT, "webapp", "", request_id=rid,
            plan_hash=plan_hash or str((ri.get(rid) or {}).get("plan", {})
                                       .get("hash") or ""),
            dag=[{"id": "s01", "role": "developer", "title": "produce",
                  "kind": "code", "deps": [], "tool": "text"}])

    def _executor(self):
        def run(project, stage, goal):
            p = config.PROJECTS_DIR / project / "spec" / "product.md"
            p.write_text("# executed product\n", encoding="utf-8")
            return {"status": "PASS", "artifacts": [
                {"path": "spec/product.md",
                 "sha256": wf.sha256_file("spec/product.md", project)}]}
        return run

    # ------------------------------------------------ R1 exact plan binding
    def test_plan_mutation_after_authorization_rejected(self):
        rec = self._authorized()
        wfrec = self._workflow(rec["request_id"])
        store = json.loads((self.root / "requests.json").read_text())
        store["items"][rec["request_id"]]["plan"]["steps"].append(
            {"id": "injected"})
        (self.root / "requests.json").write_text(json.dumps(store),
                                                 encoding="utf-8")
        result = wf.run_stage(PROJECT, "s01", "tok", self._executor(), "",
                              rec["request_id"], self.session)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any(token in result["error"] for token in (
            "plan-hash-mismatch", "execution-steps-mismatch",
            "plan-content-tampered")))
        self.assertEqual(ri.get(rec["request_id"])["execution"]["state"],
                         "AUTHORIZED")   # never consumed

    def test_workflow_metadata_tampering_rejected(self):
        rec = self._authorized()
        wfrec = self._workflow(rec["request_id"])
        store = json.loads((self.root / "workflow.json").read_text())
        key = next(iter(store))
        row = store[key]
        row["project"] = "other-project"
        (self.root / "workflow.json").write_text(json.dumps(store),
                                                 encoding="utf-8")
        direct = wf._verify_plan_binding(PROJECT, key, "", rec["request_id"],
                                         self.session)
        self.assertFalse(direct["ok"])
        self.assertEqual(direct["reason"], "workflow-project-mismatch")

    def test_project_and_request_mismatch_rejected(self):
        rec = self._authorized()
        self._workflow(rec["request_id"])
        other = wf.run_stage("other-project", "s01", "tok",
            self._executor(), "", rec["request_id"], self.session)
        self.assertIn("mismatch", str(other).lower() +
                      str(wf._verify_plan_binding("other-project", "wf-x", "",
                          rec["request_id"], self.session)).lower())
        self.assertEqual(wf._verify_plan_binding(PROJECT, "wf-missing", "",
            rec["request_id"], self.session)["reason"],
            "workflow-project-mismatch")

    def test_replay_after_successful_execution_rejected(self):
        rec = self._authorized()
        self._workflow(rec["request_id"])
        wf.run_stage(PROJECT, "s01", "tok", self._executor(), "",
                     rec["request_id"], self.session)
        (self.root / "workflow.json").write_text(json.dumps({"items": {}}),
                                                 encoding="utf-8")
        self._workflow(rec["request_id"])
        replay = wf.run_stage(PROJECT, "s01", "tok2", self._executor(), "",
                              rec["request_id"], self.session)
        self.assertEqual(replay["status"], "BLOCKED")
        self.assertIn("execution-authorization", replay["error"])

    # ------------------------------------------- R3 evidence tampering
    def _real_evidence(self):
        qg.evaluate(PROJECT, "", do_build=False)
        qg.record_artifact_digest(PROJECT, "spec/product.md")
        return qg.canonical_release_evidence(
            PROJECT, "spec/product.md")

    def test_evidence_tampering_rejected(self):
        self._real_evidence()
        base = config.PROJECTS_DIR / PROJECT / "quality"
        cases = (
            (base / "quality-report.json", lambda d: d.__setitem__(
                "decision", "RELEASE"), "canonical-quality-decision-mismatch"),
            (base / "release-evidence.json", lambda d: d.__setitem__(
                "project", "other-project"), "canonical-quality-evidence-project"),
            (base / "quality-report.json", lambda d: (d.get("coverage") or {})
                .get("tool_calls", {}).pop("tests", None),
             "canonical-quality-evidence-receipts"),
            (base / "release-evidence.json", lambda d: d.__setitem__(
                "source_digests", {"spec/product.md": {"size": 1,
                                                       "sha256": "bad"}}),
             "canonical-quality-source-digest"),
        )
        for path, mutate, expected in cases:
            with self.subTest(path=path.name, expected=expected):
                original = path.read_bytes()
                data = json.loads(original)
                mutate(data)
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError) as ctx:
                    qg.canonical_release_evidence(PROJECT, "spec/product.md")
                self.assertIn(expected, str(ctx.exception))
                path.write_bytes(original)

    def test_artifact_and_missing_evidence_rejected(self):
        self._real_evidence()
        art = config.PROJECTS_DIR / PROJECT / "spec" / "product.md"
        original = art.read_bytes()
        art.write_text("# tampered artifact\n", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, "spec/product.md")
        self.assertIn("canonical-quality-artifact-mismatch", str(ctx.exception))
        art.write_bytes(original)
        report = config.PROJECTS_DIR / PROJECT / "quality" / "quality-report.json"
        report.unlink()
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT)
        self.assertIn("canonical-quality-evidence-missing", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
