"""Incident desk: read service health and failed-order traces, name the causes, choose the actions.

The signals below identified every incident of the 28 Nov practice run. A cause is only named when its own signal
is clearly present; if nothing stands out the level is left alone for you.
"""
from __future__ import annotations

import re

CITIES = ("Mumbai", "Delhi", "Bengaluru", "Chennai")
PROVIDERS = {"gateway:upi": ("payflow_upi_success_pct", "PayFlow"), "gateway:card": ("cardnest_card_success_pct", "CardNest"),
             "gateway:wallet": ("walletx_success_pct", "WalletX")}


def diagnose(services: list, traces: list) -> list:
    """Cause ids, strongest evidence first."""
    recent = services[-2:] or [{}]
    errors = [str(t.get("error", "")) for t in traces]
    joined = " | ".join(errors)

    def high(key: str, limit: float) -> bool:
        return any(isinstance(r.get(key), (int, float)) and r[key] > limit for r in recent)

    def low(key: str, limit: float) -> bool:
        return any(isinstance(r.get(key), (int, float)) and r[key] < limit for r in recent)

    found: list = []
    for city in CITIES:
        if high(f"cdn_{city.lower()}_p95_ms", 1000):
            found.append(f"cdn:{city}")
        if high(f"inventory_lag_{city.lower()}_min", 12):
            found.append(f"inventory:{city}")
    coupons = high("coupon_service_retries_per_s", 20) or joined.count("COUPON_VALIDATE") >= 3
    if coupons:
        found.append("coupon_retry")
    for cause, (column, provider) in PROVIDERS.items():
        # a retry storm lowers every provider a little; a provider fault lowers one a lot
        if low(column, 65) or (not coupons and low(column, 82) and provider in joined):
            found.append(cause)
    for system in ("android", "ios", "web"):
        if sum(bool(re.search(rf"CHECKOUT_CRASH.*\({system}\b", e)) for e in errors) >= 2:
            found.append(f"app_bug:{system}")
    if not coupons and high("db_cpu_pct", 85):
        found.append("search_slow" if high("search_p95_ms", 600) else "db_capacity")
    return found


def action_for(cause: str):
    if cause.startswith("cdn:"):
        return "purge_cdn:" + cause[4:]
    if cause.startswith("inventory:"):
        return "restart:inventory"
    if cause.startswith("gateway:"):
        return "failover:" + cause[8:]
    if cause.startswith("app_bug:"):
        return "rollback:" + cause[8:]
    return {"coupon_retry": "flag_off:coupons", "search_slow": "flag_off:search", "db_capacity": "scale_db:2", "campaign": "pause_campaign"}.get(cause)


def play_level(client) -> dict:
    """Solve the current level. {"level", "gained", "quality", "causes", "note"}; gained is None if left alone."""
    state = client.call("task")
    task = state.get("task")
    if not task:
        return {"level": state.get("level"), "gained": None, "note": "no incident task is open"}
    services = (client.call("investigate", {"package": "services"}).get("result") or {}).get("rows") or []
    traces = (client.call("investigate", {"package": "traces"}).get("result") or {}).get("traces") or []
    known = {c.get("id") for c in task.get("causes", [])}
    causes = [c for c in diagnose(services, traces) if c in known]
    if not causes:
        return {"level": state.get("level"), "gained": None, "note": "no clear signal: look at it yourself"}
    offered = {i.get("id") for i in task.get("interventions", [])}
    actions = [a for a in dict.fromkeys(action_for(c) for c in causes) if a in offered][: int(task.get("max_interventions") or 3)]
    result = client.call("submit", {"causes": causes, "interventions": actions})
    return {"level": state.get("level"), "gained": result.get("gained"), "quality": result.get("quality"), "causes": causes, "actions": actions,
            "note": str(result.get("message", ""))}
