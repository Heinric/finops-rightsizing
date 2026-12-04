from pathlib import Path

from finops.analysis import Policy, allocate, recommend
from finops.cli import analyze, to_markdown
from finops.explain import explain, numbers_are_grounded
from finops.models import Action, CostRecord, Utilization

DATA = Path(__file__).resolve().parents[1] / "data"
CATALOG = {"aws": [{"type": "t3.large", "vcpu": 2, "memory_gib": 8, "hourly_usd": 0.0832},
                   {"type": "m5.xlarge", "vcpu": 4, "memory_gib": 16, "hourly_usd": 0.192}]}


def cost(rid: str, rtype: str = "m5.xlarge", category: str = "Compute", amount: float = 138.24, **tags) -> CostRecord:
    return CostRecord(billing_period_start="2026-11-01", provider="aws", service_category=category,
                      resource_id=rid, resource_type=rtype, region="us-east-1", billed_cost=amount,
                      effective_cost=amount, tags={"env": "dev", **tags})


def test_idle_vm_is_flagged_for_termination():
    recs = recommend([cost("vm1")], {"vm1": Utilization(resource_id="vm1", cpu_p95=1.0, mem_p95=10,
                                                        network_mbps_avg=0.1, days_observed=30)}, CATALOG)
    assert recs[0].action is Action.terminate_idle
    assert recs[0].monthly_savings == 138.24
    assert recs[0].status == "pending_owner_approval"


def test_underused_vm_is_downsized_one_size_with_proportional_savings():
    recs = recommend([cost("vm2")], {"vm2": Utilization(resource_id="vm2", cpu_p95=20, mem_p95=30,
                                                        network_mbps_avg=5, days_observed=30)}, CATALOG)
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
    recs = recommend([cost("vol", rtype="block-volume", category="Storage", amount=40.0)],
                     {"vol": Utilization(resource_id="vol", days_observed=30, attached=False)}, CATALOG)
    assert recs[0].action is Action.delete_unattached_volume


def test_allocation_reports_untagged_share():
    by_team, untagged = allocate([cost("a", amount=75, team="search"), cost("b", amount=25)])
    assert by_team == {"search": 75.0, "untagged": 25.0}
    assert untagged == 0.25


def test_explanation_only_uses_numbers_from_the_recommendation():
    recs = recommend([cost("vm1")], {"vm1": Utilization(resource_id="vm1", cpu_p95=1.0, mem_p95=10,
                                                        network_mbps_avg=0.1, days_observed=30)}, CATALOG)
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
    recs = recommend(daily, {"vm1": Utilization(resource_id="vm1", cpu_p95=1.0, mem_p95=10,
                                                network_mbps_avg=0.1, days_observed=30)}, CATALOG)
    assert len(recs) == 1
    assert recs[0].monthly_savings == 138.24


def test_downsize_is_skipped_when_the_smaller_size_would_run_too_hot():
    catalog = {"aws": [{"type": "m5.large", "vcpu": 2, "memory_gib": 8, "hourly_usd": 0.096},
                       {"type": "m5.xlarge", "vcpu": 4, "memory_gib": 16, "hourly_usd": 0.192}]}
    usage = {"vm3": Utilization(resource_id="vm3", cpu_p95=39, mem_p95=45, network_mbps_avg=5, days_observed=30)}
    assert recommend([cost("vm3")], usage, catalog) == []  # 78% CPU and 90% memory after halving
