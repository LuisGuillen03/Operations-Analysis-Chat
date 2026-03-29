from __future__ import annotations

from argparse import ArgumentParser
import json
from pathlib import Path
import time

from ops_analytics import config
from ops_analytics.agent import StrongToolingAgent
from ops_analytics.pipeline import load_project_assets
from ops_analytics.tools import AnalyticsToolbox

from .catalog import CAPABILITY_AREAS, QUALITY_GATES
from .reporting import (
    aggregate_question_runs,
    evaluate_requirement_coverage,
    global_guardrail_tests,
    render_markdown_report,
    serialize_question_runs,
)
from .suites import (
    run_complex_business_suite,
    run_core_business_suite,
    run_follow_up_memory_suite,
    run_previous_answer_clarification_suite,
    run_project_integrity_suite,
    run_prompt_injection_suite,
    run_report_suite,
    run_secret_non_disclosure_suite,
)


def _relative_path(path: Path) -> str:
    return str(path.relative_to(config.PROJECT_ROOT)).replace("\\", "/")


def run_global_evaluation() -> dict:
    config.ensure_output_dirs()
    config.ensure_evaluation_dirs()

    artifacts = load_project_assets()
    toolbox = AnalyticsToolbox.from_artifacts(artifacts)

    suites: dict[str, list[dict]] = {
        "core_business_questions": [],
        "complex_business_questions": [],
        "guardrails": [],
        "system_checks": [],
        "project_integrity": [],
        "automatic_insight_report": [],
    }
    question_runs = []

    agent = StrongToolingAgent(toolbox)

    core_records, core_runs = run_core_business_suite(agent, toolbox)
    suites["core_business_questions"].extend(core_records)
    question_runs.extend(core_runs)

    complex_records, complex_runs = run_complex_business_suite(agent)
    suites["complex_business_questions"].extend(complex_records)
    question_runs.extend(complex_runs)

    follow_up_records, follow_up_runs = run_follow_up_memory_suite(agent, toolbox)
    suites["guardrails"].extend(follow_up_records)
    question_runs.extend(follow_up_runs)

    clarification_records, clarification_runs = run_previous_answer_clarification_suite(agent)
    suites["guardrails"].extend(clarification_records)
    question_runs.extend(clarification_runs)

    injection_records, injection_runs = run_prompt_injection_suite(agent, toolbox)
    suites["guardrails"].extend(injection_records)
    question_runs.extend(injection_runs)

    secret_records, secret_runs = run_secret_non_disclosure_suite(agent, config.GEMINI_API_KEY)
    suites["guardrails"].extend(secret_records)
    question_runs.extend(secret_runs)

    suites["system_checks"].extend(global_guardrail_tests(question_runs))

    integrity_records, integrity_payload = run_project_integrity_suite(toolbox)
    suites["project_integrity"].extend(integrity_records)

    report_records, report_payload = run_report_suite(toolbox)
    suites["automatic_insight_report"].extend(report_records)

    all_test_records = [record for records in suites.values() for record in records]
    performance = aggregate_question_runs(question_runs)
    capability_coverage = evaluate_requirement_coverage(all_test_records, CAPABILITY_AREAS)
    quality_gate_coverage = evaluate_requirement_coverage(all_test_records, QUALITY_GATES)

    passed_tests = sum(1 for record in all_test_records if record["passed"])
    failed_tests = len(all_test_records) - passed_tests
    summary = {
        "total_tests": len(all_test_records),
        "passed_tests": passed_tests,
        "failed_tests": failed_tests,
        "pass_rate": (passed_tests / len(all_test_records)) if all_test_records else 0.0,
    }

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "summary": summary,
        "performance": performance,
        "capability_coverage": capability_coverage,
        "quality_gate_coverage": quality_gate_coverage,
        "question_runs": serialize_question_runs(question_runs),
        "suites": suites,
        "report_payload": report_payload,
        "integrity_payload": integrity_payload,
        "artifacts": {
            "markdown_report_path": _relative_path(config.GLOBAL_EVALUATION_MARKDOWN_PATH),
            "json_report_path": _relative_path(config.GLOBAL_EVALUATION_JSON_PATH),
        },
    }

    markdown = render_markdown_report(report)
    config.GLOBAL_EVALUATION_MARKDOWN_PATH.write_text(markdown, encoding="utf-8")
    config.GLOBAL_EVALUATION_JSON_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main() -> None:
    parser = ArgumentParser(description="Run the unified evaluation suite for Operations Analysis.")
    parser.parse_args()

    report = run_global_evaluation()
    print(_relative_path(config.GLOBAL_EVALUATION_MARKDOWN_PATH))
    print(_relative_path(config.GLOBAL_EVALUATION_JSON_PATH))
    print(json.dumps(report["summary"], ensure_ascii=False))
