"""Controlled QIQA ablations; original accelerated_qaoa remains unchanged."""
import time
from collections import Counter
from grid.qiqa_progress import progress_bar, shot_batches
from itertools import combinations
import numpy as np
from scipy.optimize import minimize
from grid.accelerated_qubo import energy, ising


def penalty_strength(l, q):
    return float(1 + 2 * (np.abs(l).sum() + np.abs(q).sum()))


def penalized(l, q, k, scale):
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("Penalty scale must be positive and finite")
    rho = scale * penalty_strength(l, q)
    return l + rho * (1 - 2*k), q + np.triu(np.full(q.shape, 2*rho), 1)


def edge_plan(n, mixer):
    if mixer == "x":
        return []
    if mixer == "complete":
        return list(combinations(range(n), 2))
    if mixer == "ring":
        return [(i, i+1) for i in range(n-1)] + ([(n-1, 0)] if n > 2 else [])
    raise ValueError(mixer)


def prep_plan(n, k, initialization, initial_bits=None):
    if not 0 < k < n:
        raise ValueError("Require 0 < K < n")
    if initialization == "uniform":
        return [], []
    if initialization == "broad":
        return list(range(n-k, n)), [(a,b,float(np.pi/4))
            for a in range(n-k) for b in range(n-k,n)]
    if initialization == "warm":
        if initial_bits is None or len(initial_bits)!=n or any(x not in (0,1) for x in initial_bits) or sum(initial_bits)!=k:
            raise ValueError("Warm initialization requires K occupied bits")
        occupied = [a for a in range(n) if initial_bits[a]]
        return occupied, [(a,b,float(np.pi/12)) for a in occupied
                          for b in range(n) if not initial_bits[b]]
    raise ValueError(initialization)


def decode_rank(counts, m, k, rank):
    if not counts or any(len(s)!=m+k or set(s)-{"0","1"} or c<=0 for s,c in counts.items()):
        raise ValueError("Unexpected measurement data")
    valid = sum(c for s,c in counts.items() if s.count("1")==k)
    unique = {tuple(i for i in range(m) if s[i]=="1")
              for s in counts if s.count("1")==k}
    return valid/sum(counts.values()), sorted(unique, key=lambda c:(rank[c],c))


def sample_controlled(l, q, k, mixer, initialization, seed, shots=2048,
                      iterations=60, depth=1, target="nvidia", penalty_scale=1.,
                      initial_bits=None, noise_rates=(), noise_shots=None, noise_target=None,
                      progress=False, noise_chunk_size=None, noise_callback=None, trajectory_precision='float32'):
    """Exact same gate conventions as original sampler; independent mixer/preparation.
    Timings are wall clock on the selected backend, not projected QPU times.
    """
    if depth < 1 or shots < 1 or iterations < 2*depth+2:
        raise ValueError("Invalid depth, shots or COBYLA budget")
    if mixer != "x" and initialization == "uniform":
        raise ValueError("XY requires a fixed-weight initial state")
    n=len(l)
    occupied, prep=prep_plan(n,k,initialization,initial_bits)
    mix=edge_plan(n,mixer)
    ll,qq=penalized(l,q,k,penalty_scale) if mixer=="x" else (l,q)
    h,j=ising(ll,qq)
    edges=[(a,b) for a,b in combinations(range(n),2) if abs(j[a,b])>1e-12]
    start=time.perf_counter()
    import cudaq
    cudaq.set_target(target)
    cudaq.set_random_seed(seed)
    backend_seconds=time.perf_counter()-start
    start=time.perf_counter()
    def emit_circuit(emit,theta):
        # Single gate sequence shared by CUDA-Q and the batched trajectory simulator.
        if initialization=="uniform":
            for a in range(n): emit("h",a)
        else:
            for a in occupied: emit("x",a)
        def exchange(a,b,angle):
            for u in (a,b): emit("h",u)
            emit("cx",a,b);emit("rz",b,angle=angle);emit("cx",a,b)
            for u in (a,b): emit("h",u)
            for u in (a,b): emit("rx",u,angle=np.pi/2)
            emit("cx",a,b);emit("rz",b,angle=angle);emit("cx",a,b)
            for u in (a,b): emit("rx",u,angle=-np.pi/2)
        for a,b,angle in prep: exchange(a,b,angle)
        for d in range(depth):
            for a in range(n): emit("rz",a,angle=theta[2*d]*float(2*h[a]))
            for a,b in edges:
                emit("cx",a,b);emit("rz",b,angle=theta[2*d]*float(2*j[a,b]));emit("cx",a,b)
            if mixer=="x":
                for a in range(n): emit("rx",a,angle=theta[2*d+1]*2.)
            else:
                for a,b in mix: exchange(a,b,theta[2*d+1])
    def build_kernel():
        kernel,theta=cudaq.make_kernel(list)
        qs=kernel.qalloc(n)
        def emit(name,a,b=None,angle=0.):
            if name=="cx": kernel.cx(qs[a],qs[b])
            elif name in ("rx","rz"): getattr(kernel,name)(angle,qs[a])
            else: getattr(kernel,name)(qs[a])
        emit_circuit(emit,theta)
        kernel.mz(qs)
        return kernel
    kernel=build_kernel()
    build_seconds=time.perf_counter()-start
    calls=0
    objective_sample_seconds=0.
    def draw(t):
        nonlocal calls
        calls+=1
        result=cudaq.sample(kernel,list(map(float,t)),shots_count=shots)
        counts={str(s):int(result.count(s)) for s in result}
        if sum(counts.values())!=shots or any(len(s)!=n or set(s)-{"0","1"} for s in counts):
            raise RuntimeError("Unexpected CUDA-Q sample result")
        return counts
    def objective(t):
        nonlocal objective_sample_seconds
        ts=time.perf_counter()
        counts=draw(t)
        objective_sample_seconds+=time.perf_counter()-ts
        value=sum(c*energy([int(v) for v in s],ll,qq) for s,c in counts.items())/shots
        opt_bar.update(1)
        opt_bar.set_postfix_str(f'E={value:.4f}',refresh=False)
        return value
    start=time.perf_counter()
    with progress_bar(iterations,f"{mixer} COBYLA (max)",enabled=progress,position=2,unit="eval") as opt_bar:
        opt=minimize(objective,np.random.default_rng(seed).uniform(.1,1.,2*depth),
                     method="COBYLA",options={"maxiter":iterations})
        opt_bar.set_postfix_str(f"finished: {opt.nfev} evaluations",refresh=True)
    optimization_seconds=time.perf_counter()-start
    start=time.perf_counter()
    with progress_bar(1,f"{mixer} ideal final sample",enabled=progress,position=2,unit="call") as bar:
        counts=draw(opt.x)
        bar.update()
    final_sample_seconds=time.perf_counter()-start
    # Source-level counts, before native compilation/routing; XX+YY uses four CX.
    # Gate schedule depth upper bound treats every primitive gate as serial.
    prep_1q=n if initialization=="uniform" else len(occupied)+10*len(prep)
    prep_2q=4*len(prep)
    layer_1q=n+len(edges)+(n if mixer=="x" else 10*len(mix))
    layer_2q=2*len(edges)+4*len(mix)
    noisy=[]
    # Optimize only once without noise. Resample the fixed optimized angles.
    # Separate models: two-qubit depolarization after CX; amplitude damping
    # after H, RX and uncontrolled X, not virtual RZ or idle times.
    execution_target=noise_target or target
    trajectory=None
    if noise_rates and execution_target in ('torch-cuda','torch-cpu'):
        from grid.qiqa_torch_trajectories import Trajectories
        gates=[]
        def record_gate(name,a,b=None,angle=0.): gates.append((name,a,b,float(angle)))
        emit_circuit(record_gate,opt.x)
        trajectory=Trajectories(n,gates,'cuda' if execution_target=='torch-cuda' else 'cpu',trajectory_precision)
    elif noise_rates and execution_target!=target:
        cudaq.set_target(execution_target)
        # Rebuild to avoid using a kernel compiled for a different backend.
        kernel=build_kernel()
    with progress_bar(len(noise_rates),f"{mixer} noise conditions",enabled=progress and bool(noise_rates),position=1,unit="condition") as conditions:
        for model,rate in noise_rates:
            if not 0<=rate<=1: raise ValueError("Invalid channel probability")
            ns=noise_shots or shots
            if model not in ("depolarization2","amplitude_damping"): raise ValueError(model)
            if trajectory is not None:
                rng,gen=trajectory.generators(seed)
            else:
                cudaq.set_random_seed(seed)
                noise=cudaq.NoiseModel()
                if model=="depolarization2":
                    noise.add_all_qubit_channel("x",cudaq.Depolarization2(rate),1)
                else:
                    for gate in ("h","rx","x"):
                        noise.add_all_qubit_channel(gate,cudaq.AmplitudeDampingChannel(rate))
            ts=time.perf_counter()
            nc=Counter()
            batches=0
            label=f"{mixer} {model} p={rate:g}" if rate else f"{mixer} zero-error reference"
            # Do not reseed between batches; preserve the configured shot total.
            # Chunking changes call boundaries and possibly the RNG stream, not the noise model.
            with progress_bar(ns,label,enabled=progress,position=2,unit="shot") as bar:
                for batch in shot_batches(ns,noise_chunk_size if rate>0 else None):
                    if trajectory is not None:
                        partial=trajectory.sample(batch,model,rate,rng,gen)
                    else:
                        result=cudaq.sample(kernel,list(map(float,opt.x)),shots_count=batch,**({"noise_model":noise} if rate>0 else {}))
                        partial={str(v):int(result.count(v)) for v in result}
                    if sum(partial.values())!=batch or any(len(v)!=n or set(v)-{"0","1"} for v in partial):
                        raise RuntimeError("Unexpected noisy measurement result")
                    nc.update(partial)
                    batches+=1
                    bar.update(batch)
            noisy.append(dict(model=model,rate=rate,counts=dict(nc),seconds=time.perf_counter()-ts,
                              execution_target=execution_target,sample_batches=batches))
            if noise_callback is not None:
                noise_callback(noisy[-1],list(map(float,opt.x)),prep_2q+depth*layer_2q)
            conditions.update()
    extra=dict(noisy=noisy,optimized_angles=list(map(float,opt.x)),optimization_target=target,noise_target=execution_target) if noise_rates else {}
    return counts,dict(backend_seconds=backend_seconds,kernel_build_seconds=build_seconds,
        optimization_seconds=optimization_seconds,objective_sample_seconds=objective_sample_seconds,
        optimizer_other_seconds=optimization_seconds-objective_sample_seconds,
        final_sample_seconds=final_sample_seconds,quantum_sample_calls=calls,
        total_shots=calls*shots,optimizer_nfev=int(opt.nfev),
        optimizer_success=bool(opt.success),optimizer_message=str(opt.message),
        optimized_energy=float(opt.fun),rho=penalty_scale*penalty_strength(l,q) if mixer=="x" else 0.,
        prep_exchanges=len(prep),mixer_exchanges_per_layer=len(mix),zz_per_layer=len(edges),
        source_1q_gates=prep_1q+depth*layer_1q,source_2q_gates=prep_2q+depth*layer_2q,
        serial_gate_depth_upper_bound=prep_1q+prep_2q+depth*(layer_1q+layer_2q),
        prep_pairs=[[a,b] for a,b,_ in prep],mixer_pairs=mix,**extra)
