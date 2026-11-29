"""Phase 09 — real manifest, OpenSSL signing, gates, rollback and cost."""
import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core.config as config
import core.confirmations as confirmations
import core.panelauth as panelauth
import core.quality_gate as qg
from core import boundary, release_governance as gov
from core import release_manifest as rm
from core.tests import trusted_session

PROJECT = "p09"
ART = "spec/deliverable.txt"


def _worker(root, env_extra, queue):
    config.PROJECT_ROOT = Path(root)
    config.PROJECTS_DIR = Path(root) / "projects"
    rm._STORE = Path(root) / "data" / "release_ledger.json"
    gov._STORE = Path(root) / "data" / "release_governance.json"
    confirmations._STORE = Path(root) / "data" / "confirm.json"
    os.environ.update(env_extra)
    try:
        manifest = json.loads((Path(root) / "manifest.json").read_text())
        rm.record_release(manifest, decision=qg.RELEASE,
                          actor=panelauth.PANEL_PRINCIPAL,
                          public_key_path=str(Path(root) / "pub.pem"))
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:120])


def _claim_worker(root, key, queue):
    gov._STORE = Path(root) / "data" / "release_governance.json"
    try:
        gov.claim_delivery(key, {"project": PROJECT})
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("reject:" + type(exc).__name__)


class ReleaseGovernanceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.session = trusted_session()
        config.PROJECT_ROOT = self.root
        config.PROJECTS_DIR = self.root / "projects"
        confirmations._STORE = self.root / "data" / "confirm.json"
        rm._STORE = self.root / "data" / "release_ledger.json"
        gov._STORE = self.root / "data" / "release_governance.json"
        gov._CONFIG = self.root / "config" / "release_policy.json"
        gov._CONFIG.parent.mkdir(parents=True, exist_ok=True)
        gov._CONFIG.write_text(json.dumps(gov._defaults()), encoding="utf-8")
        d = self.root / "projects" / PROJECT
        (d / "spec").mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps({
            "name": PROJECT, "type": "webapp", "version": "1.0.0"}),
            encoding="utf-8")
        self.artifact = d / ART
        self.artifact.write_text("real deliverable content\n", encoding="utf-8")
        # Controlled throwaway signing key (never in repository).
        self.key = self.root / "key.pem"
        self.pub = self.root / "pub.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA",
                        "-pkeyopt", "rsa_keygen_bits:2048", "-out",
                        str(self.key)], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", str(self.key), "-pubout",
                        "-out", str(self.pub)], check=True, capture_output=True)
        self.env = dict(os.environ, AF_P09_KEY=str(self.key),
                        AF_RELEASE_PUBLIC_KEY=str(self.pub))
        os.environ[rm.PUBLIC_KEY_ENV] = str(self.pub)
        self.report = self._report(qg.RELEASE)

    def tearDown(self):
        os.environ.pop(rm.PUBLIC_KEY_ENV, None)

    def _report(self, decision):
        return {"decision": decision, "reasons": ["test"],
                "findings": [], "quality_score": 90.0,
                "producer": "canonical", "provenance": {"tool": "test"},
                "evidence_path": "quality/release-evidence.json"}

    def _approval(self, manifest):
        return gov.request_release_approval(
            PROJECT, manifest["release_id"],
            manifest["artifact_sha256"], [manifest["channel"]],
            self.session, version=manifest["version"],
            decision=manifest["quality_decision"],
            channel=manifest["channel"],
            approval_id=manifest.get("approval_id", ""))["confirm_token"]

    def _manifest(self, decision=qg.RELEASE):
        return rm.build_manifest(PROJECT, ART, self._report(decision),
                                 decision, "local")

    def _signed(self, decision=qg.RELEASE):
        m = self._manifest(decision)
        token = self._approval(m)
        with mock.patch.dict(os.environ, {"AF_P09_KEY": str(self.key)}):
            return rm.sign_manifest(m, key_path_env="AF_P09_KEY",
                                    confirm_token=token,
                                    session_id=self.session,
                                    public_key_path=str(self.pub))

    # ------------------------------------------------------- manifest
    def test_01_manifest_build_and_verify(self):
        m = self._manifest()
        result = rm.verify_manifest(m, PROJECT)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(m["artifact_sha256"], rm._sha(self.artifact))

    def test_02_artifact_byte_tamper_invalidates_manifest(self):
        m = self._manifest()
        self.artifact.write_bytes(self.artifact.read_bytes() + b"x")
        result = rm.verify_manifest(m, PROJECT)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any(c["name"] == "artifact-sha256" and
                            c["status"] != "PASS" for c in result["checks"]))

    def test_03_manifest_tamper_after_signing_rejected(self):
        m = self._signed()
        m["channel"] = "downloads"
        result = rm.verify_manifest(m, PROJECT, require_signature=True,
                                    public_key_path=str(self.pub))
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any(c["name"] == "manifest-integrity" and
                            c["status"] != "PASS" for c in result["checks"]))

    # -------------------------------------------------------- signing
    def test_04_signature_valid_and_key_fail_closed(self):
        m = self._signed()
        self.assertTrue(m["signature"]["verified"])
        self.assertTrue(rm.verify_signature(m, str(self.pub),
                                            m["signature"]["signature"]))
        self.assertFalse(rm.verify_signature(m, str(self.root / "missing"),
                                             m["signature"]["signature"]))
        other = self.root / "other.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA",
                        "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(other)],
                       check=True, capture_output=True)
        wrong_pub = self.root / "other.pub"
        subprocess.run(["openssl", "pkey", "-in", str(other), "-pubout",
                        "-out", str(wrong_pub)], check=True, capture_output=True)
        self.assertFalse(rm.verify_signature(m, str(wrong_pub),
                                             m["signature"]["signature"]))

    def test_05_missing_key_fails_closed(self):
        m = self._manifest()
        token = self._approval(m)
        with mock.patch.dict(os.environ, {"AF_P09_KEY": str(
                self.root / "absent.pem")}):
            with self.assertRaises(rm.ReleaseError) as ctx:
                rm.sign_manifest(m, key_path_env="AF_P09_KEY",
                                 confirm_token=token, session_id=self.session)
        self.assertIn("signing-key-unavailable", str(ctx.exception))

    def test_06_no_secret_in_manifest_or_signature(self):
        m = self._signed()
        blob = json.dumps(m) + m["signature"]["signature"]
        self.assertNotIn("BEGIN PRIVATE KEY", blob)
        self.assertNotIn("BEGIN RSA PRIVATE KEY", blob)

    # --------------------------------------------------- decision gate
    def test_07_critical_and_hold_never_release(self):
        for decision, expected in ((qg.BLOCK_RELEASE, qg.BLOCK_RELEASE),
                                   (qg.HOLD, qg.HOLD)):
            with self.subTest(decision=decision):
                report = self._report(decision)
                if decision == qg.BLOCK_RELEASE:
                    report["findings"] = [{"severity": qg.CRITICAL,
                                           "code": "crit-1"}]
                gate = qg.gate(report)
                self.assertEqual(gate["decision"], expected)
                m = rm.build_manifest(PROJECT, ART, report, decision, "local")
                result = rm.verify_manifest(m, PROJECT)
                self.assertEqual(result["status"], "BLOCKED")
                with self.assertRaises(rm.ReleaseError):
                    rm.record_release(m, decision=qg.RELEASE,
                                      actor=panelauth.PANEL_PRINCIPAL,
                                      public_key_path=str(self.pub))

    def test_08_old_approval_replay_rejected(self):
        m = self._manifest()
        token = self._approval(m)
        with mock.patch.dict(os.environ, {"AF_P09_KEY": str(self.key)}):
            rm.sign_manifest(m, key_path_env="AF_P09_KEY",
                             confirm_token=token, session_id=self.session)
        with self.assertRaises(Exception):
            confirmations.consume(token, PROJECT, self.session)

    def test_09_artifact_change_after_approval_rejected(self):
        m = self._manifest()
        self._approval(m)
        self.artifact.write_text("changed after approval\n", encoding="utf-8")
        result = rm.verify_manifest(m, PROJECT)
        self.assertEqual(result["status"], "BLOCKED")

    # --------------------------------------------------- release ledger
    def test_10_signed_release_record_and_rollback_target(self):
        first = self._signed()
        rm.record_release(first, decision=qg.RELEASE,
                          actor=panelauth.PANEL_PRINCIPAL,
                          public_key_path=str(self.pub))
        self.artifact.write_text("second deliverable\n", encoding="utf-8")
        second = self._signed()
        rm.record_release(second, decision=qg.RELEASE,
                          actor=panelauth.PANEL_PRINCIPAL,
                          public_key_path=str(self.pub))
        rows = rm.list_release_records(PROJECT)
        self.assertEqual(len(rows), 2)
        target = rm.rollback_target(PROJECT, "local", second["release_id"])
        self.assertEqual(target["id"], first["release_id"])

    def test_11_invalid_rollback_target_rejected(self):
        m = self._signed()
        rm.record_release(m, decision=qg.RELEASE,
                          actor=panelauth.PANEL_PRINCIPAL,
                          public_key_path=str(self.pub))
        with self.assertRaises(rm.ReleaseError):
            rm.rollback_target(PROJECT, "local", m["release_id"])

    def test_12_concurrent_release_records_one_winner(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        queue = multiprocessing.Queue()
        worker_env = {rm.PUBLIC_KEY_ENV: str(self.pub)}
        procs = [multiprocessing.Process(target=_worker,
                                         args=(str(self.root), worker_env,
                                               queue))
                 for _ in range(4)]
        for p in procs:
            p.start()
        out = [queue.get(timeout=60) for _ in procs]
        for p in procs:
            p.join(timeout=60)
        self.assertEqual(out.count("ok"), 1, out)
        self.assertEqual(len(rm.list_release_records(PROJECT)), 1)

    def test_13_crash_before_record_then_fresh_process_completes(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        script = self.root / "child.py"
        script.write_text('''import json, os
from pathlib import Path
import core.config as c
from core import release_manifest as rm, panelauth
root = Path(os.environ["AF_P09_ROOT"])
c.PROJECT_ROOT = root
c.PROJECTS_DIR = root / "projects"
rm._STORE = root / "data" / "release_ledger.json"
m = json.loads((root / "manifest.json").read_text())
rm.record_release(m, decision="RELEASE", actor=panelauth.PANEL_PRINCIPAL,
                  public_key_path=str(root / "pub.pem"))
''', encoding="utf-8")
        env = dict(self.env, AF_P09_ROOT=str(self.root),
                   AF_P09_CRASH_AT="before-record",
                   PYTHONPATH=str(Path(__file__).resolve().parents[2]))
        child = subprocess.run([sys.executable, str(script)], env=env,
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        self.assertEqual(rm.list_release_records(PROJECT), [])
        # Fresh process (no crash flag) completes the same operation.
        env = dict(env, AF_P09_CRASH_AT="")
        child2 = subprocess.run([sys.executable, str(script)], env=env,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(child2.returncode, 0, child2.stderr[:2000])
        rows = rm.list_release_records(PROJECT)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["artifact_sha256"], m["artifact_sha256"])

    # ---------------------------------------------------------- cost
    def test_14_budget_limit_and_missing_cost_fail_closed(self):
        cfg = json.loads(gov._CONFIG.read_text())
        cfg["spending"]["per_release_usd"] = -1
        gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        est = gov.estimate_release_cost(PROJECT, ["local"])
        with self.assertRaises(gov.GovernanceError):
            gov.check_release_budget(PROJECT, est)
        cfg["spending"]["per_release_usd"] = 1
        gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        unknown = gov.estimate_release_cost(PROJECT, ["paid-external"])
        self.assertEqual(unknown["status"], "BLOCKED")
        with self.assertRaises(gov.GovernanceError):
            gov.check_release_budget(PROJECT, unknown)

    def test_15_channel_claim_idempotency(self):
        key = gov.channel_idempotency_key(PROJECT, "rel-x", "local", "host")
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_claim_worker,
                                         args=(str(self.root), key, queue))
                 for _ in range(4)]
        for p in procs:
            p.start()
        out = [queue.get(timeout=30) for _ in procs]
        for p in procs:
            p.join(timeout=30)
        self.assertEqual(out.count("ok"), 1, out)

    def test_16_release_decision_gate_rejects_unsigned(self):
        m = self._manifest()
        with self.assertRaises(rm.ReleaseError):
            rm.record_release(m, decision=qg.RELEASE,
                              actor=panelauth.PANEL_PRINCIPAL,
                              public_key_path=str(self.pub))

    def test_17_self_asserted_verified_flag_cannot_bypass(self):
        m = self._manifest()
        # Forge only the self-asserted flag + a fake signature; the manifest
        # integrity hash stays valid because signature is excluded from it.
        m["signature"] = {"algorithm": "SHA256-RSA-PKCS1v15",
                          "key_id": "forged", "signature": "deadbeef",
                          "verified": True}
        result = rm.verify_manifest(m, PROJECT, require_signature=True,
                                    public_key_path=str(self.pub))
        self.assertEqual(result["status"], "BLOCKED")
        with self.assertRaises(rm.ReleaseError):
            rm.record_release(m, decision=qg.RELEASE,
                              actor=panelauth.PANEL_PRINCIPAL,
                              public_key_path=str(self.pub))


if __name__ == "__main__":
    unittest.main()
