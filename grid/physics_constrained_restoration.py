"""Bounded exact search with electrical validation of candidate final states."""
from itertools import combinations
from time import perf_counter
from grid.multi_action_restoration import evaluate_configuration
from grid.electrical_feasibility import assess_electrical


def solve_physics_constrained(case, failed, limits, max_switches=2):
    if not isinstance(max_switches, int) or not 0 <= max_switches <= 4:
        raise ValueError("Switch budget must be 0–4")
    start = perf_counter()
    failed = set(failed)
    baseline = evaluate_configuration(case, failed)
    actions = [(("close" if b["status"] in {"open","normally_open_tie"} else "open"), b["branch_id"])
               for b in case["branch"] if b["branch_id"] not in failed and
               (b["status"] in {"open","normally_open_tie"} or (b["status"] == "closed" and b["in_service"]))]
    best = None
    topological = evaluated = converged = feasible = 0
    topology_max = 0
    for k in range(min(max_switches,len(actions))+1):
        for selected in combinations(actions,k):
            close = [i for kind,i in selected if kind == "close"]
            open_ = [i for kind,i in selected if kind == "open"]
            t = evaluate_configuration(case, failed, close, open_)
            evaluated += 1
            if not t["topology_feasible"]:
                continue
            topological += 1
            topology_max = max(topology_max,t["energized_load_kw"])
            e = assess_electrical(case,failed,close,open_,limits)
            converged += int(e["converged"])
            if not e["electrical_feasible"]:
                continue
            feasible += 1
            key = (t["energized_load_kw"],-k)
            if best is None or key > best[0]:
                best = (key,{**t,**e})
    base = baseline["energized_load_kw"]
    result = {"baseline_load_kw":base,"topological_max_restored_kw":topology_max-base,
              "evaluated_configurations":evaluated,"topological_configurations":topological,
              "converged_configurations":converged,"electrical_feasible_configurations":feasible,
              "runtime_seconds":perf_counter()-start}
    if best is None:
        return {**result,"electrical_feasible":False,"status":"no_feasible_configuration","restored_load_kw":None}
    return {**result,**best[1],"status":"optimal_within_budget",
            "restored_load_kw":best[1]["energized_load_kw"]-base}
