import json
import logging
import os.path
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import hydrobricks as hb
from hydrobricks.ensemble import run_ensemble

TEST_FILES_DIR = Path(
    os.path.dirname(os.path.realpath(__file__)),
    "..",
    "..",
    "tests",
    "files",
    "catchments",
)
SITTER_DIR = TEST_FILES_DIR / "ch_sitter_appenzell"

PARAMETERS = {
    "A": 200,
    "a_snow": 3,
    "k_slow_1": 0.01,
    "k_slow_2": 0.001,
    "percol": 1,
    "k_quick": 0.05,
}


def results_table():
    """A calibration results table as trainer.get_results returns it."""
    return pd.DataFrame(
        {
            "score": [0.1, 0.9, 0.85, -1e12, 0.7, 0.85, np.nan],
            "a_snow": [1.0, 3.0, 2.0, 4.0, 5.0, 2.0, 6.0],
            "A": [100.0, 200.0, 300.0, 400.0, 500.0, 300.0, 600.0],
        }
    )


def demo_ensemble(**kwargs):
    return hb.ParameterEnsemble(
        results_table(),
        ranges={"a_snow": (0.0, 10.0), "A": (10.0, 1000.0)},
        **kwargs,
    )


# --------------------------------------------------------------------------- #
# ParameterEnsemble: shape, selection, I/O (no model involved)
# --------------------------------------------------------------------------- #
def test_ensemble_shape_and_iteration():
    ens = demo_ensemble()
    assert len(ens) == 7
    assert ens.parameter_names == ["a_snow", "A"]
    assert ens.score_columns == ["score"]
    assert ens.set_ids == [0, 1, 2, 3, 4, 5, 6]
    assert list(ens.table.columns) == ["set_id", "score", "a_snow", "A"]
    assert ens[1] == {"a_snow": 3.0, "A": 200.0}
    assert list(ens)[0] == {"a_snow": 1.0, "A": 100.0}
    assert "7 set(s) of 2 parameter(s)" in repr(ens)


def test_ensemble_needs_a_parameter_column():
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.ParameterEnsemble(pd.DataFrame({"set_id": [0], "score": [0.5]}))
    assert "at least one parameter column" in str(excinfo.value)


def test_select_drops_rejected_and_unscored_sets():
    """A rejected set is stored with a large finite penalty, not an inf: it must
    not be selected as if it were a score."""
    selected = demo_ensemble().select()
    assert selected.set_ids == [1, 2, 4, 0]  # sorted by score, 5 is a duplicate
    assert float(selected.scores.min()) > 0


def test_select_threshold_keep_and_order():
    selected = demo_ensemble().select(threshold=0.5, keep=2)
    assert selected.set_ids == [1, 2]
    assert list(selected.scores) == [0.9, 0.85]
    # The original is untouched.
    assert len(demo_ensemble()) == 7


def test_select_threshold_above_every_score_is_an_error():
    with pytest.raises(hb.DataError) as excinfo:
        demo_ensemble().select(threshold=0.95)
    assert "No parameter set reaches the threshold" in str(excinfo.value)
    assert "0.900" in str(excinfo.value)


def test_select_quantile_keeps_the_best_share():
    selected = demo_ensemble().select(quantile=0.5)
    assert selected.set_ids == [1, 2]


def test_select_deduplicates_within_the_tolerance():
    exact = demo_ensemble().select()
    assert 5 not in exact.set_ids  # set 5 repeats set 2 exactly
    loose = demo_ensemble().select(dedup_tol=0.15)
    # a_snow 3 and 2 differ by 1, i.e. 10 % of the [0, 10] range: merged.
    assert loose.set_ids == [1, 4, 0]


def test_select_rejects_unscored_filters():
    ens = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [1.0, 2.0]}))
    assert ens.score_columns == []
    assert len(ens.select(keep=1)) == 1
    with pytest.raises(hb.ConfigurationError) as excinfo:
        ens.select(threshold=0.5)
    assert "carry no score" in str(excinfo.value)


def test_select_pareto_front_of_a_multi_objective_run():
    table = pd.DataFrame(
        {
            "score1": [0.9, 0.5, 0.7, 0.2],
            "score2": [0.2, 0.9, 0.7, 0.1],
            "a_snow": [1.0, 2.0, 3.0, 4.0],
        }
    )
    ens = hb.ParameterEnsemble(table)
    assert ens.score_columns == ["score1", "score2"]
    front = ens.select(pareto=True)
    assert sorted(front.set_ids) == [0, 1, 2]  # set 3 is dominated
    # Ranking and filtering can target the second objective.
    assert ens.select(objective="score2", keep=1).set_ids == [1]
    with pytest.raises(hb.ConfigurationError):
        demo_ensemble().select(pareto=True)  # single objective


def test_select_warns_when_the_sets_are_nearly_identical(caplog):
    """The trap of using a converging optimizer: the band would be meaningless."""
    table = pd.DataFrame(
        {
            "score": [0.90, 0.899, 0.8989],
            "a_snow": [3.0, 3.001, 3.002],
            "A": [200.0, 200.1, 200.2],
        }
    )
    ens = hb.ParameterEnsemble(
        table, ranges={"a_snow": (0.0, 10.0), "A": (10.0, 1000.0)}
    )
    with caplog.at_level(logging.WARNING):
        ens.select(keep=3)
    assert "nearly identical" in caplog.text
    assert "dds, sceua" in caplog.text


def test_spread_reports_the_covered_range():
    spread = demo_ensemble().select(threshold=0.5).spread()
    assert list(spread.index) == ["a_snow", "A"]
    assert spread.loc["a_snow", "min"] == 2.0
    assert spread.loc["a_snow", "max"] == 5.0
    assert spread.loc["a_snow", "range_covered"] == pytest.approx(0.3)


def test_csv_round_trip(tmp_path):
    ens = demo_ensemble().select(threshold=0.5)
    path = ens.to_csv(tmp_path / "sub" / "sets.csv")
    assert path.is_file()
    back = hb.ParameterEnsemble.from_csv(path)
    assert back.set_ids == ens.set_ids
    assert back.parameter_names == ens.parameter_names
    assert back[0] == ens[0]
    assert back.name == "sets"

    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.ParameterEnsemble.from_csv(tmp_path / "missing.csv")
    assert "does not exist" in str(excinfo.value)


def test_coerce_accepts_the_usual_sources(tmp_path):
    ens = demo_ensemble()
    assert hb.ParameterEnsemble.coerce(ens) is ens
    path = ens.to_csv(tmp_path / "sets.csv")
    assert len(hb.ParameterEnsemble.coerce(str(path))) == 7
    assert len(hb.ParameterEnsemble.coerce(results_table())) == 7
    listed = hb.ParameterEnsemble.coerce([{"a_snow": 1.0}, {"a_snow": 2.0}])
    assert listed.parameter_names == ["a_snow"]
    with pytest.raises(hb.ConfigurationError):
        hb.ParameterEnsemble.coerce(42)


def test_check_reports_unknown_parameters_and_out_of_range_values():
    import hydrobricks.models as models

    parameters = models.Socont(soil_storage_nb=2).generate_parameters()
    ens = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [3.0], "nope": [1.0]}))
    with pytest.raises(hb.ConfigurationError) as excinfo:
        ens.check(parameters)
    assert "'nope' is not a parameter of this model" in str(excinfo.value)

    too_high = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [3.0, 1e6]}))
    with pytest.raises(hb.ConfigurationError) as excinfo:
        too_high.check(parameters)
    assert "above the maximum" in str(excinfo.value)


def test_from_parameter_set_takes_the_current_values():
    import hydrobricks.models as models

    parameters = models.Socont(
        soil_storage_nb=2, surface_runoff="linear_storage"
    ).generate_parameters()
    parameters.set_values(dict(PARAMETERS))
    parameters.allow_changing = ["a_snow", "A"]
    ens = hb.ParameterEnsemble.from_parameter_set(parameters)
    assert len(ens) == 1
    assert ens[0] == {"a_snow": 3.0, "A": 200.0}


# --------------------------------------------------------------------------- #
# run_ensemble: one setup, N runs
# --------------------------------------------------------------------------- #
def minimal_config(tmp_path, **sections):
    """A valid minimal project configuration using the Sitter test data."""
    config = {
        "model": {
            "name": "socont",
            "options": {"soil_storage_nb": 2, "surface_runoff": "linear_storage"},
        },
        "hydro_units": {"file": "hydro_units_elevation.csv"},
        "forcing": {
            "file": "meteo.csv",
            "time": {"column": "date", "format": "%d/%m/%Y"},
            "columns": {
                "precipitation": "precip(mm/day)",
                "temperature": "temp(C)",
                "pet": "pet_sim(mm/day)",
            },
            "ref_elevation": 1250,
        },
        "observations": {
            "file": "discharge.csv",
            "time": {"column": "Date", "format": "%d/%m/%Y"},
            "column": "Discharge (mm/d)",
        },
        "periods": {
            "calibration": ["1981-01-01", "1981-06-30"],
            "validation": ["1981-07-01", "1981-12-31"],
            "spinup": 30,
        },
        "output": str(tmp_path / "output"),
        "parameters": dict(PARAMETERS),
    }
    config.update(sections)
    return config


def test_run_ensemble_runs_every_set_and_scores_them(tmp_path):
    project = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(
        pd.DataFrame({"a_snow": [2.0, 4.0, 6.0], "A": [150.0, 250.0, 350.0]})
    )
    run = run_ensemble(
        project.model,
        project.parameters,
        sets,
        forcing=project.forcing,
        observations=project.observations,
        periods=project.periods,
        metrics=["nse", "kge_2012"],
    )
    assert len(run) == 3
    assert len(run.skipped) == 0
    assert list(run.discharge.columns) == [0, 1, 2]
    assert len(run.discharge) == 365
    # Different parameters, different simulations.
    assert not np.allclose(run.discharge[0], run.discharge[1])

    assert list(run.scores.index) == [0, 1, 2]
    assert ("calibration", "none", "nse") in run.scores.columns
    assert ("validation", "none", "kge_2012") in run.scores.columns

    summary = run.score_summary()
    assert set(summary.columns) == {
        "min",
        "q05",
        "median",
        "q95",
        "max",
        "mean",
        "std",
    }
    assert summary.loc[("calibration", "none", "nse"), "max"] <= 1.0

    band = run.quantiles([0.05, 0.5, 0.95])
    assert list(band.columns) == ["q05", "q50", "q95", "mean"]
    assert (band["q05"] <= band["q95"] + 1e-9).all()

    coverage = run.coverage(project.observations, project.periods)
    assert list(coverage.index) == ["calibration", "validation", "simulation"]
    assert 0.0 <= coverage.loc["calibration", "coverage"] <= 1.0
    assert coverage.loc["calibration", "n"] > 100

    # The project parameters are left as they were.
    assert project.parameters.get("a_snow") == PARAMETERS["a_snow"]


class _Observations:
    """The two attributes the ensemble reads from observations."""

    def __init__(self, series):
        self.time = series.index
        self.data = [series.to_numpy()]


def test_coverage_figures_and_alignment_by_date(tmp_path):
    """Observations are matched by date: a record starting late, or with gaps,
    is compared on the days it has, not offset or rejected."""
    project = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [2.0, 4.0, 6.0]}))
    run = run_ensemble(project.model, project.parameters, sets, forcing=project.forcing)
    full = pd.Series(
        project.observations.data[0], index=pd.DatetimeIndex(project.observations.time)
    )
    complete = run.coverage(project.observations, project.periods)
    assert list(complete.columns) == [
        "nominal",
        "coverage",
        "below",
        "above",
        "band_width",
        "relative_width",
        "interval_score",
        "relative_interval_score",
        "coverage_high",
        "coverage_low",
        "n",
    ]
    assert np.allclose(complete["nominal"], 0.9)
    shares = complete[["coverage", "below", "above"]].sum(axis=1)
    assert np.allclose(shares, 1.0)
    assert (complete["relative_width"] > 0).all()

    # The record starts in April, with a gap in August: fewer days compared,
    # the same verdict on each of them.
    late = full["1981-04-01":].copy()
    late["1981-08-01":"1981-08-10"] = np.nan
    partial = run.coverage(_Observations(late), project.periods)
    assert partial.loc["calibration", "n"] == 91
    assert partial.loc["validation", "n"] == complete.loc["validation", "n"] - 10
    window = full["1981-04-01":"1981-06-30"]
    band = run.quantiles((0.05, 0.95)).loc[window.index]
    inside = ((window >= band["q05"]) & (window <= band["q95"])).mean()
    assert partial.loc["calibration", "coverage"] == pytest.approx(inside)

    with pytest.raises(hb.ConfigurationError):
        run.coverage(project.observations, lower=0.9, upper=0.1)


def test_interval_score_and_nominal_share_by_hand():
    """Three sets, four days: the envelope holds (n-1)/(n+1) = 0.5 nominally,
    and every miss costs its distance over the tail share 1/(n+1) = 0.25."""
    days = pd.date_range("2000-01-01", periods=4)
    run = hb.EnsembleRun(
        ensemble=hb.ParameterEnsemble(pd.DataFrame({"a": [1.0, 2.0, 3.0]})),
        discharge=pd.DataFrame(
            {0: [1.0, 1.0, 1.0, 1.0], 1: [2.0, 2.0, 2.0, 2.0], 2: [3.0] * 4},
            index=days,
        ),
    )
    # Inside, inside (on the edge), 0.5 below, 1 above.
    observed = _Observations(pd.Series([2.0, 3.0, 0.5, 4.0], index=days))

    envelope = run.coverage(observed, lower=0.0, upper=1.0).loc["simulation"]
    assert envelope["nominal"] == pytest.approx(0.5)
    assert envelope["coverage"] == pytest.approx(0.5)
    assert envelope["below"] == pytest.approx(0.25)
    assert envelope["above"] == pytest.approx(0.25)
    assert envelope["band_width"] == pytest.approx(2.0)
    # Mean of 2 + 2 + (2 + 0.5 / 0.25) + (2 + 1 / 0.25) = 14 / 4.
    assert envelope["interval_score"] == pytest.approx(3.5)
    assert envelope["relative_interval_score"] == pytest.approx(3.5 / 2.375)

    # A 25-75 % band: [1.5, 2.5], tails 0.25 each side.
    quartiles = run.coverage(observed, lower=0.25, upper=0.75).loc["simulation"]
    assert quartiles["nominal"] == pytest.approx(0.5)
    # 1 + (1 + 0.5 / 0.25) + (1 + 1 / 0.25) + (1 + 1.5 / 0.25), over 4 days.
    assert quartiles["interval_score"] == pytest.approx(16.0 / 4)


def test_run_ensemble_restores_values_and_writes_everything(tmp_path):
    project = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [2.0, 4.0]}))
    run = run_ensemble(
        project.model,
        project.parameters,
        sets,
        forcing=project.forcing,
        observations=project.observations,
        periods=project.periods,
        metrics=["nse"],
    )
    written = run.to_csv(tmp_path / "ens")
    assert set(written) == {"parameter_sets", "discharge", "quantiles", "scores"}
    long = pd.read_csv(written["scores"])
    assert set(long.columns) == {
        "set_id",
        "period",
        "transform",
        "metric",
        "score",
    }
    # 2 sets x 3 periods (calibration, validation and the full span) x 1 metric
    assert len(long) == 2 * 3 * 1
    assert pd.read_csv(written["discharge"]).shape[1] == 3  # date + 2 sets


def test_run_ensemble_skips_the_sets_it_cannot_run(tmp_path):
    """An out-of-range set is reported, not raised: one bad set must not lose the
    whole ensemble."""
    project = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [3.0, 1e9]}))
    run = run_ensemble(
        project.model,
        project.parameters,
        sets,
        forcing=project.forcing,
        check=False,
    )
    assert len(run) == 1
    assert run.skipped["set_id"].tolist() == [1]
    assert "outside its allowed range" in run.skipped["reason"].iloc[0]


def test_run_ensemble_without_discharge_only_scores(tmp_path):
    project = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [2.0, 4.0]}))
    run = run_ensemble(
        project.model,
        project.parameters,
        sets,
        forcing=project.forcing,
        observations=project.observations,
        periods=project.periods,
        metrics=["nse"],
        keep_discharge=False,
    )
    assert run.discharge is None
    assert run.scores is not None
    with pytest.raises(hb.DataError) as excinfo:
        run.quantiles()
    assert "keep_discharge=True" in str(excinfo.value)


def test_run_ensemble_respatializes_a_forcing_parameter(tmp_path):
    """A parameter feeding the forcing spatialization only reaches the model
    through the forcing, so it must be replayed for every set."""
    config = minimal_config(tmp_path)
    config["forcing"]["precipitation"] = {"correction_factor": "param:p_factor"}
    config["data_parameters"] = {"p_factor": {"value": 1.0, "min": 0.5, "max": 1.5}}
    project = hb.load_project(config, base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(pd.DataFrame({"p_factor": [0.6, 1.4]}))
    run = run_ensemble(
        project.model,
        project.parameters,
        sets,
        forcing=project.forcing,
        observations=project.observations,
        periods=project.periods,
        metrics=["nse"],
    )
    assert len(run) == 2
    # More precipitation, more discharge: the correction really was applied.
    assert run.discharge[1].sum() > run.discharge[0].sum() * 1.5

    with pytest.raises(hb.ConfigurationError) as excinfo:
        run_ensemble(project.model, project.parameters, sets)
    assert "spatialized again" in str(excinfo.value)


# --------------------------------------------------------------------------- #
# The band plot
# --------------------------------------------------------------------------- #
@pytest.fixture
def plt():
    """matplotlib with a non-interactive backend; figures closed afterwards."""
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as pyplot

    yield pyplot
    pyplot.close("all")


def _scored_run(tmp_path, **kwargs):
    project = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(
        pd.DataFrame(
            {
                "score": [0.6, 0.8, 0.7],
                "a_snow": [2.0, 4.0, 6.0],
                "A": [150.0, 250.0, 350.0],
            }
        ),
        name="sitter",
    )
    run = run_ensemble(
        project.model,
        project.parameters,
        sets,
        forcing=project.forcing,
        **kwargs,
    )
    return project, run


def test_plot_draws_the_band_the_median_the_best_set_and_the_observations(
    tmp_path, plt
):
    project, run = _scored_run(tmp_path)
    ax = run.plot(
        observations=project.observations,
        period="validation",
        periods=project.periods,
        path=tmp_path / "figures" / "band.png",
    )
    labels = [text.get_text() for text in ax.get_legend().get_texts()]
    assert labels[0] == "5-95 % band (3 sets)"
    assert "median" in labels
    assert "best set (1)" in labels  # the highest selection score
    observed = [label for label in labels if label.startswith("observed")]
    assert len(observed) == 1 and "% inside the band" in observed[0]
    assert ax.get_title() == "sitter - validation"
    assert (tmp_path / "figures" / "band.png").stat().st_size > 0

    # The window is the validation period, and the figure counts the same
    # share of observations as coverage() does.
    days = [line for line in ax.get_lines() if line.get_label() == "median"][0]
    assert len(days.get_xdata()) == 184
    share = run.coverage(project.observations, project.periods).loc[
        "validation", "coverage"
    ]
    assert f"({100 * share:.0f} % inside the band)" in observed[0]


def test_plot_windows_and_options(tmp_path, plt):
    project, run = _scored_run(tmp_path)

    ax = run.plot(period=("1981-03-01", "1981-03-31"), log=True, best=False)
    assert ax.get_yscale() == "log"
    assert ax.get_title() == "sitter - 1981-03-01 to 1981-03-31"
    labels = [text.get_text() for text in ax.get_legend().get_texts()]
    assert labels == ["5-95 % band (3 sets)", "median"]

    _, existing = plt.subplots()
    assert run.plot(ax=existing, lower=0.25, upper=0.75, median=False) is existing
    envelope = run.plot(lower=0.0, upper=1.0)
    assert envelope.get_legend().get_texts()[0].get_text() == "envelope of the 3 sets"

    with pytest.raises(hb.ConfigurationError) as excinfo:
        run.plot(period="validation")
    assert "pass periods=" in str(excinfo.value)
    with pytest.raises(hb.ConfigurationError) as excinfo:
        run.plot(period="spring", periods=project.periods)
    assert "Declared periods: calibration, validation" in str(excinfo.value)
    with pytest.raises(hb.ConfigurationError) as excinfo:
        run.plot(lower=0.9, upper=0.1)
    assert "0 <= lower < upper <= 1" in str(excinfo.value)
    with pytest.raises(hb.DataError) as excinfo:
        run.plot(period=("1990-01-01", "1990-12-31"))
    assert "no time step" in str(excinfo.value)


def test_plot_without_a_single_score_skips_the_best_set(tmp_path, plt):
    project = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [2.0, 4.0]}))
    run = run_ensemble(project.model, project.parameters, sets, forcing=project.forcing)
    labels = [t.get_text() for t in run.plot().get_legend().get_texts()]
    assert not any(label.startswith("best set") for label in labels)


def test_plot_needs_the_series(tmp_path, plt):
    _, run = _scored_run(tmp_path, keep_discharge=False)
    with pytest.raises(hb.DataError) as excinfo:
        run.plot()
    assert "keep_discharge=True" in str(excinfo.value)


def test_project_plots_the_band_per_period(tmp_path, plt):
    sets_file = tmp_path / "sets.csv"
    sets_file.write_text("set_id,a_snow,A\n0,2.5,180\n1,4.5,320\n", encoding="utf-8")
    config = minimal_config(tmp_path)
    config["ensemble"] = {"file": str(sets_file), "metrics": ["nse"], "plot": True}
    project = hb.load_project(config, base_dir=SITTER_DIR)
    project.run_ensemble()
    out = Path(project.output_dir) / "ensemble"
    assert sorted(p.name for p in out.glob("band_*.png")) == [
        "band_calibration.png",
        "band_validation.png",
    ]
    assert plt.get_fignums() == []  # the figures are closed once written

    config["ensemble"]["plot"] = "yes"
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "ensemble.plot" in str(excinfo.value)


# --------------------------------------------------------------------------- #
# run_ensemble on several workers
# --------------------------------------------------------------------------- #
def _project_factory(config):
    """A setup_factory building independent copies of a test project."""

    def factory():
        copy = hb.load_project(config, base_dir=SITTER_DIR)
        return copy.model, copy.parameters, copy.forcing

    return factory


def _run_both_ways(config, sets, **kwargs):
    """The same ensemble run sequentially, then on three workers."""
    runs = []
    for workers in (1, 3):
        project = hb.load_project(config, base_dir=SITTER_DIR)
        runs.append(
            run_ensemble(
                project.model,
                project.parameters,
                sets,
                forcing=project.forcing,
                observations=project.observations,
                periods=project.periods,
                metrics=["nse", "kge_2012"],
                workers=workers,
                setup_factory=_project_factory(config),
                **kwargs,
            )
        )
    return runs


def test_run_ensemble_on_workers_matches_the_sequential_run(tmp_path):
    """Threads change the speed, never the result: same series, same scores,
    same order, same skipped sets."""
    config = minimal_config(tmp_path)
    sets = hb.ParameterEnsemble(
        pd.DataFrame(
            {
                "a_snow": [2.0, 3.0, 1e9, 5.0, 6.0, 7.0, 4.0],
                "A": [150.0, 200.0, 250.0, 300.0, 350.0, 400.0, 450.0],
            }
        )
    )
    sequential, threaded = _run_both_ways(config, sets, check=False)

    assert list(threaded.discharge.columns) == [0, 1, 3, 4, 5, 6]
    pd.testing.assert_frame_equal(threaded.discharge, sequential.discharge)
    pd.testing.assert_frame_equal(threaded.scores, sequential.scores)
    pd.testing.assert_frame_equal(threaded.skipped, sequential.skipped)
    assert threaded.skipped["set_id"].tolist() == [2]
    pd.testing.assert_frame_equal(threaded.ensemble.table, sequential.ensemble.table)


def test_run_ensemble_on_workers_respatializes_in_each_worker(tmp_path):
    """Each worker replays its own forcing for a forcing parameter."""
    config = minimal_config(tmp_path)
    config["forcing"]["precipitation"] = {"correction_factor": "param:p_factor"}
    config["data_parameters"] = {"p_factor": {"value": 1.0, "min": 0.5, "max": 1.5}}
    sets = hb.ParameterEnsemble(
        pd.DataFrame({"p_factor": [0.6, 1.4, 0.8, 1.2, 1.0], "a_snow": [3.0] * 5})
    )
    sequential, threaded = _run_both_ways(config, sets)
    pd.testing.assert_frame_equal(threaded.discharge, sequential.discharge)
    assert threaded.discharge[1].sum() > threaded.discharge[0].sum() * 1.5


def test_run_ensemble_workers_keep_the_reference_values(tmp_path):
    """The parameters left out of the sets take the caller's current values in
    every worker, not the ones the factory loads from the file."""
    config = minimal_config(tmp_path)
    sets = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [2.0, 3.0, 4.0, 5.0]}))
    runs = []
    for workers in (1, 2):
        project = hb.load_project(config, base_dir=SITTER_DIR)
        project.parameters.set_values({"A": 400.0})  # e.g. after a calibration
        runs.append(
            run_ensemble(
                project.model,
                project.parameters,
                sets,
                forcing=project.forcing,
                workers=workers,
                setup_factory=_project_factory(config),
            )
        )
        assert project.parameters.get("A") == 400.0
    pd.testing.assert_frame_equal(runs[1].discharge, runs[0].discharge)


def test_run_ensemble_reports_progress_from_every_worker(tmp_path):
    config = minimal_config(tmp_path)
    project = hb.load_project(config, base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [2.0, 3.0, 4.0, 5.0, 6.0]}))
    done = []
    run_ensemble(
        project.model,
        project.parameters,
        sets,
        forcing=project.forcing,
        workers=2,
        setup_factory=_project_factory(config),
        on_done=lambda position, set_id, reason: done.append((position, reason)),
    )
    assert sorted(done) == [(i, None) for i in range(5)]


def test_run_ensemble_stops_every_worker_on_a_failure(tmp_path):
    """A failure outside a set (here in the progress callback) is not one bad
    set: it stops the run and is raised."""
    config = minimal_config(tmp_path)
    project = hb.load_project(config, base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(pd.DataFrame({"a_snow": np.linspace(2, 6, 12)}))
    calls = []

    def on_done(position, set_id, reason):
        calls.append(position)
        raise RuntimeError("progress bar broke")

    with pytest.raises(RuntimeError, match="progress bar broke"):
        run_ensemble(
            project.model,
            project.parameters,
            sets,
            forcing=project.forcing,
            workers=2,
            setup_factory=_project_factory(config),
            on_done=on_done,
        )
    assert len(calls) <= 2  # each worker stops after its own failure
    assert project.parameters.get("a_snow") == PARAMETERS["a_snow"]


def test_run_ensemble_workers_arguments(tmp_path):
    config = minimal_config(tmp_path)
    project = hb.load_project(config, base_dir=SITTER_DIR)
    sets = hb.ParameterEnsemble(pd.DataFrame({"a_snow": [2.0, 3.0]}))
    args = (project.model, project.parameters, sets)

    with pytest.raises(hb.ConfigurationError) as excinfo:
        run_ensemble(*args, forcing=project.forcing, workers=2)
    assert "pass setup_factory=" in str(excinfo.value)

    for workers in (0, -1, 1.5, True):
        with pytest.raises(hb.ConfigurationError) as excinfo:
            run_ensemble(*args, forcing=project.forcing, workers=workers)
        assert "workers must be a positive integer" in str(excinfo.value)

    with pytest.raises(hb.ConfigurationError) as excinfo:
        run_ensemble(
            *args, forcing=project.forcing, workers=2, setup_factory=lambda: None
        )
    assert "(model, parameters, forcing) triple" in str(excinfo.value)

    other = hb.models.Socont(soil_storage_nb=1).generate_parameters()
    with pytest.raises(hb.ConfigurationError) as excinfo:
        run_ensemble(
            *args,
            forcing=project.forcing,
            workers=2,
            setup_factory=lambda: (project.model, other, None),
        )
    assert "does not hold the same parameters" in str(excinfo.value)


def test_project_runs_the_ensemble_on_workers(tmp_path):
    sets_file = tmp_path / "sets.csv"
    sets_file.write_text(
        "set_id,a_snow,A\n0,2.5,180\n1,4.5,320\n2,3.5,250\n", encoding="utf-8"
    )
    config = minimal_config(tmp_path)
    config["ensemble"] = {"file": str(sets_file), "metrics": ["nse"], "workers": 3}
    project = hb.load_project(config, base_dir=SITTER_DIR)
    assert project.ensemble["workers"] == 3
    threaded = project.run_ensemble(save=False)
    sequential = project.run_ensemble(save=False, workers=1)
    pd.testing.assert_frame_equal(threaded.discharge, sequential.discharge)
    pd.testing.assert_frame_equal(threaded.scores, sequential.scores)

    config["ensemble"]["workers"] = 0
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "ensemble.workers: expected the number of sets" in str(excinfo.value)


# --------------------------------------------------------------------------- #
# From a calibration
# --------------------------------------------------------------------------- #
def test_from_sampler_selects_real_values_in_skill_space(tmp_path):
    pytest.importorskip("spotpy")
    import hydrobricks.trainer as trainer

    config = minimal_config(tmp_path)
    config["calibration"] = {
        "algorithm": "mc",
        "repetitions": 8,
        "objective": "nse",
        "parameters": ["a_snow", "k_slow_1"],
    }
    project = hb.load_project(config, base_dir=SITTER_DIR)
    best = project.calibrate(seed=42)
    sampler = best["sampler"]

    ens = hb.ParameterEnsemble.from_sampler(sampler, keep=3)
    assert len(ens) <= 3
    assert ens.parameter_names == ["a_snow", "k_slow_1"]
    # k_slow_1 carries a log transform: the stored values are in optimizer
    # space, the ensemble must hold real ones (inside the parameter range).
    assert (ens.values["k_slow_1"] >= 0.0001).all()
    assert ens.ranges["a_snow"] == pytest.approx((0.0, 12.0), abs=12.0)
    # Scores are skills (higher is better) and sorted.
    scores = list(ens.scores)
    assert scores == sorted(scores, reverse=True)
    assert max(scores) == pytest.approx(best["score"])

    results = trainer.get_results(sampler)
    assert len(hb.ParameterEnsemble.from_results(results, keep=2)) <= 2


# --------------------------------------------------------------------------- #
# Project files: the 'ensemble' section
# --------------------------------------------------------------------------- #
def test_project_ensemble_section_validation(tmp_path):
    config = minimal_config(tmp_path)
    config["ensemble"] = {"keep": 0, "quantile": 2, "treshold": 0.5}  # codespell:ignore
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "ensemble.keep: expected the number of sets" in message
    assert "ensemble.quantile: expected a quantile in [0, 1)" in message
    assert "ensemble: unknown key 'treshold'" in message  # codespell:ignore
    assert "did you mean 'threshold'" in message


def test_project_ensemble_needs_something_to_do(tmp_path):
    config = minimal_config(tmp_path)
    config["ensemble"] = {}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "ensemble: nothing to do" in str(excinfo.value)


def test_project_ensemble_selection_needs_a_calibration(tmp_path):
    config = minimal_config(tmp_path)
    config["ensemble"] = {"keep": 10}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "selected out of a calibration" in str(excinfo.value)


def test_project_runs_the_sets_of_a_declared_file(tmp_path):
    """An 'ensemble' section with a file alone runs those sets, wherever they
    come from (no calibration involved)."""
    sets_file = SITTER_DIR / "ensemble_sets_test.csv"
    sets_file.write_text("set_id,a_snow,A\n0,2.5,180\n1,4.5,320\n", encoding="utf-8")
    try:
        config = minimal_config(tmp_path)
        config["ensemble"] = {
            "file": "ensemble_sets_test.csv",
            "metrics": ["nse"],
            "quantiles": [0.1, 0.9],
        }
        project = hb.load_project(config, base_dir=SITTER_DIR)
        assert project.parameter_sets_file == sets_file
        run = project.run_ensemble()
    finally:
        sets_file.unlink()

    assert len(run) == 2
    out = Path(project.output_dir) / "ensemble"
    assert (out / "parameter_sets.csv").is_file()
    assert (out / "discharge.csv").is_file()
    assert (out / "scores.csv").is_file()
    band = pd.read_csv(out / "quantiles.csv")
    assert set(band.columns) == {"date", "q10", "q90", "mean"}
    # The band is the outermost of the quantiles: 10-90 % here.
    coverage = pd.read_csv(out / "coverage.csv", index_col="period")
    assert list(coverage.index) == ["calibration", "validation", "simulation"]
    assert (coverage["lower"] == 0.1).all() and (coverage["upper"] == 0.9).all()
    assert coverage.loc["validation", "coverage"] == pytest.approx(
        run.coverage(project.observations, project.periods, 0.1, 0.9).loc[
            "validation", "coverage"
        ]
    )


def test_project_without_ensemble_section_refuses_to_run_one(tmp_path):
    project = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    with pytest.raises(hb.ConfigurationError) as excinfo:
        project.run_ensemble()
    assert "No parameter sets to run" in str(excinfo.value)


def test_project_calibrate_retains_and_runs_the_ensemble(tmp_path):
    pytest.importorskip("spotpy")
    config = minimal_config(tmp_path)
    config["calibration"] = {
        "algorithm": "mc",
        "repetitions": 6,
        "objective": "nse",
        "parameters": ["a_snow", "A"],
    }
    config["ensemble"] = {
        "keep": 3,
        "threshold": -10,
        "file": "sets.csv",
        "metrics": ["nse"],
    }
    project = hb.load_project(config, base_dir=SITTER_DIR)
    best = project.calibrate(seed=1)

    ens = best["ensemble"]
    assert isinstance(ens, hb.ParameterEnsemble)
    assert 1 <= len(ens) <= 3
    written = Path(project.output_dir) / "sets.csv"
    assert written.is_file()
    assert project.parameter_sets is ens

    # The retained sets run without being named again.
    project.run()
    run = project.run_ensemble()
    assert len(run) == len(ens)
    assert run.scores is not None
    assert ("calibration", "none", "nse") in run.scores.columns


# --------------------------------------------------------------------------- #
# Study files: a parameter ensemble per job
# --------------------------------------------------------------------------- #
def demo_study(tmp_path, **base):
    config = {
        "name": "ensemble-demo",
        "output": str(tmp_path / "study"),
        "base": {
            "model": {
                "name": "socont",
                "options": {"soil_storage_nb": 2, "surface_runoff": "linear_storage"},
            },
            "hydro_units": {"file": "ch_sitter_appenzell/hydro_units_elevation.csv"},
            "forcing": {
                "file": "ch_sitter_appenzell/meteo.csv",
                "time": {"column": "date", "format": "%d/%m/%Y"},
                "columns": {
                    "precipitation": "precip(mm/day)",
                    "temperature": "temp(C)",
                    "pet": "pet_sim(mm/day)",
                },
                "ref_elevation": 1250,
            },
            "observations": {
                "file": "ch_sitter_appenzell/discharge.csv",
                "time": {"column": "Date", "format": "%d/%m/%Y"},
                "column": "Discharge (mm/d)",
            },
            "periods": {
                "calibration": ["1981-01-01", "1981-06-30"],
                "validation": ["1981-07-01", "1981-12-31"],
                "spinup": 30,
            },
            "parameters": dict(PARAMETERS),
            "calibration": {
                "algorithm": "mc",
                "repetitions": 4,
                "parameters": ["a_snow", "A"],
            },
        },
        "matrix": {"objective": ["nse"]},
        "evaluation": {"metrics": ["nse"], "transforms": ["none"]},
    }
    config["base"].update(base)
    return config


def test_study_job_runs_its_parameter_ensemble(tmp_path):
    pytest.importorskip("spotpy")
    config = demo_study(tmp_path, ensemble={"keep": 2, "threshold": -10})
    study = hb.load_study(config, base_dir=TEST_FILES_DIR)
    study.run_all()

    record = json.loads((study.results_dir / "nse.json").read_text(encoding="utf-8"))
    assert 1 <= record["ensemble"]["size"] <= 2
    assert record["ensemble"]["skipped"] == 0
    assert record["ensemble_scores"]
    assert set(record["ensemble_scores"][0]) == {
        "set_id",
        "period",
        "transform",
        "metric",
        "score",
    }

    table = study.assess_ensemble()
    assert (study.results_dir / "ensemble_scores.csv").is_file()
    assert set(table.columns) == {
        "objective",
        "job_id",
        "set_id",
        "period",
        "eval_transform",
        "eval_metric",
        "score",
    }
    assert set(table["period"]) == {"calibration", "validation", "simulation"}

    band = study.band(period="validation", quantiles=(0.05, 0.95))
    assert list(band.index) == ["nse"]
    assert ("none", "nse", "q05") in band.columns
    assert ("none", "nse", "q95") in band.columns
    assert (band[("none", "nse", "q05")] <= band[("none", "nse", "q95")]).all()

    # The coverage of the band, per period, recorded and aggregated.
    assert [row["period"] for row in record["ensemble_coverage"]] == [
        "calibration",
        "validation",
        "simulation",
    ]
    coverage = study.assess_coverage()
    assert (study.results_dir / "ensemble_coverage.csv").is_file()
    assert list(coverage.columns[:4]) == ["objective", "job_id", "period", "lower"]
    assert {"coverage", "below", "above", "relative_width", "n"} <= set(
        coverage.columns
    )
    assert coverage["upper"].iloc[0] == 0.95
    assert ((coverage["coverage"] >= 0) & (coverage["coverage"] <= 1)).all()


def _seeded_study(tmp_path, **base):
    """Three calibrations of the same setup, differing by their seed."""
    config = demo_study(tmp_path, **base)
    config["matrix"]["calibration.seed"] = [11, 12, 13]
    return hb.load_study(config, base_dir=TEST_FILES_DIR)


def test_study_combines_the_best_set_of_each_seed(tmp_path):
    pytest.importorskip("spotpy")
    study = _seeded_study(tmp_path, ensemble={"keep": 2, "quantiles": [0, 1]})
    study.run_all()

    table = study.combine_ensembles(across="calibration.seed", how="best")
    assert set(table["period"]) == {"calibration", "validation", "simulation"}
    assert (table["sets"] == 3).all()
    assert (table["combination"] == "best_calibration.seed").all()
    assert (table["cell"] == "nse").all()
    assert "calibration.seed" not in table.columns
    # The envelope of 3 sets holds (3 - 1) / (3 + 1) of the observations.
    assert np.allclose(table["nominal"], 0.5)
    assert {"coverage", "interval_score", "relative_interval_score"} <= set(
        table.columns
    )

    out = study.output_dir / "combined" / "best_calibration.seed" / "nse"
    sets = pd.read_csv(out / "ensemble" / "parameter_sets.csv")
    assert sorted(sets["source"]) == sorted(job.id for job in study.jobs)
    # The best set of each seed, with its calibration score.
    for _, row in sets.iterrows():
        record = json.loads(
            (study.results_dir / f"{row['source']}.json").read_text(encoding="utf-8")
        )
        assert row["score"] == pytest.approx(record["calibration_score"])
        assert row["a_snow"] == pytest.approx(record["best_parameters"]["a_snow"])
    assert (study.results_dir / "combined_best_calibration.seed_coverage.csv").is_file()
    assert (study.results_dir / "combined_best_calibration.seed_scores.csv").is_file()


def test_study_pools_the_retained_sets_of_the_seeds(tmp_path):
    pytest.importorskip("spotpy")
    study = _seeded_study(tmp_path, ensemble={"keep": 2})
    study.run_all()

    table = study.combine_ensembles(
        across="calibration.seed", how="pooled", name="pool"
    )
    assert (table["sets"] == 3).all()  # one per seed by default
    sets = pd.read_csv(
        study.output_dir
        / "combined"
        / "pool"
        / "nse"
        / "ensemble"
        / "parameter_sets.csv"
    )
    # The best 3 of the 6 retained sets (2 per seed), best first.
    retained = pd.concat(
        pd.read_csv(study.output_dir / "jobs" / job.id / "parameter_sets.csv")
        for job in study.jobs
    )
    assert list(sets["score"]) == pytest.approx(
        sorted(retained["score"], reverse=True)[:3]
    )
    assert list(sets["set_id"]) == [0, 1, 2]

    # Within each job: the best set of its 2 retained ones, one cell per job.
    alone = study.combine_ensembles(across=None, how="pooled", keep=1)
    assert sorted(alone["cell"].unique()) == sorted(job.id for job in study.jobs)
    assert (alone["sets"] == 1).all()
    assert (alone["combination"] == "pooled_job").all()
    # One project serves the three jobs (they differ by their seed only), each
    # cell still writes to its own folder.
    for job in study.jobs:
        folder = study.output_dir / "combined" / "pooled_job" / job.id / "ensemble"
        assert len(pd.read_csv(folder / "parameter_sets.csv")) == 1
        assert (folder / "coverage.csv").is_file()
    assert "calibration.seed" in alone.columns

    with pytest.raises(hb.ConfigurationError) as excinfo:
        study.combine_ensembles(across="seed")
    assert "not a dimension of the study" in str(excinfo.value)
    with pytest.raises(hb.ConfigurationError) as excinfo:
        study.combine_ensembles(across="calibration.seed", how="mean")
    assert "'best' or 'pooled'" in str(excinfo.value)


def test_study_pooling_needs_retained_sets(tmp_path):
    pytest.importorskip("spotpy")
    study = _seeded_study(tmp_path)
    study.run_all()
    with pytest.raises(hb.ConfigurationError) as excinfo:
        study.combine_ensembles(across="calibration.seed", how="pooled")
    assert "retained no parameter sets to pool" in str(excinfo.value)
    # The best set of each seed needs nothing but the job records.
    table = study.combine_ensembles(across="calibration.seed")
    assert (table["sets"] == 3).all()


def test_study_without_ensemble_says_so(tmp_path):
    pytest.importorskip("spotpy")
    study = hb.load_study(demo_study(tmp_path), base_dir=TEST_FILES_DIR)
    study.run_all()
    with pytest.raises(hb.ConfigurationError) as excinfo:
        study.assess_ensemble()
    assert "ran a parameter ensemble" in str(excinfo.value)
    with pytest.raises(hb.ConfigurationError) as excinfo:
        study.assess_coverage()
    assert "recorded the coverage" in str(excinfo.value)


def test_study_uncalibrated_job_skips_the_ensemble(tmp_path):
    """A job that is not calibrated has no sets to select from; it is still
    assessed on its single parameter set."""
    config = demo_study(tmp_path, ensemble={"keep": 2, "threshold": -10})
    config["base"]["calibration"]["repetitions"] = 0
    study = hb.load_study(config, base_dir=TEST_FILES_DIR)
    study.run_all()
    record = json.loads((study.results_dir / "nse.json").read_text(encoding="utf-8"))
    assert "ensemble" not in record
    assert record["scores"]


def test_dedup_and_spread_measure_log_scaled_parameters_in_decades():
    """A log-scaled parameter is compared in decades, not in real units."""
    import math

    from hydrobricks.parameters import ParameterTransform

    table = pd.DataFrame({"score": [0.9, 0.8, 0.7, 0.6], "k": [1e-4, 1e-3, 0.5, 0.55]})
    ranges = {"k": (1e-4, 1.0)}
    linear = hb.ParameterEnsemble(table, ranges=ranges)
    # 1e-4 and 1e-3 differ by 0.09 % of the range: the same in real units.
    assert linear.select(dedup_tol=0.1).set_ids == [0, 2]

    transforms = {"k": ParameterTransform(math.log, math.exp, scale="log")}
    log = hb.ParameterEnsemble(table, ranges=ranges, transforms=transforms)
    # A decade apart, a quarter of the 4-decade range: distinct.
    selected = log.select(dedup_tol=0.1)
    assert selected.set_ids == [0, 1, 2]
    assert selected.transforms == transforms

    first_two = hb.ParameterEnsemble(
        table.iloc[:2], ranges=ranges, transforms=transforms
    )
    assert first_two.spread().loc["k", "range_covered"] == pytest.approx(0.25)


def test_from_sampler_ranges_and_transforms_follow_the_parameter_set():
    from hydrobricks.ensemble import parameter_transforms

    parameters = hb.models.Socont(soil_storage_nb=2).generate_parameters()
    transforms = parameter_transforms(parameters, ["k_slow_1", "a_snow", "A"])
    assert set(transforms) == {"k_slow_1", "A"}
