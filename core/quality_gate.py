"""AF NEXT Phase 5 — central Quality Gate and Release Evidence.

Every input comes from governed ToolExecutor calls or real EngineAdapter
results. Severity decides the release; the score never hides a Critical.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from pathlib import Path

from core import (engine_adapter, opstatus, paths, quality_checks as qc,
                  tool_executor, tool_identity)

PASS, FAIL, BLOCKED, SKIPPED, NOT_VERIFIED = (
    "PASS", "FAIL", "BLOCKED", "SKIPPED", "NOT VERIFIED")
CRITICAL, HIGH, MEDIUM, LOW = "Critical", "High", "Medium", "Low"
RELEASE, HOLD, BLOCK_RELEASE = "RELEASE", "HOLD", "BLOCK RELEASE"

DIMENSIONS = {
    "functionality": 0.20, "ui_ux": 0.10, "visual": 0.10,
    "code_architecture": 0.08, "performance": 0.08, "accessibility": 0.10,
    "security_privacy": 0.14, "media": 0.04, "build_packaging": 0.10,
    "real_ux": 0.06,
}
_SEV_SCORE = {CRITICAL: 0, HIGH: 40, MEDIUM: 70, LOW: 85}


_ALLOWED_OPERATIONS = frozenset((
    ("project.read_file", "project:read"), ("project.inspect", "project:read"),
    ("project.write_file", "project:write"), ("tests.run", "tests:run"),
    ("security.scan", "security:read"), ("shell.safe_run", "shell:execute")))


def _call(project, tool_id, inputs, scopes, task_id="quality-gate"):
    scope = (scopes or ["project:read"])[0]
    if (str(tool_id), str(scope)) not in _ALLOWED_OPERATIONS:
        return {"status": opstatus.BLOCKED, "ok": False, "output": {},
                "error": "service-operation-denied:%s:%s" % (tool_id, scope),
                "call_id": "", "duration_ms": 0}
    cid = "p5-" + secrets.token_hex(8)
    req = tool_executor.ToolRequest(
        tool_id=tool_id, project=project, inputs=inputs, scopes=scopes,
        task_id=task_id, call_id=cid,
        capability_token=tool_identity.issue_service_capability(
            "quality-gate", project, tool_id, (scopes or ["project:read"])[0]))
    r = tool_executor.execute(req)
    return {"status": r.status, "ok": r.ok, "output": r.output or {},
            "error": r.error, "call_id": r.call_id, "duration_ms": r.duration_ms,
            "request_identity": tool_executor.evaluation_request_identity(
                req, r.call_id)}


def _write(project, rel, obj):
    blob = json.dumps(obj, ensure_ascii=False, indent=1)
    r = _call(project, "project.write_file",
              {"path": rel, "content": blob}, ["project:write"])
    return {"status": r["status"], "path": rel,
            "sha256": (r["output"] or {}).get("sha256"), "call_id": r["call_id"]}


def _dimension(findings: list[dict]) -> dict:
    verdicts = [f["status"] for f in findings if f["status"] in (PASS, FAIL, BLOCKED)]
    unverified = [f for f in findings if f["status"] in (NOT_VERIFIED, SKIPPED)]
    scored = [f for f in findings
              if f["status"] in (PASS, FAIL, BLOCKED) and f["severity"] in _SEV_SCORE]
    if any(v == BLOCKED for v in verdicts):
        status = BLOCKED
    elif any(v == FAIL for v in verdicts):
        status = FAIL
    elif verdicts and all(v == PASS for v in verdicts):
        status = PASS
    elif all(f["status"] == SKIPPED for f in findings):
        status = SKIPPED
    else:
        status = NOT_VERIFIED
    score = min((100 if f["status"] == PASS else _SEV_SCORE[f["severity"]]
                 for f in scored), default=None)
    return {"status": status, "score": score, "findings": findings,
            "coverage": {"measured": len(scored),
                         "skipped": sum(1 for f in unverified if f["status"] == SKIPPED),
                         "not_verified": sum(1 for f in unverified
                                             if f["status"] == NOT_VERIFIED)}}


def decide(findings: list[dict], exception: dict | None = None) -> tuple[str, list[str]]:
    """Severity-first: score can never clear a Critical or silently clear High."""
    crit = [f for f in findings if f["severity"] == CRITICAL and f["status"] != SKIPPED]
    if crit:
        return BLOCK_RELEASE, ["Critical: " + ", ".join(f["code"] for f in crit[:5])]
    high = [f for f in findings if f["severity"] == HIGH and f["status"] != SKIPPED]
    if high:
        if exception and exception.get("decision_id") and exception.get("actor"):
            return RELEASE, ["High accepted by explicit decision: " +
                             str(exception.get("decision_id"))]
        return HOLD, ["High: " + ", ".join(f["code"] for f in high[:5])]
    return RELEASE, ["no Critical/High finding"]


def quality_score(dims: dict[str, dict]) -> float | None:
    pairs = [(DIMENSIONS[k], d["score"]) for k, d in dims.items()
             if d.get("score") is not None]
    total = sum(w for w, _ in pairs)
    return round(sum(w * s for w, s in pairs) / total, 1) if total else None


def explicit_decision(project: str, decision_id: str, reason: str, actor: str) -> dict:
    """Record a HIGH override. Never cancels Critical findings."""
    obj = {"decision_id": str(decision_id)[:80], "reason": str(reason)[:400],
           "actor": str(actor)[:80], "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    return _write(project, "quality/release-decision.json", obj)


def evaluate(project: str, engine: str, do_build: bool = True) -> dict:
    """REAL end-to-end quality evaluation; no fabricated evidence."""
    eval_id = "eval-" + secrets.token_hex(8)
    inv = _call(project, "project.inspect", {}, ["project:read"], eval_id)
    inv_out = inv.get("output") or {}
    all_rels = []
    for key in ("files", "test_files"):
        node = inv_out.get(key) or {}
        # project_snapshot wraps verified values as {"value": [...], ...}
        items = node.get("value") if isinstance(node, dict) else node
        for item in (items or []):
            all_rels.append(item.get("rel") if isinstance(item, dict) else str(item))
    rels = qc.relevant_files(sorted(set(all_rels)))
    files = {}
    read_calls = []
    for rel in rels:
        r = _call(project, "project.read_file", {"path": rel}, ["project:read"],
                  eval_id)
        read_calls.append({"path": rel, "call_id": r["call_id"],
                           "status": r["status"],
                           "request_identity": r.get("request_identity", "")})
        if r["status"] == PASS and (r["output"] or {}).get("text"):
            files[rel] = r["output"]["text"]

    tests = _call(project, "tests.run", {}, ["tests:run"], eval_id)
    sec = _call(project, "security.scan", {"mode": "export"},
                ["security:read"], eval_id)
    shot = _call(project, "shell.safe_run", {
        "command": "chromium-browser --headless=new --no-sandbox --disable-gpu "
                   "--window-size=1280,800 --screenshot=quality/preview.png "
                   "http://127.0.0.1:0/"}, ["shell:execute"], eval_id)

    build_ms = None
    build = {"status": BLOCKED, "ok": False, "error": "build not executed",
             "evidence": {}, "artifacts": {}}
    if do_build:
        adapter = engine_adapter.adapter_for(engine)
        if adapter is None:
            build = {"status": BLOCKED, "ok": False, "error": "unknown engine",
                     "evidence": {}, "artifacts": {}}
        else:
            t0 = time.monotonic()
            try:
                br = adapter.build(project)
                build = {"status": br.status, "ok": br.ok, "error": br.error,
                         "evidence": br.evidence or {}, "artifacts": br.artifacts or {}}
            except Exception as exc:  # noqa: BLE001
                build = {"status": FAIL, "ok": False, "error": str(exc)[:300],
                         "evidence": {}, "artifacts": {}}
            build_ms = int((time.monotonic() - t0) * 1000)

    findings: list[dict] = []
    findings += qc.analyze_functionality(tests, sec)
    vfind, vcover = qc.analyze_visual(files, shot)
    findings += vfind
    findings += qc.analyze_ux(files, json.loads(
        (paths.project_dir(project) / "meta.json").read_text(
            encoding="utf-8")).get("type", "") if (
        paths.project_dir(project) / "meta.json").is_file() else "")
    findings += qc.analyze_accessibility(files)
    findings += qc.analyze_code(files)
    findings += qc.analyze_media(files)
    findings += qc.analyze_security(sec)

    if engine == "android" and build.get("ok"):
        # Android has no unittest runner; its REAL verification is the signed
        # APK + verify_artifacts gate. Do not pretend a unit suite exists, but
        # do not call a verified APK a Critical functional failure either.
        for f in findings:
            if f["code"] == "no-test-coverage":
                f["severity"] = MEDIUM
                f["message"] += "؛ پوشش عملکردی موتور اندروید verify_artifacts است"
        findings.append(qc.F(
            "functionality", "Low", "android-verify-real",
            "عملکرد/بستهبندی اندروید توسطverify_artifactsreal تأیید شد",
            {"signed": (build["evidence"] or {}).get("signed"),
             "sign_verified": (build["evidence"] or {}).get("sign_verified")},
            PASS))

    sizes: dict[str, int] = {}
    for rel in rels:
        try:
            sizes[rel] = (paths.project_dir(project) / rel).stat().st_size
        except OSError:
            continue
    if build.get("ok"):
        for rel, meta in (build.get("artifacts") or {}).items():
            if isinstance(meta, dict) and meta.get("size"):
                sizes["build:" + str(rel)] = int(meta["size"])

    findings += qc.analyze_performance(engine, build_ms,
                                       {"tests.run": tests.get("duration_ms", 0),
                                        "security.scan": sec.get("duration_ms", 0)},
                                       sizes)

    bf = []
    if build.get("status") != PASS or not build.get("ok"):
        bf.append(qc.F("build_packaging", "Critical", "build-failed",
                       "Buildreal شکست خورد یا اجرا نشد",
                       {"status": build.get("status"), "error": build.get("error")}))
    else:
        bf.append(qc.F("build_packaging", "Low", "build-real-pass",
                       "Buildreal با شواهد موفق بود",
                       {"evidence": str(build.get("evidence"))[:300]}, PASS))
    findings += bf

    dims = {}
    for key in DIMENSIONS:
        dims[key] = _dimension([f for f in findings if f["dimension"] == key])

    dec_path = paths.project_dir(project) / "quality/release-decision.json"
    exception = None
    if dec_path.is_file():
        try:
            exception = json.loads(dec_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            exception = None
    decision, reasons = decide(findings, exception)

    digests = {}
    for rel in ("index.html", "server.py", "AndroidManifest.xml", "package.json"):
        try:
            raw = (paths.project_dir(project) / rel).read_bytes()
            digests[rel] = {"size": len(raw),
                            "sha256": hashlib.sha256(raw).hexdigest()}
        except OSError:
            continue

    report = {
        "schema": "afnext-p5-quality-1.0", "project": project, "engine": engine,
        "evaluation_id": eval_id,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "dimensions": dims, "findings": findings,
        "quality_score": quality_score(dims),
        "score_note": "Score is informational; severity-first decision overrides it.",
        "decision": decision, "reasons": reasons,
        "receipt_identities": {
            inv["call_id"]: inv["request_identity"],
            tests["call_id"]: tests["request_identity"],
            sec["call_id"]: sec["request_identity"],
            shot["call_id"]: shot["request_identity"],
            **{r["call_id"]: r["request_identity"] for r in read_calls}},
        "coverage": {"screenshot": vcover,
                     "tool_calls": {"inspect": inv["call_id"],
                                    "tests": tests["call_id"],
                                    "security": sec["call_id"],
                                    "screenshot": shot["call_id"],
                                    "reads": read_calls}},
        "build": {"status": build["status"], "ok": build["ok"],
                  "error": build["error"], "duration_ms": build_ms,
                  "evidence": build["evidence"], "artifacts": build["artifacts"]},
    }
    evidence = {
        "schema": "afnext-p5-release-evidence-1.0", "project": project,
        "engine": engine, "evaluation_id": eval_id,
        "at": report["at"], "decision": decision,
        "reasons": reasons, "quality_score": report["quality_score"],
        "source_digests": digests, "artifacts": build["artifacts"],
        "receipt_identities": report["receipt_identities"],
        "build_evidence": build["evidence"],
        "tests_executed": {"status": tests["status"], "call_id": tests["call_id"],
                           "ran": (tests["output"] or {}).get("ran"),
                           "ok": (tests["output"] or {}).get("ok")},
        "security": {"status": sec["status"], "call_id": sec["call_id"],
                     "blocked": (sec["output"] or {}).get("blocked"),
                     "critical": (sec["output"] or {}).get("critical")},
        "visual_evidence": vcover,
        "known_limits": [f["message"] for f in findings
                         if f["status"] in (NOT_VERIFIED, SKIPPED)][:12],
        "not_verified": [f["code"] for f in findings if f["status"] == NOT_VERIFIED],
        "explicit_decision": exception,
    }
    report["evidence_files"] = {
        "report": _write(project, "quality/quality-report.json", report),
        "release": _write(project, "quality/release-evidence.json", evidence),
    }
    return report


def record_artifact_digest(project: str, rel: str,
                           evidence: dict | None = None) -> dict:
    """Bind a REAL artifact hash into the governed evidence file.

    Additive helper for Phase 10: evaluate() digests only fixed source files;
    a generated project artifact must be recorded explicitly and verified on
    every canonical read. No verdict or score is changed here.
    """
    from core import paths, production_assets
    base = paths.project_dir(project)
    path = paths.resolve_safe(base, str(rel))
    if not path.is_file():
        raise ValueError("canonical-quality-artifact-missing")
    target = base / "quality" / "release-evidence.json"
    data = dict(evidence or canonical_release_evidence(project)["evidence"])
    digests = dict(data.get("verified_artifacts") or {})
    digests[str(rel)] = {"size": path.stat().st_size,
                         "sha256": production_assets.sha256_file(path)}
    data["verified_artifacts"] = digests
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(target)
    return data


def canonical_release_evidence(project: str, artifact_path: str = "") -> dict:
    """Re-read, re-derive and validate ONLY genuine governed quality evidence.

    Caller-supplied decision/score objects are never trusted. The verdict is
    recomputed from canonical findings; project identity, artifact hash, source
    digests, report/evidence consistency and required tool receipts are checked
    against the real filesystem before a manifest may use the result.
    """
    import hashlib
    from core import paths, production_assets

    base = paths.project_dir(project)
    report_path = base / "quality" / "quality-report.json"
    evidence_path = base / "quality" / "release-evidence.json"
    if not report_path.is_file() or not evidence_path.is_file():
        raise ValueError("canonical-quality-evidence-missing")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("canonical-quality-evidence-unreadable") from exc
    if report.get("schema") != "afnext-p5-quality-1.0" or \
            evidence.get("schema") != "afnext-p5-release-evidence-1.0":
        raise ValueError("canonical-quality-evidence-schema")
    if (evidence.get("project") != project or report.get("project") != project):
        raise ValueError("canonical-quality-evidence-project")
    coverage = report.get("coverage") or {}
    calls = coverage.get("tool_calls") or {}
    required = {"inspect": "project.inspect", "tests": "tests.run",
                "security": "security.scan", "screenshot": "shell.safe_run"}
    if not isinstance(calls.get("reads"), list) or \
            any(not calls.get(name) for name in required):
        raise ValueError("canonical-quality-evidence-receipts")
    if not isinstance(report.get("findings"), list) or not report.get("at"):
        raise ValueError("canonical-quality-evidence-incomplete")

    eval_id = str(report.get("evaluation_id") or "")
    if not eval_id or evidence.get("evaluation_id") != eval_id:
        raise ValueError("canonical-quality-evaluation-id-missing")

    # Receipt authenticity: every referenced call_id must exist in the REAL
    # durable tool receipt store, bound to this project, tool, evaluation time
    # and a real recorded outcome. Arbitrary/forged strings are rejected.
    from core import tool_events
    try:
        store = tool_events.load_receipts()
    except Exception as exc:  # noqa: BLE001 - fail closed on any store issue
        raise ValueError("canonical-quality-receipt-store-unavailable") from exc
    seen = set()

    identities = report.get("receipt_identities") or {}
    if not isinstance(identities, dict) or \
            identities != (evidence.get("receipt_identities") or {}):
        raise ValueError("canonical-quality-receipt-identities-mismatch")

    def check_receipt(call_id, tool):
        key = str(call_id or "")
        if not key or key in seen:
            raise ValueError("canonical-quality-receipt-duplicate")
        seen.add(key)
        expected = identities.get(key)
        if not expected:
            raise ValueError("canonical-quality-receipt-identity-missing")
        row = store.get(key)
        if not isinstance(row, dict) or row.get("call_id") != key:
            raise ValueError("canonical-quality-receipt-forged")
        if str(row.get("request_identity") or "") != expected:
            raise ValueError("canonical-quality-receipt-identity-mismatch")
        if row.get("project") != project or row.get("tool") != tool:
            raise ValueError("canonical-quality-receipt-binding")
        if str(row.get("status") or "") not in ("PASS", "FAIL", "BLOCKED"):
            raise ValueError("canonical-quality-receipt-status")
        rec_at = str(row.get("at") or "")
        if not rec_at or rec_at > str(report.get("at")):
            raise ValueError("canonical-quality-receipt-run-mismatch")
        if str(row.get("task_id") or "") != eval_id:
            raise ValueError("canonical-quality-receipt-run-mismatch")
        req = str(row.get("request_id") or "")
        if not req:
            raise ValueError("canonical-quality-receipt-identity-mismatch")
        if not row.get("lifecycle") == "TERMINAL":
            raise ValueError("canonical-quality-receipt-unresolved")
        return row

    for key, tool in required.items():
        check_receipt(calls.get(key), tool)
    for read in calls["reads"]:
        if not isinstance(read, dict):
            raise ValueError("canonical-quality-receipt-read-invalid")
        check_receipt(read.get("call_id"), "project.read_file")

    # Recompute the verdict from canonical findings; never trust stored labels.
    decision, reasons = decide(report.get("findings") or [])
    if report.get("decision") != decision:
        raise ValueError("canonical-quality-decision-mismatch")
    if (evidence.get("decision") != decision or evidence.get("at") !=
            report.get("at") or evidence.get("reasons") !=
            report.get("reasons")):
        raise ValueError("canonical-quality-evidence-mismatch")

    # Source digests must match real bytes.
    digests = evidence.get("source_digests") or {}
    if not isinstance(digests, dict):
        raise ValueError("canonical-quality-digests-invalid")
    required_sources = ("index.html", "server.py", "AndroidManifest.xml",
                        "package.json")
    present_sources = [name for name in required_sources
                       if paths.resolve_safe(base, name).is_file()]
    if present_sources and not digests:
        raise ValueError("canonical-quality-digests-incomplete")
    for name in present_sources:
        if name not in digests:
            raise ValueError("canonical-quality-digests-incomplete:" + name)
    for name, meta in digests.items():
        if not isinstance(meta, dict):
            raise ValueError("canonical-quality-digests-invalid")
    for rel, meta in digests.items():
        path = paths.resolve_safe(base, str(rel))
        if not path.is_file() or \
                production_assets.sha256_file(path) != str(
                    (meta or {}).get("sha256") or "") or \
                path.stat().st_size != int((meta or {}).get("size") or -1):
            raise ValueError("canonical-quality-source-digest:" + str(rel))

    artifact_hash = ""
    if artifact_path:
        art = paths.resolve_safe(base, str(artifact_path))
        if not art.is_file():
            raise ValueError("canonical-quality-artifact-missing")
        artifact_hash = production_assets.sha256_file(art)
        bound = (evidence.get("verified_artifacts") or {}).get(str(artifact_path))
        if not isinstance(bound, dict) or \
                str(bound.get("sha256") or "") != artifact_hash or \
                int(bound.get("size") or -1) != art.stat().st_size:
            raise ValueError("canonical-quality-artifact-mismatch")
        for finding in report["findings"]:
            ev = ((finding or {}).get("evidence") or {})
            if str(ev.get("path") or "") == str(artifact_path) and \
                    ev.get("sha256") and ev.get("sha256") != artifact_hash:
                raise ValueError("canonical-quality-artifact-mismatch")
    return {"report": report, "evidence": evidence,
            "decision": {"decision": decision, "reasons": reasons},
            "evidence_path": "quality/release-evidence.json",
            "artifact_sha256": artifact_hash}



def gate(report: dict) -> dict:
    """Small, explicit gate used by callers/API: no implicit release."""
    return {"decision": report.get("decision"), "reasons": report.get("reasons"),
            "quality_score": report.get("quality_score"),
            "critical": [f["code"] for f in report.get("findings", [])
                         if f["severity"] == CRITICAL],
            "high": [f["code"] for f in report.get("findings", [])
                     if f["severity"] == HIGH]}
