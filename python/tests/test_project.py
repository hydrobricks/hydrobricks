import copy
import os.path
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import hydrobricks as hb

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


def minimal_config(tmp_path):
    """A valid minimal project configuration using the Sitter test data."""
    return {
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
        "periods": ["1981-01-01", "1981-12-31"],
        "output": str(tmp_path),
        "parameters": dict(PARAMETERS),
    }


def test_load_project_from_yaml_end_to_end(tmp_path):
    """A YAML project file builds a model that runs and evaluates per period."""
    project_file = tmp_path / "project.yaml"
    project_file.write_text(
        f"""
model:
  name: socont
  options:
    soil_storage_nb: 2
    surface_runoff: linear_storage

hydro_units:
  file: hydro_units_elevation.csv

forcing:
  file: meteo.csv
  time: {{column: date, format: "%d/%m/%Y"}}
  columns:
    precipitation: precip(mm/day)
    temperature: temp(C)
    pet: pet_sim(mm/day)
  ref_elevation: 1250
  precipitation: {{correction_factor: 0.9}}

observations:
  file: discharge.csv
  time: {{column: Date, format: "%d/%m/%Y"}}
  column: Discharge (mm/d)

periods:
  calibration: [1981-01-01, 1981-12-31]
  validation: [1982-01-01, 1982-12-31]
  spinup: 60

output: {(tmp_path / "output").as_posix()}

parameters:
  A: 200
  a_snow: 3
  k_slow_1: 0.01
  k_slow_2: 0.001
  percol: 1
  k_quick: 0.05
""",
        encoding="utf-8",
    )

    project = hb.load_project(project_file, base_dir=SITTER_DIR)

    assert isinstance(project, hb.Project)
    assert project.observations is not None
    assert project.parameters.is_valid()
    assert project.model.start_date == "1981-01-01"
    assert project.model.end_date == "1982-12-31"
    assert project.model.spinup_days == 60

    discharge = project.run()
    assert len(discharge) > 0
    assert np.all(discharge.to_numpy() >= 0)

    scores = hb.evaluate_periods(
        project.model, project.observations, project.periods, metrics=("nse",)
    )
    assert set(scores.index) == {"calibration", "validation", "simulation"}
    assert np.isfinite(scores["nse"]).all()


def test_load_project_from_dict(tmp_path):
    """A plain dict works as source; observations is None when not declared."""
    project = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    assert project.observations is None
    assert project.periods.simulation.bounds == ("1981-01-01", "1981-12-31")
    discharge = project.run()
    assert len(discharge) > 0


def test_validation_collects_all_errors(tmp_path):
    """All problems are reported together, with suggestions for typos."""
    config = minimal_config(tmp_path)
    # A typo in a section name:
    config["modle"] = config.pop("model")  # codespell:ignore modle
    config["forcing"]["columns"]["temperature"] = "temp"  # Wrong column.
    del config["periods"]

    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "did you mean 'model'?" in message
    assert "column 'temp' not found in 'meteo.csv'" in message
    assert "did you mean 'temp(C)'?" in message
    assert "periods: this section is required" in message


def test_unknown_model_name(tmp_path):
    config = minimal_config(tmp_path)
    config["model"]["name"] = "socnt"
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "unknown model 'socnt'" in message
    assert "did you mean 'socont'?" in message
    assert "gr4j" in message  # The available models are listed.


def test_unknown_parameter_name(tmp_path):
    config = minimal_config(tmp_path)
    config["parameters"]["a_sno"] = config["parameters"].pop("a_snow")
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "parameters.a_sno: unknown parameter" in message
    assert "did you mean 'a_snow'?" in message


def test_missing_file_and_pet_latitude(tmp_path):
    config = minimal_config(tmp_path)
    config["hydro_units"]["file"] = "does_not_exist.csv"
    del config["forcing"]["columns"]["pet"]  # PET must be computed...
    # ...but no lat is given.
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "does_not_exist.csv" in message
    assert "forcing.pet.lat" in message


def test_period_not_covered_by_forcing(tmp_path):
    config = minimal_config(tmp_path)
    config["periods"] = ["1981-01-01", "2049-12-31"]
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "not covered by the forcing data" in str(excinfo.value)


def test_period_bound_not_a_date(tmp_path):
    """A 'nan' bound is reported when loading, not at the calibration."""
    config = minimal_config(tmp_path)
    config["periods"] = {
        "simulation": ["1981-01-01", "2020-12-31"],
        "calibration": ["nan", "2015-09-30"],
    }
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "not a date" in str(excinfo.value)


def test_run_lists_undefined_parameters(tmp_path):
    config = minimal_config(tmp_path)
    del config["parameters"]
    project = hb.load_project(config, base_dir=SITTER_DIR)
    with pytest.raises(hb.ConfigurationError) as excinfo:
        project.run()
    message = str(excinfo.value)
    assert "a_snow" in message
    assert "[" in message  # The valid ranges are listed.


# --- Calibration section ------------------------------------------------------


def calibration_config(tmp_path):
    """A calibratable project configuration using the Sitter test data."""
    config = minimal_config(tmp_path)
    config["observations"] = {
        "file": "discharge.csv",
        "time": {"column": "Date", "format": "%d/%m/%Y"},
        "column": "Discharge (mm/d)",
    }
    config["periods"] = {
        "calibration": ["1981-01-01", "1981-12-31"],
        "validation": ["1982-01-01", "1982-12-31"],
        "spinup": 60,
    }
    config["calibration"] = {
        "algorithm": "mc",
        "repetitions": 3,
        "objective": "nse",
        "parameters": ["a_snow", "A"],
    }
    return config


def test_calibration_section_validation(tmp_path):
    config = calibration_config(tmp_path)
    config["calibration"]["max_rep"] = 300  # Unknown key.
    config["calibration"]["repetitions"] = -1
    config["calibration"]["transform"] = "power(oops)"
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "calibration: unknown key 'max_rep'" in message
    assert "calibration.repetitions: expected a positive integer" in message
    assert "calibration.transform:" in message


def test_calibration_keeps_no_simulation_by_default(tmp_path):
    """The sampled sets are kept, their simulated series are not."""
    project = hb.load_project(calibration_config(tmp_path), base_dir=SITTER_DIR)
    best = project.calibrate()

    # One objective + the two calibrated parameters + the chain id, and no
    # simulated series (which would add one column per time step).
    rows = best["sampler"].datawriter.ram
    assert len(rows) == 3
    assert len(rows[0]) == 4
    assert not (tmp_path / "calibration.csv").exists()


def test_calibration_database_is_written(tmp_path):
    """A declared database persists every sampled set to disk."""
    config = calibration_config(tmp_path)
    config["calibration"]["database"] = "csv"
    hb.load_project(config, base_dir=SITTER_DIR).calibrate()

    database = tmp_path / "calibration.csv"
    assert database.exists()
    lines = database.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "like1,para_snow,parA,chain"
    assert len(lines) == 4  # header + one row per repetition


def test_calibration_database_can_keep_the_simulations(tmp_path):
    """The simulated series are stored only when explicitly asked for."""
    config = calibration_config(tmp_path)
    config["calibration"]["database"] = {
        "format": "csv",
        "path": "sampled/runs",
        "save_simulations": True,
    }
    hb.load_project(config, base_dir=SITTER_DIR).calibrate()

    database = tmp_path / "sampled" / "runs.csv"
    assert database.exists()
    header = database.read_text(encoding="utf-8").splitlines()[0].split(",")
    # 365 simulated days on top of the objective, parameters and chain.
    assert len(header) == 4 + 365


def test_calibration_database_validation(tmp_path):
    config = calibration_config(tmp_path)
    config["calibration"]["database"] = {"format": "parquet", "keep": True}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "calibration.database.format: expected one of csv, sql, hdf5" in message
    assert "calibration.database: unknown key 'keep'" in message


def test_calibration_options_reach_the_algorithm(tmp_path):
    """The algorithm's own settings are forwarded to its sample()."""
    config = calibration_config(tmp_path)
    config["calibration"]["algorithm"] = "sceua"
    # A tiny population, so the run stays short and the setting is visible in
    # the number of model runs it produces.
    config["calibration"]["options"] = {"ngs": 2}
    config["calibration"]["repetitions"] = 40

    project = hb.load_project(config, base_dir=SITTER_DIR)
    best = project.calibrate()

    # 2 complexes of (2 * 2 + 1) points: the initial population alone is 10, far
    # short of the 40 a default ngs of 20 would have spent on it.
    assert 10 <= len(best["sampler"].datawriter.ram) <= 40


def test_calibration_options_validation(tmp_path):
    config = calibration_config(tmp_path)
    config["calibration"]["options"] = {"ngs": [2, 3]}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "calibration.options.ngs: expected a single value" in str(excinfo.value)


def test_calibration_requires_observations_and_period(tmp_path):
    config = calibration_config(tmp_path)
    del config["observations"]
    config["periods"] = ["1981-01-01", "1982-12-31"]  # No calibration period.
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "'observations' section is required" in message
    assert "declare a calibration period" in message


def test_calibration_unknown_parameter_name(tmp_path):
    config = calibration_config(tmp_path)
    config["calibration"]["parameters"] = ["a_sno"]
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "calibration.parameters.a_sno: unknown parameter" in message
    assert "did you mean 'a_snow'?" in message


def test_project_calibrate_smoke(tmp_path):
    """calibrate() optimizes on the calibration period and applies the best set."""
    project = hb.load_project(calibration_config(tmp_path), base_dir=SITTER_DIR)
    result = project.calibrate()

    assert {"score", "parameters", "index", "sampler", "algorithm"} <= set(result)
    assert result["algorithm"] == "mc"
    # No constraint between a_snow and A: every repetition is simulated.
    assert result["model_runs"] == 3
    assert np.isfinite(result["score"])
    assert set(result["parameters"]) == {"a_snow", "A"}

    # The best values were applied; the project still runs over the full span.
    discharge = project.run()
    assert len(discharge) == 730

    scores = hb.evaluate_periods(
        project.model, project.observations, project.periods, metrics=("nse",)
    )
    assert np.isfinite(scores["nse"]).all()


def test_project_zero_repetitions_declares_no_calibration(tmp_path):
    """0 repetitions is valid (a study job run uncalibrated), but calibrate()
    refuses it instead of reading it as a missing budget."""
    config = calibration_config(tmp_path)
    config["calibration"]["repetitions"] = 0
    project = hb.load_project(config, base_dir=SITTER_DIR)
    with pytest.raises(hb.ConfigurationError) as excinfo:
        project.calibrate()
    assert "no calibration" in str(excinfo.value)


def test_project_calibrate_overrides_and_errors(tmp_path):
    config = calibration_config(tmp_path)
    del config["calibration"]
    project = hb.load_project(config, base_dir=SITTER_DIR)

    with pytest.raises(hb.ConfigurationError) as excinfo:
        project.calibrate()
    assert "repetitions" in str(excinfo.value)

    with pytest.raises(hb.ConfigurationError) as excinfo:
        project.calibrate(repetitions=2)
    assert "parameters to calibrate" in str(excinfo.value)

    result = project.calibrate(
        algorithm="mc", repetitions=2, objective="nse", parameters=["a_snow"]
    )
    assert set(result["parameters"]) == {"a_snow"}


def test_project_cache_key(tmp_path):
    """The optional cache key overrides the default <output>/cache location."""
    config = minimal_config(tmp_path)
    config["cache"] = str(tmp_path / "shared_cache")
    project = hb.load_project(config, base_dir=SITTER_DIR)
    assert project.forcing.cache_dir == tmp_path / "shared_cache"

    project2 = hb.load_project(minimal_config(tmp_path), base_dir=SITTER_DIR)
    assert project2.forcing.cache_dir == tmp_path / "cache"


# --- Gridded forcing ----------------------------------------------------------

needs_gridded_packages = pytest.mark.skipif(
    not (hb.HAS_XARRAY and hb.HAS_RIOXARRAY and hb.HAS_RASTERIO and hb.HAS_NETCDF),
    reason="Gridded forcing needs xarray, rioxarray, rasterio and netCDF4",
)

GRIDDED_SOURCE = {
    "path": "gridded_precip.nc",  # 3 days (1962-01-01..03) of RhiresD
    "var_name": "RhiresD",
    "data_crs": 2056,
    "dim_x": "E",
    "dim_y": "N",
}


def gridded_config(tmp_path):
    """A pure-gridded project configuration using the Sitter test data.

    The same 3-day precipitation grid feeds all three variables; this is
    physically meaningless but mechanically exercises the whole gridded path.
    """
    return {
        "model": {
            "name": "socont",
            "options": {"soil_storage_nb": 2, "surface_runoff": "linear_storage"},
        },
        "hydro_units": {
            "file": "hydro_units_elevation.csv",
            "unit_ids_raster": "unit_ids.tif",
        },
        "forcing": {
            "gridded": {
                "precipitation": dict(GRIDDED_SOURCE),
                "temperature": dict(GRIDDED_SOURCE),
                "pet": dict(GRIDDED_SOURCE),
            }
        },
        "periods": ["1962-01-01", "1962-01-03"],
        "output": str(tmp_path),
        "parameters": dict(PARAMETERS),
    }


@needs_gridded_packages
def test_gridded_forcing_end_to_end(tmp_path):
    """A pure-gridded project loads, regrids per hydro unit and runs."""
    project = hb.load_project(gridded_config(tmp_path), base_dir=SITTER_DIR)
    discharge = project.run()
    assert len(discharge) == 3
    assert np.all(discharge.to_numpy() >= 0)


@needs_gridded_packages
def test_gridded_with_elevation_gradient(tmp_path):
    """With outline+dem a Catchment is built and data gradients are applied."""
    if not (hb.HAS_GEOPANDAS and hb.HAS_SHAPELY):
        pytest.skip("Needs geopandas and shapely for the Catchment")
    config = gridded_config(tmp_path)
    config["hydro_units"]["outline"] = "outline.shp"
    config["hydro_units"]["dem"] = "dem.tif"
    config["forcing"]["gridded"]["precipitation"]["apply_data_gradient"] = True

    project = hb.load_project(config, base_dir=SITTER_DIR)
    project.forcing.apply_operations()
    assert len(project.forcing.data2D.data) >= 1
    assert project.forcing.data2D.data[0].shape[0] == 3


@needs_gridded_packages
def test_gridded_forcing_cache_populated_and_reused(tmp_path):
    """The project wires <output>/cache into the forcing; a reload reuses it."""
    project = hb.load_project(gridded_config(tmp_path), base_dir=SITTER_DIR)
    assert project.forcing.cache_dir == Path(tmp_path) / "cache"
    discharge = project.run()

    # All three variables read the same source with the same options. The key
    # covers the source, the options and the unit the data are converted to, so
    # precipitation and PET (mm per time step) share an entry and the
    # temperature (°C) has its own.
    cache_files = sorted((Path(tmp_path) / "cache").glob("forcing_regrid_*.csv"))
    assert len(cache_files) == 2

    project2 = hb.load_project(gridded_config(tmp_path), base_dir=SITTER_DIR)
    discharge2 = project2.run()
    cache_files2 = sorted((Path(tmp_path) / "cache").glob("forcing_regrid_*.csv"))
    assert cache_files2 == cache_files
    assert np.allclose(discharge.to_numpy(), discharge2.to_numpy())


def test_mixed_station_and_gridded(tmp_path):
    """Station and gridded sources can be mixed (one source per variable)."""
    config = minimal_config(tmp_path)
    del config["forcing"]["columns"]["precipitation"]
    config["hydro_units"]["unit_ids_raster"] = "unit_ids.tif"
    config["forcing"]["gridded"] = {"precipitation": dict(GRIDDED_SOURCE)}
    project = hb.load_project(config, base_dir=SITTER_DIR)
    assert project.forcing is not None


def test_variable_in_both_station_and_gridded(tmp_path):
    config = minimal_config(tmp_path)
    config["hydro_units"]["unit_ids_raster"] = "unit_ids.tif"
    config["forcing"]["gridded"] = {"precipitation": dict(GRIDDED_SOURCE)}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "both in 'columns' (station) and in 'gridded'" in str(excinfo.value)


def test_gridded_requires_unit_ids_raster(tmp_path):
    config = gridded_config(tmp_path)
    del config["hydro_units"]["unit_ids_raster"]
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "hydro_units.unit_ids_raster: required with gridded forcing" in str(
        excinfo.value
    )


def test_gridded_elevation_gradient_requires_dem(tmp_path):
    config = gridded_config(tmp_path)
    config["forcing"]["gridded"]["temperature"]["apply_data_gradient"] = True
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "apply_data_gradient: requires 'outline' and 'dem'" in str(excinfo.value)


def test_gridded_validation_collects_errors(tmp_path):
    config = gridded_config(tmp_path)
    del config["forcing"]["gridded"]["precipitation"]["var_name"]
    config["forcing"]["gridded"]["temperature"]["path"] = "missing.nc"
    config["forcing"]["gridded"]["pet"]["dim_xx"] = "E"  # Typo.
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "precipitation.var_name: the netCDF variable name is required" in message
    assert "missing.nc" in message
    assert "did you mean 'dim_x'?" in message


# --- DEM-based discretization -------------------------------------------------

needs_catchment_packages = pytest.mark.skipif(
    not (hb.HAS_GEOPANDAS and hb.HAS_SHAPELY and hb.HAS_RASTERIO and hb.HAS_PYPROJ),
    reason="Catchment delineation needs geopandas, shapely, rasterio and pyproj",
)


@needs_catchment_packages
def test_discretization_from_dem_end_to_end(tmp_path):
    """Hydro units delineated from the DEM (no CSV) build and run."""
    config = minimal_config(tmp_path)
    config["hydro_units"] = {
        "outline": "outline.shp",
        "dem": "dem.tif",
        "discretization": {"method": "equal_intervals", "distance": 100},
    }
    project = hb.load_project(config, base_dir=SITTER_DIR)
    assert len(project.forcing.hydro_units) > 5
    discharge = project.run()
    assert len(discharge) > 0
    assert np.all(discharge.to_numpy() >= 0)


@needs_catchment_packages
@needs_gridded_packages
def test_discretization_with_gridded_forcing(tmp_path):
    """With gridded forcing the unit ids raster is generated automatically."""
    config = gridded_config(tmp_path)
    config["hydro_units"] = {
        "outline": "outline.shp",
        "dem": "dem.tif",
        "discretization": {"method": "quantiles", "number": 10},
    }
    project = hb.load_project(config, base_dir=SITTER_DIR)
    assert (tmp_path / "unit_ids.tif").is_file()
    discharge = project.run()
    assert len(discharge) == 3


def test_discretization_requires_outline_and_dem(tmp_path):
    config = minimal_config(tmp_path)
    config["hydro_units"] = {"discretization": {"method": "equal_intervals"}}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "requires 'outline' and 'dem'" in str(excinfo.value)


def test_discretization_conflicts(tmp_path):
    """CSV-only options are rejected in discretization mode, and vice versa."""
    config = minimal_config(tmp_path)
    config["hydro_units"].update(
        outline="outline.shp",
        dem="dem.tif",
        unit_ids_raster="unit_ids.tif",
        columns={"elevation": "elevation"},
        discretization={"method": "quantiles", "number": 10},
    )
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "'file' and 'discretization' are mutually exclusive" in message
    assert "hydro_units.columns: only applies" in message
    assert "unit_ids_raster: not needed with 'discretization'" in message


def test_hydro_units_require_file_or_discretization(tmp_path):
    config = minimal_config(tmp_path)
    config["hydro_units"] = {}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "provide either 'file'" in str(excinfo.value)


@needs_catchment_packages
@pytest.mark.skipif(not hb.HAS_SCIPY, reason="Splitting the units needs scipy")
def test_discretization_split_discontinuous(tmp_path):
    """The split of spatially discontinuous units is available from the YAML."""
    config = minimal_config(tmp_path)
    config["hydro_units"] = {
        "outline": "outline.shp",
        "dem": "dem.tif",
        "discretization": {"method": "equal_intervals", "distance": 100},
    }
    reference = hb.load_project(config, base_dir=SITTER_DIR)

    config["hydro_units"]["discretization"].update(
        split_discontinuous=True, min_patch_area=100000, connectivity=4
    )
    project = hb.load_project(config, base_dir=SITTER_DIR)

    assert len(project.forcing.hydro_units) > len(reference.forcing.hydro_units)
    discharge = project.run()
    assert len(discharge) > 0


@needs_catchment_packages
def test_discretization_min_unit_area(tmp_path):
    """The merge of the small units is available from the YAML."""
    config = minimal_config(tmp_path)
    config["hydro_units"] = {
        "outline": "outline.shp",
        "dem": "dem.tif",
        "discretization": {"method": "equal_intervals", "distance": 50},
    }
    reference = hb.load_project(config, base_dir=SITTER_DIR)

    config["hydro_units"]["discretization"]["min_unit_area"] = 2e6
    project = hb.load_project(config, base_dir=SITTER_DIR)

    assert len(project.forcing.hydro_units) < len(reference.forcing.hydro_units)


def test_discretization_invalid_connectivity(tmp_path):
    config = minimal_config(tmp_path)
    config["hydro_units"] = {
        "outline": "outline.shp",
        "dem": "dem.tif",
        "discretization": {"method": "equal_intervals", "connectivity": 6},
    }
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "connectivity: expected 4 or 8" in str(excinfo.value)


def test_discretization_unknown_method(tmp_path):
    config = minimal_config(tmp_path)
    config["hydro_units"] = {
        "outline": "outline.shp",
        "dem": "dem.tif",
        "discretization": {"method": "equal_intervalls"},
    }
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "'equal_intervals' or 'quantiles'" in str(excinfo.value)


# --- Data parameters and deferred setup ----------------------------------------


def test_data_parameters_and_param_refs(tmp_path):
    """'param:' forcing references resolve against the data_parameters section."""
    config = minimal_config(tmp_path)
    config["forcing"]["precipitation"] = {"correction_factor": "param:corr"}
    config["forcing"]["temperature"] = {"gradient": "param:temp_gradients"}
    config["data_parameters"] = {
        "corr": {"value": 0.9, "min": 0.7, "max": 1.3},
        "temp_gradients": -0.6,  # scalar shorthand (no bounds)
    }
    project = hb.load_project(config, base_dir=SITTER_DIR)
    assert project.parameters.get("corr") == 0.9
    assert project.parameters.get("temp_gradients") == -0.6
    discharge = project.run()
    assert len(discharge) > 0


def test_param_ref_without_data_parameter(tmp_path):
    config = minimal_config(tmp_path)
    config["forcing"]["precipitation"] = {"gradient": "param:precip_gradient"}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "'param:precip_gradient' has no matching entry" in str(excinfo.value)


def test_invalid_param_ref_syntax(tmp_path):
    config = minimal_config(tmp_path)
    config["forcing"]["precipitation"] = {
        "gradient": "parma:typo"  # codespell:ignore parma
    }
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "expected a number or a 'param:<name>' reference" in str(excinfo.value)


def test_deferred_setup(tmp_path):
    """With setup=False the model is set up later, over a chosen period."""
    config = minimal_config(tmp_path)
    config["periods"] = {
        "calibration": ["1981-01-01", "1981-12-31"],
        "validation": ["1982-01-01", "1982-12-31"],
        "spinup": 30,
    }
    project = hb.load_project(config, base_dir=SITTER_DIR, setup=False)

    # Running without setup fails with the model's own clear error.
    with pytest.raises(hb.ModelError):
        project.run()

    # Set up over the calibration period only (spin-up clamped to it).
    project.setup(period="calibration")
    assert project.model.start_date == "1981-01-01"
    assert project.model.end_date == "1981-12-31"
    assert project.model.spinup_days == 30
    discharge = project.run()
    assert len(discharge) == 365

    # An unknown period name is rejected with the declared names listed.
    with pytest.raises(hb.ConfigurationError) as excinfo:
        project.setup(period="valdiation")
    assert "Unknown period 'valdiation'" in str(excinfo.value)


# --- Land covers ---------------------------------------------------------------

GLETSCH_DIR = TEST_FILES_DIR / "ch_rhone_gletsch"


def glacier_config(tmp_path, land_cover_types, land_cover_names, **land_covers):
    """A Gletsch (glacierized) project delineated from the DEM."""
    return {
        "model": {
            "name": "socont",
            "options": {
                "soil_storage_nb": 2,
                "surface_runoff": "linear_storage",
                "land_cover_types": land_cover_types,
                "land_cover_names": land_cover_names,
            },
        },
        "hydro_units": {
            "outline": "outline.shp",
            "dem": "dem.tif",
            "discretization": {"method": "equal_intervals", "distance": 200},
            **({"land_covers": land_covers} if land_covers else {}),
        },
        "forcing": {
            "file": "meteo.csv",
            "time": {"column": "date", "format": "%d/%m/%Y"},
            "columns": {
                "precipitation": "precip(mm/day)",
                "temperature": "temp(C)",
                "pet": "pet_sim(mm/day)",
            },
            "ref_elevation": 2702,
        },
        "periods": ["1981-01-01", "1981-12-31"],
        "output": str(tmp_path),
        "parameters": {**PARAMETERS, "a_ice": 6, "k_snow": 0.5, "k_ice": 0.3},
    }


def test_radiation_needed_by_the_model_is_reported(tmp_path):
    """A radiation-driven melt without a radiation source fails at load time."""
    config = minimal_config(tmp_path)
    config["model"] = {"name": "prevah_unibe"}
    config["parameters"] = {}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "the model needs a solar radiation forcing" in message
    assert "'radiation' section" in message


def test_radiation_requires_a_catchment(tmp_path):
    config = minimal_config(tmp_path)
    config["forcing"]["radiation"] = {"resolution": 100}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "forcing.radiation: requires 'outline' and 'dem'" in message
    assert "forcing.radiation: requires a 'discretization' or a" in message


def test_radiation_options_are_validated(tmp_path):
    config = minimal_config(tmp_path)
    config["forcing"]["radiation"] = {
        "method": "measured",
        "atmos_transmissivity": 1.5,
        "steps_per_hour": 0,
        "shadows": True,
    }
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "forcing.radiation.method: unknown method 'measured'" in message
    assert "forcing.radiation.atmos_transmissivity: must be in (0, 1]" in message
    assert "forcing.radiation.steps_per_hour: must be a positive integer" in message
    assert "shadows" in message


def test_radiation_computed_and_given_is_rejected(tmp_path):
    config = minimal_config(tmp_path)
    config["forcing"]["radiation"] = "potential"
    config["forcing"]["columns"]["solar_radiation"] = "temp(C)"
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "the solar radiation is also given as a source" in str(excinfo.value)


@needs_catchment_packages
@needs_gridded_packages
def test_potential_radiation_from_the_dem_drives_the_prevah_melt(tmp_path):
    """The radiation computed from the DEM feeds the default PREVAH (Hock) melt."""
    config = glacier_config(tmp_path, ["ground"], ["ground"])
    config["model"] = {"name": "prevah_unibe"}
    # A coarse, shadow-free computation keeps the test fast.
    config["forcing"]["radiation"] = {
        "resolution": 200,
        "steps_per_hour": 1,
        "with_cast_shadows": False,
    }
    config["parameters"] = {
        "melt_factor": 2.0,
        "r_snow": 5e-5,
        "fc": 200,
        "beta": 2,
        "cu": 0.7,
        "k0": 0.5,
        "sgrluz": 20,
        "k1": 0.2,
        "cperc": 2.0,
        "k_gw1": 0.05,
        "k_gw2": 0.01,
    }
    project = hb.load_project(config, base_dir=GLETSCH_DIR)

    assert (tmp_path / "radiation" / "daily_potential_radiation.nc").exists()
    discharge = project.run()
    assert np.all(discharge.to_numpy() >= 0)
    names = list(project.forcing.data2D.data_name)
    radiation = project.forcing.data2D.data[
        names.index(project.forcing.Variable.R_SOLAR)
    ]
    # A clear-sky radiation climatology: positive, and higher in summer.
    radiation = np.asarray(radiation)
    assert np.all(radiation >= 0)
    assert radiation[172].mean() > radiation[355].mean()


def cover_fractions(project, cover):
    """The land cover fractions of a project's hydro units."""
    return project.hydro_units.hydro_units[f"fraction-{cover}"].to_numpy().squeeze()


@needs_catchment_packages
def test_land_covers_glacier_from_outline(tmp_path):
    """A glacier outline initializes the glacier fractions of the hydro units."""
    config = glacier_config(
        tmp_path,
        ["ground", "glacier"],
        ["ground", "glacier"],
        glacier={"outline": "glaciers/sgi_2016.shp"},
    )
    project = hb.load_project(config, base_dir=GLETSCH_DIR)

    glacier = cover_fractions(project, "glacier")
    ground = cover_fractions(project, "ground")
    assert np.any(glacier > 0)  # Gletsch is glacierized
    assert np.all(glacier <= 1)
    assert np.allclose(glacier + ground, 1)
    discharge = project.run()
    assert np.all(discharge.to_numpy() >= 0)


@needs_catchment_packages
def test_land_covers_glacier_split_at_ela(tmp_path):
    """Two glacier covers are split at the equilibrium line (ice below, firn above)."""
    config = glacier_config(
        tmp_path,
        ["ground", "glacier", "glacier"],
        ["ground", "glacier_ice", "glacier_firn"],
        glacier={"outline": "glaciers/sgi_2016.shp", "ela": 2900},
    )
    config["model"]["name"] = "prevah_unibe"
    config["model"]["options"] = {
        key: value
        for key, value in config["model"]["options"].items()
        if key.startswith("land_cover")
    }
    # The default Hock melt needs a radiation forcing this project does not carry.
    config["model"]["options"]["snow_melt_process"] = "melt:degree_day_seasonal"
    config["parameters"] = {
        "a_snow_min": 1.5,
        "a_snow_max": 4.5,
        "fc": 300,
        "beta": 2,
        "k0": 0.5,
        "k1": 0.2,
        "k_gw1": 0.05,
        "k_gw2": 0.01,
        "lp": 0.9,
        "sgrluz": 10,
        "cperc": 0.1,
        "a_ice_min_glacier_ice": 2,
        "a_ice_max_glacier_ice": 6,
        "a_ice_min_glacier_firn": 1.5,
        "a_ice_max_glacier_firn": 4,
        "k_snow": 0.5,
        "k_ice": 0.3,
        "k_firn": 0.1,
    }
    project = hb.load_project(config, base_dir=GLETSCH_DIR)

    ice = cover_fractions(project, "glacier_ice")
    firn = cover_fractions(project, "glacier_firn")
    elevation = project.hydro_units.hydro_units["elevation"].to_numpy().squeeze()
    assert np.any(ice > 0) and np.any(firn > 0)
    # The split follows the ELA: no firn well below it, no bare ice well above.
    assert np.all(firn[elevation < 2700] == 0)
    assert np.all(ice[elevation > 3100] == 0)
    assert np.allclose(ice + firn + cover_fractions(project, "ground"), 1)
    assert np.all(project.run().to_numpy() >= 0)


@needs_catchment_packages
def test_land_covers_ignored_without_glacier_cover(tmp_path):
    """A model without a glacier cover keeps the glacierized area in the soil."""
    config = glacier_config(
        tmp_path, ["ground"], ["ground"], glacier={"outline": "glaciers/sgi_2016.shp"}
    )
    config["parameters"] = dict(PARAMETERS)
    project = hb.load_project(config, base_dir=GLETSCH_DIR)
    assert np.allclose(cover_fractions(project, "ground"), 1)


def test_land_covers_glacier_cover_without_source(tmp_path):
    config = glacier_config(tmp_path, ["ground", "glacier"], ["ground", "glacier"])
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=GLETSCH_DIR)
    assert "no glacier extent" in str(excinfo.value)


def test_land_covers_split_requires_ela(tmp_path):
    config = glacier_config(
        tmp_path,
        ["ground", "glacier", "glacier"],
        ["ground", "glacier_ice", "glacier_firn"],
        glacier={"outline": "glaciers/sgi_2016.shp"},
    )
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=GLETSCH_DIR)
    assert "land_covers.glacier.ela: required" in str(excinfo.value)


def test_land_covers_validation_errors(tmp_path):
    config = glacier_config(
        tmp_path,
        ["ground", "glacier"],
        ["ground", "glacier"],
        glacier={
            "outline": "glaciers/sgi_2016.shp",
            "ice_thickness": "glaciers/ice_thickness.tif",
        },
    )
    config["hydro_units"]["land_covers"]["forest"] = {"outline": "outline.shp"}
    config["model"]["options"]["land_cover_names"] = ["ground"]
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=GLETSCH_DIR)
    message = str(excinfo.value)
    assert "not both" in message
    assert "unsupported land cover source 'forest'" in message
    assert "must have the same length" in message


def test_land_covers_require_dem(tmp_path):
    """The cover fractions are computed on the DEM grid."""
    config = minimal_config(tmp_path)
    config["hydro_units"]["land_covers"] = {"glacier": {"outline": "outline.shp"}}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "land_covers: requires 'outline' and 'dem'" in str(excinfo.value)


def test_columns_areas_must_match_the_model_covers(tmp_path):
    """Per-cover area columns are checked against the covers the model declares."""
    config = minimal_config(tmp_path)
    config["model"]["options"].update(
        land_cover_types=["ground", "glacier"], land_cover_names=["ground", "glacier"]
    )
    config["hydro_units"]["columns_areas"] = {"ground": "area"}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "one area column per land cover" in str(excinfo.value)


@needs_catchment_packages
def test_day_of_year_forcing_is_not_trimmed(tmp_path):
    """A climatology is indexed by the day of the year, not by dates.

    Restricting the gridded sources to the modelling period must skip it, even
    when its dimension is declared as the time one.
    """
    import xarray as xr

    # A small synthetic climatology over the unit ids raster (2669000-2677000 E,
    # 1154500-1169000 N, EPSG:2056) on a 500 m grid: the real one is generated, not
    # committed.
    days = np.arange(1, 367)
    x = np.arange(2669250.0, 2677000.0, 500.0)
    y = np.arange(1168750.0, 1154500.0, -500.0)
    seasonal = 150 + 100 * np.sin(2 * np.pi * (days - 80) / 366)
    radiation = np.broadcast_to(seasonal[:, None, None], (days.size, y.size, x.size))
    radiation_path = tmp_path / "daily_potential_radiation.nc"
    xr.Dataset(
        {"radiation": (("day_of_year", "y", "x"), radiation.copy())},
        coords={"day_of_year": days, "y": y, "x": x},
    ).to_netcdf(radiation_path)

    config = {
        "model": {
            "name": "socont",
            "options": {
                "soil_storage_nb": 2,
                "surface_runoff": "linear_storage",
                "snow_melt_process": "melt:temperature_index",
            },
        },
        "hydro_units": {
            "file": "hydro_units_elevation_radiation.csv",
            "unit_ids_raster": "unit_ids_radiation.tif",
        },
        "forcing": {
            "file": "meteo.csv",
            "time": {"column": "date", "format": "%d/%m/%Y"},
            "columns": {
                "precipitation": "precip(mm/day)",
                "temperature": "temp(C)",
                "pet": "pet_sim(mm/day)",
            },
            "ref_elevation": 2702,
            "gridded": {
                "solar_radiation": {
                    "path": str(radiation_path),
                    "var_name": "radiation",
                    "dim_time": "day_of_year",
                    "data_crs": 2056,
                    "dim_x": "x",
                    "dim_y": "y",
                }
            },
        },
        "periods": {"simulation": ["1981-01-01", "1981-12-31"], "spinup": 0},
        "output": str(tmp_path),
        "parameters": {**PARAMETERS, "melt_factor": 4, "r_snow": 0.01},
    }
    del config["parameters"]["a_snow"]  # replaced by the Hock melt factors

    project = hb.load_project(config, base_dir=GLETSCH_DIR)
    discharge = project.run()
    assert len(discharge) == 365
    assert np.all(discharge.to_numpy() >= 0)


# --- Lateral connectivity and actions -------------------------------------------


def snow_slide_config(tmp_path, **hydro_units):
    """A Gletsch project with the snow redistribution (needs slope + connectivity)."""
    return {
        "model": {
            "name": "socont",
            "options": {
                "soil_storage_nb": 2,
                "surface_runoff": "linear_storage",
                "snow_redistribution": "transport:snow_slide",
            },
        },
        "hydro_units": {
            "file": "hydro_units_elevation_radiation.csv",
            **hydro_units,
        },
        "forcing": {
            "file": "meteo.csv",
            "time": {"column": "date", "format": "%d/%m/%Y"},
            "columns": {
                "precipitation": "precip(mm/day)",
                "temperature": "temp(C)",
                "pet": "pet_sim(mm/day)",
            },
            "ref_elevation": 2702,
        },
        "periods": ["1981-01-01", "1981-12-31"],
        "output": str(tmp_path),
        "parameters": {
            **PARAMETERS,
            "snow_slide_coeff": 3178.4,
            "snow_slide_exp": -1.998,
        },
    }


def test_hydro_units_carry_the_slope_of_a_csv(tmp_path):
    """The slope column is loaded without being asked for (lateral processes)."""
    config = snow_slide_config(
        tmp_path, connectivity="connectivity_elevation_radiation.csv"
    )
    project = hb.load_project(config, base_dir=GLETSCH_DIR)
    assert "slope" in project.hydro_units.hydro_units.columns


def test_lateral_process_requires_the_connectivity(tmp_path):
    """Without the connectivity a lateral process would silently do nothing."""
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(snow_slide_config(tmp_path), base_dir=GLETSCH_DIR)
    message = str(excinfo.value)
    assert "hydro_units.connectivity" in message
    assert "transport:snow_slide" in message


def test_connectivity_enables_the_snow_redistribution(tmp_path):
    """A connectivity table declared in the project file reaches the model."""
    config = snow_slide_config(
        tmp_path, connectivity="connectivity_elevation_radiation.csv"
    )
    project = hb.load_project(config, base_dir=GLETSCH_DIR)

    assert project.hydro_units.settings.get_lateral_connection_count() > 0
    discharge = project.run()
    assert np.all(discharge.to_numpy() >= 0)


def test_connectivity_file_must_exist(tmp_path):
    """A missing connectivity table is reported like any other missing file."""
    config = snow_slide_config(tmp_path, connectivity="no_such_connectivity.csv")
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=GLETSCH_DIR)
    assert "hydro_units.connectivity" in str(excinfo.value)


def glacier_evolution_config(tmp_path, lookup_tables, **action):
    """A Gletsch project replaying a precomputed glacier evolution."""
    config = glacier_config(
        tmp_path,
        ["ground", "glacier"],
        ["ground", "glacier"],
        glacier={"outline": "glaciers/sgi_2016.shp"},
    )
    # A glacier evolution tracks the ice volume, so the ice cannot be an
    # infinite storage (the Socont default).
    config["model"]["options"]["glacier_infinite_storage"] = False
    config["actions"] = {
        "glacier_evolution": {"lookup_tables": str(lookup_tables), **action}
    }
    return config


def write_lookup_tables(directory, unit_ids, initial_areas, n_increments=101):
    """A minimal (linearly shrinking) delta-h lookup table for the given units.

    The first row must hold the glacier area the model starts from, which the
    action checks against the initialized land cover fractions.
    """
    directory.mkdir(parents=True, exist_ok=True)
    shrinking = np.linspace(1.0, 0.0, n_increments)[:, None]
    areas = shrinking * np.asarray(initial_areas, dtype=float)
    for name, values in (
        ("glacier_evolution_lookup_table_area.csv", areas),
        # A 10 m thick glacier, melting with the area.
        ("glacier_evolution_lookup_table_volume.csv", areas * 10),
    ):
        table = pd.DataFrame(values, columns=[str(i) for i in unit_ids])
        table.to_csv(directory / name, index=False)


@needs_catchment_packages
def test_glacier_evolution_action_from_lookup_tables(tmp_path):
    """The 'actions' section attaches a glacier evolution to the model."""
    # The lookup tables are indexed by hydro unit id: build the units first.
    plain = glacier_config(
        tmp_path,
        ["ground", "glacier"],
        ["ground", "glacier"],
        glacier={"outline": "glaciers/sgi_2016.shp"},
    )
    project = hb.load_project(plain, base_dir=GLETSCH_DIR, setup=False)
    hydro_units = project.hydro_units.hydro_units
    unit_ids = project.hydro_units.get_ids().to_numpy().squeeze()
    fractions = cover_fractions(project, "glacier")
    areas = hydro_units["area"].to_numpy().squeeze() * fractions
    # Only the glacierized units belong to the lookup table.
    glacierized = fractions > 0
    write_lookup_tables(tmp_path / "glacier", unit_ids[glacierized], areas[glacierized])

    project = hb.load_project(
        glacier_evolution_config(tmp_path, tmp_path / "glacier"), base_dir=GLETSCH_DIR
    )
    assert project.model.get_action_count() == 1
    discharge = project.run()
    assert np.all(discharge.to_numpy() >= 0)


@needs_catchment_packages
def test_glacier_evolution_requires_a_glacier_cover(tmp_path):
    """The action is refused on a model without a glacier land cover."""
    write_lookup_tables(tmp_path / "glacier", [1, 2], [1e5, 2e5])
    config = glacier_evolution_config(tmp_path, tmp_path / "glacier")
    config["model"]["options"].update(
        land_cover_types=["ground"], land_cover_names=["ground"]
    )
    del config["hydro_units"]["land_covers"]
    config["parameters"] = dict(PARAMETERS)
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=GLETSCH_DIR)
    assert "the model declares no glacier land cover" in str(excinfo.value)


def test_glacier_evolution_validation_errors(tmp_path):
    """Unknown method, missing tables and a wrong month are all reported."""
    config = glacier_config(
        tmp_path,
        ["ground", "glacier"],
        ["ground", "glacier"],
        glacier={"outline": "glaciers/sgi_2016.shp"},
    )
    config["actions"] = {
        "glacier_evolution": {
            "method": "delta_hh",
            "lookup_tables": str(tmp_path),
            "update_month": "Octobre",
        }
    }
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=GLETSCH_DIR)
    message = str(excinfo.value)
    assert "actions.glacier_evolution.method" in message
    assert "is missing from" in message
    assert "unknown month 'Octobre'" in message


def test_unknown_action_is_reported(tmp_path):
    """An unknown action name is reported with the valid ones."""
    config = minimal_config(tmp_path)
    config["actions"] = {"land_cover_change": {}}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "actions: unknown key 'land_cover_change'" in str(excinfo.value)


@needs_catchment_packages
def test_glacier_evolution_needs_a_finite_ice_storage(tmp_path):
    """The default infinite ice storage cannot hold an evolving volume."""
    write_lookup_tables(tmp_path / "glacier", [1, 2], [1e5, 2e5])
    config = glacier_evolution_config(tmp_path, tmp_path / "glacier")
    config["model"]["options"]["glacier_infinite_storage"] = True
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=GLETSCH_DIR)
    assert "glacier_infinite_storage" in str(excinfo.value)


def snow_to_ice_config(tmp_path, **options):
    """A Gletsch project with a finite glacier ice storage."""
    config = glacier_config(
        tmp_path,
        ["ground", "glacier"],
        ["ground", "glacier"],
        glacier={"outline": "glaciers/sgi_2016.shp"},
    )
    config["model"]["options"]["glacier_infinite_storage"] = False
    config["model"]["options"].update(options)
    return config


@needs_catchment_packages
@pytest.mark.parametrize(
    "spec, expected",
    [
        (True, ("glacier", 9, 30)),
        ({"update_month": "October", "update_day": 1}, ("glacier", 10, 1)),
        ({"land_cover": ["glacier"], "update_month": 8}, ("glacier", 8, 30)),
    ],
)
def test_snow_to_ice_action(tmp_path, spec, expected):
    """The yearly snow-to-ice transformation is attached from the 'actions' section."""
    config = snow_to_ice_config(tmp_path)
    config["actions"] = {"snow_to_ice": spec}
    project = hb.load_project(config, base_dir=GLETSCH_DIR)

    assert project.model.get_action_count() == 1
    action = project.actions[0]
    assert isinstance(action, hb.actions.ActionGlacierSnowToIceTransformation)
    land_cover, month, day = expected
    assert action.get_land_cover_name() == land_cover
    assert action.get_month() == month
    assert action.get_day() == day
    discharge = project.run()
    assert np.all(discharge.to_numpy() >= 0)


@needs_catchment_packages
def test_snow_to_ice_action_with_glacier_evolution(tmp_path):
    """Both glacier actions can be declared together."""
    plain = snow_to_ice_config(tmp_path)
    project = hb.load_project(plain, base_dir=GLETSCH_DIR, setup=False)
    hydro_units = project.hydro_units.hydro_units
    unit_ids = project.hydro_units.get_ids().to_numpy().squeeze()
    fractions = cover_fractions(project, "glacier")
    areas = hydro_units["area"].to_numpy().squeeze() * fractions
    glacierized = fractions > 0
    write_lookup_tables(tmp_path / "glacier", unit_ids[glacierized], areas[glacierized])

    config = glacier_evolution_config(tmp_path, tmp_path / "glacier")
    config["actions"]["snow_to_ice"] = True
    project = hb.load_project(config, base_dir=GLETSCH_DIR)
    assert project.model.get_action_count() == 2
    discharge = project.run()
    assert np.all(discharge.to_numpy() >= 0)


@needs_catchment_packages
@pytest.mark.parametrize(
    "process, parameters",
    [
        ("transform:snow_ice_constant", {"snow_ice_rate": 0.5}),
        ("transform:snow_ice_swat", {"snow_ice_basal_acc_coeff": 0.002}),
    ],
)
def test_snow_ice_transformation_process(tmp_path, process, parameters):
    """The continuous snow-to-ice processes are selected through the model options."""
    config = snow_to_ice_config(tmp_path, snow_ice_transformation=process)
    config["parameters"].update(parameters)
    project = hb.load_project(config, base_dir=GLETSCH_DIR)

    assert project.model.options["snow_ice_transformation"] == process
    for name, value in parameters.items():
        assert project.parameters.get(name) == value
    discharge = project.run()
    assert np.all(discharge.to_numpy() >= 0)


GLACIER_MODEL_PARAMETERS = {
    "hbv96": {
        "a_snow": 3,
        "a_ice": 6,
        "fc": 200,
        "lp": 0.8,
        "beta": 2,
        "percol": 1,
        "k_uz": 0.1,
        "alpha": 0.5,
        "k_lz": 0.02,
        "maxbas": 2,
        "k_snow": 0.5,
        "k_ice": 0.3,
    },
    "prevah_unibe": {
        "a_snow_min": 1.5,
        "a_snow_max": 4.5,
        "a_ice_min": 2,
        "a_ice_max": 6,
        "fc": 300,
        "lp": 0.9,
        "beta": 2,
        "k0": 0.5,
        "k1": 0.2,
        "sgrluz": 10,
        "cperc": 0.1,
        "k_gw1": 0.05,
        "k_gw2": 0.01,
        "k_snow": 0.5,
        "k_ice": 0.3,
    },
}


@needs_catchment_packages
@pytest.mark.parametrize("model", ["hbv96", "prevah_unibe"])
@pytest.mark.parametrize(
    "process, extra, yearly",
    [
        ("transform:snow_ice_constant", {"snow_ice_rate": 0.5}, False),
        ("transform:snow_ice_swat", {}, True),
    ],
)
def test_snow_to_ice_in_other_glacier_models(tmp_path, model, process, extra, yearly):
    """The snow-to-ice processes and the yearly action work for every model that
    has a glacier cover, not only Socont."""
    config = snow_to_ice_config(tmp_path)
    options = {
        "land_cover_types": ["open", "glacier"],
        "land_cover_names": ["ground", "glacier"],
        "glacier_infinite_storage": False,
    }
    if model == "prevah_unibe":
        # The default Hock melt needs a radiation forcing this project lacks.
        options["snow_melt_process"] = "melt:degree_day_seasonal"
    config["model"] = {"name": model, "options": options}
    config["parameters"] = dict(GLACIER_MODEL_PARAMETERS[model])

    reference = hb.load_project(copy.deepcopy(config), base_dir=GLETSCH_DIR).run()

    config["model"]["options"]["snow_ice_transformation"] = process
    config["parameters"].update(extra)
    if yearly:
        config["actions"] = {"snow_to_ice": True}
    project = hb.load_project(config, base_dir=GLETSCH_DIR)
    assert project.model.get_action_count() == (1 if yearly else 0)
    discharge = project.run()

    assert np.all(discharge.to_numpy() >= 0)
    # The snow turned into ice changes the glacier melt, hence the discharge.
    assert not np.allclose(discharge.to_numpy(), reference.to_numpy())


GR_GLACIER_PARAMETERS = {
    "X1": 300,
    "X2": 0.0,
    "X3": 80,
    "X4": 1.7,
    "a_snow": 3,
    "a_ice": 6,
    "k_snow": 0.5,
    "k_ice": 0.3,
}


def gr_glacier_config(tmp_path, model, **options):
    """A Gletsch GR4J/GR6J project with a glacier cover (degree-day snow)."""
    config = glacier_config(
        tmp_path,
        ["open", "glacier"],
        ["ground", "glacier"],
        glacier={"outline": "glaciers/sgi_2016.shp"},
    )
    config["model"] = {
        "name": model,
        "options": {
            "land_cover_types": ["open", "glacier"],
            "land_cover_names": ["ground", "glacier"],
            "snow_melt_process": "melt:degree_day",
            **options,
        },
    }
    config["parameters"] = dict(GR_GLACIER_PARAMETERS)
    if model == "gr6j":
        config["parameters"].update({"X5": 0.0, "X6": 5})
    return config


@needs_catchment_packages
@pytest.mark.parametrize(
    "model, options",
    [
        ("gr4j", {}),
        ("gr4j", {"lumped_runoff": True}),
        ("gr4j", {"discrete": False}),
        ("gr6j", {}),
    ],
)
def test_gr_models_with_a_glacier(tmp_path, model, options):
    """GR4J/GR6J take a glacier cover (GSM): its water bypasses the GR stores."""
    config = gr_glacier_config(tmp_path, model, **options)
    project = hb.load_project(config, base_dir=GLETSCH_DIR)

    # The ice melt reservoirs exist, and the a_snow < a_ice constraint holds.
    assert project.parameters.has("k_ice")
    assert ["a_snow", "<", "a_ice"] in project.parameters.constraints
    discharge = project.run()
    assert np.all(discharge.to_numpy() >= 0)

    # The glacier melt adds to the discharge of the same catchment without ice.
    config = gr_glacier_config(tmp_path, model, **options)
    config["parameters"]["a_ice"] = 20
    more_melt = hb.load_project(config, base_dir=GLETSCH_DIR).run()
    assert more_melt.sum() > discharge.sum()


@needs_catchment_packages
def test_gr_models_with_glacier_actions(tmp_path):
    """The glacier evolution actions and processes work with GR4J too."""
    config = gr_glacier_config(
        tmp_path,
        "gr4j",
        glacier_infinite_storage=False,
        snow_ice_transformation="transform:snow_ice_swat",
    )
    config["actions"] = {"snow_to_ice": True}
    project = hb.load_project(config, base_dir=GLETSCH_DIR)
    assert project.model.get_action_count() == 1
    assert project.parameters.has("snow_ice_basal_acc_coeff")
    discharge = project.run()
    assert np.all(discharge.to_numpy() >= 0)


def test_abstract_models_are_not_offered(tmp_path):
    """The abstract HBV base is not a model name (HBV96 is)."""
    config = minimal_config(tmp_path)
    config["model"]["name"] = "hbv"
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "unknown model 'hbv'" in message
    assert "hbv96" in message


@needs_catchment_packages
def test_snow_to_ice_needs_a_finite_ice_storage(tmp_path):
    """The snow cannot be added to an infinite ice storage."""
    config = snow_to_ice_config(tmp_path, glacier_infinite_storage=True)
    config["actions"] = {"snow_to_ice": True}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=GLETSCH_DIR)
    assert "actions.snow_to_ice" in str(excinfo.value)
    assert "glacier_infinite_storage" in str(excinfo.value)


@needs_catchment_packages
def test_snow_to_ice_unknown_land_cover(tmp_path):
    """A land cover that is not a glacier of the model is reported."""
    config = snow_to_ice_config(tmp_path)
    config["actions"] = {"snow_to_ice": {"land_cover": ["glacier", "ground"]}}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=GLETSCH_DIR)
    message = str(excinfo.value)
    assert "actions.snow_to_ice.land_cover: ground is not a glacier" in message
    assert "glacier covers: glacier" in message


def test_snow_to_ice_validation_errors(tmp_path):
    """Wrong keys, months, days and land covers are all reported."""
    config = minimal_config(tmp_path)
    config["actions"] = {
        "snow_to_ice": {
            "update_month": "Septembre",
            "update_day": 32,
            "land_cover": 3,
            "date": "09-30",
        }
    }
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "actions.snow_to_ice: unknown key 'date'" in message
    assert "actions.snow_to_ice.update_month: unknown month 'Septembre'" in message
    assert "actions.snow_to_ice.update_day: expected a day in 1-31" in message
    assert "actions.snow_to_ice.land_cover: expected a glacier land cover" in message

    config["actions"] = {"snow_to_ice": "yes"}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "actions.snow_to_ice: expected a mapping" in str(excinfo.value)


# ---------------------------------------------------------------------------
# forcing.spatialized: series already resolved in space
# ---------------------------------------------------------------------------


def spatialized_config(tmp_path, **forcing_overrides):
    """A project whose forcing is given per elevation band instead of per station."""
    units = tmp_path / "hydro_units.csv"
    units.write_text(
        "id,elevation,area,band\n"
        "-,m,m2,-\n"
        "1,1000,1000000,10\n"
        "2,1100,1000000,10\n"
        "3,2000,1000000,20\n"
        "4,2100,1000000,20\n"
    )

    dates = pd.date_range("1981-01-01", "1981-12-31", freq="D")
    header = "date,10,20"
    precip = [f"{d:%Y-%m-%d},4,6" for d in dates]
    temp = [f"{d:%Y-%m-%d},8,3" for d in dates]
    pet = [f"{d:%Y-%m-%d},1.5,1.0" for d in dates]
    (tmp_path / "precip.csv").write_text("\n".join([header] + precip) + "\n")
    (tmp_path / "temp.csv").write_text("\n".join([header] + temp) + "\n")
    (tmp_path / "pet.csv").write_text("\n".join([header] + pet) + "\n")

    forcing = {
        "spatialized": {
            "precipitation": {
                "file": "precip.csv",
                "time": {"column": "date", "format": "%Y-%m-%d"},
                "columns_are": "band",
            },
            "temperature": {
                "file": "temp.csv",
                "time": {"column": "date", "format": "%Y-%m-%d"},
                "columns_are": "band",
            },
            "pet": {
                "file": "pet.csv",
                "time": {"column": "date", "format": "%Y-%m-%d"},
                "columns_are": "band",
            },
        }
    }
    forcing.update(forcing_overrides)

    return {
        "model": {
            "name": "socont",
            "options": {"soil_storage_nb": 2, "surface_runoff": "linear_storage"},
        },
        "hydro_units": {
            "file": "hydro_units.csv",
            "columns": {"elevation": "elevation", "area": "area", "band": "band"},
        },
        "forcing": forcing,
        "periods": ["1981-01-01", "1981-12-31"],
        "output": str(tmp_path),
        "parameters": dict(PARAMETERS),
    }


def test_spatialized_forcing_runs(tmp_path):
    """Grouped columns reach the units: the two bands get their own values."""
    project = hb.load_project(spatialized_config(tmp_path), base_dir=tmp_path)
    project.run()

    forcing = project.forcing
    idx = forcing.data2D.data_name.index(forcing.Variable.P)
    first_step = np.asarray(forcing.data2D.data[idx])[0]
    assert first_step == pytest.approx([4, 4, 6, 6])


def test_spatialized_forcing_accepts_a_climatology(tmp_path):
    """A day-of-year table is expanded onto the dates of the dated variables."""
    rows = ["day_of_year,10,20"] + [f"{doy},{doy},{doy}" for doy in range(1, 367)]
    (tmp_path / "rad.csv").write_text("\n".join(rows) + "\n")

    config = spatialized_config(tmp_path)
    config["forcing"]["spatialized"]["solar_radiation"] = {
        "file": "rad.csv",
        "day_of_year": "day_of_year",
        "columns_are": "band",
    }
    project = hb.load_project(config, base_dir=tmp_path)

    forcing = project.forcing
    idx = forcing.data2D.data_name.index(forcing.Variable.R_SOLAR)
    got = np.asarray(forcing.data2D.data[idx])[:3, 0]
    assert got == pytest.approx([1, 2, 3])


def test_spatialized_forcing_needs_one_time_specification(tmp_path):
    config = spatialized_config(tmp_path)
    config["forcing"]["spatialized"]["precipitation"].pop("time")
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=tmp_path)
    assert "either 'time'" in str(excinfo.value)


def test_spatialized_forcing_rejects_a_duplicated_variable(tmp_path):
    """The same variable cannot come from a station and from a spatialized file."""
    config = spatialized_config(tmp_path)
    config["forcing"]["file"] = "precip.csv"
    config["forcing"]["time"] = {"column": "date", "format": "%Y-%m-%d"}
    config["forcing"]["columns"] = {"precipitation": "10"}
    config["forcing"]["ref_elevation"] = 1000
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=tmp_path)
    assert "both in 'columns' (station) and in 'spatialized'" in str(excinfo.value)


def test_spatialized_forcing_reports_a_missing_column(tmp_path):
    config = spatialized_config(tmp_path)
    config["forcing"]["spatialized"]["precipitation"]["columns_are"] = "id"
    with pytest.raises(hb.ForcingError, match="No column"):
        hb.load_project(config, base_dir=tmp_path)


def test_parameter_can_widen_its_range(tmp_path):
    """A published value outside the model's default range is expressible."""
    config = minimal_config(tmp_path)
    # a_snow defaults to [2, 12] in Socont; this set wants it below that.
    config["parameters"]["a_snow"] = {"value": 0.5, "min": 0.1, "max": 12}
    project = hb.load_project(config, base_dir=SITTER_DIR)

    assert project.parameters.get("a_snow") == pytest.approx(0.5)


def test_parameter_value_outside_its_own_range_is_refused(tmp_path):
    config = minimal_config(tmp_path)
    config["parameters"]["a_snow"] = {"value": 20, "min": 0.1, "max": 12}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "outside the range given for it" in str(excinfo.value)


def test_parameter_range_needs_both_bounds(tmp_path):
    config = minimal_config(tmp_path)
    config["parameters"]["a_snow"] = {"value": 3, "min": 0.1}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "both 'min' and 'max'" in str(excinfo.value)


def test_parameter_can_follow_a_hydro_unit_property(tmp_path):
    """{value, property}: each unit takes its value from a hydro units column."""
    units = pd.read_csv(SITTER_DIR / "hydro_units_elevation.csv", header=[0, 1])
    units[("capacity", "mm")] = np.linspace(100, 300, len(units))
    units_file = tmp_path / "hydro_units.csv"
    units.to_csv(units_file, index=False)

    config = minimal_config(tmp_path)
    config["hydro_units"] = {
        "file": str(units_file),
        "columns": {"elevation": "elevation", "area": "area", "capacity": "capacity"},
    }
    config["parameters"]["A"] = {"value": 200, "property": "capacity"}
    project = hb.load_project(config, base_dir=SITTER_DIR)

    assert ("slow_reservoir", "capacity", "capacity") in [
        tuple(entry) for entry in project.parameters.get_spatial_parameters()
    ]
    assert np.isfinite(project.run()).all()


def test_parameter_property_must_be_declared(tmp_path):
    config = minimal_config(tmp_path)
    config["parameters"]["A"] = {"value": 200, "property": "capacity"}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "parameters.A.property: 'capacity' is not a hydro unit property" in str(
        excinfo.value
    )


# ---- River network: subbasins and gauges ---------------------------------------


STGALLEN_DIR = TEST_FILES_DIR / "ch_sitter_stgallen"


def _network_files(tmp_path):
    """The St. Gallen bands split in two subbasins, plus the subbasin table and a
    synthetic gauge on the upper subbasin (units in m3/s)."""
    bands = pd.read_csv(STGALLEN_DIR / "elevation_bands.csv", header=[0, 1])
    ids = bands[("id", "-")].to_numpy()
    bands[("subbasin", "-")] = np.where(ids >= 21, 2, 1)
    bands.to_csv(tmp_path / "hydro_units.csv", index=False)
    pd.DataFrame(
        {
            "id": [1, 2],
            "downstream": [0, 1],
            "name": ["St. Gallen", "upper Sitter"],
            "length": [12000.0, 3000.0],
        }
    ).to_csv(tmp_path / "subbasins.csv", index=False)
    # A gauge record for the upper subbasin, in m3/s (any plausible series will do).
    discharge = pd.read_csv(STGALLEN_DIR / "discharge.csv")
    discharge.iloc[:, 1] = discharge.iloc[:, 1] * 0.5
    discharge.to_csv(tmp_path / "q_upper.csv", index=False)
    return discharge.columns[0], discharge.columns[1]


def _network_config(tmp_path, gauges=True):
    date_col, q_col = _network_files(tmp_path)
    config = {
        "model": {
            "name": "socont",
            "options": {
                "soil_storage_nb": 2,
                "surface_runoff": "linear_storage",
                "channel_routing": "lag",
            },
        },
        "hydro_units": {"file": str(tmp_path / "hydro_units.csv")},
        "subbasins": {"file": str(tmp_path / "subbasins.csv")},
        "forcing": {
            "file": str(STGALLEN_DIR / "meteo.csv"),
            "time": {"column": "date", "format": "%d/%m/%Y"},
            "columns": {
                "precipitation": "precip(mm/day)",
                "temperature": "temp(C)",
                "pet": "pet_sim(mm/day)",
            },
            "ref_elevation": 1045,
        },
        "periods": {
            "calibration": ["1981-01-01", "1981-12-31"],
            "validation": ["1982-01-01", "1982-12-31"],
        },
        "output": str(tmp_path / "output"),
        "parameters": {**PARAMETERS, "channel_celerity": 1.0},
    }
    if gauges:
        config["observations"] = [
            {
                "file": str(STGALLEN_DIR / "discharge.csv"),
                "time": {"column": date_col, "format": "%d/%m/%Y"},
                "column": q_col,
            },
            {
                "file": str(tmp_path / "q_upper.csv"),
                "time": {"column": date_col, "format": "%d/%m/%Y"},
                "column": q_col,
                "subbasin": "upper Sitter",
                "units": "m3/s",
                "metric": "nse",
                "weight": 0.5,
            },
        ]
    return config


def test_project_with_subbasins_and_gauges(tmp_path):
    project = hb.load_project(_network_config(tmp_path), base_dir=tmp_path)

    assert project.hydro_units.get_subbasin_ids() == [1, 2]
    assert project.model.channel_routing == "lag"
    assert project.parameters.has("channel_celerity")
    assert project.observations is not None
    assert project.observations.subbasin is None
    assert len(project.gauges) == 1
    gauge = project.gauges[0]
    assert gauge.subbasin == 2
    assert gauge.metric == "nse"
    assert gauge.weight == 0.5
    # m3/s converted to mm per day with the drained area of the upper subbasin.
    areas = project.hydro_units.get_subbasin_areas()
    raw = pd.read_csv(tmp_path / "q_upper.csv").iloc[:, 1].to_numpy()
    expected = raw * 86400.0 / areas.loc[2, "drained"] * 1000.0
    np.testing.assert_allclose(gauge.observed()[:10], expected[:10], rtol=1e-9)

    project.run()
    assert project.model.get_subbasin_ids() == [2, 1]
    table = hb.evaluate_periods(project.model, gauge, project.periods, metrics=("nse",))
    assert np.isfinite(table["nse"]).all()


def test_project_network_validation(tmp_path):
    # An unknown gauge name, a gauge without a network, a missing column.
    config = _network_config(tmp_path)
    config["observations"][1]["subbasin"] = "nowhere"
    with pytest.raises(hb.ConfigurationError, match="unknown subbasin name"):
        hb.load_project(config, base_dir=tmp_path, setup=False)

    config = _network_config(tmp_path)
    del config["subbasins"]
    with pytest.raises(hb.ConfigurationError, match="needs a 'subbasins' section"):
        hb.load_project(config, base_dir=tmp_path, setup=False)

    config = _network_config(tmp_path)
    config["subbasins"]["hydro_units_column"] = "basin_id"
    with pytest.raises(hb.ConfigurationError, match="basin_id"):
        hb.load_project(config, base_dir=tmp_path, setup=False)

    config = _network_config(tmp_path)
    config["observations"][1]["units"] = "gallons"
    with pytest.raises(hb.DataError):
        hb.load_project(config, base_dir=tmp_path, setup=False)


def test_project_calibrate_with_gauges_smoke(tmp_path):
    pytest.importorskip("spotpy")
    config = _network_config(tmp_path)
    config["calibration"] = {
        "algorithm": "mc",
        "repetitions": 2,
        "objective": "nse",
        "parameters": ["a_snow", "k_quick"],
    }
    project = hb.load_project(config, base_dir=tmp_path)
    result = project.calibrate()
    assert np.isfinite(result["score"])


def test_calibration_link_needs_compatible_ranges(tmp_path):
    """A link is refused when the driver can take values the dependent cannot."""
    config = calibration_config(tmp_path)
    # Rain 0.7-1.3, snow 0.5-1.5: a shared value outside 0.7-1.3 would not suit
    # the rain.
    config["calibration"]["parameters"] = ["a_snow", "snow_corr_factor"]
    config["calibration"]["link"] = {"rain_corr_factor": "snow_corr_factor"}
    with pytest.raises(hb.ConfigurationError, match="not within"):
        hb.load_project(config, base_dir=SITTER_DIR)


def test_calibration_link_shares_one_value(tmp_path):
    """With compatible ranges, the dependent follows the calibrated driver."""
    config = calibration_config(tmp_path)
    config["calibration"]["parameters"] = ["a_snow", "snow_corr_factor"]
    config["calibration"]["link"] = {"rain_corr_factor": "snow_corr_factor"}
    config["parameters"]["snow_corr_factor"] = {"value": 1.0, "min": 0.8, "max": 1.3}
    project = hb.load_project(config, base_dir=SITTER_DIR)
    project.calibrate()

    rain = project.parameters.get("rain_corr_factor")
    snow = project.parameters.get("snow_corr_factor")
    assert rain == pytest.approx(snow)
    assert 0.8 <= snow <= 1.3


def test_calibration_link_with_calibrated_ratio(tmp_path):
    """A factor named in the link is a parameter of its own, calibrated."""
    config = calibration_config(tmp_path)
    config["calibration"]["parameters"] = ["a_snow", "rain_corr_factor", "ratio"]
    config["calibration"]["link"] = {
        "snow_corr_factor": {"driver": "rain_corr_factor", "factor": "ratio"}
    }
    config["parameters"]["rain_corr_factor"] = {"value": 1.0, "min": 0.7, "max": 1.0}
    config["parameters"]["ratio"] = {"value": 1.2, "min": 1.0, "max": 1.5}
    project = hb.load_project(config, base_dir=SITTER_DIR)
    assert project.parameters.get("snow_corr_factor") == pytest.approx(1.2)
    project.calibrate()

    rain = project.parameters.get("rain_corr_factor")
    snow = project.parameters.get("snow_corr_factor")
    ratio = project.parameters.get("ratio")
    assert 1.0 <= ratio <= 1.5
    assert snow == pytest.approx(rain * ratio)
    assert snow >= rain


def test_calibration_link_rejects_sets_above_the_cap(tmp_path):
    """With out_of_range: reject, the snow factor stays within its narrower range."""
    config = calibration_config(tmp_path)
    config["calibration"]["algorithm"] = "mc"
    config["calibration"]["repetitions"] = 30
    config["calibration"]["parameters"] = ["a_snow", "rain_corr_factor", "ratio"]
    config["calibration"]["link"] = {
        "snow_corr_factor": {
            "driver": "rain_corr_factor",
            "factor": "ratio",
            "out_of_range": "reject",
        }
    }
    config["parameters"]["rain_corr_factor"] = {"value": 1.0, "min": 0.7, "max": 1.3}
    config["parameters"]["snow_corr_factor"] = {"value": 1.1, "min": 0.5, "max": 1.5}
    config["parameters"]["ratio"] = {"value": 1.1, "min": 1.0, "max": 1.5}
    project = hb.load_project(config, base_dir=SITTER_DIR)
    project.calibrate()

    rain = project.parameters.get("rain_corr_factor")
    snow = project.parameters.get("snow_corr_factor")
    assert rain <= snow <= 1.5
    assert snow == pytest.approx(rain * project.parameters.get("ratio"))


def test_calibration_link_unknown_factor_needs_range(tmp_path):
    config = calibration_config(tmp_path)
    config["calibration"]["link"] = {
        "snow_corr_factor": {"driver": "rain_corr_factor", "factor": "ratio"}
    }
    with pytest.raises(hb.ConfigurationError, match="define its value and range"):
        hb.load_project(config, base_dir=SITTER_DIR)


def test_calibration_link_with_constant_factor(tmp_path):
    config = calibration_config(tmp_path)
    config["calibration"]["link"] = {
        "snow_corr_factor": {"driver": "rain_corr_factor", "factor": 1.1}
    }
    config["parameters"]["rain_corr_factor"] = {"value": 1.0, "min": 0.7, "max": 1.3}
    project = hb.load_project(config, base_dir=SITTER_DIR, setup=False)
    assert project.parameters.get("snow_corr_factor") == pytest.approx(1.1)


def _calibrate_with_rejected_runs(config):
    """Calibrate k_quick from a low range: k_slow < k_quick rejects many sets."""
    config["parameters"]["k_quick"] = {"value": 0.015, "min": 0.001, "max": 0.02}
    config["calibration"]["parameters"] = [
        "a_snow",
        "A",
        "k_slow_1",
        "k_slow_2",
        "k_quick",
    ]


@pytest.mark.parametrize("algorithm", ["rope", "dream"])
def test_calibration_algorithms_with_rejected_runs(tmp_path, algorithm):
    """ROPE and DREAM run through parameter sets rejected by a constraint.

    With k_quick drawn from a low range, k_slow_1 < k_quick and k_slow_2 < k_quick
    reject about half of the random sets: SPOTPY's ROPE then fails on tied scores
    and DREAM on the missing simulation, unless patched.
    """
    config = calibration_config(tmp_path)
    config["calibration"]["algorithm"] = algorithm
    config["calibration"]["repetitions"] = 100
    config["calibration"]["seed"] = 1
    _calibrate_with_rejected_runs(config)
    project = hb.load_project(config, base_dir=SITTER_DIR)
    result = project.calibrate()

    assert np.isfinite(result["score"])
    assert 0 < result["model_runs"] <= 100


@pytest.mark.parametrize("algorithm", ["abc", "fscabc"])
def test_calibration_bee_colonies_maximise_the_skill(tmp_path, algorithm):
    """ABC and FSCABC raise the KGE, through rejected runs, over the whole budget.

    SPOTPY's loop minimised the skill, and a rejected run (penalty negated to
    +1e12) met its convergence test after the first loop.
    """
    config = calibration_config(tmp_path)
    config["calibration"]["algorithm"] = algorithm
    config["calibration"]["repetitions"] = 120
    config["calibration"]["seed"] = 1
    config["calibration"]["options"] = {"eb": 10}
    _calibrate_with_rejected_runs(config)
    project = hb.load_project(config, base_dir=SITTER_DIR)
    result = project.calibrate()

    scores = hb.trainer.get_results(result["sampler"])["score"].to_numpy()
    scores = scores[scores > -1e11]
    # The colony is seeded with 10 random sets: the search must improve on them.
    assert result["score"] == pytest.approx(scores.max())
    assert result["score"] > scores[:10].max()
    # One loop costs at most 30 runs; the budget is spent to the last run.
    assert result["model_runs"] > 60
    assert len(result["sampler"].getdata()) == result["model_runs"]


# --------------------------------------------------------------------------- #
# PREVAH cover tables (the 'prevah' section)
# --------------------------------------------------------------------------- #
TICINO_DIR = TEST_FILES_DIR / "ch_ticino_bellinzona"


def prevah_config(tmp_path, share_soil=False):
    """PREVAH-UniBE on 30 hydro units of the Ticino test data, with three covers."""
    units = tmp_path / "hydro_units_30.csv"
    lines = (TICINO_DIR / "hydro_units.csv").read_text(encoding="utf-8").splitlines()
    units.write_text("\n".join(lines[:32]) + "\n", encoding="utf-8")
    return {
        "model": {
            "name": "prevah_unibe",
            "options": {
                "land_cover_names": ["open", "forest", "wetland"],
                "land_cover_types": ["open", "forest", "wetland"],
                "interception_covers": ["open", "forest", "wetland"],
                "share_soil": share_soil,
            },
        },
        "hydro_units": {
            "file": str(units),
            "columns": {"elevation": "elevation", "awc": "awc", "depth": "soil_depth"},
            "columns_areas": {
                "open": "area_open",
                "forest": "area_forest",
                "wetland": "area_wetland",
            },
        },
        "forcing": {
            "spatialized": {
                "precipitation": {
                    "file": "precipitation.csv",
                    "time": {"column": "date", "format": "%Y-%m-%d"},
                    "columns_are": "mez",
                },
                "temperature": {
                    "file": "temperature.csv",
                    "time": {"column": "date", "format": "%Y-%m-%d"},
                    "columns_are": "mez",
                },
                "solar_radiation": {
                    "file": "potential_radiation.csv",
                    "day_of_year": "day_of_year",
                },
            },
            "pet": {"method": "Hamon_vapor_density", "lat": 46.4},
        },
        "periods": ["1985-01-01", "1985-12-31"],
        "output": str(tmp_path),
        "prevah": {
            "cover_classes": {"open": "alpine_meadow", "forest": "coniferous_forest"},
            "available_water_content": "awc",
            "soil_depth": "depth",
        },
    }


def test_project_prevah_section_applies_the_cover_tables(tmp_path):
    from hydrobricks.land_covers import PREVAH_COVER_VEG_COV

    config = prevah_config(tmp_path)
    config["hydro_units"]["columns"]["mez"] = "mez"
    project = hb.load_project(config, base_dir=TICINO_DIR, setup=False)
    parameters = project.parameters

    # The field capacity of every cover is bound per hydro unit and per month.
    spatial = {
        (component, name)
        for component, name, _ in parameters.get_spatial_monthly_parameters()
    }
    assert spatial == {
        (f"{cover}_soil_moisture", "capacity")
        for cover in ("open", "forest", "wetland")
    }
    # Each cover's canopy and soil take the tables of the class it stands for.
    monthly = {
        (component, name): values
        for component, name, values in parameters.get_monthly_parameters()
    }
    assert list(monthly[("forest_canopy", "et_factor")]) == pytest.approx(
        PREVAH_COVER_VEG_COV["coniferous_forest"]
    )
    assert list(monthly[("open_canopy", "et_factor")]) == pytest.approx(
        PREVAH_COVER_VEG_COV["alpine_meadow"]
    )
    for cover in ("open", "forest", "wetland"):
        assert (f"{cover}_soil_moisture", "albedo_land") in monthly
        # The fallback of the units lacking the properties is defined.
        assert parameters.get(f"fc_{cover}") > 0


def test_project_prevah_section_needs_a_soil_per_cover(tmp_path):
    config = prevah_config(tmp_path, share_soil=True)
    config["hydro_units"]["columns"]["mez"] = "mez"
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=TICINO_DIR, setup=False)
    assert "share_soil: false" in str(excinfo.value)


def test_project_prevah_section_checks_its_inputs(tmp_path):
    config = prevah_config(tmp_path)
    config["hydro_units"]["columns"]["mez"] = "mez"
    config["prevah"]["cover_classes"]["open"] = "alpine_meado"
    config["prevah"]["soil_depth"] = "not_a_column"
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=TICINO_DIR, setup=False)
    message = str(excinfo.value)
    assert "unknown PREVAH cover class 'alpine_meado'" in message
    assert "prevah.soil_depth: 'not_a_column' is not a hydro unit property" in message


def test_project_prevah_section_is_for_prevah_only(tmp_path):
    config = minimal_config(tmp_path)
    config["prevah"] = {"cover_classes": {}}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    assert "'prevah_unibe' model only" in str(excinfo.value)


def test_calibration_scale_overrides_the_default_scale(tmp_path):
    """A log-scaled range cannot reach 0 unless the scale is made linear."""
    config = calibration_config(tmp_path)
    config["parameters"]["k_slow_1"] = {"value": 0.01, "min": 0.0, "max": 0.5}
    with pytest.raises(hb.ConfigurationError, match="log scale"):
        hb.load_project(config, base_dir=SITTER_DIR)

    config["calibration"]["scale"] = {"k_slow_1": "linear", "a_snow": "asinh"}
    project = hb.load_project(config, base_dir=SITTER_DIR)
    assert project.parameters.get_scale("k_slow_1") == "linear"
    assert project.parameters.get_scale("a_snow") == "asinh"
    assert project.parameters.get_scale("A") == "log"


def test_calibration_scale_validation(tmp_path):
    config = calibration_config(tmp_path)
    config["calibration"]["scale"] = {"a_snow": "sqrt", "nope": "log"}
    with pytest.raises(hb.ConfigurationError) as excinfo:
        hb.load_project(config, base_dir=SITTER_DIR)
    message = str(excinfo.value)
    assert "calibration.scale.a_snow" in message
