"""Independent balanced Newton-Raphson reference; optional pandapower dependency."""
import math


def reference_power_flow(case, failed=(), close=(), open_=()):
    import pandapower as pp
    from pandapower.powerflow import LoadflowNotConverged
    failed, close, open_ = set(failed), set(close), set(open_)
    base = case["base"]
    net = pp.create_empty_network(sn_mva=base["s_base_mva"])
    buses = {b["bus_id"]: pp.create_bus(net, vn_kv=b["base_kv_ll"]) for b in case["bus"]}
    pp.create_ext_grid(net, buses[base["slack_bus"]], vm_pu=base["slack_voltage_pu"])
    for b in case["bus"]:
        pp.create_load(net,buses[b["bus_id"]],p_mw=b["p_kw"]/1000,q_mvar=b["q_kvar"]/1000)
    lines = {}
    for b in case["branch"]:
        i = b["branch_id"]
        active = i not in failed and (i in close or (b["status"]=="closed" and b["in_service"] and i not in open_))
        if not active:
            continue
        if b.get("b_siemens",0) != 0:
            raise ValueError("Branch shunts unsupported")
        lines[i] = pp.create_line_from_parameters(net,buses[b["from_bus"]],buses[b["to_bus"]],
            length_km=1,r_ohm_per_km=b["r_ohm"],x_ohm_per_km=b["x_ohm"],c_nf_per_km=0,max_i_ka=100)
    try:
        pp.runpp(net,algorithm="nr",init="flat",calculate_voltage_angles=True,
                 check_connectivity=True,tolerance_mva=1e-10,max_iteration=100,numba=False)
    except LoadflowNotConverged:
        return {"converged":False}
    voltage = {i:float(net.res_bus.at[j,"vm_pu"]) for i,j in buses.items()
               if math.isfinite(net.res_bus.at[j,"vm_pu"])}
    branch = {}
    for i,j in lines.items():
        b = net.res_line.loc[j]
        endpoints = net.line.loc[j]
        if not all(math.isfinite(net.res_bus.at[int(endpoints[k]),"vm_pu"]) for k in ("from_bus","to_bus")):
            continue
        branch[i] = max(math.hypot(b.p_from_mw,b.q_from_mvar),math.hypot(b.p_to_mw,b.q_to_mvar))
    loss_kw = float(net.res_line.pl_mw.sum()*1000)
    loss_kvar = float(net.res_line.ql_mvar.sum()*1000)
    slack_kw = float(net.res_ext_grid.p_mw.sum()*1000)
    slack_kvar = float(net.res_ext_grid.q_mvar.sum()*1000)
    demand_p = sum(b["p_kw"] for b in case["bus"] if b["bus_id"] in voltage)
    demand_q = sum(b["q_kvar"] for b in case["bus"] if b["bus_id"] in voltage)
    return dict(converged=True,voltage_pu=voltage,branch_mva=branch,loss_kw=loss_kw,
                loss_kvar=loss_kvar,slack_kw=slack_kw,slack_kvar=slack_kvar,
                balance_error_kva=math.hypot(slack_kw-demand_p-loss_kw,slack_kvar-demand_q-loss_kvar))
