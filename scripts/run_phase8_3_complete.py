"""Joint search benchmark on prior IBTrACS outage states."""
import argparse,ast,json
from pathlib import Path
import pandas as pd
from grid.joint_restoration import search,evaluate_joint
from grid.multi_action_restoration import evaluate_configuration
ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--profile",choices=["reference","strict"],default="reference")
    p.add_argument("--budget",type=int,default=2)
    p.add_argument("--hours",type=float,default=1)
    p.add_argument("--steps",type=int,default=20)
    p.add_argument("--methods",nargs="+",choices=["exact","greedy","random"],default=["greedy","random"])
    p.add_argument("--max-evaluations",type=int,default=100)
    p.add_argument("--seeds",nargs="+",type=int,default=[42])
    p.add_argument("--limit-states",type=int)
    p.add_argument("--weights",type=Path)
    p.add_argument("--validate",action="store_true")
    p.add_argument("--output-dir",type=Path,required=True)
    a=p.parse_args()
    case=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    limits=json.loads((ROOT/"config/electrical_constraints.json").read_text())[a.profile]
    resources=[dict(r,grid_forming=True) for r in json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]]
    weights={int(k):float(v) for k,v in json.loads(a.weights.read_text()).items()} if a.weights else {}
    reports=ROOT/"reports/ibtracs"
    states=pd.read_csv(reports/"phase_7k/phase_7k_unique_outage_states.csv")
    prior=pd.read_csv(reports/f"phase_8_3c_grid_connected_{a.hours:g}h/results.csv")
    prior=prior[(prior.profile==a.profile)&(prior.switch_budget==a.budget)].set_index("outage_state_id")
    rows=[]
    for row in states.head(a.limit_states if a.limit_states is not None else len(states)).to_dict("records"):
        state=row["outage_state_id"];failed=json.loads(row["representative_failed_branch_ids"])
        baseline=evaluate_configuration(case,failed)["energized_load_kw"]
        old=prior.loc[state]
        initial=[("close",i) for i in ast.literal_eval(old["closed_tie_ids"])]+[("open",i) for i in ast.literal_eval(old["opened_sectionalizing_ids"])]
        for method in a.methods:
            for seed in (a.seeds if method=="random" else a.seeds[:1]):
                result=search(case,failed,limits,resources,a.hours,a.budget,weights,a.steps,method,a.max_evaluations,seed,initial)
                best=result.pop("best")
                record=dict(state=state,seed=seed,profile=a.profile,budget=a.budget,hours=a.hours,**result)
                if best:
                    if a.validate:
                        best=evaluate_joint(case,failed,best["actions"],limits,resources,a.hours,weights,a.steps,True)
                    record.update(restored_kw=best["served_kw"]-baseline,weighted_kw=best["weighted_kw"],independent_validation=best["independent_validation"],solution=json.dumps(best))
                rows.append(record)
                print(state,method,seed,record.get("restored_kw"),flush=True)
    a.output_dir.mkdir(parents=True,exist_ok=True)
    df=pd.DataFrame(rows);df.to_csv(a.output_dir/"results.csv",index=False)
    (a.output_dir/"manifest.json").write_text(json.dumps(vars(a),default=str,indent=2))
    print(df.groupby("method")[["restored_kw","runtime_seconds","evaluations"]].mean().to_string())

if __name__=="__main__":
    main()
