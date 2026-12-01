import json
from pathlib import Path
import pytest
from grid.island_restoration import components,screen_islands
ROOT=Path(__file__).resolve().parents[1]
CASE=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
R=[dict(r,grid_forming=True) for r in json.loads((ROOT/"config/bess_resources.json").read_text())["resources"]]
L=json.loads((ROOT/"config/electrical_constraints.json").read_text())["reference"]

def test_components():
    assert {17,18} in components(CASE,[16])
    assert len(components(CASE,[]))==1

def test_no_island():
    assert screen_islands(CASE,[],[],[],L,R,1)==[]

def test_island_capacity():
    x=screen_islands(CASE,[16],[],[],L,R,1)[0]
    assert x["root"]==18
    assert 0<x["served_kw"]<=x["p_kw"]<=100
    assert x["soc_final"]>=.2
    assert x["p_kw"]**2+x["q_kvar"]**2<=125**2+1e-8

def test_duration():
    x=screen_islands(CASE,[16],[],[],L,R,6)[0]
    assert 0<x["p_kw"]<=19+1e-8

def test_no_grid_forming():
    assert screen_islands(CASE,[16],[],[],L,[dict(r,grid_forming=False) for r in R],1)[0]["served_kw"]==0

def test_independent():
    pytest.importorskip("pandapower")
    assert screen_islands(CASE,[16],[],[],L,R,1,validate=True)[0]["independent_validation"]
