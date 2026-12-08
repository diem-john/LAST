import itertools
import os
import numpy as np
import pytest
from grid.accelerated_qubo import energy, penalty
from grid.qiqa_controlled_qaoa import (
    penalized, penalty_strength, edge_plan, prep_plan, decode_rank, sample_controlled,
)
from scripts.run_qiqa_controlled_benchmark import variants, summarize
import pandas as pd


def test_original_penalty_and_scaling():
    l=np.array([-1.,.2,0.,0.])
    q=np.zeros((4,4));q[0,1]=-.4
    a,b=penalized(l,q,2,1.)
    aa,bb=penalty(l,q,2)
    np.testing.assert_allclose(a,aa)
    np.testing.assert_allclose(b,bb)
    for scale in (.1,1.,2.):
        a,b=penalized(l,q,2,scale)
        for x in itertools.product((0,1),repeat=4):
            rho=scale*penalty_strength(l,q)
            assert energy(x,a,b)-energy(x,l,q)==pytest.approx(rho*((sum(x)-2)**2-4))


@pytest.mark.parametrize("n,k,complete,ring",[(12,2,66,12),(14,4,91,14)])
def test_resource_plans(n,k,complete,ring):
    assert len(edge_plan(n,"complete"))==complete
    assert len(edge_plan(n,"ring"))==ring
    assert len({tuple(sorted(e)) for e in edge_plan(n,"ring")})==ring
    occupied,pairs=prep_plan(n,k,"broad")
    assert len(occupied)==k and len(pairs)==k*(n-k)
    assert all(a not in occupied and b in occupied for a,b,_ in pairs)
    bits=[1]*k+[0]*(n-k)
    occupied,pairs=prep_plan(n,k,"warm",bits)
    assert len(pairs)==k*(n-k)
    assert all(a in occupied and b not in occupied for a,b,_ in pairs)


def test_decode_deduplicates_and_tie_breaks():
    counts={"1001":3,"1010":5,"0101":4,"1100":2,"0000":6}
    rank={(0,):0.,(1,):0.,(0,1):-1.}
    f,order=decode_rank(counts,2,2,rank)
    assert f==pytest.approx(.7)
    assert order==[(0,1),(0,),(1,)]


def test_controlled_variants():
    v=variants("controlled",[1,2],[1.])
    assert len(v)==6
    assert ("x","broad",1,1.) in v and ("complete","broad",1,1.) in v
    assert len(variants("penalty",[1],[.1,.25,.5,1.,2.]))==5
    assert len(variants("warm",[1],[1.]))==2


def test_summary_all_infeasible():
    f=pd.DataFrame([dict(state="a",mixer="x",initialization="uniform",depth=1,penalty_scale=1.,
        cardinality_shot_fraction=0.,valid_shots=0,shots=10,attempts=0,feasible_candidates=0,
        restored_kw=np.nan,gain_kw=np.nan,total_seconds=1.,quantum_seconds=.8,evaluation_seconds=0.,
        top_b_jaccard=0.,surrogate_optimum_seen=False)])
    s=summarize(f).iloc[0]
    assert s.solved_trials==0 and s.valid_shot_rate==0
    assert np.isnan(s.electrical_candidate_rate)


@pytest.mark.parametrize("mix,init",[("x","uniform"),("x","broad"),("complete","broad"),("ring","warm")])
def test_cudaq_controlled_smoke(mix,init):
    if os.environ.get("RUN_CUDAQ_INTEGRATION")!="1":
        pytest.skip("Set RUN_CUDAQ_INTEGRATION=1 for CUDA-Q tests")
    cudaq=pytest.importorskip("cudaq")
    target=os.environ.get("CUDAQ_TEST_TARGET","nvidia")
    l=np.array([-1.,.2,.3,0.,0.]);q=np.zeros((5,5))
    counts,stats=sample_controlled(l,q,2,mix,init,42,shots=128,iterations=10,
        depth=1,target=target,initial_bits=[1,0,0,1,0] if init=="warm" else None)
    assert sum(counts.values())==128
    assert stats["quantum_sample_calls"]==stats["optimizer_nfev"]+1
    assert stats["source_2q_gates"]==4*stats["prep_exchanges"]+2*stats["zz_per_layer"]+4*stats["mixer_exchanges_per_layer"]
    if mix!="x": assert all(s.count("1")==2 for s in counts)
