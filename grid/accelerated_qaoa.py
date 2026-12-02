"""CUDA-Q sampling with X and excitation-preserving ring XY mixers."""
import numpy as np
from scipy.optimize import minimize
from grid.accelerated_qubo import ising,penalty,energy

def sample(l,q,k,method,seed,shots=2048,iterations=60,depth=1,target="nvidia"):
    import cudaq
    cudaq.set_target(target)
    cudaq.set_random_seed(seed)
    n=len(l)
    ll,qq=penalty(l,q,k) if method=="x" else (l,q)
    h,j=ising(ll,qq)
    edges=[(a,b) for a in range(n) for b in range(a+1,n) if abs(j[a,b])>1e-12]
    mixer=[(a,a+1) for a in range(n-1)]+([(n-1,0)] if n>2 else [])
    if method not in {"x","xy","xy_broad"}:
        raise ValueError("Unknown mixer")
    if method=="xy_broad":
        mixer=[(a,b) for a in range(n) for b in range(a+1,n)]
    kernel,theta=cudaq.make_kernel(list)
    qs=kernel.qalloc(n)
    for a in range(n):
        if method=="x":kernel.h(qs[a])
        elif a>=n-k:kernel.x(qs[a])
    def exchange(a,b,angle):
        # XX then YY, each exp(-i beta P/2).
        for u in (a,b):kernel.h(qs[u])
        kernel.cx(qs[a],qs[b]);kernel.rz(angle,qs[b]);kernel.cx(qs[a],qs[b])
        for u in (a,b):kernel.h(qs[u])
        for u in (a,b):kernel.rx(np.pi/2,qs[u])
        kernel.cx(qs[a],qs[b]);kernel.rz(angle,qs[b]);kernel.cx(qs[a],qs[b])
        for u in (a,b):kernel.rx(-np.pi/2,qs[u])
    if method=="xy_broad":
        # Prepare a nontrivial fixed-cardinality superposition before the cost layer.
        for a in range(n-k):
            for b in range(n-k,n):
                exchange(a,b,float(np.pi/4))
    for d in range(depth):
        for a in range(n):
            kernel.rz(theta[2*d]*float(2*h[a]),qs[a])
        for a,b in edges:
            kernel.cx(qs[a],qs[b]);kernel.rz(theta[2*d]*float(2*j[a,b]),qs[b]);kernel.cx(qs[a],qs[b])
        for a in range(n) if method=="x" else []:
            kernel.rx(theta[2*d+1]*2.,qs[a])
        if method!="x":
            for a,b in mixer:
                exchange(a,b,theta[2*d+1])
    kernel.mz(qs)
    calls=0
    def draw(t):
        nonlocal calls
        calls+=1
        result = cudaq.sample(kernel,list(map(float,t)),shots_count=shots)
        return {str(bitstring): int(result.count(bitstring)) for bitstring in result}
    def objective(t):
        counts=draw(t)
        return sum(c*energy([int(v) for v in s],ll,qq) for s,c in counts.items())/sum(counts.values())
    rng=np.random.default_rng(seed)
    opt=minimize(objective,rng.uniform(.1,1.,2*depth),method="COBYLA",options={"maxiter":iterations})
    counts=draw(opt.x)
    return counts,calls
