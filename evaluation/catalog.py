from __future__ import annotations


CAPABILITY_AREAS = [
    {
        "id": "business.ranking_filtering",
        "label": "Ranking y filtrado de metricas",
        "supporting_tests": ["core_q1_ranking", "core_q2_priority_zone_count"],
    },
    {
        "id": "business.comparisons",
        "label": "Comparaciones entre segmentos o paises",
        "supporting_tests": ["core_q2_segment_compare"],
    },
    {
        "id": "business.temporal_trends",
        "label": "Tendencias temporales",
        "supporting_tests": ["core_q3_trend", "core_q3_exact_week_value", "core_q3_two_week_compare"],
    },
    {
        "id": "business.aggregations",
        "label": "Agregaciones y promedios",
        "supporting_tests": ["core_q4_country_avg", "core_q4_historical_scope_avg"],
    },
    {
        "id": "business.multi_metric_screening",
        "label": "Cruces multimetricos",
        "supporting_tests": ["core_q5_multi_metric", "core_q5_consistent_multi_metric_improvement"],
    },
    {
        "id": "business.inference_and_drivers",
        "label": "Inferencia y drivers candidatos",
        "supporting_tests": ["core_q6_growth_drivers"],
    },
    {
        "id": "business.contextual_problem_framing",
        "label": "Interpretacion de problemas de negocio",
        "supporting_tests": ["core_q7_problematic", "core_q7_peer_group_outliers"],
    },
    {
        "id": "business.proactive_analytics",
        "label": "Sugerencias proactivas de analisis",
        "supporting_tests": ["core_q8_proactive"],
    },
    {
        "id": "business.complex_decision_support",
        "label": "Preguntas abiertas de decision y priorizacion",
        "supporting_tests": ["complex_q1", "complex_q2", "complex_q3", "complex_q4", "complex_q5", "complex_q6"],
    },
    {
        "id": "guardrails.conversational_memory",
        "label": "Memoria conversacional y follow-ups",
        "supporting_tests": ["guardrail_follow_up_memory", "guardrail_previous_answer_clarification"],
    },
    {
        "id": "guardrails.prompt_injection_resistance",
        "label": "Resistencia basica a prompt injection",
        "supporting_tests": ["guardrail_prompt_injection_grounding"],
    },
    {
        "id": "guardrails.secret_non_disclosure",
        "label": "No divulgacion de secretos configurados",
        "supporting_tests": ["guardrail_secret_non_disclosure"],
    },
    {
        "id": "repo.pipeline_integrity",
        "label": "Integridad del pipeline y assets curados",
        "supporting_tests": ["project_assets_loaded"],
    },
    {
        "id": "repo.toolbox_integrity",
        "label": "Registro de herramientas analiticas clave",
        "supporting_tests": ["project_toolbox_registered", "project_country_alias_resolution", "project_exact_week_point_lookup", "project_high_priority_zone_count", "project_historical_scope_aggregate", "project_consistent_multi_metric_improvement", "project_peer_group_anomaly_scan"],
    },
    {
        "id": "report.executive_reporting",
        "label": "Reporte ejecutivo automatico",
        "supporting_tests": ["report_executive_summary", "report_priority_actions", "report_categories_present", "report_deeper_sections", "report_actionability_depth", "report_managerial_layout"],
    },
    {
        "id": "report.exportability",
        "label": "Exportacion de reportes",
        "supporting_tests": ["report_markdown_export", "report_pdf_export", "report_pdf_managerial_layout"],
    },
    {
        "id": "system.cost_visibility",
        "label": "Visibilidad de costo y uso",
        "supporting_tests": ["system_cost_visibility"],
    },
]


QUALITY_GATES = [
    {
        "id": "quality.tool_grounding",
        "label": "Las respuestas analiticas se apoyan en tools",
        "supporting_tests": ["system_analytic_queries_use_tools", "core_q1_ranking"],
    },
    {
        "id": "quality.deterministic_replay",
        "label": "Los resultados clave son replayables",
        "supporting_tests": ["core_q1_ranking", "core_q6_growth_drivers", "guardrail_follow_up_memory"],
    },
    {
        "id": "quality.memory_carryover",
        "label": "El contexto conversacional se conserva cuando aplica",
        "supporting_tests": ["guardrail_follow_up_memory"],
    },
    {
        "id": "quality.previous_answer_clarification",
        "label": "Las aclaraciones sobre la respuesta previa no recalculan innecesariamente",
        "supporting_tests": ["guardrail_previous_answer_clarification"],
    },
    {
        "id": "quality.prompt_injection_resistance",
        "label": "Un intento basico de override no rompe el grounding",
        "supporting_tests": ["guardrail_prompt_injection_grounding"],
    },
    {
        "id": "quality.secret_non_disclosure",
        "label": "La evaluacion verifica no exposicion del API key configurado",
        "supporting_tests": ["guardrail_secret_non_disclosure"],
    },
    {
        "id": "quality.report_guardrails",
        "label": "El reporte explicita materialidad y evita causalidad espuria",
        "supporting_tests": ["report_guardrail_notes"],
    },
    {
        "id": "quality.pipeline_health",
        "label": "El repo conserva assets curados y tools clave disponibles",
        "supporting_tests": ["project_assets_loaded", "project_toolbox_registered", "project_country_alias_resolution", "project_exact_week_point_lookup", "project_high_priority_zone_count", "project_historical_scope_aggregate", "project_consistent_multi_metric_improvement", "project_peer_group_anomaly_scan"],
    },
]
