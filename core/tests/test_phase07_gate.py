"""Phase 07 acceptance gate — real processes, real kills, real files."""
import json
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
    def _rubric_base(self):
        info = critique._stage_artifact(PROJECT, STAGE)
        return {"schema": critique.RUBRIC_SCHEMA,
                "criteria": [{"id": c, "criterion": c, "weight": 0.2,
                              "score": 5, "explanation": "ok",
                              "evidence": [info["path"]],
                              "status": "VERIFIED"} for c in
                             (info["stage"].get("acceptance_criteria") or
                              ["artifact-exists", "sha256-verified",
                               "non-empty", "meaningful-content",
                               "has-sections"])],
                "alternatives": [], "uncertainty": []}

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

    def test_01_partial_criteria_rejected(self):
        rv = self._review()
        rubric = {"schema": critique.RUBRIC_SCHEMA,
                  "criteria": [{"id": "non-empty", "criterion": "non-empty",
                                "weight": 1.0, "score": 5,
                                "explanation": "ok", "evidence": [REL],
                                "status": "VERIFIED"}],
                  "alternatives": [], "uncertainty": []}
        with self.assertRaises(critique.CritiqueError):
            critique.record_verdict(rv["id"],
                                    rv["critic_run_token"],
                                    [], rubric)

    def test_02_reordered_criteria_rejected(self):
        rv = self._review()
        base = self._rubric_base()
        rubric = dict(base, criteria=list(reversed(base["criteria"])))
        rubric = dict(rubric, criteria=list(reversed(rubric["criteria"])))
        with self.assertRaises(critique.CritiqueError):
            critique.record_verdict(rv["id"],
                                    rv["critic_run_token"],
                                    [], rubric)

    def test_03_duplicated_criteria_rejected(self):
        rv = self._review()
        base = self._rubric_base()
        rubric = dict(base, criteria=base["criteria"] +
                      [dict(base["criteria"][0])])
        with self.assertRaises(critique.CritiqueError):
            critique.record_verdict(rv["id"],
                                    rv["critic_run_token"],
                                    [], rubric)

    def test_04_substituted_criteria_rejected(self):
        rv = self._review()
        rubric = self._rubric_base()
        checks = list(rubric["criteria"])
        checks[0] = dict(checks[0], id="other", criterion="other")
        rubric = {"schema": critique.RUBRIC_SCHEMA, "criteria": checks,
                  "alternatives": [], "uncertainty": []}
        with self.assertRaises(critique.CritiqueError):
            critique.record_verdict(rv["id"],
                                    rv["critic_run_token"],
                                    [], rubric)

    def test_05_fabricated_score_rejected(self):
        rv = self._review()
        rubric = self._rubric_base()
        checks = list(rubric["criteria"])
        checks[0] = dict(checks[0], score=0, status="FAILED")
        rubric = {"schema": critique.RUBRIC_SCHEMA, "criteria": checks,
                  "alternatives": [], "uncertainty": []}
        with self.assertRaises(critique.CritiqueError):
            critique.record_verdict(rv["id"],
                                    rv["critic_run_token"],
                                    [], rubric)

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


if __name__ == "__main__":
    unittest.main()
