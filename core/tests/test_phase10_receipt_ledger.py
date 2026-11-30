"""Phase 10 — receipt authenticity + ledger final quality revalidation."""
from __future__ import annotations

import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import core.config as config
import core.confirmations as cf
import core.panelauth as panelauth
import core.quality_gate as qg
import core.release_governance as gov
import core.release_manifest as rm
import core.tool_events as te
from core.tests import install_quality_fixture, trusted_session

PROJECT = "p10-receipt"
ART = "spec/product.md"


def _record_worker(root, queue, stage, barrier_dir, projects_root,
                   gov_store, confirm_store, bound_session):
    import core.config as c
    import core.release_manifest as manifest
    from core.tests.test_phase09_release_governance import _wait_barrier
    c.PROJECT_ROOT = Path(root)
    c.PROJECTS_DIR = Path(projects_root)
    manifest._STORE = Path(root) / "data" / "release_ledger.json"
    gov._STORE = Path(gov_store)
    cf._STORE = Path(confirm_store)
    os.environ[rm.PUBLIC_KEY_ENV] = str(Path(root) / "pub.pem")
    token = bound_session
    panelauth._sessions[token] = {"exp": 9e18, "csrf": "c", "created": 0}
    m = json.loads((Path(root) / "manifest.json").read_text())
    def hook():
        queue.put("seam:" + stage)
        _wait_barrier(Path(barrier_dir))
    manifest._HOOKS[stage] = hook
    try:
        manifest.record_release(m, decision="RELEASE", session_id=token)
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:140])


class ReceiptLedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.session = trusted_session()
        rm._STORE = self.root / "data" / "release_ledger.json"
        gov._STORE = self.root / "data" / "release_governance.json"
        cf._STORE = self.root / "data" / "confirm.json"
        os.environ[rm.PUBLIC_KEY_ENV] = str(self.pub) if hasattr(self, "pub") else ""
        (config.PROJECTS_DIR / PROJECT / "spec").mkdir(parents=True,
                                                       exist_ok=True)
        (config.PROJECTS_DIR / PROJECT / "quality").mkdir(parents=True,
                                                          exist_ok=True)
        (config.PROJECTS_DIR / PROJECT / "meta.json").write_text(json.dumps({
            "name": PROJECT, "version": "1.0.0", "type": "webapp"}),
            encoding="utf-8")
        (config.PROJECTS_DIR / PROJECT / ART).write_text("# real\n",
                                                         encoding="utf-8")
        self.key = self.root / "key.pem"
        self.pub = self.root / "pub.pem"
        for args in (["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                      "rsa_keygen_bits:2048", "-out", str(self.key)],
                     ["openssl", "pkey", "-in", str(self.key), "-pubout",
                      "-out", str(self.pub)]):
            subprocess.run(args, check=True, capture_output=True)
        os.environ[rm.PUBLIC_KEY_ENV] = str(self.pub)
        self.env = dict(os.environ, AF_RELEASE_PUBLIC_KEY=str(self.pub),
                        PYTHONPATH=str(Path(__file__).resolve().parents[2]))

    def _real(self):
        qg.evaluate(PROJECT, "", do_build=False)
        qg.record_artifact_digest(PROJECT, ART)

    def _signed(self):
        install_quality_fixture(PROJECT, ART)
        m = rm.build_release_manifest(PROJECT, ART, "local")
        token = gov.request_release_approval(
            PROJECT, m["release_id"], m["artifact_sha256"], ["local"],
            self.session, version=m["version"], decision="RELEASE",
            channel="local", evidence_sha256=m["evidence"]["sha256"]
        )["confirm_token"]
        rm.bind_approval(m, token)
        gov.consume_release_approval(token, PROJECT, self.session,
            m["release_id"], m["artifact_sha256"],
            expected_evidence_sha256=m["evidence"]["sha256"])
        with mock.patch.dict(os.environ,
                                      {"AF_P09_KEY": str(self.key)}):
            return rm.sign_manifest(m, key_path_env="AF_P09_KEY",
                                    session_id=self.session,
                                    public_key_path=str(self.pub))

    def test_01_forged_receipt_rejected(self):
        install_quality_fixture(PROJECT, ART)
        q = config.PROJECTS_DIR / PROJECT / "quality"
        report = json.loads((q / "quality-report.json").read_text())
        report["coverage"]["tool_calls"]["tests"] = "forged-call-id"
        (q / "quality-report.json").write_text(json.dumps(report),
                                                encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("receipt", str(ctx.exception))

    def test_02_receipt_from_other_project_rejected(self):
        install_quality_fixture(PROJECT, ART)
        with te._receipt_lock():
            store = te._load_receipts()
            for value in store.values():
                value["project"] = "other-project"
            te._save_receipts(store)
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("receipt-binding", str(ctx.exception))

    def test_03_duplicate_and_incomplete_receipts_rejected(self):
        install_quality_fixture(PROJECT, ART)
        q = config.PROJECTS_DIR / PROJECT / "quality"
        report = json.loads((q / "quality-report.json").read_text())
        calls = report["coverage"]["tool_calls"]
        calls["security"] = calls["tests"]           # duplicate
        (q / "quality-report.json").write_text(json.dumps(report),
                                                encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("receipt-duplicate", str(ctx.exception))

    def test_04_empty_source_digests_rejected(self):
        index = config.PROJECTS_DIR / PROJECT / "index.html"
        index.write_text("<html></html>", encoding="utf-8")
        self.addCleanup(lambda: index.unlink(missing_ok=True))
        self._real()
        q = config.PROJECTS_DIR / PROJECT / "quality"
        ev = json.loads((q / "release-evidence.json").read_text())
        ev["source_digests"] = {}
        (q / "release-evidence.json").write_text(json.dumps(ev),
                                                  encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("digests-incomplete", str(ctx.exception))

    def test_05_fixture_cannot_pass_as_production_evidence(self):
        # A bare fixture without durable receipts is rejected by the real path.
        with mock.patch.object(te, "load_receipts", return_value={}):
            install_quality_fixture(PROJECT, ART)
            with self.assertRaises(ValueError):
                qg.canonical_release_evidence(PROJECT, ART)

    def test_06_report_change_between_sign_and_record_rejected(self):
        m = self._signed()
        q = config.PROJECTS_DIR / PROJECT / "quality"
        report = json.loads((q / "quality-report.json").read_text())
        report["decision"] = "HOLD"
        (q / "quality-report.json").write_text(json.dumps(report),
                                                encoding="utf-8")
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.record_release(m, decision="RELEASE", session_id=self.session)
        self.assertIn("canonical", str(ctx.exception))

    def test_07_report_change_at_ledger_seam_rejected(self):
        from core.tests.test_phase09_release_governance import (
            _barrier_dir, _signal_barrier)
        m = self._signed()
        (Path(self.root) / "manifest.json").write_text(json.dumps(m),
                                                       encoding="utf-8")
        q = config.PROJECTS_DIR / PROJECT / "quality"
        report_path = q / "quality-report.json"
        original = report_path.read_bytes()
        barrier = _barrier_dir(self.root, "final-quality-seam")
        queue = multiprocessing.Queue()
        child = multiprocessing.Process(target=_record_worker,
            args=(str(self.root), queue, "release-final-quality", str(barrier),
                  str(config.PROJECTS_DIR), str(gov._STORE),
                  str(cf._STORE), self.session))
        child.start()
        self.assertIn("seam:release-final-quality", queue.get(timeout=60))
        report = json.loads(original)
        report["decision"] = "BLOCK RELEASE"
        report_path.write_text(json.dumps(report), encoding="utf-8")
        _signal_barrier(barrier, lambda: None)
        result = queue.get(timeout=60)
        child.join(timeout=30)
        self.assertFalse(child.is_alive())
        self.assertIn("ERR:ReleaseError", result, result)
        self.assertIn("canonical", result, result)
        self.assertEqual(rm.list_release_records(PROJECT), [])
        ledger = rm._load()
        self.assertTrue(all(p["state"] != "COMPLETED" for p in
                            ledger["pending"]))
        for snap in (rm._STORE.parent / "release_artifacts").glob(m["release_id"] + "*"):
            self.fail("snapshot survived failed commit: " + str(snap))

    def test_10_identity_hostile_cases(self):
        install_quality_fixture(PROJECT, ART)
        q = config.PROJECTS_DIR / PROJECT / "quality"
        report_path = q / "quality-report.json"
        evidence_path = q / "release-evidence.json"
        base_report = report_path.read_bytes()
        base_evidence = evidence_path.read_bytes()
        report = json.loads(base_report)
        evidence = json.loads(base_evidence)
        call = report["coverage"]["tool_calls"]["tests"]
        old_identity = report["receipt_identities"][call]

        # 1. mismatched request_id on the real receipt
        with te._receipt_lock():
            store = te._load_receipts()
            store[call]["request_identity"] = "different-identity"
            te._save_receipts(store)
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("identity-mismatch", str(ctx.exception))
        with te._receipt_lock():
            store = te._load_receipts()
            store[call]["request_identity"] = old_identity
            te._save_receipts(store)

        # 2. missing request identity in the canonical report
        altered = dict(report)
        altered["receipt_identities"] = {k: v for k, v in
                                         report["receipt_identities"].items()
                                         if k != call}
        report_path.write_text(json.dumps(altered), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("identities-mismatch", str(ctx.exception))

        # 3. altered expected identity after receipt creation
        altered = dict(report)
        altered["receipt_identities"] = dict(report["receipt_identities"])
        altered["receipt_identities"][call] = "forged-expected"
        report_path.write_text(json.dumps(altered), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("identities-mismatch", str(ctx.exception))

        # 4. report/evidence identity disagreement
        altered_ev = dict(evidence)
        altered_ev["receipt_identities"] = {}
        evidence_path.write_text(json.dumps(altered_ev), encoding="utf-8")
        report_path.write_bytes(base_report)
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("identities-mismatch", str(ctx.exception))
        evidence_path.write_bytes(base_evidence)
        report_path.write_bytes(base_report)
        qg.canonical_release_evidence(PROJECT, ART)  # genuine fixture passes

    def test_11_previous_evaluation_receipt_rejected(self):
        install_quality_fixture(PROJECT, ART)
        q = config.PROJECTS_DIR / PROJECT / "quality"
        report_path = q / "quality-report.json"
        report = json.loads(report_path.read_bytes())
        call = report["coverage"]["tool_calls"]["tests"]
        with te._receipt_lock():
            store = te._load_receipts()
            store[call]["task_id"] = "eval-previous-run"
            te._save_receipts(store)
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("run-mismatch", str(ctx.exception))

    def test_09_positive_commit_without_race(self):
        from core.tests.test_phase09_release_governance import (
            _barrier_dir, _signal_barrier)
        m = self._signed()
        (Path(self.root) / "manifest.json").write_text(json.dumps(m),
                                                       encoding="utf-8")
        barrier = _barrier_dir(self.root, "final-quality-positive")
        queue = multiprocessing.Queue()
        child = multiprocessing.Process(target=_record_worker,
            args=(str(self.root), queue, "release-final-quality", str(barrier),
                  str(config.PROJECTS_DIR), str(gov._STORE),
                  str(cf._STORE), self.session))
        child.start()
        self.assertIn("seam:release-final-quality", queue.get(timeout=60))
        _signal_barrier(barrier, lambda: None)
        result = queue.get(timeout=60)
        child.join(timeout=30)
        self.assertFalse(child.is_alive())
        self.assertEqual(result, "ok", result)
        rows = rm.list_release_records(PROJECT)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["artifact_sha256"], m["artifact_sha256"])

    def test_08_hold_block_never_recorded(self):
        for decision in ("HOLD", "BLOCK RELEASE"):
            install_quality_fixture(PROJECT, ART, decision)
            with self.assertRaises(rm.ReleaseError):
                rm.build_release_manifest(PROJECT, ART, "local")


    def test_12_mixed_evaluation_receipts_rejected(self):
        """Required set mixes genuine receipts from two real evaluations."""
        # Genuine evaluation A (the subject project).
        qg.evaluate(PROJECT, "", do_build=False)
        qg.record_artifact_digest(PROJECT, ART)
        q = config.PROJECTS_DIR / PROJECT / "quality"
        report_path, evidence_path = (q / "quality-report.json",
                                      q / "release-evidence.json")
        self.addCleanup(lambda: report_path.exists() and None)
        original_report = report_path.read_bytes()
        original_evidence = evidence_path.read_bytes()
        self.addCleanup(lambda: report_path.write_bytes(original_report))
        self.addCleanup(lambda: evidence_path.write_bytes(original_evidence))

        # Genuine evaluation B: SAME project/tool, different evaluation_id.
        qg.evaluate(PROJECT, "", do_build=False)
        other_report = json.loads(report_path.read_text())
        other_calls = other_report["coverage"]["tool_calls"]
        other_ids = other_report["receipt_identities"]

        report = json.loads(original_report)
        evidence = json.loads(original_evidence)
        # Replace ONE required receipt with one from evaluation B.
        victim = "tests"
        foreign_call = other_calls[victim]
        report["coverage"]["tool_calls"][victim] = foreign_call
        evidence["coverage"] = evidence.get("coverage") or {}
        identities = dict(report["receipt_identities"])
        identities[foreign_call] = other_ids[foreign_call]
        report["receipt_identities"] = identities
        evidence["receipt_identities"] = identities
        report_path.write_text(json.dumps(report), encoding="utf-8")
        evidence_path.write_text(json.dumps(evidence), encoding="utf-8")

        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("run-mismatch", str(ctx.exception))

    def test_13_altered_report_evaluation_id_rejected(self):
        qg.evaluate(PROJECT, "", do_build=False)
        qg.record_artifact_digest(PROJECT, ART)
        q = config.PROJECTS_DIR / PROJECT / "quality"
        report_path = q / "quality-report.json"
        original = report_path.read_bytes()
        self.addCleanup(lambda: report_path.write_bytes(original))
        report = json.loads(original)
        report["evaluation_id"] = "eval-forged-" + "0" * 16
        report_path.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            qg.canonical_release_evidence(PROJECT, ART)
        self.assertIn("evaluation-id-missing", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
