"""Compare independent numerical solutions and electrical classifications."""
from grid.electrical_feasibility import assess_electrical
from grid.pandapower_reference import reference_power_flow


def compare_power_flow(case,failed,close,open_,limits):
    a = assess_electrical(case,failed,close,open_,limits)
    b = reference_power_flow(case,failed,close,open_)
    result = {"bfs_converged":a["converged"],"nr_converged":b["converged"],
              "bfs_feasible":a["electrical_feasible"]}
    if not a["converged"] or not b["converged"]:
        return {**result,"status":"both_nonconvergent" if not a["converged"] and not b["converged"] else "convergence_disagreement","passed":False}
    same_buses = a["voltage_pu"].keys()==b["voltage_pu"].keys()
    same_lines = a["branch_mva"].keys()==b["branch_mva"].keys()
    verror = max((abs(a["voltage_pu"][i]-b["voltage_pu"][i]) for i in a["voltage_pu"].keys() & b["voltage_pu"].keys()),default=0)
    serror = max((abs(a["branch_mva"][i]-b["branch_mva"][i]) for i in a["branch_mva"].keys() & b["branch_mva"].keys()),default=0)
    errors = {k+"_error":abs(a[k]-b[k]) for k in ("loss_kw","loss_kvar","slack_kw","slack_kvar")}
    buses = {x["bus_id"]:x for x in case["bus"]}
    branches = {x["branch_id"]:x for x in case["branch"]}
    voltage_ok = all(max(buses[i]["v_min_pu"],limits["v_min_pu"])-1e-8 <= v <= min(buses[i]["v_max_pu"],limits["v_max_pu"])+1e-8 for i,v in b["voltage_pu"].items())
    thermal_ok = True
    for i,s in b["branch_mva"].items():
        branch = branches[i]
        rating = branch.get("rate_mva")
        if rating is None:
            rating = limits["tie_rating_mva"] if branch["status"] in {"open","normally_open_tie"} else limits["normal_rating_mva"]
        thermal_ok &= 100*s/rating <= 100+1e-8
    feasible = voltage_ok and thermal_ok and b["balance_error_kva"]<=limits["balance_tolerance_kva"]
    passed = same_buses and same_lines and verror<1e-5 and serror<1e-4 and max(errors.values())<.1 and feasible==a["electrical_feasible"]
    return {**result,**errors,"nr_feasible":feasible,"same_buses":same_buses,"same_lines":same_lines,
            "max_voltage_error_pu":verror,"max_branch_error_mva":serror,"status":"agreement" if passed else "disagreement","passed":passed}
