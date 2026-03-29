from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import combinations
import re
from typing import Any, Callable
import unicodedata

import pandas as pd
from rapidfuzz import fuzz, process

from .models import (
    ChartKind,
    ChartSpec,
    CoverageInfo,
    FilterSpec,
    InsightItem,
    InsightReport,
    ToolResult,
    ToolSpec,
)
from .pipeline import PipelineArtifacts, load_project_assets
from .semantic import SemanticLayer, build_semantic_layer


FILTER_COLUMN_MAP = {
    "countries": "country",
    "cities": "city",
    "zones": "zone",
    "zone_types": "zone_type",
    "zone_prioritizations": "zone_prioritization",
}
SEGMENT_SCOPE_FIELDS = ("zone_types", "zone_prioritizations")
FILTER_SINGULAR_LABEL = {
    "countries": "country",
    "cities": "city",
    "zones": "zone",
    "zone_types": "zone type",
    "zone_prioritizations": "zone prioritization",
}
COUNTRY_REFERENCE = {
    "AR": {"name": "Argentina", "aliases": ["argentina", "arg"]},
    "BR": {"name": "Brazil", "aliases": ["brasil", "brazil", "bra"]},
    "CL": {"name": "Chile", "aliases": ["chile", "chl"]},
    "CO": {"name": "Colombia", "aliases": ["colombia", "col"]},
    "CR": {"name": "Costa Rica", "aliases": ["costa rica", "cri"]},
    "EC": {"name": "Ecuador", "aliases": ["ecuador", "ecu"]},
    "MX": {"name": "Mexico", "aliases": ["mexico", "mex"]},
    "PE": {"name": "Peru", "aliases": ["peru", "per"]},
    "UY": {"name": "Uruguay", "aliases": ["uruguay", "ury"]},
}


def _normalize_lookup_token(value: Any) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or "").strip().lower())
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii")
    compact = re.sub(r"[^a-z0-9]+", " ", ascii_value)
    return " ".join(compact.split())


@dataclass
class ToolExecution:
    name: str
    handler: Callable[..., ToolResult]
    spec: ToolSpec


class AnalyticsToolbox:
    def __init__(
        self,
        fact_weekly_df: pd.DataFrame,
        dim_zones_df: pd.DataFrame,
        semantic_layer: SemanticLayer | None = None,
    ) -> None:
        self.fact_weekly = fact_weekly_df.copy()
        self.dim_zones = dim_zones_df.copy()
        self.semantic = semantic_layer or build_semantic_layer()
        self.available_country_codes = sorted(
            {
                str(value).strip().upper()
                for value in self.dim_zones["country"].dropna().astype(str).tolist()
                if str(value).strip()
            }
        )
        self.country_alias_map = self._build_country_alias_map()
        self.executions: dict[str, ToolExecution] = {}
        self._register_base_tools()
        self._register_extended_tools()

    @classmethod
    def from_artifacts(cls, artifacts: PipelineArtifacts | None = None) -> "AnalyticsToolbox":
        runtime_artifacts = artifacts or load_project_assets()
        return cls(
            fact_weekly_df=runtime_artifacts.fact_weekly_df,
            dim_zones_df=runtime_artifacts.dim_zones_df,
        )

    def _register(self, name: str, handler: Callable[..., ToolResult], description: str, allowed_params: dict[str, str], output_schema: str) -> None:
        self.executions[name] = ToolExecution(
            name=name,
            handler=handler,
            spec=ToolSpec(
                name=name,
                description=description,
                allowed_params=allowed_params,
                output_schema=output_schema,
            ),
        )

    def _register_base_tools(self) -> None:
        self._register(
            name="rank_zones_by_metric",
            handler=self.rank_zones_by_metric,
            description="Ranks zones by a single metric on the latest available week.",
            allowed_params={
                "metric": "Canonical metric name or alias.",
                "filters": "Optional filters by country, city, zone, zone type or prioritization.",
                "top_n": "Maximum rows to return.",
                "order": "desc for highest values, asc for lowest values.",
            },
            output_schema="table_rows(country, city, zone, value) + bar chart + coverage",
        )
        self._register(
            name="compare_segments_or_countries",
            handler=self.compare_segments_or_countries,
            description="Aggregates a metric by country, zone_type or zone_prioritization.",
            allowed_params={
                "metric": "Canonical metric name or alias.",
                "compare_by": "country, zone_type or zone_prioritization.",
                "filters": "Optional scope filters.",
                "aggregation": "mean, median, min, max or sum.",
            },
            output_schema="table_rows(compare_by, aggregated_value) + bar chart + coverage",
        )
        self._register(
            name="trend_for_entity",
            handler=self.trend_for_entity,
            description="Returns the time series of one metric for a zone, city or country.",
            allowed_params={
                "metric": "Canonical metric name or alias.",
                "entity_level": "zone, city or country.",
                "entity_value": "Entity name to resolve.",
                "filters": "Optional scope filters that disambiguate entity names.",
            },
            output_schema="table_rows(week_label, value) + line chart + coverage",
        )
        self._register(
            name="metric_value_for_entity_at_week",
            handler=self.metric_value_for_entity_at_week,
            description="Returns the exact observed value of one metric for a zone, city or country at a specific week label such as L0W_ROLL or L3W.",
            allowed_params={
                "metric": "Canonical metric name or alias.",
                "entity_level": "zone, city or country.",
                "entity_value": "Entity name to resolve.",
                "week_label": "Specific week label like L0W_ROLL, L3W_ROLL or L0W.",
                "filters": "Optional scope filters that disambiguate entity names.",
            },
            output_schema="table_rows(country, city, entity_level, entity_value, week_label, value, display_value) + coverage",
        )
        self._register(
            name="count_entities_by_dimension",
            handler=self.count_entities_by_dimension,
            description="Counts distinct zones, cities or countries in the zone dimension table, optionally grouped by another dimension such as city or zone_prioritization.",
            allowed_params={
                "entity_level": "zone, city or country.",
                "filters": "Optional filters by country, city, zone, zone type or prioritization.",
                "group_by": "Optional grouping dimension: country, city, zone, zone_type or zone_prioritization.",
                "top_n": "Maximum rows to return when grouped.",
                "order": "desc for highest counts, asc for lowest counts.",
            },
            output_schema="table_rows(group, entity_count) + optional bar chart + coverage",
        )
        self._register(
            name="consistent_metric_change_scan",
            handler=self.consistent_metric_change_scan,
            description="Finds zones, cities or countries that show consistent improvement or deterioration across multiple selected metrics between two explicit week labels.",
            allowed_params={
                "metrics": "List of canonical metric names or aliases to evaluate together.",
                "entity_level": "zone, city or country.",
                "filters": "Optional filters by country, city, zone, zone type or prioritization.",
                "start_week_label": "Starting week label like L8W or L8W_ROLL.",
                "end_week_label": "Ending week label like L0W or L0W_ROLL.",
                "min_matching_metrics": "Minimum number of metrics that must match the desired signal.",
                "desired_signal": "improvement or deterioration.",
                "top_n": "Maximum entities to return.",
            },
            output_schema="table_rows(country, city, zone_or_entity, matching_metric_count, matching_metrics, metric_change_details) + coverage",
        )
        self._register(
            name="rank_entities_by_metric_change",
            handler=self.rank_entities_by_metric_change,
            description="Ranks zones, cities or countries by the largest increase or decrease in one metric over a lookback window.",
            allowed_params={
                "metric": "Canonical metric name or alias.",
                "entity_level": "zone, city or country.",
                "filters": "Optional scope filters.",
                "top_n": "Maximum rows to return.",
                "growth_weeks": "Lookback window in weeks.",
                "change_direction": "increase or decrease.",
                "ranking_basis": "absolute_change or relative_change. When omitted, bounded metrics default to absolute_change and other metrics to relative_change.",
            },
            output_schema="table_rows(country, city, zone_or_entity, start_value, end_value, change, relative_change) + bar chart + coverage",
        )
        self._register(
            name="aggregate_metric",
            handler=self.aggregate_metric,
            description="Computes a single aggregate or grouped aggregates on the latest week or on a specific requested week label.",
            allowed_params={
                "metric": "Canonical metric name or alias.",
                "group_by": "Optional grouping dimension.",
                "filters": "Optional scope filters.",
                "aggregation": "mean, median, min, max or sum.",
                "week_label": "Optional specific week label like L1W or L3W_ROLL. When omitted, uses the latest available week.",
            },
            output_schema="table_rows(group, aggregated_value) + optional bar chart + coverage",
        )
        self._register(
            name="multi_metric_screen",
            handler=self.multi_metric_screen,
            description="Finds zones with high or low combinations across two metrics.",
            allowed_params={
                "primary_metric": "Canonical metric name or alias.",
                "secondary_metric": "Canonical metric name or alias.",
                "primary_condition": "high or low.",
                "secondary_condition": "high or low.",
                "filters": "Optional scope filters.",
                "top_n": "Maximum rows to return.",
            },
            output_schema="table_rows(zone, primary_value, secondary_value) + scatter chart + coverage",
        )
        self._register(
            name="correlation_scan",
            handler=self.correlation_scan,
            description="Computes metric-to-metric correlations on the latest week.",
            allowed_params={
                "metrics": "Optional list of metrics to limit the scan.",
                "filters": "Optional scope filters.",
                "top_n": "Maximum pairs to return.",
            },
            output_schema="table_rows(metric_left, metric_right, correlation, sample_size) + bar chart",
        )

    def _register_extended_tools(self) -> None:
        self._register(
            name="orders_growth_with_candidate_drivers",
            handler=self.orders_growth_with_candidate_drivers,
            description="Finds zones with the strongest order growth and likely contributing metrics.",
            allowed_params={
                "filters": "Optional scope filters.",
                "top_n": "Maximum rows to return.",
                "growth_weeks": "Lookback window in weeks.",
            },
            output_schema="table_rows(zone, order_growth_pct, current_orders, candidate_drivers) + bar chart + coverage",
        )
        self._register(
            name="peer_benchmark",
            handler=self.peer_benchmark,
            description="Benchmarks one zone against a peer group.",
            allowed_params={
                "metric": "Canonical metric name or alias.",
                "zone": "Zone name to benchmark.",
                "filters": "Optional scope filters to disambiguate zone names.",
                "peer_basis": "country_zone_type or country.",
            },
            output_schema="table_rows(zone, metric_value, peer_average, percentile) + evidence + coverage",
        )
        self._register(
            name="anomaly_scan",
            handler=self.anomaly_scan,
            description="Detects anomalies either week-over-week or versus city/country peer groups.",
            allowed_params={
                "metric": "Optional metric alias. When omitted, scans all metrics.",
                "entity_level": "zone, city or country.",
                "filters": "Optional scope filters.",
                "comparison_basis": "week_over_week or peer_group.",
                "peer_level": "city, country or city_or_country when using peer_group.",
                "top_n": "Maximum rows to return.",
            },
            output_schema="table_rows(metric, zone, previous_value, current_value, change) + bar chart + coverage",
        )
        self._register(
            name="deterioration_scan",
            handler=self.deterioration_scan,
            description="Detects consistent multi-week deterioration.",
            allowed_params={
                "metric": "Optional metric alias. When omitted, scans all metrics.",
                "filters": "Optional scope filters.",
                "top_n": "Maximum rows to return.",
                "streak": "Minimum consecutive adverse weeks.",
            },
            output_schema="table_rows(metric, zone, start_value, end_value, deterioration_score) + bar chart + coverage",
        )
        self._register(
            name="build_executive_report",
            handler=self.build_executive_report,
            description="Generates a structured executive report across anomalies, trends, benchmarking, correlations and opportunities.",
            allowed_params={
                "filters": "Optional scope filters.",
            },
            output_schema="InsightReport + coverage notes + executive summary",
        )
        self._register(
            name="zone_health_summary",
            handler=self.zone_health_summary,
            description="Summarizes the operational health of a specific zone using key metrics, anomalies and peer context.",
            allowed_params={
                "zone": "Zone name to summarize.",
                "filters": "Optional scope filters to disambiguate the zone.",
            },
            output_schema="table_rows(metric, value, benchmark_note) + textual health summary",
        )
        self._register(
            name="intervention_priority_scan",
            handler=self.intervention_priority_scan,
            description="Ranks zones that deserve intervention based on volume, anomalies, deterioration and opportunity signals.",
            allowed_params={
                "filters": "Optional scope filters.",
                "top_n": "Maximum rows to return.",
            },
            output_schema="table_rows(zone, priority_score, reasons) + bar chart + coverage",
        )
        self._register(
            name="suggest_follow_up_analyses",
            handler=self.suggest_follow_up_analyses,
            description="Provides proactive next analyses based on the current data scope.",
            allowed_params={
                "filters": "Optional scope filters.",
                "metric": "Optional metric alias to focus the suggestions.",
            },
            output_schema="table_rows(suggestion, rationale)",
        )
        self._register(
            name="high_volume_opportunity_scan",
            handler=self.high_volume_opportunity_scan,
            description="Finds high-volume zones with execution metrics below the scoped median.",
            allowed_params={
                "filters": "Optional scope filters.",
                "top_n": "Maximum rows to return.",
            },
            output_schema="table_rows(zone, orders, opportunity_score, underperforming_metrics) + bar chart + coverage",
        )
        self._register(
            name="group_metric_mix_scan",
            handler=self.group_metric_mix_scan,
            description="Ranks countries or segments on a composite of two allowed metrics.",
            allowed_params={
                "metric_left": "First canonical metric name or alias.",
                "metric_right": "Second canonical metric name or alias.",
                "group_by": "country, zone_type or zone_prioritization.",
                "filters": "Optional scope filters.",
                "objective": "best or worst composite performance.",
                "top_n": "Maximum rows to return.",
            },
            output_schema="table_rows(group, metric_left_value, metric_right_value, composite_score) + bar chart + coverage",
        )

    def tool_specs(self) -> list[ToolSpec]:
        return [execution.spec for execution in self.executions.values()]

    def list_tool_specs_text(self) -> str:
        blocks = []
        for spec in self.tool_specs():
            params = ", ".join(f"{key}: {value}" for key, value in spec.allowed_params.items())
            blocks.append(f"- {spec.name}: {spec.description} Params: {params}.")
        return "\n".join(blocks)

    def run_tool(self, tool_name: str, **params: Any) -> ToolResult:
        if tool_name not in self.executions:
            raise ValueError(f"Unsupported tool: {tool_name}")
        return self.executions[tool_name].handler(**params)

    def _resolve_metric(self, metric: str | None) -> str:
        resolved_metric = self.semantic.resolve_metric(metric)
        if not resolved_metric:
            raise ValueError(f"Unknown metric: {metric}")
        return resolved_metric

    def _build_country_alias_map(self) -> dict[str, str]:
        alias_map: dict[str, str] = {}
        for code in self.available_country_codes:
            metadata = COUNTRY_REFERENCE.get(code, {})
            raw_aliases = {code, metadata.get("name", "")}
            raw_aliases.update(metadata.get("aliases", []))
            for alias in raw_aliases:
                normalized_alias = _normalize_lookup_token(alias)
                if normalized_alias:
                    alias_map.setdefault(normalized_alias, code)
        return alias_map

    def _country_display_name(self, country_code: str) -> str:
        metadata = COUNTRY_REFERENCE.get(str(country_code).upper(), {})
        return str(metadata.get("name") or str(country_code).upper())

    def _format_country_reference(self, country_code: str) -> str:
        display_name = self._country_display_name(country_code)
        code = str(country_code).upper()
        return f"{code} ({display_name})" if display_name != code else code

    def country_reference_catalog(self) -> list[dict[str, Any]]:
        catalog: list[dict[str, Any]] = []
        for code in self.available_country_codes:
            metadata = COUNTRY_REFERENCE.get(code, {})
            aliases = []
            for alias in metadata.get("aliases", []):
                normalized_alias = _normalize_lookup_token(alias)
                if normalized_alias and normalized_alias not in {
                    _normalize_lookup_token(code),
                    _normalize_lookup_token(metadata.get("name", "")),
                }:
                    aliases.append(alias)
            catalog.append(
                {
                    "code": code,
                    "name": self._country_display_name(code),
                    "aliases": sorted(dict.fromkeys(aliases)),
                }
            )
        return catalog

    def _resolve_country_value(self, raw_value: str) -> str | None:
        raw_clean = raw_value.strip()
        if not raw_clean:
            return None

        upper_value = raw_clean.upper()
        if upper_value in self.available_country_codes:
            return upper_value

        normalized_value = _normalize_lookup_token(raw_clean)
        if not normalized_value:
            return None

        exact_match = self.country_alias_map.get(normalized_value)
        if exact_match:
            return exact_match

        alias_keys = list(self.country_alias_map.keys())
        fuzzy_matches = process.extract(normalized_value, alias_keys, scorer=fuzz.WRatio, limit=3)
        fuzzy_matches = [match for match in fuzzy_matches if match[1] >= 85]
        if not fuzzy_matches:
            return None

        top_score = fuzzy_matches[0][1]
        close_codes = list(
            dict.fromkeys(self.country_alias_map[match[0]] for match in fuzzy_matches if top_score - match[1] <= 3)
        )
        if len(close_codes) > 1:
            suggestions = ", ".join(self._format_country_reference(code) for code in close_codes[:3])
            raise ValueError(f"Ambiguous country '{raw_value}'. Possible matches: {suggestions}.")
        return close_codes[0]

    def _resolve_filter_value(self, field_name: str, raw_value: str) -> str:
        column_name = FILTER_COLUMN_MAP[field_name]
        if column_name == "country":
            resolved_country = self._resolve_country_value(raw_value)
            if resolved_country:
                return resolved_country

        choices = sorted(self.dim_zones[column_name].dropna().astype(str).unique().tolist())
        raw_clean = raw_value.strip()
        raw_normalized = _normalize_lookup_token(raw_clean)
        exact_match = next((choice for choice in choices if choice.lower() == raw_clean.lower()), None)
        if exact_match:
            return exact_match

        normalized_choice_map: dict[str, str] = {}
        for choice in choices:
            normalized_choice = _normalize_lookup_token(choice)
            if normalized_choice and normalized_choice not in normalized_choice_map:
                normalized_choice_map[normalized_choice] = choice

        normalized_match = normalized_choice_map.get(raw_normalized)
        if normalized_match:
            return normalized_match

        fuzzy_matches = process.extract(raw_normalized, list(normalized_choice_map.keys()), scorer=fuzz.WRatio, limit=3)
        fuzzy_matches = [match for match in fuzzy_matches if match[1] >= 85]
        if not fuzzy_matches:
            singular_label = FILTER_SINGULAR_LABEL.get(field_name, field_name.rstrip("s"))
            raise ValueError(f"Could not resolve {singular_label} '{raw_value}'.")
        top_score = fuzzy_matches[0][1]
        close_matches = [normalized_choice_map[match[0]] for match in fuzzy_matches if top_score - match[1] <= 3]
        if len(close_matches) > 1:
            suggestions = ", ".join(close_matches[:3])
            singular_label = FILTER_SINGULAR_LABEL.get(field_name, field_name.rstrip("s"))
            raise ValueError(f"Ambiguous {singular_label} '{raw_value}'. Possible matches: {suggestions}.")
        return normalized_choice_map[fuzzy_matches[0][0]]

    def _resolve_entity_value(self, entity_level: str, entity_value: str, filters: FilterSpec | None = None) -> str:
        scoped = self.dim_zones.copy()
        if filters:
            scoped = self._apply_filters(scoped, filters)
        choices = sorted(scoped[entity_level].dropna().astype(str).unique().tolist())
        if not choices:
            raise ValueError(f"No {entity_level} values available for the requested scope.")

        exact_match = next((choice for choice in choices if choice.lower() == entity_value.strip().lower()), None)
        if exact_match:
            return exact_match

        normalized_choice_map: dict[str, str] = {}
        for choice in choices:
            normalized_choice = _normalize_lookup_token(choice)
            if normalized_choice and normalized_choice not in normalized_choice_map:
                normalized_choice_map[normalized_choice] = choice

        normalized_entity = _normalize_lookup_token(entity_value)
        normalized_match = normalized_choice_map.get(normalized_entity)
        if normalized_match:
            return normalized_match

        fuzzy_matches = process.extract(normalized_entity, list(normalized_choice_map.keys()), scorer=fuzz.WRatio, limit=3)
        fuzzy_matches = [match for match in fuzzy_matches if match[1] >= 80]
        if not fuzzy_matches:
            raise ValueError(f"Could not resolve {entity_level} '{entity_value}'.")
        top_score = fuzzy_matches[0][1]
        close_matches = [normalized_choice_map[match[0]] for match in fuzzy_matches if top_score - match[1] <= 3]
        if len(close_matches) > 1:
            suggestions = ", ".join(close_matches[:3])
            raise ValueError(f"Ambiguous {entity_level} '{entity_value}'. Possible matches: {suggestions}.")
        return normalized_choice_map[fuzzy_matches[0][0]]

    def _normalize_filters(self, filters: FilterSpec | dict[str, Any] | None) -> FilterSpec:
        if filters is None:
            return FilterSpec()
        if isinstance(filters, FilterSpec):
            return filters

        normalized: dict[str, list[str]] = {}
        for field_name in FILTER_COLUMN_MAP:
            raw_value = filters.get(field_name, [])
            values = raw_value if isinstance(raw_value, list) else [raw_value]
            resolved_values = [self._resolve_filter_value(field_name, str(value)) for value in values if str(value).strip()]
            normalized[field_name] = list(dict.fromkeys(resolved_values))
        return FilterSpec(**normalized)

    def _apply_filters(
        self,
        frame: pd.DataFrame,
        filters: FilterSpec | dict[str, Any] | None,
        include_segment_filters: bool = True,
    ) -> pd.DataFrame:
        resolved_filters = self._normalize_filters(filters)
        output = frame.copy()
        for field_name, column_name in FILTER_COLUMN_MAP.items():
            if not include_segment_filters and field_name in SEGMENT_SCOPE_FIELDS:
                continue
            values = getattr(resolved_filters, field_name)
            if values:
                output = output[output[column_name].isin(values)]
        return output

    def _coverage_info(self, latest_frame: pd.DataFrame, filters: FilterSpec | dict[str, Any] | None) -> CoverageInfo:
        resolved_filters = self._normalize_filters(filters)
        base_scope = self._apply_filters(latest_frame, resolved_filters, include_segment_filters=False)
        final_scope = self._apply_filters(latest_frame, resolved_filters, include_segment_filters=True)

        missing_metadata_zones = int(base_scope.loc[~base_scope["has_zone_metadata"], "zone_key"].nunique())
        notes: list[str] = []
        if (resolved_filters.zone_types or resolved_filters.zone_prioritizations) and missing_metadata_zones:
            notes.append(
                f"{missing_metadata_zones} zones in the base scope do not have zone metadata, so segment filters were evaluated only on zones with metadata."
            )
        if base_scope.empty:
            notes.append("The selected base scope has no available rows.")
        elif final_scope.empty:
            notes.append("The filters produced an empty result on top of the available scope.")

        return CoverageInfo(
            total_candidate_zones=int(base_scope["zone_key"].nunique()),
            matched_zones=int(final_scope["zone_key"].nunique()),
            missing_metadata_zones=missing_metadata_zones,
            notes=notes,
        )

    def _latest_metric_frame(self, metric: str) -> pd.DataFrame:
        return self.fact_weekly[
            (self.fact_weekly["metric"] == metric) & (self.fact_weekly["week_offset"] == 0) & self.fact_weekly["value"].notna()
        ].copy()

    def _metric_history_frame(self, metric: str) -> pd.DataFrame:
        return self.fact_weekly[(self.fact_weekly["metric"] == metric) & self.fact_weekly["value"].notna()].copy()

    def _resolve_week_label(self, metric: str, raw_week_label: str) -> str:
        normalized_label = str(raw_week_label or "").strip().upper()
        match = re.fullmatch(r"L([0-8])W(?:_ROLL)?", normalized_label)
        if not match:
            raise ValueError(f"Unsupported week label '{raw_week_label}'.")

        base_label = f"L{match.group(1)}W"
        preferred_label = base_label if metric == "Orders" else f"{base_label}_ROLL"
        available_labels = {
            str(label).strip().upper()
            for label in self._metric_history_frame(metric)["week_label"].dropna().astype(str).unique().tolist()
        }
        if preferred_label in available_labels:
            return preferred_label
        if base_label in available_labels:
            return base_label
        if f"{base_label}_ROLL" in available_labels:
            return f"{base_label}_ROLL"
        raise ValueError(f"Week label '{raw_week_label}' is not available for metric '{metric}'.")

    def _default_aggregation(self, metric: str) -> str:
        return self.semantic.metrics[metric].preferred_aggregation

    def _direction(self, metric: str) -> str:
        return self.semantic.metrics[metric].direction

    def _direction_multiplier(self, metric: str) -> int:
        return -1 if self._direction(metric) == "lower_is_better" else 1

    def _metric_type(self, metric: str) -> str:
        return self.semantic.metrics[metric].value_type

    def _format_value(self, metric: str, value: Any) -> str:
        if value is None or pd.isna(value):
            return "n/a"

        numeric_value = float(value)
        metric_type = self._metric_type(metric)
        if metric_type == "volume":
            return f"{numeric_value:,.0f}"
        if metric_type in {"bounded_rate", "ratio_cost"} and 0 <= numeric_value <= 1.2:
            return f"{numeric_value:.1%}"
        return f"{numeric_value:,.2f}"

    def _format_exact_value(self, metric: str, value: Any) -> str:
        if value is None or pd.isna(value):
            return "n/a"

        numeric_value = float(value)
        metric_type = self._metric_type(metric)
        if metric_type == "volume":
            return f"{numeric_value:,.0f}"
        if metric_type in {"bounded_rate", "ratio_cost"} and 0 <= numeric_value <= 1.2:
            percentage_value = f"{numeric_value * 100:.6f}".rstrip("0").rstrip(".")
            return f"{percentage_value}%"
        return f"{numeric_value:.6f}".rstrip("0").rstrip(".")

    def _format_aggregate_value(self, metric: str, aggregation: str, value: Any) -> str:
        if value is None or pd.isna(value):
            return "n/a"
        numeric_value = float(value)
        if self._metric_type(metric) == "volume" and aggregation in {"mean", "median"}:
            return f"{numeric_value:,.2f}"
        return self._format_value(metric, numeric_value)

    def _format_change_value(self, metric: str, value: Any) -> str:
        if value is None or pd.isna(value):
            return "n/a"
        numeric_value = float(value)
        metric_type = self._metric_type(metric)
        if metric_type in {"bounded_rate", "ratio_cost"} and abs(numeric_value) <= 1.2:
            return f"{numeric_value:+.2%} pp"
        if metric_type == "volume":
            return f"{numeric_value:+,.0f}"
        return f"{numeric_value:+,.2f}"

    def _latest_orders_lookup(self, filters: FilterSpec | dict[str, Any] | None = None) -> dict[str, float]:
        orders_frame = self._apply_filters(self._latest_metric_frame("Orders"), filters)
        if orders_frame.empty:
            return {}
        return (
            orders_frame.groupby("zone_key")["value"]
            .mean()
            .astype(float)
            .to_dict()
        )

    def _scope_key(self, country: Any, city: Any, zone: Any) -> tuple[str, str, str]:
        def _normalize(value: Any) -> str:
            if value is None or pd.isna(value):
                return ""
            return str(value)

        return (_normalize(country), _normalize(city), _normalize(zone))

    def _latest_orders_scope_lookup(self, filters: FilterSpec | dict[str, Any] | None = None) -> dict[tuple[str, str, str], float]:
        orders_frame = self._apply_filters(self._latest_metric_frame("Orders"), filters)
        if orders_frame.empty:
            return {}
        grouped = (
            orders_frame.groupby(["country", "city", "zone"], dropna=False)["value"]
            .mean()
            .astype(float)
        )
        return {
            self._scope_key(country, city, zone): float(value)
            for (country, city, zone), value in grouped.items()
        }

    def _business_score(self, base_score: float, orders_value: Any = None) -> float:
        if orders_value is None or pd.isna(orders_value):
            return float(base_score)
        volume_bonus = min(float(orders_value), 50000.0) / 50000.0
        return float(base_score) + volume_bonus

    def _relative_change(self, previous_value: Any, current_value: Any) -> float | None:
        if previous_value is None or current_value is None or pd.isna(previous_value) or pd.isna(current_value):
            return None
        previous_numeric = float(previous_value)
        if previous_numeric == 0:
            return None
        return (float(current_value) - previous_numeric) / abs(previous_numeric)

    def _relative_deterioration(self, metric: str, start_value: Any, end_value: Any) -> float | None:
        relative_change = self._relative_change(start_value, end_value)
        if relative_change is None:
            return None
        return -relative_change * self._direction_multiplier(metric)

    def _orders_value_for_row(
        self,
        row: dict[str, Any] | pd.Series,
        orders_by_key: dict[str, float],
        orders_by_scope: dict[tuple[str, str, str], float],
    ) -> float | None:
        zone_key = row.get("zone_key")
        if zone_key is not None and not pd.isna(zone_key):
            by_key = orders_by_key.get(str(zone_key))
            if by_key is not None:
                return float(by_key)
        scope_key = self._scope_key(row.get("country"), row.get("city"), row.get("zone"))
        scoped_value = orders_by_scope.get(scope_key)
        return float(scoped_value) if scoped_value is not None else None

    def _meets_orders_cutoff(self, orders_value: Any, cutoff: float | None) -> bool:
        return (
            orders_value is not None
            and not pd.isna(orders_value)
            and cutoff is not None
            and float(orders_value) >= float(cutoff)
        )

    def _scope_from_row(self, row: dict[str, Any]) -> dict[str, Any]:
        scope = {}
        for field_name in ("country", "city", "zone", "zone_type", "zone_prioritization"):
            value = row.get(field_name)
            if value is None or pd.isna(value) or str(value).strip() == "":
                continue
            scope[field_name] = value
        return scope

    def _aggregate(self, series: pd.Series, aggregation: str) -> float:
        if aggregation == "sum":
            return float(series.sum())
        if aggregation == "median":
            return float(series.median())
        if aggregation == "min":
            return float(series.min())
        if aggregation == "max":
            return float(series.max())
        return float(series.mean())

    def _to_records(self, frame: pd.DataFrame, limit: int = 25) -> list[dict[str, Any]]:
        if frame.empty:
            return []
        serializable = frame.head(limit).copy()
        for column_name in serializable.columns:
            if pd.api.types.is_float_dtype(serializable[column_name]):
                serializable[column_name] = serializable[column_name].round(6)
            serializable[column_name] = serializable[column_name].astype(object).where(serializable[column_name].notna(), None)
        return serializable.to_dict(orient="records")

    def _robust_zscore(self, series: pd.Series) -> pd.Series:
        clean_series = series.astype(float)
        median_value = clean_series.median()
        mad = (clean_series - median_value).abs().median()
        if mad == 0 or pd.isna(mad):
            return pd.Series([0.0] * len(clean_series), index=clean_series.index)
        return 0.6745 * (clean_series - median_value) / mad

    def _priority_actions(self, sections: dict[str, list[InsightItem]], limit: int = 3) -> list[str]:
        actions: list[str] = []
        seen: set[str] = set()
        severity_rank = {"high": 3, "medium": 2, "low": 1}
        category_rank = {
            "priority_zones": 6,
            "anomalies": 5,
            "peer_outliers": 4,
            "deterioration": 4,
            "opportunities": 3,
            "growth_watchlist": 3,
            "replicable_wins": 2,
            "benchmarking": 2,
            "correlations": 1,
        }
        candidates = [item for section_items in sections.values() for item in section_items]
        candidates.sort(
            key=lambda item: (
                severity_rank.get(item.severity, 0),
                category_rank.get(item.category, 0),
                item.score or 0.0,
            ),
            reverse=True,
        )

        for item in candidates:
            action = item.recommendation.strip()
            zone = str(item.scope.get("zone", "")).strip()
            city = str(item.scope.get("city", "")).strip()
            prefix = zone or city
            action_text = f"{prefix}: {action}" if prefix else action
            normalized = action_text.lower()
            if not action_text or normalized in seen:
                continue
            seen.add(normalized)
            actions.append(action_text)
            if len(actions) >= limit:
                return actions
        return actions

    def _join_readable_list(self, items: list[str]) -> str:
        cleaned = [str(item).strip() for item in items if str(item).strip()]
        if not cleaned:
            return ""
        if len(cleaned) == 1:
            return cleaned[0]
        if len(cleaned) == 2:
            return f"{cleaned[0]} y {cleaned[1]}"
        return ", ".join(cleaned[:-1]) + f" y {cleaned[-1]}"

    def _metric_focus_theme(self, metric_name: str) -> str:
        focus_map = {
            "Orders": "demanda y capacidad",
            "Gross Profit UE": "unit economics",
            "Perfect Orders": "calidad operativa",
            "Lead Penetration": "captacion comercial",
            "Non-Pro PTC > OP": "conversion Non-Pro",
            "Turbo Adoption": "adopcion de Turbo",
            "Pro Adoption (Last Week Status)": "adopcion Pro",
            "% Restaurants Sessions With Optimal Assortment": "surtido visible",
            "Restaurants SS > ATC CVR": "conversion a carrito",
            "Restaurants SST > SS CVR": "conversion a seleccion de tienda",
            "Retail SST > SS CVR": "conversion retail",
            "MLTV Top Verticals Adoption": "mix de verticales",
        }
        return focus_map.get(metric_name, metric_name)

    def _metric_list_from_csv(self, raw_value: Any) -> list[str]:
        return [item.strip() for item in str(raw_value or "").split(",") if item.strip()]

    def _metric_list_from_driver_text(self, raw_value: Any) -> list[str]:
        metrics: list[str] = []
        for item in str(raw_value or "").split(","):
            left, _, _right = item.partition(":")
            metric_name = left.strip()
            if metric_name:
                metrics.append(metric_name)
        return metrics

    def _focus_themes_from_metrics(self, metric_names: list[str], limit: int = 2) -> list[str]:
        themes: list[str] = []
        seen: set[str] = set()
        for metric_name in metric_names:
            theme = self._metric_focus_theme(metric_name)
            normalized = theme.lower()
            if normalized in seen:
                continue
            seen.add(normalized)
            themes.append(theme)
            if len(themes) >= limit:
                break
        return themes

    def _issue_recommendation(self, metric_name: str, issue_type: str) -> str:
        theme = self._metric_focus_theme(metric_name)
        if issue_type == "anomaly":
            return f"Validar si el salto es real y revisar de inmediato {theme} en la ultima semana."
        if issue_type == "deterioration":
            return f"Abrir un plan correctivo de corto plazo sobre {theme} y hacer seguimiento semanal hasta estabilizar la tendencia."
        if issue_type == "benchmark":
            return f"Comparar la zona contra el peer set y cerrar brecha en {theme} con un benchmark interno concreto."
        if issue_type == "peer_outlier_negative":
            return f"Cerrar la brecha contra sus pares en {theme} y revisar por que la zona se despego negativamente del grupo comparable."
        if issue_type == "peer_outlier_positive":
            return f"Validar que el desempeno excepcional en {theme} sea sostenible y documentar el playbook para replicarlo."
        if issue_type == "growth":
            return f"Confirmar que el crecimiento esta soportado por palancas repetibles en {theme} y no por ruido puntual."
        if issue_type == "replicable_win":
            return f"Usar la zona como benchmark interno y revisar si el playbook de {theme} puede replicarse en peers rezagados."
        return f"Revisar a detalle {theme} en la zona."

    def _priority_action_from_row(self, row: dict[str, Any]) -> str:
        metric_names: list[str] = []
        if row.get("deterioration_metric"):
            metric_names.append(str(row["deterioration_metric"]))
        if row.get("anomaly_metric"):
            metric_names.append(str(row["anomaly_metric"]))
        metric_names.extend(self._metric_list_from_csv(row.get("underperforming_metrics")))
        themes = self._focus_themes_from_metrics(metric_names, limit=2)
        action_core = (
            f"priorizar {self._join_readable_list(themes)}"
            if themes
            else "hacer triage operativo inmediato"
        )

        context_bits: list[str] = []
        if row.get("deterioration_metric"):
            context_bits.append(f"deterioro en {row['deterioration_metric']}")
        if row.get("anomaly_metric"):
            anomaly_pct = row.get("anomaly_relative_change")
            if anomaly_pct is not None and not pd.isna(anomaly_pct):
                context_bits.append(f"anomalia en {row['anomaly_metric']} ({float(anomaly_pct):+.1%})")
            else:
                context_bits.append(f"anomalia en {row['anomaly_metric']}")
        underperforming_metrics = self._metric_list_from_csv(row.get("underperforming_metrics"))
        if underperforming_metrics:
            context_bits.append(f"brecha en {self._join_readable_list(underperforming_metrics[:2])}")

        orders_text = str(row.get("orders_formatted") or "").strip()
        if not orders_text and row.get("orders") is not None and not pd.isna(row.get("orders")):
            orders_text = self._format_value("Orders", row.get("orders"))
        if orders_text:
            context_bits.append(f"{orders_text} orders actuales")

        context_text = "; ".join(context_bits[:3]) if context_bits else "volumen y senales mixtas justifican intervencion"
        return f"{row['zone']}: {action_core}. Contexto: {context_text}."

    def rank_zones_by_metric(
        self,
        metric: str,
        filters: FilterSpec | dict[str, Any] | None = None,
        top_n: int = 5,
        order: str = "desc",
    ) -> ToolResult:
        metric_name = self._resolve_metric(metric)
        latest_frame = self._latest_metric_frame(metric_name)
        coverage = self._coverage_info(latest_frame, filters)
        scoped_frame = self._apply_filters(latest_frame, filters)

        if scoped_frame.empty:
            return ToolResult(
                tool_name="rank_zones_by_metric",
                summary=f"No data found for {metric_name} in the requested scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        ascending = order == "asc"
        ranked = scoped_frame.sort_values("value", ascending=ascending).head(top_n)
        headline = ranked.iloc[0]
        summary = (
            f"{'Bottom' if ascending else 'Top'} {len(ranked)} zones for {metric_name} on the latest week. "
            f"Leader: {headline['zone']} ({self._format_value(metric_name, headline['value'])})."
        )
        evidence = [
            f"{row.zone} in {row.city}, {row.country}: {self._format_value(metric_name, row.value)}"
            for row in ranked.itertuples()
        ]

        display_frame = ranked[["country", "city", "zone", "value"]].rename(columns={"value": metric_name})
        chart_frame = display_frame.rename(columns={metric_name: "value"}).copy()
        chart_frame["label"] = chart_frame["zone"] + " (" + chart_frame["country"] + ")"

        return ToolResult(
            tool_name="rank_zones_by_metric",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=self._to_records(display_frame),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title=f"{metric_name} ranking",
                x="label",
                y="value",
                rows=self._to_records(chart_frame[["label", "value"]]),
            ),
        )

    def compare_segments_or_countries(
        self,
        metric: str,
        compare_by: str,
        filters: FilterSpec | dict[str, Any] | None = None,
        aggregation: str | None = None,
    ) -> ToolResult:
        metric_name = self._resolve_metric(metric)
        if compare_by not in {"country", "zone_type", "zone_prioritization"}:
            raise ValueError("compare_by must be country, zone_type or zone_prioritization.")

        latest_frame = self._latest_metric_frame(metric_name)
        coverage = self._coverage_info(latest_frame, filters)
        scoped_frame = self._apply_filters(latest_frame, filters)
        if scoped_frame.empty:
            return ToolResult(
                tool_name="compare_segments_or_countries",
                summary=f"No data found for {metric_name} in the requested scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        selected_aggregation = aggregation or self._default_aggregation(metric_name)
        grouped = (
            scoped_frame.groupby(compare_by)["value"]
            .apply(lambda series: self._aggregate(series, selected_aggregation))
            .reset_index(name="aggregated_value")
            .sort_values("aggregated_value", ascending=False)
        )

        leader = grouped.iloc[0]
        summary = (
            f"{metric_name} compared by {compare_by} using {selected_aggregation}. "
            f"Top group: {leader[compare_by]} at {self._format_value(metric_name, leader['aggregated_value'])}."
        )
        evidence = [
            f"{row[compare_by]}: {self._format_value(metric_name, row['aggregated_value'])}"
            for _, row in grouped.iterrows()
        ]

        return ToolResult(
            tool_name="compare_segments_or_countries",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=self._to_records(grouped),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title=f"{metric_name} by {compare_by}",
                x=compare_by,
                y="aggregated_value",
                rows=self._to_records(grouped),
            ),
        )

    def trend_for_entity(
        self,
        metric: str,
        entity_level: str,
        entity_value: str,
        filters: FilterSpec | dict[str, Any] | None = None,
    ) -> ToolResult:
        if entity_level not in {"zone", "city", "country"}:
            raise ValueError("entity_level must be zone, city or country.")

        metric_name = self._resolve_metric(metric)
        resolved_filters = self._normalize_filters(filters)
        resolved_entity = self._resolve_entity_value(entity_level, entity_value, resolved_filters)
        history_frame = self._metric_history_frame(metric_name)
        history_frame = self._apply_filters(history_frame, resolved_filters)
        history_frame = history_frame[history_frame[entity_level] == resolved_entity]

        coverage = self._coverage_info(self._latest_metric_frame(metric_name), resolved_filters)
        if history_frame.empty:
            return ToolResult(
                tool_name="trend_for_entity",
                summary=f"No time series found for {metric_name} and {entity_level}={resolved_entity}.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        selected_aggregation = self._default_aggregation(metric_name)
        trend_frame = (
            history_frame.groupby(["week_order", "week_label"])["value"]
            .apply(lambda series: self._aggregate(series, selected_aggregation))
            .reset_index(name="value")
            .sort_values("week_order")
        )
        trend_frame["wow_change"] = trend_frame["value"].diff()
        trend_frame["wow_change_pct"] = trend_frame["value"].pct_change()
        start_row = trend_frame.iloc[0]
        end_row = trend_frame.iloc[-1]
        peak_row = trend_frame.loc[trend_frame["value"].idxmax()]
        trough_row = trend_frame.loc[trend_frame["value"].idxmin()]
        net_change = float(end_row["value"] - start_row["value"])
        net_change_pct = self._relative_change(start_row["value"], end_row["value"])
        latest_vs_previous_abs = None
        latest_vs_previous_pct = None
        if len(trend_frame) >= 2:
            previous_row = trend_frame.iloc[-2]
            latest_vs_previous_abs = float(end_row["value"] - previous_row["value"])
            latest_vs_previous_pct = self._relative_change(previous_row["value"], end_row["value"])

        average_level = float(trend_frame["value"].mean())
        relative_range = ((float(peak_row["value"]) - float(trough_row["value"])) / abs(average_level)) if average_level else None
        if net_change_pct is None or abs(net_change_pct) < 0.03:
            trajectory_label = "estable"
        elif net_change_pct > 0:
            trajectory_label = "de crecimiento"
        else:
            trajectory_label = "de caida"

        if relative_range is None or relative_range < 0.04:
            volatility_label = "bastante estable"
        elif relative_range < 0.08:
            volatility_label = "con volatilidad moderada"
        else:
            volatility_label = "con volatilidad alta"

        latest_vs_peak_pct = self._relative_change(peak_row["value"], end_row["value"])

        def _signed_metric_value(value: float | None) -> str:
            if value is None:
                return "n/a"
            sign = "+" if value > 0 else "-" if value < 0 else ""
            return f"{sign}{self._format_value(metric_name, abs(float(value)))}"

        summary = (
            f"{metric_name} en {resolved_entity}: {self._format_value(metric_name, start_row['value'])} -> "
            f"{self._format_value(metric_name, end_row['value'])} ({_signed_metric_value(net_change)}"
            f"{f', {net_change_pct:+.2%}' if net_change_pct is not None else ''}). "
            f"Patron general: {trajectory_label} y {volatility_label}."
        )
        evidence = [
            (
                f"Cambio neto del periodo: {_signed_metric_value(net_change)}"
                f"{f' ({net_change_pct:+.2%})' if net_change_pct is not None else ''}."
            ),
            f"Pico del periodo: {peak_row['week_label']} con {self._format_value(metric_name, peak_row['value'])}.",
            f"Piso del periodo: {trough_row['week_label']} con {self._format_value(metric_name, trough_row['value'])}.",
        ]
        if latest_vs_previous_abs is not None:
            evidence.append(
                f"Ultima semana vs anterior: {_signed_metric_value(latest_vs_previous_abs)}"
                f"{f' ({latest_vs_previous_pct:+.2%})' if latest_vs_previous_pct is not None else ''}."
            )
        if latest_vs_peak_pct is not None:
            evidence.append(f"Ultimo dato vs pico del periodo: {latest_vs_peak_pct:+.2%}.")
        if net_change_pct is not None:
            if latest_vs_previous_pct is not None and latest_vs_previous_pct > 0 and latest_vs_peak_pct is not None and latest_vs_peak_pct < -0.03:
                evidence.append("Lectura: hay recuperacion reciente, pero el nivel actual sigue claramente por debajo del pico del periodo.")
            elif net_change_pct > 0 and latest_vs_peak_pct is not None and abs(latest_vs_peak_pct) <= 0.02:
                evidence.append("Lectura: el crecimiento del periodo se sostiene y la serie ya opera cerca de su maximo reciente.")
            elif net_change_pct < 0 and latest_vs_previous_pct is not None and latest_vs_previous_pct < 0:
                evidence.append("Lectura: la serie sigue cediendo y no muestra una recuperacion reciente clara.")
            elif abs(net_change_pct) < 0.03:
                evidence.append("Lectura: el periodo luce mas lateral que tendencial; hubo movimiento, pero no una direccion fuerte.")
            else:
                evidence.append("Lectura: la serie cambio en el periodo, pero con una trayectoria irregular que conviene leer con cautela.")
        evidence.extend(
            f"{row.week_label}: {self._format_value(metric_name, row.value)}"
            for row in trend_frame.itertuples()
        )

        return ToolResult(
            tool_name="trend_for_entity",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=self._to_records(trend_frame[["week_label", "value", "wow_change", "wow_change_pct"]]),
            chart=ChartSpec(
                kind=ChartKind.LINE,
                title=f"{metric_name} trend for {resolved_entity}",
                x="week_label",
                y="value",
                rows=self._to_records(trend_frame[["week_label", "value"]]),
            ),
        )

    def metric_value_for_entity_at_week(
        self,
        metric: str,
        entity_level: str,
        entity_value: str,
        week_label: str,
        filters: FilterSpec | dict[str, Any] | None = None,
    ) -> ToolResult:
        if entity_level not in {"zone", "city", "country"}:
            raise ValueError("entity_level must be zone, city or country.")

        metric_name = self._resolve_metric(metric)
        resolved_filters = self._normalize_filters(filters)
        resolved_entity = self._resolve_entity_value(entity_level, entity_value, resolved_filters)
        resolved_week_label = self._resolve_week_label(metric_name, week_label)

        history_frame = self._metric_history_frame(metric_name)
        history_frame = self._apply_filters(history_frame, resolved_filters)
        history_frame = history_frame[history_frame[entity_level] == resolved_entity]
        history_frame = history_frame[history_frame["week_label"].astype(str).str.upper() == resolved_week_label]

        coverage = self._coverage_info(self._latest_metric_frame(metric_name), resolved_filters)
        if history_frame.empty:
            return ToolResult(
                tool_name="metric_value_for_entity_at_week",
                summary=f"No value found for {metric_name} at {resolved_week_label} and {entity_level}={resolved_entity}.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        selected_aggregation = self._default_aggregation(metric_name)
        aggregated_value = self._aggregate(history_frame["value"], selected_aggregation)
        matched_zone_count = int(history_frame["zone_key"].nunique()) if "zone_key" in history_frame.columns else 0
        exact_display_value = self._format_exact_value(metric_name, aggregated_value)
        anchor_row = history_frame.iloc[0]

        if matched_zone_count <= 1:
            summary = f"{metric_name} for {resolved_entity} at {resolved_week_label}: {exact_display_value}."
            evidence = [summary]
        else:
            summary = (
                f"{selected_aggregation} {metric_name} for {entity_level} {resolved_entity} at {resolved_week_label}: "
                f"{self._format_value(metric_name, aggregated_value)}."
            )
            evidence = [
                f"Scope covers {matched_zone_count} zones at {resolved_week_label}.",
                f"Aggregated value ({selected_aggregation}): {self._format_value(metric_name, aggregated_value)}.",
            ]

        result_row = {
            "metric": metric_name,
            "country": anchor_row.get("country"),
            "city": anchor_row.get("city"),
            "entity_level": entity_level,
            "entity_value": resolved_entity,
            "week_label": resolved_week_label,
            "aggregation": selected_aggregation if matched_zone_count > 1 else "exact",
            "value": round(float(aggregated_value), 6),
            "display_value": exact_display_value,
        }

        return ToolResult(
            tool_name="metric_value_for_entity_at_week",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=[result_row],
        )

    def count_entities_by_dimension(
        self,
        entity_level: str,
        filters: FilterSpec | dict[str, Any] | None = None,
        group_by: str | None = None,
        top_n: int = 10,
        order: str = "desc",
    ) -> ToolResult:
        if entity_level not in {"zone", "city", "country"}:
            raise ValueError("entity_level must be zone, city or country.")
        if group_by and group_by not in {"country", "city", "zone", "zone_type", "zone_prioritization"}:
            raise ValueError("Unsupported group_by dimension.")
        if order not in {"asc", "desc"}:
            raise ValueError("order must be asc or desc.")

        resolved_filters = self._normalize_filters(filters)
        scoped_frame = self._apply_filters(self.dim_zones, resolved_filters).copy()
        coverage = self._coverage_info(self.dim_zones, resolved_filters)
        entity_labels = {"zone": "zones", "city": "cities", "country": "countries"}
        group_labels = {
            "country": "country",
            "city": "city",
            "zone": "zone",
            "zone_type": "zone type",
            "zone_prioritization": "zone prioritization",
        }
        if scoped_frame.empty:
            return ToolResult(
                tool_name="count_entities_by_dimension",
                summary=f"No entities found for entity_level={entity_level} in the requested scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        if entity_level == "zone":
            scoped_frame["_entity_count_key"] = scoped_frame["zone_key"]
        elif entity_level == "city":
            scoped_frame["_entity_count_key"] = scoped_frame["country"].astype(str) + " | " + scoped_frame["city"].astype(str)
        else:
            scoped_frame["_entity_count_key"] = scoped_frame["country"].astype(str)

        if not group_by:
            entity_count = int(scoped_frame["_entity_count_key"].nunique())
            summary = f"Count of distinct {entity_labels.get(entity_level, entity_level)} in scope: {entity_count}."
            return ToolResult(
                tool_name="count_entities_by_dimension",
                summary=summary,
                evidence=[summary],
                coverage=coverage,
                table_rows=[{"entity_level": entity_level, "entity_count": entity_count}],
            )

        grouped = (
            scoped_frame.groupby(group_by, dropna=False)["_entity_count_key"]
            .nunique()
            .reset_index(name="entity_count")
            .sort_values(["entity_count", group_by], ascending=[order == "asc", True])
            .head(top_n)
        )
        leader = grouped.iloc[0]
        summary = (
            f"{'Top' if order == 'desc' else 'Bottom'} {len(grouped)} {group_labels.get(group_by, group_by)} values "
            f"by count of distinct {entity_labels.get(entity_level, entity_level)}. "
            f"Lead group: {leader[group_by]} with {int(leader['entity_count'])}."
        )

        return ToolResult(
            tool_name="count_entities_by_dimension",
            summary=summary,
            evidence=[
                f"{row[group_by]}: {int(row['entity_count'])}"
                for _, row in grouped.iterrows()
            ],
            coverage=coverage,
            table_rows=self._to_records(grouped),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title=f"Count of {entity_level}s by {group_by}",
                x=group_by,
                y="entity_count",
                rows=self._to_records(grouped),
            ),
        )

    def consistent_metric_change_scan(
        self,
        metrics: list[str],
        entity_level: str = "zone",
        filters: FilterSpec | dict[str, Any] | None = None,
        start_week_label: str = "L8W",
        end_week_label: str = "L0W",
        min_matching_metrics: int = 2,
        desired_signal: str = "improvement",
        top_n: int = 10,
    ) -> ToolResult:
        if entity_level not in {"zone", "city", "country"}:
            raise ValueError("entity_level must be zone, city or country.")
        if desired_signal not in {"improvement", "deterioration"}:
            raise ValueError("desired_signal must be improvement or deterioration.")
        if top_n < 1 or top_n > 100:
            raise ValueError("top_n must be between 1 and 100.")

        resolved_metrics = [self._resolve_metric(metric) for metric in metrics if str(metric).strip()]
        resolved_metrics = list(dict.fromkeys(resolved_metrics))
        if not resolved_metrics:
            raise ValueError("At least one metric is required.")
        if min_matching_metrics < 1 or min_matching_metrics > len(resolved_metrics):
            raise ValueError("min_matching_metrics must be between 1 and the number of metrics.")

        resolved_filters = self._normalize_filters(filters)
        coverage = self._coverage_info(self.dim_zones, resolved_filters)
        entity_columns_map = {
            "zone": ["zone_key", "country", "city", "zone"],
            "city": ["country", "city"],
            "country": ["country"],
        }
        entity_columns = entity_columns_map[entity_level]
        entity_records: dict[tuple[Any, ...], dict[str, Any]] = {}

        for metric_name in resolved_metrics:
            selected_aggregation = self._default_aggregation(metric_name)
            resolved_start_label = self._resolve_week_label(metric_name, start_week_label)
            resolved_end_label = self._resolve_week_label(metric_name, end_week_label)
            history_frame = self._apply_filters(self._metric_history_frame(metric_name), resolved_filters)
            if history_frame.empty:
                continue

            aggregated_history = (
                history_frame.groupby([*entity_columns, "week_label"], dropna=False)["value"]
                .apply(lambda series: self._aggregate(series, selected_aggregation))
                .reset_index(name="value")
            )
            start_frame = aggregated_history[aggregated_history["week_label"] == resolved_start_label].rename(columns={"value": "start_value"})
            end_frame = aggregated_history[aggregated_history["week_label"] == resolved_end_label].rename(columns={"value": "end_value"})
            merged = start_frame.merge(end_frame, on=entity_columns, how="inner")
            if merged.empty:
                continue

            for row in merged.to_dict("records"):
                start_value = row["start_value"]
                end_value = row["end_value"]
                raw_change = float(end_value - start_value)
                relative_change = self._relative_change(start_value, end_value)
                if self._direction(metric_name) == "lower_is_better":
                    business_signal = "improvement" if raw_change < 0 else "deterioration"
                else:
                    business_signal = "improvement" if raw_change > 0 else "deterioration"
                entity_key = tuple(row[column] for column in entity_columns)
                record = entity_records.setdefault(
                    entity_key,
                    {column: row.get(column) for column in entity_columns} | {"metric_change_details": []},
                )
                record["metric_change_details"].append(
                    {
                        "metric": metric_name,
                        "start_week_label": resolved_start_label,
                        "end_week_label": resolved_end_label,
                        "start_value": round(float(start_value), 6),
                        "end_value": round(float(end_value), 6),
                        "change": round(raw_change, 6),
                        "relative_change": round(float(relative_change), 6) if relative_change is not None else None,
                        "start_value_formatted": self._format_value(metric_name, start_value),
                        "end_value_formatted": self._format_value(metric_name, end_value),
                        "change_formatted": self._format_change_value(metric_name, raw_change),
                        "relative_change_formatted": f"{relative_change:+.2%}" if relative_change is not None else "n/a",
                        "business_signal": business_signal,
                    }
                )

        matching_rows: list[dict[str, Any]] = []
        for record in entity_records.values():
            details = record["metric_change_details"]
            matching_details = [detail for detail in details if detail["business_signal"] == desired_signal]
            if len(matching_details) < min_matching_metrics:
                continue

            orders_detail = next((detail for detail in matching_details if detail["metric"] == "Orders"), None)
            row = {
                **{column: record.get(column) for column in entity_columns},
                "matching_metric_count": len(matching_details),
                "matching_metrics": [detail["metric"] for detail in matching_details],
                "metric_change_details": matching_details,
                "tie_breaker_relative_change": float(orders_detail["relative_change"]) if orders_detail and orders_detail["relative_change"] is not None else 0.0,
            }
            matching_rows.append(row)

        if not matching_rows:
            threshold_label = (
                f"all {len(resolved_metrics)} selected metrics"
                if min_matching_metrics == len(resolved_metrics)
                else f"at least {min_matching_metrics} of {len(resolved_metrics)} selected metrics"
            )
            return ToolResult(
                tool_name="consistent_metric_change_scan",
                summary=(
                    f"No {entity_level}s showed {desired_signal} in {threshold_label} "
                    f"between {start_week_label} and {end_week_label}."
                ),
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        total_matching_count = len(matching_rows)
        matching_rows = sorted(
            matching_rows,
            key=lambda row: (-int(row["matching_metric_count"]), -float(row["tie_breaker_relative_change"]), str(row.get("zone") or row.get("city") or row.get("country") or "")),
        )[:top_n]

        for row in matching_rows:
            row.pop("tie_breaker_relative_change", None)

        def _entity_name(row: dict[str, Any]) -> str:
            return str(row.get("zone") or row.get("city") or row.get("country") or "")

        evidence = []
        for row in matching_rows[:10]:
            snippets = [
                (
                    f"{detail['metric']}: {detail['start_value_formatted']} -> {detail['end_value_formatted']} "
                    f"({detail['change_formatted']}, {detail['relative_change_formatted']})"
                )
                for detail in row["metric_change_details"]
            ]
            evidence.append(f"{_entity_name(row)}: " + "; ".join(snippets))

        leader = matching_rows[0]
        threshold_label = (
            f"all {len(resolved_metrics)} selected metrics"
            if min_matching_metrics == len(resolved_metrics)
            else f"at least {min_matching_metrics} of {len(resolved_metrics)} selected metrics"
        )
        summary = f"{total_matching_count} {entity_level}s showed {desired_signal} in {threshold_label} between {start_week_label} and {end_week_label}."
        if total_matching_count > len(matching_rows):
            summary += f" Showing top {len(matching_rows)} results."
        summary += f" Top match: {_entity_name(leader)} with {leader['matching_metric_count']} matching metrics."

        chart_rows = [
            {
                "label": _entity_name(row),
                "matching_metric_count": row["matching_metric_count"],
            }
            for row in matching_rows
        ]

        return ToolResult(
            tool_name="consistent_metric_change_scan",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=matching_rows,
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title=f"Consistent {desired_signal} count by {entity_level}",
                x="label",
                y="matching_metric_count",
                rows=chart_rows,
            ),
        )

    def rank_entities_by_metric_change(
        self,
        metric: str,
        entity_level: str = "zone",
        filters: FilterSpec | dict[str, Any] | None = None,
        top_n: int = 5,
        growth_weeks: int = 8,
        change_direction: str = "increase",
        ranking_basis: str | None = None,
    ) -> ToolResult:
        if entity_level not in {"zone", "city", "country"}:
            raise ValueError("entity_level must be zone, city or country.")
        if change_direction not in {"increase", "decrease"}:
            raise ValueError("change_direction must be increase or decrease.")
        if ranking_basis not in {None, "absolute_change", "relative_change"}:
            raise ValueError("ranking_basis must be absolute_change, relative_change or null.")

        metric_name = self._resolve_metric(metric)
        resolved_filters = self._normalize_filters(filters)
        history_frame = self._apply_filters(self._metric_history_frame(metric_name), resolved_filters)
        coverage = self._coverage_info(self._latest_metric_frame(metric_name), resolved_filters)

        if history_frame.empty:
            return ToolResult(
                tool_name="rank_entities_by_metric_change",
                summary=f"No history found for {metric_name} in the requested scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        selected_aggregation = self._default_aggregation(metric_name)
        entity_columns_map = {
            "zone": ["zone_key", "country", "city", "zone"],
            "city": ["country", "city"],
            "country": ["country"],
        }
        entity_columns = entity_columns_map[entity_level]
        aggregated_history = (
            history_frame.groupby([*entity_columns, "week_offset", "week_order", "week_label"])["value"]
            .apply(lambda series: self._aggregate(series, selected_aggregation))
            .reset_index(name="value")
        )

        pivot = aggregated_history.pivot_table(
            index=entity_columns,
            columns="week_offset",
            values="value",
            aggfunc="mean",
        )
        available_offsets = sorted(offset for offset in pivot.columns.tolist() if offset < 0)
        if 0 not in pivot.columns or not available_offsets:
            return ToolResult(
                tool_name="rank_entities_by_metric_change",
                summary=f"No sufficient historical window found for {metric_name}.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        start_offset = -abs(int(growth_weeks))
        if start_offset not in pivot.columns:
            start_offset = available_offsets[0]

        scoped = pivot.dropna(subset=[start_offset, 0]).reset_index()
        if scoped.empty:
            return ToolResult(
                tool_name="rank_entities_by_metric_change",
                summary=f"No comparable start/end values found for {metric_name} over the requested lookback window.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        start_label = (
            aggregated_history.loc[aggregated_history["week_offset"] == start_offset, "week_label"].dropna().astype(str).iloc[0]
        )
        end_label = (
            aggregated_history.loc[aggregated_history["week_offset"] == 0, "week_label"].dropna().astype(str).iloc[0]
        )

        scoped["start_value"] = scoped[start_offset]
        scoped["end_value"] = scoped[0]
        scoped["change"] = scoped["end_value"] - scoped["start_value"]
        scoped["relative_change"] = scoped.apply(
            lambda row: self._relative_change(row["start_value"], row["end_value"]),
            axis=1,
        )
        scoped["absolute_change_magnitude"] = scoped["change"].abs()
        scoped["relative_change_magnitude"] = scoped["relative_change"].abs()
        selected_basis = ranking_basis or (
            "absolute_change" if self._metric_type(metric_name) in {"bounded_rate", "ratio_cost"} else "relative_change"
        )
        score_column = "change" if selected_basis == "absolute_change" else "relative_change"
        scoped = scoped[scoped[score_column].notna()].copy()

        if change_direction == "increase":
            scoped = scoped[scoped[score_column] > 0].copy()
            scoped["ranking_score"] = scoped[score_column]
        else:
            scoped = scoped[scoped[score_column] < 0].copy()
            scoped["ranking_score"] = -scoped[score_column]

        if scoped.empty:
            return ToolResult(
                tool_name="rank_entities_by_metric_change",
                summary=(
                    f"No {entity_level}s showed a measurable {change_direction} in {metric_name} "
                    f"between {start_label} and {end_label}."
                ),
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        scoped["metric"] = metric_name
        scoped["start_week_label"] = start_label
        scoped["end_week_label"] = end_label
        scoped["start_value_formatted"] = scoped["start_value"].apply(lambda value: self._format_value(metric_name, value))
        scoped["end_value_formatted"] = scoped["end_value"].apply(lambda value: self._format_value(metric_name, value))
        scoped["change_formatted"] = scoped["change"].apply(lambda value: self._format_change_value(metric_name, value))
        scoped["relative_change_formatted"] = scoped["relative_change"].apply(
            lambda value: f"{float(value):+.2%}" if value is not None and pd.notna(value) else "n/a"
        )

        metric_direction = self._direction(metric_name)
        def _business_signal(raw_change: float) -> str:
            if raw_change == 0:
                return "neutral"
            if metric_direction == "lower_is_better":
                return "improvement" if raw_change < 0 else "deterioration"
            return "improvement" if raw_change > 0 else "deterioration"

        scoped["business_signal"] = scoped["change"].apply(lambda value: _business_signal(float(value)))
        sort_columns = ["ranking_score", "absolute_change_magnitude"]
        ranked = scoped.sort_values(sort_columns, ascending=[False, False]).head(top_n).copy()

        if entity_level == "zone":
            label_series = ranked["zone"] + " (" + ranked["country"] + ")"
        elif entity_level == "city":
            label_series = ranked["city"] + " (" + ranked["country"] + ")"
        else:
            label_series = ranked["country"].astype(str)
        ranked["label"] = label_series

        leader = ranked.iloc[0]
        leader_name = leader.get("zone") or leader.get("city") or leader.get("country")
        summary = (
            f"Top {len(ranked)} {entity_level}s by {change_direction} in {metric_name} over the last {abs(int(start_offset))} weeks, "
            f"ranked by {selected_basis}. Leader: {leader_name} went from {leader['start_value_formatted']} to "
            f"{leader['end_value_formatted']} ({leader['change_formatted']}, {leader['relative_change_formatted']})."
        )
        evidence = []
        for row in ranked.itertuples():
            entity_name = getattr(row, "zone", None) or getattr(row, "city", None) or getattr(row, "country", "")
            evidence.append(
                f"{entity_name}: {row.start_value_formatted} -> {row.end_value_formatted} "
                f"({row.change_formatted}, {row.relative_change_formatted}; señal {row.business_signal})."
            )

        display_columns = [column for column in ("country", "city", "zone") if column in ranked.columns]
        display_columns.extend(
            [
                "metric",
                "start_week_label",
                "end_week_label",
                "start_value",
                "end_value",
                "change",
                "relative_change",
                "start_value_formatted",
                "end_value_formatted",
                "change_formatted",
                "relative_change_formatted",
                "business_signal",
            ]
        )
        chart_value_column = "change" if selected_basis == "absolute_change" else "relative_change"
        chart_frame = ranked[["label", chart_value_column]].rename(columns={chart_value_column: "ranking_value"})

        return ToolResult(
            tool_name="rank_entities_by_metric_change",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=self._to_records(ranked[display_columns]),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title=f"{metric_name} {change_direction} ranking",
                x="label",
                y="ranking_value",
                rows=self._to_records(chart_frame),
            ),
        )

    def aggregate_metric(
        self,
        metric: str,
        filters: FilterSpec | dict[str, Any] | None = None,
        group_by: str | None = None,
        aggregation: str | None = None,
        week_label: str | None = None,
    ) -> ToolResult:
        metric_name = self._resolve_metric(metric)
        if group_by and group_by not in {"country", "city", "zone", "zone_type", "zone_prioritization"}:
            raise ValueError("Unsupported group_by dimension.")

        metric_frame = self._latest_metric_frame(metric_name)
        resolved_week_label: str | None = None
        if week_label:
            resolved_week_label = self._resolve_week_label(metric_name, week_label)
            metric_frame = self._metric_history_frame(metric_name)
            metric_frame = metric_frame[metric_frame["week_label"].astype(str).str.upper() == resolved_week_label]

        coverage = self._coverage_info(metric_frame, filters)
        scoped_frame = self._apply_filters(metric_frame, filters)
        selected_aggregation = aggregation or self._default_aggregation(metric_name)
        week_suffix = f" at {resolved_week_label}" if resolved_week_label else " in the latest week"

        if scoped_frame.empty:
            return ToolResult(
                tool_name="aggregate_metric",
                summary=f"No data found for {metric_name}{week_suffix} in the requested scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        if not group_by:
            aggregate_value = self._aggregate(scoped_frame["value"], selected_aggregation)
            display_value = self._format_aggregate_value(metric_name, selected_aggregation, aggregate_value)
            summary = f"{selected_aggregation} {metric_name} in scope{week_suffix}: {display_value}."
            return ToolResult(
                tool_name="aggregate_metric",
                summary=summary,
                evidence=[summary],
                coverage=coverage,
                table_rows=[
                    {
                        "metric": metric_name,
                        "aggregation": selected_aggregation,
                        "week_label": resolved_week_label or "latest",
                        "value": round(aggregate_value, 6),
                        "display_value": display_value,
                    }
                ],
            )

        grouped = (
            scoped_frame.groupby(group_by)["value"]
            .apply(lambda series: self._aggregate(series, selected_aggregation))
            .reset_index(name="aggregated_value")
            .sort_values("aggregated_value", ascending=False)
        )
        summary = f"{selected_aggregation} {metric_name} grouped by {group_by}{week_suffix}."
        grouped["week_label"] = resolved_week_label or "latest"
        grouped["display_value"] = grouped["aggregated_value"].apply(
            lambda value: self._format_aggregate_value(metric_name, selected_aggregation, value)
        )
        return ToolResult(
            tool_name="aggregate_metric",
            summary=summary,
            evidence=[
                f"{row[group_by]}: {self._format_aggregate_value(metric_name, selected_aggregation, row['aggregated_value'])}"
                for _, row in grouped.head(10).iterrows()
            ],
            coverage=coverage,
            table_rows=self._to_records(grouped),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title=f"{metric_name} by {group_by}" + (f" ({resolved_week_label})" if resolved_week_label else ""),
                x=group_by,
                y="aggregated_value",
                rows=self._to_records(grouped),
            ),
        )

    def multi_metric_screen(
        self,
        primary_metric: str,
        secondary_metric: str,
        primary_condition: str = "high",
        secondary_condition: str = "low",
        filters: FilterSpec | dict[str, Any] | None = None,
        top_n: int = 10,
    ) -> ToolResult:
        if primary_condition not in {"high", "low"} or secondary_condition not in {"high", "low"}:
            raise ValueError("Conditions must be high or low.")

        primary_name = self._resolve_metric(primary_metric)
        secondary_name = self._resolve_metric(secondary_metric)

        primary_frame = self._apply_filters(self._latest_metric_frame(primary_name), filters)
        secondary_frame = self._apply_filters(self._latest_metric_frame(secondary_name), filters)
        merged = primary_frame[["zone_key", "country", "city", "zone", "value"]].rename(columns={"value": "primary_value"}).merge(
            secondary_frame[["zone_key", "value"]].rename(columns={"value": "secondary_value"}),
            on="zone_key",
            how="inner",
        )

        coverage = CoverageInfo(
            total_candidate_zones=int(primary_frame["zone_key"].nunique()),
            matched_zones=int(merged["zone_key"].nunique()),
            missing_metadata_zones=0,
            notes=[],
        )
        if merged.empty:
            return ToolResult(
                tool_name="multi_metric_screen",
                summary=f"No overlapping data found for {primary_name} and {secondary_name}.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        primary_threshold = merged["primary_value"].quantile(0.75 if primary_condition == "high" else 0.25)
        secondary_threshold = merged["secondary_value"].quantile(0.75 if secondary_condition == "high" else 0.25)
        primary_mask = merged["primary_value"] >= primary_threshold if primary_condition == "high" else merged["primary_value"] <= primary_threshold
        secondary_mask = (
            merged["secondary_value"] >= secondary_threshold
            if secondary_condition == "high"
            else merged["secondary_value"] <= secondary_threshold
        )
        screened = merged[primary_mask & secondary_mask].copy()
        screened["screen_score"] = (
            screened["primary_value"].rank(pct=True, ascending=primary_condition != "high")
            + screened["secondary_value"].rank(pct=True, ascending=secondary_condition != "high")
        )
        screened = screened.sort_values("screen_score", ascending=False).head(top_n)

        summary = (
            f"Found {len(screened)} zones with {primary_condition} {primary_name} and "
            f"{secondary_condition} {secondary_name}."
        )
        return ToolResult(
            tool_name="multi_metric_screen",
            summary=summary,
            evidence=[
                f"{row.zone}: {self._format_value(primary_name, row.primary_value)} / {self._format_value(secondary_name, row.secondary_value)}"
                for row in screened.itertuples()
            ],
            coverage=coverage,
            table_rows=self._to_records(screened[["country", "city", "zone", "primary_value", "secondary_value"]]),
            chart=ChartSpec(
                kind=ChartKind.SCATTER,
                title=f"{primary_name} vs {secondary_name}",
                x="primary_value",
                y="secondary_value",
                rows=self._to_records(
                    screened[["zone", "country", "primary_value", "secondary_value"]].rename(columns={"zone": "label"})
                ),
            ),
        )

    def correlation_scan(
        self,
        metrics: list[str] | None = None,
        filters: FilterSpec | dict[str, Any] | None = None,
        top_n: int = 10,
    ) -> ToolResult:
        latest_frame = self._apply_filters(self.fact_weekly[self.fact_weekly["week_offset"] == 0], filters)
        if metrics:
            metric_names = [self._resolve_metric(metric) for metric in metrics]
            latest_frame = latest_frame[latest_frame["metric"].isin(metric_names)]

        coverage = CoverageInfo(
            total_candidate_zones=int(latest_frame["zone_key"].nunique()),
            matched_zones=int(latest_frame["zone_key"].nunique()),
            missing_metadata_zones=int(latest_frame.loc[~latest_frame["has_zone_metadata"], "zone_key"].nunique()),
            notes=[],
        )
        if latest_frame.empty:
            return ToolResult(
                tool_name="correlation_scan",
                summary="No data found for the requested correlation scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        pivot = latest_frame.pivot_table(index="zone_key", columns="metric", values="value", aggfunc="mean")
        correlation_rows = []
        for metric_left, metric_right in combinations(pivot.columns.tolist(), 2):
            pair_frame = pivot[[metric_left, metric_right]].dropna()
            if len(pair_frame) < self.semantic.thresholds.correlation_min_samples:
                continue
            correlation_value = pair_frame[metric_left].corr(pair_frame[metric_right])
            if pd.isna(correlation_value):
                continue
            if abs(correlation_value) < self.semantic.thresholds.correlation_min_strength:
                continue
            correlation_rows.append(
                {
                    "metric_left": metric_left,
                    "metric_right": metric_right,
                    "correlation": float(correlation_value),
                    "sample_size": int(len(pair_frame)),
                }
            )

        correlation_frame = pd.DataFrame(correlation_rows)
        if correlation_frame.empty:
            return ToolResult(
                tool_name="correlation_scan",
                summary="No correlation pairs passed the configured strength thresholds.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        correlation_frame["abs_correlation"] = correlation_frame["correlation"].abs()
        correlation_frame = correlation_frame.sort_values("abs_correlation", ascending=False).head(top_n)
        summary = f"Identified {len(correlation_frame)} strong metric correlations in the selected scope."
        evidence = [
            f"{row.metric_left} vs {row.metric_right}: r={row.correlation:.2f} across {row.sample_size} zones."
            for row in correlation_frame.itertuples()
        ]

        chart_frame = correlation_frame.copy()
        chart_frame["pair"] = chart_frame["metric_left"] + " vs " + chart_frame["metric_right"]
        return ToolResult(
            tool_name="correlation_scan",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=self._to_records(correlation_frame[["metric_left", "metric_right", "correlation", "sample_size"]]),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title="Strong correlations",
                x="pair",
                y="correlation",
                rows=self._to_records(chart_frame[["pair", "correlation"]]),
            ),
        )

    def _orders_metric_correlations(self, filters: FilterSpec | dict[str, Any] | None = None) -> dict[str, float]:
        latest_frame = self._apply_filters(self.fact_weekly[self.fact_weekly["week_offset"] == 0], filters)
        pivot = latest_frame.pivot_table(index="zone_key", columns="metric", values="value", aggfunc="mean")
        if "Orders" not in pivot.columns:
            return {}

        correlations: dict[str, float] = {}
        orders_series = pivot["Orders"]
        for metric_name in pivot.columns:
            if metric_name == "Orders":
                continue
            pair_frame = pd.concat([orders_series, pivot[metric_name]], axis=1).dropna()
            if len(pair_frame) < self.semantic.thresholds.correlation_min_samples:
                continue
            correlation_value = pair_frame["Orders"].corr(pair_frame[metric_name])
            if pd.notna(correlation_value):
                correlations[metric_name] = float(correlation_value)
        return correlations

    def orders_growth_with_candidate_drivers(
        self,
        filters: FilterSpec | dict[str, Any] | None = None,
        top_n: int = 5,
        growth_weeks: int = 5,
    ) -> ToolResult:
        orders_history = self._apply_filters(self._metric_history_frame("Orders"), filters)
        coverage = self._coverage_info(self._latest_metric_frame("Orders"), filters)
        if orders_history.empty:
            return ToolResult(
                tool_name="orders_growth_with_candidate_drivers",
                summary="No Orders data found in the requested scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        pivot = orders_history.pivot_table(
            index=["zone_key", "country", "city", "zone"],
            columns="week_offset",
            values="value",
            aggfunc="mean",
        )
        start_offset = -abs(int(growth_weeks))
        available_offsets = sorted(offset for offset in pivot.columns.tolist() if offset < 0)
        if start_offset not in pivot.columns:
            if not available_offsets:
                return ToolResult(
                    tool_name="orders_growth_with_candidate_drivers",
                    summary="No historical weeks are available to calculate order growth.",
                    evidence=[],
                    coverage=coverage,
                    table_rows=[],
                )
            start_offset = available_offsets[0]

        growth_frame = pivot.dropna(subset=[start_offset, 0]).reset_index()
        growth_frame["order_growth_abs"] = growth_frame[0] - growth_frame[start_offset]
        growth_frame["order_growth_pct"] = growth_frame.apply(
            lambda row: (row["order_growth_abs"] / abs(row[start_offset])) if row[start_offset] else None,
            axis=1,
        )
        growth_frame = growth_frame.dropna(subset=["order_growth_pct"]).copy()
        if growth_frame.empty:
            return ToolResult(
                tool_name="orders_growth_with_candidate_drivers",
                summary="No comparable historical weeks are available to calculate order growth.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        current_orders_cutoff = float(max(25.0, growth_frame[0].quantile(0.15)))
        absolute_growth_cutoff = float(max(10.0, growth_frame["order_growth_abs"].quantile(0.50)))
        growth_frame["growth_pct_rank"] = growth_frame["order_growth_pct"].rank(pct=True, method="average")
        growth_frame["growth_abs_rank"] = growth_frame["order_growth_abs"].rank(pct=True, method="average")
        growth_frame["current_orders_rank"] = growth_frame[0].rank(pct=True, method="average")
        growth_frame["growth_score"] = (
            growth_frame["growth_pct_rank"] * 0.45
            + growth_frame["growth_abs_rank"] * 0.35
            + growth_frame["current_orders_rank"] * 0.20
        )
        growth_frame["passes_materiality_gate"] = (
            growth_frame[0].ge(current_orders_cutoff) | growth_frame["order_growth_abs"].ge(absolute_growth_cutoff)
        )
        candidate_frame = growth_frame[growth_frame["passes_materiality_gate"]].copy()
        if len(candidate_frame) < top_n:
            candidate_frame = growth_frame.copy()
            coverage.notes.append(
                "El ranking de crecimiento tuvo menos candidatos materiales que el top solicitado, asi que el fallback uso el growth score combinado sobre todo el scope."
            )

        candidate_frame = candidate_frame.sort_values(
            ["growth_score", "order_growth_abs", "order_growth_pct"],
            ascending=False,
        ).head(top_n)
        coverage.notes.append(
            f"El ranking de crecimiento prioriza materialidad: al menos {current_orders_cutoff:.0f} Orders actuales o {absolute_growth_cutoff:.0f} Orders netas nuevas en la ventana analizada."
        )

        correlation_weights = self._orders_metric_correlations(filters)
        evidence = []
        display_rows: list[dict[str, Any]] = []
        for _, row in candidate_frame.iterrows():
            zone_history = self.fact_weekly[
                (self.fact_weekly["zone_key"] == row["zone_key"])
                & (self.fact_weekly["metric"] != "Orders")
                & (self.fact_weekly["week_offset"].isin([start_offset, 0]))
            ]
            driver_candidates = []
            for metric_name, metric_frame in zone_history.groupby("metric"):
                pivot_metric = metric_frame.pivot_table(index="metric", columns="week_offset", values="value", aggfunc="mean")
                if start_offset not in pivot_metric.columns or 0 not in pivot_metric.columns:
                    continue
                start_value = float(pivot_metric.loc[metric_name, start_offset])
                end_value = float(pivot_metric.loc[metric_name, 0])
                raw_change = end_value - start_value
                directional_change = self._direction_multiplier(metric_name) * raw_change
                if directional_change <= 0:
                    continue
                weight = abs(correlation_weights.get(metric_name, 0.15))
                score = directional_change * max(weight, 0.15)
                driver_candidates.append((score, metric_name, start_value, end_value))

            driver_candidates.sort(reverse=True)
            top_drivers = driver_candidates[:3]
            driver_text = ", ".join(
                f"{metric_name}: {self._format_value(metric_name, end_value)} from {self._format_value(metric_name, start_value)}"
                for _, metric_name, start_value, end_value in top_drivers
            )
            materiality_reasons = []
            if float(row[0]) >= current_orders_cutoff:
                materiality_reasons.append(f"current Orders {self._format_value('Orders', row[0])}")
            if float(row["order_growth_abs"]) >= absolute_growth_cutoff:
                materiality_reasons.append(f"net growth {self._format_change_value('Orders', row['order_growth_abs'])}")
            if not materiality_reasons:
                materiality_reasons.append("selected by blended growth score within the current scope")
            evidence.append(
                f"{row['zone']}: Orders {self._format_value('Orders', row[start_offset])} -> {self._format_value('Orders', row[0])}. "
                f"Materiality: {', '.join(materiality_reasons)}. "
                f"Possible drivers: {driver_text or 'none'}."
            )
            display_rows.append(
                {
                    "country": row["country"],
                    "city": row["city"],
                    "zone": row["zone"],
                    "current_orders": row[0],
                    "prior_orders": row[start_offset],
                    "order_growth_abs": row["order_growth_abs"],
                    "order_growth_pct": row["order_growth_pct"],
                    "growth_score": row["growth_score"],
                    "materiality_gate": bool(row["passes_materiality_gate"]),
                    "materiality_reason": ", ".join(materiality_reasons),
                    "candidate_drivers": driver_text or "No positive candidate drivers found.",
                }
            )

        growth_display = pd.DataFrame(display_rows)
        summary = (
            f"Identified {len(growth_display)} zones with the strongest material order growth over the last {abs(start_offset)} weeks."
        )
        chart_frame = growth_display[["zone", "order_growth_pct"]].rename(columns={"zone": "label"})

        return ToolResult(
            tool_name="orders_growth_with_candidate_drivers",
            summary=summary,
            evidence=evidence[: top_n + 2],
            coverage=coverage,
            table_rows=self._to_records(growth_display),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title="Orders growth by zone",
                x="label",
                y="order_growth_pct",
                rows=self._to_records(chart_frame),
            ),
        )

    def peer_benchmark(
        self,
        metric: str,
        zone: str,
        filters: FilterSpec | dict[str, Any] | None = None,
        peer_basis: str = "country_zone_type",
    ) -> ToolResult:
        metric_name = self._resolve_metric(metric)
        resolved_filters = self._normalize_filters(filters)
        resolved_zone = self._resolve_entity_value("zone", zone, resolved_filters)
        latest_frame = self._latest_metric_frame(metric_name)
        coverage = self._coverage_info(latest_frame, resolved_filters)

        target_frame = self._apply_filters(latest_frame, resolved_filters)
        target_frame = target_frame[target_frame["zone"] == resolved_zone]
        if target_frame.empty:
            return ToolResult(
                tool_name="peer_benchmark",
                summary=f"Zone {resolved_zone} is not available for metric {metric_name} in the requested scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        target_row = target_frame.iloc[0]
        peer_frame = latest_frame[latest_frame["country"] == target_row["country"]].copy()
        peer_label = f"{target_row['country']}"
        if peer_basis == "country_zone_type" and pd.notna(target_row["zone_type"]):
            candidate_peers = peer_frame[peer_frame["zone_type"] == target_row["zone_type"]]
            if candidate_peers["zone_key"].nunique() >= self.semantic.thresholds.peer_min_size:
                peer_frame = candidate_peers
                peer_label = f"{target_row['country']} + {target_row['zone_type']}"

        peer_values = peer_frame["value"].dropna()
        if peer_values.empty:
            return ToolResult(
                tool_name="peer_benchmark",
                summary=f"No peer group was available for {resolved_zone}.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        comparison_value = float(target_row["value"])
        peer_average = float(peer_values.mean())
        percentile = float((peer_values <= comparison_value).mean() * 100)
        if self._direction(metric_name) == "lower_is_better":
            percentile = float((peer_values >= comparison_value).mean() * 100)

        benchmark_frame = pd.DataFrame(
            [
                {
                    "country": target_row["country"],
                    "city": target_row["city"],
                    "zone": resolved_zone,
                    "zone_type": target_row.get("zone_type"),
                    "zone_prioritization": target_row.get("zone_prioritization"),
                    "metric": metric_name,
                    "zone_value": comparison_value,
                    "peer_group": peer_label,
                    "peer_average": peer_average,
                    "percentile": percentile,
                }
            ]
        )
        summary = (
            f"{resolved_zone} sits at the {percentile:.0f}th percentile for {metric_name} against the {peer_label} peer group."
        )
        evidence = [
            f"Zone value: {self._format_value(metric_name, comparison_value)}.",
            f"Peer average: {self._format_value(metric_name, peer_average)} across {peer_values.shape[0]} zones.",
        ]
        return ToolResult(
            tool_name="peer_benchmark",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=self._to_records(benchmark_frame),
        )

    def anomaly_scan(
        self,
        metric: str | None = None,
        entity_level: str = "zone",
        filters: FilterSpec | dict[str, Any] | None = None,
        comparison_basis: str = "week_over_week",
        peer_level: str = "city_or_country",
        top_n: int = 10,
    ) -> ToolResult:
        if entity_level not in {"zone", "city", "country"}:
            raise ValueError("entity_level must be zone, city or country.")
        if comparison_basis not in {"week_over_week", "peer_group"}:
            raise ValueError("comparison_basis must be week_over_week or peer_group.")
        if peer_level not in {"city", "country", "city_or_country"}:
            raise ValueError("peer_level must be city, country or city_or_country.")

        metric_names = [self._resolve_metric(metric)] if metric else sorted(self.fact_weekly["metric"].dropna().astype(str).unique().tolist())
        anomalies = []
        base_coverage = self._coverage_info(self._latest_metric_frame("Orders"), filters)
        entity_columns_map = {
            "zone": ["zone_key", "country", "city", "zone"],
            "city": ["country", "city"],
            "country": ["country"],
        }
        entity_columns = entity_columns_map[entity_level]

        if comparison_basis == "peer_group":
            if entity_level != "zone":
                raise ValueError("peer_group anomaly_scan currently supports entity_level=zone only.")

            for metric_name in metric_names:
                latest_frame = self._apply_filters(self._latest_metric_frame(metric_name), filters)
                latest_frame = latest_frame[["zone_key", "country", "city", "zone", "value"]].dropna(subset=["value"]).copy()
                if latest_frame.empty:
                    continue

                city_groups = (
                    {key: group.copy() for key, group in latest_frame.groupby(["country", "city"], dropna=False)}
                    if peer_level in {"city", "city_or_country"}
                    else {}
                )
                country_groups = (
                    {key: group.copy() for key, group in latest_frame.groupby(["country"], dropna=False)}
                    if peer_level in {"country", "city_or_country"}
                    else {}
                )
                metric_type = self._metric_type(metric_name)

                for row in latest_frame.itertuples(index=False):
                    peer_frame = pd.DataFrame()
                    peer_level_used: str | None = None
                    peer_group_label = ""

                    if peer_level in {"city", "city_or_country"}:
                        city_group = city_groups.get((row.country, row.city))
                        if city_group is not None:
                            city_peers = city_group[city_group["zone_key"] != row.zone_key]
                            if city_peers["zone_key"].nunique() >= self.semantic.thresholds.peer_min_size:
                                peer_frame = city_peers
                                peer_level_used = "city"
                                peer_group_label = f"{row.city}, {row.country}"

                    if peer_level_used is None and peer_level in {"country", "city_or_country"}:
                        country_group = country_groups.get((row.country,))
                        if country_group is not None:
                            country_peers = country_group[country_group["zone_key"] != row.zone_key]
                            if country_peers["zone_key"].nunique() >= self.semantic.thresholds.peer_min_size:
                                peer_frame = country_peers
                                peer_level_used = "country"
                                peer_group_label = str(row.country)

                    if peer_level_used is None or peer_frame.empty:
                        continue

                    peer_average = float(peer_frame["value"].mean())
                    peer_std = float(peer_frame["value"].std(ddof=0))
                    if pd.isna(peer_std) or peer_std == 0:
                        continue

                    current_value = float(row.value)
                    gap_to_peer_average = current_value - peer_average
                    relative_gap = (gap_to_peer_average / abs(peer_average)) if peer_average else None
                    severity_score = abs(gap_to_peer_average / peer_std)

                    if metric_type in {"bounded_rate", "ratio_cost"}:
                        qualifies = severity_score >= self.semantic.thresholds.robust_zscore_cutoff and (
                            abs(gap_to_peer_average) >= self.semantic.thresholds.bounded_abs_floor
                            or (relative_gap is not None and abs(relative_gap) >= self.semantic.thresholds.anomaly_relative_change)
                        )
                        trigger_rule = (
                            f"peer_zscore>={self.semantic.thresholds.robust_zscore_cutoff:.1f} and "
                            f"(abs_gap>={self.semantic.thresholds.bounded_abs_floor:.2f} or "
                            f"relative_gap>={self.semantic.thresholds.anomaly_relative_change:.0%})"
                        )
                    elif metric_type == "volume":
                        qualifies = severity_score >= self.semantic.thresholds.robust_zscore_cutoff and (
                            relative_gap is not None and abs(relative_gap) >= self.semantic.thresholds.anomaly_relative_change
                        )
                        trigger_rule = (
                            f"peer_zscore>={self.semantic.thresholds.robust_zscore_cutoff:.1f} and "
                            f"relative_gap>={self.semantic.thresholds.anomaly_relative_change:.0%}"
                        )
                    else:
                        qualifies = severity_score >= self.semantic.thresholds.robust_zscore_cutoff
                        trigger_rule = f"peer_zscore>={self.semantic.thresholds.robust_zscore_cutoff:.1f}"

                    if not qualifies:
                        continue

                    anomalies.append(
                        {
                            "metric": metric_name,
                            "entity_level": entity_level,
                            "zone_key": row.zone_key,
                            "country": row.country,
                            "city": row.city,
                            "zone": row.zone,
                            "comparison_basis": comparison_basis,
                            "peer_level_requested": peer_level,
                            "peer_level_used": peer_level_used,
                            "peer_group_label": peer_group_label,
                            "current_value": current_value,
                            "peer_average": peer_average,
                            "peer_std": peer_std,
                            "gap_to_peer_average": gap_to_peer_average,
                            "relative_gap": relative_gap,
                            "severity_score": severity_score,
                            "trigger_rule": trigger_rule,
                            "direction_vs_peer": "above_peer_average" if gap_to_peer_average > 0 else "below_peer_average",
                        }
                    )

            if not anomalies:
                return ToolResult(
                    tool_name="anomaly_scan",
                    summary="No peer-group anomalies passed the configured thresholds.",
                    evidence=[],
                    coverage=base_coverage,
                    table_rows=[],
                )

            anomaly_frame = (
                pd.DataFrame(anomalies)
                .assign(relative_gap_abs=lambda frame: frame["relative_gap"].abs().fillna(0.0))
                .sort_values(["severity_score", "relative_gap_abs"], ascending=[False, False], na_position="last")
                .head(top_n)
            )
            anomalous_zone_count = int(anomaly_frame["zone_key"].nunique())
            summary = (
                f"Detected {len(anomaly_frame)} anomalous zone/metric combinations across {anomalous_zone_count} zones "
                f"versus city/country peer groups."
            )
            evidence = []
            for _, row in anomaly_frame.iterrows():
                evidence_line = (
                    f"{row['metric']} in {row['zone']} vs {row['peer_level_used']} peers ({row['peer_group_label']}): "
                    f"{self._format_value(row['metric'], row['current_value'])} vs peer avg {self._format_value(row['metric'], row['peer_average'])}"
                )
                if row.get("relative_gap") is not None and pd.notna(row["relative_gap"]):
                    evidence_line += f" ({float(row['relative_gap']):+.1%})"
                evidence_line += f"; severity {float(row['severity_score']):.2f}."
                evidence.append(evidence_line)

            chart_frame = anomaly_frame.assign(label=anomaly_frame["zone"] + " | " + anomaly_frame["metric"])[["label", "severity_score"]]
            return ToolResult(
                tool_name="anomaly_scan",
                summary=summary,
                evidence=evidence,
                coverage=base_coverage,
                table_rows=self._to_records(
                    anomaly_frame[
                        [
                            "metric",
                            "entity_level",
                            "country",
                            "city",
                            "zone",
                            "comparison_basis",
                            "peer_level_requested",
                            "peer_level_used",
                            "peer_group_label",
                            "current_value",
                            "peer_average",
                            "peer_std",
                            "gap_to_peer_average",
                            "relative_gap",
                            "severity_score",
                            "trigger_rule",
                            "direction_vs_peer",
                        ]
                    ]
                ),
                chart=ChartSpec(
                    kind=ChartKind.BAR,
                    title="Peer-group anomaly severity",
                    x="label",
                    y="severity_score",
                    rows=self._to_records(chart_frame),
                ),
            )

        for metric_name in metric_names:
            history = self._apply_filters(self._metric_history_frame(metric_name), filters)
            if history.empty:
                continue
            pivot = history.pivot_table(
                index=entity_columns,
                columns="week_offset",
                values="value",
                aggfunc="mean",
            )
            if -1 not in pivot.columns or 0 not in pivot.columns:
                continue

            pivot = pivot.dropna(subset=[-1, 0]).reset_index()
            pivot["change"] = pivot[0] - pivot[-1]
            pivot["relative_change"] = pivot.apply(lambda row: (row["change"] / abs(row[-1])) if row[-1] else None, axis=1)
            pivot["relative_change"] = pd.to_numeric(pivot["relative_change"], errors="coerce")

            metric_type = self._metric_type(metric_name)
            if metric_type in {"bounded_rate", "ratio_cost"}:
                flagged = pivot[
                    pivot["change"].abs().ge(self.semantic.thresholds.bounded_abs_floor)
                    & pivot["relative_change"].abs().fillna(0).ge(self.semantic.thresholds.anomaly_relative_change)
                ].copy()
                flagged["severity_score"] = flagged["change"].abs()
                flagged["trigger_rule"] = (
                    f"abs_change>={self.semantic.thresholds.bounded_abs_floor:.2f} and "
                    f"relative_change>={self.semantic.thresholds.anomaly_relative_change:.0%}"
                )
            elif metric_type == "volume":
                pivot["severity_score"] = self._robust_zscore(pivot["change"]).abs()
                flagged = pivot[
                    pivot["severity_score"].ge(self.semantic.thresholds.robust_zscore_cutoff)
                    & pivot["relative_change"].abs().fillna(0).ge(self.semantic.thresholds.anomaly_relative_change)
                ].copy()
                flagged["trigger_rule"] = (
                    f"robust_zscore>={self.semantic.thresholds.robust_zscore_cutoff:.1f} and "
                    f"relative_change>={self.semantic.thresholds.anomaly_relative_change:.0%}"
                )
            else:
                pivot["severity_score"] = self._robust_zscore(pivot["change"]).abs()
                flagged = pivot[pivot["severity_score"].ge(self.semantic.thresholds.robust_zscore_cutoff)].copy()
                flagged["trigger_rule"] = f"robust_zscore>={self.semantic.thresholds.robust_zscore_cutoff:.1f}"

            if flagged.empty:
                continue
            flagged["metric"] = metric_name
            flagged["entity_level"] = entity_level
            if entity_level == "zone":
                flagged["entity_value"] = flagged["zone"]
            elif entity_level == "city":
                flagged["entity_value"] = flagged["city"]
            else:
                flagged["entity_value"] = flagged["country"]
            anomalies.append(flagged)

        if not anomalies:
            return ToolResult(
                tool_name="anomaly_scan",
                summary="No anomalies passed the configured thresholds.",
                evidence=[],
                coverage=base_coverage,
                table_rows=[],
            )

        anomaly_frame = pd.concat(anomalies, ignore_index=True).sort_values("severity_score", ascending=False).head(top_n)
        summary = f"Detected {len(anomaly_frame)} notable week-over-week anomalies at the {entity_level} level."
        evidence = []
        label_column = "zone" if entity_level == "zone" else "city" if entity_level == "city" else "country"
        for _, row in anomaly_frame.iterrows():
            evidence_line = (
                f"{row['metric']} in {row[label_column]}: "
                f"{self._format_value(row['metric'], row[-1])} -> {self._format_value(row['metric'], row[0])}"
            )
            if row.get("relative_change") is not None and pd.notna(row["relative_change"]):
                evidence_line += f" ({row['relative_change']:.1%})"
            evidence.append(evidence_line)
        chart_frame = anomaly_frame[[label_column, "severity_score"]].rename(columns={label_column: "label"})
        return ToolResult(
            tool_name="anomaly_scan",
            summary=summary,
            evidence=evidence,
            coverage=base_coverage,
            table_rows=self._to_records(
                anomaly_frame[entity_columns + ["metric", "entity_level", "entity_value", -1, 0, "change", "relative_change", "severity_score", "trigger_rule"]]
                .rename(columns={-1: "previous_value", 0: "current_value"})
            ),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title="Anomaly severity",
                x="label",
                y="severity_score",
                rows=self._to_records(chart_frame),
            ),
        )

    def deterioration_scan(
        self,
        metric: str | None = None,
        filters: FilterSpec | dict[str, Any] | None = None,
        top_n: int = 10,
        streak: int = 3,
    ) -> ToolResult:
        metric_names = [self._resolve_metric(metric)] if metric else sorted(self.fact_weekly["metric"].dropna().astype(str).unique().tolist())
        detections = []
        base_coverage = self._coverage_info(self._latest_metric_frame("Orders"), filters)
        required_offsets = list(range(-abs(streak), 1))

        for metric_name in metric_names:
            history = self._apply_filters(self._metric_history_frame(metric_name), filters)
            if history.empty:
                continue
            pivot = history.pivot_table(
                index=["zone_key", "country", "city", "zone"],
                columns="week_offset",
                values="value",
                aggfunc="mean",
            )
            if not all(offset in pivot.columns for offset in required_offsets):
                continue

            pivot = pivot.dropna(subset=required_offsets).reset_index()
            multiplier = self._direction_multiplier(metric_name)
            rows = []
            for _, current_row in pivot.iterrows():
                series = [current_row[offset] for offset in required_offsets]
                deltas = pd.Series(series).diff().dropna() * multiplier
                if (deltas < 0).all():
                    rows.append(
                        {
                            "zone_key": current_row["zone_key"],
                            "country": current_row["country"],
                            "city": current_row["city"],
                            "zone": current_row["zone"],
                            "metric": metric_name,
                            "start_value": series[0],
                            "end_value": series[-1],
                            "deterioration_score": abs((series[-1] - series[0]) * multiplier),
                        }
                    )
            if rows:
                detections.append(pd.DataFrame(rows))

        if not detections:
            return ToolResult(
                tool_name="deterioration_scan",
                summary="No sustained deterioration sequences were detected.",
                evidence=[],
                coverage=base_coverage,
                table_rows=[],
            )

        deterioration_frame = pd.concat(detections, ignore_index=True).sort_values("deterioration_score", ascending=False).head(top_n)
        summary = f"Detected {len(deterioration_frame)} sustained deterioration sequences."
        evidence = [
            f"{row.metric} in {row.zone}: {self._format_value(row.metric, row.start_value)} -> {self._format_value(row.metric, row.end_value)}"
            for row in deterioration_frame.itertuples()
        ]
        chart_frame = deterioration_frame[["zone", "deterioration_score"]].rename(columns={"zone": "label"})
        return ToolResult(
            tool_name="deterioration_scan",
            summary=summary,
            evidence=evidence,
            coverage=base_coverage,
            table_rows=self._to_records(deterioration_frame),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title="Deterioration severity",
                x="label",
                y="deterioration_score",
                rows=self._to_records(chart_frame),
            ),
        )

    def _benchmark_candidates(self, filters: FilterSpec | dict[str, Any] | None = None, top_n: int = 5) -> pd.DataFrame:
        latest_frame = self._apply_filters(self.fact_weekly[self.fact_weekly["week_offset"] == 0], filters)
        records = []
        for metric_name in latest_frame["metric"].dropna().unique().tolist():
            metric_frame = latest_frame[(latest_frame["metric"] == metric_name) & latest_frame["zone_type"].notna()].copy()
            if metric_frame.empty:
                continue
            for (_, zone_type), group in metric_frame.groupby(["country", "zone_type"]):
                if group["zone_key"].nunique() < self.semantic.thresholds.peer_min_size:
                    continue
                metric_values = group["value"]
                mean_value = metric_values.mean()
                std_value = metric_values.std(ddof=0)
                if pd.isna(std_value) or std_value == 0:
                    continue
                multiplier = self._direction_multiplier(metric_name)
                group = group.copy()
                group["performance_gap"] = multiplier * (group["value"] - mean_value) / std_value
                laggards = group[group["performance_gap"] < -2.0]
                for row in laggards.itertuples():
                    records.append(
                        {
                            "zone_key": row.zone_key,
                            "metric": metric_name,
                            "country": row.country,
                            "city": row.city,
                            "zone": row.zone,
                            "zone_type": row.zone_type,
                            "value": row.value,
                            "peer_average": mean_value,
                            "performance_gap": row.performance_gap,
                        }
                    )
        if not records:
            return pd.DataFrame()
        return pd.DataFrame(records).sort_values("performance_gap").head(top_n)

    def _opportunity_candidates(self, filters: FilterSpec | dict[str, Any] | None = None, top_n: int = 5) -> pd.DataFrame:
        orders_frame = self._apply_filters(self._latest_metric_frame("Orders"), filters)
        if orders_frame.empty:
            return pd.DataFrame()

        high_volume_cutoff = orders_frame["value"].quantile(0.75)
        high_volume = orders_frame[orders_frame["value"] >= high_volume_cutoff][["zone_key", "country", "city", "zone", "value"]].rename(
            columns={"value": "orders"}
        )
        latest_frame = self._apply_filters(self.fact_weekly[self.fact_weekly["week_offset"] == 0], filters)
        quality_metrics = ["Perfect Orders", "Lead Penetration", "Non-Pro PTC > OP", "Gross Profit UE"]
        scoped_quality = latest_frame[latest_frame["metric"].isin(quality_metrics)]
        if scoped_quality.empty:
            return pd.DataFrame()

        medians = scoped_quality.groupby("metric")["value"].median().to_dict()
        metric_pivot = scoped_quality.pivot_table(index="zone_key", columns="metric", values="value", aggfunc="mean").reset_index()
        opportunities = high_volume.merge(metric_pivot, on="zone_key", how="left")

        underperforming_metrics = []
        scores = []
        for _, row in opportunities.iterrows():
            issues = []
            score = 0.0
            for metric_name in quality_metrics:
                value = row.get(metric_name)
                if value is None or pd.isna(value):
                    continue
                multiplier = self._direction_multiplier(metric_name)
                gap = multiplier * (value - medians[metric_name])
                if gap < 0:
                    issues.append(metric_name)
                    score += abs(gap)
            underperforming_metrics.append(", ".join(issues))
            scores.append(score)
        opportunities["underperforming_metrics"] = underperforming_metrics
        opportunities["opportunity_score"] = scores
        opportunities = opportunities[opportunities["opportunity_score"] > 0]
        return opportunities.sort_values(["opportunity_score", "orders"], ascending=[False, False]).head(top_n)

    def zone_health_summary(
        self,
        zone: str,
        filters: FilterSpec | dict[str, Any] | None = None,
    ) -> ToolResult:
        resolved_filters = self._normalize_filters(filters)
        resolved_zone = self._resolve_entity_value("zone", zone, resolved_filters)
        latest_scope = self._apply_filters(self.fact_weekly[self.fact_weekly["week_offset"] == 0], resolved_filters)
        zone_frame = latest_scope[latest_scope["zone"] == resolved_zone]
        coverage = CoverageInfo(
            total_candidate_zones=int(latest_scope["zone_key"].nunique()),
            matched_zones=int(zone_frame["zone_key"].nunique()),
            missing_metadata_zones=int(latest_scope.loc[~latest_scope["has_zone_metadata"], "zone_key"].nunique()),
            notes=[],
        )
        if zone_frame.empty:
            return ToolResult(
                tool_name="zone_health_summary",
                summary=f"No data found for zone {resolved_zone} in the selected scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        zone_key = zone_frame["zone_key"].iloc[0]
        key_metrics = ["Orders", "Gross Profit UE", "Perfect Orders", "Lead Penetration", "Non-Pro PTC > OP"]
        metric_rows = []
        evidence = []
        for metric_name in key_metrics:
            metric_frame = zone_frame[zone_frame["metric"] == metric_name]
            if metric_frame.empty:
                continue
            value = float(metric_frame["value"].iloc[0])
            benchmark = None
            if metric_name != "Orders":
                benchmark_result = self.peer_benchmark(metric=metric_name, zone=resolved_zone, filters=resolved_filters)
                if benchmark_result.table_rows:
                    benchmark = benchmark_result.table_rows[0]["percentile"]
                    evidence.append(
                        f"{metric_name}: {self._format_value(metric_name, value)} and percentile {benchmark:.0f} vs peers."
                    )
            else:
                evidence.append(f"{metric_name}: {self._format_value(metric_name, value)} current weekly volume.")
            metric_rows.append(
                {
                    "metric": metric_name,
                    "value": value,
                    "formatted_value": self._format_value(metric_name, value),
                    "peer_percentile": benchmark,
                }
            )

        anomaly_result = self.anomaly_scan(filters={"zones": [resolved_zone]}, top_n=5)
        deterioration_result = self.deterioration_scan(filters={"zones": [resolved_zone]}, top_n=5)
        anomaly_count = len(anomaly_result.table_rows)
        deterioration_count = len(deterioration_result.table_rows)
        summary = (
            f"{resolved_zone} has {anomaly_count} current anomalies and {deterioration_count} sustained deterioration signals "
            f"in the latest analytical snapshot."
        )
        if anomaly_count:
            evidence.append(f"Anomalies detected: {anomaly_count}.")
        if deterioration_count:
            evidence.append(f"Deteriorations detected: {deterioration_count}.")

        return ToolResult(
            tool_name="zone_health_summary",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=metric_rows,
        )

    def intervention_priority_scan(
        self,
        filters: FilterSpec | dict[str, Any] | None = None,
        top_n: int = 5,
    ) -> ToolResult:
        orders_frame = self._apply_filters(self._latest_metric_frame("Orders"), filters)
        coverage = self._coverage_info(self._latest_metric_frame("Orders"), filters)
        if orders_frame.empty:
            return ToolResult(
                tool_name="intervention_priority_scan",
                summary="No Orders data found to rank intervention priorities.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        priority_frame = orders_frame[["zone_key", "country", "city", "zone", "value"]].rename(columns={"value": "orders"}).copy()
        priority_frame["orders_score"] = priority_frame["orders"].rank(pct=True)
        priority_frame["orders_percentile"] = (priority_frame["orders_score"] * 100).round(0)

        anomaly_rows = pd.DataFrame(self.anomaly_scan(filters=filters, top_n=200).table_rows)
        if not anomaly_rows.empty:
            anomaly_rows = anomaly_rows.sort_values("severity_score", ascending=False).copy()
            anomaly_rows = (
                anomaly_rows.groupby(["country", "city", "zone"], as_index=False)
                .agg(
                    anomaly_count=("metric", "size"),
                    anomaly_severity=("severity_score", "max"),
                    anomaly_metric=("metric", "first"),
                    anomaly_relative_change=("relative_change", "first"),
                    anomaly_previous_value=("previous_value", "first"),
                    anomaly_current_value=("current_value", "first"),
                )
            )
            anomaly_rows["anomaly_score_norm"] = anomaly_rows["anomaly_severity"].rank(pct=True)
        deterioration_rows = pd.DataFrame(self.deterioration_scan(filters=filters, top_n=200).table_rows)
        if not deterioration_rows.empty:
            deterioration_rows = deterioration_rows.sort_values("deterioration_score", ascending=False).copy()
            deterioration_rows = (
                deterioration_rows.groupby(["country", "city", "zone"], as_index=False)
                .agg(
                    deterioration_count=("metric", "size"),
                    deterioration_metric=("metric", "first"),
                    deterioration_score=("deterioration_score", "max"),
                    deterioration_start_value=("start_value", "first"),
                    deterioration_end_value=("end_value", "first"),
                )
            )
            deterioration_rows["deterioration_score_norm"] = deterioration_rows["deterioration_score"].rank(pct=True)

        opportunities = self._opportunity_candidates(filters=filters, top_n=200)
        if not opportunities.empty:
            opportunities["opportunity_score_norm"] = opportunities["opportunity_score"].rank(pct=True)
            opportunities["opportunity_metric_count"] = opportunities["underperforming_metrics"].apply(
                lambda value: len([item for item in str(value).split(",") if item.strip()])
            )
            opportunities = opportunities[
                [
                    "country",
                    "city",
                    "zone",
                    "opportunity_score",
                    "opportunity_score_norm",
                    "underperforming_metrics",
                    "opportunity_metric_count",
                ]
            ]

        merged = priority_frame.merge(anomaly_rows, on=["country", "city", "zone"], how="left") if not anomaly_rows.empty else priority_frame
        merged = merged.merge(deterioration_rows, on=["country", "city", "zone"], how="left") if not deterioration_rows.empty else merged
        merged = merged.merge(opportunities, on=["country", "city", "zone"], how="left") if not opportunities.empty else merged

        for column_name in ("anomaly_score_norm", "deterioration_score_norm", "opportunity_score_norm"):
            if column_name not in merged:
                merged[column_name] = 0.0
            merged[column_name] = merged[column_name].fillna(0.0)

        if "underperforming_metrics" not in merged:
            merged["underperforming_metrics"] = ""
        merged["underperforming_metrics"] = merged["underperforming_metrics"].fillna("")
        for column_name in (
            "anomaly_count",
            "deterioration_count",
            "opportunity_metric_count",
        ):
            if column_name not in merged:
                merged[column_name] = 0
            merged[column_name] = merged[column_name].fillna(0).astype(int)

        merged["priority_score"] = (
            merged["orders_score"] * 0.40
            + merged["anomaly_score_norm"] * 0.25
            + merged["deterioration_score_norm"] * 0.20
            + merged["opportunity_score_norm"] * 0.15
        )
        merged["orders_component"] = merged["orders_score"] * 0.40
        merged["anomaly_component"] = merged["anomaly_score_norm"] * 0.25
        merged["deterioration_component"] = merged["deterioration_score_norm"] * 0.20
        merged["opportunity_component"] = merged["opportunity_score_norm"] * 0.15
        merged["orders_formatted"] = merged["orders"].apply(lambda value: self._format_value("Orders", value))
        merged["priority_drivers"] = merged.apply(
            lambda row: ", ".join(
                reason
                for reason in [
                    f"Orders p{int(row['orders_percentile'])} ({row['orders_formatted']})" if row["orders_score"] >= 0.75 else "",
                    (
                        f"anomalia en {row['anomaly_metric']} ({float(row['anomaly_relative_change']):.1%})"
                        if pd.notna(row.get("anomaly_relative_change")) and pd.notna(row.get("anomaly_metric"))
                        else (f"anomalia en {row['anomaly_metric']}" if pd.notna(row.get("anomaly_metric")) else "")
                    ),
                    f"deterioro en {row['deterioration_metric']}" if pd.notna(row.get("deterioration_metric")) else "",
                    f"oportunidad en {row['underperforming_metrics']}" if row["underperforming_metrics"] else "",
                ]
                if reason
            ),
            axis=1,
        )
        merged["reasons"] = merged["priority_drivers"]
        merged = merged.sort_values("priority_score", ascending=False).head(top_n)

        summary = f"Ranked {len(merged)} zones for intervention priority."
        evidence = [
            (
                f"{row.zone}: score {row.priority_score:.2f}; "
                f"Orders {row.orders_formatted}; "
                f"drivers {row.priority_drivers or 'mezcla general de riesgo'}."
            )
            for row in merged.itertuples()
        ]
        chart_frame = merged[["zone", "priority_score"]].rename(columns={"zone": "label"})
        return ToolResult(
            tool_name="intervention_priority_scan",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=self._to_records(
                merged[
                    [
                        "country",
                        "city",
                        "zone",
                        "orders",
                        "orders_formatted",
                        "orders_percentile",
                        "priority_score",
                        "orders_component",
                        "anomaly_component",
                        "deterioration_component",
                        "opportunity_component",
                        "anomaly_count",
                        "anomaly_metric",
                        "anomaly_relative_change",
                        "anomaly_previous_value",
                        "anomaly_current_value",
                        "deterioration_count",
                        "deterioration_metric",
                        "deterioration_start_value",
                        "deterioration_end_value",
                        "underperforming_metrics",
                        "priority_drivers",
                        "reasons",
                    ]
                ]
            ),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title="Intervention priority",
                x="label",
                y="priority_score",
                rows=self._to_records(chart_frame),
            ),
        )

    def high_volume_opportunity_scan(
        self,
        filters: FilterSpec | dict[str, Any] | None = None,
        top_n: int = 5,
    ) -> ToolResult:
        orders_frame = self._apply_filters(self._latest_metric_frame("Orders"), filters)
        coverage = self._coverage_info(self._latest_metric_frame("Orders"), filters)
        opportunities = self._opportunity_candidates(filters=filters, top_n=top_n)
        if opportunities.empty:
            return ToolResult(
                tool_name="high_volume_opportunity_scan",
                summary="No high-volume opportunity zones passed the configured thresholds.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        opportunities = opportunities.head(top_n).copy()
        summary = f"Found {len(opportunities)} high-volume zones with clear execution upside."
        evidence = [
            (
                f"{row.zone}: {self._format_value('Orders', row.orders)} orders and room to improve "
                f"{row.underperforming_metrics or 'multiple execution metrics'}."
            )
            for row in opportunities.itertuples()
        ]
        chart_frame = opportunities[["zone", "opportunity_score"]].rename(columns={"zone": "label"})
        return ToolResult(
            tool_name="high_volume_opportunity_scan",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=self._to_records(
                opportunities[["country", "city", "zone", "orders", "opportunity_score", "underperforming_metrics"]]
            ),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title="High-volume opportunities",
                x="label",
                y="opportunity_score",
                rows=self._to_records(chart_frame),
            ),
        )

    def group_metric_mix_scan(
        self,
        metric_left: str,
        metric_right: str,
        group_by: str = "country",
        filters: FilterSpec | dict[str, Any] | None = None,
        objective: str = "worst",
        top_n: int = 5,
    ) -> ToolResult:
        if group_by not in {"country", "zone_type", "zone_prioritization"}:
            raise ValueError("group_by must be country, zone_type or zone_prioritization.")
        if objective not in {"best", "worst"}:
            raise ValueError("objective must be best or worst.")

        left_name = self._resolve_metric(metric_left)
        right_name = self._resolve_metric(metric_right)
        left_frame = self._apply_filters(self._latest_metric_frame(left_name), filters)
        right_frame = self._apply_filters(self._latest_metric_frame(right_name), filters)
        coverage = self._coverage_info(self._latest_metric_frame(left_name), filters)

        if left_frame.empty or right_frame.empty:
            return ToolResult(
                tool_name="group_metric_mix_scan",
                summary=f"No overlapping data found for {left_name} and {right_name} in the selected scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        left_grouped = (
            left_frame.groupby(group_by)["value"]
            .apply(lambda series: self._aggregate(series, self._default_aggregation(left_name)))
            .reset_index(name="metric_left_value")
        )
        right_grouped = (
            right_frame.groupby(group_by)["value"]
            .apply(lambda series: self._aggregate(series, self._default_aggregation(right_name)))
            .reset_index(name="metric_right_value")
        )
        merged = left_grouped.merge(right_grouped, on=group_by, how="inner")
        if merged.empty:
            return ToolResult(
                tool_name="group_metric_mix_scan",
                summary=f"No groups have both {left_name} and {right_name} available in the selected scope.",
                evidence=[],
                coverage=coverage,
                table_rows=[],
            )

        merged["left_score"] = merged["metric_left_value"].rank(
            pct=True,
            ascending=self._direction(left_name) == "lower_is_better",
        )
        merged["right_score"] = merged["metric_right_value"].rank(
            pct=True,
            ascending=self._direction(right_name) == "lower_is_better",
        )
        merged["composite_score"] = (merged["left_score"] + merged["right_score"]) / 2.0
        ascending = objective == "worst"
        ranked = merged.sort_values("composite_score", ascending=ascending).head(top_n).copy()

        headline = ranked.iloc[0]
        summary = (
            f"{'Worst' if ascending else 'Best'} {len(ranked)} {group_by} groups for the combined performance of "
            f"{left_name} and {right_name}. Lead group: {headline[group_by]}."
        )
        evidence = [
            (
                f"{row[group_by]}: {left_name}={self._format_value(left_name, row['metric_left_value'])}, "
                f"{right_name}={self._format_value(right_name, row['metric_right_value'])}, "
                f"composite={row['composite_score']:.2f}"
            )
            for _, row in ranked.iterrows()
        ]
        chart_frame = ranked[[group_by, "composite_score"]].rename(columns={group_by: "label"})
        return ToolResult(
            tool_name="group_metric_mix_scan",
            summary=summary,
            evidence=evidence,
            coverage=coverage,
            table_rows=self._to_records(ranked[[group_by, "metric_left_value", "metric_right_value", "composite_score"]]),
            chart=ChartSpec(
                kind=ChartKind.BAR,
                title=f"{left_name} + {right_name} composite by {group_by}",
                x="label",
                y="composite_score",
                rows=self._to_records(chart_frame),
            ),
        )

    def suggest_follow_up_analyses(
        self,
        filters: FilterSpec | dict[str, Any] | None = None,
        metric: str | None = None,
        top_n: int | None = None,
    ) -> ToolResult:
        resolved_metric = self._resolve_metric(metric) if metric else None
        anomaly_result = self.anomaly_scan(metric=resolved_metric, filters=filters, top_n=1)
        deterioration_result = self.deterioration_scan(metric=resolved_metric, filters=filters, top_n=1)
        growth_result = self.orders_growth_with_candidate_drivers(filters=filters, top_n=1)
        opportunity_result = self.high_volume_opportunity_scan(filters=filters, top_n=1)
        suggestions: list[dict[str, str]] = []

        if anomaly_result.table_rows:
            row = anomaly_result.table_rows[0]
            suggestions.append(
                {
                    "suggestion": f"Deep dive on anomaly in {row['zone']}",
                    "rationale": f"Latest anomaly on {row['metric']} changed sharply and may need root-cause analysis.",
                }
            )
        if deterioration_result.table_rows:
            row = deterioration_result.table_rows[0]
            suggestions.append(
                {
                    "suggestion": f"Benchmark deteriorating zone {row['zone']}",
                    "rationale": f"{row['metric']} has a sustained decline and should be contrasted against its peers.",
                }
            )
        if growth_result.table_rows:
            row = growth_result.table_rows[0]
            suggestions.append(
                {
                    "suggestion": f"Validate growth drivers in {row['zone']}",
                    "rationale": f"The zone is growing in Orders and has candidate operational drivers worth validating.",
                }
            )
        if opportunity_result.table_rows:
            row = opportunity_result.table_rows[0]
            suggestions.append(
                {
                    "suggestion": f"Recover execution in {row['zone']}",
                    "rationale": (
                        f"The zone already has meaningful order volume but underperforms on {row['underperforming_metrics']}."
                    ),
                }
            )

        deduped_suggestions: list[dict[str, str]] = []
        seen_suggestions: set[str] = set()
        for suggestion in suggestions:
            normalized = suggestion["suggestion"].strip().lower()
            if not normalized or normalized in seen_suggestions:
                continue
            seen_suggestions.add(normalized)
            deduped_suggestions.append(suggestion)

        suggestion_limit = top_n or 4
        deduped_suggestions = deduped_suggestions[:suggestion_limit]

        coverage = self._coverage_info(self._latest_metric_frame("Orders"), filters)
        summary = f"Generated {len(deduped_suggestions)} proactive follow-up analyses."
        return ToolResult(
            tool_name="suggest_follow_up_analyses",
            summary=summary,
            evidence=[item["suggestion"] for item in deduped_suggestions],
            coverage=coverage,
            table_rows=deduped_suggestions,
        )

    def build_executive_report(self, filters: FilterSpec | dict[str, Any] | None = None) -> ToolResult:
        return self._build_executive_report_v2(filters)

    def _build_executive_report_v2(self, filters: FilterSpec | dict[str, Any] | None = None) -> ToolResult:
        max_items_per_category = 3
        candidate_top_n = 80
        resolved_scope = self._normalize_filters(filters).model_dump()
        anomaly_result = self.anomaly_scan(filters=filters, top_n=candidate_top_n)
        peer_outlier_result = self.anomaly_scan(
            filters=filters,
            entity_level="zone",
            comparison_basis="peer_group",
            peer_level="city_or_country",
            top_n=20,
        )
        deterioration_result = self.deterioration_scan(filters=filters, top_n=candidate_top_n)
        correlation_result = self.correlation_scan(filters=filters, top_n=12)
        priority_result = self.intervention_priority_scan(filters=filters, top_n=10)
        growth_result = self.orders_growth_with_candidate_drivers(filters=filters, top_n=10, growth_weeks=5)
        consistent_improvement_result = self.consistent_metric_change_scan(
            metrics=["Orders", "Gross Profit UE", "Perfect Orders"],
            entity_level="zone",
            filters=filters,
            start_week_label="L8W_ROLL",
            end_week_label="L0W_ROLL",
            min_matching_metrics=3,
            desired_signal="improvement",
            top_n=100,
        )
        benchmark_frame = self._benchmark_candidates(filters=filters, top_n=candidate_top_n)
        opportunity_frame = self._opportunity_candidates(filters=filters, top_n=candidate_top_n)
        orders_lookup = self._latest_orders_lookup(filters)
        orders_scope_lookup = self._latest_orders_scope_lookup(filters)
        orders_series = pd.Series(list(orders_lookup.values()), dtype=float) if orders_lookup else pd.Series(dtype=float)
        high_impact_orders_cutoff = float(orders_series.quantile(0.75)) if not orders_series.empty else None
        material_orders_cutoff = float(max(250.0, orders_series.quantile(0.25))) if not orders_series.empty else 250.0
        benchmark_orders_cutoff = float(max(material_orders_cutoff, 1000.0))

        sections: dict[str, list[InsightItem]] = {
            "priority_zones": [],
            "anomalies": [],
            "deterioration": [],
            "peer_outliers": [],
            "benchmarking": [],
            "growth_watchlist": [],
            "opportunities": [],
            "replicable_wins": [],
            "correlations": [],
        }

        for row in priority_result.table_rows[:max_items_per_category]:
            priority_score = float(row.get("priority_score") or 0.0)
            orders_text = str(row.get("orders_formatted") or "").strip() or self._format_value("Orders", row.get("orders"))
            severity = "high" if priority_score >= 0.75 or int(row.get("orders_percentile") or 0) >= 90 else "medium"
            sections["priority_zones"].append(
                InsightItem(
                    category="priority_zones",
                    severity=severity,
                    title=f"{row['zone']} debe entrar al top de intervencion inmediato.",
                    narrative=(
                        f"La zona opera {orders_text} orders y llega con priority score {priority_score:.2f}. "
                        f"Drivers principales: {row.get('priority_drivers') or 'mezcla de riesgo operativo y oportunidad'}."
                    ),
                    evidence=[
                        f"Orders percentile: p{int(row.get('orders_percentile') or 0)}",
                        f"Anomalias activas: {int(row.get('anomaly_count') or 0)}",
                        f"Deterioros activos: {int(row.get('deterioration_count') or 0)}",
                        f"Oportunidad detectada en: {row.get('underperforming_metrics') or 'n/a'}",
                    ],
                    recommendation=self._priority_action_from_row(row),
                    scope=self._scope_from_row(row),
                    why_it_matters="El ranking prioriza zonas donde el volumen ya es material y convive con senales simultaneas de riesgo o upside.",
                    score=priority_score,
                )
            )

        filtered_anomalies: list[tuple[dict[str, Any], float]] = []
        for row in anomaly_result.table_rows:
            metric_name = row["metric"]
            relative_change = row.get("relative_change")
            severity_score = float(row.get("severity_score") or 0.0)
            orders_value = self._orders_value_for_row(row, orders_lookup, orders_scope_lookup)
            if not self._meets_orders_cutoff(orders_value, material_orders_cutoff):
                continue
            has_relative_change = relative_change is not None and pd.notna(relative_change)
            relative_change_abs = abs(float(relative_change)) if has_relative_change else None
            if metric_name == "Orders":
                if severity_score < 3.0 and (relative_change_abs is None or relative_change_abs < 0.10):
                    continue
            elif severity_score < 3.0 and (relative_change_abs is None or relative_change_abs < 0.20):
                continue
            filtered_anomalies.append((row, float(orders_value)))

        filtered_anomalies.sort(
            key=lambda item: self._business_score(float(item[0]["severity_score"]), item[1]),
            reverse=True,
        )

        for row, orders_value in filtered_anomalies[:max_items_per_category]:
            metric_name = row["metric"]
            relative_change = row.get("relative_change")
            is_high_impact_zone = self._meets_orders_cutoff(orders_value, high_impact_orders_cutoff)
            has_relative_change = relative_change is not None and pd.notna(relative_change)
            severity_label = "severo" if has_relative_change and abs(float(relative_change)) >= 0.25 else "material"
            severity = "high" if metric_name == "Orders" or is_high_impact_zone else "medium"
            why_it_matters = (
                "Un cambio brusco en Orders puede romper capacidad, staffing y niveles de servicio en una operacion real."
                if metric_name == "Orders"
                else "El cambio es lo bastante fuerte en una zona con volumen material como para justificar revision de causa raiz."
            )
            evidence = [f"Cambio absoluto: {row['change']:.4f}"]
            if has_relative_change:
                evidence.append(f"Cambio relativo: {float(relative_change):.2%}")
            if row.get("trigger_rule"):
                evidence.append(f"Regla de deteccion: {row['trigger_rule']}")
            evidence.append(f"Orders actuales en la zona: {self._format_value('Orders', orders_value)}")
            evidence.append(f"Score de severidad: {row['severity_score']:.2f}")
            sections["anomalies"].append(
                InsightItem(
                    category="anomalies",
                    severity=severity,
                    title=f"{row['zone']} requiere revision por un cambio {severity_label} en {metric_name}.",
                    narrative=(
                        f"En la ultima semana, {row['zone']} paso de {self._format_value(metric_name, row['previous_value'])} "
                        f"a {self._format_value(metric_name, row['current_value'])} en {metric_name}."
                    ),
                    evidence=evidence,
                    recommendation=self._issue_recommendation(metric_name, "anomaly"),
                    scope=self._scope_from_row(row),
                    why_it_matters=why_it_matters,
                    score=self._business_score(float(row["severity_score"]), orders_value),
                )
            )

        filtered_deteriorations: list[tuple[dict[str, Any], float, float]] = []
        for row in deterioration_result.table_rows:
            metric_name = row["metric"]
            orders_value = self._orders_value_for_row(row, orders_lookup, orders_scope_lookup)
            relative_deterioration = self._relative_deterioration(metric_name, row.get("start_value"), row.get("end_value"))
            if relative_deterioration is None or relative_deterioration <= 0:
                continue
            is_material_zone = self._meets_orders_cutoff(orders_value, material_orders_cutoff)
            is_high_impact_zone = self._meets_orders_cutoff(orders_value, high_impact_orders_cutoff)
            if metric_name == "Orders":
                qualifies = (is_material_zone and relative_deterioration >= 0.10) or (
                    is_high_impact_zone and relative_deterioration >= 0.05
                )
            else:
                qualifies = is_material_zone and relative_deterioration >= 0.05
            if not qualifies or orders_value is None:
                continue
            filtered_deteriorations.append((row, float(orders_value), float(relative_deterioration)))

        filtered_deteriorations.sort(
            key=lambda item: self._business_score(float(item[0]["deterioration_score"]), item[1]),
            reverse=True,
        )

        for row, orders_value, relative_deterioration in filtered_deteriorations[:max_items_per_category]:
            metric_name = row["metric"]
            is_high_impact_zone = self._meets_orders_cutoff(orders_value, high_impact_orders_cutoff)
            is_material_deterioration = relative_deterioration >= 0.10
            severity = "high" if is_material_deterioration or is_high_impact_zone else "medium"
            evidence = [
                f"Score de deterioro: {row['deterioration_score']:.4f}",
                f"Cambio relativo acumulado: {relative_deterioration:.2%}",
                f"Orders actuales en la zona: {self._format_value('Orders', orders_value)}",
            ]
            sections["deterioration"].append(
                InsightItem(
                    category="deterioration",
                    severity=severity,
                    title=(
                        f"{row['zone']} muestra deterioro material en {metric_name}."
                        if is_material_deterioration
                        else f"{row['zone']} muestra una senal sostenida de deterioro en {metric_name}."
                    ),
                    narrative=(
                        f"La metrica cayo de {self._format_value(metric_name, row['start_value'])} "
                        f"a {self._format_value(metric_name, row['end_value'])} en la racha reciente."
                    ),
                    evidence=evidence,
                    recommendation=self._issue_recommendation(metric_name, "deterioration"),
                    scope=self._scope_from_row(row),
                    why_it_matters=(
                        "La caida acumulada ya es lo bastante grande como para impactar el negocio si no se corrige pronto."
                        if is_material_deterioration
                        else "La racha es relevante porque ocurre en una zona con volumen material, aunque todavia conviene confirmarla antes de escalarla."
                    ),
                    score=self._business_score(float(row["deterioration_score"]), orders_value),
                )
            )

        for row in peer_outlier_result.table_rows[:max_items_per_category]:
            metric_name = str(row["metric"])
            relative_gap = row.get("relative_gap")
            direction_vs_peer = str(row.get("direction_vs_peer") or "")
            peer_level_label = "ciudad" if str(row.get("peer_level_used") or "") == "city" else "pais"
            is_negative_gap = direction_vs_peer == "below_peer_average"
            severity = "high" if abs(float(row.get("severity_score") or 0.0)) >= 6.0 else "medium"
            gap_text = f"{float(relative_gap):+.2%}" if relative_gap is not None and not pd.isna(relative_gap) else "n/a"
            sections["peer_outliers"].append(
                InsightItem(
                    category="peer_outliers",
                    severity=severity,
                    title=(
                        f"{row['zone']} es un outlier por debajo de sus pares en {metric_name}."
                        if is_negative_gap
                        else f"{row['zone']} sobresale frente a sus pares en {metric_name}."
                    ),
                    narrative=(
                        f"La zona marca {self._format_value(metric_name, row['current_value'])} en {metric_name} "
                        f"vs promedio de {self._format_value(metric_name, row['peer_average'])} entre sus pares de "
                        f"{peer_level_label} ({row['peer_group_label']})."
                    ),
                    evidence=[
                        f"Gap relativo vs peers: {gap_text}",
                        f"Desviacion estandar vs peers: {float(row['severity_score']):.2f}",
                        f"Regla de deteccion: {row['trigger_rule']}",
                    ],
                    recommendation=self._issue_recommendation(
                        metric_name,
                        "peer_outlier_negative" if is_negative_gap else "peer_outlier_positive",
                    ),
                    scope=self._scope_from_row(row),
                    why_it_matters=(
                        "La brecha contra peers sugiere un problema estructural local, no solo ruido semanal."
                        if is_negative_gap
                        else "El desempeno excepcional puede contener un playbook replicable para otras zonas comparables."
                    ),
                    score=float(row.get("severity_score") or 0.0),
                )
            )

        if not benchmark_frame.empty:
            benchmark_frame = benchmark_frame.copy()
            benchmark_frame["orders_value"] = benchmark_frame.apply(
                lambda row: self._orders_value_for_row(row, orders_lookup, orders_scope_lookup),
                axis=1,
            )
            benchmark_frame = benchmark_frame[
                benchmark_frame["orders_value"].apply(lambda value: self._meets_orders_cutoff(value, benchmark_orders_cutoff))
            ].copy()
            if not benchmark_frame.empty:
                benchmark_frame["report_score"] = benchmark_frame.apply(
                    lambda row: self._business_score(abs(float(row["performance_gap"])), row["orders_value"]),
                    axis=1,
                )
                benchmark_frame = benchmark_frame.sort_values("report_score", ascending=False)

        for _, row in benchmark_frame.head(max_items_per_category).iterrows():
            metric_name = row["metric"]
            orders_value = float(row["orders_value"])
            is_high_impact_zone = self._meets_orders_cutoff(orders_value, high_impact_orders_cutoff)
            severity = "high" if is_high_impact_zone else "medium"
            evidence = [f"Gap vs peers (desv. estandar): {row['performance_gap']:.2f}"]
            evidence.append(f"Orders actuales en la zona: {self._format_value('Orders', orders_value)}")
            sections["benchmarking"].append(
                InsightItem(
                    category="benchmarking",
                    severity=severity,
                    title=f"{row['zone']} rinde por debajo de sus pares en {metric_name}.",
                    narrative=(
                        f"La zona esta por debajo del promedio de sus pares en {row['country']} / {row['zone_type']}: "
                        f"{self._format_value(metric_name, row['value'])} vs {self._format_value(metric_name, row['peer_average'])}."
                    ),
                    evidence=evidence,
                    recommendation=self._issue_recommendation(metric_name, "benchmark"),
                    scope=self._scope_from_row(row.to_dict()),
                    why_it_matters="La brecha sugiere un problema local de ejecucion, no solo una diferencia normal del pais.",
                    score=self._business_score(abs(float(row["performance_gap"])), orders_value),
                )
            )

        for row in growth_result.table_rows[:max_items_per_category]:
            driver_metrics = self._metric_list_from_driver_text(row.get("candidate_drivers"))
            driver_focus = self._join_readable_list(self._focus_themes_from_metrics(driver_metrics, limit=2))
            growth_orders = float(row.get("current_orders") or 0.0)
            severity = (
                "high"
                if high_impact_orders_cutoff is not None and growth_orders >= high_impact_orders_cutoff
                else "medium"
            )
            recommendation = self._issue_recommendation(driver_metrics[0] if driver_metrics else "Orders", "growth")
            if driver_focus:
                recommendation += f" Documentar palancas en {driver_focus}."
            sections["growth_watchlist"].append(
                InsightItem(
                    category="growth_watchlist",
                    severity=severity,
                    title=f"{row['zone']} acelera Orders con senales de crecimiento accionables.",
                    narrative=(
                        f"Orders crecieron de {self._format_value('Orders', row['prior_orders'])} a "
                        f"{self._format_value('Orders', row['current_orders'])} ({float(row['order_growth_pct']):+.2%}). "
                        f"Drivers candidatos: {row.get('candidate_drivers') or 'no aislados'}."
                    ),
                    evidence=[
                        f"Crecimiento absoluto: {self._format_change_value('Orders', row['order_growth_abs'])}",
                        f"Growth score: {float(row.get('growth_score') or 0.0):.2f}",
                        f"Materialidad: {row.get('materiality_reason') or 'n/a'}",
                    ],
                    recommendation=recommendation,
                    scope=self._scope_from_row(row),
                    why_it_matters="Las zonas que crecen con drivers identificables sirven tanto para proteger capacidad como para replicar palancas en peers.",
                    score=self._business_score(float(row.get("growth_score") or 0.0), row.get("current_orders")),
                )
            )

        for row in correlation_result.table_rows[:max_items_per_category]:
            sections["correlations"].append(
                InsightItem(
                    category="correlations",
                    severity="medium",
                    title=f"{row['metric_left']} y {row['metric_right']} se mueven juntas en el scope analizado.",
                    narrative=f"El par muestra correlacion {row['correlation']:.2f} sobre {row['sample_size']} zonas dentro del scope actual.",
                    evidence=[f"Muestra analizada: {row['sample_size']} zonas"],
                    recommendation="Usar esta relacion para priorizar hipotesis de trabajo, no como prueba causal.",
                    scope={},
                    why_it_matters="Una relacion fuerte ayuda a decidir que drivers revisar primero cuando una metrica clave se deteriora.",
                    score=abs(float(row["correlation"])),
                )
            )

        if not opportunity_frame.empty:
            opportunity_frame = opportunity_frame.copy()
            opportunity_frame["underperforming_metric_count"] = opportunity_frame["underperforming_metrics"].apply(
                lambda value: len([item for item in str(value).split(",") if item.strip()])
            )
            opportunity_frame = opportunity_frame[
                (opportunity_frame["underperforming_metric_count"] >= 2) | (opportunity_frame["opportunity_score"] >= 1.0)
            ].copy()
            if not opportunity_frame.empty:
                opportunity_frame["report_score"] = opportunity_frame.apply(
                    lambda row: self._business_score(float(row["opportunity_score"]), row["orders"]),
                    axis=1,
                )
                opportunity_frame = opportunity_frame.sort_values("report_score", ascending=False)

        for _, row in opportunity_frame.head(max_items_per_category).iterrows():
            severity = (
                "high"
                if high_impact_orders_cutoff is not None and float(row["orders"]) >= high_impact_orders_cutoff
                else "medium"
            )
            opportunity_metrics = self._metric_list_from_csv(row.get("underperforming_metrics"))
            focus_metrics = self._join_readable_list(opportunity_metrics[:2])
            sections["opportunities"].append(
                InsightItem(
                    category="opportunities",
                    severity=severity,
                    title=f"{row['zone']} combina volumen relevante con oportunidad clara de mejora.",
                    narrative=(
                        f"La zona ya opera {self._format_value('Orders', row['orders'])} orders, pero todavia rinde por debajo de la mediana en "
                        f"{row['underperforming_metrics']}."
                    ),
                    evidence=[
                        f"Orders actuales: {self._format_value('Orders', row['orders'])}",
                        f"Score de oportunidad: {row['opportunity_score']:.4f}",
                    ],
                    recommendation=(
                        f"Priorizar un sprint de mejora en {focus_metrics}; la base de volumen ya justifica la intervencion."
                        if focus_metrics
                        else "Priorizar un sprint corto de mejora operativa porque la base de volumen ya justifica la intervencion."
                    ),
                    scope=self._scope_from_row(row.to_dict()),
                    why_it_matters=(
                        f"Con {self._format_value('Orders', row['orders'])} orders, pequenas mejoras de ejecucion ya pueden mover el resultado del negocio."
                    ),
                    score=self._business_score(float(row["opportunity_score"]), row["orders"]),
                )
            )

        for row in consistent_improvement_result.table_rows[:max_items_per_category]:
            detail_map = {detail["metric"]: detail for detail in row.get("metric_change_details", [])}
            orders_detail = detail_map.get("Orders")
            narrative_parts = []
            evidence = []
            for detail in row.get("metric_change_details", []):
                narrative_parts.append(
                    f"{detail['metric']} {detail['start_value_formatted']} -> {detail['end_value_formatted']} ({detail['relative_change_formatted']})"
                )
                evidence.append(f"{detail['metric']}: {detail['change_formatted']} ({detail['relative_change_formatted']})")
            win_themes = self._join_readable_list(
                self._focus_themes_from_metrics([detail["metric"] for detail in row.get("metric_change_details", [])], limit=2)
            )
            recommendation = self._issue_recommendation("Orders", "replicable_win")
            if win_themes:
                recommendation += f" Enfocar la replica en {win_themes}."
            score = sum(
                max(float(detail.get("relative_change") or 0.0), 0.0)
                for detail in row.get("metric_change_details", [])
                if detail.get("relative_change") is not None
            )
            score = self._business_score(score, orders_detail.get("end_value") if orders_detail else None)
            sections["replicable_wins"].append(
                InsightItem(
                    category="replicable_wins",
                    severity=(
                        "high"
                        if orders_detail
                        and high_impact_orders_cutoff is not None
                        and float(orders_detail.get("end_value") or 0.0) >= high_impact_orders_cutoff
                        else "medium"
                    ),
                    title=f"{row['zone']} ya muestra una mejora replicable en las 3 metricas clave.",
                    narrative="; ".join(narrative_parts),
                    evidence=evidence,
                    recommendation=recommendation,
                    scope=self._scope_from_row(row),
                    why_it_matters="La mejora simultanea en volumen, rentabilidad y calidad sugiere un playbook que vale la pena documentar y copiar.",
                    score=score,
                )
            )

        severity_rank = {"high": 3, "medium": 2, "low": 1}
        summary_candidates = [item for section_items in sections.values() for item in section_items]
        summary_candidates.sort(
            key=lambda item: (severity_rank.get(item.severity, 0), item.score or 0.0),
            reverse=True,
        )
        executive_summary: list[str] = []
        seen_summary: set[str] = set()

        def add_summary(text: str) -> None:
            normalized = text.strip().lower()
            if not text or normalized in seen_summary:
                return
            seen_summary.add(normalized)
            executive_summary.append(text)

        priority_rows = priority_result.table_rows[:5]
        if priority_rows:
            top_priority_names = [str(row["zone"]) for row in priority_rows[:3]]
            add_summary(
                f"Intervencion inmediata: {self._join_readable_list(top_priority_names)} encabezan el ranking por combinar volumen material y multiples senales de riesgo."
            )
            top_countries = [str(row.get("country") or "") for row in priority_rows if str(row.get("country") or "").strip()]
            if top_countries:
                lead_country, lead_count = Counter(top_countries).most_common(1)[0]
                if lead_count >= 2:
                    add_summary(
                        f"La concentracion de riesgo se inclina a {lead_country}: {lead_count} de las primeras {len(priority_rows)} zonas prioritarias estan ahi."
                    )

        peer_rows = peer_outlier_result.table_rows
        if peer_rows:
            peer_leader = next((row for row in peer_rows if row.get("direction_vs_peer") == "below_peer_average"), peer_rows[0])
            relative_gap = peer_leader.get("relative_gap")
            if relative_gap is not None and not pd.isna(relative_gap):
                direction = "por debajo" if float(relative_gap) < 0 else "por encima"
                peer_level_label = "ciudad" if str(peer_leader.get("peer_level_used") or "") == "city" else "pais"
                add_summary(
                    f"Outlier estructural: {peer_leader['zone']} esta {abs(float(relative_gap)):.1%} {direction} de sus pares de {peer_level_label} en {peer_leader['metric']}."
                )

        if growth_result.table_rows:
            growth_leader = growth_result.table_rows[0]
            driver_metrics = self._metric_list_from_driver_text(growth_leader.get("candidate_drivers"))
            driver_text = self._join_readable_list(driver_metrics[:2]) or "palancas positivas aun no aisladas"
            add_summary(
                f"Crecimiento a vigilar: {growth_leader['zone']} subio {float(growth_leader['order_growth_pct']):+.2%} en Orders y los drivers candidatos apuntan a {driver_text}."
            )

        if consistent_improvement_result.table_rows:
            consistent_leader = consistent_improvement_result.table_rows[0]
            add_summary(
                f"Playbooks replicables: {len(consistent_improvement_result.table_rows)} zonas mejoran a la vez Orders, Gross Profit UE y Perfect Orders entre L8W_ROLL y L0W_ROLL; lidera {consistent_leader['zone']}."
            )

        if not opportunity_frame.empty:
            top_opportunity = opportunity_frame.iloc[0].to_dict()
            opportunity_metrics = self._metric_list_from_csv(top_opportunity.get("underperforming_metrics"))
            add_summary(
                f"Upside de ejecucion: {top_opportunity['zone']} ya mueve {self._format_value('Orders', top_opportunity['orders'])} orders y aun tiene brechas en {self._join_readable_list(opportunity_metrics[:2]) or 'metricas clave'}."
            )

        for item in summary_candidates:
            if len(executive_summary) >= 6:
                break
            add_summary(item.title)

        if not executive_summary:
            executive_summary = ["No se detectaron hallazgos con materialidad operativa suficiente en el scope seleccionado."]

        priority_actions: list[str] = []
        seen_actions: set[str] = set()

        def add_action(text: str) -> None:
            normalized = text.strip().lower()
            if not text or normalized in seen_actions:
                return
            seen_actions.add(normalized)
            priority_actions.append(text)

        for row in priority_result.table_rows[:4]:
            add_action(self._priority_action_from_row(row))
        if consistent_improvement_result.table_rows:
            win_leader = consistent_improvement_result.table_rows[0]
            win_themes = self._join_readable_list(
                self._focus_themes_from_metrics(
                    [detail["metric"] for detail in win_leader.get("metric_change_details", [])],
                    limit=2,
                )
            )
            add_action(
                f"{win_leader['zone']}: documentar y replicar su playbook en {win_themes or 'metricas clave'} sobre peers con rezago comparable."
            )
        for fallback_action in self._priority_actions(sections, limit=5):
            if len(priority_actions) >= 5:
                break
            add_action(fallback_action)
        if not priority_actions:
            priority_actions = ["Mantener monitoreo semanal; no se detectaron hallazgos que ameriten escalamiento inmediato."]

        coverage_notes = [
            (
                "Las metricas acotadas requieren >=10% de cambio relativo WoW para contar como anomalias; "
                "las metricas de volumen tambien deben superar el umbral robusto de outliers."
            ),
            "El reporte combina shocks de corto plazo, gaps estructurales vs peers, crecimiento con drivers y mejoras replicables para priorizar accion.",
            "El reporte ejecutivo filtra por materialidad operativa: excluye benchmarking de volumen marginal y solo reporta deterioros con caida acumulada relevante.",
        ]
        for result in (
            anomaly_result,
            peer_outlier_result,
            deterioration_result,
            correlation_result,
            priority_result,
            growth_result,
            consistent_improvement_result,
        ):
            coverage_notes.extend(result.coverage.notes)
        coverage_notes.append("Las correlaciones y drivers se presentan como senales de trabajo, no como causalidad probada.")
        coverage_notes = list(dict.fromkeys(coverage_notes))

        report = InsightReport(
            generated_at=datetime.now(timezone.utc).isoformat(),
            scope=resolved_scope,
            executive_summary=executive_summary,
            priority_actions=priority_actions,
            sections=sections,
            coverage_notes=coverage_notes,
        )

        summary = f"Se construyo un reporte ejecutivo con {sum(len(items) for items in sections.values())} hallazgos."
        latest_scope = self._apply_filters(self.fact_weekly[self.fact_weekly["week_offset"] == 0], filters)
        return ToolResult(
            tool_name="build_executive_report",
            summary=summary,
            evidence=executive_summary,
            coverage=CoverageInfo(
                total_candidate_zones=int(self.fact_weekly.loc[self.fact_weekly["week_offset"] == 0, "zone_key"].nunique()),
                matched_zones=int(latest_scope["zone_key"].nunique()),
                missing_metadata_zones=int(latest_scope.loc[lambda frame: ~frame["has_zone_metadata"], "zone_key"].nunique()),
                notes=coverage_notes,
            ),
            table_rows=[
                {"section": section_name, "count": len(items)}
                for section_name, items in sections.items()
            ],
            report=report,
        )
