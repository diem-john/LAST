"""Fixed-angle noisy execution on representative restoration instances."""
import argparse, itertools, json, time, os
from pathlib import Path
from grid.qiqa_progress import progress_bar
import pandas as pd
from grid.accelerated_qubo import build, energy
from grid.qiqa_controlled_qaoa import sample_controlled, decode_rank
from grid.joint_restoration import evaluate_joint
from grid.physics_constrained_restoration import solve_physics_constrained
from grid.multi_action_restoration import evaluate_configuration
from scripts.run_warm_quantum_restoration import encode, quality
from scripts.run_qiqa_controlled_benchmark import environment
ROOT=Path(__file__).resolve().parents[1]


def noise_smoke(target, progress=False):
    if target in ("torch-cuda","torch-cpu"):
        from grid.qiqa_torch_trajectories import smoke
        with progress_bar(1,f"Statevector channel checks: {target}",enabled=progress,unit="check",leave=True) as bar:
            smoke("cuda" if target=="torch-cuda" else "cpu")
            bar.update()
        return
    import cudaq
    cudaq.set_target(target)
    cudaq.set_random_seed(42)
    with progress_bar(4,f"Noise backend checks: {target}",enabled=progress,unit="check",leave=True) as bar:
        # Verify bit order and nontrivial channel activation at interior probabilities.
        kernel=cudaq.make_kernel()
        q=kernel.qalloc(2)
        kernel.x(q[0]);kernel.mz(q)
        bar.set_postfix_str("single-qubit bit order",refresh=True)
        assert set(cudaq.sample(kernel,shots_count=32))=={"10"}
        bar.update()
        bar.set_postfix_str("amplitude damping",refresh=True)
        model=cudaq.NoiseModel()
        model.add_all_qubit_channel("x",cudaq.AmplitudeDampingChannel(.5))
        try:
            damped=cudaq.sample(kernel,shots_count=256,noise_model=model)
        except ValueError as exc:
            raise RuntimeError(f"Noisy backend {target} failed; CUDAQ_BATCH_SIZE={os.environ.get('CUDAQ_BATCH_SIZE')}. Test tensornet-mps or density-matrix-cpu in a fresh process.") from exc
        assert set(damped)=={"00","10"}, "Amplitude damping inactive or invalid bit order"
        assert .30<=damped.count("00")/256<=.70, "Amplitude damping inconsistent with p=0.5"
        bar.update()
        bar.set_postfix_str("controlled-X bit order",refresh=True)
        kernel=cudaq.make_kernel()
        q=kernel.qalloc(2)
        kernel.x(q[0]);kernel.cx(q[0],q[1]);kernel.mz(q)
        assert set(cudaq.sample(kernel,shots_count=32))=={"11"}
        bar.update()
        bar.set_postfix_str("controlled-X depolarization",refresh=True)
        model=cudaq.NoiseModel()
        model.add_all_qubit_channel("x",cudaq.Depolarization2(.5),1)
        counts=cudaq.sample(kernel,shots_count=128,noise_model=model)
        assert len(set(counts))>1 and .10<=1-counts.count("11")/128<=.80, "Controlled-X depolarization inactive or inconsistent"
        bar.update()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--states",nargs="+",default=["0009","0012","0024"])
    p.add_argument("--profiles",nargs="+",choices=["reference","strict"],default=["reference"])
    p.add_argument("--budgets",nargs="+",type=int,default=[2])
    p.add_argument("--seeds",nargs="+",type=int,default=[42,43,44])
    p.add_argument("--mixers",nargs="+",choices=["complete","ring"],default=["complete","ring"])
    p.add_argument("--rates",nargs="+",type=float,default=[.0001,.001,.005,.01])
    p.add_argument("--shots",type=int,default=2048)
    p.add_argument("--noise-shots",type=int,default=512)
    p.add_argument("--iterations",type=int,default=60)
    p.add_argument("--evaluations",type=int,default=10)
    p.add_argument("--target",default="nvidia",help="Ideal optimization backend")
    p.add_argument("--noise-target",choices=["nvidia","tensornet-mps","density-matrix-cpu","torch-cuda","torch-cpu"],default=None,help="Fixed-angle execution backend (including zero-error baseline)")
    p.add_argument("--output-dir",type=Path,required=True)
    p.add_argument('--noise-chunk-size',type=int,default=16,help='Completed noisy shots per progress update; use the full noise shot count for a single call')
    p.add_argument('--no-progress',action='store_true',help='Disable tqdm displays without changing shot batching')
    p.add_argument('--trajectory-precision',choices=['float32','float64'],default='float32')
    a=p.parse_args()
    if any(not 0<r<1 for r in a.rates) or a.noise_shots<1 or a.noise_chunk_size<1 or any(k not in (2,4) for k in a.budgets):
        p.error("Invalid noise probabilities, shot count or switching budget")
    out=a.output_dir
    out.mkdir(parents=True,exist_ok=True)
    if (out/"manifest.json").exists() or (out/"results.csv").exists():
        p.error("Use fresh output directory")
    # Set before CUDA-Q import. Override explicitly to test batched execution.
    a.noise_target=a.noise_target or a.target
    if a.noise_target=="nvidia": os.environ.setdefault("CUDAQ_BATCH_SIZE","1")
    print(f'Checking noise channels on {a.noise_target}...',flush=True)
    noise_smoke(a.noise_target,progress=not a.no_progress)
    print('Noise channel checks passed; loading restoration data...',flush=True)
    case=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    profiles=json.loads((ROOT/"config/electrical_constraints.json").read_text())
    resources=[dict(r,grid_forming=True) for r in json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]]
    states=pd.read_csv(ROOT/"reports/ibtracs/phase_7k/phase_7k_unique_outage_states.csv").to_dict("records")
    states=[r for r in states if str(r["outage_state_id"])[-4:] in a.states or "all" in a.states]
    if not states or ("all" not in a.states and set(a.states)-{str(r["outage_state_id"])[-4:] for r in states}):
        p.error("Missing requested state")
    rates=list(itertools.product(["depolarization2","amplitude_damping"],a.rates))
    expected=len(states)*len(a.profiles)*len(a.budgets)*len(a.seeds)*len(a.mixers)*(1+len(rates))
    trajectory_environment={}
    if a.noise_target.startswith("torch-"):
        import torch
        trajectory_environment=dict(torch_version=torch.__version__,torch_cuda_version=torch.version.cuda,
            device=torch.cuda.get_device_name() if a.noise_target=="torch-cuda" else "CPU",
            precision=a.trajectory_precision,torch_threads=torch.get_num_threads())
    manifest=dict(vars(a),status="running",expected_trials=expected,completed_trials=0,environment=environment(a.target),
        trajectory_environment=trajectory_environment,
        trajectory_batch_size=os.environ.get("CUDAQ_BATCH_SIZE"),
        shot_batching="Noisy shots submitted in chunks, without explicit reseeding between chunks; zero-error reference remains one call. Timing includes sampling calls and progress reporting overhead.",
        optimization_target=a.target,execution_target=a.noise_target,
        backend_note="Same fixed-angle execution backend for both architectures and all error rates; sample time is simulator time, not hardware latency.",
        channels={"depolarization2":"after every CX (two-qubit Kraus channel)",
                  "amplitude_damping":"after H, RX and uncontrolled X only; no idle/readout noise"},
        protocol="p=1 ideal optimization once per key and mixer; resample fixed optimized angles with noise; no noisy retraining; all reported final runs use noise_shots (including zero-error baseline); sampled candidates deduplicated and incumbent retained")
    def save_manifest():
        (out/"manifest.tmp").write_text(json.dumps(manifest,indent=2,default=str))
        (out/"manifest.tmp").replace(out/"manifest.json")
    save_manifest()
    rows=[]
    overall=progress_bar(expected,"Noise benchmark records",enabled=not a.no_progress,position=0,unit="record",leave=True)
    for row in states:
        state=str(row["outage_state_id"])
        failed=json.loads(row["representative_failed_branch_ids"])
        baseline=evaluate_configuration(case,failed)["energized_load_kw"]
        for profile,k in itertools.product(a.profiles,a.budgets):
            overall.set_postfix_str(f"{state} {profile} K={k}: electrical seed",refresh=True)
            limits=profiles[profile]
            base=solve_physics_constrained(case,failed,limits,max_switches=min(2,k))
            initial_actions=[("close",i) for i in base["closed_tie_ids"]]+[("open",i) for i in base["opened_sectionalizing_ids"]]
            incumbent=evaluate_joint(case,failed,initial_actions,limits,resources,1,steps=20)
            if incumbent is None: raise RuntimeError("No feasible incumbent")
            overall.set_postfix_str(f"{state} {profile} K={k}: QUBO construction",refresh=True)
            selected,l,q=build(case,failed,resources,1,k,10,required=initial_actions)
            m=len(selected)
            initial=tuple(sorted(selected.index(x) for x in initial_actions))
            rank={c:energy(encode(c,m,k),l,q) for j in range(min(k,m)+1) for c in itertools.combinations(range(m),j)}
            optimum=min(rank.values())
            for seed,mix in itertools.product(a.seeds,a.mixers):
                # Same 512-shot baseline as noisy runs: zero depolarization
                # channel is explicitly sampled with the same fixed parameters.
                overall.set_postfix_str(f"{state} {profile} K={k} {mix} seed={seed}: optimize/sample",refresh=True)
                def save_condition(record,optimized_angles,source_2q_gates):
                    counts=record["counts"]
                    fraction,order=decode_rank(counts,m,k,rank)
                    proposals=[c for c in order if c!=initial][:a.evaluations]
                    best=incumbent;feasible=0
                    with progress_bar(len(proposals),f"{mix} {record['model']} p={record['rate']:g} electrical",
                                      enabled=not a.no_progress,position=2,unit="candidate") as bar:
                        for c in proposals:
                            x=evaluate_joint(case,failed,[selected[i] for i in c],limits,resources,1,steps=20)
                            if x is not None:
                                feasible+=1
                                if quality(x)>quality(best): best=x
                            bar.update()
                    rows.append(dict(state=state,profile=profile,budget=k,seed=seed,mixer=mix,
                        optimization_target=a.target,execution_target=record["execution_target"],
                        noise_model="ideal" if record["rate"]==0 else record["model"],rate=record["rate"],
                        shots=sum(counts.values()),valid_shots=sum(v for s,v in counts.items() if s.count("1")==k),
                        cardinality_shot_fraction=fraction,unique_candidates=len(order),
                        surrogate_optimum_seen=any(abs(rank[c]-optimum)<=1e-10 for c in order),
                        attempts=len(proposals),feasible_candidates=feasible,
                        restored_kw=best["served_kw"]-baseline,gain_kw=best["served_kw"]-incumbent["served_kw"],
                        sample_seconds=record["seconds"],sample_batches=record["sample_batches"],source_2q_gates=source_2q_gates,
                        optimized_angles=json.dumps(optimized_angles),solution=json.dumps(best)))
                    frame=pd.DataFrame(rows);frame.to_csv(out/"results.tmp",index=False)
                    (out/"results.tmp").replace(out/"results.csv")
                    manifest["completed_trials"]=len(rows)
                    save_manifest()
                    overall.update()
                    overall.set_postfix_str(f"{state} {mix} {record['model']} p={record['rate']:g} valid={fraction:.3f}",refresh=True)
                    if a.no_progress: print(f"{len(rows)}/{expected} {state} {mix} {record['model']} {record['rate']} valid={fraction:.3f}",flush=True)
                sample_controlled(l,q,k,mix,"warm",seed,a.shots,a.iterations,1,a.target,1.,
                    initial_bits=encode(initial,m,k).tolist(),
                    noise_rates=[("depolarization2",0.)]+rates,noise_shots=a.noise_shots,noise_target=a.noise_target,
                    progress=not a.no_progress,noise_chunk_size=a.noise_chunk_size,
                    trajectory_precision=a.trajectory_precision,noise_callback=save_condition)
    overall.close()
    frame=pd.DataFrame(rows)
    s=frame.groupby(["mixer","noise_model","rate"]).agg(trials=("state","size"),
       shots=("shots","sum"),valid_shots=("valid_shots","sum"),attempts=("attempts","sum"),
       feasible_candidates=("feasible_candidates","sum"),optimum_seen_rate=("surrogate_optimum_seen","mean"),
       mean_restored_kw=("restored_kw","mean"),mean_gain_kw=("gain_kw","mean"),
       mean_sample_seconds=("sample_seconds","mean")).reset_index()
    s["valid_shot_rate"]=s.valid_shots/s.shots
    s["electrical_candidate_rate"]=s.feasible_candidates/s.attempts.replace(0,float("nan"))
    s.to_csv(out/"summary.csv",index=False)
    manifest.update(status="complete",completed_trials=len(rows))
    save_manifest()


if __name__=="__main__":
    main()
