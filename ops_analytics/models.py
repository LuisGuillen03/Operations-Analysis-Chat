from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ValueType(str, Enum):
    BOUNDED_RATE = "bounded_rate"
    RATIO_COST = "ratio_cost"
    UNBOUNDED_NUMERIC = "unbounded_numeric"
    VOLUME = "volume"


class Directionality(str, Enum):
    HIGHER_IS_BETTER = "higher_is_better"
    LOWER_IS_BETTER = "lower_is_better"
    NEUTRAL = "neutral"


class ChartKind(str, Enum):
    BAR = "bar"
    LINE = "line"
    SCATTER = "scatter"
    TABLE = "table"
    NONE = "none"


class MetricDefinition(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    description: str
    value_type: ValueType
    preferred_aggregation: str
    direction: Directionality
    default_chart: ChartKind
    unit_interval: bool = False


class InsightThresholds(BaseModel):
    anomaly_relative_change: float = 0.10
    bounded_abs_floor: float = 0.05
    robust_zscore_cutoff: float = 2.50
    deterioration_streak: int = 3
    peer_min_size: int = 5
    correlation_min_samples: int = 50
    correlation_min_strength: float = 0.45
    opportunity_min_order_growth: float = 0.10


class FilterSpec(BaseModel):
    countries: list[str] = Field(default_factory=list)
    cities: list[str] = Field(default_factory=list)
    zones: list[str] = Field(default_factory=list)
    zone_types: list[str] = Field(default_factory=list)
    zone_prioritizations: list[str] = Field(default_factory=list)

    def is_empty(self) -> bool:
        return not any(
            (
                self.countries,
                self.cities,
                self.zones,
                self.zone_types,
                self.zone_prioritizations,
            )
        )


class ToolCall(BaseModel):
    tool_name: str
    params: dict[str, Any] = Field(default_factory=dict)


class ToolSpec(BaseModel):
    name: str
    description: str
    allowed_params: dict[str, str] = Field(default_factory=dict)
    output_schema: str


class AgentPlan(BaseModel):
    intent: str
    tool_calls: list[ToolCall] = Field(default_factory=list)
    clarification_needed: bool = False
    clarification_message: str | None = None
    response_language: str = "es"

    @model_validator(mode="after")
    def validate_plan(self) -> "AgentPlan":
        if len(self.tool_calls) > 4:
            raise ValueError("Agent plans support at most 4 tool calls.")
        if self.clarification_needed and not self.clarification_message:
            raise ValueError("Clarification message is required when clarification is needed.")
        return self


class CoverageInfo(BaseModel):
    total_candidate_zones: int
    matched_zones: int
    missing_metadata_zones: int = 0
    notes: list[str] = Field(default_factory=list)

    @property
    def coverage_ratio(self) -> float:
        if self.total_candidate_zones <= 0:
            return 0.0
        return self.matched_zones / self.total_candidate_zones


class InsightItem(BaseModel):
    category: str
    severity: str
    title: str
    narrative: str
    evidence: list[str] = Field(default_factory=list)
    recommendation: str
    scope: dict[str, Any] = Field(default_factory=dict)
    why_it_matters: str | None = None
    score: float | None = None


class InsightReport(BaseModel):
    generated_at: str
    scope: dict[str, Any] = Field(default_factory=dict)
    executive_summary: list[str] = Field(default_factory=list)
    priority_actions: list[str] = Field(default_factory=list)
    sections: dict[str, list[InsightItem]] = Field(default_factory=dict)
    coverage_notes: list[str] = Field(default_factory=list)


class ChartSpec(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    kind: ChartKind = ChartKind.NONE
    title: str | None = None
    x: str | None = None
    y: str | None = None
    color: str | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list)


class ToolResult(BaseModel):
    tool_name: str
    summary: str
    evidence: list[str] = Field(default_factory=list)
    coverage: CoverageInfo
    table_rows: list[dict[str, Any]] = Field(default_factory=list)
    chart: ChartSpec | None = None
    report: InsightReport | None = None


class AgentResponse(BaseModel):
    answer: str
    plan: AgentPlan
    tool_results: list[ToolResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    follow_up_questions: list[str] = Field(default_factory=list)
