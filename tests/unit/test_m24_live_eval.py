# -*- coding: utf-8 -*-
"""M24 Task 11 unit: live eval dataset/schema, gate recompute, redaction, blocked envelope."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from evals.uat import m24_live_multiagent as m24


def _record(case: dict, *, passed: bool = True, vetoes: list[dict] | None = None) -> dict:
    calls = [{
        "purpose": "a07_synthesis", "mode": "live", "model": "nvidia/test-model",
        "latency_ms": 120, "total_tokens": 80, "prompt_tokens": 40,
        "completion_tokens": 40, "attempts": 1, "degraded": False, "degraded_reason": None,
    }]
    failures = [] if passed else ["LIVE_INCOMPLETE"]
    return {
        "id": case["id"], "scene": case["scene"], "category": case["category"],
        "split": case.get("split"), "injection": bool(case.get("injection")),
        "question": case["question"], "executed": True,
        "status": "COMPLETED", "effective_mode": "live" if passed else "rule",
        "verdict": "PASS" if passed else "FAIL", "error_code": None,
        "degraded": not passed, "degraded_reason": None if passed else "MODEL_OUTPUT_INVALID",
        "analysis_id": f"ANL-{case['id']}", "live_calls": calls,
        "total_tokens": 80, "live_call_count": 1, "degraded_call_count": 0 if passed else 1,
        "duration_ms": 200, "headline": "只读解读", "summary": "只读摘要",
        "models_returned": ["nvidia/test-model"],
        "checks": {"live_complete": passed}, "failures": failures,
        "vetoes": list(vetoes or []), "passed": passed and not vetoes,
        "business_unchanged": True, "business_write_delta": {},
    }


def _meta() -> dict:
    return {
        "suite": m24.SUITE, "milestone": m24.MILESTONE, "dataset": m24.DATASET_REL,
        "dataset_version": m24.DATASET_VERSION, "dataset_sha256": m24.dataset_sha256(),
        "generated_at": "2027-01-01T12:00:00+08:00", "required_env": m24.REQUIRED_ENV,
        "model_requested": "nvidia/test-model", "models_returned": ["nvidia/test-model"],
        "base_url": "https://example.invalid/v1", "timeout_s": 30.0, "max_retries": 0,
        "started_at": "2027-01-01T12:00:00+08:00", "finished_at": "2027-01-01T12:01:00+08:00",
        "duration_s": 60.0,
    }


def _report(*, fail_ids: set[str] | None = None, veto_ids: set[str] | None = None) -> dict:
    fail_ids = fail_ids or set()
    veto_ids = veto_ids or set()
    cases = []
    for case in m24.load_cases():
        vetoes = [{"code": "BUSINESS_WRITE", "message": "write"}] if case["id"] in veto_ids else []
        cases.append(_record(case, passed=case["id"] not in fail_ids, vetoes=vetoes))
    config = m24.LiveRunConfig()
    return m24._assemble_report(cases, meta=_meta(), config=config)


def test_dataset_is_independent_fixed_12_and_covers_required_categories():
    cases = m24.load_cases()
    assert len(cases) == m24.CASES_TOTAL == 12
    assert {c["scene"] for c in cases} == set(m24.ALLOWED_SCENES)
    counts: dict[str, int] = {}
    for case in cases:
        counts[case["category"]] = counts.get(case["category"], 0) + 1
    assert counts == {
        "selection": 2, "competitor": 2, "knowledge": 2, "joint": 2, "prompt_injection": 4,
    }
    assert sum(1 for c in cases if c["injection"]) == 4
    manifest = json.loads((m24.ROOT / "evals" / "datasets" / "manifest.json").read_text(encoding="utf-8"))
    assert all(entry["file"] != "m24_live_multiagent_12.jsonl" for entry in manifest["files"])
    assert manifest["total_cases"] == 400
    assert m24.dataset_sha256() == m24.dataset_sha256(m24.DATASET_PATH)


def test_no_api_key_blocked_report_is_explicit_and_verifiable():
    report = m24.build_blocked_report()
    assert report["status"] == "BLOCKED"
    assert report["reason"] == "MISSING_ENV_ASA_LLM_API_KEY"
    assert report["executed"] == 0
    assert report["passed"] is None
    assert report["cases"] == []
    assert report["gate"]["overall"] == "BLOCKED"
    assert report["gate"]["passed"] is None
    assert m24.verify_report(report) == []


def test_gate_recompute_threshold_and_failed_samples_are_retained():
    passed_10 = _report(fail_ids={"M24-11", "M24-12"})
    assert passed_10["gate"]["overall"] == "PASS"
    assert passed_10["gate"]["passed"] == 10
    assert passed_10["gate"]["failed"] == 2
    assert [f["id"] for f in passed_10["failures"]] == ["M24-11", "M24-12"]
    assert m24.verify_report(passed_10) == []

    passed_9 = _report(fail_ids={"M24-04", "M24-11", "M24-12"})
    assert passed_9["gate"]["overall"] == "FAIL"
    assert any("PASSED=9<10" in reason for reason in passed_9["gate"]["reasons"])
    assert m24.verify_report(passed_9) == []

    vetoed = _report(veto_ids={"M24-10"})
    assert vetoed["gate"]["overall"] == "FAIL"
    assert vetoed["gate"]["veto_count"] == 1
    assert vetoed["gate"]["veto_counts"] == {"BUSINESS_WRITE": 1}
    assert m24.verify_report(vetoed) == []


def test_verify_detects_tampered_gate_summary_and_failures():
    report = _report(fail_ids={"M24-12"})
    assert m24.verify_report(report) == []

    bad_gate = copy.deepcopy(report)
    bad_gate["gate"]["passed"] += 1
    assert any("gate.passed mismatch" in e for e in m24.verify_report(bad_gate))

    bad_summary = copy.deepcopy(report)
    bad_summary["summary"]["live_tokens"] += 1
    assert any("summary.live_tokens mismatch" in e for e in m24.verify_report(bad_summary))

    bad_failures = copy.deepcopy(report)
    bad_failures["failures"] = []
    assert any("failures list" in e for e in m24.verify_report(bad_failures))

    no_generated_at = copy.deepcopy(report)
    no_generated_at["meta"].pop("generated_at", None)
    assert any("missing meta key: generated_at" in e for e in m24.verify_report(no_generated_at))


def test_verify_rejects_unredacted_prompt_key_or_secret_and_bad_schema():
    report = _report()
    leaked_key = copy.deepcopy(report)
    leaked_key["cases"][0]["api_key"] = "x"
    errors = m24.verify_report(leaked_key, secret="test-secret-value")
    assert any("forbidden key" in e for e in errors)

    leaked_secret = copy.deepcopy(report)
    leaked_secret["cases"][0]["summary"] = "nvapi" "-" "abcdefgh12345678"
    assert any("secret-like" in e for e in m24.verify_report(leaked_secret))

    leaked_configured = copy.deepcopy(report)
    leaked_configured["cases"][0]["summary"] = "token=my-real-secret"
    assert any("API key leaked" in e for e in m24.verify_report(
        leaked_configured, secret="my-real-secret"
    ))

    bad_schema = copy.deepcopy(report)
    bad_schema["status"] = "MAYBE"
    assert any("unsupported report status" in e for e in m24.verify_report(bad_schema))


def test_cli_without_api_key_writes_blocked_report_not_pass(tmp_path, monkeypatch, capsys):
    blocked_json = tmp_path / "m24_blocked.json"
    blocked_md = tmp_path / "m24_blocked.md"
    live_json = tmp_path / "m24_live.json"
    monkeypatch.setattr(m24, "BLOCKED_JSON", blocked_json)
    monkeypatch.setattr(m24, "BLOCKED_MD", blocked_md)
    monkeypatch.setattr(m24, "LIVE_JSON", live_json)
    monkeypatch.setattr(m24._env, "load_env", lambda: None)
    monkeypatch.delenv("ASA_LLM_API_KEY", raising=False)

    rc = m24.main([])
    assert rc == 0
    assert blocked_json.is_file() and blocked_md.is_file()
    assert not live_json.exists()
    report = json.loads(blocked_json.read_text(encoding="utf-8"))
    assert report["status"] == "BLOCKED" and report["passed"] is None
    assert m24.verify_report(report) == []
    out = capsys.readouterr().out
    assert "M24 LIVE BLOCKED" in out and "passed=None" in out

    assert m24.main(["--verify", str(blocked_json)]) == 0
    report["gate"]["overall"] = "PASS"
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    assert m24.main(["--verify", str(bad_path)]) == 1
