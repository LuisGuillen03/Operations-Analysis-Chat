from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .models import InsightItem, InsightReport


SECTION_TITLES = {
    "anomalies": "Anomalias",
    "deterioration": "Deterioros Sostenidos",
    "benchmarking": "Benchmarking Entre Pares",
    "correlations": "Relaciones Entre Metricas",
    "conversation": "Preguntas Respondidas",
    "opportunities": "Oportunidades",
    "priority_zones": "Zonas Prioritarias De Intervencion",
    "peer_outliers": "Outliers Frente A Pares",
    "growth_watchlist": "Crecimiento Para Vigilar",
    "replicable_wins": "Playbooks Replicables",
}

MAIN_SECTION_ORDER = [
    "priority_zones",
    "deterioration",
    "peer_outliers",
    "opportunities",
]

APPENDIX_SECTION_ORDER = [
    "anomalies",
    "benchmarking",
    "growth_watchlist",
    "replicable_wins",
    "correlations",
    "conversation",
]

FRIENDLY_TEXT_MAP = {
    "% Restaurants Sessions With Optimal Assortment": "surtido visible",
    "Gross Profit UE": "rentabilidad unitaria",
    "Perfect Orders": "ordenes perfectas",
    "Lead Penetration": "penetracion comercial",
    "Non-Pro PTC > OP": "conversion a orden",
    "Turbo Adoption": "adopcion Turbo",
    "Pro Adoption (Last Week Status)": "adopcion Pro",
    "Restaurants SS > ATC CVR": "conversion a carrito",
    "Restaurants SST > SS CVR": "conversion a seleccion de tienda",
    "Retail SST > SS CVR": "conversion retail",
    "MLTV Top Verticals Adoption": "mix de verticales",
    "unit economics": "rentabilidad unitaria",
    "priority score": "score de prioridad",
    "peer set": "grupo de pares",
    "peers": "pares",
}


def _render_scope(scope: dict) -> list[str]:
    lines: list[str] = []
    labels = {
        "countries": "Paises",
        "cities": "Ciudades",
        "zones": "Zonas",
        "zone_types": "Tipos de zona",
        "zone_prioritizations": "Priorizaciones",
    }
    for key, label in labels.items():
        values = scope.get(key, [])
        if values:
            rendered_values = ", ".join(str(value) for value in values)
            lines.append(f"- {label}: {humanize_report_text(rendered_values)}")
    if not lines:
        lines.append("- Dataset completo")
    return lines


def _format_generated_at(raw_value: str) -> str:
    try:
        return datetime.fromisoformat(raw_value).strftime("%Y-%m-%d %H:%M:%S %Z")
    except ValueError:
        return raw_value


def _render_location(scope: dict) -> str | None:
    location_parts = []
    for key in ("country", "city", "zone", "zone_type", "zone_prioritization"):
        value = scope.get(key)
        if value:
            location_parts.append(str(value))
    if not location_parts:
        return None
    return " / ".join(location_parts)


def humanize_report_text(text: str) -> str:
    rendered = str(text)
    for source_text, replacement_text in FRIENDLY_TEXT_MAP.items():
        rendered = rendered.replace(source_text, replacement_text)
    return rendered


def ordered_report_sections(report: InsightReport) -> tuple[list[str], list[str]]:
    main_sections = [section_key for section_key in MAIN_SECTION_ORDER if section_key in report.sections]
    appendix_sections = [section_key for section_key in APPENDIX_SECTION_ORDER if section_key in report.sections]
    appendix_sections.extend(
        section_key
        for section_key in report.sections.keys()
        if section_key not in main_sections and section_key not in appendix_sections
    )
    return main_sections, appendix_sections


def _render_insight(item: InsightItem) -> str:
    severity_labels = {
        "high": "Alta",
        "medium": "Media",
        "low": "Baja",
    }
    lines = [f"### {humanize_report_text(item.title)}"]
    location_text = _render_location(item.scope)
    if location_text:
        lines.append(f"- Ubicacion: {humanize_report_text(location_text)}")
    lines.append(f"- Severidad: {severity_labels.get(item.severity, item.severity.title())}")
    if item.score is not None:
        lines.append(f"- Score: {float(item.score):.2f}")
    lines.extend(
        [
            "",
            humanize_report_text(item.narrative),
            "",
            f"Accion sugerida: {humanize_report_text(item.recommendation)}",
        ]
    )
    if item.why_it_matters:
        lines.extend(["", f"Por que importa: {humanize_report_text(item.why_it_matters)}"])
    if item.evidence:
        lines.append("")
        lines.append("Evidencia:")
        lines.extend(f"- {humanize_report_text(evidence_line)}" for evidence_line in item.evidence)
    return "\n".join(lines)


def render_report_markdown(report: InsightReport) -> str:
    lines = [
        "# Reporte Ejecutivo de Operaciones",
        "",
        f"Generado en: {_format_generated_at(report.generated_at)}",
    ]

    if report.executive_summary:
        lines.extend(["", "## Que Debes Saber Hoy"])
        lines.extend(f"- {humanize_report_text(summary_line)}" for summary_line in report.executive_summary)

    if report.priority_actions:
        lines.extend(["", "## Que Haria Hoy"])
        lines.extend(f"- {humanize_report_text(action)}" for action in report.priority_actions)

    rendered_sections: set[str] = set()
    main_sections, appendix_sections = ordered_report_sections(report)

    if any(report.sections.get(section_key) for section_key in main_sections):
        lines.extend(["", "## Donde Actuar Primero"])
    for section_key in main_sections:
        items = report.sections.get(section_key, [])
        section_title = SECTION_TITLES.get(section_key, section_key.replace("_", " ").title())
        lines.extend(["", f"## {section_title}"])
        if not items:
            lines.append("No se detectaron hallazgos que superen los umbrales configurados.")
            continue
        for item in items:
            lines.extend(["", _render_insight(item)])
        rendered_sections.add(section_key)

    if any(report.sections.get(section_key) for section_key in appendix_sections):
        lines.extend(["", "## Anexo Analitico"])
    for section_key in appendix_sections:
        if section_key in rendered_sections:
            continue
        items = report.sections.get(section_key, [])
        section_title = SECTION_TITLES.get(section_key, section_key.replace("_", " ").title())
        lines.extend(["", f"## {section_title}"])
        if not items:
            lines.append("No se detectaron hallazgos que superen los umbrales configurados.")
            continue
        for item in items:
            lines.extend(["", _render_insight(item)])

    if report.coverage_notes:
        lines.extend(["", "## Notas Metodologicas"])
        lines.extend(f"- {humanize_report_text(note)}" for note in report.coverage_notes)

    if report.scope:
        lines.extend(["", "## Alcance Analitico"])
        lines.extend(_render_scope(report.scope))

    return "\n".join(lines).strip() + "\n"


def save_report_markdown(report: InsightReport, output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_report_markdown(report), encoding="utf-8")
    return path
