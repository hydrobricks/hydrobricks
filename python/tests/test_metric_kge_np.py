"""Tests for the non-parametric KGE metric (``kge_np``) exposed via ``evaluate``."""

import numpy as np
import pytest

from hydrobricks.evaluation.metrics import evaluate, is_error_metric

_OBS = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 4.0, 3.0, 2.0, 1.0, 2.0, 3.0])
_SIM = _OBS * 1.1 + 0.05


def test_kge_np_matches_a_value_computed_by_hand():
    # Ranks: r = 0.8. Normalized curves: [1, 2, 3, 4] / 10 and [2, 2.5, 3, 4.5] / 12,
    # whose differences sum to 0.15; means: 3 and 2.5.
    obs = np.array([1.0, 2.0, 3.0, 4.0])
    sim = np.array([2.5, 2.0, 3.0, 4.5])
    fdc_sim = np.array([2.0, 2.5, 3.0, 4.5]) / 12
    alpha = 1 - 0.5 * np.abs(fdc_sim - obs / 10).sum()
    expected = 1 - np.sqrt(0.2**2 + (alpha - 1) ** 2 + 0.2**2)
    assert alpha == pytest.approx(0.925)
    assert evaluate(sim, obs, "kge_np") == pytest.approx(expected)


def test_kge_np_penalizes_damped_flows():
    # Same ranks and same mean: only the variability differs. SPOTPY 1.6.6 scores
    # this almost 1 (it averages the curve differences instead of summing them).
    obs = np.exp(np.random.default_rng(1).normal(size=3650))
    sim = obs**0.4
    sim *= obs.mean() / sim.mean()
    assert evaluate(sim, obs, "kge_np") == pytest.approx(0.76, abs=0.01)


def test_kge_np_gives_tied_values_their_mean_rank():
    obs = np.array([1.0, 1.0, 2.0, 3.0])
    # The order of the tied observations is arbitrary: swapping the simulated values
    # at these steps must not change the score.
    first = evaluate(np.array([1.0, 1.5, 2.0, 3.0]), obs, "kge_np")
    second = evaluate(np.array([1.5, 1.0, 2.0, 3.0]), obs, "kge_np")
    assert first == pytest.approx(second)


def test_kge_np_ignores_missing_values():
    obs = _OBS.copy()
    obs[3] = np.nan
    keep = np.isfinite(obs)
    assert evaluate(_SIM, obs, "kge_np") == pytest.approx(
        evaluate(_SIM[keep], _OBS[keep], "kge_np")
    )


def test_kge_np_perfect_simulation_is_one():
    assert evaluate(_OBS, _OBS, "kge_np") == pytest.approx(1.0)


def test_kge_non_parametric_alias_matches_kge_np():
    assert evaluate(_SIM, _OBS, "kge_non_parametric") == pytest.approx(
        evaluate(_SIM, _OBS, "kge_np")
    )


def test_kge_np_name_is_case_insensitive():
    assert evaluate(_SIM, _OBS, "KGE_NP") == pytest.approx(
        evaluate(_SIM, _OBS, "kge_np")
    )


def test_kge_np_is_not_symmetric_in_its_arguments():
    # Guards against an accidental argument-order swap: KGE's beta/alpha terms make it
    # non-symmetric, so evaluating with sim and obs swapped must give a different score.
    assert evaluate(_SIM, _OBS, "kge_np") != pytest.approx(
        evaluate(_OBS, _SIM, "kge_np")
    )


def test_kge_np_is_a_skill_metric():
    assert is_error_metric("kge_np") is False
    assert is_error_metric("kge_non_parametric") is False


def test_kge_np_is_the_default_calibration_objective():
    pytest.importorskip("spotpy")
    from hydrobricks.trainer import SpotpySetup

    setup = SpotpySetup.__new__(SpotpySetup)
    setup.obj_func = None
    assert setup._skill(_SIM, _OBS) == pytest.approx(evaluate(_SIM, _OBS, "kge_np"))
