"""Rightsizing rules, cost allocation and the savings/TCO math.

The rules are deterministic on purpose: the numbers in a recommendation must be
reproducible and auditable. The LLM (see `explain.py`) only writes the
explanation for the resource owner; it never decides the action or the savings.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .models import Action, CostRecord, Recommendation, Report, Utilization


@dataclass(frozen=True)
class Policy:
    min_days: int = 14  # need at least two weeks of metrics
    idle_cpu_p95: float = 5.0  # % CPU p95 below this, with almost no network, is idle
    idle_network_mbps: float = 0.5
    downsize_cpu_p95: float = 40.0  # below this on CPU and memory, one size down still has headroom
    downsize_mem_p95: float = 50.0
    max_projected_cpu_p95: float = 70.0  # after the resize, the same load must still fit with headroom
    max_projected_mem_p95: float = 80.0
    exclude_tag: str = "finops:exclude"


def for_period(costs: list[CostRecord], period: str) -> tuple[list[CostRecord], int]:
    """Keep only the rows of one billing period (YYYY-MM). Real exports often carry late charges
    or a previous month; summing them as if they were one month would inflate the monthly savings."""
    kept = [c for c in costs if c.billing_period_start.startswith(period)]
    return kept, len(costs) - len(kept)


def without_usage(costs: list[CostRecord], usage: dict[str, Utilization]) -> list[str]:
    """Compute and storage resources that have cost but no utilization data: they cannot be
    evaluated, and a report that silently skips them looks more complete than it is."""
    return sorted(
        {c.resource_id for c in costs if c.service_category in ("Compute", "Storage") and c.resource_id not in usage}
    )


def by_resource(costs: list[CostRecord]) -> list[CostRecord]:
    """FOCUS exports have many rows per resource (per day, per charge). Sum them first,
    otherwise one resource yields several recommendations and the savings are counted twice."""
    merged: dict[str, CostRecord] = {}
    for c in costs:
        m = merged.get(c.resource_id)
        if m is None:
            merged[c.resource_id] = c.model_copy(update={"tags": dict(c.tags)})
            continue
        m.billed_cost = round(m.billed_cost + c.billed_cost, 6)
        m.effective_cost = round(m.effective_cost + c.effective_cost, 6)
        m.tags.update(c.tags)
        m.billing_period_start = min(m.billing_period_start, c.billing_period_start)
    return list(merged.values())


def _smaller(catalog: list[dict], current: str) -> dict | None:
    """One size down (the catalog per provider is ordered from smallest to largest)."""
    names = [c["type"] for c in catalog]
    if current not in names or names.index(current) == 0:
        return None
    return catalog[names.index(current) - 1]


def recommend(
    costs: list[CostRecord], usage: dict[str, Utilization], catalog: dict[str, list[dict]], policy: Policy | None = None
) -> list[Recommendation]:
    policy = policy or Policy()
    recs: list[Recommendation] = []
    for c in by_resource(costs):
        if c.tags.get(policy.exclude_tag) == "true":
            continue
        u = usage.get(c.resource_id)
        if u is None or u.days_observed < policy.min_days:
            continue
        owner = c.tags.get("team")

        if c.service_category == "Storage" and u.attached is False:
            recs.append(
                Recommendation(
                    resource_id=c.resource_id,
                    provider=c.provider,
                    action=Action.delete_unattached_volume,
                    current_type=c.resource_type,
                    monthly_cost=c.effective_cost,
                    monthly_savings=c.effective_cost,
                    confidence=0.9,
                    evidence=f"unattached for {u.days_observed} days",
                    owner_team=owner,
                )
            )
            continue
        if c.service_category != "Compute" or u.cpu_p95 is None:
            continue

        if u.cpu_p95 < policy.idle_cpu_p95 and (u.network_mbps_avg or 0) < policy.idle_network_mbps:
            recs.append(
                Recommendation(
                    resource_id=c.resource_id,
                    provider=c.provider,
                    action=Action.terminate_idle,
                    current_type=c.resource_type,
                    monthly_cost=c.effective_cost,
                    monthly_savings=c.effective_cost,
                    confidence=0.85 if c.tags.get("env") != "prod" else 0.6,
                    evidence=f"CPU p95 {u.cpu_p95}%, network {u.network_mbps_avg} Mbps over {u.days_observed} days",
                    owner_team=owner,
                )
            )
        elif u.cpu_p95 < policy.downsize_cpu_p95 and (u.mem_p95 or 100) < policy.downsize_mem_p95:
            target = _smaller(catalog.get(c.provider, []), c.resource_type)
            if target is None:
                continue
            current = next(x for x in catalog[c.provider] if x["type"] == c.resource_type)
            cpu_after = u.cpu_p95 * current["vcpu"] / target["vcpu"]
            mem_after = (u.mem_p95 or 0) * current["memory_gib"] / target["memory_gib"]
            if cpu_after > policy.max_projected_cpu_p95 or mem_after > policy.max_projected_mem_p95:
                continue  # one size down would run too hot; leave it for a person to review
            # Burstable sizes (AWS t3, Azure B, GCP e2-medium) only sustain a share of their CPU; above
            # that baseline they spend credits and then throttle, so the saving would become a slow service.
            baseline = target.get("baseline_cpu_pct")
            if baseline is not None and cpu_after > baseline:
                continue
            evidence = (
                f"CPU p95 {u.cpu_p95}%, memory p95 {u.mem_p95}% over {u.days_observed} days; "
                f"about {cpu_after:.0f}% CPU and {mem_after:.0f}% memory after the resize"
            )
            if baseline is not None:
                evidence += f"; {target['type']} is burstable with a {baseline}% CPU baseline"
            new_cost = round(c.effective_cost * target["hourly_usd"] / current["hourly_usd"], 2)
            recs.append(
                Recommendation(
                    resource_id=c.resource_id,
                    provider=c.provider,
                    action=Action.downsize,
                    current_type=c.resource_type,
                    target_type=target["type"],
                    monthly_cost=c.effective_cost,
                    monthly_savings=round(c.effective_cost - new_cost, 2),
                    confidence=0.65 if baseline is not None else 0.75,
                    evidence=evidence,
                    owner_team=owner,
                )
            )
    return sorted(recs, key=lambda r: r.monthly_savings, reverse=True)


def allocate(costs: list[CostRecord]) -> tuple[dict[str, float], float]:
    """Cost by `team` tag, and the share of spend with no owner (a FinOps KPI)."""
    by_team: dict[str, float] = defaultdict(float)
    for c in costs:
        by_team[c.tags.get("team", "untagged")] += c.effective_cost
    total = sum(by_team.values()) or 1
    return {k: round(v, 2) for k, v in sorted(by_team.items())}, round(by_team.get("untagged", 0) / total, 3)


def build_report(costs: list[CostRecord], recs: list[Recommendation]) -> Report:
    total = round(sum(c.effective_cost for c in costs), 2)
    by_team, untagged = allocate(costs)
    monthly = round(sum(r.monthly_savings for r in recs), 2)
    return Report(
        period=costs[0].billing_period_start if costs else "",
        total_cost=total,
        cost_by_team=by_team,
        untagged_share=untagged,
        recommendations=recs,
        monthly_savings=monthly,
        annual_savings=round(monthly * 12, 2),
        savings_share=round(monthly / total, 3) if total else 0,
    )
