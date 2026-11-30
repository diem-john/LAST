"""Run topology-only restoration on Phase 7K outage states."""
import argparse
import json
from pathlib import Path
import pandas as pd
from grid.multi_action_restoration import solve_multi_action_exact

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case", type=Path, default=ROOT / "data/electrical/ieee33bw_reference.json")
    p.add_argument("--states", type=Path, default=ROOT / "reports/ibtracs/phase_7k/phase_7k_unique_outage_states.csv")
    p.add_argument("--failed-column", default="representative_failed_branch_ids")
    p.add_argument("--max-switches", type=int, default=3)
    p.add_argument("--output-dir", type=Path, default=ROOT / "reports/ibtracs/phase_8_3a")
    args = p.parse_args()
    case = json.loads(args.case.read_text())
    ties = [b["branch_id"] for b in case["branch"] if b["status"] in {"open", "normally_open_tie"}]
    if not ties:
        p.error("No normally open tie switches detected in reference case")
    print(f"Detected tie switches: {ties}", flush=True)
    states = pd.read_csv(args.states)
    if args.failed_column not in states:
        p.error(f"Missing failure column; available columns: {list(states.columns)}")
    rows = []
    for index, row in enumerate(states.to_dict("records"), 1):
        failed = json.loads(str(row[args.failed_column]))
        if not isinstance(failed, list) or any(type(i) is not int for i in failed):
            raise ValueError("Expected JSON array of integer failed branch IDs")
        single = solve_multi_action_exact(case, failed, 1, False)
        multi = solve_multi_action_exact(case, failed, args.max_switches)
        if args.max_switches >= 1 and multi["restored_load_kw"] < single["restored_load_kw"]:
            raise AssertionError("Multi-action optimum below single-action reference")
        rows.append({"outage_state_id": row["outage_state_id"],
                     "failed_branch_ids": failed,
                     "single_tie_restored_kw": single["restored_load_kw"],
                     "incremental_gain_kw": multi["restored_load_kw"] - single["restored_load_kw"],
                     **multi})
        print(f"{index}/{len(states)}: {row['outage_state_id']} restored {multi['restored_load_kw']:.2f} kW", flush=True)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    path = args.output_dir / "phase_8_3a_results.csv"
    frame = pd.DataFrame(rows)
    for col in frame.columns:
        if len(frame) and isinstance(frame[col].iloc[0], list):
            frame[col] = frame[col].map(json.dumps)
    frame.to_csv(path, index=False)
    manifest = {"status": "phase_8_3a_completed", "states": str(args.states),
                "case": str(args.case), "max_switches": args.max_switches,
                "scenario_count": len(rows), "output": str(path),
                "scope": "final-state radial connectivity, nominal load, slack source only",
                "electrical_power_flow_validated": False, "quantum_advantage_established": False}
    (args.output_dir / "phase_8_3a_manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
