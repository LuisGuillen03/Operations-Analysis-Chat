from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from ops_analytics.agent import StrongToolingAgent
from ops_analytics.config import GEMINI_API_KEY
from ops_analytics.models import InsightItem, InsightReport
from ops_analytics.pdf_export import report_to_pdf_bytes
from ops_analytics.pipeline import load_project_assets
from ops_analytics.report import humanize_report_text, render_report_markdown
from ops_analytics.tools import AnalyticsToolbox


st.set_page_config(page_title="Operations Analytics", layout="wide")

TOOL_LABELS = {
    "rank_zones_by_metric": "Ranking de zonas",
    "compare_segments_or_countries": "Comparacion de segmentos",
    "trend_for_entity": "Tendencia",
    "metric_value_for_entity_at_week": "Valor exacto por semana",
    "count_entities_by_dimension": "Conteo de entidades",
    "consistent_metric_change_scan": "Consistencia multi-metrica",
    "rank_entities_by_metric_change": "Cambios por entidad",
    "aggregate_metric": "Agregado",
    "multi_metric_screen": "Cruce de metricas",
    "correlation_scan": "Correlaciones",
    "orders_growth_with_candidate_drivers": "Crecimiento y drivers",
    "peer_benchmark": "Benchmark",
    "anomaly_scan": "Anomalias",
    "deterioration_scan": "Deterioros",
    "build_executive_report": "Reporte ejecutivo",
    "zone_health_summary": "Salud operativa",
    "intervention_priority_scan": "Priorizacion de intervencion",
    "suggest_follow_up_analyses": "Siguientes analisis sugeridos",
    "high_volume_opportunity_scan": "Oportunidades de alto volumen",
    "group_metric_mix_scan": "Mix de metricas",
}

QUICK_PROMPTS = [
    "Que 5 zonas priorizarias para intervencion inmediata y por que?",
    "Cuales son las mejores oportunidades en zonas de alto volumen?",
    "Resume la salud operativa de Chapinero",
    "Que zonas crecieron mas en ordenes en las ultimas 5 semanas y que podria explicarlo?",
]

REPORT_SCOPE_KEYS = {
    "countries": "country",
    "cities": "city",
    "zones": "zone",
    "zone_types": "zone_type",
    "zone_prioritizations": "zone_prioritization",
}

ITEM_SCOPE_KEYS = tuple(REPORT_SCOPE_KEYS.values())


def _runtime_cache_signature() -> tuple[int, ...]:
    module_dir = Path(__file__).resolve().parent / "ops_analytics"
    module_paths = (
        module_dir / "agent.py",
        module_dir / "tools.py",
        module_dir / "semantic.py",
        module_dir / "report.py",
    )
    return tuple(int(path.stat().st_mtime_ns) for path in module_paths)


@st.cache_resource
def get_runtime(_cache_signature: tuple[int, ...]) -> tuple[AnalyticsToolbox, StrongToolingAgent]:
    artifacts = load_project_assets()
    toolbox = AnalyticsToolbox.from_artifacts(artifacts)
    if not GEMINI_API_KEY or not GEMINI_API_KEY.strip():
        raise ValueError("Configura `GEMINI_API_KEY` para usar Operations Analytics.")
    return toolbox, StrongToolingAgent(toolbox)


def render_chart(chart, key: str) -> None:
    if not chart or not chart.rows:
        return
    data = pd.DataFrame(chart.rows)
    if data.empty:
        return
    if chart.kind == "bar":
        figure = px.bar(data, x=chart.x, y=chart.y, title=chart.title)
    elif chart.kind == "line":
        figure = px.line(data, x=chart.x, y=chart.y, title=chart.title)
    elif chart.kind == "scatter":
        figure = px.scatter(data, x=chart.x, y=chart.y, hover_name=data.columns[0], title=chart.title)
    else:
        return
    st.plotly_chart(figure, use_container_width=True, key=key)


def _csv_bytes(rows: list[dict]) -> bytes:
    return pd.DataFrame(rows).to_csv(index=False).encode("utf-8")


def _clean_text(value: str | None) -> str:
    return " ".join(str(value or "").split()).strip()


def _truncate_text(value: str, max_length: int = 220) -> str:
    if len(value) <= max_length:
        return value
    return value[: max_length - 3].rstrip() + "..."


def _answer_excerpt(answer: str, max_lines: int = 2, max_length: int = 420) -> str:
    compact_lines = [_clean_text(line) for line in str(answer or "").splitlines()]
    compact_lines = [line for line in compact_lines if line]
    excerpt = " ".join(compact_lines[:max_lines]).strip()
    excerpt = excerpt or _clean_text(answer)
    return _truncate_text(excerpt, max_length=max_length) if excerpt else "No se genero una sintesis textual en esta respuesta."


def _empty_report_scope() -> dict[str, list[str]]:
    return {key: [] for key in REPORT_SCOPE_KEYS}


def _append_unique(items: list[str], value: str | None) -> None:
    normalized = _clean_text(value)
    if normalized and normalized not in items:
        items.append(normalized)


def _merge_scope_values(target_scope: dict[str, list[str]], source_scope: dict | None) -> None:
    if not source_scope:
        return
    for report_key, row_key in REPORT_SCOPE_KEYS.items():
        values = source_scope.get(report_key)
        if isinstance(values, list):
            for value in values:
                _append_unique(target_scope[report_key], str(value))
        else:
            _append_unique(target_scope[report_key], source_scope.get(row_key))


def _item_scope_from_row(row: dict | None) -> dict[str, str]:
    if not row:
        return {}
    return {
        key: str(row[key])
        for key in ITEM_SCOPE_KEYS
        if row.get(key) not in (None, "")
    }


def _item_scope_from_filters(filters: dict | None) -> dict[str, str]:
    if not isinstance(filters, dict):
        return {}
    scope: dict[str, str] = {}
    for report_key, row_key in REPORT_SCOPE_KEYS.items():
        values = filters.get(report_key) or []
        if isinstance(values, list) and len(values) == 1:
            scope[row_key] = str(values[0])
    return scope


def _item_scope_from_tool_call(tool_call) -> dict[str, str]:
    scope = _item_scope_from_filters(tool_call.params.get("filters"))
    if tool_call.tool_name in {"zone_health_summary", "peer_benchmark"}:
        zone = _clean_text(tool_call.params.get("zone"))
        if zone:
            scope.setdefault("zone", zone)
    elif tool_call.tool_name == "trend_for_entity":
        entity_level = _clean_text(tool_call.params.get("entity_level"))
        entity_value = _clean_text(tool_call.params.get("entity_value"))
        if entity_level in {"zone", "city", "country"} and entity_value:
            scope.setdefault(entity_level, entity_value)
    return scope


def _extract_item_scope(chat_item: dict) -> dict[str, str]:
    response = chat_item["response"]
    for result in response.tool_results:
        if result.table_rows:
            scoped_row = next((row for row in result.table_rows if _item_scope_from_row(row)), None)
            if scoped_row:
                return _item_scope_from_row(scoped_row)
        if result.report and result.report.scope:
            derived_scope = _item_scope_from_filters(result.report.scope)
            if derived_scope:
                return derived_scope
    for call in response.plan.tool_calls:
        derived_scope = _item_scope_from_tool_call(call)
        if derived_scope:
            return derived_scope
    return {}


def _collect_report_scope(chat_items: list[dict]) -> dict[str, list[str]]:
    report_scope = _empty_report_scope()
    for chat_item in chat_items:
        response = chat_item["response"]
        for call in response.plan.tool_calls:
            _merge_scope_values(report_scope, _item_scope_from_tool_call(call))
            _merge_scope_values(report_scope, call.params.get("filters"))
        for result in response.tool_results:
            if result.report and result.report.scope:
                _merge_scope_values(report_scope, result.report.scope)
            for row in result.table_rows[:5]:
                row_scope = _item_scope_from_row(row)
                if row_scope:
                    _merge_scope_values(report_scope, row_scope)
    return {key: values for key, values in report_scope.items() if values}


def _result_evidence_lines(result) -> list[str]:
    evidence: list[str] = []
    _append_unique(evidence, result.summary)
    for line in result.evidence[:3]:
        _append_unique(evidence, line)
    if result.report:
        for line in result.report.executive_summary[:2]:
            _append_unique(evidence, line)
    return evidence[:6]


def _result_actions(result) -> list[str]:
    actions: list[str] = []
    if result.report:
        for action in result.report.priority_actions[:3]:
            _append_unique(actions, action)

    first_row = result.table_rows[0] if result.table_rows else {}
    if result.tool_name == "intervention_priority_scan":
        for row in result.table_rows[:2]:
            zone = _clean_text(row.get("zone"))
            reasons = _clean_text(row.get("reasons"))
            if zone:
                _append_unique(actions, f"Asignar plan de intervencion para {zone} por {reasons or 'mezcla de volumen y riesgo operativo'}.")
    elif result.tool_name == "high_volume_opportunity_scan":
        for row in result.table_rows[:2]:
            zone = _clean_text(row.get("zone"))
            metrics = _clean_text(row.get("underperforming_metrics"))
            if zone:
                _append_unique(actions, f"Priorizar mejora operativa en {zone} para capturar upside en {metrics or 'metricas de ejecucion'}.")
    elif result.tool_name == "anomaly_scan":
        zone = _clean_text(first_row.get("zone"))
        metric = _clean_text(first_row.get("metric"))
        if zone and metric:
            _append_unique(actions, f"Validar el cambio reciente de {metric} en {zone} antes de escalar decisiones.")
    elif result.tool_name == "deterioration_scan":
        zone = _clean_text(first_row.get("zone"))
        metric = _clean_text(first_row.get("metric"))
        if zone and metric:
            _append_unique(actions, f"Asignar owner y plan de recuperacion para {zone} por el deterioro sostenido en {metric}.")
    elif result.tool_name == "peer_benchmark":
        zone = _clean_text(first_row.get("zone"))
        metric = _clean_text(first_row.get("metric"))
        if zone and metric:
            _append_unique(actions, f"Comparar practicas operativas de {zone} contra sus pares para cerrar la brecha en {metric}.")
    elif result.tool_name == "zone_health_summary":
        zone = _clean_text(first_row.get("zone")) or _clean_text(first_row.get("city"))
        if zone:
            _append_unique(actions, f"Revisar la salud operativa de {zone} y atacar primero las metricas con menor desempeno relativo.")
    return actions[:4]


def _response_severity(response) -> str:
    severity_rank = {"high": 3, "medium": 2, "low": 1}
    strongest = "low"
    for result in response.tool_results:
        if result.report:
            for items in result.report.sections.values():
                for item in items:
                    if severity_rank.get(item.severity, 1) > severity_rank[strongest]:
                        strongest = item.severity
        if result.tool_name in {"intervention_priority_scan", "anomaly_scan", "deterioration_scan", "high_volume_opportunity_scan"} and result.table_rows:
            strongest = "high"
        elif result.table_rows and severity_rank[strongest] < severity_rank["medium"]:
            strongest = "medium"
    return strongest


def build_chat_session_report(chat_items: list[dict]) -> InsightReport:
    executive_summary: list[str] = []
    priority_actions: list[str] = []
    coverage_notes = [
        f"Reporte construido a partir de {len(chat_items)} preguntas respondidas en la sesion.",
        "El alcance depende de los temas y filtros explorados en la conversacion.",
    ]
    conversation_items: list[InsightItem] = []

    for chat_item in chat_items:
        response = chat_item["response"]
        question = _truncate_text(_clean_text(chat_item.get("query")), max_length=140) or "Consulta sin titulo"
        narrative = _answer_excerpt(response.answer)
        item_scope = _extract_item_scope(chat_item)
        item_evidence: list[str] = []
        item_actions: list[str] = []

        for result in response.tool_results:
            for evidence_line in _result_evidence_lines(result):
                _append_unique(item_evidence, evidence_line)
            for action in _result_actions(result):
                _append_unique(item_actions, action)
            if result.report:
                for summary_line in result.report.executive_summary[:2]:
                    _append_unique(executive_summary, summary_line)
                for note in result.report.coverage_notes[:3]:
                    _append_unique(coverage_notes, note)
            for note in result.coverage.notes[:2]:
                _append_unique(coverage_notes, note)

        if not item_evidence:
            _append_unique(item_evidence, narrative)
        if not item_actions:
            focus_label = item_scope.get("zone") or item_scope.get("city") or item_scope.get("country")
            if focus_label:
                _append_unique(item_actions, f"Profundizar el diagnostico operativo de {focus_label} y definir el siguiente owner.")
            else:
                _append_unique(item_actions, "Mantener seguimiento sobre este frente y profundizar si cambia la prioridad operativa.")

        _append_unique(executive_summary, narrative)
        for action in item_actions[:2]:
            _append_unique(priority_actions, action)

        conversation_items.append(
            InsightItem(
                category="conversation",
                severity=_response_severity(response),
                title=question,
                narrative=narrative,
                evidence=item_evidence[:6],
                recommendation=item_actions[0],
                scope=item_scope,
                why_it_matters=response.tool_results[0].summary if response.tool_results else None,
            )
        )

    if not executive_summary:
        executive_summary.append("La sesion no produjo hallazgos estructurados para resumir.")

    if not priority_actions:
        priority_actions.append("No se generaron acciones prioritarias a partir de la sesion actual.")

    return InsightReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        scope=_collect_report_scope(chat_items),
        executive_summary=executive_summary[:5],
        priority_actions=priority_actions[:5],
        sections={"conversation": conversation_items},
        coverage_notes=coverage_notes[:8],
    )


def _normalize_report_sections_payload(sections: dict[str, list]) -> dict[str, list[dict]]:
    normalized: dict[str, list[dict]] = {}
    for section_name, items in sections.items():
        normalized[section_name] = [
            item.model_dump() if hasattr(item, "model_dump") else dict(item)
            for item in items
        ]
    return normalized


def build_session_report(chat_items: list[dict], toolbox: AnalyticsToolbox) -> InsightReport:
    conversation_report = build_chat_session_report(chat_items)
    automatic_result = toolbox.build_executive_report(filters=conversation_report.scope)
    automatic_report = automatic_result.report

    if automatic_report is None:
        return conversation_report

    merged_sections = _normalize_report_sections_payload(automatic_report.sections)
    if conversation_report.sections.get("conversation"):
        merged_sections["conversation"] = _normalize_report_sections_payload(conversation_report.sections)["conversation"]

    merged_coverage_notes = list(
        dict.fromkeys(
            [
                f"El reporte automatico se genero con el alcance inferido de {len(chat_items)} preguntas de la sesion.",
                *automatic_report.coverage_notes,
                *conversation_report.coverage_notes,
            ]
        )
    )

    merged_priority_actions = list(
        dict.fromkeys(
            [
                *automatic_report.priority_actions,
                *conversation_report.priority_actions,
            ]
        )
    )

    merged_summary = automatic_report.executive_summary or conversation_report.executive_summary

    return InsightReport(
        generated_at=automatic_report.generated_at,
        scope=automatic_report.scope or conversation_report.scope,
        executive_summary=merged_summary[:5],
        priority_actions=merged_priority_actions[:5],
        sections=merged_sections,
        coverage_notes=merged_coverage_notes[:10],
    )


def render_supporting_result(result, key_prefix: str) -> None:
    friendly_name = TOOL_LABELS.get(result.tool_name, result.tool_name.replace("_", " ").title())
    st.markdown(f"**{friendly_name}**")
    st.caption(result.summary)

    if result.chart:
        render_chart(result.chart, key=f"{key_prefix}_{result.tool_name}_chart")

    if result.table_rows:
        table_df = pd.DataFrame(result.table_rows)
        st.dataframe(table_df, width="stretch")
        st.download_button(
            "Descargar CSV",
            data=_csv_bytes(result.table_rows),
            file_name=f"{result.tool_name}.csv",
            mime="text/csv",
            key=f"{key_prefix}_{result.tool_name}_csv",
            width="stretch",
        )

    if result.evidence and (not result.chart and not result.table_rows):
        st.markdown("**Evidencia clave**")
        for evidence_line in result.evidence[:4]:
            st.markdown(f"- {evidence_line}")

    if result.coverage.notes:
        st.info(" ".join(result.coverage.notes))


def ask_and_store(query: str) -> None:
    response = agent.respond(query, st.session_state.agent_memory)
    st.session_state.chat_history.append({"query": query, "response": response})
    st.session_state.latest_report = None


try:
    toolbox, agent = get_runtime(_runtime_cache_signature())
except ValueError as exc:
    st.error(str(exc))
    st.stop()

if "agent_memory" not in st.session_state:
    st.session_state.agent_memory = {}
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []
if "latest_report" not in st.session_state:
    st.session_state.latest_report = None

with st.sidebar:
    st.markdown("## Sesion")
    st.metric("Preguntas", len(st.session_state.chat_history))
    st.metric("Gemini", "Activo")

    if st.button("Limpiar conversacion", width="stretch"):
        st.session_state.chat_history = []
        st.session_state.agent_memory = {}
        st.session_state.latest_report = None
        st.rerun()

    st.divider()
    st.markdown("## Reporte")
    st.caption("Sin preguntas, el reporte sale del dataset completo. Si ya hubo conversacion, usa el alcance inferido de la sesion.")

    if not st.session_state.chat_history:
        if st.button("Generar reporte", width="stretch"):
            st.session_state.latest_report = toolbox.build_executive_report().report
    else:
        available_questions = len(st.session_state.chat_history)
        if available_questions == 1:
            include_count = 1
            st.caption("Preguntas incluidas: 1")
        else:
            include_count = st.slider(
                "Preguntas incluidas",
                min_value=1,
                max_value=available_questions,
                value=available_questions,
            )
        selected_chat_items = st.session_state.chat_history[-include_count:]
        with st.expander("Conversacion incluida", expanded=False):
            for idx, chat_item in enumerate(selected_chat_items, start=1):
                st.markdown(f"{idx}. {_clean_text(chat_item['query'])}")

        if st.button("Generar reporte", width="stretch"):
            st.session_state.latest_report = build_session_report(selected_chat_items, toolbox)

    if st.session_state.latest_report is not None:
        report = st.session_state.latest_report
        markdown_text = render_report_markdown(report)
        pdf_bytes = report_to_pdf_bytes(report)
        report_json = json.dumps(report.model_dump(), indent=2, ensure_ascii=False)

        if report.executive_summary:
            st.markdown("**Que debes saber hoy**")
            for line in report.executive_summary[:3]:
                st.markdown(f"- {humanize_report_text(line)}")

        if report.priority_actions:
            st.markdown("**Que haria hoy**")
            for line in report.priority_actions[:3]:
                st.markdown(f"- {humanize_report_text(line)}")

        st.download_button(
            "Descargar Markdown",
            data=markdown_text.encode("utf-8"),
            file_name="executive_report.md",
            mime="text/markdown",
            width="stretch",
        )
        st.download_button(
            "Descargar PDF",
            data=pdf_bytes,
            file_name="executive_report.pdf",
            mime="application/pdf",
            width="stretch",
        )
        st.download_button(
            "Descargar JSON",
            data=report_json.encode("utf-8"),
            file_name="executive_report.json",
            mime="application/json",
            width="stretch",
        )


st.title("Operations Analytics")
st.caption("Consulta metricas operativas y genera un reporte ejecutivo.")

prompt_columns = st.columns(2)
for idx, quick_prompt in enumerate(QUICK_PROMPTS):
    column = prompt_columns[idx % 2]
    if column.button(quick_prompt, key=f"quick_prompt_{idx}", width="stretch"):
        ask_and_store(quick_prompt)
        st.rerun()

for item_index, item in enumerate(st.session_state.chat_history):
    response = item["response"]
    with st.chat_message("user"):
        st.write(item["query"])
    with st.chat_message("assistant"):
        st.write(response.answer)

        has_support = bool(response.tool_results or response.warnings)
        if has_support:
            with st.expander("Ver soporte analitico", expanded=False):
                for tool_idx, tool_result in enumerate(response.tool_results):
                    render_supporting_result(
                        tool_result,
                        key_prefix=f"chat_{item_index}_{tool_idx}",
                    )
                if response.warnings:
                    st.warning("\n".join(response.warnings))


latest_item = st.session_state.chat_history[-1] if st.session_state.chat_history else None
if latest_item:
    follow_ups = latest_item["response"].follow_up_questions
    if follow_ups:
        st.markdown("**Siguientes preguntas sugeridas**")
        followup_cols = st.columns(len(follow_ups))
        selected_follow_up: str | None = None
        for idx, (column, suggestion) in enumerate(zip(followup_cols, follow_ups)):
            label = suggestion if len(suggestion) <= 52 else suggestion[:49] + "..."
            if column.button(
                label,
                key=f"followup_{len(st.session_state.chat_history)}_{idx}",
                help=suggestion,
                width="stretch",
            ):
                selected_follow_up = suggestion
        if selected_follow_up:
            ask_and_store(selected_follow_up)
            st.rerun()


user_prompt = st.chat_input("Haz una pregunta operativa")
if user_prompt:
    ask_and_store(user_prompt)
    st.rerun()
