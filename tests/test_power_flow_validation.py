import json
from pathlib import Path
import pytest
pytest.importorskip("pandapower")
from grid.power_flow_validation import compare_power_flow

ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize("failed,close,opened,profile",[
    ([],[],[],"reference"),([],[],[],"strict"),([16],[],[],"reference"),
    ([16],[36],[],"reference"),([],[],[1],"reference")])
def test_independent_reference(failed,close,opened,profile):
    case=json.loads((ROOT/"data/electrical/ieee33bw_reference.json").read_text())
    limits=json.loads((ROOT/"config/electrical_constraints.json").read_text())[profile]
    result=compare_power_flow(case,failed,close,opened,limits)
    assert result["passed"],result
