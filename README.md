# finops-rightsizing

[![ci](https://github.com/Heinric/finops-rightsizing/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Heinric/finops-rightsizing/actions/workflows/ci.yml) [![security](https://github.com/Heinric/finops-rightsizing/actions/workflows/security.yml/badge.svg?branch=main)](https://github.com/Heinric/finops-rightsizing/actions/workflows/security.yml) [![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Heinric/finops-rightsizing/badge)](https://scorecard.dev/viewer/?uri=github.com/Heinric/finops-rightsizing)

A study project on FinOps with AI. It reads cost and usage exports from AWS, Azure and GCP, finds idle or oversized resources, estimates how much could be saved per month and per year and explains each recommendation to the team that owns the resource. It doesn't change anything in the cloud: every recommendation waits for the owner's approval.

## The problem

Machines created for a test that nobody turned off, instances sized for a peak that never happens, disks attached to nothing. The data to find this already exists (billing exports and utilization metrics), but in practice:

- each provider exports it in a different format;
- the recommendation needs reproducible numbers and a team that owns the resource, otherwise nobody acts on it;
- the LLM helps to explain the change to the engineer, but it shouldn't decide the action or calculate the savings.

## How it works

```
billing export (FOCUS columns) ─┐
utilization metrics (p95) ──────┼─▶ rules (idle, oversized, unattached) ─▶ recommendations ─▶ owner explanation (LLM) ─▶ report
instance catalog (prices) ──────┘            deterministic math                                  numbers checked
                                 └─▶ allocation by team tag + untagged share
```

- **One schema for three clouds** (`loader.py`): costs follow a subset of the [FOCUS](https://focus.finops.org/) specification (FinOps Open Cost and Usage Specification), so AWS, Azure and GCP land in the same records. Exports with many rows per resource (daily or per charge) are summed per resource before the rules run, so savings are never counted twice. Only rows of the analyzed billing period are used: late charges from a previous month in the same file are ignored and counted in the report, instead of inflating the monthly numbers.
- **Deterministic rules** (`analysis.py`), with every threshold in one `Policy`:
  - idle: CPU p95 below 5% and almost no network for at least 14 days → stop, then delete;
  - oversized: CPU p95 below 40% and memory p95 below 50% → one size down, only if the same load would stay under 70% CPU and 80% memory on the smaller size; savings proportional to the price difference;
  - burstable targets (AWS t3, Azure B, GCP e2-medium) only when the projected CPU stays under the size's CPU baseline, because above it the machine spends credits and then throttles; these get lower confidence;
  - unattached volumes → snapshot, then delete;
  - resources tagged `finops:exclude=true` and resources with less than 14 days of metrics are skipped;
  - production resources get lower confidence.
- **Allocation** (`analysis.py`): cost by `team` tag and the share of the spend that has no owner.
- **Explanations with guardrails** (`explain.py`): the LLM only writes 2 or 3 sentences for the owner, with the risk and how to verify. Any number it mentions must exist in the recommendation, or the explanation falls back to a template.
- **Savings and TCO**: monthly savings, annual projection and savings as a share of spend.
- **Data quality** in every report: cost rows outside the period and compute or storage resources with cost but no utilization data. Those resources were not evaluated, and the report says so instead of looking more complete than it is.

The approach follows the FinOps cycle: **inform** (allocation, untagged spend), **optimize** (rightsizing, idle cleanup) and **operate** (owner approval, exclusions, review cadence).

## Run it

```bash
pip install -e ".[dev]"
finops analyze --data data                     # latest period in the folder, Markdown report
finops analyze --data data --period 2026-11    # a specific billing period
finops analyze --data data --json              # JSON for dashboards or tickets
pytest -q
```

To have Claude write the explanations: `pip install -e ".[anthropic]"`, then set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY`.

## Sample output

The data in `data/` is synthetic: 42 virtual machines and 9 volumes across three providers for November 2026. The full report is in [`reports/sample-2026-11.md`](reports/sample-2026-11.md):

- Total spend: **$6,600.15**
- Potential savings: **$2,228.64/month** ($26,743.68/year, 34% of spend)
- Spend without an owner tag: **29%**

## Quality and security pipeline

Every change goes `dev` → `homolog` → `main` through pull requests, and the same checks run on each step (details in [CONTRIBUTING.md](CONTRIBUTING.md)):

- **Code standards:** ruff lint and format, tests with at least 85% coverage.
- **Secrets:** gitleaks on the whole git history, plus GitHub secret scanning with push protection.
- **SAST:** CodeQL (`security-extended`) and Semgrep with rules pinned to a commit; high severity findings fail the build, everything else goes to the Security tab.
- **Dependencies (SCA):** pip-audit, Dependabot alerts and updates, and dependency review on pull requests, which also blocks GPL/AGPL licenses.
- **Supply chain:** every GitHub Action pinned to a commit SHA, read-only workflow tokens by default, OpenSSF Scorecard every week.
- **Before the commit:** the same checks with pre-commit (`pip install pre-commit && pre-commit install`).

How to report a vulnerability: [SECURITY.md](SECURITY.md).

## Decisions

- The LLM only writes the explanation. The action and the savings come from rules that can be audited and tested.
- I used p95 and not the average, because the average hides peaks. With at least 14 days of data, it's less likely to downsize something that needs the capacity once a day.
- Idle machines are stopped first and deleted after a week, so a wrong recommendation is easy to undo.
- Spend without a `team` tag shows up in the report, because without an owner nobody applies the change.

## Roadmap

- Read real exports: AWS CUR 2.0 (FOCUS), Azure Cost Management and GCP billing export in BigQuery.
- Commitment coverage (Savings Plans, reservations, committed use discounts) after rightsizing.
- Open a ticket per owner with the recommendation and its evidence.
- Pair with the companion `platform-lab` repo for the infrastructure side.
