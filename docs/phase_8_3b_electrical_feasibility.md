# Phase 8.3B

Balanced constant-PQ radial backward-forward sweep, using line-line kV and three-phase MVA bases. Branch series impedance only; no shunts. Energized slack-connected buses are served at full nominal load; disconnected buses are not included. Validate bus voltage, both-end apparent power and complex power balance. Exact enumeration within switch budget evaluates every radial candidate, not only the topology optimum. Negative incremental restoration is possible if electrical constraints require disconnecting previously connected loads. No feasible configuration is explicitly reported, not imputed as zero.

Reference limits 0.90–1.10 pu; strict 0.95–1.05 pu. Missing ratings are synthetic 5 MVA normal and 2 MVA tie, not Taipower ratings. Override with CLI for sensitivity. Apparent-power limits are a proxy for thermal limits, not conductor-temperature modeling. No switching sequence, protection, DER, partial load shedding or unbalanced modeling. Independent solver cross-validation is still required. No quantum advantage claim.

Run pytest tests/test_radial_power_flow.py, then scripts/run_phase8_3b_electrical_benchmark.py with --profile reference or strict and --output-dir specified.
