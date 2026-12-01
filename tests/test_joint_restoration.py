import json,itertools
from pathlib import Path
from grid.joint_restoration import evaluate_joint,search
from grid.restoration_qubo import portfolio_qubo,policy_score
ROOT=Path(__file__).resolve().parents[1]
C=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
R=[dict(r,grid_forming=True) for r in json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]]
L=json.loads((ROOT/"config/electrical_constraints.json").read_text())["reference"]

def test_joint():
    x=evaluate_joint(C,[16],[],L,R,1,steps=10)
    assert x is not None
    assert 0<x["islands"][0]["served_kw"]<=100

def test_search():
    x=search(C,[16],L,R,1,budget=0,steps=10)
    assert x["best"] is not None
    assert x["evaluations"]==1

def test_policy():
    assert policy_score([10,20],[1,3])==17.5

def test_qubo():
    q=portfolio_qubo([1,3,2])
    def energy(x):
        return q["constant"]+sum(a*b for a,b in zip(q["linear"],x))+sum(v*x[i]*x[j] for i,j,v in q["quadratic"])
    assert min(itertools.product([0,1],repeat=3),key=energy)==(0,1,0)
