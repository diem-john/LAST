import itertools
import numpy as np
import pytest
from scripts.run_warm_quantum_restoration import encode,refine

def test_encode():
    for k in (2,4):
        for j in range(k+1):
            x=encode(tuple(range(j)),10,k)
            assert len(x)==10+k and sum(x)==k

@pytest.mark.parametrize("method",["qubo","random","greedy","xy_warm"])
def test_incumbent_retention(method):
    candidates=[(),(0,),(1,),(0,1)]
    initial=(0,)
    incumbent={"served_kw":100,"actions":[("close",33)]}
    rank={c:i for i,c in enumerate(candidates)}
    def evaluate(c):
        assert c!=initial
        return None if not c else {"served_kw":50,"actions":list(c)}
    best,trace=refine(candidates,initial,incumbent,evaluate,rank,method,2,42,candidates)
    assert best==incumbent
    assert len(trace)<=2
    assert len({tuple(t["candidate"]) for t in trace})==len(trace)

def test_improvement():
    incumbent={"served_kw":100,"actions":[]}
    best,trace=refine([(),(0,)],(),incumbent,
        lambda c:{"served_kw":150,"actions":list(c)}, {():0,(0,):-1},"greedy",1,42)
    assert best["served_kw"]==150 and trace[0]["improved"]


def test_cudaq_warm_cardinality():
    import os
    if os.environ.get("RUN_CUDAQ_INTEGRATION")!="1":
        pytest.skip("Set RUN_CUDAQ_INTEGRATION=1 to exercise CUDA-Q")
    cudaq=pytest.importorskip("cudaq")
    from grid.accelerated_qaoa import sample
    target=os.environ.get("CUDAQ_TEST_TARGET","nvidia")
    cudaq.set_target(target)
    kernel=cudaq.make_kernel()
    q=kernel.qalloc(4)
    kernel.x(q[0]);kernel.x(q[2]);kernel.mz(q)
    result=cudaq.sample(kernel,shots_count=16)
    assert set(result)=={"1010"}, "Unexpected measurement bit ordering"
    counts,calls=sample(np.array([-1.,.2,.3,0.,0.]),np.zeros((5,5)),2,
        "xy_warm",42,shots=128,iterations=10,depth=1,target=target,
        initial_bits=[1,0,0,1,0])
    assert sum(counts.values())==128 and calls>0
    assert all(s.count("1")==2 for s in counts)
