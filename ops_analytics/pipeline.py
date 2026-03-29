from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from . import config
from .semantic import build_semantic_layer
from .xlsx_reader import read_workbook


ZONE_COLUMNS = ["COUNTRY", "CITY", "ZONE"]
METRIC_META_COLUMNS = ["ZONE_TYPE", "ZONE_PRIORITIZATION"]
METRIC_WEEK_COLUMNS = [
    "L8W_ROLL",
    "L7W_ROLL",
    "L6W_ROLL",
    "L5W_ROLL",
    "L4W_ROLL",
    "L3W_ROLL",
    "L2W_ROLL",
    "L1W_ROLL",
    "L0W_ROLL",
]
ORDER_WEEK_COLUMNS = ["L8W", "L7W", "L6W", "L5W", "L4W", "L3W", "L2W", "L1W", "L0W"]
UNIT_INTERVAL_MAX_VALUE = 1.2


@dataclass
class PipelineArtifacts:
    fact_weekly_df: pd.DataFrame
    dim_zones_df: pd.DataFrame


def _normalize_text_columns(df: pd.DataFrame) -> pd.DataFrame:
    output = df.copy()
    for column_name in output.columns:
        if output[column_name].dtype == object:
            output[column_name] = output[column_name].fillna("").astype(str).str.strip()
    return output


def _melt_weeks(
    df: pd.DataFrame,
    week_columns: list[str],
    source_table: str,
) -> pd.DataFrame:
    id_columns = [column for column in df.columns if column not in week_columns]
    melted = df.melt(id_vars=id_columns, value_vars=week_columns, var_name="week_label", value_name="value")
    melted["value"] = pd.to_numeric(melted["value"], errors="coerce")
    melted["week_offset"] = melted["week_label"].str.extract(r"L(\d+)W").astype(int) * -1
    melted["week_order"] = melted["week_offset"] + 8
    melted["source_table"] = source_table
    return melted


def _build_zone_dimension(metrics_df: pd.DataFrame, orders_df: pd.DataFrame) -> pd.DataFrame:
    metric_zones = metrics_df[ZONE_COLUMNS + METRIC_META_COLUMNS].drop_duplicates()
    order_zones = orders_df[ZONE_COLUMNS].drop_duplicates()

    dim_zones = order_zones.merge(metric_zones, on=ZONE_COLUMNS, how="outer", indicator="coverage_source")
    dim_zones["has_orders"] = dim_zones["coverage_source"].isin(["left_only", "both"])
    dim_zones["has_metrics"] = dim_zones["coverage_source"].isin(["right_only", "both"])
    dim_zones["has_zone_metadata"] = (
        dim_zones["ZONE_TYPE"].notna()
        & dim_zones["ZONE_PRIORITIZATION"].notna()
        & dim_zones["ZONE_TYPE"].ne("")
        & dim_zones["ZONE_PRIORITIZATION"].ne("")
    )
    dim_zones["zone_key"] = dim_zones["COUNTRY"] + " | " + dim_zones["CITY"] + " | " + dim_zones["ZONE"]

    dim_zones = dim_zones.rename(
        columns={
            "COUNTRY": "country",
            "CITY": "city",
            "ZONE": "zone",
            "ZONE_TYPE": "zone_type",
            "ZONE_PRIORITIZATION": "zone_prioritization",
        }
    )
    return dim_zones.sort_values(["country", "city", "zone"]).reset_index(drop=True)


def _build_fact_weekly(metrics_df: pd.DataFrame, orders_df: pd.DataFrame, dim_zones_df: pd.DataFrame) -> pd.DataFrame:
    metrics_long = _melt_weeks(metrics_df, METRIC_WEEK_COLUMNS, "RAW_INPUT_METRICS").rename(columns={"METRIC": "metric"})
    orders_long = _melt_weeks(orders_df, ORDER_WEEK_COLUMNS, "RAW_ORDERS").rename(columns={"METRIC": "metric"})

    metrics_long["zone_key"] = metrics_long["COUNTRY"] + " | " + metrics_long["CITY"] + " | " + metrics_long["ZONE"]
    orders_long["zone_key"] = orders_long["COUNTRY"] + " | " + orders_long["CITY"] + " | " + orders_long["ZONE"]

    dim_columns = [
        "zone_key",
        "country",
        "city",
        "zone",
        "zone_type",
        "zone_prioritization",
        "has_zone_metadata",
        "has_orders",
        "has_metrics",
    ]
    metrics_long = metrics_long.merge(dim_zones_df[dim_columns], on="zone_key", how="left")
    orders_long = orders_long.merge(dim_zones_df[dim_columns], on="zone_key", how="left")

    fact_weekly = pd.concat([metrics_long, orders_long], ignore_index=True, sort=False)
    fact_weekly["is_latest"] = fact_weekly["week_offset"].eq(0)
    fact_weekly["country"] = fact_weekly["country"].fillna(fact_weekly["COUNTRY"])
    fact_weekly["city"] = fact_weekly["city"].fillna(fact_weekly["CITY"])
    fact_weekly["zone"] = fact_weekly["zone"].fillna(fact_weekly["ZONE"])
    fact_weekly["zone_type"] = fact_weekly["zone_type"].replace("", pd.NA)
    fact_weekly["zone_prioritization"] = fact_weekly["zone_prioritization"].replace("", pd.NA)
    fact_weekly["has_zone_metadata"] = fact_weekly["has_zone_metadata"].fillna(False)
    fact_weekly["has_orders"] = fact_weekly["has_orders"].fillna(False)
    fact_weekly["has_metrics"] = fact_weekly["has_metrics"].fillna(False)

    fact_weekly = fact_weekly[
        [
            "zone_key",
            "country",
            "city",
            "zone",
            "zone_type",
            "zone_prioritization",
            "metric",
            "week_label",
            "week_offset",
            "week_order",
            "value",
            "source_table",
            "has_zone_metadata",
            "has_orders",
            "has_metrics",
            "is_latest",
        ]
    ].sort_values(["metric", "zone_key", "week_offset"])

    return fact_weekly.reset_index(drop=True)


def _normalize_unit_interval_value(raw_value: float) -> tuple[float, int]:
    normalized_value = float(raw_value)
    scale_adjustment_power = 0
    while abs(normalized_value) > UNIT_INTERVAL_MAX_VALUE:
        normalized_value /= 10.0
        scale_adjustment_power += 1
    return normalized_value, scale_adjustment_power


def _normalize_metric_value_scales(fact_weekly_df: pd.DataFrame) -> pd.DataFrame:
    semantic_layer = build_semantic_layer()
    unit_interval_metrics = {
        metric_name
        for metric_name, definition in semantic_layer.metrics.items()
        if definition.unit_interval
    }
    output = fact_weekly_df.copy()
    output["scale_adjustment_power"] = 0

    mask = output["metric"].isin(unit_interval_metrics) & output["value"].notna()
    if not mask.any():
        return output

    normalized_pairs = output.loc[mask, "value"].map(_normalize_unit_interval_value)
    output.loc[mask, "value"] = normalized_pairs.map(lambda pair: pair[0])
    output.loc[mask, "scale_adjustment_power"] = normalized_pairs.map(lambda pair: pair[1])
    return output


def build_project_assets(xlsx_path: str | Path | None = None) -> PipelineArtifacts:
    config.ensure_output_dirs()
    workbook_path = Path(xlsx_path) if xlsx_path else config.INPUT_XLSX_PATH
    workbook = read_workbook(workbook_path)

    raw_metrics_df = _normalize_text_columns(workbook["RAW_INPUT_METRICS"])
    raw_orders_df = _normalize_text_columns(workbook["RAW_ORDERS"])
    raw_summary_df = _normalize_text_columns(workbook["RAW_SUMMARY"])

    raw_metrics_df.to_csv(config.RAW_METRICS_CSV_PATH, index=False)
    raw_orders_df.to_csv(config.RAW_ORDERS_CSV_PATH, index=False)
    raw_summary_df.to_csv(config.RAW_SUMMARY_CSV_PATH, index=False)

    clean_metrics_df = raw_metrics_df.drop_duplicates().reset_index(drop=True)
    clean_orders_df = raw_orders_df.drop_duplicates().reset_index(drop=True)

    dim_zones_df = _build_zone_dimension(clean_metrics_df, clean_orders_df)
    fact_weekly_df = _normalize_metric_value_scales(_build_fact_weekly(clean_metrics_df, clean_orders_df, dim_zones_df))

    fact_weekly_df.to_csv(config.FACT_WEEKLY_CSV_PATH, index=False)
    dim_zones_df.to_csv(config.DIM_ZONES_CSV_PATH, index=False)

    return PipelineArtifacts(
        fact_weekly_df=fact_weekly_df,
        dim_zones_df=dim_zones_df,
    )


def load_project_assets() -> PipelineArtifacts:
    config.ensure_output_dirs()
    required_paths = (
        config.FACT_WEEKLY_CSV_PATH,
        config.DIM_ZONES_CSV_PATH,
    )
    if any(not path.exists() for path in required_paths):
        return build_project_assets()

    fact_weekly_df = pd.read_csv(config.FACT_WEEKLY_CSV_PATH)
    dim_zones_df = pd.read_csv(config.DIM_ZONES_CSV_PATH)

    return PipelineArtifacts(
        fact_weekly_df=fact_weekly_df,
        dim_zones_df=dim_zones_df,
    )
