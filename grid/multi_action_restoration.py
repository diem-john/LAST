"""Phase 8.3A: topology-only multi-switch restoration reference."""
from itertools import combinations
from time import perf_counter


def evaluate_configuration(case, failed, close=(), open_=()):
    branches = {b["branch_id"]: b for b in case["branch"]}
    buses = {b["bus_id"]: b for b in case["bus"]}
    failed, close, open_ = set(failed), set(close), set(open_)
    if not (failed | close | open_) <= branches.keys():
        raise ValueError("Unknown branch ID")
    normal = {i for i, b in branches.items() if b["status"] == "closed" and b["in_service"]}
    ties = {i for i, b in branches.items() if b["status"] in {"open", "normally_open_tie"}}
    if close & failed or not close <= ties or not open_ <= normal - failed:
        raise ValueError("Invalid switching action or failed branch closure")
    active = (normal - failed - open_) | close
    parent = {i: i for i in buses}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    radial = True
    for i in sorted(active):
        b = branches[i]
        a, c = root(b["from_bus"]), root(b["to_bus"])
        if a == c:
            radial = False
        else:
            parent[a] = c
    slack = case["base"]["slack_bus"]
    energized = sorted(i for i in buses if root(i) == root(slack))
    return {
        "topology_feasible": radial,
        "energized_bus_ids": energized,
        "disconnected_bus_ids": sorted(set(buses) - set(energized)),
        "energized_load_kw": sum(float(buses[i]["p_kw"]) for i in energized),
        "closed_tie_ids": sorted(close),
        "opened_sectionalizing_ids": sorted(open_),
        "switch_count": len(close) + len(open_),
    }


def solve_multi_action_exact(case, failed, max_switches=3, allow_sectionalizing=True):
    """Exact within the stated switch budget; no electrical feasibility claim."""
    if not isinstance(max_switches, int) or not 0 <= max_switches <= 4:
        raise ValueError("Switch budget must be an integer between 0 and 4")
    started = perf_counter()
    failed = set(failed)
    baseline = evaluate_configuration(case, failed)
    actions = []
    for b in case["branch"]:
        i = b["branch_id"]
        if i in failed:
            continue
        if b["status"] in {"open", "normally_open_tie"}:
            actions.append(("close", i))
        elif allow_sectionalizing and b["status"] == "closed" and b["in_service"]:
            actions.append(("open", i))
    best = None
    evaluated = feasible = 0
    for k in range(min(max_switches, len(actions)) + 1):
        for selected in combinations(actions, k):
            result = evaluate_configuration(
                case, failed,
                [i for kind, i in selected if kind == "close"],
                [i for kind, i in selected if kind == "open"],
            )
            evaluated += 1
            if not result["topology_feasible"]:
                continue
            feasible += 1
            key = (result["energized_load_kw"], -k)
            if best is None or key > best[0]:
                best = (key, result)
    if best is None:
        raise ValueError("No radial configuration within switch budget")
    return {**best[1],
            "baseline_load_kw": baseline["energized_load_kw"],
            "restored_load_kw": best[1]["energized_load_kw"] - baseline["energized_load_kw"],
            "evaluated_configurations": evaluated,
            "feasible_configurations": feasible,
            "candidate_action_count": len(actions),
            "runtime_seconds": perf_counter() - started,
            "electrical_power_flow_validated": False}
