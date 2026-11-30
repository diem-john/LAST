import pytest
from grid.multi_action_restoration import evaluate_configuration, solve_multi_action_exact


@pytest.fixture
def case():
    return {"base": {"slack_bus": 1},
            "bus": [{"bus_id": i, "p_kw": 0 if i == 1 else 100} for i in range(1, 5)],
            "branch": [{"branch_id": i, "from_bus": a, "to_bus": b,
                        "status": status, "in_service": status == "closed"}
                       for i, a, b, status in [(1,1,2,"closed"), (2,2,3,"closed"),
                           (3,3,4,"closed"), (4,1,3,"open"), (5,1,4,"open")]]}


def test_two_ties_restore_more(case):
    single = solve_multi_action_exact(case, [2,3], 1, False)
    multi = solve_multi_action_exact(case, [2,3], 2)
    assert single["restored_load_kw"] == 100
    assert multi["restored_load_kw"] == 200
    assert multi["closed_tie_ids"] == [4,5]


def test_cycle_and_sectionalizing(case):
    assert not evaluate_configuration(case, [], [4])["topology_feasible"]
    assert evaluate_configuration(case, [], [4], [2])["topology_feasible"]


def test_failed_tie_rejected(case):
    with pytest.raises(ValueError):
        evaluate_configuration(case, [4], [4])


def test_zero_budget(case):
    result = solve_multi_action_exact(case, [2], 0)
    assert result["restored_load_kw"] == 0
    assert result["evaluated_configurations"] == 1


def test_unknown_branch(case):
    with pytest.raises(ValueError):
        evaluate_configuration(case, [99])
