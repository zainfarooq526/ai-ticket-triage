# Evaluation report

Held-out set: 105 synthetic tickets from `data/test.jsonl`. None of them, and none of the templates they were generated from, are in the search index.

Reproduce with `python eval/run_eval.py --mode <mode>`. This file is generated, don't edit it by hand.

| Mode | Category acc. | Urgency acc. | Urgency within 1 | Urgent recall | Median latency | p95 latency | Avg tokens | Cost / 1,000 tickets |
|---|---|---|---|---|---|---|---|---|
| heuristic | 57.1% | 54.3% | 88.6% | 20.0% (15 tickets) | 0.2 ms | 0.5 ms | 0 | $0 |
| knn | 56.2% | 64.8% | 79.0% | 80.0% (15 tickets) | 9.2 ms | 15.6 ms | 0 | $0 |
| claude | not run | | | | | | | |
| claude_rag_tools | not run | | | | | | | |

Modes marked "not run" need an Anthropic API key. They have not been measured yet.

Latency is measured on a laptop and includes the embedding step for the search modes.

## heuristic

Category confusion matrix (rows = correct label, columns = predicted):

| | outage | bug | billing | account_access | feature_request | how_to | other |
|---|---|---|---|---|---|---|---|
| **outage** | 3 | 3 | 0 | 0 | 0 | 0 | 9 |
| **bug** | 0 | 9 | 0 | 0 | 0 | 0 | 6 |
| **billing** | 0 | 0 | 15 | 0 | 0 | 0 | 0 |
| **account_access** | 0 | 0 | 0 | 6 | 0 | 0 | 9 |
| **feature_request** | 3 | 0 | 0 | 0 | 9 | 0 | 3 |
| **how_to** | 0 | 3 | 0 | 3 | 0 | 9 | 0 |
| **other** | 0 | 0 | 3 | 0 | 3 | 0 | 9 |

66 of 105 tickets had a wrong category or urgency. Five examples:

| Subject | Category (correct → predicted) | Urgency (correct → predicted) |
|---|---|---|
| Deploys failing across all projects | outage → bug | urgent → high |
| Quick question about availability | outage → other | urgent → normal |
| Service unavailable in eu-west | outage → other | urgent → normal |
| Everything timing out | outage → other | urgent → high |
| Timezone is off by one hour | bug → other | normal → normal |

## knn

embedder: `minilm`

Category confusion matrix (rows = correct label, columns = predicted):

| | outage | bug | billing | account_access | feature_request | how_to | other |
|---|---|---|---|---|---|---|---|
| **outage** | 12 | 0 | 0 | 0 | 0 | 3 | 0 |
| **bug** | 5 | 4 | 0 | 0 | 0 | 6 | 0 |
| **billing** | 0 | 0 | 11 | 3 | 0 | 0 | 1 |
| **account_access** | 3 | 0 | 0 | 9 | 0 | 3 | 0 |
| **feature_request** | 3 | 0 | 0 | 0 | 10 | 2 | 0 |
| **how_to** | 3 | 0 | 3 | 0 | 4 | 5 | 0 |
| **other** | 0 | 0 | 3 | 0 | 4 | 0 | 8 |

52 of 105 tickets had a wrong category or urgency. Five examples:

| Subject | Category (correct → predicted) | Urgency (correct → predicted) |
|---|---|---|
| Deploys failing across all projects | outage → how_to | urgent → normal |
| Timezone is off by one hour | bug → outage | normal → urgent |
| Page crashes when filtering | bug → outage | normal → urgent |
| Notifications sent to wrong channel | bug → how_to | normal → low |
| Import silently drops rows | bug → how_to | high → low |
