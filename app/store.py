"""Where triage results live. Two implementations with the same methods:

TriageStore    in memory, used by tests and when DATABASE_URL is not set
PgTriageStore  PostgreSQL + pgvector
"""

from __future__ import annotations

from collections import deque

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db import ClassificationRow, Customer, Ticket, ToolCallRow
from app.embeddings import Embedder, ticket_text
from app.models import Classification, ToolCall, TriageRecord, Urgency, ZendeskTicketEvent

EXCERPT_CHARS = 300


def _stats(total: int, alerted: int, by_urgency: dict, by_category: dict, avg_latency: float) -> dict:
    urg = {u.value: 0 for u in Urgency}
    urg.update(by_urgency)
    return {
        "total": total,
        "alerted": alerted,
        "by_urgency": urg,
        "by_category": dict(sorted(by_category.items(), key=lambda kv: -kv[1])),
        "avg_latency_ms": round(avg_latency or 0),
    }


class TriageStore:
    def __init__(self, maxlen: int = 200, embedder: Embedder | None = None):
        self._items: deque[TriageRecord] = deque(maxlen=maxlen)
        self.total = 0
        self.embedder = embedder
        self._history: list[tuple[list[float], dict]] = []
        self._customers: dict[str, dict] = {}

    def add(self, record: TriageRecord) -> None:
        self._items.appendleft(record)
        self.total += 1

    def recent(self, limit: int = 50) -> list[TriageRecord]:
        return list(self._items)[:limit]

    def stats(self) -> dict:
        items = list(self._items)
        by_urgency: dict[str, int] = {}
        by_category: dict[str, int] = {}
        for r in items:
            u, c = r.classification.urgency.value, r.classification.category.value
            by_urgency[u] = by_urgency.get(u, 0) + 1
            by_category[c] = by_category.get(c, 0) + 1
        avg = sum(r.latency_ms for r in items) / len(items) if items else 0
        return _stats(self.total, sum(r.slack_alerted for r in items), by_urgency, by_category, avg)

    def index_tickets(self, tickets: list[dict]) -> int:
        """Load labelled past tickets (dicts with subject, body, category, urgency)."""
        if self.embedder is None or not tickets:
            return 0
        vectors = self.embedder.embed([ticket_text(t["subject"], t["body"]) for t in tickets])
        self._history += list(zip(vectors, tickets, strict=True))
        return len(tickets)

    def search_similar(self, text: str, k: int = 3) -> list[dict]:
        if self.embedder is None or not self._history:
            return []
        q = self.embedder.embed([text])[0]
        # vectors are normalised so the dot product is the cosine similarity
        scored = [(sum(a * b for a, b in zip(q, vec, strict=True)), t) for vec, t in self._history]
        scored.sort(key=lambda pair: -pair[0])
        return [
            {
                "subject": t["subject"],
                "excerpt": t["body"][:EXCERPT_CHARS],
                "final_category": t["category"],
                "final_urgency": t["urgency"],
                "similarity": round(score, 3),
            }
            for score, t in scored[:k]
        ]

    def add_customers(self, customers: list[dict]) -> None:
        for c in customers:
            self._customers[c["email"].lower()] = c

    def lookup_customer(self, email: str | None) -> dict | None:
        return self._customers.get((email or "").lower())


class PgTriageStore:
    def __init__(self, engine, embedder: Embedder | None = None):
        self.engine = engine
        self.embedder = embedder

    def _embed(self, subject: str, body: str):
        if self.embedder is None:
            return None
        return self.embedder.embed([ticket_text(subject, body)])[0]

    def add(self, record: TriageRecord) -> None:
        t, c = record.ticket, record.classification
        with Session(self.engine) as s:
            # Zendesk can deliver the same ticket twice, so reuse the row if we have it
            ticket = s.scalar(select(Ticket).where(Ticket.zendesk_id == t.ticket_id))
            if ticket is None:
                ticket = Ticket(zendesk_id=t.ticket_id)
                s.add(ticket)
            ticket.subject = t.subject
            ticket.body = t.description
            ticket.requester_email = t.requester_email
            ticket.requester_name = t.requester_name
            ticket.embedding = self._embed(t.subject, t.description)
            row = ClassificationRow(
                ticket=ticket,
                mode=c.source,
                category=c.category.value,
                urgency=c.urgency.value,
                sentiment=c.sentiment.value,
                summary=c.summary,
                reasoning=c.reasoning,
                confidence=c.confidence,
                latency_ms=record.latency_ms,
                input_tokens=c.input_tokens,
                output_tokens=c.output_tokens,
                zendesk_updated=record.zendesk_updated,
                slack_alerted=record.slack_alerted,
                errors=record.errors,
                created_at=record.triaged_at,
            )
            row.tool_calls = [
                ToolCallRow(tool_name=tc.tool_name, arguments=tc.arguments, result=tc.result) for tc in c.tool_calls
            ]
            s.add(row)
            s.commit()

    def recent(self, limit: int = 50) -> list[TriageRecord]:
        with Session(self.engine) as s:
            rows = s.scalars(
                select(ClassificationRow)
                .options(selectinload(ClassificationRow.ticket), selectinload(ClassificationRow.tool_calls))
                .order_by(ClassificationRow.created_at.desc(), ClassificationRow.id.desc())
                .limit(limit)
            ).all()
            return [self._to_record(r) for r in rows]

    @staticmethod
    def _to_record(r: ClassificationRow) -> TriageRecord:
        return TriageRecord(
            ticket=ZendeskTicketEvent(
                ticket_id=r.ticket.zendesk_id or r.ticket.id,
                subject=r.ticket.subject,
                description=r.ticket.body,
                requester_name=r.ticket.requester_name,
                requester_email=r.ticket.requester_email,
            ),
            classification=Classification(
                category=r.category,
                urgency=r.urgency,
                sentiment=r.sentiment,
                summary=r.summary,
                reasoning=r.reasoning,
                confidence=r.confidence,
                source=r.mode,
                tool_calls=[
                    ToolCall(tool_name=tc.tool_name, arguments=tc.arguments, result=tc.result) for tc in r.tool_calls
                ],
                input_tokens=r.input_tokens,
                output_tokens=r.output_tokens,
            ),
            zendesk_updated=r.zendesk_updated,
            slack_alerted=r.slack_alerted,
            errors=r.errors or [],
            latency_ms=r.latency_ms,
            triaged_at=r.created_at,
        )

    def stats(self) -> dict:
        C = ClassificationRow
        with Session(self.engine) as s:
            total, alerted, avg = s.execute(
                select(func.count(), func.count().filter(C.slack_alerted), func.avg(C.latency_ms))
            ).one()
            by_urgency = dict(s.execute(select(C.urgency, func.count()).group_by(C.urgency)).all())
            by_category = dict(s.execute(select(C.category, func.count()).group_by(C.category)).all())
        return _stats(total, alerted, by_urgency, by_category, float(avg or 0))

    def index_tickets(self, tickets: list[dict]) -> int:
        if self.embedder is None or not tickets:
            return 0
        vectors = self.embedder.embed([ticket_text(t["subject"], t["body"]) for t in tickets])
        with Session(self.engine) as s:
            for vec, t in zip(vectors, tickets, strict=True):
                s.add(
                    Ticket(
                        subject=t["subject"],
                        body=t["body"],
                        requester_email=t.get("requester_email"),
                        embedding=vec,
                        final_category=t["category"],
                        final_urgency=t["urgency"],
                    )
                )
            s.commit()
        return len(tickets)

    def search_similar(self, text: str, k: int = 3) -> list[dict]:
        if self.embedder is None:
            return []
        q = self.embedder.embed([text])[0]
        distance = Ticket.embedding.cosine_distance(q)
        with Session(self.engine) as s:
            rows = s.execute(
                select(Ticket, distance.label("distance"))
                .where(Ticket.final_category.is_not(None), Ticket.embedding.is_not(None))
                .order_by(distance)
                .limit(k)
            ).all()
        return [
            {
                "subject": t.subject,
                "excerpt": t.body[:EXCERPT_CHARS],
                "final_category": t.final_category,
                "final_urgency": t.final_urgency,
                "similarity": round(1 - d, 3),
            }
            for t, d in rows
        ]

    def add_customers(self, customers: list[dict]) -> None:
        with Session(self.engine) as s:
            existing = set(s.scalars(select(Customer.email)).all())
            for c in customers:
                if c["email"].lower() not in existing:
                    s.add(Customer(**{**c, "email": c["email"].lower()}))
            s.commit()

    def lookup_customer(self, email: str | None) -> dict | None:
        if not email:
            return None
        with Session(self.engine) as s:
            c = s.scalar(select(Customer).where(Customer.email == email.lower()))
            if c is None:
                return None
            return {"email": c.email, "company": c.company, "plan": c.plan, "sla_hours": c.sla_hours,
                    "is_vip": c.is_vip}
