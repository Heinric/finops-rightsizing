# finops-rightsizing

Finds idle and oversized cloud resources across AWS, Azure and GCP from cost and usage exports, estimates the monthly and annual savings, and explains each recommendation to the team that owns the resource. Nothing is changed automatically: every recommendation waits for the owner's approval.

## The problem

Cloud bills grow quietly. Machines created for a test keep running, instances are sized for a peak that never comes, and volumes stay attached to nothing. The data to find them exists (billing exports and utilization metrics), but:

- each provider exports it in a different shape;
- a recommendation is only useful if its numbers are reproducible and someone owns the resource;
- an LLM is great at explaining a change to an engineer, and bad at deciding it or doing the math.

## How it works

```
billing export (FOCUS columns) ─┐
utilization metrics (p95) ──────┼─▶ rules (idle, oversized, unattached) ─▶ recommendations ─▶ owner explanation (LLM) ─▶ report
instance catalog (prices) ──────┘            deterministic math                                  numbers checked
                                 └─▶ allocation by team tag + untagged share
```

- **One schema for three clouds** (`loader.py`): costs follow a subset of the [FOCUS](https://focus.finops.org/) specification (FinOps Open Cost and Usage Specification), so AWS, Azure and GCP land in the same records.
- **Deterministic rules** (`analysis.py`), with every threshold in one `Policy`:
  - idle: CPU p95 below 5% and almost no network for at least 14 days → stop, then delete;
  - oversized: CPU p95 below 40% and memory p95 below 50% → one size down, savings proportional to the price difference;
  - unattached volumes → snapshot, then delete;
  - resources tagged `finops:exclude=true` and resources with less than 14 days of metrics are skipped;
  - production resources get lower confidence.
- **Allocation** (`analysis.py`): cost by `team` tag and the share of spend with no owner, a core FinOps KPI.
- **Explanations with guardrails** (`explain.py`): the LLM only writes 2 or 3 sentences for the owner, with the risk and how to verify. Any number it mentions must exist in the recommendation, or the explanation falls back to a template.
- **Savings and TCO**: monthly savings, annual projection and savings as a share of spend.

The approach follows the FinOps cycle: **inform** (allocation, untagged spend), **optimize** (rightsizing, idle cleanup) and **operate** (owner approval, exclusions, review cadence).

## Run it

```bash
pip install -e ".[dev]"
finops analyze --data data            # Markdown report
finops analyze --data data --json     # JSON for dashboards or tickets
pytest -q
```

To have Claude write the explanations: `pip install -e ".[anthropic]"`, then set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY`.

## Sample output

The data in `data/` is synthetic: 42 virtual machines and 9 volumes across three providers for November 2026. The full report is in [`reports/sample-2026-11.md`](reports/sample-2026-11.md):

- Total spend: **$6,600.15**
- Potential savings: **$2,505.12/month** ($30,061.44/year, 38% of spend)
- Spend without an owner tag: **29%**

## Design notes

- **The LLM explains, it does not decide.** Actions and savings come from rules that can be audited and tested; the model adds the human context that makes owners act.
- **p95, not averages.** Averages hide peaks; p95 over 14+ days avoids downsizing something that needs its headroom once a day.
- **Stop before delete.** Idle machines are stopped first and deleted after a week, which makes mistakes cheap to undo.
- **Ownership is part of the result.** Untagged spend is reported, because a saving without an owner rarely happens.

## Roadmap

- Read real exports: AWS CUR 2.0 (FOCUS), Azure Cost Management and GCP billing export in BigQuery.
- Commitment coverage (Savings Plans, reservations, committed use discounts) after rightsizing.
- Open a ticket per owner with the recommendation and its evidence.
- Pair with the companion `platform-lab` repo for the infrastructure side.
