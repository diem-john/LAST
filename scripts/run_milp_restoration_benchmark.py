"""MILP-only extension of the final matched warm-start campaign.

Run separately so previously completed quantum results need not be regenerated.
"""
import argparse
import itertools
import json
import math
import time
from pathlib import Path

import pandas as pd
import scipy
from grid.accelerated_qubo import build, energy
from grid.joint_restoration import actions, evaluate_joint
from grid.milp_restoration import grid_model, proposals, qubo_model
from grid.multi_action_restoration import evaluate_configuration
from grid.physics_constrained_restoration import solve_physics_constrained
from scripts.run_warm_quantum_restoration import encode, quality

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--states", nargs="+", default=["all"])
    p.add_argument("--profiles", nargs="+", choices=["reference", "strict"],
                   default=["reference", "strict"])
    p.add_argument("--budgets", nargs="+", type=int, default=[2, 4])
    p.add_argument("--seeds", nargs="+", type=int, default=[42, 43, 44],
                   help="Matched repeat labels; HiGHS does not use the QAOA RNG seed.")
    p.add_argument("--methods", nargs="+", choices=["milp_qubo", "milp_grid", "milp_grid_full"],
                   default=["milp_qubo", "milp_grid"])
    p.add_argument("--max-actions", type=int, default=10)
    p.add_argument("--evaluations", type=int, default=10)
    p.add_argument("--time-limit", type=float, default=5.,
                   help="HiGHS time limit per candidate solve, seconds")
    p.add_argument("--output-dir", type=Path, required=True)
    a = p.parse_args()
    if (any(k < 1 or k > 4 for k in a.budgets) or a.max_actions < max(a.budgets)
            or a.evaluations < 1 or a.time_limit <= 0):
        p.error("Require 1<=K<=4, max-actions>=K, evaluations>=1, time-limit>0")
    case = json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    profiles = json.loads((ROOT/"config/electrical_constraints.json").read_text())
    resources = [dict(r, grid_forming=True) for r in
                 json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]]
    states = pd.read_csv(ROOT/"reports/ibtracs/phase_7k/phase_7k_unique_outage_states.csv")
    states = [r for r in states.to_dict("records")
              if "all" in a.states or r["outage_state_id"][-4:] in a.states
              or r["outage_state_id"] in a.states]
    if not states:
        p.error("No matching outage states")
    a.output_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    total = len(states)*len(a.profiles)*len(a.budgets)*len(a.seeds)*len(a.methods)
    for row in states:
        state = row["outage_state_id"]
        failed = json.loads(row["representative_failed_branch_ids"])
        baseline = evaluate_configuration(case, failed)["energized_load_kw"]
        for profile, k in itertools.product(a.profiles, a.budgets):
            limits = profiles[profile]
            start = time.perf_counter()
            base = solve_physics_constrained(case, failed, limits, max_switches=min(2, k))
            if not base["electrical_feasible"]:
                raise RuntimeError(f"No feasible seed: {state} {profile} K={k}")
            initial_actions = ([("close", i) for i in base["closed_tie_ids"]] +
                               [("open", i) for i in base["opened_sectionalizing_ids"]])
            incumbent = evaluate_joint(case, failed, initial_actions, limits, resources, 1, steps=20)
            if incumbent is None:
                raise RuntimeError("Seed failed joint evaluation")
            seed_seconds = time.perf_counter()-start

            if any(method != "milp_grid_full" for method in a.methods):
                start = time.perf_counter()
                shortlist, l, q = build(case, failed, resources, 1, k, a.max_actions,
                                        required=initial_actions)
                m = len(shortlist)
                # Reproduce the shared setup charged in the original benchmark.
                candidates = [c for j in range(min(k, m)+1)
                              for c in itertools.combinations(range(m), j)]
                rank = {c: energy(encode(c, m, k), l, q) for c in candidates}
                setup = time.perf_counter()-start

            for seed, method in itertools.product(a.seeds, a.methods):
                start = time.perf_counter()
                selected = actions(case, failed) if method == "milp_grid_full" else shortlist
                initial = tuple(sorted(selected.index(x) for x in initial_actions))
                m = len(selected)
                if method == "milp_qubo":
                    model, variables = qubo_model(l, q, m, k)
                else:
                    model, variables = grid_model(case, failed, selected, limits, resources, 1, k)
                best, trace, solves = incumbent, [], []
                for c, diagnostic in proposals(model, variables, initial, a.evaluations, a.time_limit):
                    solves.append(diagnostic)
                    if c is None:
                        break
                    solution = evaluate_joint(case, failed, [selected[i] for i in c],
                                              limits, resources, 1, steps=20)
                    improved = solution is not None and quality(solution) > quality(best)
                    if improved:
                        best = solution
                    trace.append(dict(candidate=list(c), feasible=solution is not None,
                                      served_kw=None if solution is None else solution["served_kw"],
                                      best_kw=best["served_kw"], improved=improved))
                elapsed = time.perf_counter()-start
                charged_setup = 0. if method == "milp_grid_full" else setup
                first = next((i+1 for i, x in enumerate(trace)
                              if x["best_kw"] > incumbent["served_kw"]+1e-8), None)
                rows.append(dict(state=state, profile=profile, budget=k, seed=seed, method=method,
                    seed_seconds=seed_seconds, seed_topology_candidates=base["evaluated_configurations"],
                    seed_radial_candidates=base["topological_configurations"], setup_seconds=charged_setup,
                    search_seconds=elapsed, total_seconds=seed_seconds+charged_setup+elapsed,
                    qubits=None, attempts=len(trace), feasible_candidates=sum(x["feasible"] for x in trace),
                    available_candidates=sum(math.comb(m, j) for j in range(min(m, k)+1)),
                    unique_decoded_candidates=None, cardinality_shot_fraction=None, quantum_sample_calls=0,
                    incumbent_kw=incumbent["served_kw"]-baseline, restored_kw=best["served_kw"]-baseline,
                    gain_kw=best["served_kw"]-incumbent["served_kw"],
                    first_improvement_evaluation=first, shortlist=json.dumps(selected),
                    initial_actions=json.dumps(initial_actions), incumbent=json.dumps(incumbent),
                    solution=json.dumps(best), trace=json.dumps(trace),
                    milp_solves=len(solves), milp_optimal_solves=sum(d["status"]==0 for d in solves),
                    milp_time_limit_solves=sum(d["status"]==1 for d in solves),
                    milp_diagnostics=json.dumps(solves, default=str),
                    action_scope="full" if method=="milp_grid_full" else "matched_shortlist"))
                pd.DataFrame(rows).to_csv(a.output_dir/"results.csv", index=False)
                print(f"[{len(rows)}/{total}]", state, profile, k, seed, method,
                      "gain", rows[-1]["gain_kw"], "attempts", len(trace),
                      "seconds", round(elapsed, 3), flush=True)
    (a.output_dir/"manifest.json").write_text(json.dumps(dict(vars(a),
        scipy_version=scipy.__version__, duration_hours=1, dispatch_steps=20,
        seed_method="fresh no-BESS exact <=2 switches then joint dispatch",
        timing="seed, model construction, solver calls and AC evaluation included; independent validation excluded",
        solver="scipy.optimize.milp / HiGHS", seed_semantics="repeat labels, not solver RNG",
        model="QUBO exact linearization; grid lossless LinDistFlow, 16-gon limits, continuous island/dispatch proposals",
        full_scope="different action universe; report separately"), default=str, indent=2))


if __name__ == "__main__":
    main()
