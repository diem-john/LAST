"""Matched candidate-budget benchmark; includes surrogate construction overhead."""
import argparse,json,itertools,time
from pathlib import Path
import numpy as np
import pandas as pd
from grid.accelerated_qubo import build,energy
from grid.accelerated_qaoa import sample
from grid.joint_restoration import evaluate_joint,search
from grid.multi_action_restoration import evaluate_configuration
ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--states",nargs="+",default=["0009","0012","0024","0025","0026"])
    p.add_argument("--profiles",nargs="+",default=["reference","strict"])
    p.add_argument("--budgets",nargs="+",type=int,default=[2,4])
    p.add_argument("--seeds",nargs="+",type=int,default=[42])
    p.add_argument("--max-actions",type=int,default=10)
    p.add_argument("--evaluations",type=int,default=20)
    p.add_argument("--shots",type=int,default=2048)
    p.add_argument("--iterations",type=int,default=60)
    p.add_argument("--depth",type=int,default=1)
    p.add_argument("--target",default="nvidia")
    p.add_argument("--methods",nargs="+",default=["qubo","random","x","xy"])
    p.add_argument("--output-dir",type=Path,required=True)
    a=p.parse_args()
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
        for profile,k,seed in itertools.product(a.profiles,a.budgets,a.seeds):
            t=time.perf_counter()
            selected,l,q=build(case,failed,resources,1,k,a.max_actions)
            setup=time.perf_counter()-t
            m=len(selected);n=len(l)
            candidates=[tuple(c) for j in range(min(k,m)+1) for c in itertools.combinations(range(m),j)]
            def bits(c):
                x=np.zeros(n);x[list(c)]=1;x[m:m+k-len(c)]=1;return x
            for method in a.methods:
                start=time.perf_counter();calls=0;fraction=None
                if method=="qubo":
                    order=sorted(candidates,key=lambda c:energy(bits(c),l,q))
                elif method=="random":
                    order=list(candidates);np.random.default_rng(seed).shuffle(order)
                elif method in ("x","xy","xy_broad"):
                    counts,calls=sample(l,q,k,method,seed,a.shots,a.iterations,a.depth,a.target)
                    fraction=sum(v for s,v in counts.items() if s.count("1")==k)/sum(counts.values())
                    unique={tuple(i for i in range(m) if s[i]=="1") for s in counts if s.count("1")==k}
                    order=sorted(unique,key=lambda c:energy(bits(c),l,q))
                else:raise ValueError(method)
                best=None;feasible=0;attempts=0
                for c in order[:a.evaluations]:
                    attempts+=1
                    x=evaluate_joint(case,failed,[selected[i] for i in c],profiles[profile],resources,1,steps=20)
                    if x is not None:
                        feasible+=1
                        if best is None or x["served_kw"]>best["served_kw"]:best=x
                elapsed=time.perf_counter()-start
                rows.append(dict(state=state,profile=profile,budget=k,seed=seed,method=method,qubits=n,setup_seconds=setup,
                    search_seconds=elapsed,total_seconds=setup+elapsed,attempts=attempts,feasible_candidates=feasible,
                    cardinality_shot_fraction=fraction,quantum_sample_calls=calls,unique_decoded_candidates=len(order),available_candidates=len(candidates),restored_kw=None if best is None else best["served_kw"]-baseline,
                    solution=json.dumps(best)))
                pd.DataFrame(rows).to_csv(a.output_dir/"results.csv",index=False)
                print(state,profile,k,seed,method,rows[-1]["restored_kw"],elapsed,flush=True)
    (a.output_dir/"manifest.json").write_text(json.dumps(vars(a),default=str,indent=2))

if __name__=="__main__":main()
