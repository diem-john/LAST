"""Postprocess saved LAST-Q/MILP results; no solver or CUDA-Q calls."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

KEY = ["state", "profile", "budget", "seed"]
TOL = 1e-6


def pareto_mask(times, rewards):
    """Minimize time and maximize restored demand; retain equivalent points."""
    t, r = np.asarray(times, float), np.asarray(rewards, float)
    return np.array([not np.any((t <= ti + TOL) & (r >= ri - TOL) &
                                ((t < ti - TOL) | (r > ri + TOL)))
                     for ti, ri in zip(t, r)])


def pair_summary(g):
    q, m = g.quantum_seconds, g.milp_seconds
    d = g.quantum_minus_milp_kw
    return dict(pairs=len(g), quantum_wins=int((d > TOL).sum()),
                ties=int((d.abs() <= TOL).sum()), quantum_losses=int((d < -TOL).sum()),
                mean_delta_kw=d.mean(), median_delta_kw=d.median(),
                mean_quantum_seconds=q.mean(), mean_milp_seconds=m.mean(),
                median_quantum_seconds=q.median(), median_milp_seconds=m.median(),
                p95_quantum_seconds=q.quantile(.95), p95_milp_seconds=m.quantile(.95),
                milp_over_quantum=q.size and m.sum()/q.sum(),
                quantum_runtime_reduction_pct=100*(1-q.sum()/m.sum()),
                quantum_faster_pairs=int((q < m - TOL).sum()),
                quantum_slower_pairs=int((q > m + TOL).sum()),
                mean_quantum_attempts=g.quantum_attempts.mean(),
                mean_milp_attempts=g.milp_attempts.mean())


def cluster_bootstrap(g, draws=2000, seed=42):
    """Resample outage states as clusters, retaining their profiles/budgets/repeats."""
    a = g.groupby("state").agg(n=("state", "size"),
        q=("quantum_seconds", "sum"), m=("milp_seconds", "sum"),
        delta=("quantum_minus_milp_kw", "sum")).to_numpy(float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(len(a), size=(draws, len(a)))
    totals = a[idx].sum(axis=1)
    ratio = totals[:, 2]/totals[:, 1]
    delta = totals[:, 3]/totals[:, 0]
    return dict(outage_clusters=len(a), ratio_ci_low=np.quantile(ratio,.025),
                ratio_ci_high=np.quantile(ratio,.975),
                delta_kw_ci_low=np.quantile(delta,.025),
                delta_kw_ci_high=np.quantile(delta,.975))


def audit_validation(rows, files):
    key = KEY + ["method"]
    if not files:
        raise ValueError("Supply independent validation for all compared methods")
    v = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    if v.duplicated(key).any():
        raise ValueError("Duplicate independent validation keys")
    v["passed"] = v.passed.astype(str).str.lower().map({"true":True,"false":False,"1":True,"0":False})
    merged = rows.drop(columns=["passed"], errors="ignore").merge(
        v[key+["passed"]], on=key, how="left", validate="one_to_one")
    audit = merged.groupby("method").passed.agg(
        runs="size", validation_records="count", validation_passes=lambda x: x.eq(True).sum()
    ).reset_index()
    audit["validation_failures"] = audit.validation_records-audit.validation_passes
    audit["missing_validation"] = audit.runs-audit.validation_records
    audit["validation_pass_fraction"] = audit.validation_passes/audit.runs
    return merged, audit


def solve_audit(rows):
    records = []
    for r in rows[rows.method.str.startswith("milp_")].to_dict("records"):
        ds = json.loads(r["milp_diagnostics"])
        if len(ds) != int(r["milp_solves"]):
            raise ValueError("MILP diagnostic count mismatch")
        for index, d in enumerate(ds, 1):
            records.append({**{k:r[k] for k in KEY+["method"]},
                            "solve_index":index, **d})
    detail = pd.DataFrame(records)
    if detail.empty:
        raise ValueError("No recorded MILP solves")
    detail["mip_gap"] = pd.to_numeric(detail.mip_gap, errors="coerce")
    detail.loc[~np.isfinite(detail.mip_gap), "mip_gap"] = np.nan
    summary = []
    for method, g in detail.groupby("method"):
        summary.append(dict(method=method, solves=len(g), optimal_solves=int(g.status.eq(0).sum()),
            limit_solves=int(g.status.eq(1).sum()), infeasible_solves=int(g.status.eq(2).sum()),
            other_solves=int((~g.status.isin([0,1,2])).sum()),
            limit_with_objective=int((g.status.eq(1)&g.objective.notna()).sum()),
            finite_gap_records=int(g.mip_gap.notna().sum()), mean_mip_gap=g.mip_gap.mean(),
            median_mip_gap=g.mip_gap.median(), max_mip_gap=g.mip_gap.max()))
    return detail, pd.DataFrame(summary)


def matched_frontier(rows, methods, scope):
    g = rows[rows.method.isin(methods)].copy()
    counts = g.groupby(KEY).method.transform("nunique")
    g = g[counts == len(methods)].copy()
    if g.empty or set(g.method) != set(methods):
        raise ValueError("No complete method overlap for "+scope)
    g["pareto_optimal"] = False
    for _, part in g.groupby(KEY):
        g.loc[part.index,"pareto_optimal"] = pareto_mask(part.total_seconds, part.restored_kw)
    g["scope"] = scope
    summary = g.groupby("method").agg(cases=("state","size"),
        mean_restored_kw=("restored_kw","mean"), mean_gain_kw=("gain_kw","mean"),
        mean_seconds=("total_seconds","mean"), median_seconds=("total_seconds","median"),
        p95_seconds=("total_seconds",lambda s:s.quantile(.95)),
        pareto_cases=("pareto_optimal","sum"), attempts=("attempts","sum"),
        feasible_candidates=("feasible_candidates","sum")).reset_index()
    summary["candidate_feasibility"] = summary.feasible_candidates/summary.attempts.replace(0,np.nan)
    summary["pareto_case_fraction"] = summary.pareto_cases/summary.cases
    summary["mean_point_pareto_optimal"] = pareto_mask(summary.mean_seconds, summary.mean_restored_kw)
    summary["scope"] = scope
    return g, summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--comparison-dir",type=Path,required=True)
    p.add_argument("--validation",type=Path,nargs="+",required=True)
    p.add_argument("--output-dir",type=Path,required=True)
    a = p.parse_args()
    a.output_dir.mkdir(parents=True,exist_ok=True)
    rows = pd.read_csv(a.comparison_dir/"combined_results.csv")
    pairs = pd.read_csv(a.comparison_dir/"paired_results.csv")
    if rows.duplicated(KEY+["method"]).any() or pairs.duplicated(KEY+["method"]).any():
        raise ValueError("Duplicate benchmark keys")
    if not np.isfinite(rows[["total_seconds","restored_kw","gain_kw"]]).all().all() or (rows.total_seconds<=0).any():
        raise ValueError("Invalid runtime or objective")
    rows, validation = audit_validation(rows,a.validation)
    validation.to_csv(a.output_dir/"validation_audit.csv",index=False)
    print("\nINDEPENDENT VALIDATION\n"+validation.to_string(index=False))
    if not rows.passed.eq(True).all():
        raise SystemExit("Missing/failed validation; audit saved. Do not interpret unvalidated comparisons.")
    # Recompute pair values from checked source rows; don't trust cached outcomes.
    q = rows[rows.method.eq("xy_warm")]
    rebuilt=[]
    for method,g in rows[rows.method.str.startswith("milp_")].groupby("method"):
        m=q.merge(g,on=KEY,suffixes=("_quantum","_milp"),validate="one_to_one")
        if len(m)!=len(g):
            raise ValueError("Missing matched quantum row")
        for r in m.to_dict("records"):
            if abs(r["incumbent_kw_quantum"]-r["incumbent_kw_milp"])>TOL:
                raise ValueError("Incumbent mismatch")
            if json.loads(r["initial_actions_quantum"])!=json.loads(r["initial_actions_milp"]):
                raise ValueError("Initial actions mismatch")
            if method!="milp_grid_full" and json.loads(r["shortlist_quantum"])!=json.loads(r["shortlist_milp"]):
                raise ValueError("Shortlist mismatch")
            rebuilt.append({**{k:r[k] for k in KEY},"method":method,
                "quantum_minus_milp_kw":r["restored_kw_quantum"]-r["restored_kw_milp"],
                "quantum_seconds":r["total_seconds_quantum"],"milp_seconds":r["total_seconds_milp"],
                "quantum_attempts":r["attempts_quantum"],"milp_attempts":r["attempts_milp"]})
    pairs=pd.DataFrame(rebuilt)
    summaries=[]; strata=[]
    for method,g in pairs.groupby("method"):
        for subset,h in [("all",g),("equal_quality",g[g.quantum_minus_milp_kw.abs()<=TOL]),
                         ("quantum_lower_quality",g[g.quantum_minus_milp_kw < -TOL])]:
            if not h.empty:
                summaries.append(dict(method=method,subset=subset,**pair_summary(h),**cluster_bootstrap(h)))
        for (profile,budget),h in g.groupby(["profile","budget"]):
            strata.append(dict(method=method,profile=profile,budget=budget,**pair_summary(h)))
    s=pd.DataFrame(summaries)
    s.to_csv(a.output_dir/"runtime_quality_summary.csv",index=False)
    pd.DataFrame(strata).to_csv(a.output_dir/"profile_budget_summary.csv",index=False)
    detail,solver=solve_audit(rows)
    detail.to_csv(a.output_dir/"milp_solve_details.csv",index=False)
    solver.to_csv(a.output_dir/"milp_solver_audit.csv",index=False)
    methods=sorted(set(rows.method)-{"milp_grid_full"})
    frames=[]; tables=[]
    for scope,names in [("matched_shortlist",methods),("common_full_action_subset",methods+["milp_grid_full"])]:
        g,h=matched_frontier(rows,names,scope)
        frames.append(g);tables.append(h)
    pd.concat(frames).drop(columns=["solution","incumbent","trace","milp_diagnostics"],errors="ignore").to_csv(
        a.output_dir/"pareto_by_case.csv",index=False)
    frontier=pd.concat(tables,ignore_index=True)
    frontier.to_csv(a.output_dir/"pareto_summary.csv",index=False)
    print("\nRUNTIME / QUALITY\n"+s.to_string(index=False))
    print("\nMILP SOLVER AUDIT\n"+solver.to_string(index=False))
    print("\nPARETO SUMMARY\n"+frontier.to_string(index=False))
    (a.output_dir/"analysis_manifest.json").write_text(json.dumps(dict(
        objective_tolerance_kw=TOL, timing="stored end-to-end; independent validation excluded",
        bootstrap="2000 outage-cluster resamples; descriptive selected benchmark, not population inference",
        limitations=["Equal-quality subset is selected post hoc; not time-to-target.",
            "HiGHS status 1 means iteration/time limit; not necessarily time limit.",
            "MILP gap certifies only its current linearized model, not nonlinear restoration.",
            "Full-action scope differs; use common keys, not solver-only speedup.",
            "GPU simulation is classical execution, not hardware quantum advantage.",
            "Per-candidate timestamps absent; no time-to-target estimate."],
        inputs=[str(a.comparison_dir),*[str(x) for x in a.validation]]),indent=2))


if __name__ == "__main__":
    main()
