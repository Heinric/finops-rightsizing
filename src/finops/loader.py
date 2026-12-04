"""Loads FOCUS-style cost exports, utilization metrics and the instance catalog."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .models import CostRecord, Utilization


def _float(value: str) -> float | None:
    return float(value) if value not in ("", None) else None


def load_costs(path: Path) -> list[CostRecord]:
    with path.open() as f:
        return [
            CostRecord(
                billing_period_start=row["BillingPeriodStart"],
                provider=row["ProviderName"].lower().replace("microsoft", "azure"),
                service_category=row["ServiceCategory"],
                resource_id=row["ResourceId"],
                resource_type=row["ResourceType"],
                region=row["RegionId"],
                billed_cost=float(row["BilledCost"]),
                effective_cost=float(row["EffectiveCost"]),
                tags=json.loads(row["Tags"] or "{}"),
            )
            for row in csv.DictReader(f)
        ]


def load_utilization(path: Path) -> dict[str, Utilization]:
    with path.open() as f:
        out = {}
        for row in csv.DictReader(f):
            attached = row.get("Attached") or None
            out[row["ResourceId"]] = Utilization(
                resource_id=row["ResourceId"],
                cpu_p95=_float(row["CpuP95"]),
                mem_p95=_float(row["MemP95"]),
                network_mbps_avg=_float(row["NetworkMbpsAvg"]),
                days_observed=int(row["DaysObserved"] or 0),
                attached=None if attached is None else attached == "true",
            )
        return out


def load_catalog(path: Path) -> dict[str, list[dict]]:
    return json.loads(path.read_text())
