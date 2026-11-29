"""Phase 09 final chronology + multi-project lock-order regressions."""
import fcntl
import json
import multiprocessing
import os
import threading
import unittest
from unittest import mock
from pathlib import Path

import core.config as config
import core.factory as factory
import core.paths as paths
from core import release_manifest as rm
from core.tests import install_quality_fixture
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
    # This hook IS on the real execution path (before lock acquisition).
    rm._HOOKS["before-rename"] = lambda: _wait_barrier(Path(barrier))
    queue.put("ready:" + old)
    try:
        factory.rename_project(old, new)
        queue.put("ok:" + old + "->" + new)
    except Exception as exc:  # noqa: BLE001
        queue.put("ERR:" + type(exc).__name__ + ":" + str(exc)[:100])


def _try_lock_worker(root, path_kind, subject, rel, queue):
    _repoint(root)
    path = (rm._project_lock_path(subject) if path_kind == "project" else
            rm._destination_lock_path(paths.project_path(subject, rel)))
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        queue.put("acquired")
    except (BlockingIOError, OSError):
        queue.put("blocked")
    finally:
        os.close(fd)


class ChronologyLockTest(FinalGateTest):
    def setUp(self):
        super().setUp()
        factory.PROJECTS = config.PROJECTS_DIR

    def _make_release(self, project, channel, rid):
        from unittest import mock
        from core import release_governance as gov
        install_quality_fixture(project, ART)
        m = rm.build_release_manifest(project, ART, channel, release_id=rid)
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

    # -------------------------------------------------------------- R4-A
    def _child_lock_attempt(self, kind, subject, rel=""):
        queue = multiprocessing.Queue()
        child = multiprocessing.Process(target=_try_lock_worker,
            args=(str(self.root), kind, subject, rel, queue))
        child.start()
        result = queue.get(timeout=60)
        child.join(timeout=20)
        self.assertFalse(child.is_alive())
        return result

    def test_r4a_reentrant_project_locks_counter(self):
        self.assertEqual(rm._dest_lock_state(), {})
        key = str(rm._project_lock_path(PROJECT))
        with rm.project_locks([PROJECT]):
            with rm.project_locks([PROJECT]):   # inner entry increments
                self.assertEqual(rm._dest_lock_state()[key], 2)
            # Inner exit must decrement only, NOT release the outer flock.
            self.assertEqual(rm._dest_lock_state()[key], 1)
            self.assertEqual(self._child_lock_attempt("project", PROJECT),
                             "blocked")
        # Last exit clears state and releases the descriptor/flock.
        self.assertEqual(rm._dest_lock_state(), {})
        self.assertEqual(self._child_lock_attempt("project", PROJECT),
                         "acquired")

    def test_r4a_reentrant_destination_locks_counter(self):
        self.assertEqual(rm._dest_lock_state(), {})
        project_key = str(rm._project_lock_path(PROJECT))
        dest_key = str(rm._destination_lock_path(
            paths.project_path(PROJECT, ART)))
        with rm.destination_locks(PROJECT, [ART]):
            with rm.destination_locks(PROJECT, [ART]):
                self.assertEqual(rm._dest_lock_state()[project_key], 2)
                self.assertEqual(rm._dest_lock_state()[dest_key], 2)
            self.assertEqual(rm._dest_lock_state()[project_key], 1)
            self.assertEqual(rm._dest_lock_state()[dest_key], 1)
            self.assertEqual(self._child_lock_attempt("project", PROJECT),
                             "blocked")
            self.assertEqual(self._child_lock_attempt("destination", PROJECT,
                                                      ART), "blocked")
        self.assertEqual(rm._dest_lock_state(), {})
        self.assertEqual(self._child_lock_attempt("project", PROJECT),
                         "acquired")
        self.assertEqual(self._child_lock_attempt("destination", PROJECT,
                                                  ART), "acquired")

    def test_r4a_acquisition_exception_leaves_no_state_or_lock(self):
        real_flock = rm.fcntl.flock
        for kind, args in (("project", (["alpha", "beta"],)),
                           ("destination", ((PROJECT, [ART, EV]),))):
            with self.subTest(api=kind):
                calls = {"n": 0}

                def flaky(fd, op):
                    calls["n"] += 1
                    if calls["n"] == 2:
                        raise OSError("simulated acquisition failure")
                    return real_flock(fd, op)

                with mock.patch.object(rm.fcntl, "flock", side_effect=flaky):
                    with self.assertRaises(OSError):
                        if kind == "project":
                            with rm.project_locks(["alpha", "beta"]):
                                pass
                        else:
                            with rm.destination_locks(PROJECT, [ART, EV]):
                                pass
                self.assertEqual(rm._dest_lock_state(), {},
                                 "leaked reentrant counter")
                subject = "alpha" if kind == "project" else PROJECT
                rel = "" if kind == "project" else ART
                self.assertEqual(self._child_lock_attempt(kind, subject, rel),
                                 "acquired")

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
        valid_ledger = rm._STORE.read_bytes()   # independent valid baseline

        def releases(data):
            return [r for r in data["releases"] if r.get("kind") == "release"]

        # (label, single deterministic mutation, expected error fragment)
        scenarios = (
            ("current-altered", lambda d: releases(d)[2].__setitem__(
                "seq", 9), "chronology-nonmonotonic-seq"),
            ("predecessor-altered", lambda d: releases(d)[1].__setitem__(
                "seq", 9), "chronology-nonmonotonic-seq"),
            ("duplicate", lambda d: releases(d)[1].__setitem__(
                "seq", releases(d)[0]["seq"]), "chronology-duplicate-seq"),
            ("missing", lambda d: releases(d)[0].pop("seq"),
             "chronology-invalid-seq"),
            ("negative", lambda d: releases(d)[0].__setitem__("seq", -2),
             "chronology-invalid-seq"),
            ("non-integer", lambda d: releases(d)[0].__setitem__(
                "seq", "1"), "chronology-invalid-seq"),
            ("reordered", lambda d: d.__setitem__(
                "releases", list(reversed(d["releases"]))),
             "chronology-nonmonotonic-seq"),
        )
        for label, mutate, expected in scenarios:
            with self.subTest(scenario=label):
                rm._STORE.write_bytes(valid_ledger)   # fresh valid state
                data = json.loads(rm._STORE.read_text())
                before = [r["id"] for r in data["releases"]]
                mutate(data)
                if label == "reordered":
                    # The REAL ledger order changed, not a local copy.
                    self.assertNotEqual(before,
                                        [r["id"] for r in data["releases"]])
                rm._STORE.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(rm.ReleaseError) as ctx:
                    rm.rollback_target(PROJECT, "local", c["id"])
                self.assertIn(expected, str(ctx.exception))
        rm._STORE.write_bytes(valid_ledger)
        self.assertEqual(rm.rollback_target(PROJECT, "local",
                                            c["id"])["id"], b["id"])

    def test_r4_opposing_renames_do_not_deadlock(self):
        # Repeatable: both processes park on the REAL pre-lock hook, then are
        # released together; no sleeps, no timing guesses.
        for attempt in range(3):
            with self.subTest(attempt=attempt):
                root = self.root / ("rename-%d" % attempt)
                root.mkdir(parents=True, exist_ok=True)
                saved = config.PROJECTS_DIR
                config.PROJECTS_DIR = root / "projects"
                factory.PROJECTS = config.PROJECTS_DIR
                config.PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
                try:
                    for name in ("alpha", "beta"):
                        factory.create_project(name, "webpage", name)
                    b1 = _barrier_dir(root, "rename-a")
                    b2 = _barrier_dir(root, "rename-b")
                    queue = multiprocessing.Queue()
                    p1 = multiprocessing.Process(target=_rename_worker,
                         args=(str(root), "alpha", "beta", str(b1), queue))
                    p2 = multiprocessing.Process(target=_rename_worker,
                         args=(str(root), "beta", "alpha", str(b2), queue))
                    p1.start(); p2.start()
                    ready = [queue.get(timeout=60) for _ in range(2)]
                    self.assertEqual(len([r for r in ready
                                          if r.startswith("ready:")]), 2)
                    # Both are parked before lock acquisition; release both.
                    from core.tests.test_phase09_release_governance import \
                        _signal_barrier
                    _signal_barrier(b1, lambda: None)
                    _signal_barrier(b2, lambda: None)
                    out = [queue.get(timeout=60) for _ in range(2)]
                    p1.join(timeout=20); p2.join(timeout=20)
                    self.assertFalse(p1.is_alive() or p2.is_alive(),
                                     "rename deadlock")
                    self.assertTrue(all(o.startswith("ok:") or
                                        "FileExistsError" in o for o in out),
                                    out)
                    names = {p.name for p in (root / "projects").iterdir()
                             if p.is_dir()}
                    self.assertTrue({"alpha", "beta"}.issubset(names))
                    for name in ("alpha", "beta"):
                        self.assertTrue((root / "projects" / name /
                                         "meta.json").is_file())
                finally:
                    config.PROJECTS_DIR = saved
                    factory.PROJECTS = saved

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
