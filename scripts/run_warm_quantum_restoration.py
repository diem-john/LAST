"""Matched warm-start refinement benchmark; all methods retain the same incumbent."""
import argparse,itertools,json,time
from pathlib import Path
import numpy as np
import pandas as pd
from grid.accelerated_qubo import build,energy
from grid.accelerated_qaoa import sample
from grid.joint_restoration import evaluate_joint
from grid.physics_constrained_restoration import solve_physics_constrained
from grid.multi_action_restoration import evaluate_configuration
ROOT=Path(__file__).resolve().parents[1]

def encode(c,m,k):
    x=np.zeros(m+k,dtype=int)
    x[list(c)]=1
    x[m:m+k-len(c)]=1
    return x

def quality(x):
    return (x["served_kw"],-len(x["actions"]))

def refine(candidates,initial,incumbent,evaluate,rank,method,budget,seed,quantum_order=None):
    """Count unique additional evaluator calls, excluding the already paid seed."""
    rng=np.random.default_rng(seed)
    remaining=set(candidates)-{initial}
    best=incumbent
    current=initial
    trace=[]
    if method=="qubo":
        order=sorted(remaining,key=lambda c:(rank[c],c))
    elif method=="random":
        order=sorted(remaining);rng.shuffle(order)
    elif method=="xy_warm":
        order=[c for c in quantum_order if c in remaining]
    elif method!="greedy":
        raise ValueError(method)
    while remaining and len(trace)<budget:
        if method=="greedy":
            # Add/drop/swap neighborhood; expand only when exhausted.
            near=[c for c in remaining if len(set(c)^set(current))<=2]
            pool=near or list(remaining)
            c=min(pool,key=lambda c:(rank[c],c))
        else:
            if not order:break
            c=order.pop(0)
        remaining.remove(c)
        x=evaluate(c)
        improved=x is not None and quality(x)>quality(best)
        if improved:
            best=x;current=c
        trace.append(dict(candidate=list(c),feasible=x is not None,
            served_kw=None if x is None else x["served_kw"],
            best_kw=best["served_kw"],improved=improved))
    return best,trace

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--states",nargs="+",default=["all"])
    p.add_argument("--profiles",nargs="+",choices=["reference","strict"],default=["reference","strict"])
    p.add_argument("--budgets",nargs="+",type=int,default=[2,4])
    p.add_argument("--seeds",nargs="+",type=int,default=[42,43,44])
    p.add_argument("--methods",nargs="+",choices=["qubo","random","greedy","xy_warm"],default=["qubo","random","greedy","xy_warm"])
    p.add_argument("--max-actions",type=int,default=10)
    p.add_argument("--evaluations",type=int,default=10)
    p.add_argument("--shots",type=int,default=2048)
    p.add_argument("--iterations",type=int,default=60)
    p.add_argument("--depth",type=int,default=1)
    p.add_argument("--target",default="nvidia")
    p.add_argument("--output-dir",type=Path,required=True)
    a=p.parse_args()
    if any(k<1 or k>4 for k in a.budgets) or a.max_actions<max(a.budgets) or a.evaluations<1:
        p.error("Require 1<=K<=4, max-actions>=K, evaluations>=1")
    case=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    profiles=json.loads((ROOT/"config/electrical_constraints.json").read_text())
    resources=[dict(r,grid_forming=True) for r in json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]]
    states=pd.read_csv(ROOT/"reports/ibtracs/phase_7k/phase_7k_unique_outage_states.csv")
    a.output_dir.mkdir(parents=True,exist_ok=True)
    rows=[]
    for row in states.to_dict("records"):
        state=row["outage_state_id"]
        if "all" not in a.states and state[-4:] not in a.states:continue
        failed=json.loads(row["representative_failed_branch_ids"])
        baseline=evaluate_configuration(case,failed)["energized_load_kw"]
        for profile,k in itertools.product(a.profiles,a.budgets):
            limits=profiles[profile]
            start=time.perf_counter()
            # Fresh inexpensive electrical seed, not the previously optimized joint solution.
            base=solve_physics_constrained(case,failed,limits,max_switches=min(2,k))
            if not base["electrical_feasible"]:
                raise RuntimeError(f"No feasible seed: {state} {profile} K={k}")
            initial_actions=[("close",i) for i in base["closed_tie_ids"]]+[("open",i) for i in base["opened_sectionalizing_ids"]]
            incumbent=evaluate_joint(case,failed,initial_actions,limits,resources,1,steps=20)
            if incumbent is None:raise RuntimeError("Seed failed joint evaluation")
            seed_seconds=time.perf_counter()-start
            start=time.perf_counter()
            selected,l,q=build(case,failed,resources,1,k,a.max_actions,required=initial_actions)
            m=len(selected)
            initial=tuple(sorted(selected.index(x) for x in initial_actions))
            candidates=[c for j in range(min(k,m)+1) for c in itertools.combinations(range(m),j)]
            rank={c:energy(encode(c,m,k),l,q) for c in candidates}
            setup=time.perf_counter()-start
            def evaluate(c):
                return evaluate_joint(case,failed,[selected[i] for i in c],limits,resources,1,steps=20)
            for seed,method in itertools.product(a.seeds,a.methods):
                start=time.perf_counter()
                fraction=None;calls=0;order=None;coverage=None
                if method=="xy_warm":
                    counts,calls=sample(l,q,k,method,seed,a.shots,a.iterations,a.depth,a.target,
                                        initial_bits=encode(initial,m,k).tolist())
                    if sum(counts.values())!=a.shots or any(len(s)!=m+k or set(s)-{"0","1"} for s in counts):
                        raise RuntimeError("Unexpected quantum sample result")
                    fraction=sum(v for s,v in counts.items() if s.count("1")==k)/sum(counts.values())
                    unique={tuple(i for i in range(m) if s[i]=="1") for s in counts if s.count("1")==k}
                    coverage=len(unique)
                    order=sorted(unique-{initial},key=lambda c:(rank[c],c))
                best,trace=refine(candidates,initial,incumbent,evaluate,rank,method,a.evaluations,seed,order)
                elapsed=time.perf_counter()-start
                gain=best["served_kw"]-incumbent["served_kw"]
                first=next((i+1 for i,x in enumerate(trace) if x["best_kw"]>incumbent["served_kw"]+1e-8),None)
                rows.append(dict(state=state,profile=profile,budget=k,seed=seed,method=method,
                    seed_seconds=seed_seconds,seed_topology_candidates=base["evaluated_configurations"],
                    seed_radial_candidates=base["topological_configurations"],setup_seconds=setup,
                    search_seconds=elapsed,total_seconds=seed_seconds+setup+elapsed,qubits=m+k,
                    attempts=len(trace),feasible_candidates=sum(x["feasible"] for x in trace),
                    available_candidates=len(candidates),unique_decoded_candidates=coverage,
                    cardinality_shot_fraction=fraction,quantum_sample_calls=calls,
                    incumbent_kw=incumbent["served_kw"]-baseline,restored_kw=best["served_kw"]-baseline,
                    gain_kw=gain,first_improvement_evaluation=first,
                    shortlist=json.dumps(selected),initial_actions=json.dumps(initial_actions),
                    incumbent=json.dumps(incumbent),solution=json.dumps(best),trace=json.dumps(trace)))
                pd.DataFrame(rows).to_csv(a.output_dir/"results.csv",index=False)
                print(state,profile,k,seed,method,"gain",gain,"attempts",len(trace),"seconds",elapsed,flush=True)
    (a.output_dir/"manifest.json").write_text(json.dumps(dict(vars(a),duration_hours=1,dispatch_steps=20,
        seed_method="fresh no-BESS exact <=2 switches then joint dispatch",
        timing="seed and shared setup charged to each method; validation excluded"),default=str,indent=2))

if __name__=="__main__":main()
