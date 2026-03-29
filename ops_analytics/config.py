from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

INPUT_XLSX_PATH = PROJECT_ROOT / "operations_dataset.xlsx"
INPUT_BRIEF_PATH = PROJECT_ROOT / "operations_analysis_proposal.pdf"

OUTPUT_DIR = PROJECT_ROOT / "output"
RAW_DATA_DIR = OUTPUT_DIR / "data" / "raw"
CURATED_DATA_DIR = OUTPUT_DIR / "data" / "curated"
EVALUATION_DIR = PROJECT_ROOT / "evaluation"
EVALUATION_OUTPUT_DIR = EVALUATION_DIR / "output"
GLOBAL_EVALUATION_MARKDOWN_PATH = EVALUATION_OUTPUT_DIR / "global_evaluation_report.md"
GLOBAL_EVALUATION_JSON_PATH = EVALUATION_OUTPUT_DIR / "global_evaluation_report.json"

RAW_METRICS_CSV_PATH = RAW_DATA_DIR / "raw_input_metrics.csv"
RAW_ORDERS_CSV_PATH = RAW_DATA_DIR / "raw_orders.csv"
RAW_SUMMARY_CSV_PATH = RAW_DATA_DIR / "raw_summary.csv"

FACT_WEEKLY_CSV_PATH = CURATED_DATA_DIR / "fact_weekly.csv"
DIM_ZONES_CSV_PATH = CURATED_DATA_DIR / "dim_zones.csv"

DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")


def ensure_output_dirs() -> None:
    for path in (
        OUTPUT_DIR,
        RAW_DATA_DIR,
        CURATED_DATA_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)


def ensure_evaluation_dirs() -> None:
    for path in (
        EVALUATION_DIR,
        EVALUATION_OUTPUT_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)
