# Phase 8.3A: multi-action topology restoration

Retains Phase 7K historical-typhoon-derived outage states. Enumerates up to a configurable budget (0–4) of healthy tie closures and normally closed sectionalizing openings. Failed branches remain isolated. A union-find check rejects cycles in all components; only slack-connected buses contribute nominal load. Objective is maximum energized kW, then minimum switching count. Restored kW is incremental relative to the post-fault no-action state.

Run from repository root with PYTHONPATH set:

    python -m pytest -q tests/test_multi_action_restoration.py
    python -m scripts.run_phase8_3a_multi_action_restoration --max-switches 3

The runner expects JSON integer arrays in the failed_branch_ids CSV column; use --failed-column if the local schema differs. Open branches are treated as candidate ties; all healthy normally closed branches are assumed switchable for this benchmark. The exact solver is bounded by the specified switch budget, not globally exact over arbitrary switching plans. It checks final topology only, not switching sequence, voltage, thermal ratings, protection, BESS or power flow. No quantum algorithm or advantage claim is introduced. Phase 8.3B must establish electrical feasibility before quantum benchmarking. Reference branch ratings are unspecified and require documented assumptions.
