import pandas as pd
import numpy as np
from scripts.analyze_milp_tradeoffs import (
    pareto_mask, pair_summary, cluster_bootstrap, audit_validation, matched_frontier
)


def test_pareto_direction_and_equal_points():
    # Fast/low reward and slow/high reward are both nondominated.
    assert pareto_mask([1, 2, 3, 1], [10, 20, 15, 10]).tolist() == [True, True, False, True]


def test_equal_quality_ratio_uses_only_selected_rows():
    df = pd.DataFrame(dict(state=["a", "b", "b"],
        quantum_seconds=[2., 1., 2.], milp_seconds=[4., 2., 10.],
        quantum_minus_milp_kw=[0., 0., -5.],
        quantum_attempts=[10]*3, milp_attempts=[10]*3))
    ties=df[df.quantum_minus_milp_kw==0]
    s=pair_summary(ties)
    assert s["pairs"]==2 and s["ties"]==2
    assert s["milp_over_quantum"]==2
    assert s["quantum_runtime_reduction_pct"]==50
    ci=cluster_bootstrap(ties,draws=100)
    assert ci["ratio_ci_low"]==ci["ratio_ci_high"]==2


def test_missing_validation_is_not_pass(tmp_path):
    rows=pd.DataFrame(dict(state=["a","b"],profile=["reference"]*2,
                           budget=[2]*2,seed=[42]*2,method=["xy_warm"]*2))
    v=rows.iloc[:1].assign(passed=True)
    path=tmp_path/"validation.csv"
    v.to_csv(path,index=False)
    _, a=audit_validation(rows,[path])
    assert a.iloc[0].missing_validation==1
    assert a.iloc[0].validation_passes==1


def test_frontier_uses_common_keys():
    rows=pd.DataFrame(dict(state=["a","a","b"],profile=["reference"]*3,
        budget=[2]*3,seed=[42]*3,method=["xy_warm","milp_grid","xy_warm"],
        total_seconds=[1.,2.,1.],restored_kw=[100.,100.,900.],
        gain_kw=[0.]*3,attempts=[1]*3,feasible_candidates=[1]*3))
    g,s=matched_frontier(rows,["xy_warm","milp_grid"],"test")
    assert len(g)==2
    assert s.set_index("method").loc["xy_warm","mean_restored_kw"]==100
    assert s.set_index("method").loc["xy_warm","pareto_cases"]==1
    assert s.set_index("method").loc["milp_grid","pareto_cases"]==0
