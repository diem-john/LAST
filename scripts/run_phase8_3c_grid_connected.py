"""Evaluate BESS support on existing electrical and topology-only selected solutions."""
import argparse,json
from pathlib import Path
import pandas as pd
from grid.bess_dispatch import optimize_fixed_topology
from grid.multi_action_restoration import evaluate_configuration
from grid.power_flow_validation import compare_power_flow
from grid.bess_dispatch import injected_case

ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reports",type=Path,default=ROOT/"reports/ibtracs")
    p.add_argument("--duration-hours",type=float,default=1)
    p.add_argument("--output-dir",type=Path,required=True)
    p.add_argument("--validate",action="store_true")
    args=p.parse_args()
    case=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    resources=json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]
    rows=[]
    for profile in ("reference","strict"):
        for k in (2,3,4):
            folder=args.reports/f"phase_8_3b_{profile}_k{k}"
            limits=json.loads((folder/"phase_8_3b_manifest.json").read_text())["limits"]
            electrical=pd.read_csv(folder/"phase_8_3b_results.csv")
            topology=pd.read_csv(args.reports/f"phase_8_3a_corrected_k{k}"/"phase_8_3a_results.csv").set_index("outage_state_id")
            for row in electrical.to_dict("records"):
                state=row["outage_state_id"]
                failed=json.loads(row["failed_branch_ids"])
                baseline=evaluate_configuration(case,failed)["energized_load_kw"]
                best=None
                for source,candidate in (("electrical",row),("topology",topology.loc[state])):
                    close=json.loads(candidate["closed_tie_ids"])
                    opened=json.loads(candidate["opened_sectionalizing_ids"])
                    result=optimize_fixed_topology(case,failed,close,opened,limits,resources,args.duration_hours)
                    if not result["electrical_feasible"]:
                        continue
                    key=(result["energized_load_kw"],-sum(x["p_kw"] for x in result["dispatch"]),-sum(abs(x["q_kvar"]) for x in result["dispatch"]),-result["switch_count"])
                    if best is None or key>best[0]:
                        best=(key,source,result,close,opened)
                record=dict(profile=profile,switch_budget=k,outage_state_id=state,baseline_restored_kw=row["restored_load_kw"])
                if best is None:
                    record.update(status="no_feasible_sample")
                else:
                    _,source,result,close,opened=best
                    restored=result["energized_load_kw"]-baseline
                    record.update(result,source=source,restored_load_kw=restored,gain_kw=restored-row["restored_load_kw"])
                    if args.validate:
                        modified,_=injected_case(case,failed,close,opened,resources,[(x["p_kw"],x["q_kvar"]) for x in result["dispatch"]],args.duration_hours)
                        record["independent_validation"]=compare_power_flow(modified,failed,close,opened,limits)["passed"]
                rows.append(record)
                print(profile,k,state,record.get("gain_kw"),flush=True)
    args.output_dir.mkdir(parents=True,exist_ok=True)
    df=pd.DataFrame(rows)
    df.to_csv(args.output_dir/"results.csv",index=False)
    summary=df.groupby(["profile","switch_budget"]).agg(cases=("outage_state_id","size"),mean_gain_kw=("gain_kw","mean"),improved=("gain_kw",lambda x:int((x>0).sum())),mean_restored_kw=("restored_load_kw","mean"))
    summary.to_csv(args.output_dir/"summary.csv")
    (args.output_dir/"manifest.json").write_text(json.dumps(dict(duration_hours=args.duration_hours,resources=resources,independent_validation_requested=args.validate,scope="two preselected topologies per state; discrete discharge and capacitive reactive support; no islanding or continuous optimum"),indent=2))
    print(summary.to_string())

if __name__=="__main__":
    main()
