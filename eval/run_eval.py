"""Score a classifier on the held-out tickets in data/test.jsonl.

    python eval/run_eval.py --mode heuristic
    python eval/run_eval.py --mode knn
    python eval/run_eval.py --mode claude             # needs ANTHROPIC_API_KEY
    python eval/run_eval.py --mode claude_rag_tools   # needs ANTHROPIC_API_KEY

Each run saves its numbers in docs/eval-results.json and rebuilds docs/eval-report.md from
everything in that file, so modes can be run one at a time.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent import AgentClassifier  # noqa: E402
from app.classifier import ClaudeClassifier, HeuristicClassifier, KnnClassifier  # noqa: E402
from app.config import Settings  # noqa: E402
from app.embeddings import get_embedder  # noqa: E402
from app.models import Category, Urgency, ZendeskTicketEvent  # noqa: E402
from app.store import TriageStore  # noqa: E402

MODES = ["heuristic", "knn", "claude", "claude_rag_tools"]
RESULTS = ROOT / "docs" / "eval-results.json"
REPORT = ROOT / "docs" / "eval-report.md"
# USD per million tokens for the default model (claude-haiku-4-5). Update if the model changes.
PRICE_IN, PRICE_OUT = 1.00, 5.00
URGENCIES = [u.value for u in Urgency]
CATEGORIES = [c.value for c in Category]


def load(name):
    return [json.loads(line) for line in (ROOT / "data" / name).read_text().splitlines()]


def build(mode, settings):
    store = TriageStore(embedder=get_embedder(settings.embedder) if mode in ("knn", "claude_rag_tools") else None)
    store.index_tickets(load("index.jsonl"))
    store.add_customers(json.loads((ROOT / "data" / "customers.json").read_text()))
    if mode == "heuristic":
        return HeuristicClassifier()
    if mode == "knn":
        return KnnClassifier(store)
    if not settings.anthropic_api_key:
        sys.exit(f"--mode {mode} needs ANTHROPIC_API_KEY")
    single = ClaudeClassifier(settings.anthropic_api_key, settings.anthropic_model)
    if mode == "claude":
        return single
    # escalate=False: the gold labels describe the ticket text, the plan-based bump is a separate rule
    return AgentClassifier(single.client, settings.anthropic_model, store, escalate=False)


async def run(mode):
    settings = Settings()
    classifier = build(mode, settings)
    tickets = load("test.jsonl")
    rows = []
    for i, t in enumerate(tickets):
        event = ZendeskTicketEvent(ticket_id=i + 1, subject=t["subject"], description=t["body"],
                                   requester_email=t["requester_email"])
        start = time.perf_counter()
        c = await classifier.classify(event)
        rows.append({
            "subject": t["subject"],
            "gold_category": t["category"], "gold_urgency": t["urgency"],
            "category": c.category.value, "urgency": c.urgency.value,
            "latency_ms": (time.perf_counter() - start) * 1000,
            "tokens_in": c.input_tokens, "tokens_out": c.output_tokens,
        })
    return summarise(mode, rows, settings)


def summarise(mode, rows, settings):
    n = len(rows)
    latencies = sorted(r["latency_ms"] for r in rows)
    urgent = [r for r in rows if r["gold_urgency"] == "urgent"]
    tokens_in = sum(r["tokens_in"] for r in rows) / n
    tokens_out = sum(r["tokens_out"] for r in rows) / n
    confusion = {g: {p: 0 for p in CATEGORIES} for g in CATEGORIES}
    for r in rows:
        confusion[r["gold_category"]][r["category"]] += 1
    misses = [r for r in rows if r["category"] != r["gold_category"] or r["urgency"] != r["gold_urgency"]]
    # the three variations of a template usually fail together, so show one of each
    examples = list({r["subject"]: r for r in misses}.values())
    return {
        "mode": mode,
        "model": settings.anthropic_model if mode.startswith("claude") else None,
        "embedder": settings.embedder if mode in ("knn", "claude_rag_tools") else None,
        "tickets": n,
        "category_accuracy": sum(r["category"] == r["gold_category"] for r in rows) / n,
        "urgency_accuracy": sum(r["urgency"] == r["gold_urgency"] for r in rows) / n,
        "urgency_within_one": sum(
            abs(URGENCIES.index(r["urgency"]) - URGENCIES.index(r["gold_urgency"])) <= 1 for r in rows) / n,
        "urgent_recall": sum(r["urgency"] == "urgent" for r in urgent) / len(urgent),
        "urgent_tickets": len(urgent),
        "latency_median_ms": statistics.median(latencies),
        "latency_p95_ms": latencies[int(0.95 * (n - 1))],
        "avg_tokens": tokens_in + tokens_out,
        "cost_per_1000": (tokens_in * PRICE_IN + tokens_out * PRICE_OUT) / 1_000_000 * 1000,
        "confusion": confusion,
        "misses": [{k: r[k] for k in ("subject", "gold_category", "category", "gold_urgency", "urgency")}
                   for r in examples[:5]],
        "miss_count": len(misses),
    }


def pct(x):
    return f"{x * 100:.1f}%"


def ms(x):
    return f"{x:.1f} ms" if x < 100 else f"{x:.0f} ms"


def write_report(results):
    lines = [
        "# Evaluation report",
        "",
        f"Held-out set: {next(iter(results.values()))['tickets']} synthetic tickets from `data/test.jsonl`. "
        "None of them, and none of the templates they were generated from, are in the search index.",
        "",
        "Reproduce with `python eval/run_eval.py --mode <mode>`. This file is generated, don't edit it by hand.",
        "",
        "| Mode | Category acc. | Urgency acc. | Urgency within 1 | Urgent recall | Median latency | p95 latency "
        "| Avg tokens | Cost / 1,000 tickets |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for mode in MODES:
        r = results.get(mode)
        if r is None:
            lines.append(f"| {mode} | not run | | | | | | | |")
            continue
        cost = f"${r['cost_per_1000']:.2f}" if r["avg_tokens"] else "$0"
        lines.append(
            f"| {mode} | {pct(r['category_accuracy'])} | {pct(r['urgency_accuracy'])} | "
            f"{pct(r['urgency_within_one'])} | {pct(r['urgent_recall'])} ({r['urgent_tickets']} tickets) | "
            f"{ms(r['latency_median_ms'])} | {ms(r['latency_p95_ms'])} | {r['avg_tokens']:.0f} | {cost} |")
    if any(m not in results for m in MODES):
        lines += ["", "Modes marked \"not run\" need an Anthropic API key. They have not been measured yet."]
    lines += ["", "Latency is measured on a laptop and includes the embedding step for the search modes."]

    for mode in MODES:
        r = results.get(mode)
        if r is None:
            continue
        lines += ["", f"## {mode}", ""]
        if r["model"] or r["embedder"]:
            lines += [", ".join(f"{k}: `{r[k]}`" for k in ("model", "embedder") if r[k]), ""]
        lines += ["Category confusion matrix (rows = correct label, columns = predicted):", "",
                  "| | " + " | ".join(CATEGORIES) + " |", "|---|" + "---|" * len(CATEGORIES)]
        for gold in CATEGORIES:
            lines.append(f"| **{gold}** | " + " | ".join(str(r["confusion"][gold][p]) for p in CATEGORIES) + " |")
        lines += ["", f"{r['miss_count']} of {r['tickets']} tickets had a wrong category or urgency. Five examples:",
                  "", "| Subject | Category (correct → predicted) | Urgency (correct → predicted) |", "|---|---|---|"]
        for m in r["misses"]:
            lines.append(f"| {m['subject']} | {m['gold_category']} → {m['category']} | "
                         f"{m['gold_urgency']} → {m['urgency']} |")
    REPORT.write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=MODES, required=True)
    args = parser.parse_args()

    result = asyncio.run(run(args.mode))
    results = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    results[args.mode] = result
    RESULTS.write_text(json.dumps(results, indent=1) + "\n")
    write_report(results)
    print(f"{args.mode}: category {pct(result['category_accuracy'])}, urgency {pct(result['urgency_accuracy'])}, "
          f"urgent recall {pct(result['urgent_recall'])}. Report: {REPORT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
