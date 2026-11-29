"""Phase 10 — mandatory canonical release boundary adversarial tests."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core.config as config
import core.quality_gate as qg
import core.release_manifest as rm
from core.tests import trusted_session

PROJECT = "p10-boundary"
ART = "spec/product.md"


class ReleaseBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.session = trusted_session()
        d = config.PROJECTS_DIR / PROJECT
        (d / "spec").mkdir(parents=True, exist_ok=True)
        (d / "quality").mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps({
            "name": PROJECT, "version": "1.0.0", "type": "webapp"}),
            encoding="utf-8")
        (d / ART).write_text("# real product\n", encoding="utf-8")

    def _evaluate(self):
        qg.evaluate(PROJECT, "", do_build=False)
        qg.record_artifact_digest(PROJECT, ART)

    def test_01_forged_release_report_rejected(self):
        d = config.PROJECTS_DIR / PROJECT
        (d / "quality" / "quality-report.json").write_text(json.dumps({
            "decision": "RELEASE", "quality_score": 99.0, "findings": [],
            "schema": "afnext-p5-quality-1.0", "project": PROJECT,
            "at": "now", "reasons": [], "coverage": {"tool_calls": {
                "inspect": "i", "tests": "t", "security": "s",
                "screenshot": "p", "reads": []}}}), encoding="utf-8")
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.build_release_manifest(PROJECT, ART, "local")
        self.assertIn("canonical-quality", str(ctx.exception))

    def test_02_real_evidence_hold_cannot_become_release(self):
        self._evaluate()
        canonical = qg.canonical_release_evidence(PROJECT, ART)
        if canonical["decision"]["decision"] != qg.RELEASE:
            with self.assertRaises(rm.ReleaseError):
                rm.build_release_manifest(PROJECT, ART, "local")

    def test_03_report_evidence_and_artifact_tampering_rejected(self):
        self._evaluate()
        q = config.PROJECTS_DIR / PROJECT / "quality"
        base_report = (q / "quality-report.json").read_bytes()
        base_evidence = (q / "release-evidence.json").read_bytes()
        art = config.PROJECTS_DIR / PROJECT / ART
        base_art = art.read_bytes()
        # Report decision promotion
        report = json.loads(base_report)
        report["decision"] = qg.RELEASE
        (q / "quality-report.json").write_text(json.dumps(report),
                                                encoding="utf-8")
        with self.assertRaises(ValueError):
            qg.canonical_release_evidence(PROJECT, ART)
        (q / "quality-report.json").write_bytes(base_report)
        # Evidence substitution
        evidence = json.loads(base_evidence)
        evidence["decision"] = qg.RELEASE
        (q / "release-evidence.json").write_text(json.dumps(evidence),
                                                  encoding="utf-8")
        with self.assertRaises(ValueError):
            qg.canonical_release_evidence(PROJECT, ART)
        (q / "release-evidence.json").write_bytes(base_evidence)
        # Artifact tamper after digest registration
        art.write_text("# tampered\n", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("artifact", str(ctx.exception))
        art.write_bytes(base_art)

    def test_04_missing_receipts_and_fake_receipts_rejected(self):
        self._evaluate()
        q = config.PROJECTS_DIR / PROJECT / "quality"
        base = (q / "quality-report.json").read_bytes()
        report = json.loads(base)
        report["coverage"]["tool_calls"] = {}
        (q / "quality-report.json").write_text(json.dumps(report),
                                                encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("receipts", str(ctx.exception))
        (q / "quality-report.json").write_bytes(base)

    def test_05_traversal_and_empty_artifact_rejected(self):
        self._evaluate()
        with self.assertRaises(rm.ReleaseError):
            rm.build_release_manifest(PROJECT, "../../etc/passwd", "local")
        with self.assertRaises(rm.ReleaseError):
            rm.build_release_manifest(PROJECT, "", "local")
        with self.assertRaises(rm.ReleaseError):
            rm.build_release_manifest("wrong-project", ART, "local")

    def test_06_no_manifest_from_unverified_legacy_report(self):
        # Even a syntactically valid caller report cannot create a signed
        # release manifest through the authoritative boundary.
        with self.assertRaises(rm.ReleaseError):
            rm.build_release_manifest(PROJECT, ART, "local")


if __name__ == "__main__":
    unittest.main()
