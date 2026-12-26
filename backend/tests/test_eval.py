"""The evaluation harness runs end to end and every sample scenario matches its hand-calculated answer."""
from evals.runner import p95, run_all


def test_p95_nearest_rank():
    assert p95([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) == 10
    assert p95([0.5]) == 0.5
    assert p95([]) == 0.0


async def test_eval_all_scenarios(make_api):
    _, app = await make_api()
    r = await run_all(app=app, repeats=1, save=False)
    assert r["citation_accuracy"] == 1.0
    assert r["extraction_f1"] == 1.0
    for key in ("penalty_exact_match", "exposure_exact_match", "status_match", "plan_match"):
        assert r[key] == "8/8", key
