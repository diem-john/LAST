"""Cross-validate selected configurations and reproducibly sampled rejected candidates."""
import argparse
import json
from pathlib import Path
from itertools import combinations
import random
import pandas as pd
from grid.power_flow_validation import compare_power_flow
from grid.electrical_feasibility import assess_electrical
from grid.multi_action_restoration import evaluate_configuration

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case",type=Path,default=ROOT/"data/electrical/ieee33bw_reference.json")
    p.add_argument("--reports",type=Path,default=ROOT/"reports/ibtracs")
    p.add_argument("--output-dir",type=Path,required=True)
    p.add_argument("--rejected",type=int,default=30)
    p.add_argument("--nonconvergent",type=int,default=10)
    p.add_argument("--sample-attempts",type=int,default=10000)
    p.add_argument("--seed",type=int,default=42)
    args=p.parse_args()
    case=json.loads(args.case.read_text())
    profiles=json.loads((ROOT/"config/electrical_constraints.json").read_text())
    rows=[]
    def check(label,profile,k,failed,close,opened,limits):
        result=compare_power_flow(case,failed,close,opened,limits)
        rows.append(dict(label=label,profile=profile,switch_budget=k,failed=json.dumps(failed),
                         close=json.dumps(close),opened=json.dumps(opened),**result))
        print(len(rows),label,profile,k,result["status"],flush=True)
    check("normal","reference",0,[],[],[],profiles["reference"])
    states=[]
    for profile in ("reference","strict"):
        for k in (2,3,4):
            folder=args.reports/f"phase_8_3b_{profile}_k{k}"
            limits=json.loads((folder/"phase_8_3b_manifest.json").read_text())["limits"]
            df=pd.read_csv(folder/"phase_8_3b_results.csv")
            if len(df)!=26 or df.outage_state_id.nunique()!=26:
                raise ValueError(f"Expected 26 distinct states: {folder}")
            for row in df.to_dict("records"):
                if row["status"]!="optimal_within_budget":
                    raise ValueError("Selected solution unavailable")
                failed=json.loads(row["failed_branch_ids"])
                check(row["outage_state_id"],profile,k,failed,json.loads(row["closed_tie_ids"]),json.loads(row["opened_sectionalizing_ids"]),limits)
                if profile=="strict" and k==4:
                    states.append((failed,limits))
    rng=random.Random(args.seed)
    counts={"rejected":0,"nonconvergent":0}
    targets={"rejected":args.rejected,"nonconvergent":args.nonconvergent}
    seen=set()
    for _ in range(args.sample_attempts):
        if all(counts[x]>=targets[x] for x in counts):
            break
        failed,limits=rng.choice(states)
        actions=[(b["status"] in {"open","normally_open_tie"},b["branch_id"]) for b in case["branch"]
                 if b["branch_id"] not in failed and (b["status"] in {"open","normally_open_tie"} or (b["status"]=="closed" and b["in_service"]))]
        selected=rng.sample(actions,rng.randint(0,min(4,len(actions))))
        close=sorted(i for tie,i in selected if tie)
        opened=sorted(i for tie,i in selected if not tie)
        key=(tuple(sorted(failed)),tuple(close),tuple(opened))
        if key in seen:
            continue
        seen.add(key)
        if not evaluate_configuration(case,failed,close,opened)["topology_feasible"]:
            continue
        e=assess_electrical(case,failed,close,opened,limits)
        category="nonconvergent" if not e["converged"] else "rejected" if not e["electrical_feasible"] else None
        if category and counts[category]<targets[category]:
            check(category,"strict",4,failed,close,opened,limits)
            counts[category]+=1
    args.output_dir.mkdir(parents=True,exist_ok=True)
    df=pd.DataFrame(rows)
    df.to_csv(args.output_dir/"validation_results.csv",index=False)
    import pandapower
    summary={"pandapower_version":pandapower.__version__,"cases":len(df),"passed":int(df.passed.sum()),
             "status_counts":df.status.value_counts().to_dict(),"sample_targets":targets,"sample_counts":counts,
             "selected_and_normal_passed":bool(df.iloc[:157].passed.all()),
             "max_voltage_error_pu":float(df.max_voltage_error_pu.max()) if "max_voltage_error_pu" in df else None,
             "seed":args.seed,"sample_attempts_limit":args.sample_attempts}
    (args.output_dir/"validation_summary.json").write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    main()
