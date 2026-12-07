"""Command line: `finops analyze --data data/ [--period YYYY-MM] [--json]`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .analysis import Policy, build_report, for_period, recommend, without_usage
from .explain import explain
from .loader import load_catalog, load_costs, load_utilization
from .models import Report


class AnalysisError(Exception):
    """A problem with the input data, reported to the user without a stack trace."""


def latest_period(data_dir: Path) -> str:
    periods = sorted(p.stem.removeprefix("cost_") for p in data_dir.glob("cost_*.csv"))
    if not periods:
        raise AnalysisError(f"no cost_YYYY-MM.csv file in {data_dir}")
    return periods[-1]


def analyze(data_dir: Path, period: str | None = None, policy: Policy | None = None) -> Report:
    period = period or latest_period(data_dir)
    files = {name: data_dir / f"{name}_{period}.csv" for name in ("cost", "utilization")}
    files["catalog"] = data_dir / "catalog.json"
    missing = [str(f) for f in files.values() if not f.exists()]
    if missing:
        raise AnalysisError("missing input files: " + ", ".join(missing))
    costs, outside = for_period(load_costs(files["cost"]), period)
    if not costs:
        raise AnalysisError(f"{files['cost']} has no rows for the billing period {period}")
    usage = load_utilization(files["utilization"])
    recs = recommend(costs, usage, load_catalog(files["catalog"]), policy or Policy())
    for r in recs:
        r.explanation = explain(r)
    report = build_report(costs, recs)
    report.period = period
    report.rows_outside_period = outside
    report.resources_without_usage = without_usage(costs, usage)
    return report


def to_markdown(report: Report) -> str:
    lines = [
        f"# Cloud cost report, {report.period}",
        "",
        f"- Total spend: **${report.total_cost:,.2f}**",
        (
            f"- Potential savings: **${report.monthly_savings:,.2f}/month** "
            + f"(${report.annual_savings:,.2f}/year, {report.savings_share:.0%} of spend)"
        ),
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
        *[
            f"| {r.resource_id} | {r.action.value} | {r.current_type}"
            + f"{' → ' + r.target_type if r.target_type else ''} | ${r.monthly_savings:,.2f} | {r.confidence:.0%} "
            + f"| {r.owner_team or 'untagged'} |"
            for r in report.recommendations
        ],
        "",
        "## Notes for owners",
        "",
        *[f"- **{r.resource_id}:** {r.explanation}" for r in report.recommendations],
        "",
        "## Data quality",
        "",
        f"- Cost rows outside {report.period} (ignored): {report.rows_outside_period}",
        (
            f"- Resources with cost but no utilization data (not evaluated): {len(report.resources_without_usage)}"
            + (f" ({', '.join(report.resources_without_usage)})" if report.resources_without_usage else "")
        ),
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(prog="finops")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="analyze a month of cost and usage data")
    a.add_argument("--data", type=Path, default=Path("data"))
    a.add_argument("--period", help="billing period YYYY-MM (default: the latest cost file in --data)")
    a.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    args = p.parse_args()
    try:
        report = analyze(args.data, args.period)
    except AnalysisError as exc:
        sys.exit(f"finops: {exc}")
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        sys.stdout.write(to_markdown(report))  # the Markdown already ends with a newline


if __name__ == "__main__":
    main()
