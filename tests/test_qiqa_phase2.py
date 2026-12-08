import itertools
import os
import numpy as np
import pandas as pd
import pytest
from grid.accelerated_qubo import energy
from grid.qiqa_progress import progress_bar, shot_batches
from grid.qiqa_controlled_qaoa import penalized, decode_rank
from grid.qiqa_simulated_bifurcation import coupling, sample_sb
from scripts.consolidate_qiqa_results import compare, check_keys
from scripts.run_qiqa_controlled_benchmark import variants
from scripts.run_qiqa_noise_benchmark import noise_smoke


def test_sb_ising_auxiliary_spin():
    l=np.array([-1.,.2,0.,0.]);q=np.zeros((4,4));q[0,1]=-.4
    ll,qq=penalized(l,q,2,1.)
    J=coupling(l,q,2)
    assert np.allclose(J,J.T) and np.allclose(J.diagonal(),0)
    offsets=[]
    for bits in itertools.product((0,1),repeat=4):
        z=1-2*np.array(bits)
        for aux in (-1,1):
            s=np.r_[z*aux,aux]
            offsets.append(energy(bits,ll,qq)+.5*s@J@s)
    assert np.ptp(offsets)<1e-10


def test_sb_reproducible_and_no_repair():
    l=np.array([-1.,.2,0.,0.]);q=np.zeros((4,4))
    c=sample_sb(l,q,2,42,agents=128,steps=10)
    assert c==sample_sb(l,q,2,42,agents=128,steps=10)
    assert sum(c.values())==128
    assert all(len(s)==4 and not set(s)-{"0","1"} for s in c)
    rank={():0.,(0,):-1.,(1,):.2,(0,1):-.8}
    f,order=decode_rank(c,2,2,rank)
    assert 0<=f<=1 and len(order)==len(set(order))
    assert variants("sb",[1],[1.])==[("sb","independent",1,1.)]


def test_table_pair_metrics():
    rows=[]
    for i in (1,2):
        for method,time,kw in [("milp_grid",4,100),("xy_ring",2,100 if i==1 else 90)]:
            rows.append(dict(state=str(i),profile="reference",budget=2,seed=42,
                campaign="test",method=method,restored_kw=kw,gain_kw=0,
                total_seconds=time,attempts=10,feasible_candidates=5))
    frame=pd.DataFrame(rows)
    out=compare(frame,["milp_grid","xy_ring"]).set_index("method")
    assert out.loc["xy_ring","ties_grid"]==1
    assert out.loc["xy_ring","losses_grid"]==1
    assert out.loc["xy_ring","runtime_reduction_vs_grid_pct"]==50
    with pytest.raises(ValueError):check_keys(frame,"duplicates")


def test_noisy_cudaq_channels():
    if os.environ.get("RUN_CUDAQ_INTEGRATION")!="1":
        pytest.skip("Set RUN_CUDAQ_INTEGRATION=1 to test noise channels")
    pytest.importorskip("cudaq")
    noise_smoke(os.environ.get("CUDAQ_NOISE_TEST_TARGET",os.environ.get("CUDAQ_TEST_TARGET","nvidia")))


def test_fixed_angle_noise_backend():
    if os.environ.get("RUN_CUDAQ_INTEGRATION")!="1":
        pytest.skip("Set RUN_CUDAQ_INTEGRATION=1 to test noise execution")
    pytest.importorskip("cudaq")
    from grid.qiqa_controlled_qaoa import sample_controlled
    target=os.environ.get("CUDAQ_TEST_TARGET","nvidia")
    noise_target=os.environ.get("CUDAQ_NOISE_TEST_TARGET",target)
    l=np.array([-1.,.2,0.,0.]);q=np.zeros((4,4))
    _,stats=sample_controlled(l,q,2,"ring","warm",42,shots=64,iterations=10,
        target=target,initial_bits=[1,0,1,0],
        noise_rates=[("depolarization2",0.),("depolarization2",.05),("amplitude_damping",.05)],
        noise_shots=128,noise_target=noise_target,noise_chunk_size=32)
    assert stats["optimization_target"]==target
    assert stats["noise_target"]==noise_target
    assert len(stats["noisy"])==3
    for r in stats["noisy"]:
        assert sum(r["counts"].values())==128
        assert r["execution_target"]==noise_target
        assert r["sample_batches"]==(1 if r["rate"]==0 else 4)
    assert all(s.count("1")==2 for s in stats["noisy"][0]["counts"])
    assert any(s.count("1")!=2 for s in stats["noisy"][1]["counts"])
    assert any(s.count("1")!=2 for s in stats["noisy"][2]["counts"])


@pytest.mark.parametrize("shots,chunk,expected",[(64,16,[16]*4),(65,16,[16]*4+[1]),(3,16,[3]),(8,None,[8])])
def test_exact_shot_batching(shots,chunk,expected):
    assert list(shot_batches(shots,chunk))==expected
    assert sum(shot_batches(shots,chunk))==shots


@pytest.mark.parametrize("shots,chunk",[(0,16),(64,0),(64,-1)])
def test_invalid_shot_batching(shots,chunk):
    with pytest.raises(ValueError):
        list(shot_batches(shots,chunk))


def test_silent_progress():
    with progress_bar(3,"test",enabled=False) as bar:
        bar.set_postfix_str("working",refresh=True)
        bar.update(3)
