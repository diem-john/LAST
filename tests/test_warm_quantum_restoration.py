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
