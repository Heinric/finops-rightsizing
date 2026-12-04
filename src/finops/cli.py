"""Command line: `finops analyze --data data/ [--json]`."""

from __future__ import annotations

import argparse
from pathlib import Path

from .analysis import Policy, build_report, recommend
from .explain import explain
from .loader import load_catalog, load_costs, load_utilization
from .models import Report


def analyze(data_dir: Path, period: str = "2026-11", policy: Policy | None = None) -> Report:
    costs = load_costs(data_dir / f"cost_{period}.csv")
    usage = load_utilization(data_dir / f"utilization_{period}.csv")
    recs = recommend(costs, usage, load_catalog(data_dir / "catalog.json"), policy or Policy())
    for r in recs:
        r.explanation = explain(r)
    return build_report(costs, recs)


def to_markdown(report: Report) -> str:
    lines = [
        f"# Cloud cost report, {report.period}",
        "",
        f"- Total spend: **${report.total_cost:,.2f}**",
        (f"- Potential savings: **${report.monthly_savings:,.2f}/month** "
         f"(${report.annual_savings:,.2f}/year, {report.savings_share:.0%} of spend)"),
        f"- Spend without an owner tag: **{report.untagged_share:.0%}**",
        "",
        "## Spend by team",
        "",
        "| Team | Cost |",
        "|---|---:|",
        *[f"| {t} | ${c:,.2f} |" for t, c in report.cost_by_team.items()],
        "",
        "## Recommendations (all pending owner approval)",
        "",
        "| Resource | Action | Change | Savings/month | Confidence | Owner |",
        "|---|---|---|---:|---:|---|",
        *[f"| {r.resource_id} | {r.action.value} | {r.current_type}"
          f"{' → ' + r.target_type if r.target_type else ''} | ${r.monthly_savings:,.2f} | {r.confidence:.0%} "
          f"| {r.owner_team or 'untagged'} |" for r in report.recommendations],
        "",
        "## Notes for owners",
        "",
        *[f"- **{r.resource_id}:** {r.explanation}" for r in report.recommendations],
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(prog="finops")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="analyze a month of cost and usage data")
    a.add_argument("--data", type=Path, default=Path("data"))
    a.add_argument("--period", default="2026-11")
    a.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    args = p.parse_args()
    report = analyze(args.data, args.period)
    print(report.model_dump_json(indent=2) if args.json else to_markdown(report))


if __name__ == "__main__":
    main()
