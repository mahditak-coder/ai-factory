"""Phase 09 remediation — real manifest, signing, actor, budget and rollback."""
import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import core.config as config
import core.confirmations as confirmations
import core.panelauth as panelauth
import core.quality_gate as qg
from core import release_governance as gov
from core import release_manifest as rm
from core.tests import install_quality_fixture, trusted_session

PROJECT = "p09"
ART = "spec/deliverable.txt"
EV = "quality/release-evidence.json"


def _repoint(root):
    root = Path(root)
    config.PROJECT_ROOT = root
    config.PROJECTS_DIR = root / "projects"
    confirmations._STORE = root / "data" / "confirm.json"
    rm._STORE = root / "data" / "release_ledger.json"
    gov._STORE = root / "data" / "release_governance.json"
    gov._CONFIG = root / "config" / "release_policy.json"
    os.environ[rm.PUBLIC_KEY_ENV] = str(root / "pub.pem")


def _child_session(token=""):
    """Install the SAME trusted principal inside a forkserver child."""
    token = token or ("p09-child-" + str(os.getpid()) + str(time.time_ns()))
    panelauth._sessions[token] = {"exp": time.time() + 86400,
                                  "csrf": "child-csrf",
                                  "created": time.time()}
    return token


def _record_worker(root, session, queue):
    _repoint(root)
    session = _child_session(session)
    try:
        m = json.loads((Path(root) / "manifest.json").read_text())
        rm.record_release(m, decision=qg.RELEASE, session_id=session,
                          public_key_path=str(Path(root) / "pub.pem"))
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:120])


def _claim_worker(root, key, queue, record=None):
    _repoint(root)
    try:
        gov.claim_delivery(key, record or {"project": PROJECT})
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("reject:" + type(exc).__name__)


def _budget_worker(root, release_id, session, queue):
    _repoint(root)
    session = _child_session(session)
    try:
        gov.request_release_approval(
            PROJECT, release_id, "a" * 64, ["paid-local"], session,
            version="1.0.0", decision=qg.RELEASE, channel="paid-local",
            evidence_sha256="b" * 64)
        queue.put("ok:" + release_id)
    except Exception as exc:  # noqa: BLE001
        queue.put("reject:" + type(exc).__name__)


def _rollback_worker(root, session, current_id, queue):
    _repoint(root)
    session = _child_session(session)
    try:
        rm.execute_rollback(PROJECT, "local", current_id, session)
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("reject:" + type(exc).__name__)


def _barrier_dir(root, stage):
    d = Path(root) / "barriers" / stage
    d.mkdir(parents=True, exist_ok=True)
    for name in ("ready", "go"):
        pipe = d / name
        if not pipe.exists():
            os.mkfifo(pipe)
    return d


def _wait_barrier(d):
    with open(d / "ready", "wb", buffering=0) as fh:
        fh.write(b"1")
    with open(d / "go", "rb") as fh:
        fh.read(1)


def _signal_barrier(d, mutate):
    with open(d / "ready", "rb") as fh:
        fh.read(1)
    mutate()
    with open(d / "go", "wb", buffering=0) as fh:
        fh.write(b"2")


def _release_race_worker(root, session, hook, barrier_dir, queue):
    _repoint(root)
    session = _child_session(session)
    rm._HOOKS[hook] = lambda: _wait_barrier(Path(barrier_dir))
    try:
        m = json.loads((Path(root) / "manifest.json").read_text())
        rm.record_release(m, decision=qg.RELEASE, session_id=session,
                          public_key_path=str(Path(root) / "pub.pem"))
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:140])


def _rollback_race_worker(root, session, current_id, hook, barrier_dir, queue):
    _repoint(root)
    session = _child_session(session)
    rm._HOOKS[hook] = lambda: _wait_barrier(Path(barrier_dir))
    try:
        rm.execute_rollback(PROJECT, "local", current_id, session)
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:140])


def _lock_holding_writer(root, marker, barrier_dir, queue):
    _repoint(root)
    Path(marker).write_text("held", encoding="utf-8")
    with rm.destination_lock(PROJECT, ART):
        queue.put("acquired")
        _wait_barrier(Path(barrier_dir))
    Path(marker).unlink()
    queue.put("released")


def _rollback_lock_worker(root, session, current_id, marker, queue):
    _repoint(root)
    session = _child_session(session)
    queue.put("started")
    rm._HOOKS["rollback-before-restore"] = lambda: queue.put(
        "marker:" + str(Path(marker).exists()))
    try:
        rm.execute_rollback(PROJECT, "local", current_id, session)
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:140])


def _recovery_race_worker(root, session, barrier_dir, queue):
    _repoint(root)
    session = _child_session(session)
    rm._HOOKS["recovery-classified"] = lambda: _wait_barrier(Path(barrier_dir))
    try:
        rows = rm.recover_rollback(PROJECT, session)
        queue.put("ok:" + (rows[0]["result"] if rows else "none"))
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:140])


def _mutate_worker(root, barrier_dir, queue, kind):
    d = Path(root) / "projects" / PROJECT

    def mutate():
        if kind == "artifact":
            (d / ART).write_text("MUTATED-ARTIFACT\n", encoding="utf-8")
        elif kind == "evidence":
            (d / EV).write_text("MUTATED-EVIDENCE\n", encoding="utf-8")
        elif kind == "snapshot":
            for snap in (Path(root) / "data" / "release_artifacts").glob(
                    "*.bin"):
                snap.write_bytes(b"MUTATED-SNAPSHOT")
        elif kind == "evidence_snapshot":
            for snap in (Path(root) / "data" / "release_artifacts").glob(
                    "*.evidence"):
                snap.write_bytes(b"X" * 64)
        elif kind == "destination":
            (d / ART).write_text("MUTATED-DESTINATION\n", encoding="utf-8")
        elif kind == "destination_same_ident":
            # Same inode, same size, original mtime: defeats metadata checks.
            target = d / ART
            st = target.stat()
            with open(target, "r+b") as fh:
                fh.write(b"RACEDX\n")   # same length as b"second\n"
                fh.flush()
                os.fsync(fh.fileno())
            os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))

    _signal_barrier(Path(barrier_dir), mutate)
    queue.put("mutated")


class ReleaseGovernanceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.session = trusted_session()
        _repoint(self.root)
        gov._CONFIG.parent.mkdir(parents=True, exist_ok=True)
        gov._CONFIG.write_text(json.dumps(gov._defaults()), encoding="utf-8")
        d = self.root / "projects" / PROJECT
        (d / "spec").mkdir(parents=True, exist_ok=True)
        (d / "quality").mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps({
            "name": PROJECT, "type": "webapp", "version": "1.0.0"}),
            encoding="utf-8")
        self.artifact = d / ART
        self.artifact.write_text("real deliverable content\n", encoding="utf-8")
        self.evidence = d / EV
        self._write_evidence("evidence revision one\n")
        # Controlled throwaway signing key (never in repository).
        self.key = self.root / "key.pem"
        self.pub = self.root / "pub.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA",
                        "-pkeyopt", "rsa_keygen_bits:2048", "-out",
                        str(self.key)], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", str(self.key), "-pubout",
                        "-out", str(self.pub)], check=True, capture_output=True)
        self.env = dict(os.environ, AF_P09_KEY=str(self.key),
                        AF_RELEASE_PUBLIC_KEY=str(self.pub),
                        PYTHONPATH=str(Path(__file__).resolve().parents[2]))
        self.report = self._report(qg.RELEASE)

    def tearDown(self):
        os.environ.pop(rm.PUBLIC_KEY_ENV, None)
        os.environ.pop("AF_P09_GOV_CRASH_AT", None)

    # ---------------------------------------------------------------- helpers
    def _write_evidence(self, text):
        self.evidence.write_text(text, encoding="utf-8")

    def _report(self, decision):
        return {"decision": decision, "reasons": ["test"],
                "findings": [], "quality_score": 90.0,
                "producer": "canonical", "provenance": {"tool": "test"},
                "evidence_path": EV}

    def _session(self, name):
        token = "p09-session-" + name + "-" + str(time.time_ns())
        panelauth._sessions[token] = {"exp": time.time() + 86400,
                                      "csrf": "csrf", "created": time.time()}
        return token

    def _manifest(self, decision=qg.RELEASE):
        if decision == qg.RELEASE:
            install_quality_fixture(PROJECT, ART)
            return rm.build_release_manifest(PROJECT, ART, "local")
        return rm.build_manifest(PROJECT, ART, self._report(decision),
                                 decision, "local")

    def _token(self, m, session=None):
        return gov.request_release_approval(
            PROJECT, m["release_id"], m["artifact_sha256"], [m["channel"]],
            session or self.session, version=m["version"],
            decision=m["quality_decision"], channel=m["channel"],
            evidence_sha256=m["evidence"]["sha256"])["confirm_token"]

    def _sign(self, m=None, session=None):
        m = m or self._manifest()
        token = self._token(m, session)
        rm.bind_approval(m, token)
        gov.consume_release_approval(
            token, PROJECT, session or self.session, m["release_id"],
            m["artifact_sha256"],
            expected_evidence_sha256=m["evidence"]["sha256"])
        with mock.patch.dict(os.environ, {"AF_P09_KEY": str(self.key)}):
            return rm.sign_manifest(m, key_path_env="AF_P09_KEY",
                                    session_id=session or self.session,
                                    public_key_path=str(self.pub))

    def _record(self, m=None, session=None):
        return rm.record_release(m or self._signed(),
                                 decision=qg.RELEASE,
                                 session_id=session or self.session,
                                 public_key_path=str(self.pub))

    def _signed(self, decision=qg.RELEASE):
        return self._sign(self._manifest(decision))

    def _policy(self, **changes):
        cfg = json.loads(gov._CONFIG.read_text())
        for key, value in changes.items():
            if key == "paid_channel":
                cfg["channels"]["paid-local"] = {"cost_usd": value,
                    "cost_source": "operator-configured", "external": False}
            else:
                cfg["spending"][key] = value
        gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")

    # ------------------------------------------------- manifest / F2 / F3
    def test_01_manifest_build_and_verify(self):
        m = self._manifest()
        result = rm.verify_manifest(m, PROJECT)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(m["artifact_sha256"], rm._sha(self.artifact))
        ev = m["evidence"]
        for key in ("path", "sha256", "bytes", "id", "revision"):
            self.assertTrue(ev.get(key), ev)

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

    def test_04_path_traversal_and_absolute_rejected(self):
        outside = self.root / "outside.txt"
        outside.write_text("escape\n", encoding="utf-8")
        for rel in ("../outside.txt", "spec/../spec/../../outside.txt",
                    str(outside)):
            with self.subTest(rel=rel):
                with self.assertRaises(rm.ReleaseError):
                    rm.build_manifest(PROJECT, rel, self._report(qg.RELEASE),
                                      qg.RELEASE, "local")
        with self.assertRaises(rm.ReleaseError):
            rm.build_manifest("../evil", ART, self._report(qg.RELEASE),
                              qg.RELEASE, "local")

    def test_05_symlink_escape_rejected(self):
        outside = self.root / "outside.txt"
        outside.write_text("escape\n", encoding="utf-8")
        link = self.root / "projects" / PROJECT / "spec" / "escape.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        with self.assertRaises(rm.ReleaseError):
            rm.build_manifest(PROJECT, "spec/escape.txt",
                              self._report(qg.RELEASE), qg.RELEASE, "local")
        m = self._manifest()
        m["artifact_path"] = "spec/escape.txt"
        result = rm.verify_manifest(m, PROJECT)
        self.assertEqual(result["status"], "BLOCKED")
        link.unlink()

    def test_06_evidence_path_traversal_rejected(self):
        report = self._report(qg.RELEASE)
        report["evidence_path"] = "../../outside-evidence.json"
        with self.assertRaises(rm.ReleaseError):
            rm.build_manifest(PROJECT, ART, report, qg.RELEASE, "local")

    def test_07_evidence_tamper_after_approval_rejected(self):
        m = self._manifest()
        self._token(m)
        self._write_evidence("tampered before signing\n")
        with self.assertRaises(rm.ReleaseError):
            self._sign(m)
        self.assertEqual(rm.verify_manifest(m, PROJECT)["status"], "BLOCKED")

    def test_08_evidence_tamper_or_delete_after_signing_rejected(self):
        m = self._signed()
        result = rm.verify_manifest(m, PROJECT, require_signature=True,
                                    public_key_path=str(self.pub))
        self.assertEqual(result["status"], "PASS")
        self._write_evidence("tampered after signing\n")
        result = rm.verify_manifest(m, PROJECT, require_signature=True,
                                    public_key_path=str(self.pub))
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any(c["name"] == "evidence-content" and
                            c["status"] != "PASS" for c in result["checks"]))
        self.evidence.unlink()
        self.assertEqual(rm.verify_manifest(m, PROJECT)["status"], "BLOCKED")

    def test_09_evidence_revision_bound_to_approval(self):
        m = self._manifest()
        token = self._token(m)
        with self.assertRaises(gov.GovernanceError) as ctx:
            gov.consume_release_approval(
                token, PROJECT, self.session, m["release_id"],
                m["artifact_sha256"], expected_evidence_sha256="f" * 64)
        self.assertIn("evidence-revision-mismatch", str(ctx.exception))
        m["evidence"]["sha256"] = "f" * 64
        self.assertEqual(rm.verify_manifest(m, PROJECT)["status"], "BLOCKED")

    # ------------------------------------------------------------- signing
    def test_10_signature_valid_and_key_fail_closed(self):
        m = self._signed()
        self.assertTrue(m["signature"]["verified"])
        self.assertTrue(rm.verify_signature(m, str(self.pub),
                                            m["signature"]["signature"]))
        self.assertFalse(rm.verify_signature(m, str(self.root / "missing"),
                                             m["signature"]["signature"]))
        other = self.root / "other.pem"
        wrong_pub = self.root / "other.pub"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA",
                        "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(other)],
                       check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", str(other), "-pubout",
                        "-out", str(wrong_pub)], check=True, capture_output=True)
        self.assertFalse(rm.verify_signature(m, str(wrong_pub),
                                             m["signature"]["signature"]))

    def test_11_missing_key_fails_closed(self):
        m = self._manifest()
        with mock.patch.dict(os.environ, {"AF_P09_KEY": str(
                self.root / "absent.pem")}):
            with self.assertRaises(rm.ReleaseError) as ctx:
                rm.sign_manifest(m, key_path_env="AF_P09_KEY",
                                 session_id=self.session)
        self.assertIn("signing-key-unavailable", str(ctx.exception))

    def test_12_no_secret_in_manifest_or_signature(self):
        m = self._signed()
        blob = json.dumps(m) + m["signature"]["signature"]
        self.assertNotIn("BEGIN PRIVATE KEY", blob)
        self.assertNotIn("BEGIN RSA PRIVATE KEY", blob)

    def test_13_self_asserted_verified_flag_cannot_bypass(self):
        m = self._manifest()
        m["signature"] = {"algorithm": "SHA256-RSA-PKCS1v15",
                          "key_id": "forged", "signature": "deadbeef",
                          "verified": True}
        result = rm.verify_manifest(m, PROJECT, require_signature=True,
                                    public_key_path=str(self.pub))
        self.assertEqual(result["status"], "BLOCKED")
        with self.assertRaises(rm.ReleaseError):
            rm.record_release(m, decision=qg.RELEASE,
                              session_id=self.session,
                              public_key_path=str(self.pub))

    # --------------------------------------------------- decision gate / F4
    def test_14_critical_and_hold_never_release(self):
        for decision, expected in ((qg.BLOCK_RELEASE, qg.BLOCK_RELEASE),
                                   (qg.HOLD, qg.HOLD)):
            with self.subTest(decision=decision):
                report = self._report(decision)
                if decision == qg.BLOCK_RELEASE:
                    report["findings"] = [{"severity": qg.CRITICAL,
                                           "code": "crit-1"}]
                self.assertEqual(qg.gate(report)["decision"], expected)
                m = rm.build_manifest(PROJECT, ART, report, decision, "local")
                self.assertEqual(rm.verify_manifest(m, PROJECT)["status"],
                                 "BLOCKED")
                with self.assertRaises(rm.ReleaseError):
                    rm.record_release(m, decision=qg.RELEASE,
                                      session_id=self.session)

    def test_15_actor_is_session_derived_not_caller_supplied(self):
        m = self._signed()
        with self.assertRaises(TypeError):
            rm.record_release(m, decision=qg.RELEASE,
                              session_id=self.session,
                              actor="fabricated-actor")
        entry = self._record(m)
        self.assertEqual(entry["actor"], panelauth.PANEL_PRINCIPAL)
        self.assertTrue(entry["actor_trusted"])
        self.assertEqual(entry["history"][0]["actor"],
                         panelauth.PANEL_PRINCIPAL)

    def test_16_approval_from_other_session_rejected(self):
        other = self._session("other")
        m = self._manifest()
        token = self._token(m, self.session)   # approval belongs to self.session
        rm.bind_approval(m, token)
        gov.consume_release_approval(token, PROJECT, self.session,
                                     m["release_id"], m["artifact_sha256"],
                                     expected_evidence_sha256=m["evidence"][
                                         "sha256"])
        with self.assertRaises(rm.ReleaseError):
            rm.sign_manifest(m, key_path_env="AF_P09_KEY",
                             session_id=other, public_key_path=str(self.pub))
        with self.assertRaises(rm.ReleaseError):
            rm.record_release(m, decision=qg.RELEASE, session_id=other)

    def test_17_forged_actor_in_approval_record_rejected(self):
        m = self._signed()
        data = json.loads(gov._STORE.read_text())
        data["approvals"][0]["actor"] = "forged-actor"
        gov._STORE.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(rm.ReleaseError):
            rm.record_release(m, decision=qg.RELEASE,
                              session_id=self.session,
                              public_key_path=str(self.pub))

    def test_18_expired_or_invalid_session_rejected(self):
        m = self._signed()
        with self.assertRaises(rm.ReleaseError):
            rm.record_release(m, decision=qg.RELEASE,
                              session_id="not-a-real-session")
        with self.assertRaises(gov.GovernanceError):
            gov.request_release_approval(
                PROJECT, "rel-x", "a" * 64, ["local"], "not-a-real-session")

    # ------------------------------------------------------------- budget F1
    def test_19_budget_limit_and_missing_cost_fail_closed(self):
        self._policy(per_release_usd=-1)
        est = gov.estimate_release_cost(PROJECT, ["local"])
        with self.assertRaises(gov.GovernanceError):
            gov.check_release_budget(PROJECT, est)
        self._policy(per_release_usd=1)
        unknown = gov.estimate_release_cost(PROJECT, ["paid-external"])
        self.assertEqual(unknown["status"], "BLOCKED")
        with self.assertRaises(gov.GovernanceError):
            gov.check_release_budget(PROJECT, unknown)

    def test_20_concurrent_nonzero_budget_only_one_approved(self):
        self._policy(per_release_usd=10, daily_usd=10, paid_channel=6.0)
        queue = multiprocessing.Queue()
        ids = ["rel-concurrent-a", "rel-concurrent-b"]
        procs = [multiprocessing.Process(target=_budget_worker,
                                         args=(str(self.root), rid,
                                               self.session, queue))
                 for rid in ids]
        for p in procs:
            p.start()
        out = [queue.get(timeout=60) for _ in procs]
        for p in procs:
            p.join(timeout=60)
        approved = [x for x in out if x.startswith("ok:")]
        self.assertEqual(len(approved), 1, out)
        self.assertEqual(len(gov.reservations(PROJECT)), 1)
        self.assertEqual(gov.active_reserved_today(), 6.0)

    def test_21_cancel_and_expiry_release_reserved_budget(self):
        self._policy(per_release_usd=10, daily_usd=10, paid_channel=6.0)
        m = self._manifest()
        token = gov.request_release_approval(
            PROJECT, m["release_id"], m["artifact_sha256"], ["paid-local"],
            self.session, evidence_sha256=m["evidence"]["sha256"]
        )["confirm_token"]
        self.assertEqual(gov.active_reserved_today(), 6.0)
        gov.cancel_release_reservation(token, PROJECT, self.session)
        self.assertEqual(gov.active_reserved_today(), 0.0)
        self.assertEqual(gov.reservations(PROJECT)[0]["state"], "CANCELLED")
        token2 = gov.request_release_approval(
            PROJECT, m["release_id"] + "-2", m["artifact_sha256"],
            ["paid-local"], self.session,
            evidence_sha256=m["evidence"]["sha256"])["confirm_token"]
        self.assertEqual(gov.active_reserved_today(), 6.0)
        data = json.loads(gov._STORE.read_text())
        for row in data["reservations"]:
            if row["token"] == token2:
                row["expires"] = time.time() - 1
        gov._STORE.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(gov.expire_release_reservations(), 1)
        self.assertEqual(gov.active_reserved_today(), 0.0)
        self.assertEqual(gov.reservations(PROJECT)[-1]["state"], "EXPIRED")

    def test_22_policy_revalidated_at_consume(self):
        self._policy(per_release_usd=10, daily_usd=10, paid_channel=1.0)
        token = gov.request_release_approval(
            PROJECT, "rel-policy", "a" * 64, ["paid-local"], self.session,
            evidence_sha256="b" * 64)["confirm_token"]
        self._policy(paid_channel=2.0)
        with self.assertRaises(gov.GovernanceError) as ctx:
            gov.consume_release_approval(token, PROJECT, self.session,
                                         "rel-policy", "a" * 64,
                                         expected_evidence_sha256="b" * 64)
        self.assertIn("policy-changed-at-consume", str(ctx.exception))

    def test_23_crash_after_reserve_then_fresh_process_recovers(self):
        self._policy(per_release_usd=10, daily_usd=10, paid_channel=1.0)
        script = self.root / "reserve_child.py"
        script.write_text('''import os
from pathlib import Path
from core import release_governance as gov
import core.panelauth as pa, time
root = Path(os.environ["AF_P09_ROOT"])
gov._STORE = root / "data" / "release_governance.json"
gov._CONFIG = root / "config" / "release_policy.json"
s = os.environ["AF_P09_SESSION"]
pa._sessions[s] = {"exp": time.time()+86400, "csrf": "c",
                   "created": time.time()}
gov.request_release_approval("p09", "rel-crash", "a"*64, ["paid-local"], s,
                             evidence_sha256="b"*64)
''', encoding="utf-8")
        child = subprocess.run([sys.executable, str(script)], env=dict(
            self.env, AF_P09_ROOT=str(self.root),
            AF_P09_SESSION=self.session,
            AF_P09_GOV_CRASH_AT="after-reserve"),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        self.assertEqual(len(gov.reservations(PROJECT)), 1)
        self.assertEqual(gov.reservations(PROJECT)[0]["state"], "RESERVED")
        # Fresh retry settles the orphan and creates a usable approval.
        result = gov.request_release_approval(
            PROJECT, "rel-crash", "a" * 64, ["paid-local"], self.session,
            evidence_sha256="b" * 64)
        self.assertEqual(result["reservation"], "created")
        rows = gov.reservations(PROJECT)
        self.assertEqual(len([r for r in rows if r["state"] == "RESERVED"]), 1)
        self.assertEqual(len([r for r in rows if r["state"] == "CANCELLED"]), 1)
        confirmations.peek(result["confirm_token"], PROJECT, self.session)

    # ----------------------------------------------------- release / F5
    def test_24_signed_release_record_and_rollback_target(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second deliverable\n", encoding="utf-8")
        self._write_evidence("evidence revision two\n")
        second = self._signed()
        self._record(second)
        rows = rm.list_release_records(PROJECT)
        self.assertEqual(len(rows), 2)
        target = rm.rollback_target(PROJECT, "local", second["release_id"])
        self.assertEqual(target["id"], first["release_id"])

    def test_25_invalid_rollback_target_rejected(self):
        m = self._signed()
        self._record(m)
        with self.assertRaises(rm.ReleaseError):
            rm.rollback_target(PROJECT, "local", m["release_id"])

    def test_26_execute_rollback_is_local_recoverable_and_append_only(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second deliverable\n", encoding="utf-8")
        self._write_evidence("evidence revision two\n")
        second = self._signed()
        self._record(second)
        before = len(rm.list_all_records(PROJECT))
        entry = rm.execute_rollback(PROJECT, "local", second["release_id"],
                                    self.session)
        self.assertEqual(entry["result"], "PASS")
        self.assertFalse(entry["external_operation"])
        self.assertEqual(entry["actor"], panelauth.PANEL_PRINCIPAL)
        self.assertEqual(entry["session_id"], self.session)
        self.assertEqual(entry["target_id"], first["release_id"])
        self.assertEqual(self.artifact.read_text(),
                         "real deliverable content\n")
        self.assertEqual(len(rm.list_all_records(PROJECT)), before + 1)
        self.assertEqual(len(rm.list_release_records(PROJECT)), 2)
        self.assertEqual(entry["history"][0]["action"], "rollback-restored")

    def test_27_duplicate_and_tampered_rollback_target_rejected(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second deliverable\n", encoding="utf-8")
        self._write_evidence("evidence revision two\n")
        second = self._signed()
        self._record(second)
        rm.execute_rollback(PROJECT, "local", second["release_id"],
                            self.session)
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.execute_rollback(PROJECT, "local", second["release_id"],
                                self.session)
        self.assertIn("rollback-already-executed", str(ctx.exception))
        # Tampered snapshot of a fresh target is rejected.
        self.artifact.write_text("third deliverable\n", encoding="utf-8")
        self._write_evidence("evidence revision three\n")
        third = self._signed()
        self._record(third)
        prev_entry = rm.get_release_record(PROJECT, second["release_id"])
        snap = rm._STORE.parent / prev_entry["snapshot_path"]
        snap.write_bytes(b"tampered-snapshot")
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.rollback_target(PROJECT, "local", third["release_id"])
        self.assertIn("rollback-target-tampered", str(ctx.exception))

    def test_28_tampered_target_manifest_rejected(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second deliverable\n", encoding="utf-8")
        self._write_evidence("evidence revision two\n")
        second = self._signed()
        self._record(second)
        data = json.loads(rm._STORE.read_text())
        for row in data["releases"]:
            if row["id"] == first["release_id"]:
                row["manifest"]["channel"] = "downloads"
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.rollback_target(PROJECT, "local", second["release_id"])
        self.assertTrue("ledger-binding-" in str(ctx.exception) or
                        "rollback-target-not-verified" in str(ctx.exception))

    def test_29_release_rollback_pending_guards(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second deliverable\n", encoding="utf-8")
        self._write_evidence("evidence revision two\n")
        second = self._signed()
        self._record(second)
        third = self._signed()
        data = json.loads(rm._STORE.read_text())
        data["pending"].append({"id": "rb-guard", "kind": "rollback",
            "project": PROJECT, "state": "PENDING",
            "expires": time.time() + 300})
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.record_release(third, decision=qg.RELEASE,
                              session_id=self.session)
        self.assertIn("rollback-in-progress", str(ctx.exception))
        data = json.loads(rm._STORE.read_text())
        data["pending"] = [{"id": "rel-guard", "kind": "release",
            "project": PROJECT, "state": "PENDING",
            "expires": time.time() + 300}]
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.execute_rollback(PROJECT, "local", second["release_id"],
                                self.session)
        self.assertIn("release-in-progress", str(ctx.exception))

    def test_30_concurrent_rollback_one_winner(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second deliverable\n", encoding="utf-8")
        self._write_evidence("evidence revision two\n")
        second = self._signed()
        self._record(second)
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_rollback_worker,
                 args=(str(self.root), self.session, second["release_id"],
                       queue)) for _ in range(4)]
        for p in procs:
            p.start()
        out = [queue.get(timeout=60) for _ in procs]
        for p in procs:
            p.join(timeout=60)
        self.assertEqual(out.count("ok"), 1, out)
        self.assertEqual(len(rm.list_rollback_records(PROJECT)), 1)

    def test_31_crash_before_rollback_record_then_fresh_recovery(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second deliverable\n", encoding="utf-8")
        self._write_evidence("evidence revision two\n")
        second = self._signed()
        self._record(second)
        script = self.root / "rollback_child.py"
        script.write_text('''import os
from pathlib import Path
import core.config as c
from core import release_manifest as rm
from core.tests import trusted_session
root = Path(os.environ["AF_P09_ROOT"])
c.PROJECT_ROOT = root
c.PROJECTS_DIR = root / "projects"
rm._STORE = root / "data" / "release_ledger.json"
os.environ["AF_RELEASE_PUBLIC_KEY"] = str(root / "pub.pem")
s = trusted_session()
rm.execute_rollback("p09", "local", os.environ["AF_CURRENT_ID"], s)
''', encoding="utf-8")
        child = subprocess.run([sys.executable, str(script)], env=dict(
            self.env, AF_P09_ROOT=str(self.root),
            AF_CURRENT_ID=second["release_id"],
            AF_P09_CRASH_AT="before-rollback-record"),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        self.assertEqual(len(rm.list_rollback_records(PROJECT)), 0)
        recovered = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(len(recovered), 1)
        self.assertIn(recovered[0]["result"], ("PASS", "REVERSED", "NOT_APPLIED"))
        self.assertEqual(self.artifact.read_text(), "second deliverable\n")
        rows = [r for r in rm.list_rollback_records(PROJECT)
                if r["kind"] == "rollback-recovery"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["actor"], panelauth.PANEL_PRINCIPAL)

    # --------------------------------------------- concurrency / channel
    def test_32_concurrent_release_records_one_winner(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_record_worker,
                 args=(str(self.root), self.session, queue))
                 for _ in range(4)]
        for p in procs:
            p.start()
        out = [queue.get(timeout=60) for _ in procs]
        for p in procs:
            p.join(timeout=60)
        self.assertEqual(out.count("ok"), 1, out)
        self.assertEqual(len(rm.list_release_records(PROJECT)), 1)

    def test_33_crash_before_record_then_fresh_process_completes(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        script = self.root / "child.py"
        script.write_text('''import json, os
from pathlib import Path
import core.config as c
import core.panelauth as pa, time
from core import release_manifest as rm, release_governance as gov
root = Path(os.environ["AF_P09_ROOT"])
c.PROJECT_ROOT = root
c.PROJECTS_DIR = root / "projects"
rm._STORE = root / "data" / "release_ledger.json"
gov._STORE = root / "data" / "release_governance.json"
gov._CONFIG = root / "config" / "release_policy.json"
os.environ["AF_RELEASE_PUBLIC_KEY"] = str(root / "pub.pem")
s = os.environ["AF_P09_SESSION"]
pa._sessions[s] = {"exp": time.time()+86400, "csrf": "c",
                   "created": time.time()}
m = json.loads((root / "manifest.json").read_text())
rm.record_release(m, decision="RELEASE", session_id=s,
                  public_key_path=str(root / "pub.pem"))
''', encoding="utf-8")
        env = dict(self.env, AF_P09_ROOT=str(self.root),
                   AF_P09_SESSION=self.session,
                   AF_P09_CRASH_AT="before-record")
        child = subprocess.run([sys.executable, str(script)], env=env,
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        self.assertEqual(rm.list_release_records(PROJECT), [])
        child2 = subprocess.run([sys.executable, str(script)],
                                env=dict(env, AF_P09_CRASH_AT=""),
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(child2.returncode, 0, child2.stderr[:2000])
        rows = rm.list_release_records(PROJECT)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["artifact_sha256"], m["artifact_sha256"])

    def test_34_channel_claim_idempotency(self):
        m = self._signed()
        entry = self._record(m)
        record = {"project": PROJECT, "release_id": entry["id"],
                  "channel": "local", "destination": "host"}
        key = gov.channel_idempotency_key(
            PROJECT, entry["id"], "local", "host")
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_claim_worker,
                 args=(str(self.root), key, queue, record)) for _ in range(4)]
        for p in procs:
            p.start()
        out = [queue.get(timeout=30) for _ in procs]
        for p in procs:
            p.join(timeout=30)
        self.assertEqual(out.count("ok"), 1, out)

    def test_35_release_decision_gate_rejects_unsigned(self):
        m = self._manifest()
        with self.assertRaises(rm.ReleaseError):
            rm.record_release(m, decision=qg.RELEASE,
                              session_id=self.session)

    # -------------------------------------- independent-audit regression
    def test_36_release_id_path_escape_rejected(self):
        for rid in ("../../ESCAPED", "/tmp/absolute", "bad id"):
            with self.subTest(rid=rid):
                with self.assertRaises(rm.ReleaseError):
                    rm.build_manifest(PROJECT, ART, self._report(qg.RELEASE),
                                      qg.RELEASE, "local", release_id=rid)
        self.assertFalse((self.root / "ESCAPED.bin").exists())
        # A ledger snapshot path that escapes data/ is also refused.
        m = self._signed()
        self._record(m)
        data = json.loads(rm._STORE.read_text())
        for row in data["releases"]:
            if row["id"] == m["release_id"]:
                row["snapshot_path"] = "release_artifacts/../../ESCAPED.bin"
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(rm.ReleaseError):
            rm.rollback_target(PROJECT, "local", m["release_id"] + "-x")

    def test_37_consumed_approval_cannot_be_rebought(self):
        self._policy(per_release_usd=10, daily_usd=10, paid_channel=1.0)
        args = (PROJECT, "rel-once", "a" * 64, ["paid-local"], self.session)
        token = gov.request_release_approval(
            *args, evidence_sha256="b" * 64)["confirm_token"]
        gov.consume_release_approval(token, PROJECT, self.session,
                                     "rel-once", "a" * 64,
                                     expected_evidence_sha256="b" * 64)
        self.assertEqual(gov.spent_today(), 1.0)
        with self.assertRaises(gov.GovernanceError) as ctx:
            gov.request_release_approval(
                *args, evidence_sha256="b" * 64)
        self.assertIn("release-already-approved", str(ctx.exception))
        self.assertEqual(gov.spent_today(), 1.0)

    def test_38_critical_finding_cannot_be_downgraded(self):
        report = self._report(qg.RELEASE)
        report["findings"] = [{"severity": qg.CRITICAL, "code": "crit-x",
                               "status": qg.FAIL}]
        self.assertEqual(qg.gate(report)["decision"], qg.RELEASE)
        with self.assertRaises(rm.ReleaseError):
            rm.build_manifest(PROJECT, ART, report, qg.RELEASE, "local")
        m = self._manifest()
        m["findings"] = report["findings"]
        m["manifest_sha256"] = rm._decision_fingerprint(rm._body(m))
        self.assertEqual(rm.verify_manifest(m, PROJECT)["status"], "BLOCKED")

    def test_39_absent_rollback_destination_rejected(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        install_quality_fixture(PROJECT, ART)
        second = self._signed()
        self._record(second)
        self.artifact.unlink()
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.execute_rollback(PROJECT, "local", second["release_id"],
                                self.session)
        self.assertIn("rollback-destination-not-found", str(ctx.exception))

    def test_40_concurrent_rollbacks_different_targets_one_winner(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        self.artifact.write_text("third\n", encoding="utf-8")
        self._write_evidence("ev3\n")
        third = self._signed()
        self._record(third)
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_rollback_worker,
                 args=(str(self.root), self.session,
                       second["release_id"] if i % 2 else
                       third["release_id"], queue)) for i in range(4)]
        for p in procs:
            p.start()
        out = [queue.get(timeout=60) for _ in procs]
        for p in procs:
            p.join(timeout=60)
        self.assertEqual(out.count("ok"), 1, out)
        self.assertEqual(len(rm.list_rollback_records(PROJECT)), 1)

    # ------------------------------- second independent-audit regression
    def test_41_session_rotation_cannot_rebuy_approval(self):
        self._policy(per_release_usd=10, daily_usd=10, paid_channel=1.0)
        args = (PROJECT, "rel-once", "a" * 64, ["paid-local"], self.session)
        token = gov.request_release_approval(
            *args, evidence_sha256="b" * 64)["confirm_token"]
        gov.consume_release_approval(token, PROJECT, self.session,
                                     "rel-once", "a" * 64,
                                     expected_evidence_sha256="b" * 64)
        other = self._session("rotated")
        with self.assertRaises(gov.GovernanceError) as ctx:
            gov.request_release_approval(PROJECT, "rel-once", "a" * 64,
                                         ["paid-local"], other,
                                         evidence_sha256="b" * 64)
        self.assertIn("release-already-approved", str(ctx.exception))
        self.assertEqual(gov.spent_today(), 1.0)

    def test_42_channel_reorder_cannot_rebuy_approval(self):
        self._policy(per_release_usd=10, daily_usd=10, paid_channel=1.0)
        token = gov.request_release_approval(
            PROJECT, "rel-once", "a" * 64, ["paid-local"], self.session,
            evidence_sha256="b" * 64)["confirm_token"]
        gov.consume_release_approval(token, PROJECT, self.session,
                                     "rel-once", "a" * 64,
                                     expected_evidence_sha256="b" * 64)
        with self.assertRaises(gov.GovernanceError):
            gov.request_release_approval(
                PROJECT, "rel-once", "a" * 64, ["paid-local", "local"],
                self.session, evidence_sha256="b" * 64)
        self.assertEqual(gov.spent_today(), 1.0)

    def test_43_forged_critical_findings_cannot_be_signed(self):
        m = self._manifest()
        self._token(m)
        m["critical_findings"] = ["crit-claimed"]
        m["high_findings"] = ["high-claimed"]
        m["manifest_sha256"] = rm._decision_fingerprint(rm._body(m))
        with self.assertRaises(rm.ReleaseError):
            self._sign(m)

    def test_44_explicit_artifact_override_stays_contained(self):
        m = self._manifest()
        outside = self.root / "outside-artifact.txt"
        outside.write_bytes(self.artifact.read_bytes())
        result = rm.verify_manifest(m, PROJECT, artifact_path=outside)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any(c["name"] == "artifact-sha256" and
                            c["status"] != "PASS" for c in result["checks"]))

    def _rollback_crash_setup(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        script = self.root / "rb_child.py"
        script.write_text('''import os
from pathlib import Path
import core.config as c
import core.panelauth as pa, time
from core import release_manifest as rm
root = Path(os.environ["AF_P09_ROOT"])
c.PROJECT_ROOT = root
c.PROJECTS_DIR = root / "projects"
rm._STORE = root / "data" / "release_ledger.json"
os.environ["AF_RELEASE_PUBLIC_KEY"] = str(root / "pub.pem")
s = os.environ["AF_P09_SESSION"]
pa._sessions[s] = {"exp": time.time()+86400, "csrf": "c",
                   "created": time.time()}
rm.execute_rollback("p09", "local", os.environ["AF_CURRENT_ID"], s)
''', encoding="utf-8")
        child = subprocess.run([sys.executable, str(script)], env=dict(
            self.env, AF_P09_ROOT=str(self.root),
            AF_P09_SESSION=self.session,
            AF_CURRENT_ID=second["release_id"],
            AF_P09_CRASH_AT="before-rollback-record"),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        return first, second

    def test_45_recovery_then_execute_again_rejected(self):
        first, second = self._rollback_crash_setup()
        recovered = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(len(recovered), 1)
        self.assertIn(recovered[0]["result"], ("PASS", "REVERSED", "NOT_APPLIED"))
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.execute_rollback(PROJECT, "local", second["release_id"],
                                self.session)
        self.assertIn("rollback-already-executed", str(ctx.exception))

    def test_46_expired_marker_cannot_revert_successful_rollback(self):
        first, second = self._rollback_crash_setup()
        data = json.loads(rm._STORE.read_text())
        for row in data["pending"]:
            if row.get("kind") == "rollback":
                row["expires"] = time.time() - 1
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        rm.execute_rollback(PROJECT, "local", second["release_id"],
                            self.session)
        self.assertEqual(self.artifact.read_text(), "real deliverable content\n")
        recovered = rm.recover_rollback(PROJECT, self.session)
        self.assertTrue(all(r["result"] != "PASS" for r in recovered),
                        recovered)
        self.assertEqual(self.artifact.read_text(), "real deliverable content\n")

    def test_47_only_one_live_reservation_per_release_subject(self):
        self._policy(per_release_usd=10, daily_usd=10, paid_channel=1.0)
        first = gov.request_release_approval(
            PROJECT, "rel-once", "a" * 64, ["paid-local"], self.session,
            evidence_sha256="b" * 64)
        second = gov.request_release_approval(
            PROJECT, "rel-once", "a" * 64, ["paid-local", "local"],
            self.session, evidence_sha256="b" * 64)
        self.assertEqual(second["confirm_token"], first["confirm_token"])
        self.assertEqual(len([r for r in gov.reservations(PROJECT)
                              if r["state"] == "RESERVED"]), 1)
        gov.consume_release_approval(first["confirm_token"], PROJECT,
                                     self.session, "rel-once", "a" * 64,
                                     expected_evidence_sha256="b" * 64)
        with self.assertRaises(gov.GovernanceError):
            gov.request_release_approval(
                PROJECT, "rel-once", "a" * 64, ["paid-local"], self.session,
                evidence_sha256="b" * 64)
        self.assertEqual(gov.spent_today(), 1.0)

    def test_48_two_crashed_rollbacks_yield_one_pass_recovery(self):
        first, second = self._rollback_crash_setup()
        data = json.loads(rm._STORE.read_text())
        for row in data["pending"]:
            if row.get("kind") == "rollback":
                row["expires"] = time.time() - 1
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        script = self.root / "rb_child2.py"
        script.write_text('''import os
from pathlib import Path
import core.config as c
import core.panelauth as pa, time
from core import release_manifest as rm
root = Path(os.environ["AF_P09_ROOT"])
c.PROJECT_ROOT = root
c.PROJECTS_DIR = root / "projects"
rm._STORE = root / "data" / "release_ledger.json"
os.environ["AF_RELEASE_PUBLIC_KEY"] = str(root / "pub.pem")
s = os.environ["AF_P09_SESSION"]
pa._sessions[s] = {"exp": time.time()+86400, "csrf": "c",
                   "created": time.time()}
rm.execute_rollback("p09", "local", os.environ["AF_CURRENT_ID"], s)
''', encoding="utf-8")
        child = subprocess.run([sys.executable, str(script)], env=dict(
            self.env, AF_P09_ROOT=str(self.root),
            AF_P09_SESSION=self.session,
            AF_CURRENT_ID=second["release_id"],
            AF_P09_CRASH_AT="before-rollback-record"),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        recovered = rm.recover_rollback(PROJECT, self.session)
        passes = [r for r in recovered if r["result"] in ("PASS", "REVERSED")]
        self.assertEqual(len(passes), 1, recovered)

    def test_49_skipped_critical_does_not_block_release(self):
        report = self._report(qg.RELEASE)
        report["findings"] = [{"severity": qg.CRITICAL, "code": "skip-crit",
                               "status": qg.SKIPPED}]
        m = rm.build_manifest(PROJECT, ART, report, qg.RELEASE, "local")
        self.assertEqual(m["critical_findings"], [])
        self.assertEqual(rm.verify_manifest(m, PROJECT)["status"], "PASS")

    # ------------------------------------------ R1 / R2 integrity races
    def _race(self, op_worker, op_args, mutate_kind, stage):
        barrier_dir = _barrier_dir(self.root, stage)
        queue = multiprocessing.Queue()
        p1 = multiprocessing.Process(target=op_worker,
                                     args=op_args + (str(barrier_dir), queue))
        p2 = multiprocessing.Process(target=_mutate_worker,
                                     args=(str(self.root), str(barrier_dir),
                                           queue, mutate_kind))
        p1.start()
        p2.start()
        out = [queue.get(timeout=60) for _ in range(2)]
        p1.join(timeout=60)
        p2.join(timeout=60)
        return out

    def test_50_artifact_mutated_after_verify_before_snapshot(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        out = self._race(_release_race_worker,
                         (str(self.root), self.session,
                          "release-lock-acquired"), "artifact",
                         "artifact-window")
        self.assertIn("mutated", out)
        self.assertTrue(any("artifact-changed-in-window" in o or
                            "manifest-revalidation-failed" in o
                            for o in out), out)
        self.assertEqual(rm.list_release_records(PROJECT), [])
        self.assertEqual(len([p for p in rm._load()["pending"]
                              if p["state"] == "FAILED"]), 1)

    def test_51_evidence_mutated_in_same_window(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        out = self._race(_release_race_worker,
                         (str(self.root), self.session,
                          "release-lock-acquired"), "evidence",
                         "evidence-window")
        self.assertTrue(any("evidence-changed-in-window" in o or
                            "manifest-revalidation-failed" in o
                            for o in out), out)
        self.assertEqual(rm.list_release_records(PROJECT), [])

    def test_52_snapshot_mutated_before_record_rejected(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        out = self._race(_release_race_worker,
                         (str(self.root), self.session,
                          "snapshot-recheck"), "snapshot",
                         "snapshot-window")
        self.assertTrue(any("snapshot-hash-mismatch" in o for o in out), out)
        self.assertEqual(rm.list_release_records(PROJECT), [])

    def test_53_snapshot_must_match_signed_manifest_hash(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        entry = rm.get_release_record(PROJECT, first["release_id"])
        snap = rm._STORE.parent / entry["snapshot_path"]
        snap.write_bytes(b"MUTATED-SNAPSHOT")
        data = json.loads(rm._STORE.read_text())
        for row in data["releases"]:
            if row["id"] == first["release_id"]:
                row["snapshot_sha256"] = rm._sha(snap)
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.rollback_target(PROJECT, "local", second["release_id"])
        self.assertIn("rollback-target-tampered", str(ctx.exception))

    def test_54_snapshot_mutated_between_resolution_and_restore(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        out = self._race(_rollback_race_worker,
                         (str(self.root), self.session,
                          second["release_id"], "rollback-target-resolved"),
                         "snapshot", "rollback-snapshot-window")
        self.assertTrue(any("rollback-target-tampered" in o for o in out),
                        out)
        self.assertEqual(len(rm.list_rollback_records(PROJECT)), 0)

    def test_55_destination_mutated_after_restore_rejected(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        out = self._race(_rollback_race_worker,
                         (str(self.root), self.session,
                          second["release_id"],
                          "rollback-restored-before-verify"), "destination",
                         "rollback-destination-window")
        self.assertTrue(any("rollback-restore-hash-mismatch" in o
                            for o in out), out)
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)
        self.assertEqual(len([p for p in rm._load()["pending"]
                              if p["state"] == "FAILED"]), 1)
        recovered = rm.recover_rollback(PROJECT, self.session)
        # Independently modified bytes are neither PASS nor overwritten.
        self.assertEqual(recovered[0]["result"], "CONFLICT")
        self.assertEqual(recovered[0]["destination_state"], "CONFLICT")
        self.assertEqual(self.artifact.read_text(), "MUTATED-DESTINATION\n")

    def test_56_crash_after_restore_recovery_never_passes_bad_bytes(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        script = self.root / "rb_crash_child.py"
        script.write_text('''import os
from pathlib import Path
import core.config as c
import core.panelauth as pa, time
from core import release_manifest as rm
root = Path(os.environ["AF_P09_ROOT"])
c.PROJECT_ROOT = root
c.PROJECTS_DIR = root / "projects"
rm._STORE = root / "data" / "release_ledger.json"
os.environ["AF_RELEASE_PUBLIC_KEY"] = str(root / "pub.pem")
s = os.environ["AF_P09_SESSION"]
pa._sessions[s] = {"exp": time.time()+86400, "csrf": "c",
                   "created": time.time()}
rm.execute_rollback("p09", "local", os.environ["AF_CURRENT_ID"], s)
''', encoding="utf-8")
        child = subprocess.run([sys.executable, str(script)], env=dict(
            self.env, AF_P09_ROOT=str(self.root),
            AF_P09_SESSION=self.session,
            AF_CURRENT_ID=second["release_id"],
            AF_P09_CRASH_AT="after-restore-before-verify"),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        # Mutate the restored destination so recovery must reject bad bytes.
        self.artifact.write_text("BAD-BYTES\n", encoding="utf-8")
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)
        recovered = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(recovered[0]["result"], "CONFLICT")
        self.assertEqual(recovered[0]["destination_state"], "CONFLICT")
        self.assertEqual(self.artifact.read_text(), "BAD-BYTES\n")
        self.assertEqual([p["state"] for p in rm._load()["pending"]
                          if p["kind"] == "rollback"], ["CONFLICT"])

    def test_58_snapshot_mutated_at_commit_retracts_release(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        out = self._race(_release_race_worker,
                         (str(self.root), self.session, "release-commit"),
                         "snapshot", "release-commit-window")
        self.assertIn("mutated", out)
        self.assertTrue(any("snapshot-hash-mismatch-after-commit" in o
                            for o in out), out)
        self.assertEqual(rm.list_release_records(PROJECT), [])

    def test_59_evidence_snapshot_mutated_at_commit_retracts_release(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        out = self._race(_release_race_worker,
                         (str(self.root), self.session, "release-commit"),
                         "evidence_snapshot", "evidence-commit-window")
        self.assertTrue(any("snapshot-hash-mismatch-after-commit" in o
                            for o in out), out)
        self.assertEqual(rm.list_release_records(PROJECT), [])

    def test_60_destination_mutated_at_commit_retracts_rollback(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        out = self._race(_rollback_race_worker,
                         (str(self.root), self.session,
                          second["release_id"], "rollback-commit"),
                         "destination", "rollback-commit-window")
        self.assertTrue(any("rollback-restore-hash-mismatch-after-commit"
                            in o for o in out), out)
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)
        self.assertEqual(len([p for p in rm._load()["pending"]
                              if p["state"] == "FAILED"]), 1)

    def test_61_save_failure_never_leaves_successful_release(self):
        m = self._signed()
        calls = {"n": 0}
        real_save = rm._save

        def flaky_save(data):
            calls["n"] += 1
            if calls["n"] == 2:        # the commit write
                raise OSError("simulated ENOSPC at commit")
            return real_save(data)

        with mock.patch.object(rm, "_save", side_effect=flaky_save):
            with self.assertRaises(OSError):
                rm.record_release(m, decision=qg.RELEASE,
                                  session_id=self.session)
        self.assertEqual(rm.list_release_records(PROJECT), [])

    def test_62_same_length_evidence_snapshot_tamper_rejected(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        entry = rm.get_release_record(PROJECT, first["release_id"])
        snap = rm._STORE.parent / entry["evidence_snapshot_path"]
        original = snap.read_bytes()
        snap.write_bytes(b"X" * len(original))   # same length, different bytes
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.rollback_target(PROJECT, "local", second["release_id"])
        self.assertIn("rollback-target-evidence-tampered", str(ctx.exception))

    def test_64_snapshot_mutated_after_commit_retracts_release(self):
        m = self._signed()
        (self.root / "manifest.json").write_text(json.dumps(m),
                                                  encoding="utf-8")
        out = self._race(_release_race_worker,
                         (str(self.root), self.session,
                          "release-post-commit"), "snapshot",
                         "release-post-commit-window")
        self.assertTrue(any("snapshot-hash-mismatch-after-commit" in o
                            for o in out), out)
        self.assertEqual(rm.list_release_records(PROJECT), [])

    def test_65_destination_mutated_after_commit_retracts_rollback(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        out = self._race(_rollback_race_worker,
                         (str(self.root), self.session,
                          second["release_id"], "rollback-post-commit"),
                         "destination", "rollback-post-commit-window")
        self.assertTrue(any("rollback-restore-hash-mismatch-after-commit"
                            in o for o in out), out)
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)

    # -------------------------------------------------- R3 destination race
    def test_67_destination_mutated_before_restore_conflict(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        out = self._race(_rollback_race_worker,
                         (str(self.root), self.session,
                          second["release_id"], "rollback-before-restore"),
                         "destination", "r3-before-restore")
        self.assertTrue(any("rollback-destination-conflict-before-restore"
                            in o for o in out), out)
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)
        self.assertEqual(self.artifact.read_text(), "MUTATED-DESTINATION\n")
        pending = [p for p in rm._load()["pending"]
                   if p["kind"] == "rollback"]
        self.assertEqual(pending[0]["state"], "CONFLICT")
        evidence = pending[0]["conflict"]
        self.assertEqual(evidence["expected_sha256"], rm._bytes_sha(
            b"second\n"))
        self.assertEqual(evidence["observed_sha256"], rm._bytes_sha(
            b"MUTATED-DESTINATION\n"))
        recovered = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(recovered[0]["result"], "CONFLICT")
        self.assertEqual(recovered[0]["destination_state"], "CONFLICT")
        self.assertEqual(self.artifact.read_text(), "MUTATED-DESTINATION\n")

    def _crash_rollback_child(self, crash_at, current_id):
        script = self.root / ("rb_%s_child.py" % crash_at.replace("-", "_"))
        script.write_text('''import os
from pathlib import Path
import core.config as c
import core.panelauth as pa, time
from core import release_manifest as rm
root = Path(os.environ["AF_P09_ROOT"])
c.PROJECT_ROOT = root
c.PROJECTS_DIR = root / "projects"
rm._STORE = root / "data" / "release_ledger.json"
os.environ["AF_RELEASE_PUBLIC_KEY"] = str(root / "pub.pem")
s = os.environ["AF_P09_SESSION"]
pa._sessions[s] = {"exp": time.time()+86400, "csrf": "c",
                   "created": time.time()}
rm.execute_rollback("p09", "local", os.environ["AF_CURRENT_ID"], s)
''', encoding="utf-8")
        return subprocess.run([sys.executable, str(script)], env=dict(
            self.env, AF_P09_ROOT=str(self.root),
            AF_P09_SESSION=self.session, AF_CURRENT_ID=current_id,
            AF_P09_CRASH_AT=crash_at), capture_output=True, text=True,
            timeout=60)

    def test_68_crash_before_restore_then_external_change_is_safe(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        child = self._crash_rollback_child("before-restore",
                                          second["release_id"])
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)
        # External writer changes the destination after the crash.
        self.artifact.write_text("THIRD-PARTY\n", encoding="utf-8")
        recovered = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(recovered[0]["result"], "CONFLICT")
        self.assertEqual(recovered[0]["destination_state"], "CONFLICT")
        self.assertEqual(self.artifact.read_text(), "THIRD-PARTY\n")

    def test_69_crash_before_restore_no_external_change_recovers(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        child = self._crash_rollback_child("before-restore",
                                          second["release_id"])
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        recovered = rm.recover_rollback(PROJECT, self.session)
        self.assertIn(recovered[0]["result"], ("PASS", "REVERSED", "NOT_APPLIED"))
        self.assertEqual(recovered[0]["destination_state"], "ORIGINAL_BACKUP")
        self.assertEqual(self.artifact.read_text(), "second\n")

    def test_70_uncontended_rollback_success_classifies_post_restore(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        child = self._crash_rollback_child("before-rollback-record",
                                          second["release_id"])
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        recovered = rm.recover_rollback(PROJECT, self.session)
        self.assertIn(recovered[0]["result"], ("PASS", "REVERSED", "NOT_APPLIED"))
        self.assertEqual(recovered[0]["destination_state"], "POST_RESTORE")
        self.assertEqual(self.artifact.read_text(), "second\n")

    def test_71_uncontended_rollback_success_is_byte_exact(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        entry = rm.execute_rollback(PROJECT, "local", second["release_id"],
                                    self.session)
        self.assertEqual(entry["result"], "PASS")
        self.assertEqual(entry["restored_sha256"], first["artifact_sha256"])
        self.assertEqual(rm._sha(self.artifact), first["artifact_sha256"])

    def test_72_conflict_is_terminal_and_never_upgraded(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        out = self._race(_rollback_race_worker,
                         (str(self.root), self.session,
                          second["release_id"], "rollback-before-restore"),
                         "destination", "r3-conflict-terminal")
        self.assertTrue(any("conflict-before-restore" in o for o in out), out)
        first_recovery = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(first_recovery[0]["result"], "CONFLICT")
        # An independent writer later makes bytes look like the target.
        self.artifact.write_text("real deliverable content\n", encoding="utf-8")
        second_recovery = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(second_recovery, [])
        self.assertEqual(self.artifact.read_text(),
                         "real deliverable content\n")
        rows = [r for r in rm.list_rollback_records(PROJECT)
                if r.get("result") == "PASS"]
        self.assertEqual(rows, [])
        self.assertEqual([p["state"] for p in rm._load()["pending"]
                          if p["kind"] == "rollback"], ["CONFLICT_CLOSED"])

    def test_73_only_newest_pending_marker_is_recovered(self):
        a = self._signed()
        self._record(a)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        b = self._signed()
        self._record(b)
        self.artifact.write_text("third\n", encoding="utf-8")
        self._write_evidence("ev3\n")
        c = self._signed()
        self._record(c)
        child = self._crash_rollback_child("before-rollback-record",
                                          c["release_id"])
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        data = json.loads(rm._STORE.read_text())
        for row in data["pending"]:
            if row.get("kind") == "rollback":
                row["expires"] = time.time() - 1
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        child2 = self._crash_rollback_child("before-rollback-record",
                                           c["release_id"])
        self.assertEqual(child2.returncode, 97, child2.stderr[:2000])
        recovered = rm.recover_rollback(PROJECT, self.session)
        passes = [r for r in recovered if r["result"] in ("PASS", "REVERSED")]
        self.assertEqual(len(passes), 1, recovered)
        # The stale first marker must not restore its older backup ("third").
        self.assertEqual(self.artifact.read_text(), "second\n")

    def test_74_destination_mutation_after_verification_conflicts(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        out = self._race(_rollback_race_worker,
                         (str(self.root), self.session,
                          second["release_id"],
                          "rollback-destination-verified"),
                         "destination", "r3-verified-seam")
        self.assertIn("mutated", out)
        self.assertTrue(any("rollback-destination-conflict-before-restore"
                            in o for o in out), out)
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)
        self.assertEqual(self.artifact.read_text(), "MUTATED-DESTINATION\n")
        pending = [p for p in rm._load()["pending"]
                   if p["kind"] == "rollback"][0]
        self.assertEqual(pending["state"], "CONFLICT")
        self.assertEqual(pending["conflict"]["reason"],
                         "identity-changed-before-restore")

    def test_75_same_inode_same_size_mtime_spoof_is_detected(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        out = self._race(_rollback_race_worker,
                         (str(self.root), self.session,
                          second["release_id"], "rollback-final-content-check"),
                         "destination_same_ident", "r3-spoof-ident")
        self.assertTrue(any("rollback-destination-conflict-before-restore"
                            in o for o in out), out)
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)
        self.assertEqual(self.artifact.read_bytes(), b"RACEDX\n")
        pending = [p for p in rm._load()["pending"]
                   if p["kind"] == "rollback"][0]
        self.assertEqual(pending["conflict"]["reason"],
                         "content-changed-before-restore")

    # -------------------------------------------------- R4 destination lock
    def test_76_cooperating_writer_serializes_with_rollback(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        marker = self.root / "writer-held"
        barrier = _barrier_dir(self.root, "r4-lock-order")
        queue = multiprocessing.Queue()
        writer = multiprocessing.Process(
            target=_lock_holding_writer,
            args=(str(self.root), str(marker), str(barrier), queue))
        worker = multiprocessing.Process(
            target=_rollback_lock_worker,
            args=(str(self.root), self.session, second["release_id"],
                  str(marker), queue))
        writer.start()
        self.assertEqual(queue.get(timeout=60), "acquired")
        worker.start()
        self.assertEqual(queue.get(timeout=60), "started")
        _signal_barrier(barrier, lambda: None)
        out = [queue.get(timeout=60) for _ in range(3)]
        worker.join(timeout=60)
        writer.join(timeout=60)
        self.assertIn("marker:False", out, out)   # lock was held until release
        self.assertIn("ok", out, out)
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 1)
        self.assertEqual(rm._sha(self.artifact), first["artifact_sha256"])

    def test_77_uncooperative_writer_racing_recovery_conflicts(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        child = self._crash_rollback_child("before-rollback-record",
                                          second["release_id"])
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        barrier = _barrier_dir(self.root, "r4-recovery-race")
        queue = multiprocessing.Queue()
        recoverer = multiprocessing.Process(
            target=_recovery_race_worker,
            args=(str(self.root), self.session, str(barrier), queue))
        mutator = multiprocessing.Process(
            target=_mutate_worker,
            args=(str(self.root), str(barrier), queue, "destination"))
        recoverer.start()
        mutator.start()
        out = [queue.get(timeout=60) for _ in range(2)]
        recoverer.join(timeout=60)
        mutator.join(timeout=60)
        self.assertTrue(any("ok:CONFLICT" in o for o in out), out)
        self.assertEqual(self.artifact.read_text(), "MUTATED-DESTINATION\n")
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)

    def _crash_recovery_child(self, crash_at):
        script = self.root / ("rb_recover_%s.py" % crash_at.replace("-", "_"))
        script.write_text('''import os
from pathlib import Path
import core.config as c
import core.panelauth as pa, time
from core import release_manifest as rm
root = Path(os.environ["AF_P09_ROOT"])
c.PROJECT_ROOT = root
c.PROJECTS_DIR = root / "projects"
rm._STORE = root / "data" / "release_ledger.json"
os.environ["AF_RELEASE_PUBLIC_KEY"] = str(root / "pub.pem")
s = os.environ["AF_P09_SESSION"]
pa._sessions[s] = {"exp": time.time()+86400, "csrf": "c",
                   "created": time.time()}
rm.recover_rollback("p09", s)
''', encoding="utf-8")
        return subprocess.run([sys.executable, str(script)], env=dict(
            self.env, AF_P09_ROOT=str(self.root),
            AF_P09_SESSION=self.session, AF_P09_CRASH_AT=crash_at),
            capture_output=True, text=True, timeout=60)

    def test_78_crash_during_recovery_releases_lock_and_recovers(self):
        first = self._signed()
        self._record(first)
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        child = self._crash_rollback_child("before-rollback-record",
                                          second["release_id"])
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        crashed = self._crash_recovery_child("during-recovery")
        self.assertEqual(crashed.returncode, 97, crashed.stderr[:2000])
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)
        # A fresh process reacquires the OS-released destination lock.
        rows = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["result"], "REVERSED")
        self.assertEqual(rows[0]["destination_state"], "POST_RESTORE")
        self.assertEqual(self.artifact.read_text(), "second\n")

    def test_79_lock_file_is_stable_and_scoped_per_destination(self):
        dest = rm._contained_path(PROJECT, ART)
        p1 = rm._destination_lock_path(dest)
        p2 = rm._destination_lock_path(dest)
        self.assertEqual(p1, p2)
        self.assertTrue(str(p1).startswith(str(rm._STORE.parent)))
        # The public context manager is usable by external cooperating writers.
        with rm.destination_lock(PROJECT, ART):
            self.assertTrue(p1.exists())
        with rm.destination_lock(PROJECT, ART):
            pass

    def test_66_successful_paths_are_byte_for_byte_identical(self):
        m = self._signed()
        entry = self._record(m)
        snap = rm._STORE.parent / entry["snapshot_path"]
        self.assertEqual(entry["snapshot_sha256"], m["artifact_sha256"])
        self.assertEqual(rm._sha(snap), m["artifact_sha256"])
        ev_snap = rm._STORE.parent / entry["evidence_snapshot_path"]
        self.assertEqual(rm._sha(ev_snap), m["evidence"]["sha256"])
        self.artifact.write_text("second\n", encoding="utf-8")
        self._write_evidence("ev2\n")
        second = self._signed()
        self._record(second)
        rb = rm.execute_rollback(PROJECT, "local", second["release_id"],
                                 self.session)
        self.assertEqual(rb["restored_sha256"], m["artifact_sha256"])
        self.assertEqual(rm._sha(self.artifact), m["artifact_sha256"])


if __name__ == "__main__":
    unittest.main()
