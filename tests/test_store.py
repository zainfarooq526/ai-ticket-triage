import os

import pytest

from app.embeddings import HashEmbedder
from app.models import ToolCall, TriageRecord
from app.store import PgTriageStore, TriageStore

from .conftest import make_classification

PAST = [
    {"subject": "Charged twice this month", "body": "My card was charged twice, please refund the duplicate.",
     "category": "billing", "urgency": "high"},
    {"subject": "Refund for double payment", "body": "I was charged two times for one invoice. Refund please.",
     "category": "billing", "urgency": "high"},
    {"subject": "Invoice charged twice on card", "body": "Duplicate charge on my credit card for the invoice.",
     "category": "billing", "urgency": "normal"},
    {"subject": "Production is down", "body": "Every request times out for all users.",
     "category": "outage", "urgency": "urgent"},
    {"subject": "How do I add a teammate?", "body": "Where is the invite option?",
     "category": "how_to", "urgency": "low"},
    {"subject": "Locked out", "body": "Too many password attempts and no unlock email.",
     "category": "account_access", "urgency": "high"},
]
CUSTOMER = {"email": "ana@bigco.example", "company": "BigCo", "plan": "enterprise", "sla_hours": 4, "is_vip": False}


def memory_store():
    return TriageStore(embedder=HashEmbedder())


def pg_store():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    from sqlalchemy import text

    from app.db import make_engine, run_migrations

    run_migrations(url)
    engine = make_engine(url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE tool_calls, classifications, tickets, customers RESTART IDENTITY CASCADE"))
    return PgTriageStore(engine, HashEmbedder())


@pytest.fixture(params=[memory_store, pg_store], ids=["memory", "postgres"])
def store(request):
    return request.param()


def test_add_and_recent(store, ticket):
    c = make_classification()
    c.tool_calls = [ToolCall(tool_name="lookup_customer", arguments={"email": "a@b.c"}, result="not_found")]
    store.add(TriageRecord(ticket=ticket, classification=c, slack_alerted=True, latency_ms=40))

    (record,) = store.recent()
    assert record.ticket.ticket_id == 123
    assert record.classification.urgency.value == "urgent"
    assert record.classification.tool_calls[0].tool_name == "lookup_customer"
    assert record.slack_alerted


def test_stats(store, ticket):
    for i in range(3):
        t = ticket.model_copy(update={"ticket_id": 200 + i})
        store.add(TriageRecord(ticket=t, classification=make_classification(), latency_ms=30, slack_alerted=i == 0))
    stats = store.stats()
    assert stats["total"] == 3
    assert stats["alerted"] == 1
    assert stats["by_urgency"]["urgent"] == 3
    assert stats["by_urgency"]["low"] == 0
    assert stats["by_category"] == {"outage": 3}
    assert stats["avg_latency_ms"] == 30


def test_double_charge_finds_billing_tickets(store):
    store.index_tickets(PAST)
    hits = store.search_similar("I was charged twice for my subscription and want a refund", k=3)
    assert len(hits) == 3
    assert [h["final_category"] for h in hits] == ["billing"] * 3
    assert hits[0]["similarity"] >= hits[-1]["similarity"]
    assert len(hits[0]["excerpt"]) <= 300


def test_new_tickets_are_not_search_results_until_labelled(store, ticket):
    store.add(TriageRecord(ticket=ticket, classification=make_classification()))
    assert store.search_similar("checkout is down") == []


def test_lookup_customer(store):
    store.add_customers([CUSTOMER])
    assert store.lookup_customer("ANA@bigco.example")["plan"] == "enterprise"
    assert store.lookup_customer("nobody@x.example") is None
    assert store.lookup_customer(None) is None


def test_postgres_keeps_one_ticket_row_per_zendesk_id(ticket):
    store = pg_store()
    for _ in range(2):
        store.add(TriageRecord(ticket=ticket, classification=make_classification()))
    from sqlalchemy import text

    with store.engine.connect() as conn:
        assert conn.execute(text("select count(*) from tickets")).scalar() == 1
        assert conn.execute(text("select count(*) from classifications")).scalar() == 2
