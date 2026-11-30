"""Evaluate Phase 7K scenarios with electrical constraints."""
import argparse
import json
from pathlib import Path
import pandas as pd
from grid.physics_constrained_restoration import solve_physics_constrained

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case",type=Path,default=ROOT/"data/electrical/ieee33bw_reference.json")
    p.add_argument("--states",type=Path,default=ROOT/"reports/ibtracs/phase_7k/phase_7k_unique_outage_states.csv")
    p.add_argument("--limits",type=Path,default=ROOT/"config/electrical_constraints.json")
    p.add_argument("--profile",choices=["reference","strict"],default="reference")
    p.add_argument("--max-switches",type=int,default=2)
    p.add_argument("--normal-rating-mva",type=float)
    p.add_argument("--tie-rating-mva",type=float)
    p.add_argument("--output-dir",type=Path,required=True)
    args = p.parse_args()
    case = json.loads(args.case.read_text())
    config = json.loads(args.limits.read_text())
    limits = dict(config[args.profile])
    for key in ("normal_rating_mva","tie_rating_mva"):
        value = getattr(args,key)
        if value is not None:
            if value <= 0:
                p.error("Ratings must be positive")
            limits[key] = value
    states = pd.read_csv(args.states)
    rows = []
    for n,row in enumerate(states.to_dict("records"),1):
        failed = json.loads(row["representative_failed_branch_ids"])
        result = solve_physics_constrained(case,failed,limits,args.max_switches)
        rows.append({"outage_state_id":row["outage_state_id"],"failed_branch_ids":failed,**result})
        print(f"{n}/{len(states)} {row['outage_state_id']}: {result['status']} restored={result['restored_load_kw']} kW",flush=True)
    args.output_dir.mkdir(parents=True,exist_ok=True)
    pd.DataFrame([{k:json.dumps(v) if isinstance(v,(dict,list)) else v for k,v in row.items()} for row in rows]).to_csv(args.output_dir/"phase_8_3b_results.csv",index=False)
    manifest = {"status":"phase_8_3b_completed","profile":args.profile,"limits":limits,
                "rating_provenance":config["rating_provenance"],"max_switches":args.max_switches,
                "case":str(args.case),"states":str(args.states),"scenario_count":len(rows),
                "independent_solver_validated":False,"scope":"balanced constant-PQ steady-state final topology; no DER or partial load shedding"}
    (args.output_dir/"phase_8_3b_manifest.json").write_text(json.dumps(manifest,indent=2))
    print(json.dumps(manifest,indent=2))


if __name__ == "__main__":
    main()
