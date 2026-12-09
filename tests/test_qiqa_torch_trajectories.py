"""Independent checks for the batched trajectory backend."""
import itertools
import os
import numpy as np
import pytest
from grid.qiqa_torch_trajectories import Trajectories, smoke


def density_reference(n,gates,model,p):
    """Dense NumPy reference: sum over Kraus branches, not sampled trajectories."""
    I=np.eye(2,dtype=complex)
    X=np.array([[0,1],[1,0]],complex)
    Y=np.array([[0,-1j],[1j,0]],complex)
    Z=np.diag([1,-1]).astype(complex)
    H=np.array([[1,1],[1,-1]],complex)/np.sqrt(2)
    def embed(op,a):
        mats=[I]*n
        mats[a]=op
        full=np.array([[1]],complex)
        for m in mats[::-1]:full=np.kron(full,m)
        return full
    d=1<<n
    rho=np.zeros((d,d),complex);rho[0,0]=1
    for name,a,b,angle in gates:
        if name=="cx":
            U=np.zeros((d,d),complex)
            for i in range(d):U[i^(((i>>a)&1)<<b),i]=1
        else:
            op={"x":X,"h":H,"rx":np.cos(angle/2)*I-1j*np.sin(angle/2)*X,
                "rz":np.cos(angle/2)*I-1j*np.sin(angle/2)*Z}[name]
            U=embed(op,a)
        rho=U@rho@U.conj().T
        if model=="depolarization2" and name=="cx":
            prev=rho
            rho=(1-p)*prev
            for i,j in itertools.product(range(4),repeat=2):
                if not (i or j):continue
                V=embed((I,X,Y,Z)[i],a)@embed((I,X,Y,Z)[j],b)
                rho+=p/15*(V@prev@V.conj().T)
        elif model=="amplitude_damping" and name in ("x","h","rx"):
            K0=embed(np.diag([1,np.sqrt(1-p)]),a)
            K1=embed(np.array([[0,np.sqrt(p)],[0,0]]),a)
            rho=K0@rho@K0.conj().T+K1@rho@K1.conj().T
    return rho.diagonal().real


GATES=[("x",2,None,0.),("h",0,None,0.),("cx",0,1,0.),
       ("rz",1,None,.37),("rx",2,None,.62),("cx",2,0,0.),
       ("h",1,None,0.),("rx",0,None,-.43),("rz",2,None,-.58)]


@pytest.mark.parametrize("model,p",[("depolarization2",0.),("depolarization2",.2),("amplitude_damping",.25)])
def test_against_density_matrix(model,p):
    torch=pytest.importorskip("torch")
    device=os.environ.get("QIQA_TRAJECTORY_TEST_DEVICE","cpu")
    if device=="cuda" and not torch.cuda.is_available():pytest.fail("Requested GPU unavailable")
    sim=Trajectories(3,GATES,device,"float64")
    rng,gen=sim.generators(123)
    with torch.inference_mode():
        if p==0:
            states=sim.states(1,model,p,rng,gen)
        else:
            states=sim.states(8192,model,p,rng,gen)
        actual=states.abs().square().mean(0).cpu().numpy()
    expected=density_reference(3,GATES,model,p)
    assert np.max(np.abs(actual-expected)) < (1e-10 if p==0 else .025)
    assert np.isclose(actual.sum(),1.)


def test_channel_smoke():
    pytest.importorskip("torch")
    smoke(os.environ.get("QIQA_TRAJECTORY_TEST_DEVICE","cpu"))


def test_chunked_counts_reproducible():
    pytest.importorskip("torch")
    sim=Trajectories(3,GATES,os.environ.get("QIQA_TRAJECTORY_TEST_DEVICE","cpu"))
    def draw():
        rng,gen=sim.generators(99)
        return [sim.sample(37,"amplitude_damping",.1,rng,gen) for _ in range(3)]
    a=draw()
    assert a==draw()
    assert all(sum(c.values())==37 for c in a)


def test_fixed_angle_torch_integration():
    if os.environ.get("RUN_CUDAQ_INTEGRATION")!="1":
        pytest.skip("Enable CUDA-Q integration explicitly")
    pytest.importorskip("cudaq")
    pytest.importorskip("torch")
    from grid.qiqa_controlled_qaoa import sample_controlled
    l=np.array([-1.,.2,0.,0.]);q=np.zeros((4,4))
    events=[]
    device=os.environ.get("QIQA_TRAJECTORY_TEST_DEVICE","cpu")
    _,stats=sample_controlled(l,q,2,"ring","warm",42,shots=64,iterations=10,
        target=os.environ.get("CUDAQ_TEST_TARGET","nvidia"),initial_bits=[1,0,1,0],
        noise_rates=[("depolarization2",0.),("depolarization2",.05),("amplitude_damping",.05)],
        noise_shots=128,noise_target="torch-"+device,noise_chunk_size=32,
        noise_callback=lambda record,angles,gates:events.append((record,angles,gates)))
    assert len(events)==3
    assert all(sum(r["counts"].values())==128 and r["execution_target"]=="torch-"+device for r,_,_ in events)
    assert all(s.count("1")==2 for s in events[0][0]["counts"])
    assert events[1][0]["sample_batches"]==4
    assert events[2][0]["sample_batches"]==4
    assert all(angles==stats["optimized_angles"] and gates==stats["source_2q_gates"] for _,angles,gates in events)
