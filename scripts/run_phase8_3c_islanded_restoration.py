"""Add island screening to previously selected grid-connected solutions."""
import argparse,ast,json
from pathlib import Path
import pandas as pd
from grid.island_restoration import screen_islands
ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--duration-hours",type=float,required=True)
    p.add_argument("--steps",type=int,default=20)
    p.add_argument("--validate",action="store_true")
    p.add_argument("--output-dir",type=Path,required=True)
    args=p.parse_args()
    reports=ROOT/"reports/ibtracs"
    case=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    resources=json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]
    resources=[dict(r,grid_forming=True) for r in resources]
    df=pd.read_csv(reports/f"phase_8_3c_grid_connected_{args.duration_hours:g}h"/"results.csv")
    rows=[]
    for row in df.to_dict("records"):
        profile,k,state=row["profile"],row["switch_budget"],row["outage_state_id"]
        if row["status"]!="best_sampled_dispatch":
            raise ValueError("Missing feasible grid-connected baseline")
        folder=reports/f"phase_8_3b_{profile}_k{k}"
        limits=json.loads((folder/"phase_8_3b_manifest.json").read_text())["limits"]
        original=pd.read_csv(folder/"phase_8_3b_results.csv").set_index("outage_state_id").loc[state]
        failed=json.loads(original["failed_branch_ids"])
        islands=screen_islands(case,failed,ast.literal_eval(row["closed_tie_ids"]),
                              ast.literal_eval(row["opened_sectionalizing_ids"]),limits,resources,
                              args.duration_hours,args.steps,args.validate)
        gain=sum(i["served_kw"] for i in islands)
        active=[i for i in islands if i["root"] is not None]
        rows.append(dict(profile=profile,switch_budget=k,outage_state_id=state,
                         baseline_restored_kw=row["restored_load_kw"],island_gain_kw=gain,
                         restored_kw=row["restored_load_kw"]+gain,energized_islands=len(active),
                         validated_islands=sum(i.get("independent_validation",False) for i in active),
                         islands=json.dumps(islands)))
        print(profile,k,state,gain,flush=True)
    args.output_dir.mkdir(parents=True,exist_ok=True)
    result=pd.DataFrame(rows)
    result.to_csv(args.output_dir/"results.csv",index=False)
    summary=result.groupby(["profile","switch_budget"]).agg(cases=("outage_state_id","size"),
        mean_island_gain_kw=("island_gain_kw","mean"),improved=("island_gain_kw",lambda x:int((x>0).sum())),
        energized_islands=("energized_islands","sum"),validated_islands=("validated_islands","sum"))
    summary.to_csv(args.output_dir/"summary.csv")
    (args.output_dir/"manifest.json").write_text(json.dumps(dict(duration_hours=args.duration_hours,steps=args.steps,
        validation_requested=args.validate,resources=resources,scope="fixed topology, one grid-forming source per island, uniform fractional constant-PQ load"),indent=2))
    print(summary.to_string())

if __name__=="__main__":
    main()
