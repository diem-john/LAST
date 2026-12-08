import itertools
import os
import numpy as np
import pandas as pd
import pytest
from grid.accelerated_qubo import energy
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
    noise_smoke(os.environ.get("CUDAQ_TEST_TARGET","nvidia"))
