"""Explicit benchmark voltage and apparent-power limits."""
from grid.radial_power_flow import radial_power_flow


def assess_electrical(case, failed, close, open_, limits):
    pf = radial_power_flow(case, failed, close, open_)
    if not pf["converged"]:
        return {**pf, "electrical_feasible": False}
    buses = {b["bus_id"]: b for b in case["bus"]}
    branches = {b["branch_id"]: b for b in case["branch"]}
    voltage = pf["voltage_pu"]
    violations = [i for i,v in voltage.items() if v < max(buses[i]["v_min_pu"], limits["v_min_pu"])-1e-8 or v > min(buses[i]["v_max_pu"], limits["v_max_pu"])+1e-8]
    loading = {}
    for i, mva in pf["branch_mva"].items():
        b = branches[i]
        rating = b.get("rate_mva")
        if rating is None:
            rating = limits["tie_rating_mva"] if b["status"] in {"open","normally_open_tie"} else limits["normal_rating_mva"]
        if rating <= 0:
            raise ValueError("Branch rating must be positive")
        loading[i] = 100*mva/rating
    thermal = [i for i,v in loading.items() if v > 100+1e-8]
    return {**pf, "electrical_feasible": not violations and not thermal and pf["balance_error_kva"] <= limits["balance_tolerance_kva"],
            "voltage_violation_ids": violations, "thermal_violation_ids": thermal,
            "min_voltage_pu": min(voltage.values()), "max_voltage_pu": max(voltage.values()),
            "max_branch_loading_pct": max(loading.values(), default=0)}
