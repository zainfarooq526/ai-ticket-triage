"""Embed data/index.jsonl and load it (plus the customers) into the database.

    DATABASE_URL=postgresql+psycopg://... python scripts/index_tickets.py
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db import Ticket, make_engine, run_migrations  # noqa: E402
from app.embeddings import get_embedder  # noqa: E402
from app.store import PgTriageStore  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"


def main():
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("Set DATABASE_URL first")
    run_migrations(url)
    engine = make_engine(url)
    store = PgTriageStore(engine, get_embedder(os.environ.get("EMBEDDER", "minilm")))

    with Session(engine) as s:
        already = s.scalar(select(func.count()).select_from(Ticket).where(Ticket.final_category.is_not(None)))
    if already:
        sys.exit(f"{already} labelled tickets already indexed, nothing to do")

    store.add_customers(json.loads((DATA / "customers.json").read_text()))
    tickets = [json.loads(line) for line in (DATA / "index.jsonl").read_text().splitlines()]
    print(f"indexed {store.index_tickets(tickets)} tickets")


if __name__ == "__main__":
    main()
