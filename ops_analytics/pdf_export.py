from __future__ import annotations

from pathlib import Path
import textwrap

import fitz

from .models import InsightReport
from .report import (
    SECTION_TITLES,
    _format_generated_at,
    humanize_report_text,
    ordered_report_sections,
)


def _build_scope_lines(scope: dict) -> list[str]:
    labels = {
        "countries": "Paises",
        "cities": "Ciudades",
        "zones": "Zonas",
        "zone_types": "Tipos de zona",
        "zone_prioritizations": "Priorizaciones",
    }
    lines = [
        f"- {label}: {humanize_report_text(', '.join(str(value) for value in values))}"
        for key, label in labels.items()
        if (values := scope.get(key, []))
    ]
    return lines or ["- Dataset completo"]


def _render_location(scope: dict) -> str | None:
    location_parts = []
    for key in ("country", "city", "zone", "zone_type", "zone_prioritization"):
        value = scope.get(key)
        if value:
            location_parts.append(str(value))
    if not location_parts:
        return None
    return " / ".join(location_parts)


def _build_lines(report: InsightReport) -> list[tuple[str, float, str]]:
    lines: list[tuple[str, float, str]] = [
        ("Reporte Ejecutivo de Operaciones", 18, "Helvetica-Bold"),
        ("", 11, "helv"),
        (f"Generado en: {_format_generated_at(report.generated_at)}", 10, "helv"),
    ]

    if report.executive_summary:
        lines.extend([("", 11, "helv"), ("Que Debes Saber Hoy", 14, "Helvetica-Bold")])
        for summary_line in report.executive_summary:
            lines.append((f"- {humanize_report_text(summary_line)}", 11, "helv"))

    if report.priority_actions:
        lines.extend([("", 11, "helv"), ("Que Haria Hoy", 14, "Helvetica-Bold")])
        for action in report.priority_actions:
            lines.append((f"- {humanize_report_text(action)}", 11, "helv"))

    main_sections, appendix_sections = ordered_report_sections(report)

    if any(report.sections.get(section_key) for section_key in main_sections):
        lines.extend([("", 11, "helv"), ("Donde Actuar Primero", 14, "Helvetica-Bold")])
    for section_key in main_sections:
        items = report.sections.get(section_key, [])
        lines.extend([("", 11, "helv"), (SECTION_TITLES.get(section_key, section_key.title()), 13, "Helvetica-Bold")])
        if not items:
            lines.append(("No se detectaron hallazgos que superen los umbrales configurados.", 11, "helv"))
            continue
        for item in items:
            severity_labels = {
                "high": "Alta",
                "medium": "Media",
                "low": "Baja",
            }
            lines.extend([("", 11, "helv"), (humanize_report_text(item.title), 12, "Helvetica-Bold")])
            location_text = _render_location(item.scope)
            if location_text:
                lines.append((f"Ubicacion: {humanize_report_text(location_text)}", 10, "helv"))
            lines.append((f"Severidad: {severity_labels.get(item.severity, item.severity.title())}", 10, "helv"))
            if item.score is not None:
                lines.append((f"Score: {float(item.score):.2f}", 10, "helv"))
            lines.extend(
                [
                    (humanize_report_text(item.narrative), 11, "helv"),
                    (f"Accion sugerida: {humanize_report_text(item.recommendation)}", 11, "helv"),
                ]
            )
            if item.why_it_matters:
                lines.append((f"Por que importa: {humanize_report_text(item.why_it_matters)}", 11, "helv"))
            for evidence_line in item.evidence:
                lines.append((f"- {humanize_report_text(evidence_line)}", 10, "helv"))

    if any(report.sections.get(section_key) for section_key in appendix_sections):
        lines.extend([("", 11, "helv"), ("Anexo Analitico", 14, "Helvetica-Bold")])
    for section_key in appendix_sections:
        items = report.sections.get(section_key, [])
        lines.extend([("", 11, "helv"), (SECTION_TITLES.get(section_key, section_key.title()), 13, "Helvetica-Bold")])
        if not items:
            lines.append(("No se detectaron hallazgos que superen los umbrales configurados.", 11, "helv"))
            continue
        for item in items:
            severity_labels = {
                "high": "Alta",
                "medium": "Media",
                "low": "Baja",
            }
            lines.extend([("", 11, "helv"), (humanize_report_text(item.title), 12, "Helvetica-Bold")])
            location_text = _render_location(item.scope)
            if location_text:
                lines.append((f"Ubicacion: {humanize_report_text(location_text)}", 10, "helv"))
            lines.append((f"Severidad: {severity_labels.get(item.severity, item.severity.title())}", 10, "helv"))
            if item.score is not None:
                lines.append((f"Score: {float(item.score):.2f}", 10, "helv"))
            lines.extend(
                [
                    (humanize_report_text(item.narrative), 11, "helv"),
                    (f"Accion sugerida: {humanize_report_text(item.recommendation)}", 11, "helv"),
                ]
            )
            if item.why_it_matters:
                lines.append((f"Por que importa: {humanize_report_text(item.why_it_matters)}", 11, "helv"))
            for evidence_line in item.evidence:
                lines.append((f"- {humanize_report_text(evidence_line)}", 10, "helv"))

    if report.coverage_notes:
        lines.extend([("", 11, "helv"), ("Notas Metodologicas", 14, "Helvetica-Bold")])
        for note in report.coverage_notes:
            lines.append((f"- {humanize_report_text(note)}", 11, "helv"))

    if report.scope:
        lines.extend([("", 11, "helv"), ("Alcance Analitico", 14, "Helvetica-Bold")])
        lines.extend((line, 10, "helv") for line in _build_scope_lines(report.scope))
    return lines


def report_to_pdf_bytes(report: InsightReport) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    width = page.rect.width
    height = page.rect.height
    x_margin = 50
    y_margin = 50
    y_cursor = y_margin

    for raw_text, font_size, font_name in _build_lines(report):
        wrapped_lines = [""] if raw_text == "" else textwrap.wrap(raw_text, width=96)
        for line in wrapped_lines:
            line_height = font_size + 6
            if y_cursor + line_height > height - y_margin:
                page = doc.new_page()
                y_cursor = y_margin
            page.insert_text(
                point=(x_margin, y_cursor),
                text=line,
                fontname=font_name,
                fontsize=font_size,
            )
            y_cursor += line_height

    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def save_report_pdf(report: InsightReport, output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(report_to_pdf_bytes(report))
    return path
