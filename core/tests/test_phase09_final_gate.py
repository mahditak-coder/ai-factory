"""Phase 09 final gate — R4..R11 real adversarial regressions."""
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
from core import release_center, release_governance as gov
from core import release_manifest as rm
from core.tests import install_quality_fixture, trusted_session
from core.tests.test_phase09_release_governance import (
    PROJECT, ART, EV, _barrier_dir, _child_session, _repoint,
    _signal_barrier, _wait_barrier)


def _fg_recovery_worker(root, session, hook, barrier, queue):
    _repoint(root)
    s = _child_session(session)
    rm._HOOKS[hook] = lambda: _wait_barrier(Path(barrier))
    try:
        rows = rm.recover_rollback(PROJECT, s)
        queue.put("ok:" + (rows[0]["result"] if rows else "none"))
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__)


def _fg_claim_worker(root, key, record, session, queue):
    _repoint(root)
    _child_session(session)
    try:
        gov.claim_delivery(key, record)
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("reject:" + type(exc).__name__)


class FinalGateTest(unittest.TestCase):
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
        self.artifact.write_text("first\n", encoding="utf-8")
        self.evidence = d / EV
        self.evidence.write_text("evidence-one\n", encoding="utf-8")
        install_quality_fixture(self.project if hasattr(self, "project") else PROJECT, ART)
        self.key, self.pub = self.root / "key.pem", self.root / "pub.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA",
                        "-pkeyopt", "rsa_keygen_bits:2048", "-out",
                        str(self.key)], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", str(self.key), "-pubout",
                        "-out", str(self.pub)], check=True, capture_output=True)
        self.env = dict(os.environ, AF_P09_KEY=str(self.key),
                        AF_RELEASE_PUBLIC_KEY=str(self.pub),
                        PYTHONPATH=str(Path(__file__).resolve().parents[2]))
        os.environ[rm.PUBLIC_KEY_ENV] = str(self.pub)

    def tearDown(self):
        os.environ.pop(rm.PUBLIC_KEY_ENV, None)
        rm._HOOKS.clear()

    # ------------------------------------------------------------- helpers
    def _report(self):
        return {"decision": qg.RELEASE, "reasons": [], "findings": [],
                "quality_score": 90.0, "producer": "canonical",
                "provenance": {"tool": "test"}, "evidence_path": EV}

    def _signed(self):
        install_quality_fixture(PROJECT, ART)
        m = rm.build_release_manifest(PROJECT, ART, "local")
        token = gov.request_release_approval(
            PROJECT, m["release_id"], m["artifact_sha256"], ["local"],
            self.session, version=m["version"], decision=qg.RELEASE,
            channel="local", evidence_sha256=m["evidence"]["sha256"]
        )["confirm_token"]
        rm.bind_approval(m, token)
        gov.consume_release_approval(
            token, PROJECT, self.session, m["release_id"],
            m["artifact_sha256"],
            expected_evidence_sha256=m["evidence"]["sha256"])
        with mock.patch.dict(os.environ, {"AF_P09_KEY": str(self.key)}):
            return rm.sign_manifest(m, key_path_env="AF_P09_KEY",
                                    session_id=self.session,
                                    public_key_path=str(self.pub))

    def _record(self, m=None):
        return rm.record_release(m or self._signed(), decision=qg.RELEASE,
                                 session_id=self.session)

    def _releases(self, count):
        out = []
        for i in range(count):
            if i:
                self.artifact.write_text("rev%s\n" % i, encoding="utf-8")
                self.evidence.write_text("evidence-%s\n" % i,
                                         encoding="utf-8")
            out.append(self._record(self._signed()))
        return out

    def _crash_child(self, stage, current_id):
        script = self.root / ("fg_child_%s.py" % stage.replace("-", "_"))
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
            self.env, AF_P09_ROOT=str(self.root), AF_P09_SESSION=self.session,
            AF_CURRENT_ID=current_id, AF_P09_CRASH_AT=stage),
            capture_output=True, text=True, timeout=60)

    def _recovery_child(self, stage):
        script = self.root / ("fg_rec_%s.py" % stage.replace("-", "_"))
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
            self.env, AF_P09_ROOT=str(self.root), AF_P09_SESSION=self.session,
            AF_P09_CRASH_AT=stage), capture_output=True, text=True, timeout=60)

    def _race(self, worker, args, hook, kind, stage):
        barrier = _barrier_dir(self.root, stage)
        q = multiprocessing.Queue()
        p1 = multiprocessing.Process(target=worker,
                                     args=args + (hook, str(barrier), q))
        from core.tests.test_phase09_release_governance import _mutate_worker
        p2 = multiprocessing.Process(target=_mutate_worker,
                                     args=(str(self.root), str(barrier), q,
                                           kind))
        p1.start(); p2.start()
        out = [q.get(timeout=60) for _ in range(2)]
        p1.join(timeout=60); p2.join(timeout=60)
        return out

    # ------------------------------------------------------------------ R4
    def test_r4_replace_boundary_rollback_fails_closed(self):
        from core.tests.test_phase09_release_governance import \
            _rollback_race_worker
        a, b = self._releases(2)
        out = self._race(_rollback_race_worker,
                         (str(self.root), self.session, b["id"]),
                         "rollback-before-replace", "destination",
                         "r4-replace-boundary")
        self.assertTrue(any("conflict" in o.lower() for o in out), out)
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("result") == "PASS"]), 0)
        self.assertEqual(self.artifact.read_text(), "MUTATED-DESTINATION\n")

    def test_r4_replace_boundary_recovery_fails_closed(self):
        a, b = self._releases(2)
        child = self._crash_child("before-rollback-record", b["id"])
        self.assertEqual(child.returncode, 97, child.stderr[:2000])

        out = self._race(_fg_recovery_worker, (str(self.root), self.session),
                         "recovery-before-replace", "destination",
                         "r4-recovery-boundary")
        self.assertTrue(any("ok:CONFLICT" in o for o in out), out)
        self.assertEqual(self.artifact.read_text(), "MUTATED-DESTINATION\n")

    # ------------------------------------------------------------------ R5
    def test_r5_caller_manifest_mutation_rejected(self):
        m = self._signed()
        holder = {"m": m}
        gate = threading.Event()

        def mutate():
            gate.wait(timeout=20)
            holder["m"]["channel"] = "downloads"
            holder["m"]["quality_decision"] = qg.HOLD

        thread = threading.Thread(target=mutate)
        thread.start()

        def release_gate():
            gate.set()
            thread.join(timeout=20)

        rm._HOOKS["release-lock-acquired"] = release_gate
        try:
            with self.assertRaises(rm.ReleaseError) as ctx:
                rm.record_release(holder["m"], decision=qg.RELEASE,
                                  session_id=self.session)
            self.assertIn("manifest-mutated-by-caller", str(ctx.exception))
        finally:
            rm._HOOKS.clear()
        self.assertEqual(rm.list_release_records(PROJECT), [])
        self.assertFalse(any(p.get("state") == "COMPLETED"
                             for p in rm._load()["pending"]))

    # ------------------------------------------------------------------ R6
    def test_r6_ledger_metadata_binding(self):
        a = self._record(self._signed())
        fields = ("channel", "version", "artifact_path", "artifact_sha256")
        for field in fields:
            with self.subTest(field=field):
                data = json.loads(rm._STORE.read_text())
                for row in data["releases"]:
                    row[field] = "tampered-" + field
                rm._STORE.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(rm.ReleaseError) as ctx:
                    rm.get_release_record(PROJECT, a["id"])
                self.assertIn("ledger-binding-", str(ctx.exception))
                self._restore_ledger(a, data)
        data = json.loads(rm._STORE.read_text())
        data["releases"][0]["id"] = "rel-transplanted"
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(rm.ReleaseError):
            rm.get_release_record(PROJECT, "rel-transplanted")

    def _restore_ledger(self, entry, tampered):
        data = json.loads(rm._STORE.read_text())
        for row, original in zip(data["releases"], [entry]):
            for key in ("channel", "version", "artifact_path",
                        "artifact_sha256"):
                row[key] = original[key]
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")

    def test_r6_cross_project_transplant_rejected(self):
        a = self._record(self._signed())
        data = json.loads(rm._STORE.read_text())
        data["releases"][0]["project"] = "another"
        data["releases"][0]["manifest"]["project"] = "another"
        rm._STORE.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(rm.ReleaseError):
            rm.get_release_record(PROJECT, a["id"])
        with self.assertRaises(rm.ReleaseError):
            rm.get_release_record("another", a["id"])

    # ------------------------------------------------------------------ R7
    def test_r7_predecessor_selection_and_rejections(self):
        a, b, c = self._releases(3)
        target = rm.rollback_target(PROJECT, "local", c["id"])
        self.assertEqual(target["id"], b["id"])
        with self.assertRaises(rm.ReleaseError) as ctx:
            rm.rollback_target(PROJECT, "local", b["id"])
        self.assertIn("rollback-current-not-latest", str(ctx.exception))
        for bad in ("unknown-id", a["id"]):
            with self.assertRaises(rm.ReleaseError):
                rm.rollback_target(PROJECT, "local", bad)
        with self.assertRaises(rm.ReleaseError):
            rm.rollback_target("other-project", "local", c["id"])
        with self.assertRaises(rm.ReleaseError):
            rm.rollback_target(PROJECT, "downloads", c["id"])

    # ------------------------------------------------------------------ R8
    def test_r8_canonical_key_ignores_supplied_key(self):
        a = self._record(self._signed())
        record = {"project": PROJECT, "release_id": a["id"],
                  "channel": "local", "destination": "host"}
        canonical = gov.channel_idempotency_key(
            PROJECT, a["id"], "local", "host")
        first = gov.claim_delivery("forged-key-one", record,
                                   session_id=self.session)
        self.assertEqual(first["id"], canonical)
        with self.assertRaises(gov.GovernanceError) as ctx:
            gov.claim_delivery("a-completely-different-key", record,
                               session_id=self.session)
        self.assertIn("delivery-already-claimed", str(ctx.exception))
        self.assertEqual(len(gov._load()["claims"]), 1)

    def test_r8_forged_and_nonexistent_rejected(self):
        a = self._record(self._signed())
        for record in (
            {"project": PROJECT, "release_id": a["id"], "channel": "downloads",
             "destination": "host"},
            {"project": PROJECT, "release_id": "missing-release",
             "channel": "local", "destination": "host"},
            {"project": "other", "release_id": a["id"], "channel": "local",
             "destination": "host"},
        ):
            with self.subTest(record=record):
                with self.assertRaises(gov.GovernanceError):
                    gov.claim_delivery("any-key", record,
                                       session_id=self.session)

    def test_r8_concurrent_and_distinct_destinations(self):
        a = self._record(self._signed())

        record = {"project": PROJECT, "release_id": a["id"],
                  "channel": "local", "destination": "host"}
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_fg_claim_worker, args=(
            str(self.root), "k%d" % i, dict(record), self.session, queue))
                 for i in range(4)]
        for p in procs:
            p.start()
        out = [queue.get(timeout=60) for _ in procs]
        for p in procs:
            p.join(timeout=60)
        self.assertEqual(out.count("ok"), 1, out)
        gov.claim_delivery("other", dict(record, destination="host2"))
        self.assertEqual(len(gov._load()["claims"]), 2)

    # ------------------------------------------------------------------ R9
    def test_r9_all_limits_revalidated_at_consume(self):
        def approval(cost=1.0):
            gov._CONFIG.write_text(json.dumps(gov._defaults()), encoding="utf-8")
            cfg = json.loads(gov._CONFIG.read_text())
            cfg["spending"].update(per_release_usd=10, daily_usd=10)
            cfg["channels"]["paid-local"] = {"cost_usd": cost,
                "cost_source": "operator-configured", "external": False}
            gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
            return gov.request_release_approval(
                PROJECT, "rel-r9", "a" * 64, ["paid-local"], self.session,
                version="1.0.0", decision=qg.RELEASE, channel="paid-local",
                evidence_sha256="b" * 64)["confirm_token"]

        for change, cost in (("per_release_usd", 0), ("daily_usd", 0),
                             ("cost", 5.0)):
            with self.subTest(change=change):
                token = approval()
                cfg = json.loads(gov._CONFIG.read_text())
                if change == "cost":
                    cfg["channels"]["paid-local"]["cost_usd"] = 5.0
                else:
                    cfg["spending"][change] = 0
                gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
                with self.assertRaises(gov.GovernanceError):
                    gov.consume_release_approval(token, PROJECT, self.session,
                        "rel-r9", "a" * 64,
                        expected_evidence_sha256="b" * 64)
                self.assertEqual(gov.spent_today(), 0.0)
                self.assertTrue(all(r["state"] != "RESERVED"
                                    for r in gov.reservations(PROJECT)))

    def test_r9_competing_reservation_blocks_consumption(self):
        cfg = json.loads(gov._CONFIG.read_text())
        cfg["spending"].update(per_release_usd=10, daily_usd=20)
        for name in ("paid-local", "paid-local2"):
            cfg["channels"][name] = {"cost_usd": 6.0,
                "cost_source": "operator-configured", "external": False}
        gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        t1 = gov.request_release_approval(PROJECT, "r1", "a" * 64,
            ["paid-local"], self.session, evidence_sha256="b" * 64
        )["confirm_token"]
        t2 = gov.request_release_approval(PROJECT, "r2", "a" * 64,
            ["paid-local2"], self.session, evidence_sha256="b" * 64
        )["confirm_token"]
        # Lower the daily limit so the other active reservation makes the
        # already-approved operation unaffordable at consumption time.
        cfg = json.loads(gov._CONFIG.read_text())
        cfg["spending"]["daily_usd"] = 8
        gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        with self.assertRaises(gov.GovernanceError):
            gov.consume_release_approval(t2, PROJECT, self.session, "r2",
                "a" * 64, expected_evidence_sha256="b" * 64)
        gov.consume_release_approval(t1, PROJECT, self.session, "r1", "a" * 64,
            expected_evidence_sha256="b" * 64)
        self.assertEqual(gov.spent_today(), 6.0)

    # ----------------------------------------------------------------- R10
    def test_r10_honest_recovery_outcomes(self):
        a, b = self._releases(2)
        # crash before restore -> safe abort, NOT_APPLIED
        child = self._crash_child("before-restore", b["id"])
        self.assertEqual(child.returncode, 97, child.stderr[:2000])
        rows = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(rows[0]["result"], "NOT_APPLIED")
        self.assertEqual(rows[0]["kind"], "rollback-recovery")
        self.assertEqual(self.artifact.read_text(), "rev1\n")
        # Fresh rollback crash after restore + crash DURING recovery:
        # the interrupted recovery must still resolve to a reversal, never
        # to a successful rollback record.
        child2 = self._crash_child("before-rollback-record", b["id"])
        self.assertEqual(child2.returncode, 97, child2.stderr[:2000])
        crashed = self._recovery_child("during-recovery")
        self.assertEqual(crashed.returncode, 97, crashed.stderr[:2000])
        rows = rm.recover_rollback(PROJECT, self.session)
        self.assertEqual(rows[0]["result"], "REVERSED")
        self.assertEqual(len([r for r in rm.list_rollback_records(PROJECT)
                              if r.get("kind") == "rollback" and
                              r.get("result") == "PASS"]), 0)

    # ----------------------------------------------------------------- R11
    def test_r11_public_store_template_is_safe_and_valid(self):
        repo = Path(__file__).resolve().parents[2]
        path = repo / "config" / "store_requirements.public.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "af-store-requirements-1.0")
        self.assertEqual(data["version"], 1)
        self.assertIsInstance(data["stores"], dict)
        self.assertTrue(data["stores"])
        for name, item in data["stores"].items():
            self.assertIsInstance(name, str)
            self.assertIsInstance(item["min_target_sdk"], int)
            self.assertIsInstance(item["requires_aab"], bool)
            self.assertIsInstance(item["requires_signed"], bool)
            self.assertIsInstance(item["checklist"], list)
        blob = json.dumps(data)
        for needle in ("PRIVATE KEY", "sk-", "ghp_", "AKIA", "/home/",
                       "/data/data/", "C:\\", "~/.", "credential_value"):
            self.assertNotIn(needle, blob)
        # Runtime reader accepts the tracked public template structure.
        release_center.STORE_REQUIREMENTS_PATH = self.root / "data" / "absent.json"
        self.assertEqual(set(release_center.store_requirements()["stores"]),
                         set(data["stores"]))


if __name__ == "__main__":
    unittest.main()
