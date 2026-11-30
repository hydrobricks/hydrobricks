import json
import os.path
from pathlib import Path

import numpy as np
import pytest

import hydrobricks as hb
from hydrobricks.study import (
    _deep_merge,
    _resolve_matrix,
    _sanitize,
    _set_dotted,
)

TEST_FILES_DIR = Path(
    os.path.dirname(os.path.realpath(__file__)),
    "..",
    "..",
    "tests",
    "files",
    "catchments",
)

PARAMETERS = {
    "A": 200,
    "a_snow": 3,
    "k_slow_1": 0.01,
    "k_slow_2": 0.001,
    "percol": 1,
    "k_quick": 0.05,
}


# --------------------------------------------------------------------------- #
# Matrix resolution helpers (pure)
# --------------------------------------------------------------------------- #
def test_deep_merge_nested_and_replace():
    base = {"a": {"x": 1, "y": 2}, "b": [1, 2], "c": 3}
    patch = {"a": {"y": 20, "z": 30}, "b": [9]}
    merged = _deep_merge(base, patch)
    assert merged == {"a": {"x": 1, "y": 20, "z": 30}, "b": [9], "c": 3}
    assert base["a"] == {"x": 1, "y": 2}  # The base is not mutated.


def test_set_dotted_creates_nested_keys():
    config = {"calibration": {"algorithm": "sceua"}}
    _set_dotted(config, "calibration.objective", "nse")
    _set_dotted(config, "model.options.soil_storage_nb", 2)
    assert config["calibration"] == {"algorithm": "sceua", "objective": "nse"}
    assert config["model"] == {"options": {"soil_storage_nb": 2}}


def test_sanitize_values():
    assert _sanitize("power(0.2)") == "power-0.2"
    assert _sanitize("kge_2012") == "kge_2012"
    assert _sanitize(0.5) == "0.5"


def test_matrix_product_order_and_shorthands():
    errors = []
    dims, combos = _resolve_matrix(
        {
            "matrix": {
                "objective": ["nse", "kge_2012"],
                "transform": ["none", "power(0.2)"],
            }
        },
        variants={},
        errors=errors,
    )
    assert errors == []
    assert dims == ["objective", "transform"]
    assert len(combos) == 4
    assert combos[0] == {"objective": "nse", "transform": "none"}
    assert combos[-1] == {"objective": "kge_2012", "transform": "power(0.2)"}


def test_matrix_exclude_and_include():
    matrix = {
        "objective": ["nse", "kge_2012"],
        "transform": ["none", "power(0.2)"],
        "exclude": [{"objective": "kge_2012", "transform": "power(0.2)"}],
        "include": [{"objective": "nse", "transform": "log"}],
    }
    errors = []
    dims, combos = _resolve_matrix({"matrix": matrix}, variants={}, errors=errors)
    assert errors == []
    assert len(combos) == 4  # 4 - 1 excluded + 1 included
    assert {"objective": "kge_2012", "transform": "power(0.2)"} not in combos
    assert combos[-1] == {"objective": "nse", "transform": "log"}


def test_matrix_include_must_value_every_dimension():
    matrix = {
        "objective": ["nse"],
        "transform": ["none"],
        "include": [{"objective": "kge_2012"}],
    }
    errors = []
    _resolve_matrix({"matrix": matrix}, variants={}, errors=errors)
    assert any("must value every dimension" in e for e in errors)


def test_matrix_unknown_dimension_reported():
    errors = []
    _resolve_matrix({"matrix": {"catchment": ["a"]}}, variants={}, errors=errors)
    assert any("unknown dimension" in e for e in errors)


def test_matrix_dotted_dimension_allowed():
    errors = []
    dims, combos = _resolve_matrix(
        {"matrix": {"calibration.algorithm": ["sceua", "mc"]}},
        variants={},
        errors=errors,
    )
    assert errors == []
    assert combos == [
        {"calibration.algorithm": "sceua"},
        {"calibration.algorithm": "mc"},
    ]


def test_matrix_missing_variant_value_reported():
    errors = []
    _resolve_matrix(
        {"matrix": {"catchment": ["a", "b"]}},
        variants={"catchment": {"a": {}}},
        errors=errors,
    )
    assert any("no variant patch for 'b'" in e for e in errors)


# --------------------------------------------------------------------------- #
# load_study on real project configs
# --------------------------------------------------------------------------- #
def demo_study(tmp_path, repetitions=2):
    return {
        "name": "demo",
        "output": str(tmp_path / "study"),
        "base": {
            "model": {
                "name": "socont",
                "options": {"soil_storage_nb": 2, "surface_runoff": "linear_storage"},
            },
            "forcing": {
                "time": {"column": "date", "format": "%d/%m/%Y"},
                "columns": {
                    "precipitation": "precip(mm/day)",
                    "temperature": "temp(C)",
                    "pet": "pet_sim(mm/day)",
                },
                "ref_elevation": 1250,
            },
            "observations": {
                "time": {"column": "Date", "format": "%d/%m/%Y"},
                "column": "Discharge (mm/d)",
            },
            "periods": {
                "calibration": ["1981-01-01", "1981-12-31"],
                "validation": ["1982-01-01", "1982-12-31"],
                "spinup": 60,
            },
            "parameters": dict(PARAMETERS),
            "calibration": {
                "algorithm": "mc",
                "repetitions": repetitions,
                "parameters": ["a_snow", "A"],
            },
        },
        "variants": {
            "catchment": {
                "appenzell": {
                    "hydro_units": {
                        "file": "ch_sitter_appenzell/hydro_units_elevation.csv"
                    },
                    "forcing": {"file": "ch_sitter_appenzell/meteo.csv"},
                    "observations": {"file": "ch_sitter_appenzell/discharge.csv"},
                },
                "stgallen": {
                    "hydro_units": {"file": "ch_sitter_stgallen/elevation_bands.csv"},
                    "forcing": {"file": "ch_sitter_stgallen/meteo.csv"},
                    "observations": {"file": "ch_sitter_stgallen/discharge.csv"},
                },
            },
        },
        "matrix": {
            "catchment": ["appenzell", "stgallen"],
            "objective": ["nse", "kge_2012"],
        },
        "evaluation": {
            "metrics": ["nse"],
            "transforms": ["none", "power(0.2)"],
        },
    }


def test_load_study_builds_jobs(tmp_path):
    study = hb.load_study(demo_study(tmp_path), base_dir=TEST_FILES_DIR)
    assert study.name == "demo"
    assert study.dimensions == ["catchment", "objective"]
    assert [job.id for job in study.jobs] == [
        "appenzell__nse",
        "appenzell__kge_2012",
        "stgallen__nse",
        "stgallen__kge_2012",
    ]
    job = study.job("stgallen__kge_2012")
    assert job.values == {"catchment": "stgallen", "objective": "kge_2012"}
    assert job.config["calibration"]["objective"] == "kge_2012"
    assert job.config["hydro_units"]["file"].startswith("ch_sitter_stgallen")
    assert job.config["output"].endswith(os.path.join("jobs", "stgallen__kge_2012"))
    assert job.config["cache"] == str(tmp_path / "study" / "cache")

    with pytest.raises(hb.ConfigurationError) as excinfo:
        study.job("stgallen__kge")
    assert "Did you mean" in str(excinfo.value)


def test_study_validate_checks_each_job(tmp_path):
    config = demo_study(tmp_path)
    config["variants"]["catchment"]["stgallen"]["hydro_units"]["file"] = "missing.csv"
    config["base"]["calibration"]["parameters_typo"] = ["a_snow"]
    study = hb.load_study(config, base_dir=TEST_FILES_DIR)  # Loads fine.
    with pytest.raises(hb.ConfigurationError) as excinfo:
        study.validate()
    message = str(excinfo.value)
    assert "job 'stgallen__nse': " in message
    assert "missing.csv" in message
    assert "unknown key 'parameters_typo'" in message


def test_study_snow_to_ice_methods(tmp_path):
    """Every snow-to-ice method can be selected per job: the two continuous
    processes through the model options, the yearly transfer as an action."""
    config = demo_study(tmp_path)
    config["variants"]["snow_to_ice"] = {
        "none": {},
        "constant": {
            "model": {
                "options": {"snow_ice_transformation": "transform:snow_ice_constant"}
            }
        },
        "swat": {
            "model": {"options": {"snow_ice_transformation": "transform:snow_ice_swat"}}
        },
        "yearly": {"actions": {"snow_to_ice": {"update_month": "October"}}},
    }
    config["matrix"] = {
        "catchment": ["appenzell"],
        "snow_to_ice": ["none", "constant", "swat", "yearly"],
    }
    study = hb.load_study(config, base_dir=TEST_FILES_DIR)
    study.validate()

    options = {
        job.values["snow_to_ice"]: job.config["model"]["options"] for job in study.jobs
    }
    assert "snow_ice_transformation" not in options["none"]
    assert options["constant"]["snow_ice_transformation"] == (
        "transform:snow_ice_constant"
    )
    assert options["swat"]["snow_ice_transformation"] == "transform:snow_ice_swat"
    yearly = study.job("appenzell__yearly")
    assert yearly.config["actions"] == {"snow_to_ice": {"update_month": "October"}}

    # A wrong action setting is reported for the job that carries it.
    config["variants"]["snow_to_ice"]["yearly"]["actions"]["snow_to_ice"] = {
        "update_day": 0
    }
    study = hb.load_study(config, base_dir=TEST_FILES_DIR)
    with pytest.raises(hb.ConfigurationError) as excinfo:
        study.validate()
    assert "job 'appenzell__yearly': actions.snow_to_ice.update_day" in str(
        excinfo.value
    )


def test_load_study_requires_calibration(tmp_path):
    config = demo_study(tmp_path)
    del config["base"]["calibration"]
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_study(config, base_dir=TEST_FILES_DIR)
    assert "'calibration' section with 'repetitions' and 'parameters'" in str(
        excinfo.value
    )


def test_study_job_without_calibration(tmp_path):
    """A job with 0 repetitions runs with the parameter values of its configuration
    and is assessed next to the calibrated ones."""
    config = demo_study(tmp_path)
    config["variants"]["setup"] = {
        "calibrated": {},
        "default": {"calibration": {"repetitions": 0}},
    }
    config["base"]["calibration"]["objective"] = "nse"
    config["matrix"] = {"catchment": ["appenzell"], "setup": ["calibrated", "default"]}
    study = hb.load_study(config, base_dir=TEST_FILES_DIR)
    scores = study.run_all()

    default = json.loads(
        (study.results_dir / "appenzell__default.json").read_text(encoding="utf-8")
    )
    assert default["algorithm"] is None
    assert default["repetitions"] == 0
    assert default["model_runs"] == 1
    assert default["best_parameters"] == {
        "a_snow": PARAMETERS["a_snow"],
        "A": PARAMETERS["A"],
    }
    assert np.isfinite(default["calibration_score"])
    assert set(scores["setup"]) == {"calibrated", "default"}
    assert np.isfinite(scores["score"]).all()

    # Its calibration score is its objective on the calibration period.
    row = scores[
        (scores.setup == "default")
        & (scores.period == "calibration")
        & (scores.eval_transform == "none")
    ]
    assert row["score"].iloc[0] == pytest.approx(default["calibration_score"])


def test_study_run_all_and_assess(tmp_path):
    """End-to-end: 2 catchments x 2 objectives, calibrated and assessed."""
    study = hb.load_study(demo_study(tmp_path), base_dir=TEST_FILES_DIR)
    scores = study.run_all()

    result_files = sorted(study.results_dir.glob("*.json"))
    assert len(result_files) == 4
    assert (study.results_dir / "scores.csv").exists()

    # 4 jobs x 3 periods x 2 transforms x 1 metric = 24 rows.
    assert len(scores) == 24
    assert set(scores.columns) >= {
        "catchment",
        "objective",
        "job_id",
        "period",
        "eval_transform",
        "eval_metric",
        "score",
        "calibration_score",
        "calibration_seconds",
    }
    assert (scores["calibration_seconds"] > 0).all()
    assert set(scores["catchment"]) == {"appenzell", "stgallen"}
    assert set(scores["eval_transform"]) == {"none", "power(0.2)"}
    assert np.isfinite(scores["score"]).all()

    # A result record is complete and reloadable.
    record = json.loads(result_files[0].read_text(encoding="utf-8"))
    assert set(record) >= {
        "job_id",
        "values",
        "calibration_score",
        "calibration_seconds",
        "best_parameters",
        "scores",
    }
    assert set(record["best_parameters"]) == {"a_snow", "A"}

    # Idempotence: a re-run reloads the records instead of recomputing.
    mtimes = [f.stat().st_mtime_ns for f in result_files]
    study2 = hb.load_study(demo_study(tmp_path), base_dir=TEST_FILES_DIR)
    study2.run_all()
    assert [f.stat().st_mtime_ns for f in result_files] == mtimes

    # The comparison pivot has the dimensions as rows.
    pivot = study.pivot(period="validation", metric="nse")
    assert pivot.index.names == ["catchment", "objective"]
    assert pivot.shape == (4, 2)


def test_study_run_all_in_parallel(tmp_path):
    """Jobs run in worker processes, with the shared forcing warmed up first."""
    study = hb.load_study(demo_study(tmp_path), base_dir=TEST_FILES_DIR)

    warmed = []
    study.warm_up(workers=2, on_done=lambda job_id, error: warmed.append(error))
    # One warm-up per distinct forcing setup, i.e. per catchment here.
    assert len(warmed) == 2
    assert all(error is None for error in warmed)

    done = []
    scores = study.run_all(
        workers=2,
        warmup=False,
        on_done=lambda job_id, record, error: done.append((job_id, record, error)),
    )

    assert len(done) == 4
    assert all(error is None for _, _, error in done)
    assert all(record["calibration_seconds"] > 0 for _, record, _ in done)
    assert {job_id for job_id, _, _ in done} == {job.id for job in study.jobs}
    assert len(scores) == 24

    # A second call finds everything done and runs nothing.
    again = []
    study.run_all(workers=2, on_done=lambda *a: again.append(a))
    assert again == []


def test_study_run_all_reports_a_failing_job(tmp_path):
    """A failing job is reported, and does not take the others down."""
    config = demo_study(tmp_path)
    config["variants"]["catchment"]["stgallen"]["observations"] = {
        "file": "ch_sitter_stgallen/discharge.csv",
        "column": "no such column",
    }
    study = hb.load_study(config, base_dir=TEST_FILES_DIR)

    done = []
    study.run_all(
        workers=2, on_done=lambda job_id, record, error: done.append((job_id, error))
    )

    failed = [job_id for job_id, error in done if error is not None]
    assert len(failed) == 2  # the two stgallen jobs
    assert all("no such column" in error for _, error in done if error)
