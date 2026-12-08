"""Reconstruct matched TSIS Tables I/II with original classical and new QIQA rows."""
import argparse,json
from pathlib import Path
from grid.qiqa_progress import progress_bar
import numpy as np
import pandas as pd
KEY=["state","profile","budget","seed"]
TOL=1e-6
OLD=["random","qubo","greedy","milp_qubo","milp_grid","xy_warm"]
NEW={"complete":"xy_complete_new","ring":"xy_ring","sb":"simulated_bifurcation"}


def check_keys(frame,method):
    if frame.empty or frame.duplicated(KEY).any():raise ValueError("Empty/duplicate keys: "+method)
    return set(map(tuple,frame[KEY].to_numpy()))


def load(old,new):
    base=pd.read_csv(old)
    if not set(OLD)<=set(base.method):raise ValueError("Missing original matched baselines")
    base=base[base.method.isin(OLD)].copy()
    base["campaign"]="original"
    frames=[base]
    for file in new:
        f=pd.read_csv(file)
        if not set(f.mixer)<=set(NEW):raise ValueError("Unexpected mixer in "+str(file))
        f["method"]=f.mixer.map(NEW)
        f["campaign"]="QIQA"
        frames.append(f)
    all_rows=pd.concat(frames,ignore_index=True)
    methods=list(dict.fromkeys(all_rows.method))
    reference=all_rows[all_rows.method.eq("milp_grid")]
    keys=check_keys(reference,"milp_grid")
    expected={(f"7K-STATE-{i:04d}",p,k,s) for i in range(1,27) for p in ("reference","strict") for k in (2,4) for s in (42,43,44)}
    if keys!=expected:raise ValueError("Original reference does not contain all 312 expected keys")
    for method,g in all_rows.groupby("method"):
        if check_keys(g,method)!=keys:raise ValueError("Mismatched keys: "+method)
        if not np.isfinite(g[["restored_kw","gain_kw","total_seconds","incumbent_kw"]].to_numpy(float)).all() or (g.total_seconds<=0).any():
            raise ValueError("Invalid metric: "+method)
        if (g.attempts>10).any() or (g.attempts<0).any() or (g.feasible_candidates>g.attempts).any():
            raise ValueError("Invalid evaluation counts: "+method)
        m=g.merge(reference,on=KEY,suffixes=("_a","_b"),validate="one_to_one")
        if (m.incumbent_kw_a-m.incumbent_kw_b).abs().max()>TOL:raise ValueError("Incumbent mismatch: "+method)
        for col in ("shortlist","initial_actions"):
            if not all(json.loads(a)==json.loads(b) for a,b in zip(m[col+"_a"],m[col+"_b"])):
                raise ValueError(col+" mismatch: "+method)
    return all_rows,methods


def compare(frame,methods):
    ref=frame[frame.method.eq("milp_grid")][KEY+["restored_kw","total_seconds"]].rename(columns={"restored_kw":"grid_kw","total_seconds":"grid_seconds"})
    rows=[]
    for name in methods:
        g=frame[frame.method.eq(name)].merge(ref,on=KEY,validate="one_to_one")
        delta=g.restored_kw-g.grid_kw
        rows.append(dict(method=name,campaign=g.campaign.iloc[0],trials=len(g),outage_states=g.state.nunique(),
            mean_restored_kw=g.restored_kw.mean(),mean_gain_kw=g.gain_kw.mean(),mean_seconds=g.total_seconds.mean(),
            mean_attempts=g.attempts.mean(),candidate_feasibility_pct=100*g.feasible_candidates.sum()/max(1,g.attempts.sum()),
            ties_grid=int((delta.abs()<=TOL).sum()),wins_grid=int((delta>TOL).sum()),losses_grid=int((delta<-TOL).sum()),
            mean_delta_grid_kw=delta.mean(),runtime_reduction_vs_grid_pct=100*(1-g.total_seconds.sum()/g.grid_seconds.sum())))
    return pd.DataFrame(rows)


def validate_audit(frame,old_files,new_files):
    parts=[]
    for f in old_files:
        a=pd.read_csv(f)
        parts.append(a[KEY+["method","passed"]])
    for f in new_files:
        a=pd.read_csv(f)
        a["method"]=a.mixer.map(NEW)
        parts.append(a[KEY+["method","passed"]])
    if not parts:raise ValueError("Supply validation files")
    v=pd.concat(parts,ignore_index=True)
    v=v[v.method.isin(frame.method.unique())]
    if v.duplicated(KEY+["method"]).any():raise ValueError("Duplicate validation keys")
    v["passed"]=v.passed.astype(str).str.lower().map({"true":True,"false":False,"1":True,"0":False})
    m=frame[KEY+["method"]].merge(v,on=KEY+["method"],how="left",validate="one_to_one")
    s=m.groupby("method").passed.agg(trials="size",records="count",passes=lambda x:x.eq(True).sum()).reset_index()
    s["missing"]=s.trials-s.records;s["failures"]=s.records-s.passes
    return s


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--original",type=Path,required=True)
    p.add_argument("--new",type=Path,nargs="+",required=True)
    p.add_argument("--old-validation",type=Path,nargs="+",required=True)
    p.add_argument("--new-validation",type=Path,nargs="+",required=True)
    p.add_argument("--output-dir",type=Path,required=True)
    p.add_argument('--no-progress',action='store_true')
    a=p.parse_args()
    out=a.output_dir;out.mkdir(parents=True,exist_ok=True)
    if (out/"table_i.csv").exists():p.error("Use a fresh output directory")
    bar=progress_bar(6,'Consolidating QIQA results',enabled=not a.no_progress,unit='stage',leave=True)
    bar.set_postfix_str('loading and matching inputs',refresh=True)
    rows,methods=load(a.original,a.new)
    bar.update()
    bar.set_postfix_str('auditing independent validation',refresh=True)
    audit=validate_audit(rows,a.old_validation,a.new_validation)
    audit.to_csv(out/"validation_audit.csv",index=False)
    if (audit.missing+audit.failures).sum():raise SystemExit("Validation incomplete; see audit")
    bar.update()
    bar.set_postfix_str("building Tables I and II",refresh=True)
    table1=compare(rows,methods)
    table2=compare(rows[(rows.profile=="reference")&(rows.budget==2)],methods)
    table1.to_csv(out/"table_i.csv",index=False)
    table2.to_csv(out/"table_ii.csv",index=False)
    bar.update()
    bar.set_postfix_str("computing profile and budget strata",refresh=True)
    strata=[]
    for (p,k),g in rows.groupby(["profile","budget"]):
        s=compare(g,methods);s["profile"]=p;s["budget"]=k;strata.append(s)
    pd.concat(strata,ignore_index=True).to_csv(out/"all_strata.csv",index=False)
    bar.update()
    bar.set_postfix_str("summarizing runtime",refresh=True)
    timing_cols=["seed_seconds","setup_seconds","qubo_build_seconds","diagnostic_rank_seconds","solver_seconds",
                 "quantum_seconds","decode_seconds","evaluation_seconds","search_seconds","total_seconds",
                 "kernel_build_seconds","optimization_seconds","objective_sample_seconds","optimizer_other_seconds","final_sample_seconds"]
    timing_cols=[c for c in timing_cols if c in rows]
    rows.groupby(["campaign","method"])[timing_cols].mean().reset_index().to_csv(out/"timing.csv",index=False)
    bar.update()
    bar.set_postfix_str("pairwise comparisons and manifest",refresh=True)
    pair_rows=[]
    for name,g in rows.groupby("method"):
        ring=rows[rows.method.eq("xy_ring")]
        if ring.empty:continue
        m=ring.merge(g,on=KEY,suffixes=("_ring","_other"),validate="one_to_one")
        delta=m.restored_kw_ring-m.restored_kw_other
        pair_rows.append(dict(method=name,pairs=len(m),ties=int((delta.abs()<=TOL).sum()),
             wins=int((delta>TOL).sum()),losses=int((delta<-TOL).sum()),
             ring_faster=int((m.total_seconds_ring<m.total_seconds_other).sum()),
             mean_delta_kw=delta.mean(),ring_runtime_reduction_pct=100*(1-m.total_seconds_ring.sum()/m.total_seconds_other.sum())))
    pd.DataFrame(pair_rows).to_csv(out/"ring_pairwise.csv",index=False)
    (out/"manifest.json").write_text(json.dumps(dict(status="complete",methods=methods,
        original=str(a.original),new=[str(f) for f in a.new],matched_keys=312,
        caveat="Stored runtimes are from separate campaigns, not a new simultaneous profiling run. Table II uses all 78 reference/K=2 keys, not a retrospectively selected equal-quality subset. Full-action Grid-MILP omitted because scope differs. Timing fields absent for older methods are not estimated."),indent=2))
    bar.update()
    bar.close()
    print("TABLE I\n"+table1.to_string(index=False)+"\nTABLE II\n"+table2.to_string(index=False))


if __name__=="__main__":
    main()
