"""Phase 09 final chronology + multi-project lock-order regressions."""
import json
import multiprocessing
import os
import threading
import unittest
from pathlib import Path

import core.config as config
import core.factory as factory
from core import release_manifest as rm
from core.tests.test_phase09_final_gate import FinalGateTest
from core.tests.test_phase09_release_governance import (
    PROJECT, ART, EV, _barrier_dir, _child_session, _repoint, _wait_barrier)


def _lock_holder(root, project, barrier, queue):
    _repoint(root)
    with rm.project_locks([project]):
        queue.put("held")
        _wait_barrier(Path(barrier))
    queue.put("released")


def _rename_worker(root, old, new, barrier, queue):
    _repoint(root)
    factory.PROJECTS = config.PROJECTS_DIR

    def hold():
        # Both processes reach this point before either proceeds to rename.
        _wait_barrier(Path(barrier))

    rm._HOOKS["before-rename"] = hold
    try:
        factory.rename_project(old, new)
        queue.put("ok:" + old + "->" + new)
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:100])


class ChronologyLockTest(FinalGateTest):
    def setUp(self):
        super().setUp()
        factory.PROJECTS = config.PROJECTS_DIR

    def _make_release(self, project, channel, rid):
        from unittest import mock
        from core import release_governance as gov
        m = rm.build_manifest(project, ART, self._report(), "RELEASE",
                              channel, release_id=rid)
        token = gov.request_release_approval(
            project, rid, m["artifact_sha256"], [channel], self.session,
            version=m["version"], decision="RELEASE", channel=channel,
            evidence_sha256=m["evidence"]["sha256"])["confirm_token"]
        rm.bind_approval(m, token)
        gov.consume_release_approval(token, project, self.session, rid,
            m["artifact_sha256"],
            expected_evidence_sha256=m["evidence"]["sha256"])
        with mock.patch.dict(os.environ, {"AF_P09_KEY": str(self.key)}):
            rm.sign_manifest(m, key_path_env="AF_P09_KEY",
                             session_id=self.session,
                             public_key_path=str(self.pub))
        return rm.record_release(m, decision="RELEASE",
                                 session_id=self.session)

    def test_r7_multi_channel_interleaved_sequences(self):
        # Three releases across two channels in one project.
        for channel, name in (("local", "a"), ("downloads", "b"),
                              ("local", "c")):
            self._make_release(PROJECT, channel, "rel-" + name)
        rows = rm.list_release_records(PROJECT)
        self.assertEqual([(r["channel"], r["seq"]) for r in rows],
                         [("local", 1), ("downloads", 1), ("local", 2)])
        target = rm.rollback_target(PROJECT, "local", "rel-c")
        self.assertEqual(target["id"], "rel-a")
        self.assertEqual(len(rm.list_release_records(PROJECT)), 3)

    def test_r7_multi_project_independent_sequences(self):
        other = "second-project"
        d = config.PROJECTS_DIR / other
        (d / "spec").mkdir(parents=True, exist_ok=True)
        (d / "quality").mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps({"name": other,
                                                  "version": "1.0.0"}),
                                     encoding="utf-8")
        (d / ART).write_text("other project\n", encoding="utf-8")
        (d / EV).write_text("other evidence\n", encoding="utf-8")
        for project, rid in ((PROJECT, "rel-p1"), (other, "rel-o1"),
                             (PROJECT, "rel-p2")):
            self._make_release(project, "local", rid)
        self.assertEqual([r["seq"] for r in rm.list_release_records(PROJECT)],
                         [1, 2])
        self.assertEqual([r["seq"] for r in rm.list_release_records(other)],
                         [1])

    def test_r7_tamper_and_reorder_fail_closed(self):
        a, b, c = self._releases(3)
        for variant in (lambda rows: rows[0].__setitem__("seq", 9),
                        lambda rows: rows[1].pop("seq"),
                        lambda rows: rows[:].reverse(),
                        lambda rows: rows[0].__setitem__("seq", -2),
                        lambda rows: rows[0].__setitem__("seq", "1")):
            data = json.loads(rm._STORE.read_text())
            rows = [r for r in data["releases"] if r.get("kind") == "release"]
            variant(rows)
            rm._STORE.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(rm.ReleaseError):
                rm.rollback_target(PROJECT, "local", c["id"])

    def test_r4_opposing_renames_do_not_deadlock(self):
        root = self.root
        for name in ("alpha", "beta"):
            factory.create_project(name, "webpage", name)
        barrier = _barrier_dir(root, "r4-opposing-rename")
        queue = multiprocessing.Queue()
        p1 = multiprocessing.Process(target=_rename_worker,
             args=(str(root), "alpha", "beta", str(barrier), queue))
        p2 = multiprocessing.Process(target=_rename_worker,
             args=(str(root), "beta", "alpha", str(barrier), queue))
        p1.start(); p2.start()
        out = [queue.get(timeout=60) for _ in range(2)]
        p1.join(timeout=20); p2.join(timeout=20)
        self.assertFalse(p1.is_alive() or p2.is_alive(), "rename deadlock")
        self.assertEqual(len(out), 2)
        self.assertTrue(all("ERR:FileExistsError" in o or o.startswith("ok:")
                            for o in out), out)
        names = {p.name for p in config.PROJECTS_DIR.iterdir() if p.is_dir()}
        self.assertIn("alpha", names)
        self.assertIn("beta", names)

    def test_r4_lock_released_after_process_termination(self):
        root = self.root
        factory.create_project("gamma", "webpage", "gamma")
        queue = multiprocessing.Queue()
        barrier = _barrier_dir(root, "r4-lock-release")

        p = multiprocessing.Process(target=_lock_holder,
                                    args=(str(root), "gamma", str(barrier),
                                          queue))
        p.start()
        self.assertEqual(queue.get(timeout=60), "held")
        p.terminate()
        p.join(timeout=20)
        # Same process can reacquire immediately after termination.
        with rm.project_locks(["gamma"]):
            self.assertTrue((config.PROJECTS_DIR / "gamma").is_dir())


if __name__ == "__main__":
    unittest.main()
