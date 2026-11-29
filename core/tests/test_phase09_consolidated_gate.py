"""Phase 09 consolidated remediation gate — R4..R9 regressions."""
import json
import multiprocessing
import subprocess
import sys
import threading
import unittest
from pathlib import Path

import core.factory as factory
from core import release_governance as gov
from core import release_manifest as rm
from core.tests.test_phase09_final_gate import FinalGateTest
from core.tests.test_phase09_release_governance import (
    PROJECT, ART, EV, _barrier_dir, _child_session, _repoint,
    _signal_barrier, _wait_barrier)


def _creator_worker(root, barrier, queue):
    _repoint(root)
    factory.PROJECTS = __import__('core.config', fromlist=['PROJECTS_DIR']).PROJECTS_DIR
    queue.put("started")
    try:
        result = factory.create_project("race-project", "webpage", "race")
        queue.put("created:" + result["name"])
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:120])


def _holder_worker(root, marker, barrier, queue):
    _repoint(root)
    factory.PROJECTS = __import__('core.config', fromlist=['PROJECTS_DIR']).PROJECTS_DIR
    Path(marker).write_text("held", encoding="utf-8")
    with rm.destination_locks("race-project", []):
        queue.put("acquired")
        _wait_barrier(Path(barrier))
    Path(marker).unlink()
    queue.put("released")


def _claim_worker(root, session, key, record, queue):
    _repoint(root)
    _child_session(session)
    try:
        gov.claim_delivery(key, record)
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put("reject:" + type(exc).__name__)


class ConsolidatedGateTest(FinalGateTest):
    def test_r4_project_creation_uses_shared_lock(self):
        from core import config
        name = "race-project"
        with rm.destination_locks(name, []):
            self.assertFalse((config.PROJECTS_DIR / name).exists())
        with self.assertRaises(rm.ReleaseError):
            with rm.destination_lock(name, "README.md"):
                pass
        marker = self.root / "creator-held"
        barrier = _barrier_dir(self.root, "r4-create-race")
        queue = multiprocessing.Queue()
        holder = multiprocessing.Process(target=_holder_worker,
            args=(str(self.root), str(marker), str(barrier), queue))
        creator = multiprocessing.Process(target=_creator_worker,
            args=(str(self.root), str(barrier), queue))
        holder.start()
        self.assertEqual(queue.get(timeout=60), "acquired")
        creator.start()
        self.assertEqual(queue.get(timeout=60), "started")
        self.assertTrue(marker.exists())
        self.assertFalse((config.PROJECTS_DIR / name).exists())
        _signal_barrier(barrier, lambda: None)
        out = [queue.get(timeout=60) for _ in range(2)]
        creator.join(timeout=60); holder.join(timeout=60)
        self.assertIn("created:race-project", out, out)
        d = config.PROJECTS_DIR / name
        self.assertTrue((d / "meta.json").is_file())
        self.assertTrue((d / "README.md").is_file())

    def test_r4_all_creation_entry_points_locked(self):
        import inspect
        import core.scaffold as scaffold
        import core.server as server
        handler = server.Handler
        for fn in (factory.create_project, handler._api_projects_create,
                   handler._api_factory_project_create, scaffold.scaffold,
                   scaffold.scaffold_pwa, scaffold.scaffold_node,
                   scaffold.scaffold_ai_module, factory.rename_project,
                   factory.delete_project):
            with self.subTest(fn=fn.__name__):
                source = inspect.getsource(fn)
                self.assertTrue("destination_lock" in source or
                                "project_locks" in source, source[:200])

    def test_r5_nested_delivery_data_is_frozen(self):
        m = self._signed()
        delivery = {"steps": [{"dest": "host"}], "meta": {"tries": 1}}
        frozen = json.loads(json.dumps(delivery))
        entry = rm.record_release(m, decision="RELEASE",
                                  session_id=self.session, delivery=delivery)
        delivery["steps"][0]["dest"] = "forged-after-record"
        self.assertEqual(entry["delivery"], frozen)
        stored = rm.get_release_record(PROJECT, m["release_id"])
        self.assertEqual(stored["delivery"], frozen)
        self.assertIsNot(stored["delivery"], delivery)

    def test_r5_delivery_mutation_is_detected(self):
        m = self._signed()
        delivery = {"steps": [{"dest": "host"}]}
        gate = threading.Event()

        def mutate():
            gate.wait(timeout=20)
            delivery["steps"][0]["dest"] = "forged"

        thread = threading.Thread(target=mutate)
        thread.start()
        rm._HOOKS["release-lock-acquired"] = lambda: (gate.set(),
                                                      thread.join(timeout=20))
        try:
            with self.assertRaises(rm.ReleaseError) as ctx:
                rm.record_release(m, decision="RELEASE",
                                  session_id=self.session, delivery=delivery)
            self.assertIn("delivery-mutated-by-caller", str(ctx.exception))
        finally:
            rm._HOOKS.clear()
        self.assertEqual(rm.list_release_records(PROJECT), [])

    def test_r6_all_duplicated_fields_bound(self):
        a = self._record(self._signed())
        for field, value in (("decision", "HOLD"),
                             ("approval_id", "forged-approval"),
                             ("signature", {"algorithm": "forged", "key_id": "x",
                                            "signature": "y", "verified": True}),
                             ("evidence", {"path": EV, "sha256": "f" * 64,
                                           "bytes": 1, "id": "x",
                                           "revision": "x"})):
            with self.subTest(field=field):
                data = json.loads(rm._STORE.read_text())
                data["releases"][0][field] = value
                rm._STORE.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(rm.ReleaseError) as ctx:
                    rm.get_release_record(PROJECT, a["id"])
                self.assertIn("ledger-binding-", str(ctx.exception))
                data = json.loads(rm._STORE.read_text())
                data["releases"][0][field] = a[field]
                rm._STORE.write_text(json.dumps(data), encoding="utf-8")

    def test_r6_verify_manifest_rejects_wrong_project(self):
        signed = self._signed()
        result = rm.verify_manifest(signed, "different-project")
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any(c["name"] == "manifest-project" and
                            c["status"] != "PASS" for c in result["checks"]))

    def test_r7_chronology_tampering_rejected(self):
        a, b, c = self._releases(3)
        variants = (
            lambda rows: rows[2].__setitem__("seq", 99),
            lambda rows: rows[1].__setitem__("seq", 1),
            lambda rows: rows[1].__setitem__("seq", rows[0]["seq"]),
            lambda rows: rows.__setitem__(0, rows.pop(1)),
            lambda rows: rows[0].pop("seq"),
            lambda rows: rows[0].__setitem__("seq", -1),
            lambda rows: rows[0].__setitem__("seq", "1"),
        )
        for variant in variants:
            data = json.loads(rm._STORE.read_text())
            rows = [r for r in data["releases"] if r.get("kind") == "release"]
            variant(rows)
            rm._STORE.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(rm.ReleaseError) as ctx:
                rm.rollback_target(PROJECT, "local", c["id"])
            self.assertIn("chronology-", str(ctx.exception))

    def test_r8_destination_normalization(self):
        a = self._record(self._signed())
        from core import paths
        canonical = rm._contained_path(PROJECT, ART).relative_to(
            paths.project_dir(PROJECT).resolve()).as_posix()
        self.assertEqual(gov.channel_idempotency_key(PROJECT, a["id"],
            "local", ART), gov.channel_idempotency_key(PROJECT, a["id"],
            "local", canonical))
        record = {"project": PROJECT, "release_id": a["id"],
                  "channel": "local", "destination": ""}
        gov.claim_delivery("k-empty", record, session_id=self.session)
        with self.assertRaises(gov.GovernanceError) as ctx:
            gov.claim_delivery("k-explicit", dict(record, destination=ART),
                               session_id=self.session)
        self.assertIn("delivery-already-claimed", str(ctx.exception))
        self.assertEqual(len(gov._load()["claims"]), 1)
        gov.claim_delivery("k-other", dict(record, destination="other.txt"),
                           session_id=self.session)
        self.assertEqual(len(gov._load()["claims"]), 2)

    def test_r8_concurrent_spellings_one_claim(self):
        a = self._record(self._signed())
        variants = ["", ART, "./spec/deliverable.txt",
                    "spec/./deliverable.txt"]
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_claim_worker,
            args=(str(self.root), self.session, "k%d" % i,
                  {"project": PROJECT, "release_id": a["id"],
                   "channel": "local", "destination": v}, queue))
                 for i, v in enumerate(variants)]
        for p in procs:
            p.start()
        out = [queue.get(timeout=60) for _ in procs]
        for p in procs:
            p.join(timeout=60)
        self.assertEqual(out.count("ok"), 1, out)
        self.assertEqual(len(gov._load()["claims"]), 1)

    def test_r9_multi_channel_cost_map(self):
        cfg = json.loads(gov._CONFIG.read_text())
        cfg["spending"].update(per_release_usd=10, daily_usd=20)
        cfg["channels"]["paid-a"] = {"cost_usd": 1.0,
            "cost_source": "operator-a", "external": False}
        cfg["channels"]["paid-b"] = {"cost_usd": 2.0,
            "cost_source": "operator-b", "external": False}
        gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        token = gov.request_release_approval(PROJECT, "rel-multi", "a" * 64,
            ["paid-a", "paid-b"], self.session,
            evidence_sha256="b" * 64)["confirm_token"]
        pending = [r for r in gov.reservations(PROJECT)
                   if r["token"] == token][0]
        self.assertEqual(pending["cost_map"], {
            "paid-a": {"cost_usd": 1.0, "cost_source": "operator-a"},
            "paid-b": {"cost_usd": 2.0, "cost_source": "operator-b"}})
        approval = gov.consume_release_approval(token, PROJECT, self.session,
            "rel-multi", "a" * 64, expected_evidence_sha256="b" * 64)
        self.assertEqual(approval["payload"]["cost_usd"], 3.0)
        self.assertEqual(gov.spent_today(), 3.0)

    def test_r9_multi_channel_source_change_rejected(self):
        cfg = json.loads(gov._CONFIG.read_text())
        cfg["spending"].update(per_release_usd=10, daily_usd=20)
        cfg["channels"]["paid-a"] = {"cost_usd": 1.0,
            "cost_source": "operator-a", "external": False}
        cfg["channels"]["paid-b"] = {"cost_usd": 2.0,
            "cost_source": "operator-b", "external": False}
        gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        token = gov.request_release_approval(PROJECT, "rel-multi", "a" * 64,
            ["paid-a", "paid-b"], self.session,
            evidence_sha256="b" * 64)["confirm_token"]
        cfg["channels"]["paid-b"]["cost_source"] = "operator-renamed"
        gov._CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        with self.assertRaises(gov.GovernanceError) as ctx:
            gov.consume_release_approval(token, PROJECT, self.session,
                "rel-multi", "a" * 64, expected_evidence_sha256="b" * 64)
        self.assertIn("policy-changed-at-consume", str(ctx.exception))
        self.assertEqual(gov.spent_today(), 0.0)
        self.assertTrue(all(r["state"] != "RESERVED"
                            for r in gov.reservations(PROJECT)))


if __name__ == "__main__":
    unittest.main()
