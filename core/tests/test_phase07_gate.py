"""Phase 07 acceptance gate — real processes, real kills, real files."""
import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import core.config as config
from core import critique, workflow

PROJECT = "p07-gate"
STAGE = "s01-produce"
REL = "spec/proposal.md"
GOAL = "build real artifact with evidence"
GOOD = ("# Deliverable\n\n## Goal\nbuild real artifact with evidence\n\n"
        "## Evidence\nReal content with inspectable sections and verified "
        "SHA-256 for this deliverable.\n")

CHILD = r'''
import json, os, sys
from core import critique as c, workflow as w
project, stage, mode = sys.argv[1], sys.argv[2], sys.argv[3]
token = sys.argv[4] if len(sys.argv) > 4 else "child-token"
def producer(p, s, g):
    with open(os.path.join(os.environ["AI_FACTORY_TEST_ROOT"], "projects", p,
                           "spec/proposal.md"), "w") as fh:
        fh.write("# Deliverable\n\n## Goal\n" + g +
                 "\n\n## Evidence\nReal content with inspectable sections and "
                 "verified SHA-256 for this deliverable.\n")
    return {"status": "PASS", "artifacts": [{"path": "spec/proposal.md",
            "sha256": w.sha256_file("spec/proposal.md", p)}]}
if mode == "run":
    print(json.dumps(c.run_series(project, stage, producer)))
elif mode == "recover":
    print(json.dumps({"crash": c.recover_crash(project),
                      "series": c.run_series(project, stage, producer)}))
elif mode == "stage":
    print(json.dumps(w.run_stage(project, stage, token,
          lambda p, s, g: {"status": "PASS", "artifacts": [
              {"path": "spec/proposal.md",
               "sha256": w.sha256_file("spec/proposal.md", p)}]})))
'''


def _claim_worker(root, project, stage, token, barrier, queue):
    """Forked worker: patch to the shared root, then contend at the barrier."""
    import core.config as cfg
    cfg.PROJECT_ROOT = Path(root)
    cfg.PROJECTS_DIR = Path(root) / "projects"
    workflow._STORE = Path(root) / "data" / "workflow_state.json"
    from core import critique as c
    c._LEDGER = Path(root) / "data" / "decision_ledger.json"
    c._FLAGS = Path(root) / "data" / "critic_flags.json"
    barrier.wait(timeout=20)
    result = workflow.run_stage(project, stage, token, lambda p, s, g: {
        "status": "PASS", "artifacts": [
            {"path": REL, "sha256": workflow.sha256_file(REL, p)}]})
    queue.put(result)


class GateTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.env = dict(os.environ, AI_FACTORY_TEST_ROOT=str(self.root),
                        PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("AF_PHASE07_CRASH_AT", None)
        d = self.root / "projects" / PROJECT
        d.mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps({"name": PROJECT,
                                                   "type": "webapp"}))
        (d / "spec").mkdir(exist_ok=True)
        (d / REL).write_text(GOOD, encoding="utf-8")
        config.PROJECT_ROOT = self.root
        config.PROJECTS_DIR = self.root / "projects"
        critique._LEDGER = self.root / "data" / "decision_ledger.json"
        critique._FLAGS = self.root / "data" / "critic_flags.json"
        workflow._STORE = self.root / "data" / "workflow_state.json"
        self.env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        critique.set_critic_flag(True)
        workflow.create(PROJECT, "webapp", GOAL, dag=[
            {"id": STAGE, "role": "developer", "title": "p", "kind": "code",
             "deps": []}])
        workflow.run_stage(PROJECT, STAGE, "tok", lambda p, s, g: {
            "status": "PASS", "artifacts": [
                {"path": REL, "sha256": workflow.sha256_file(REL, p)}]})
        (self.root / "child.py").write_text(CHILD, encoding="utf-8")

    def _reset_stage(self):
        with workflow._LOCK, workflow._store_lock():
            items = workflow._load()
            rec = next(iter(items.values()))
            rec["status"] = "RUNNING"
            st = rec["stages"][0]
            st["status"] = "PENDING"
            st["run_pid"] = None
            st["run_token"] = ""
            st["execution_tokens"] = []
            workflow._save(items)

    def _weaken(self):
        (self.root / "projects" / PROJECT / REL).write_text("", encoding="utf-8")
        sha = workflow.sha256_file(REL, PROJECT)
        with workflow._LOCK:
            items = workflow._load()
            rec = next(iter(items.values()))
            rec["stages"][0]["versions"][-1]["artifacts"][0]["sha256"] = sha
            workflow._save(items)

    def _child(self, mode, crash_at=None, timeout=60):
        env = dict(self.env)
        if crash_at:
            env["AF_PHASE07_CRASH_AT"] = crash_at
        script = self.root / "child.py"
        script.write_text(CHILD, encoding="utf-8")
        p = subprocess.run([sys.executable, str(script), PROJECT, STAGE, mode],
                           env=env, capture_output=True, text=True,
                           timeout=timeout)
        return p

    # --------------------------------------------------------- rubric gates
    def _rubric_base(self, info=None):
        info = info or critique._stage_artifact(PROJECT, STAGE)
        criteria = info["stage"].get("acceptance_criteria") or [
            "artifact-exists", "sha256-verified", "non-empty",
            "meaningful-content", "has-sections"]
        n = len(criteria)
        return {"schema": critique.RUBRIC_SCHEMA,
                "criteria": [{"id": c, "criterion": c,
                              "weight": round(1.0 / n, 6), "score": 5,
                              "explanation": "ok", "evidence": [info["path"]],
                              "status": "VERIFIED"} for c in criteria],
                "alternatives": [{"id": "accept-current", "score": 5,
                                  "benefits": "all criteria verified",
                                  "tradeoffs": "structural only",
                                  "rejected": False}],
                "uncertainty": []}

    def _review(self):
        info = critique._stage_artifact(PROJECT, STAGE)
        return critique.start_review(PROJECT, info["workflow_id"], STAGE,
                                     "developer", info["path"], info["sha256"],
                                     list(info["stage"].get(
                                         "acceptance_criteria") or
                                         ["artifact-exists", "sha256-verified",
                                          "non-empty", "meaningful-content",
                                          "has-sections"]),
                                     artifact_version=info["version_no"])

    def assert_rejected(self, rubric, expected):
        rv = self._review()
        with self.assertRaises(critique.CritiqueError) as ctx:
            critique.record_verdict(rv["id"], rv["critic_run_token"],
                                    [], rubric)
        self.assertIn(expected, str(ctx.exception),
                      "expected boundary %r, got %r" %
                      (expected, str(ctx.exception)))

    def test_01_partial_criteria_rejected(self):
        rubric = self._rubric_base()
        rubric["criteria"] = rubric["criteria"][:-1]
        self.assert_rejected(rubric,
                             "rubric-criteria-incomplete-or-substituted")

    def test_02_reordered_criteria_rejected(self):
        rubric = self._rubric_base()
        rubric["criteria"] = list(reversed(rubric["criteria"]))
        self.assertNotEqual([c["id"] for c in rubric["criteria"]],
                            [c["id"] for c in self._rubric_base()["criteria"]])
        self.assert_rejected(rubric,
                             "rubric-criteria-incomplete-or-substituted")

    def test_03_duplicated_criteria_rejected(self):
        rubric = self._rubric_base()
        rubric["criteria"] = rubric["criteria"] + [dict(rubric["criteria"][0])]
        self.assert_rejected(rubric,
                             "rubric-criteria-incomplete-or-substituted")

    def test_04_substituted_criteria_rejected(self):
        rubric = self._rubric_base()
        rubric["criteria"][0] = dict(rubric["criteria"][0], id="other",
                                     criterion="other")
        self.assert_rejected(rubric,
                             "rubric-criteria-incomplete-or-substituted")

    def test_05_fabricated_score_rejected(self):
        rubric = self._rubric_base()
        cid = rubric["criteria"][0]["id"]
        rubric["criteria"][0] = dict(rubric["criteria"][0], score=0,
                                     status="FAILED")
        self.assert_rejected(rubric, "rubric-score-mismatch:" + cid)

    def test_05b_valid_rubric_accepted(self):
        rv = self._review()
        verdict = critique.record_verdict(rv["id"], rv["critic_run_token"],
                                          [], self._rubric_base())
        self.assertEqual(verdict["decision"], "pass")
        self.assertEqual(len(verdict["checks"]), 5)
        self.assertTrue(all(c["score"] == 5 for c in verdict["checks"]))


    # ---------------------------------------------------- real process kills
    def test_06_kill_at_artifact_create_then_restart_recovers(self):
        first = self._child("run", crash_at="artifact-create")
        self.assertEqual(first.returncode, 97, first.stderr[:300])
        second = self._child("recover")
        self.assertEqual(second.returncode, 0, second.stderr[:1500])
        out = json.loads(second.stdout.strip().splitlines()[-1])
        self.assertEqual(out["series"]["status"], "READY_FOR_HUMAN_DECISION")
        self.assertTrue((self.root / "data" / "decision_ledger.json").is_file())

    def test_07_kill_at_version_register_then_restart_recovers(self):
        self._weaken()
        first = self._child("run", crash_at="version-register")
        self.assertEqual(first.returncode, 97, first.stderr[:300])
        second = self._child("recover")
        self.assertEqual(second.returncode, 0, second.stderr[:1500])
        versions = workflow.by_project(PROJECT)["stages"][0]["versions"]
        self.assertTrue(versions)
        self.assertTrue(all(v.get("artifacts") for v in versions))

    def test_08_kill_at_verdict_ledger_then_restart_recovers(self):
        first = self._child("run", crash_at="verdict-ledger")
        self.assertEqual(first.returncode, 97, first.stderr[:300])
        second = self._child("recover")
        self.assertEqual(second.returncode, 0, second.stderr[:300])
        self.assertTrue(critique.entries(PROJECT, "verdict"))
        self.assertFalse(critique.entries(PROJECT, "decision"))

    def test_09_repeated_recovery_is_idempotent(self):
        self._weaken()
        self._child("run", crash_at="artifact-create")
        first = self._child("recover")
        self.assertEqual(first.returncode, 0, first.stderr[:1500])
        before = len(critique.entries(PROJECT))
        versions = len(workflow.by_project(PROJECT)["stages"][0]["versions"])
        for _ in range(3):
            out = self._child("recover")
            self.assertEqual(out.returncode, 0, out.stderr[:1500])
            self.assertEqual(len(critique.entries(PROJECT)), before)
            self.assertEqual(
                len(workflow.by_project(PROJECT)["stages"][0]["versions"]),
                versions)

    # ------------------------------------------------ cross-process races
    def test_10_two_processes_stage_execution_one_winner(self):
        with workflow._LOCK:
            items = workflow._load()
            rec = next(iter(items.values()))
            rec["status"] = "RUNNING"
            st = rec["stages"][0]
            st["status"] = "PENDING"
            st["execution_tokens"] = []
            workflow._save(items)
        procs = [subprocess.Popen([sys.executable, str(self.root / "child.py"),
                                   PROJECT, STAGE, "stage", "tok-%d" % i],
                                  env=self.env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for i in range(2)]
        outs = [p.communicate(timeout=60) for p in procs]
        codes = [p.returncode for p in procs]
        self.assertTrue(all(c == 0 for c in codes), codes)
        rows = [json.loads(o[0].decode().strip().splitlines()[-1]) for o in outs]
        wins = [r for r in rows if r.get("ok")]
        self.assertEqual(len(wins), 1, rows)
        versions = workflow.by_project(PROJECT)["stages"][0]["versions"]
        self.assertEqual(len(versions), 2)

    def test_11_cross_process_destination_one_version(self):
        self._weaken()
        procs = [subprocess.Popen([sys.executable, str(self.root / "child.py"),
                                   PROJECT, STAGE, "run"], env=self.env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for _ in range(3)]
        outs = [p.communicate(timeout=90) for p in procs]
        self.assertTrue(all(p.returncode == 0 for p in procs),
                        [p.returncode for p in procs] +
                        [o[1].decode()[:2500] for o in outs])
        versions = workflow.by_project(PROJECT)["stages"][0]["versions"]
        self.assertEqual(len(versions), 2)
        verdicts = critique.entries(PROJECT, "verdict")
        passing = [v for v in verdicts if v.get("decision") == "pass"]
        self.assertEqual(len(passing), 1)
        final_sha = versions[-1]["artifacts"][0]["sha256"]
        self.assertEqual(passing[0].get("reviewed_sha256"), final_sha)
        self.assertEqual(len(critique.entries(PROJECT, "revision")), 1)
    def test_12_deterministic_claim_race(self):
        self._reset_stage()
        barrier = multiprocessing.Barrier(2)
        queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(
            target=_claim_worker,
            args=(str(self.root), PROJECT, STAGE, "race-%d" % i,
                  barrier, queue)) for i in range(2)]
        for p in procs:
            p.start()
        results = [queue.get(timeout=40) for _ in procs]
        for p in procs:
            p.join(timeout=40)
        wins = [r for r in results if r.get("ok")]
        self.assertEqual(len(wins), 1, results)
        self.assertTrue(any(r.get("status") == "BLOCKED" for r in results))
        versions = workflow.by_project(PROJECT)["stages"][0]["versions"]
        self.assertEqual(len(versions), 2)  # initial + exactly one new

    def test_13_claim_crash_then_recovery(self):
        self._reset_stage()
        env = dict(self.env, AF_WORKFLOW_CRASH_AT="claim")
        script = self.root / "child.py"
        script.write_text(CHILD, encoding="utf-8")
        child = subprocess.run([sys.executable, str(script), PROJECT, STAGE,
                                "stage"], env=env, capture_output=True,
                               text=True, timeout=60)
        self.assertEqual(child.returncode, 97, child.stderr[:300])
        recovered = workflow.recover_stale(PROJECT)
        self.assertIn(STAGE, recovered)
        snap = workflow.by_project(PROJECT)
        self.assertEqual(snap["stages"][0]["status"], workflow.REVISION)
        self.assertTrue(any(h["action"] == "stale-run-recovered"
                            for h in snap["history"]))
        out = workflow.run_stage(PROJECT, STAGE, "retry", lambda p, s, g: {
            "status": "PASS", "artifacts": [
                {"path": REL, "sha256": workflow.sha256_file(REL, p)}]})
        self.assertEqual(out.get("status"), "PASS", out)


if __name__ == "__main__":
    unittest.main()
