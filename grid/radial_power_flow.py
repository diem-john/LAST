"""Balanced constant-PQ radial backward-forward sweep in per unit."""
import math
from grid.multi_action_restoration import evaluate_configuration


def radial_power_flow(case, failed=(), close=(), open_=(), tolerance=1e-9, max_iterations=200):
    if tolerance <= 0 or max_iterations < 1:
        raise ValueError("Invalid convergence settings")
    failed, close, open_ = set(failed), set(close), set(open_)
    topology = evaluate_configuration(case, failed, close, open_)
    if not topology["topology_feasible"]:
        raise ValueError("Power flow requires radial topology")
    base = case["base"]
    sbase = float(base["s_base_mva"])
    zbase = float(base["v_base_kv_ll"]) ** 2 / sbase
    slack = base["slack_bus"]
    vslack = complex(base["slack_voltage_pu"])
    buses = {b["bus_id"]: b for b in case["bus"]}
    energized = set(topology["energized_bus_ids"])
    adj = {i: [] for i in energized}
    for b in case["branch"]:
        i, a, c = b["branch_id"], b["from_bus"], b["to_bus"]
        active = (b["status"] == "closed" and b["in_service"] and i not in failed | open_) or i in close
        if active and a in energized and c in energized:
            if b.get("b_siemens", 0) != 0:
                raise ValueError("Branch shunts are not supported")
            z = complex(b["r_ohm"], b["x_ohm"]) / zbase
            adj[a].append((c, i, z))
            adj[c].append((a, i, z))
    order = [slack]
    parent = {slack: None}
    edges = {}
    for a in order:
        for c, i, z in adj[a]:
            if c not in parent:
                parent[c] = a
                edges[c] = (i, z)
                order.append(c)
    demand = {i: complex(buses[i]["p_kw"], buses[i]["q_kvar"]) / (1000*sbase) for i in order}
    v = {i: vslack for i in order}

    def currents(voltage):
        if any(abs(value) < 1e-8 or not math.isfinite(abs(value)) for value in voltage.values()):
            raise ArithmeticError("Invalid voltage iterate")
        flow = {i: (demand[i]/voltage[i]).conjugate() for i in order}
        for i in reversed(order[1:]):
            flow[parent[i]] += flow[i]
        return flow

    converged = False
    residual = None
    for iteration in range(1, max_iterations+1):
        try:
            flow = currents(v)
        except ArithmeticError:
            break
        new = {slack: vslack}
        for i in order[1:]:
            new[i] = new[parent[i]] - edges[i][1]*flow[i]
        residual = max(abs(new[i]-v[i]) for i in order)
        v = new
        if residual <= tolerance:
            converged = True
            break
    if not converged:
        return {"converged": False, "iterations": iteration, "residual_pu": residual}
    flow = currents(v)
    losses = sum((edges[i][1]*abs(flow[i])**2 for i in order[1:]), 0j)*sbase*1000
    supply = vslack*flow[slack].conjugate()*sbase*1000
    balance = supply - sum(demand.values())*sbase*1000 - losses
    branch_mva = {edges[i][0]: max(abs(v[parent[i]]*flow[i].conjugate()), abs(v[i]*flow[i].conjugate()))*sbase for i in order[1:]}
    return {"converged": True, "iterations": iteration, "residual_pu": residual,
            "voltage_pu": {i: abs(v[i]) for i in order}, "branch_mva": branch_mva,
            "loss_kw": losses.real, "loss_kvar": losses.imag,
            "slack_kw": supply.real, "slack_kvar": supply.imag,
            "balance_error_kva": abs(balance)}
