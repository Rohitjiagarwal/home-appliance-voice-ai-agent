"""Initialize schema and seed PostgreSQL + MongoDB (or configured backend)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice_agent.config import get_settings
from voice_agent.db import create_stores
from voice_agent.runner import load_json


def main() -> None:
    settings = get_settings()
    seed_data = load_json(settings.seed_data_path)
    relational, documents = create_stores(settings)
    try:
        relational.init_schema()
        relational.seed(seed_data, settings.service_date, reset=True)
        documents.reset()
        print(f"Seeded backend={settings.db_backend!r} for service_date={settings.service_date}")
        print(f"  Technicians : {len(seed_data['technicians'])}")
        print(f"  Customers   : {len(seed_data['customers'])}")
        print(f"  Visits      : {len(seed_data['visits'])}")
        print(f"  Waiting list: {len(seed_data['waiting_list'])}")
    finally:
        relational.close()
        documents.close()


if __name__ == "__main__":
    main()
