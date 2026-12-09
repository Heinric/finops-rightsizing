import shutil
from pathlib import Path

import pytest

from finops.analysis import Policy, allocate, for_period, recommend, without_usage
from finops.cli import AnalysisError, analyze, to_markdown
from finops.explain import explain, numbers_are_grounded
from finops.models import Action, CostRecord, Utilization

DATA = Path(__file__).resolve().parents[1] / "data"
CATALOG = {
    "aws": [
        {"type": "t3.large", "vcpu": 2, "memory_gib": 8, "hourly_usd": 0.0832},
        {"type": "m5.xlarge", "vcpu": 4, "memory_gib": 16, "hourly_usd": 0.192},
    ]
}


def cost(rid: str, rtype: str = "m5.xlarge", category: str = "Compute", amount: float = 138.24, **tags) -> CostRecord:
    return CostRecord(
        billing_period_start="2026-11-01",
        provider="aws",
        service_category=category,
        resource_id=rid,
        resource_type=rtype,
        region="us-east-1",
        billed_cost=amount,
        effective_cost=amount,
        tags={"env": "dev", **tags},
    )


def test_idle_vm_is_flagged_for_termination():
    recs = recommend(
        [cost("vm1")],
        {"vm1": Utilization(resource_id="vm1", cpu_p95=1.0, mem_p95=10, network_mbps_avg=0.1, days_observed=30)},
        CATALOG,
    )
    assert recs[0].action is Action.terminate_idle
    assert recs[0].monthly_savings == 138.24
    assert recs[0].status == "pending_owner_approval"


def test_underused_vm_is_downsized_one_size_with_proportional_savings():
    recs = recommend(
        [cost("vm2")],
        {"vm2": Utilization(resource_id="vm2", cpu_p95=20, mem_p95=30, network_mbps_avg=5, days_observed=30)},
        CATALOG,
    )
    r = recs[0]
    assert (r.action, r.target_type) == (Action.downsize, "t3.large")
    assert r.monthly_savings == round(138.24 - 138.24 * 0.0832 / 0.192, 2)


def test_busy_excluded_or_short_history_resources_are_left_alone():
    costs = [cost("busy"), cost("excluded", **{"finops:exclude": "true"}), cost("new")]
    usage = {
        "busy": Utilization(resource_id="busy", cpu_p95=70, mem_p95=80, network_mbps_avg=50, days_observed=30),
        "excluded": Utilization(resource_id="excluded", cpu_p95=1, mem_p95=5, network_mbps_avg=0, days_observed=30),
        "new": Utilization(resource_id="new", cpu_p95=1, mem_p95=5, network_mbps_avg=0, days_observed=3),
    }
    assert recommend(costs, usage, CATALOG, Policy()) == []


def test_unattached_volume_is_flagged():
    recs = recommend(
        [cost("vol", rtype="block-volume", category="Storage", amount=40.0)],
        {"vol": Utilization(resource_id="vol", days_observed=30, attached=False)},
        CATALOG,
    )
    assert recs[0].action is Action.delete_unattached_volume


def test_allocation_reports_untagged_share():
    by_team, untagged = allocate([cost("a", amount=75, team="search"), cost("b", amount=25)])
    assert by_team == {"search": 75.0, "untagged": 25.0}
    assert untagged == 0.25


def test_explanation_only_uses_numbers_from_the_recommendation():
    recs = recommend(
        [cost("vm1")],
        {"vm1": Utilization(resource_id="vm1", cpu_p95=1.0, mem_p95=10, network_mbps_avg=0.1, days_observed=30)},
        CATALOG,
    )
    r = recs[0]
    assert numbers_are_grounded(explain(r), r)
    assert not numbers_are_grounded("This saves $9999 per month.", r)


def test_end_to_end_on_sample_data():
    report = analyze(DATA)
    assert report.total_cost > 0
    assert report.monthly_savings > 0
    assert report.annual_savings == round(report.monthly_savings * 12, 2)
    assert all(r.status == "pending_owner_approval" for r in report.recommendations)
    md = to_markdown(report)
    assert "Potential savings" in md and "pending owner approval" in md


def test_several_cost_rows_for_one_resource_give_one_recommendation():
    daily = [cost("vm1", amount=4.608) for _ in range(30)]
    recs = recommend(
        daily,
        {"vm1": Utilization(resource_id="vm1", cpu_p95=1.0, mem_p95=10, network_mbps_avg=0.1, days_observed=30)},
        CATALOG,
    )
    assert len(recs) == 1
    assert recs[0].monthly_savings == 138.24


def test_downsize_is_skipped_when_the_smaller_size_would_run_too_hot():
    catalog = {
        "aws": [
            {"type": "m5.large", "vcpu": 2, "memory_gib": 8, "hourly_usd": 0.096},
            {"type": "m5.xlarge", "vcpu": 4, "memory_gib": 16, "hourly_usd": 0.192},
        ]
    }
    usage = {"vm3": Utilization(resource_id="vm3", cpu_p95=39, mem_p95=45, network_mbps_avg=5, days_observed=30)}
    assert recommend([cost("vm3")], usage, catalog) == []  # 78% CPU and 90% memory after halving


def test_rows_from_other_billing_periods_are_not_counted_as_this_month():
    october = cost("vm1").model_copy(update={"billing_period_start": "2026-10-01"})
    kept, ignored = for_period([cost("vm1"), october], "2026-11")
    assert len(kept) == 1 and ignored == 1


def test_export_with_two_months_does_not_double_the_savings(tmp_path):
    shutil.copytree(DATA, tmp_path, dirs_exist_ok=True)
    one_month = analyze(tmp_path, "2026-11")
    lines = (tmp_path / "cost_2026-11.csv").read_text().splitlines()
    late = [line.replace("2026-11-01", "2026-10-01", 1) for line in lines[1:]]  # previous month in the same file
    (tmp_path / "cost_2026-11.csv").write_text("\n".join(lines + late) + "\n")
    report = analyze(tmp_path, "2026-11")
    assert report.monthly_savings == one_month.monthly_savings
    assert report.total_cost == one_month.total_cost
    assert report.rows_outside_period == len(late)


def test_resources_without_usage_are_reported():
    assert without_usage([cost("vm1"), cost("vm2"), cost("db", category="Databases")], {"vm1": None}) == ["vm2"]


def test_latest_period_is_the_default_and_bad_input_is_a_clear_error(tmp_path):
    assert analyze(DATA).period == "2026-11"
    with pytest.raises(AnalysisError, match="no cost_YYYY-MM.csv"):
        analyze(tmp_path)
    with pytest.raises(AnalysisError, match="missing input files"):
        analyze(DATA, "2025-01")


BURSTABLE = {
    "aws": [
        {"type": "t3.large", "vcpu": 2, "memory_gib": 8, "hourly_usd": 0.0832, "baseline_cpu_pct": 30},
        {"type": "m5.large", "vcpu": 2, "memory_gib": 8, "hourly_usd": 0.096},
    ]
}


def test_downsize_to_a_burstable_size_needs_the_load_under_its_baseline():
    quiet = {"vm": Utilization(resource_id="vm", cpu_p95=12, mem_p95=30, network_mbps_avg=5, days_observed=30)}
    rec = recommend([cost("vm", rtype="m5.large", amount=69.12)], quiet, BURSTABLE)[0]
    assert rec.target_type == "t3.large" and "burstable" in rec.evidence and rec.confidence == 0.65

    steady = {"vm": Utilization(resource_id="vm", cpu_p95=35, mem_p95=30, network_mbps_avg=5, days_observed=30)}
    assert recommend([cost("vm", rtype="m5.large", amount=69.12)], steady, BURSTABLE) == []  # 35% > 30% baseline


def test_non_burstable_targets_keep_the_usual_confidence():
    catalog = {"aws": [dict(BURSTABLE["aws"][1], type="m5.medium"), dict(BURSTABLE["aws"][1], type="m5.large")]}
    usage = {"vm": Utilization(resource_id="vm", cpu_p95=12, mem_p95=30, network_mbps_avg=5, days_observed=30)}
    rec = recommend([cost("vm", rtype="m5.large", amount=69.12)], usage, catalog)[0]
    assert rec.confidence == 0.75 and "burstable" not in rec.evidence


def test_every_burstable_size_in_the_catalog_has_a_baseline():
    import json

    catalog = json.loads((DATA / "catalog.json").read_text())
    shared_core = ("e2-micro", "e2-small", "e2-medium")  # e2-standard-* is not burstable
    burstable = [
        e for sizes in catalog.values() for e in sizes if e["type"].startswith(("t3.", "B")) or e["type"] in shared_core
    ]
    assert burstable and all("baseline_cpu_pct" in e for e in burstable)
