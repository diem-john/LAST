"""Compare new MILP rows to existing warm-start rows using exact matched keys."""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd

KEY = ["state", "profile", "budget", "seed"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--original", type=Path, required=True)
    p.add_argument("--milp", type=Path, nargs="+", required=True)
    p.add_argument("--validation", type=Path, nargs="+", default=[])
    p.add_argument("--output-dir", type=Path, required=True)
    a = p.parse_args()
    a.output_dir.mkdir(parents=True, exist_ok=True)
    old = pd.read_csv(a.original)
    new = pd.concat([pd.read_csv(f) for f in a.milp], ignore_index=True)
    all_rows = pd.concat([old, new], ignore_index=True)
    if all_rows.duplicated(KEY+["method"]).any():
        raise ValueError("Duplicate method/state/profile/budget/seed rows")
    validation = None
    if a.validation:
        validation = pd.concat([pd.read_csv(f) for f in a.validation], ignore_index=True)
        if validation.duplicated(KEY+["method"]).any():
            raise ValueError("Duplicate validation keys")
        all_rows = all_rows.merge(validation[KEY+["method","passed"]],
                                  on=KEY+["method"], how="left", validate="one_to_one")
    if (all_rows.gain_kw < -1e-7).any():
        raise ValueError("Incumbent degradation detected")
    paired = []
    q = old[old.method=="xy_warm"]
    if q.empty:
        raise ValueError("No xy_warm reference rows")
    for method, g in new.groupby("method"):
        merged = q.merge(g, on=KEY, suffixes=("_quantum","_milp"), validate="one_to_one")
        if len(merged) != len(g):
            raise ValueError(f"Missing quantum match for {method}")
        if not np.allclose(merged.incumbent_kw_quantum, merged.incumbent_kw_milp, atol=1e-6, rtol=0):
            raise ValueError("Incumbent restoration differs")
        for r in merged.itertuples():
            if json.loads(r.initial_actions_quantum) != json.loads(r.initial_actions_milp):
                raise ValueError("Initial physical actions differ")
            if method != "milp_grid_full" and json.loads(r.shortlist_quantum) != json.loads(r.shortlist_milp):
                raise ValueError("Matched action shortlist differs")
        for r in merged.itertuples():
            delta = r.restored_kw_quantum-r.restored_kw_milp
            paired.append(dict(**{key:getattr(r,key) for key in KEY}, method=method,
                               quantum_kw=r.restored_kw_quantum, milp_kw=r.restored_kw_milp,
                               quantum_minus_milp_kw=delta,
                               quantum_seconds=r.total_seconds_quantum, milp_seconds=r.total_seconds_milp,
                               quantum_attempts=r.attempts_quantum, milp_attempts=r.attempts_milp,
                               outcome="tie" if abs(delta)<=1e-6 else ("win" if delta>0 else "loss")))
    pairs = pd.DataFrame(paired)
    pairs.to_csv(a.output_dir/"paired_results.csv", index=False)
    summaries = []
    for method,g in pairs.groupby("method"):
        summaries.append(dict(method=method, pairs=len(g),
            quantum_wins=int((g.outcome=="win").sum()), ties=int((g.outcome=="tie").sum()),
            quantum_losses=int((g.outcome=="loss").sum()),
            mean_quantum_minus_milp_kw=g.quantum_minus_milp_kw.mean(),
            mean_quantum_seconds=g.quantum_seconds.mean(), mean_milp_seconds=g.milp_seconds.mean(),
            quantum_runtime_over_milp=g.quantum_seconds.mean()/g.milp_seconds.mean(),
            mean_quantum_attempts=g.quantum_attempts.mean(), mean_milp_attempts=g.milp_attempts.mean()))
    pd.DataFrame(summaries).to_csv(a.output_dir/"paired_summary.csv", index=False)
    summary = []
    for (method,profile,budget),g in all_rows.groupby(["method","profile","budget"]):
        entry = dict(method=method,profile=profile,budget=budget,runs=len(g),
                     mean_incumbent_kw=g.incumbent_kw.mean(),mean_restored_kw=g.restored_kw.mean(),
                     mean_gain_kw=g.gain_kw.mean(),improved_runs=int((g.gain_kw>1e-6).sum()),
                     mean_total_seconds=g.total_seconds.mean(),attempts=g.attempts.sum(),
                     feasible_candidates=g.feasible_candidates.sum(),
                     candidate_feasibility=g.feasible_candidates.sum()/g.attempts.sum() if g.attempts.sum() else np.nan)
        if validation is not None:
            entry.update(validation_records=int(g.passed.notna().sum()),
                         validation_passes=int(g.passed.eq(True).sum()))
        summary.append(entry)
    pd.DataFrame(summary).to_csv(a.output_dir/"method_summary.csv", index=False)
    all_rows.to_csv(a.output_dir/"combined_results.csv", index=False)
    print(pd.DataFrame(summaries).to_string(index=False))


if __name__ == "__main__":
    main()
