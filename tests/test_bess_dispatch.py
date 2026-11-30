import json
from pathlib import Path
import pytest
from grid.bess_dispatch import discharge_limit,injected_case,optimize_fixed_topology

ROOT=Path(__file__).resolve().parents[1]
CASE=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
R=json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]
LIMITS=json.loads((ROOT/"config/electrical_constraints.json").read_text())["reference"]

def test_energy_limit():
    assert discharge_limit(R[0],1)==100
    assert discharge_limit(R[0],2)==pytest.approx(57)

def test_injection_and_soc():
    c,records=injected_case(CASE,[],[],[],R,[(100,75),(0,0)],1)
    original=next(b for b in CASE["bus"] if b["bus_id"]==18)
    modified=next(b for b in c["bus"] if b["bus_id"]==18)
    assert modified["p_kw"]==original["p_kw"]-100
    assert records[0]["soc_final"]==pytest.approx(.8-100/190)

def test_inverter_limit():
    with pytest.raises(ValueError):
        injected_case(CASE,[],[],[],R,[(100,100),(0,0)],1)

def test_island_rejected():
    with pytest.raises(ValueError):
        injected_case(CASE,[16],[],[],R,[(1,0),(0,0)],1)

def test_zero_dispatch_available():
    result=optimize_fixed_topology(CASE,[],[],[],LIMITS,R,1)
    assert result["electrical_feasible"]
    assert all(x["p_kw"]==x["q_kvar"]==0 for x in result["dispatch"])
