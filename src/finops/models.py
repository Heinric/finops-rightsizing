"""Typed records for cost data (FOCUS-style columns), utilization and recommendations."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class CostRecord(BaseModel):
    """Subset of the FinOps Open Cost and Usage Specification (FOCUS) columns."""

    billing_period_start: str
    provider: str
    service_category: str
    resource_id: str
    resource_type: str
    region: str
    billed_cost: float
    effective_cost: float
    tags: dict[str, str] = Field(default_factory=dict)


class Utilization(BaseModel):
    resource_id: str
    cpu_p95: float | None = None
    mem_p95: float | None = None
    network_mbps_avg: float | None = None
    days_observed: int = 0
    attached: bool | None = None


class Action(str, Enum):
    terminate_idle = "terminate_idle"
    delete_unattached_volume = "delete_unattached_volume"
    downsize = "downsize"


class Recommendation(BaseModel):
    resource_id: str
    provider: str
    action: Action
    current_type: str
    target_type: str | None = None
    monthly_cost: float
    monthly_savings: float
    confidence: float = Field(ge=0, le=1)
    evidence: str
    owner_team: str | None = None
    explanation: str = ""
    status: str = "pending_owner_approval"


class Report(BaseModel):
    period: str
    rows_outside_period: int = 0
    resources_without_usage: list[str] = Field(default_factory=list)
    total_cost: float
    cost_by_team: dict[str, float]
    untagged_share: float
    recommendations: list[Recommendation]
    monthly_savings: float
    annual_savings: float
    savings_share: float
