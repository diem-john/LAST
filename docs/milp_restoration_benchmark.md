# MILP benchmark extension

The original warm-start benchmark remains unchanged. The new runner uses the same
fresh no-BESS electrical seed, joint evaluator, 1-hour duration, 20 dispatch steps,
reference/strict profiles, K=2/4 and (for matched methods) 10-action shortlist.

## Three baselines

* milp_qubo: exact linearization of the same normalized QUBO. Binary x and
  continuous w=x_i*x_j, with w<=x_i, w<=x_j, w>=x_i+x_j-1, w>=0. Physical
  cardinality <=K eliminates zero-cost dummy variables. HiGHS solves successive
  no-good cuts; equal-energy tie ordering can differ from QUBO enumeration.
* milp_grid: direct lossless LinDistFlow restoration MILP on the same action
  shortlist. Binary switching, active-edge orientations and node roots/depths
  ensure a radial forest even for de-energized components. Main-grid-connected
  demand is mandatory; island load fractions and storage dispatch are continuous.
  The main source and grid-forming BESS roots provide the voltage reference.
  P/Q balance, squared voltage drops, discharge/SOC limits and conservative
  16-sided apparent-power polygons are included. The objective maximizes served
  kW with a small 0.0001 kW penalty per action to prefer fewer actions on ties
  (not an exact lexicographic objective for continuous load fractions).
* milp_grid_full: same grid model with all healthy actions, not restricted to
  the QUBO shortlist. Report as a separate broader-search classical baseline.

Each solve excludes prior physical topologies and the shared incumbent. Up to
10 distinct additional topologies are sent to the SAME nonlinear joint evaluator.
Its finite dispatch grid, not the MILP's continuous dispatch, defines reported
restoration. The retained incumbent guarantees no degradation. An infeasible
or time-limited MILP can return fewer candidates; actual counts and solver
statuses, MIP gaps and node counts are retained. A time limit is per solve.
The baseline is not an exact AC-MILP: losses, dynamic operation and the exact
apparent-power circle are not represented in the linear model. No global AC
optimality or quantum speedup claim follows from MILP optimality.

## Run

From repository root with SciPy/HiGHS available (already used by LAST):

    export PYTHONPATH="$PWD"
    python -m pytest -q tests/test_milp_restoration.py
    python scripts/run_milp_restoration_benchmark.py --states 0009 0012 --seeds 42 --output-dir reports/ibtracs/milp_smoke
    python scripts/run_milp_restoration_benchmark.py --methods milp_qubo milp_grid --output-dir reports/ibtracs/milp_final
    python scripts/run_milp_restoration_benchmark.py --methods milp_grid_full --seeds 42 --output-dir reports/ibtracs/milp_full

The matched campaign is 624 rows (26 x 2 x 2 x 3 x 2). The full-action
campaign with one repeat is 104 rows. HiGHS uses the seed column as a timing
repeat label; the seed does not control its internal RNG.

Run the existing independent Newton-Raphson validator in last-validation:

    python scripts/validate_warm_quantum_restoration.py --results reports/ibtracs/milp_final/results.csv --output reports/ibtracs/milp_final/validation.csv

Use the actual existing warm-start results path for --original:

    python scripts/compare_milp_restoration.py --original reports/ibtracs/quantum_warm_final/results.csv --milp reports/ibtracs/milp_final/results.csv --validation reports/ibtracs/milp_final/validation.csv --output-dir reports/ibtracs/milp_comparison

Optionally include full-space results and their separate validation. Include
the original validation file as well to summarize original validation coverage.
Pairing checks initial actions, incumbent objective, and matched shortlist
order. Compare net restoration, gain, pooled candidate feasibility, paired
wins/ties/losses and end-to-end wall time. Model construction and solver time
are charged; independent validation is excluded as in the original benchmark.
Run on the original workstation with the same environment and avoid competing
workloads; record CPU, GPU, thread settings, solver versions and time limit.
The old runs are reusable but rerunning on identical hardware under matched
conditions is preferred for a publication-quality timing comparison.
