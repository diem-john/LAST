"""Matched QIQA ablations and candidate-level runtime profiling.
Run from repository root with PYTHONPATH=.  Never overwrites prior results.
"""
import argparse
import itertools
import json
import os
import platform
import subprocess
import time
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path
from grid.qiqa_progress import progress_bar
import numpy as np
import pandas as pd
from grid.accelerated_qubo import build, energy
from grid.qiqa_controlled_qaoa import sample_controlled, decode_rank
from grid.joint_restoration import evaluate_joint
from grid.multi_action_restoration import evaluate_configuration
from grid.physics_constrained_restoration import solve_physics_constrained
from scripts.run_warm_quantum_restoration import encode

ROOT=Path(__file__).resolve().parents[1]


def command(args):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT, timeout=15).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)


def environment(target):
    packages={}
    for p in ("cudaq","cuda-quantum","numpy","scipy","highspy","pandas","pandapower"):
        try: packages[p]=version(p)
        except PackageNotFoundError: packages[p]=None
    # SciPy bundles HiGHS; a separately installed highspy may differ.
    return dict(platform=platform.platform(),python=platform.python_version(),
        cpu=command(["lscpu"]),memory=command(["free","-b"]),
        gpu=command(["nvidia-smi","--query-gpu=index,name,driver_version,memory.total","--format=csv"]),
        cuda_toolkit=command(["nvcc","--version"]),nvidia_smi=command(["nvidia-smi"]),
        git_commit=command(["git","rev-parse","HEAD"]),packages=packages,target=target,
        process_cpu_affinity=sorted(os.sched_getaffinity(0)) if hasattr(os,"sched_getaffinity") else None,
        threads={k:os.environ.get(k) for k in ("OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS",
                    "CUDA_VISIBLE_DEVICES","NUMEXPR_NUM_THREADS")})


def variants(suite, depths, scales):
    if suite=="controlled":
        return [(mix,init,d,1.) for d in depths for mix,init in
                [("x","uniform"),("x","broad"),("complete","broad")]]
    if suite=="penalty":
        return [("x","uniform",d,s) for d in depths for s in scales]
    if suite=="sb":
        return [("sb","independent",1,s) for s in scales]
    if suite=="warm":
        return [(mix,"warm",d,1.) for d in depths for mix in ("complete","ring")]
    raise ValueError(suite)


def summarize(frame, strata=False):
    frame=frame.copy()
    for col in ("restored_kw","gain_kw","quantum_seconds"):
        frame[col]=pd.to_numeric(frame[col],errors="raise")
    keys=(["profile","budget"] if strata else [])+["mixer","initialization","depth","penalty_scale"]
    data=frame.groupby(keys,dropna=False).agg(
        trials=("state","size"),
        valid_shot_mean=("cardinality_shot_fraction","mean"),
        valid_shots=("valid_shots","sum"), final_shots=("shots","sum"),
        attempts=("attempts","sum"), feasible_candidates=("feasible_candidates","sum"),
        solved_trials=("restored_kw","count"),
        mean_restored_kw=("restored_kw","mean"), mean_gain_kw=("gain_kw","mean"),
        mean_seconds=("total_seconds","mean"),
        mean_quantum_seconds=("quantum_seconds","mean"),
        mean_eval_seconds=("evaluation_seconds","mean"),
        mean_overlap=("top_b_jaccard","mean"),
        optimum_seen_rate=("surrogate_optimum_seen","mean")).reset_index()
    if "solver_seconds" in frame:
        solver=frame.groupby(keys,dropna=False).solver_seconds.mean().rename("mean_solver_seconds").reset_index()
        data=data.merge(solver,on=keys,validate="one_to_one")
    data["valid_shot_rate"]=data.valid_shots/data.final_shots
    data["electrical_candidate_rate"]=data.feasible_candidates/data.attempts.replace(0,np.nan)
    return data


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--suite",choices=["controlled","penalty","warm","sb"],default="controlled")
    p.add_argument("--states",nargs="+",default=["all"])
    p.add_argument("--profiles",nargs="+",choices=["reference","strict"],default=["reference","strict"])
    p.add_argument("--budgets",nargs="+",type=int,default=[2,4])
    p.add_argument("--seeds",nargs="+",type=int,default=[42,43,44])
    p.add_argument("--depths",nargs="+",type=int,default=[1,2])
    p.add_argument("--penalty-scales",nargs="+",type=float,default=[.1,.25,.5,1.,2.])
    p.add_argument("--max-actions",type=int,default=10)
    p.add_argument("--evaluations",type=int,default=None)
    p.add_argument("--shots",type=int,default=2048)
    p.add_argument("--iterations",type=int,default=60)
    p.add_argument("--target",default="nvidia")
    p.add_argument("--output-dir",type=Path,required=True)
    p.add_argument("--sb-steps",type=int,default=100)
    p.add_argument('--no-progress',action='store_true',help='Disable tqdm and retain per-record logging')
    a=p.parse_args()
    if a.evaluations is None: a.evaluations=10 if a.suite in ("warm","sb") else 20
    if min(a.budgets)<1 or max(a.budgets)>4 or a.max_actions<max(a.budgets) or min(a.depths)<1 or a.iterations<2*max(a.depths)+2 or min(a.penalty_scales)<=0 or a.evaluations<1 or a.shots<1 or a.sb_steps<1:
        p.error("Invalid switching, optimizer or sampling configuration")
    out=a.output_dir
    out.mkdir(parents=True,exist_ok=True)
    if (out/"results.csv").exists() or (out/"manifest.json").exists():
        p.error("Output exists; choose a fresh directory to preserve prior results")
    case=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    profiles=json.loads((ROOT/"config/electrical_constraints.json").read_text())
    resources=[dict(r,grid_forming=True) for r in json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]]
    states=pd.read_csv(ROOT/"reports/ibtracs/phase_7k/phase_7k_unique_outage_states.csv").to_dict("records")
    states=[r for r in states if "all" in a.states or str(r["outage_state_id"])[-4:] in a.states]
    if not states: p.error("No requested states matched")
    if "all" not in a.states and set(a.states)-{str(r["outage_state_id"])[-4:] for r in states}:
        p.error("At least one requested state was not found")
    configs=variants(a.suite,a.depths,a.penalty_scales)
    expected=len(states)*len(a.profiles)*len(a.budgets)*len(a.seeds)*len(configs)
    manifest=dict(vars(a),status="running",expected_trials=expected,environment=environment(a.target),
        timing="Shared seed and setup (including exhaustive diagnostic rank enumeration) charged to each method. QUBO build and rank enumeration also timed separately. Optimization includes objective sampling. First sample may include compilation; no separate native compile timing claimed.",
        note="Penalty sweep is sensitivity, not held-out tuned evaluation. Gate counts source-level, not transpiled. Surrogate optimum is not AC optimum. For SB, shots means terminal agents, not quantum shots; solver_seconds is CPU SB runtime, quantum_seconds is empty. SB uses independent initial particles and shared retained electrical incumbent.")
    def write_manifest():
        (out/"manifest.json").write_text(json.dumps(manifest,default=str,indent=2))
    write_manifest()
    # Warm up and verify register bit order before measured trials.
    if a.suite!="sb":
        import cudaq
        cudaq.set_target(a.target)
        kernel=cudaq.make_kernel()
        qubits=kernel.qalloc(4)
        kernel.x(qubits[0]);kernel.x(qubits[2]);kernel.mz(qubits)
        if set(cudaq.sample(kernel,shots_count=16))!={"1010"}:
            raise RuntimeError("Unexpected CUDA-Q bit ordering")
    rows=[]
    overall=progress_bar(expected,f"{a.suite} benchmark",enabled=not a.no_progress,position=0,unit="record",leave=True)
    for row in states:
        state=str(row["outage_state_id"])
        failed=json.loads(row["representative_failed_branch_ids"])
        baseline=evaluate_configuration(case,failed)["energized_load_kw"]
        for profile,k in itertools.product(a.profiles,a.budgets):
            overall.set_postfix_str(f"{state} {profile} K={k}: preparing incumbent",refresh=True)
            limits=profiles[profile]
            start=time.perf_counter()
            initial_actions=[]
            incumbent=None
            if a.suite in ("warm","sb"):
                base=solve_physics_constrained(case,failed,limits,max_switches=min(2,k))
                if not base["electrical_feasible"]: raise RuntimeError(f"No feasible seed: {state} {profile} K={k}")
                initial_actions=[("close",i) for i in base["closed_tie_ids"]]+[("open",i) for i in base["opened_sectionalizing_ids"]]
                incumbent=evaluate_joint(case,failed,initial_actions,limits,resources,1,steps=20)
                if incumbent is None: raise RuntimeError("Seed failed joint evaluation")
            seed_seconds=time.perf_counter()-start if incumbent is not None else 0.
            start=time.perf_counter()
            overall.set_postfix_str(f"{state} {profile} K={k}: building QUBO",refresh=True)
            selected,l,q=build(case,failed,resources,1,k,a.max_actions,required=initial_actions)
            qubo_build_seconds=time.perf_counter()-start
            diagnostic_start=time.perf_counter()
            m=len(selected)
            initial=tuple(sorted(selected.index(x) for x in initial_actions))
            candidates=[c for j in range(min(k,m)+1) for c in itertools.combinations(range(m),j)]
            rank={c:energy(encode(c,m,k),l,q) for c in candidates}
            optimum=min(rank.values())
            classical_order=sorted((c for c in candidates if incumbent is None or c!=initial),key=lambda c:(rank[c],c))
            classical_top=classical_order[:a.evaluations]
            diagnostic_rank_seconds=time.perf_counter()-diagnostic_start
            setup=time.perf_counter()-start
            for seed,(mix,init,d,scale) in itertools.product(a.seeds,configs):
                overall.set_postfix_str(f"{state} {profile} K={k} {mix}/{init} seed={seed} p={d} scale={scale}",refresh=True)
                start=time.perf_counter()
                if mix=="sb":
                    from grid.qiqa_simulated_bifurcation import sample_sb
                    counts=sample_sb(l,q,k,seed,agents=a.shots,steps=a.sb_steps,scale=scale,progress=not a.no_progress)
                    stats=dict(sb_agents=a.shots,sb_steps=a.sb_steps,quantum_sample_calls=0)
                else:
                    counts,stats=sample_controlled(l,q,k,mix,init,seed,a.shots,a.iterations,d,a.target,scale,
                          initial_bits=encode(initial,m,k).tolist() if init=="warm" else None,progress=not a.no_progress)
                quantum_seconds=time.perf_counter()-start
                start=time.perf_counter()
                fraction,order=decode_rank(counts,m,k,rank)
                proposals=[c for c in order if incumbent is None or c!=initial][:a.evaluations]
                shared=set(proposals)&set(classical_top)
                union=set(proposals)|set(classical_top)
                decode_seconds=time.perf_counter()-start
                best=incumbent
                trace=[]
                start=time.perf_counter()
                with progress_bar(len(proposals),f"{mix} electrical checks",enabled=not a.no_progress,position=2,unit="candidate") as bar:
                    for c in proposals:
                        x=evaluate_joint(case,failed,[selected[i] for i in c],limits,resources,1,steps=20)
                        if x is not None and (best is None or (x["served_kw"],-len(x["actions"]))>(best["served_kw"],-len(best["actions"]))):
                            best=x
                        trace.append(dict(candidate=list(c),feasible=x is not None,
                              served_kw=None if x is None else x["served_kw"],
                              best_kw=None if best is None else best["served_kw"]))
                        bar.update()
                eval_seconds=time.perf_counter()-start
                rows.append(dict(state=state,profile=profile,budget=k,seed=seed,mixer=mix,initialization=init,
                    depth=d,penalty_scale=scale,shots=a.shots,qubits=m+k,seed_seconds=seed_seconds,setup_seconds=setup,
                    qubo_build_seconds=qubo_build_seconds,diagnostic_rank_seconds=diagnostic_rank_seconds,
                    quantum_seconds=quantum_seconds if mix!="sb" else None,solver_seconds=quantum_seconds,decode_seconds=decode_seconds,evaluation_seconds=eval_seconds,
                    total_seconds=seed_seconds+setup+quantum_seconds+decode_seconds+eval_seconds,
                    cardinality_shot_fraction=fraction,valid_shots=sum(v for s,v in counts.items() if s.count("1")==k),
                    available_candidates=len(candidates),unique_decoded_candidates=len(order),
                    surrogate_optimum_seen=any(abs(rank[c]-optimum)<=1e-10 for c in order),
                    top_b_jaccard=len(shared)/len(union) if union else 1.,
                    top_b_overlap=len(shared),quantum_only_top_b=len(set(proposals)-set(classical_top)),
                    attempts=len(trace),feasible_candidates=sum(x["feasible"] for x in trace),
                    incumbent_kw=None if incumbent is None else incumbent["served_kw"]-baseline,
                    restored_kw=None if best is None else best["served_kw"]-baseline,
                    gain_kw=None if incumbent is None else best["served_kw"]-incumbent["served_kw"],
                    shortlist=json.dumps(selected),initial_actions=json.dumps(initial_actions),
                    classical_top_b=json.dumps(classical_top),quantum_top_b=json.dumps(proposals),
                    decoded_candidates=json.dumps(order),trace=json.dumps(trace),solution=json.dumps(best),
                    **{key:json.dumps(v) if isinstance(v,list) else v for key,v in stats.items()}))
                frame=pd.DataFrame(rows)
                frame.to_csv(out/"results.tmp",index=False)
                (out/"results.tmp").replace(out/"results.csv")
                overall.update()
                if a.no_progress: print(f"{len(rows)}/{expected} {state} {profile} K={k} seed={seed} {mix}/{init} p={d} scale={scale} valid={fraction:.3f}",flush=True)
    overall.close()
    summarize(pd.DataFrame(rows)).to_csv(out/"summary.csv",index=False)
    summarize(pd.DataFrame(rows),strata=True).to_csv(out/"summary_by_stratum.csv",index=False)
    manifest.update(status="complete",completed_trials=len(rows))
    write_manifest()


if __name__=="__main__":
    main()
