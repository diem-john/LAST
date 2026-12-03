import itertools
import numpy as np
import pytest
from grid.accelerated_qubo import energy
from grid.milp_restoration import grid_model, proposals, qubo_model
from grid.multi_action_restoration import evaluate_configuration
from grid.joint_restoration import split


def test_qubo_milp_matches_exhaustive_rank():
    m, k = 4, 2
    l = np.array([-3., -2., 1., -1., 0., 0.])
    q = np.zeros((6, 6))
    q[0, 1], q[1, 3], q[0, 3] = -4., 5., 1.
    model, x = qubo_model(l, q, m, k)
    def value(c):
        b = np.zeros(m+k)
        b[list(c)] = 1
        return energy(b, l, q)
    expected = sorted(value(c) for j in range(1, k+1)
                      for c in itertools.combinations(range(m), j))
    actual = [(c, d) for c, d in proposals(model, x, (), len(expected)+1, 10)]
    assert actual[-1][0] is None
    assert actual[-1][1]["status"] == 2
    assert all(d["status"] == 0 for c, d in actual[:-1])
    assert [value(c) for c, d in actual[:-1]] == pytest.approx(expected)
    assert len({c for c, d in actual[:-1]}) == len(expected)


@pytest.fixture
def feeder():
    return dict(base=dict(slack_bus=1, slack_voltage_pu=1., v_base_kv_ll=12.66),
                bus=[dict(bus_id=i, p_kw=p, q_kvar=p/4) for i,p in [(1,0),(2,100),(3,200)]],
                branch=[dict(branch_id=i, from_bus=a, to_bus=b, status=s,
                             in_service=s=="closed", r_ohm=.1, x_ohm=.1, rate_mva=None)
                        for i,a,b,s in [(1,1,2,"closed"),(2,2,3,"closed"),
                                         (3,1,3,"normally_open_tie")]])


LIMITS = dict(v_min_pu=.95, v_max_pu=1.05, normal_rating_mva=5., tie_rating_mva=2.)


def test_grid_milp_reconnects_failed_feeder(feeder):
    selected = [("open", 1), ("close", 3)]
    model, x = grid_model(feeder, [2], selected, LIMITS, [], 1, 1)
    c, d = next(proposals(model, x, (), 1, 10))
    assert c == (1,)
    assert d["status"] == 0
    close, opened = split([selected[i] for i in c])
    assert evaluate_configuration(feeder, [2], close, opened)["energized_load_kw"] == 300


def test_grid_milp_rejects_cycle_even_if_no_load_shed(feeder):
    selected = [("open", 1), ("open", 2), ("close", 3)]
    model, x = grid_model(feeder, [], selected, LIMITS, [], 1, 2)
    results = list(proposals(model, x, (), 10, 10))
    found = [c for c, _ in results if c is not None]
    assert found
    assert (2,) not in found
    for c in found:
        close, opened = split([selected[i] for i in c])
        assert len(c) <= 2
        assert evaluate_configuration(feeder, [], close, opened)["topology_feasible"]


def test_grid_forming_bess_can_supply_island(feeder):
    resource = dict(bus_id=3, grid_forming=True, p_max_kw=100., energy_kwh=200.,
                    s_max_kva=125., soc_initial=.8, soc_min=.2, soc_max=1., eta_dis=.95)
    # Exclude tie closure by omitting it; open branch 1 only.
    model, x = grid_model(feeder, [2], [("open", 1)], LIMITS, [resource], 2, 1)
    result = model.solve(10)
    assert result.status == 0
    # 100 kW at main + 57 kW deliverable in island at 2 hours.
    assert result.fun == pytest.approx(-157., abs=1e-5)
    model, x = grid_model(feeder, [2], [("open", 1)], LIMITS,
                          [dict(resource, grid_forming=False)], 2, 1)
    assert model.solve(10).fun == pytest.approx(-100., abs=1e-5)
