from __future__ import annotations

from pathlib import Path

from ops_analytics import config
from ops_analytics.pipeline import build_project_assets


def _relative_path(path: Path) -> str:
    return str(path.relative_to(config.PROJECT_ROOT)).replace("\\", "/")


def main() -> None:
    build_project_assets()

    print("Assets generated:")
    print(f"- {_relative_path(config.RAW_METRICS_CSV_PATH)}")
    print(f"- {_relative_path(config.RAW_ORDERS_CSV_PATH)}")
    print(f"- {_relative_path(config.RAW_SUMMARY_CSV_PATH)}")
    print(f"- {_relative_path(config.FACT_WEEKLY_CSV_PATH)}")
    print(f"- {_relative_path(config.DIM_ZONES_CSV_PATH)}")


if __name__ == "__main__":
    main()
