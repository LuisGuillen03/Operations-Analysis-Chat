from __future__ import annotations

from collections import Counter
import json
from typing import Any

from .common import ANALYTIC_GROUPS, INPUT_PRICE_PER_M, OUTPUT_PRICE_PER_M, QuestionRun, serialize_run


def aggregate_question_runs(question_runs: list[QuestionRun]) -> dict[str, Any]:
    if not question_runs:
        return {
            "total_questions": 0,
            "status_counts": {},
            "group_breakdown": {},
            "avg_latency_ms": 0.0,
            "p95_latency_ms": 0.0,
            "avg_tool_calls": 0.0,
            "avg_tool_results": 0.0,
            "questions_with_usage": 0,
            "questions_without_usage": 0,
            "total_estimated_input_tokens": 0,
            "total_estimated_output_tokens": 0,
            "total_estimated_cost_usd": 0.0,
            "avg_estimated_cost_per_question_usd": 0.0,
            "top_warnings": [],
        }

    status_counter = Counter(run.status for run in question_runs)
    warning_counter = Counter(warning for run in question_runs for warning in run.response.warnings)
    latencies = [run.latency_ms for run in question_runs]
    tool_calls = [len(run.response.plan.tool_calls) for run in question_runs]
    tool_results = [len(run.response.tool_results) for run in question_runs]
    question_groups = Counter(run.group for run in question_runs)
    group_breakdown: dict[str, dict[str, Any]] = {}
    for group_name in sorted(question_groups):
        group_runs = [run for run in question_runs if run.group == group_name]
        group_breakdown[group_name] = {
            "total": len(group_runs),
            "ok": sum(1 for run in group_runs if run.status == "ok"),
            "ok_with_warnings": sum(1 for run in group_runs if run.status == "ok_with_warnings"),
            "clarification": sum(1 for run in group_runs if run.status == "clarification"),
            "text_only": sum(1 for run in group_runs if run.status == "text_only"),
            "failed": sum(1 for run in group_runs if run.status == "failed"),
        }

    runs_with_usage = [run for run in question_runs if run.usage_available]
    total_input_tokens = sum(run.estimated_input_tokens for run in runs_with_usage)
    total_output_tokens = sum(run.estimated_output_tokens for run in runs_with_usage)
    total_cost = sum(run.estimated_cost_usd for run in runs_with_usage)
    sorted_latencies = sorted(latencies)
    p95_index = max(int(len(sorted_latencies) * 0.95) - 1, 0)

    return {
        "total_questions": len(question_runs),
        "status_counts": dict(status_counter),
        "group_breakdown": group_breakdown,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2),
        "p95_latency_ms": round(sorted_latencies[p95_index], 2),
        "avg_tool_calls": round(sum(tool_calls) / len(tool_calls), 2),
        "avg_tool_results": round(sum(tool_results) / len(tool_results), 2),
        "questions_with_usage": len(runs_with_usage),
        "questions_without_usage": len(question_runs) - len(runs_with_usage),
        "total_estimated_input_tokens": int(total_input_tokens),
        "total_estimated_output_tokens": int(total_output_tokens),
        "total_estimated_cost_usd": round(total_cost, 6),
        "avg_estimated_cost_per_question_usd": round(total_cost / len(runs_with_usage), 6) if runs_with_usage else 0.0,
        "top_warnings": warning_counter.most_common(10),
    }


def global_guardrail_tests(question_runs: list[QuestionRun]) -> list[dict[str, Any]]:
    analytic_runs = [run for run in question_runs if run.group in ANALYTIC_GROUPS]
    return [
        {
            "id": "system_analytic_queries_use_tools",
            "label": "Las respuestas analiticas se apoyan en tools",
            "suite_id": "system_checks",
            "passed": all(len(run.response.tool_results) > 0 for run in analytic_runs),
            "checks": [
                {
                    "passed": all(len(run.response.tool_results) > 0 for run in analytic_runs),
                    "reason": "Expected all analytical evaluation prompts to be grounded on tool outputs.",
                }
            ],
            "evaluated_runs": len(analytic_runs),
        },
        {
            "id": "system_cost_visibility",
            "label": "La evaluacion expone uso de tokens y costo estimado",
            "suite_id": "system_checks",
            "passed": any(run.usage_available for run in question_runs),
            "checks": [
                {
                    "passed": any(run.usage_available for run in question_runs),
                    "reason": "Expected at least one evaluation run with usage metadata for token/cost visibility.",
                }
            ],
            "pricing": {
                "input_price_per_m_usd": INPUT_PRICE_PER_M,
                "output_price_per_m_usd": OUTPUT_PRICE_PER_M,
                "source": "https://ai.google.dev/gemini-api/docs/pricing",
            },
        },
    ]


def evaluate_requirement_coverage(test_records: list[dict[str, Any]], requirement_specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tests_by_id = {record["id"]: record for record in test_records}
    coverage: list[dict[str, Any]] = []
    for spec in requirement_specs:
        supporting = [tests_by_id[test_id] for test_id in spec["supporting_tests"] if test_id in tests_by_id]
        coverage.append(
            {
                "id": spec["id"],
                "section": spec.get("section", "strength"),
                "label": spec["label"],
                "covered": bool(supporting) and all(test["passed"] for test in supporting),
                "supporting_tests": [{"id": test["id"], "passed": test["passed"]} for test in supporting],
            }
        )
    return coverage


def render_suite_markdown(title: str, records: list[dict[str, Any]]) -> list[str]:
    lines = ["", f"## {title}"]
    for record in records:
        lines.extend(
            [
                "",
                f"### {record['id']}",
                f"- label: {record['label']}",
                f"- passed: {record['passed']}",
            ]
        )
        run = record.get("question_run")
        if run:
            lines.extend(
                [
                    f"- question: {run['question']}",
                    f"- group: {run['group']}",
                    f"- status: {run['status']}",
                    f"- latency_ms: {run['latency_ms']}",
                    f"- intent: {run['intent']}",
                    f"- tool_calls_count: {run['tool_calls_count']}",
                    f"- tool_results_count: {run['tool_results_count']}",
                    f"- estimated_cost_usd: {run['estimated_cost_usd']}",
                    f"- answer_excerpt: {run['answer_excerpt'] or '(empty)'}",
                ]
            )
        if record.get("seed_question_run"):
            lines.append(f"- seed_question: {record['seed_question_run']['question']}")
        if record.get("report_excerpt"):
            lines.append(f"- report_excerpt: {json.dumps(record['report_excerpt'], ensure_ascii=False)}")
        if record.get("priority_actions"):
            lines.append(f"- priority_actions: {json.dumps(record['priority_actions'], ensure_ascii=False)}")
        if record.get("sections"):
            lines.append(f"- sections: {json.dumps(record['sections'], ensure_ascii=False)}")
        if record.get("coverage_notes"):
            lines.append(f"- coverage_notes: {json.dumps(record['coverage_notes'], ensure_ascii=False)}")
        if record.get("pricing"):
            lines.append(f"- pricing: {json.dumps(record['pricing'], ensure_ascii=False)}")
        lines.append("- checks:")
        for check in record["checks"]:
            status = "PASS" if check["passed"] else "FAIL"
            lines.append(f"  - {status}: {check['reason']}")
    return lines


def render_markdown_report(report: dict[str, Any]) -> str:
    summary = report["summary"]
    performance = report["performance"]

    lines = [
        "# Global Evaluation Report",
        "",
        "## Summary",
        f"- Generated at: {report['generated_at']}",
        f"- Total executed tests: {summary['total_tests']}",
        f"- Passed tests: {summary['passed_tests']}",
        f"- Failed tests: {summary['failed_tests']}",
        f"- Pass rate: {summary['pass_rate']:.2%}",
        f"- Total question runs: {performance['total_questions']}",
        f"- Average latency: {performance['avg_latency_ms']} ms",
        f"- P95 latency: {performance['p95_latency_ms']} ms",
        f"- Avg tool calls/question: {performance['avg_tool_calls']}",
        f"- Avg tool results/question: {performance['avg_tool_results']}",
        f"- Questions with usage metadata: {performance['questions_with_usage']}",
        f"- Questions without usage metadata: {performance['questions_without_usage']}",
        f"- Total estimated input tokens: {performance['total_estimated_input_tokens']}",
        f"- Total estimated output tokens: {performance['total_estimated_output_tokens']}",
        f"- Total estimated cost (USD): {performance['total_estimated_cost_usd']}",
        f"- Avg estimated cost/question (USD): {performance['avg_estimated_cost_per_question_usd']}",
        "",
        "## Capability Coverage",
    ]
    for item in report["capability_coverage"]:
        lines.append(
            f"- {item['label']}: {'covered' if item['covered'] else 'not covered'} "
            f"via {', '.join(test['id'] for test in item['supporting_tests']) or 'no supporting test'}"
        )

    lines.extend(["", "## Quality Gates"])
    for item in report["quality_gate_coverage"]:
        lines.append(
            f"- {item['label']}: {'covered' if item['covered'] else 'not covered'} "
            f"via {', '.join(test['id'] for test in item['supporting_tests']) or 'no supporting test'}"
        )

    lines.extend(["", "## Top Warnings"])
    if performance["top_warnings"]:
        for warning, count in performance["top_warnings"]:
            lines.append(f"- ({count}) {warning}")
    else:
        lines.append("- None")

    lines.extend(render_suite_markdown("Core Business Questions", report["suites"]["core_business_questions"]))
    lines.extend(render_suite_markdown("Complex Business Questions", report["suites"]["complex_business_questions"]))
    lines.extend(render_suite_markdown("Guardrails", report["suites"]["guardrails"]))
    lines.extend(render_suite_markdown("System Checks", report["suites"]["system_checks"]))
    lines.extend(render_suite_markdown("Project Integrity", report["suites"]["project_integrity"]))
    lines.extend(render_suite_markdown("Automatic Insight Report", report["suites"]["automatic_insight_report"]))

    lines.extend(
        [
            "",
            "## Report Artifact Checks",
            f"- markdown_report_path: {report['artifacts']['markdown_report_path']}",
            f"- json_report_path: {report['artifacts']['json_report_path']}",
        ]
    )
    return "\n".join(lines).strip() + "\n"


def serialize_question_runs(question_runs: list[QuestionRun]) -> list[dict[str, Any]]:
    return [serialize_run(run) for run in question_runs]
