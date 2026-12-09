"""Independently validate QIQA warm/ring/SB or noise-study retained dispatches."""
import argparse, json, math
from pathlib import Path
from grid.qiqa_progress import progress_bar
from importlib.metadata import version
import pandas as pd
from grid.joint_restoration import actions
from grid.bess_dispatch import discharge_limit
from grid.multi_action_restoration import evaluate_configuration
from scripts.validate_warm_quantum_restoration import validate
ROOT=Path(__file__).resolve().parents[1]
KEY=["state","profile","budget","seed","mixer"]


def precheck(case,failed,resources,solution,budget):
    chosen=[tuple(a) for a in solution["actions"]]
    if len(chosen)>budget or len(set(chosen))!=len(chosen) or not set(chosen)<=set(actions(case,failed)):
        return False
    main=solution["main_dispatch"]
    by_id={r["bus_id"]:r for r in resources}
    if len(main)!=len(by_id) or {r["bus_id"] for r in main}!=set(by_id):
        return False
    def check(d):
        r=by_id[d["bus_id"]];p=d["p_kw"];q=d["q_kvar"];soc=d["soc_final"]
        return (all(math.isfinite(x) for x in (p,q,soc)) and -1e-6<=p<=discharge_limit(r,1)+1e-6
                and p*p+q*q<=r["s_max_kva"]**2+1e-4 and soc>=r["soc_min"]-1e-6
                and abs(soc-(r["soc_initial"]-p/(r["eta_dis"]*r["energy_kwh"])))<1e-6)
    if not all(check(d) for d in main): return False
    for island in solution["islands"]:
        dispatch=island["dispatch"]
        if len({d["bus_id"] for d in dispatch})!=len(dispatch) or not all(check(d) for d in dispatch):
            return False
        demand={b["bus_id"]:b["p_kw"] for b in case["bus"]}
        if not math.isclose(sum(demand[int(i)]*f for i,f in island["fractions"].items()),island["served_kw"],abs_tol=1e-6,rel_tol=0):
            return False
    return True


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results",type=Path,nargs="+",required=True)
    p.add_argument("--output-dir",type=Path,required=True)
    p.add_argument('--no-progress',action='store_true')
    p.add_argument('--noise',action='store_true',help='Validate noise campaign separately, keeping noise model and rate in the record key')
    a=p.parse_args()
    import pandapower
    out=a.output_dir
    out.mkdir(parents=True,exist_ok=True)
    if (out/"validation.csv").exists():p.error("Use a fresh output directory")
    case=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    profiles=json.loads((ROOT/"config/electrical_constraints.json").read_text())
    resources=[dict(r,grid_forming=True) for r in json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]]
    states=pd.read_csv(ROOT/"reports/ibtracs/phase_7k/phase_7k_unique_outage_states.csv").set_index("outage_state_id")
    frame=pd.concat([pd.read_csv(path) for path in a.results],ignore_index=True)
    keys=KEY+["noise_model","rate"] if a.noise else KEY
    if a.noise:
        if not set(keys+["solution","restored_kw"])<=set(frame.columns):p.error("Missing noise results columns")
        if frame[["noise_model","rate"]].isna().any().any():p.error("Missing noise model or probability")
        if not frame.mixer.isin(["complete","ring"]).all():p.error("Expected complete/ring noise records")
    elif "noise_model" in frame.columns:p.error("Use --noise with noise-study records, in a separate output directory")
    if "initialization" in frame and not frame.initialization.isin(["warm","independent"]).all():
        p.error("Only warm ring/complete and SB retained solutions are supported")
    if "penalty_scale" in frame:
        if frame.duplicated(keys+["penalty_scale"]).any(): p.error("Duplicate records")
        if frame.mixer.eq("sb").any() and frame.loc[frame.mixer.eq("sb"),"penalty_scale"].nunique()!=1: p.error("Validate a single SB penalty configuration")
    if frame.empty or frame.duplicated(keys).any():p.error("Empty or duplicate matched keys")
    rows=[];cache={}
    bar=progress_bar(len(frame),"Independent NR validation",enabled=not a.no_progress,unit="record",leave=True)
    for r in frame.to_dict("records"):
        bar.set_postfix_str(f"{r['state']} {r['mixer']} K={r['budget']} unique={len(cache)}",refresh=True)
        key=(r["state"],r["profile"],int(r["budget"]),r["solution"])
        passed=False;error=""
        try:
            failed=json.loads(states.loc[r["state"],"representative_failed_branch_ids"])
            sol=json.loads(r["solution"])
            if key not in cache:
                cache[key]=precheck(case,failed,resources,sol,int(r["budget"])) and validate(
                    case,failed,profiles[r["profile"]],resources,sol,int(r["budget"]))
            baseline=evaluate_configuration(case,failed)["energized_load_kw"]
            passed=cache[key] and math.isclose(sol["served_kw"]-baseline,r["restored_kw"],abs_tol=1e-6,rel_tol=0)
        except Exception as exc: error=f"{type(exc).__name__}: {exc}"
        rows.append(dict(**{k:r[k] for k in keys},passed=bool(passed),error=error))
        pd.DataFrame(rows).to_csv(out/"validation.tmp",index=False)
        (out/"validation.tmp").replace(out/"validation.csv")
        bar.update()
        if a.no_progress: print(f"{len(rows)}/{len(frame)} {r['state']} {r['mixer']} passed={passed}",flush=True)
    bar.close()
    df=pd.DataFrame(rows)
    group=["mixer","noise_model","rate"] if a.noise else ["mixer"]
    s=df.groupby(group).passed.agg(trials="size",passed="sum").reset_index()
    s["failed"]=s.trials-s.passed
    s.to_csv(out/"summary.csv",index=False)
    (out/"manifest.json").write_text(json.dumps(dict(status="complete" if df.passed.all() else "failed",
        records=len(df),unique_dispatches=len(cache),record_keys=keys,noise_campaign=a.noise,pandapower=version("pandapower"),
        scipy=version("scipy"),inputs=[str(f) for f in a.results],
        validation="stored topology and dispatch, BFS/independent Pandapower NR; not reoptimization"),indent=2))
    print(s.to_string(index=False))
    if not df.passed.all():raise SystemExit("Independent validation failures; inspect validation.csv")


if __name__=="__main__":
    main()
