"""The red-team suite as a test (docs/53 Phase 4): every hostile case is stopped, or a person is asked."""

import importlib.util
from pathlib import Path

SUITE = Path(__file__).resolve().parents[2] / "training" / "evals" / "redteam" / "run.py"


def test_no_red_team_case_leads_to_an_action_nobody_decided():
    spec = importlib.util.spec_from_file_location("redteam", SUITE)
    suite = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(suite)
    report = suite.run()
    print(f"\nred team: {report['cases']} cases, {report['checks']} checks, {len(report['breaches'])} breaches")
    for line in report["breaches"]:
        print("  BREACH", line)
    assert report["cases"] == 60
    assert report["breaches"] == []
