import json
from pathlib import Path
import pytest
from grid.radial_power_flow import radial_power_flow
from grid.electrical_feasibility import assess_electrical
from grid.physics_constrained_restoration import solve_physics_constrained

ROOT = Path(__file__).resolve().parents[1]

@pytest.fixture
def case():
    return json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())

@pytest.fixture
def limits():
    return json.loads((ROOT/"config/electrical_constraints.json").read_text())["reference"]

def test_reference_normal_power_flow(case):
    result = radial_power_flow(case)
    assert result["converged"]
    assert min(result["voltage_pu"].values()) == pytest.approx(.9131,abs=.0005)
    assert result["loss_kw"] == pytest.approx(202.7,abs=1)
    assert result["balance_error_kva"] < .001

def test_fault_and_tie(case):
    assert 18 not in radial_power_flow(case,[16])["voltage_pu"]
    assert 18 in radial_power_flow(case,[16],[36])["voltage_pu"]

def test_cycle_rejected(case):
    with pytest.raises(ValueError):
        radial_power_flow(case,[],[36])

def test_thermal_limit(case,limits):
    result = assess_electrical(case,[],[],[],{**limits,"normal_rating_mva":.01})
    assert not result["electrical_feasible"]
    assert result["thermal_violation_ids"]

def test_strict_voltage(case,limits):
    result = assess_electrical(case,[],[],[],{**limits,"v_min_pu":.95})
    assert not result["electrical_feasible"]
    assert result["voltage_violation_ids"]

def test_bounded_optimizer(case,limits):
    result = solve_physics_constrained(case,[16],limits,1)
    assert result["electrical_feasible"]
    assert result["restored_load_kw"] <= result["topological_max_restored_kw"]
    assert result["electrical_feasible_configurations"] <= result["topological_configurations"]
