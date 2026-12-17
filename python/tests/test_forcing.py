# pytest: filterwarnings = ignore:angle from rectified to skew grid parameter lost
# in conversion to CF:UserWarning

import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import hydrobricks as hb

CATCHMENT_DIR = Path(
    os.path.dirname(os.path.realpath(__file__)),
    "..",
    "..",
    "tests",
    "files",
    "catchments",
    "ch_sitter_appenzell",
)


def has_gridded_data_packages() -> bool:
    return hb.HAS_RASTERIO and hb.HAS_NETCDF and hb.HAS_RIOXARRAY and hb.HAS_XARRAY


@pytest.fixture
def hydro_units():
    # Preparation of the hydro units
    hydro_units = hb.HydroUnits()
    hydro_units.load_from_csv(
        CATCHMENT_DIR / "hydro_units_elevation.csv",
        column_elevation="elevation",
        column_area="area",
    )
    return hydro_units


@pytest.fixture
def forcing(hydro_units: hb.HydroUnits):
    forcing = hb.Forcing(hydro_units)
    forcing.load_station_data_from_csv(
        CATCHMENT_DIR / "meteo.csv",
        column_time="date",
        time_format="%d/%m/%Y",
        content={
            "precipitation": "precip(mm/day)",
            "temperature": "temp(C)",
            "pet": "pet_sim(mm/day)",
        },
    )
    return forcing


@pytest.fixture
def parameters():
    parameters = hb.ParameterSet()
    return parameters


def test_forcing_get_variable_enum(hydro_units: hb.HydroUnits):
    forcing = hb.Forcing(hydro_units)
    assert forcing.get_variable_enum("precipitation") == hb.Forcing.Variable.P
    assert forcing.get_variable_enum("precip") == hb.Forcing.Variable.P
    assert forcing.get_variable_enum("p") == hb.Forcing.Variable.P
    assert forcing.get_variable_enum("temperature") == hb.Forcing.Variable.T
    assert forcing.get_variable_enum("temp") == hb.Forcing.Variable.T
    assert forcing.get_variable_enum("t") == hb.Forcing.Variable.T
    assert forcing.get_variable_enum("temperature_min") == hb.Forcing.Variable.T_MIN
    assert forcing.get_variable_enum("min_temperature") == hb.Forcing.Variable.T_MIN
    assert forcing.get_variable_enum("t_min") == hb.Forcing.Variable.T_MIN
    assert forcing.get_variable_enum("tmin") == hb.Forcing.Variable.T_MIN
    assert forcing.get_variable_enum("temperature_max") == hb.Forcing.Variable.T_MAX
    assert forcing.get_variable_enum("max_temperature") == hb.Forcing.Variable.T_MAX
    assert forcing.get_variable_enum("t_max") == hb.Forcing.Variable.T_MAX
    assert forcing.get_variable_enum("tmax") == hb.Forcing.Variable.T_MAX
    assert forcing.get_variable_enum("pet") == hb.Forcing.Variable.PET
    assert forcing.get_variable_enum("relative_humidity") == hb.Forcing.Variable.RH
    assert forcing.get_variable_enum("rh") == hb.Forcing.Variable.RH
    rh_min = hb.Forcing.Variable.RH_MIN
    assert forcing.get_variable_enum("relative_humidity_min") == rh_min
    assert forcing.get_variable_enum("min_relative_humidity") == rh_min
    assert forcing.get_variable_enum("rh_min") == rh_min
    assert forcing.get_variable_enum("rhmin") == rh_min
    rh_max = hb.Forcing.Variable.RH_MAX
    assert forcing.get_variable_enum("relative_humidity_max") == rh_max
    assert forcing.get_variable_enum("max_relative_humidity") == rh_max
    assert forcing.get_variable_enum("rh_max") == rh_max
    assert forcing.get_variable_enum("rhmax") == rh_max
    assert forcing.get_variable_enum("net_radiation") == hb.Forcing.Variable.R_NET
    assert forcing.get_variable_enum("r_net") == hb.Forcing.Variable.R_NET
    assert forcing.get_variable_enum("r_n") == hb.Forcing.Variable.R_NET
    assert forcing.get_variable_enum("rn") == hb.Forcing.Variable.R_NET
    assert forcing.get_variable_enum("solar_radiation") == hb.Forcing.Variable.R_SOLAR
    assert forcing.get_variable_enum("r_solar") == hb.Forcing.Variable.R_SOLAR
    assert forcing.get_variable_enum("r_s") == hb.Forcing.Variable.R_SOLAR
    assert forcing.get_variable_enum("rs") == hb.Forcing.Variable.R_SOLAR
    assert forcing.get_variable_enum("sunshine_duration") == hb.Forcing.Variable.SD
    assert forcing.get_variable_enum("sd") == hb.Forcing.Variable.SD
    assert forcing.get_variable_enum("wind_speed") == hb.Forcing.Variable.WIND
    assert forcing.get_variable_enum("wind") == hb.Forcing.Variable.WIND


def test_forcing_load_station_data_from_csv(hydro_units: hb.HydroUnits):
    forcing = hb.Forcing(hydro_units)
    forcing.load_station_data_from_csv(
        CATCHMENT_DIR / "meteo.csv",
        column_time="date",
        time_format="%d/%m/%Y",
        content={
            "precipitation": "precip(mm/day)",
            "temperature": "temp(C)",
            "pet": "pet_sim(mm/day)",
        },
    )
    assert len(forcing.data1D.data_name) == 3
    assert forcing.data1D.data_name == [
        hb.Forcing.Variable.P,
        hb.Forcing.Variable.T,
        hb.Forcing.Variable.PET,
    ]
    assert forcing.data1D.data[0].shape[0] > 0
    assert forcing.data1D.data[1].shape[0] > 0
    assert forcing.data1D.data[2].shape[0] > 0


def test_correct_station_data(forcing: hb.Forcing):
    forcing.correct_station_data(
        variable="precipitation",
        method="additive",
        correction_factor="param:precip_corr",
    )
    assert len(forcing._operations) == 1
    assert forcing._operations[0]["type"] == "prior_correction"
    assert forcing._operations[0]["method"] == "additive"


def test_spatialize_from_station_data(forcing: hb.Forcing):
    forcing.spatialize_from_station_data(
        variable="temperature",
        method="additive_elevation_gradient",
        ref_elevation=1250,
        gradient="param:temp_gradients",
    )
    forcing.spatialize_from_station_data(
        variable="precipitation",
        method="multiplicative_elevation_gradient",
        ref_elevation=1250,
        gradient="param:precip_gradient",
    )
    assert len(forcing._operations) == 2
    assert forcing._operations[0]["type"] == "spatialize_from_station"
    assert forcing._operations[0]["method"] == "additive_elevation_gradient"


def test_compute_pet(forcing: hb.Forcing):
    forcing.compute_pet(
        method="Priestley-Taylor", use=["t", "rs", "tmax", "tmin", "rh", "lat"]
    )
    assert len(forcing._operations) == 1
    assert forcing._operations[0]["type"] == "compute_pet"
    assert forcing._operations[0]["method"] == "Priestley-Taylor"


def test_correct_station_data_unknown_variable_raises_at_call(forcing: hb.Forcing):
    # An unrecognized variable name is reported immediately, not at apply time.
    with pytest.raises(hb.ForcingError):
        forcing.correct_station_data(variable="not_a_variable", correction_factor=0.9)
    assert len(forcing._operations) == 0


def test_correct_station_data_unknown_method_raises_at_call(forcing: hb.Forcing):
    with pytest.raises(hb.ForcingError):
        forcing.correct_station_data(
            variable="precipitation", method="scale", correction_factor=0.9
        )
    assert len(forcing._operations) == 0


def test_correct_station_data_missing_factor_raises_at_call(forcing: hb.Forcing):
    with pytest.raises(hb.ForcingError):
        forcing.correct_station_data(variable="precipitation", method="additive")
    assert len(forcing._operations) == 0


def test_spatialize_from_station_data_unknown_method_raises_at_call(
    forcing: hb.Forcing,
):
    with pytest.raises(hb.ForcingError):
        forcing.spatialize_from_station_data(
            variable="temperature", method="linear_gradient", ref_elevation=1250
        )
    assert len(forcing._operations) == 0


def test_compute_pet_unknown_method_raises_at_call(forcing: hb.Forcing):
    if not hb.HAS_PYET:
        return
    with pytest.raises(hb.ForcingError):
        forcing.compute_pet(method="NotAMethod", use=["t", "lat"])
    assert len(forcing._operations) == 0


def test_apply_prior_correction_multiplicative(
    forcing: hb.Forcing, parameters: hb.ParameterSet
):
    parameters.add_data_parameter("precip_corr_factor", 0.85)
    forcing.correct_station_data(
        variable="precipitation",
        method="multiplicative",
        correction_factor="param:precip_corr_factor",
    )
    sum_before = forcing.data1D.data[0].sum()
    forcing.apply_operations(parameters)
    sum_after = forcing.data1D.data[0].sum()
    assert sum_after == pytest.approx(sum_before * 0.85)


def test_apply_prior_correction_additive(
    forcing: hb.Forcing, parameters: hb.ParameterSet
):
    parameters.add_data_parameter("temp_corr_factor", 1.1)
    forcing.correct_station_data(
        variable="temperature",
        method="additive",
        correction_factor="param:temp_corr_factor",
    )
    sum_before = forcing.data1D.data[1].sum()
    forcing.apply_operations(parameters)
    sum_after = forcing.data1D.data[1].sum()
    data_length = forcing.data1D.data[1].shape[0]
    assert sum_after == pytest.approx(sum_before + data_length * 1.1)


def test_apply_spatialization_from_station_data_temperature(
    forcing: hb.Forcing, parameters: hb.ParameterSet
):
    parameters.add_data_parameter("temp_gradients", -0.6)
    forcing.spatialize_from_station_data(
        variable="temperature", ref_elevation=1250, gradient="param:temp_gradients"
    )
    forcing.apply_operations(parameters)
    assert len(forcing.data2D.data) == 1
    assert forcing.data2D.data[0].shape == (
        len(forcing.data1D.time),
        len(forcing.hydro_units),
    )
    diff_50m = forcing.data2D.data[0][0, 0] - forcing.data2D.data[0][0, 1]
    assert diff_50m == pytest.approx(0.6 / 2)


def test_apply_spatialization_from_station_data_precipitation(
    forcing: hb.Forcing, parameters: hb.ParameterSet
):
    parameters.add_data_parameter("precip_gradient", 1.1)
    forcing.spatialize_from_station_data(
        variable="precipitation", ref_elevation=1250, gradient="param:precip_gradient"
    )
    forcing.apply_operations(parameters)
    assert len(forcing.data2D.data) == 1
    assert forcing.data2D.data[0].shape == (
        len(forcing.data1D.time),
        len(forcing.hydro_units),
    )


def test_apply_pet_computation_wrong_variable_name(forcing: hb.Forcing):
    if not hb.HAS_PYET:
        return
    forcing.compute_pet(
        method="Priestley-Taylor", use=["xy", "rs", "tmax", "tmin", "rh", "lat"]
    )
    with pytest.raises(hb.ForcingError):
        forcing.apply_operations()


def test_apply_pet_computation_variables_not_available(forcing: hb.Forcing):
    if not hb.HAS_PYET:
        return
    forcing.compute_pet(
        method="Priestley-Taylor",
        use=["t", "rs", "tmax", "tmin", "rh", "lat"],
        lat=47.3,
    )
    with pytest.raises(hb.DataError):
        forcing.apply_operations()


def test_apply_pet_computation_hamon(forcing: hb.Forcing):
    if not hb.HAS_PYET:
        return
    forcing.spatialize_from_station_data(
        variable="temperature",
        method="additive_elevation_gradient",
        ref_elevation=1250,
        gradient=-0.6,
    )
    forcing.compute_pet(method="Hamon", use=["t", "lat"], lat=47.3)
    forcing.apply_operations()
    assert len(forcing.data2D.data) == 2
    assert "pet" in forcing.data2D.data_name


def _hamon_pet_total(forcing: hb.Forcing, method: str) -> float:
    forcing.spatialize_from_station_data(
        variable="temperature",
        method="additive_elevation_gradient",
        ref_elevation=1250,
        gradient=-0.6,
    )
    forcing.compute_pet(method=method, use=["t", "lat"], lat=47.3)
    forcing.apply_operations()
    idx = forcing.data2D.data_name.index(forcing.Variable.PET)
    return float(forcing.data2D.data[idx].sum())


def test_apply_pet_computation_hamon_vapor_density(
    forcing: hb.Forcing, hydro_units: hb.HydroUnits
):
    # The vapour-density Hamon differs from the default Hamon (pyet method=0, an
    # exponential variant) and yields a distinct, positive PET.
    if not hb.HAS_PYET:
        return
    default_total = _hamon_pet_total(forcing, "Hamon")
    forcing_vd = hb.Forcing(hydro_units)
    forcing_vd.load_station_data_from_csv(
        CATCHMENT_DIR / "meteo.csv",
        column_time="date",
        time_format="%d/%m/%Y",
        content={"temperature": "temp(C)"},
    )
    vd_total = _hamon_pet_total(forcing_vd, "Hamon_vapor_density")
    assert vd_total > 0
    assert vd_total != pytest.approx(default_total)


def test_hamon_vapor_density_follows_the_published_formula():
    # 0.1651 (S0/12) 216.7 es/(T + 273.3), es in hPa (Magnus-Tetens). pyet's
    # hamon(method=2) instead puts T + 273.3 in the exponent of es, which damps the
    # seasonal amplitude; this must not.
    if not hb.HAS_PYET:
        return
    from pyet.meteo_utils import daylight_hours

    index = pd.date_range("2000-01-01", "2000-12-31")
    tmean = pd.Series(np.linspace(-5.0, 25.0, len(index)), index=index)
    lat = 47.3 * np.pi / 180

    pet = hb.Forcing._hamon_vapor_density(tmean, lat)

    day_length = daylight_hours(index, lat)
    vapor_pressure = 6.1078 * np.exp(17.27 * tmean / (tmean + 237.3))
    expected = 0.1651 * (day_length / 12) * 216.7 * vapor_pressure / (tmean + 273.3)
    assert pet.to_numpy() == pytest.approx(expected.to_numpy())
    # The amplitude pyet's variant loses: ~14 % at 18 degrees.
    warm = tmean.sub(18.0).abs().idxmin()
    pyet_variant = (
        218.527
        * (daylight_hours(index, lat)[index.get_loc(warm)] / 12)
        / (tmean[warm] + 273.3)
        * np.exp(17.26939 * tmean[warm] / (tmean[warm] + 273.3))
    )
    assert pyet_variant / pet[warm] == pytest.approx(0.86, abs=0.01)


def test_hamon_vapor_density_daylight_offset():
    # PREVAH and WaSiM add 0.277 h of twilight to the day length.
    if not hb.HAS_PYET:
        return
    index = pd.date_range("2000-06-01", "2000-06-30")
    tmean = pd.Series(18.0, index=index)
    lat = 47.3 * np.pi / 180

    plain = hb.Forcing._hamon_vapor_density(tmean, lat)
    shifted = hb.Forcing._hamon_vapor_density(tmean, lat, daylight_offset=0.277)

    assert (shifted > plain).all()
    assert float(shifted.mean() / plain.mean()) == pytest.approx(1.018, abs=0.002)


def test_apply_pet_computation_linacre(forcing: hb.Forcing):
    if not hb.HAS_PYET:
        return
    # Faking tmin and tmax
    forcing.data1D.data_name.append(forcing.Variable.T_MIN)
    forcing.data1D.data.append(forcing.data1D.data[1] - 5)
    forcing.data1D.data_name.append(forcing.Variable.T_MAX)
    forcing.data1D.data.append(forcing.data1D.data[1] + 5)
    forcing.spatialize_from_station_data(
        variable="temperature",
        method="additive_elevation_gradient",
        ref_elevation=1250,
        gradient=-0.6,
    )
    forcing.spatialize_from_station_data(
        variable="tmin",
        method="additive_elevation_gradient",
        ref_elevation=1250,
        gradient=-0.6,
    )
    forcing.spatialize_from_station_data(
        variable="tmax",
        method="additive_elevation_gradient",
        ref_elevation=1250,
        gradient=-0.6,
    )
    forcing.compute_pet(
        method="Linacre", use=["t", "tmin", "tmax", "lat", "elevation"], lat=47.3
    )
    forcing.apply_operations()
    assert len(forcing.data2D.data) == 4
    assert "pet" in forcing.data2D.data_name


def test_create_file(forcing: hb.Forcing):
    if not hb.HAS_NETCDF:
        return

    forcing.spatialize_from_station_data(
        variable="temperature", ref_elevation=1250, gradient=-0.6
    )
    forcing.spatialize_from_station_data(
        variable="precipitation", ref_elevation=1250, gradient=0.05
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
        forcing.save_as(tmp_dir + "/test.nc")
        assert os.path.isfile(tmp_dir + "/test.nc")


def test_load_file(
    forcing: hb.Forcing, parameters: hb.ParameterSet, hydro_units: hb.HydroUnits
):
    if not hb.HAS_NETCDF:
        return

    forcing.spatialize_from_station_data(
        variable="temperature", ref_elevation=1250, gradient=-0.6
    )
    forcing.spatialize_from_station_data(
        variable="precipitation", ref_elevation=1250, gradient=0.05
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
        forcing.save_as(tmp_dir + "/test.nc")
        forcing2 = hb.Forcing(hydro_units)
        forcing2.load_from(tmp_dir + "/test.nc")
        assert forcing2.data2D.data_name == forcing.data2D.data_name
        assert len(forcing2.data2D.time) == len(forcing.data2D.time)
        assert forcing2.data2D.time[0] == forcing.data2D.time[0]
        assert forcing2.data2D.data[0].shape == forcing.data2D.data[0].shape
        assert forcing2.data2D.data[1].shape == forcing.data2D.data[1].shape


def test_regrid_from_netcdf_single_file(hydro_units: hb.HydroUnits):
    if not has_gridded_data_packages():
        return

    forcing = hb.Forcing(hydro_units)
    forcing.spatialize_from_gridded_data(
        variable="precipitation",
        path=CATCHMENT_DIR / "gridded_precip.nc",
        data_crs=2056,
        var_name="RhiresD",
        dim_x="E",
        dim_y="N",
        raster_hydro_units=CATCHMENT_DIR / "unit_ids.tif",
        apply_data_gradient=False,
    )
    forcing.apply_operations()

    assert len(forcing.data2D.data) == 1
    assert forcing.data2D.data[0].shape[0] == 3
    assert forcing.data2D.data[0].shape[1] == 35


def test_regrid_from_netcdf_single_hydro_unit(tmp_path):
    """A lumped catchment: a single hydro unit covering the whole raster."""
    if not has_gridded_data_packages():
        return
    import rasterio

    with rasterio.open(CATCHMENT_DIR / "unit_ids.tif") as src:
        ids = src.read(1)
        profile = src.profile
    ids[ids > 0] = 1
    with rasterio.open(tmp_path / "unit_ids.tif", "w", **profile) as dst:
        dst.write(ids, 1)
    (tmp_path / "hydro_units.csv").write_text(
        "id,elevation,area\n-,m,m2\n1,1250,74440000\n", encoding="utf-8"
    )
    hydro_units = hb.HydroUnits()
    hydro_units.load_from_csv(
        tmp_path / "hydro_units.csv", column_elevation="elevation", column_area="area"
    )

    forcing = hb.Forcing(hydro_units)
    forcing.spatialize_from_gridded_data(
        variable="precipitation",
        path=CATCHMENT_DIR / "gridded_precip.nc",
        data_crs=2056,
        var_name="RhiresD",
        dim_x="E",
        dim_y="N",
        raster_hydro_units=tmp_path / "unit_ids.tif",
        apply_data_gradient=False,
    )
    forcing.apply_operations()

    assert forcing.data2D.data[0].shape[1] == 1
    assert np.isfinite(forcing.data2D.data[0]).all()


def test_regrid_from_netcdf_multiple_files(hydro_units: hb.HydroUnits):
    if not has_gridded_data_packages():
        return

    forcing = hb.Forcing(hydro_units)
    forcing.spatialize_from_gridded_data(
        variable="precipitation",
        path=CATCHMENT_DIR,
        file_pattern="*_precip.nc",
        data_crs=2056,
        var_name="RhiresD",
        dim_x="E",
        dim_y="N",
        raster_hydro_units=CATCHMENT_DIR / "unit_ids.tif",
        apply_data_gradient=False,
    )
    forcing.apply_operations()

    assert len(forcing.data2D.data) == 1
    assert forcing.data2D.data[0].shape[0] == 3
    assert forcing.data2D.data[0].shape[1] == 35


def test_regrid_from_netcdf_trims_a_source_covering_a_longer_period(
    hydro_units: hb.HydroUnits, tmp_path
):
    if not has_gridded_data_packages():
        return

    import xarray as xr

    # A second source covering two days more than the first one, as an operational
    # product updated at its own cadence does.
    with xr.open_dataset(CATCHMENT_DIR / "gridded_precip.nc") as nc_data:
        time = nc_data["time"].values
        extra_time = time[-1] + np.array([1, 2], dtype="timedelta64[D]").astype(
            "timedelta64[ns]"
        )
        longer = nc_data.reindex(
            time=np.concatenate([time, extra_time]), method="ffill"
        )
        longer.to_netcdf(tmp_path / "gridded_longer.nc")

    forcing = hb.Forcing(hydro_units)
    for variable, path in (
        ("precipitation", CATCHMENT_DIR / "gridded_precip.nc"),
        ("temperature", tmp_path / "gridded_longer.nc"),
    ):
        forcing.spatialize_from_gridded_data(
            variable=variable,
            path=path,
            data_crs=2056,
            var_name="RhiresD",
            dim_x="E",
            dim_y="N",
            raster_hydro_units=CATCHMENT_DIR / "unit_ids.tif",
            apply_data_gradient=False,
        )
    forcing.apply_operations()

    # The extra steps are dropped, and the kept ones are the right ones.
    assert len(forcing.data2D.time) == 3
    assert forcing.data2D.data[1].shape == (3, 35)
    assert np.allclose(forcing.data2D.data[1], forcing.data2D.data[0])


def test_regrid_from_netcdf_raises_when_a_block_fails(
    hydro_units: hb.HydroUnits, tmp_path, monkeypatch
):
    if not has_gridded_data_packages():
        return

    from hydrobricks.time_series import TimeSeries2D

    # A block that fails after writing (e.g. a network read error on the next
    # file) must stop the regridding, not leave zeros behind it in the cache.
    extract = TimeSeries2D._extract_time_step_data_weights

    def failing_extract(self, data_var, unit_weights, i_block, block_size):
        extract(self, data_var, unit_weights, i_block, block_size)
        if i_block == 0:
            raise OSError("NetCDF: HDF error")

    monkeypatch.setattr(
        TimeSeries2D, "_extract_time_step_data_weights", failing_extract
    )

    forcing = _spatialize_gridded_period(
        hydro_units, "1962-01-01", "1962-01-03", cache_dir=tmp_path
    )
    with pytest.raises(OSError, match="HDF error"):
        forcing.apply_operations()
    assert not list(tmp_path.glob("forcing_regrid_*"))


def _spatialize_gridded_period(hydro_units, start_date, end_date, cache_dir=None):
    forcing = hb.Forcing(hydro_units, cache_dir=cache_dir)
    forcing.spatialize_from_gridded_data(
        variable="precipitation",
        path=CATCHMENT_DIR / "gridded_precip.nc",
        data_crs=2056,
        var_name="RhiresD",
        dim_x="E",
        dim_y="N",
        raster_hydro_units=CATCHMENT_DIR / "unit_ids.tif",
        apply_data_gradient=False,
        start_date=start_date,
        end_date=end_date,
    )
    return forcing


def test_load_station_data_trims_to_the_modelling_period(hydro_units: hb.HydroUnits):
    forcing = hb.Forcing(hydro_units)
    forcing.load_station_data_from_csv(
        CATCHMENT_DIR / "meteo.csv",
        column_time="date",
        time_format="%d/%m/%Y",
        content={"precipitation": "precip(mm/day)"},
        start_date="1981-10-01",
        end_date="1982-09-30",
    )

    time = pd.DatetimeIndex(forcing.data1D.time)
    assert len(time) == 365
    assert time[0] == pd.Timestamp("1981-10-01")
    assert time[-1] == pd.Timestamp("1982-09-30")
    assert len(forcing.data1D.data[0]) == 365


def test_regrid_from_netcdf_trims_to_the_modelling_period(hydro_units: hb.HydroUnits):
    if not has_gridded_data_packages():
        return

    forcing = _spatialize_gridded_period(hydro_units, "1962-01-02", "1962-01-03")
    forcing.apply_operations()

    assert forcing.data2D.data[0].shape == (2, 35)
    assert pd.Timestamp(forcing.data2D.time[0]) == pd.Timestamp("1962-01-02")
    assert pd.Timestamp(forcing.data2D.time[1]) == pd.Timestamp("1962-01-03")


def test_regrid_from_netcdf_needs_the_period_to_be_covered(hydro_units: hb.HydroUnits):
    if not has_gridded_data_packages():
        return

    # The data stops on 1962-01-03: the missing steps cannot be invented.
    forcing = _spatialize_gridded_period(hydro_units, "1962-01-01", "1962-01-10")
    with pytest.raises(hb.DataError):
        forcing.apply_operations()


def test_regrid_cache_miss_on_period_change(hydro_units: hb.HydroUnits, tmp_path):
    if not has_gridded_data_packages():
        return

    for start_date in ("1962-01-01", "1962-01-02"):
        forcing = _spatialize_gridded_period(
            hydro_units, start_date, "1962-01-03", cache_dir=tmp_path
        )
        forcing.apply_operations()

    assert len(list(tmp_path.glob("forcing_regrid_*.csv"))) == 2


def _spatialize_gridded_precip(hydro_units, cache_dir=None, data_crs=2056):
    forcing = hb.Forcing(hydro_units, cache_dir=cache_dir)
    forcing.spatialize_from_gridded_data(
        variable="precipitation",
        path=CATCHMENT_DIR / "gridded_precip.nc",
        data_crs=data_crs,
        var_name="RhiresD",
        dim_x="E",
        dim_y="N",
        raster_hydro_units=CATCHMENT_DIR / "unit_ids.tif",
        apply_data_gradient=False,
    )
    forcing.apply_operations()
    return forcing


def test_regrid_cache_disabled_by_default(hydro_units: hb.HydroUnits):
    forcing = hb.Forcing(hydro_units)
    assert forcing.cache_dir is None


def test_regrid_cache_roundtrip(hydro_units: hb.HydroUnits, tmp_path, monkeypatch):
    if not has_gridded_data_packages():
        return

    forcing = _spatialize_gridded_precip(hydro_units, cache_dir=tmp_path)
    cache_files = list(tmp_path.glob("forcing_regrid_*.csv"))
    assert len(cache_files) == 1

    # The second run must not open the netCDF file at all.
    import hydrobricks.time_series as ts_module

    def _fail(*args, **kwargs):
        raise AssertionError("cache miss: the netCDF file was opened")

    monkeypatch.setattr(ts_module.xr, "open_dataset", _fail)
    forcing2 = _spatialize_gridded_precip(hydro_units, cache_dir=tmp_path)

    assert len(list(tmp_path.glob("forcing_regrid_*.csv"))) == 1
    assert np.allclose(forcing2.data2D.data[0], forcing.data2D.data[0])
    assert len(forcing2.data2D.time) == len(forcing.data2D.time)
    assert forcing2.data2D.time[0] == forcing.data2D.time[0]


def test_regrid_cache_miss_on_option_change(tmp_path):
    if not has_gridded_data_packages():
        return

    catchment = hb.Catchment(CATCHMENT_DIR / "outline.shp")
    catchment.extract_dem(CATCHMENT_DIR / "dem.tif")
    catchment.create_elevation_bands(method="equal_intervals", distance=50)
    catchment.save_unit_ids_raster(tmp_path)
    cache_dir = tmp_path / "cache"

    for gradient_type in ("additive", "multiplicative"):
        forcing = hb.Forcing(catchment, cache_dir=cache_dir)
        forcing.spatialize_from_gridded_data(
            variable="precipitation",
            path=CATCHMENT_DIR / "gridded_precip.nc",
            data_crs=2056,
            var_name="RhiresD",
            dim_x="E",
            dim_y="N",
            raster_hydro_units=tmp_path / "unit_ids.tif",
            apply_data_gradient=True,
            gradient_type=gradient_type,
        )
        forcing.apply_operations()

    assert len(list(cache_dir.glob("forcing_regrid_*.csv"))) == 2


def test_regrid_cache_invalidated_by_mtime(hydro_units: hb.HydroUnits, tmp_path):
    if not has_gridded_data_packages():
        return

    import shutil

    nc_copy = tmp_path / "gridded_precip.nc"
    shutil.copy2(CATCHMENT_DIR / "gridded_precip.nc", nc_copy)
    cache_dir = tmp_path / "cache"

    def run():
        forcing = hb.Forcing(hydro_units, cache_dir=cache_dir)
        forcing.spatialize_from_gridded_data(
            variable="precipitation",
            path=nc_copy,
            data_crs=2056,
            var_name="RhiresD",
            dim_x="E",
            dim_y="N",
            raster_hydro_units=CATCHMENT_DIR / "unit_ids.tif",
            apply_data_gradient=False,
        )
        forcing.apply_operations()

    run()
    assert len(list(cache_dir.glob("forcing_regrid_*.csv"))) == 1
    stat = nc_copy.stat()
    os.utime(nc_copy, (stat.st_atime, stat.st_mtime + 10))
    run()
    assert len(list(cache_dir.glob("forcing_regrid_*.csv"))) == 2


def test_regrid_cache_day_of_year_roundtrip(tmp_path):
    from hydrobricks.time_series import TimeSeries2D

    doy = np.arange(1, 367)
    matrix = np.arange(366 * 2, dtype=float).reshape(366, 2)

    ts_out = TimeSeries2D()
    ts_out.time = pd.Series(pd.date_range("2001-01-01", "2001-12-31"))
    ts_out.data.append(matrix)
    cache_path = tmp_path / "forcing_regrid_test.csv"
    ts_out._save_regrid_cache(cache_path, "day_of_year", doy, np.array([1, 2]))
    assert cache_path.exists()

    ts_in = TimeSeries2D()
    ts_in.time = pd.Series(pd.date_range("2001-01-01", "2001-12-31"))
    assert ts_in._load_regrid_cache(cache_path)
    # 2001 is not a leap year: days of year 1..365 map to rows 0..364.
    assert ts_in.data[0].shape == (365, 2)
    assert np.allclose(ts_in.data[0], matrix[:365, :])


def test_regrid_cache_day_of_year_after_spatialized_forcing(tmp_path):
    """A day-of-year cache loads over a time held as a DatetimeIndex.

    Spatialized (CSV) forcing sets the time as a DatetimeIndex, which has no
    '.dt' accessor; the cached potential radiation loaded after it failed.
    """
    from hydrobricks.time_series import TimeSeries2D

    doy = np.arange(1, 367)
    matrix = np.arange(366 * 2, dtype=float).reshape(366, 2)
    ts_out = TimeSeries2D()
    ts_out.data.append(matrix)
    cache_path = tmp_path / "forcing_regrid_test.csv"
    ts_out._save_regrid_cache(cache_path, "day_of_year", doy, np.array([1, 2]))

    ts_in = TimeSeries2D()
    ts_in.time = pd.date_range("2001-01-01", "2001-12-31")
    assert ts_in._load_regrid_cache(cache_path)
    assert np.allclose(ts_in.data[0], matrix[:365, :])


def test_regrid_from_netcdf_with_data_gradient():
    if not has_gridded_data_packages():
        return

    catchment = hb.Catchment(CATCHMENT_DIR / "outline.shp")
    catchment.extract_dem(CATCHMENT_DIR / "dem.tif")
    catchment.create_elevation_bands(method="equal_intervals", distance=50)

    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment.save_unit_ids_raster(Path(tmp_dir))
        assert (Path(tmp_dir) / "unit_ids.tif").exists()

        forcing = hb.Forcing(catchment)
        forcing.spatialize_from_gridded_data(
            variable="precipitation",
            path=CATCHMENT_DIR / "gridded_precip.nc",
            data_crs=2056,
            var_name="RhiresD",
            dim_x="E",
            dim_y="N",
            raster_hydro_units=Path(tmp_dir) / "unit_ids.tif",
            apply_data_gradient=True,
        )
        forcing.apply_operations()

        assert len(forcing.data2D.data) == 1
        assert forcing.data2D.data[0].shape[0] == 3
        assert forcing.data2D.data[0].shape[1] == 36


# ---------------------------------------------------------------------------
# Forcing that is already spatialized, one column per unit or per group
# ---------------------------------------------------------------------------


@pytest.fixture
def banded_units(tmp_path):
    """Four units in two elevation bands, so grouped columns are actually shared."""
    path = tmp_path / "hydro_units.csv"
    path.write_text(
        "id,elevation,area,band\n"
        "-,m,m2,-\n"
        "1,1000,1000000,10\n"
        "2,1100,1000000,10\n"
        "3,2000,1000000,20\n"
        "4,2100,1000000,20\n"
    )
    units = hb.HydroUnits()
    units.load_from_csv(
        path,
        column_elevation="elevation",
        column_area="area",
        other_columns={"band": "band"},
    )
    return units


def _write_series(path, header, rows):
    lines = [header] + rows
    path.write_text("\n".join(lines) + "\n")
    return path


def test_spatialized_columns_per_unit(tmp_path, banded_units):
    path = _write_series(
        tmp_path / "precip.csv",
        "date,1,2,3,4",
        ["2020-01-01,1,2,3,4", "2020-01-02,5,6,7,8"],
    )
    forcing = hb.Forcing(banded_units)
    forcing.load_spatialized_data_from_csv(
        path, variable="precipitation", column_time="date"
    )

    idx = forcing.data2D.data_name.index(forcing.Variable.P)
    assert np.asarray(forcing.data2D.data[idx]) == pytest.approx(
        np.array([[1, 2, 3, 4], [5, 6, 7, 8]])
    )
    assert len(forcing.data2D.time) == 2


def test_spatialized_columns_per_group_are_shared(tmp_path, banded_units):
    """Two columns, four units: each unit reads the column of its band."""
    path = _write_series(
        tmp_path / "temp.csv", "date,10,20", ["2020-01-01,3,-2", "2020-01-02,4,-1"]
    )
    forcing = hb.Forcing(banded_units)
    forcing.load_spatialized_data_from_csv(
        path, variable="temperature", column_time="date", columns_are="band"
    )

    idx = forcing.data2D.data_name.index(forcing.Variable.T)
    assert np.asarray(forcing.data2D.data[idx]) == pytest.approx(
        np.array([[3, 3, -2, -2], [4, 4, -1, -1]])
    )


def test_spatialized_climatology_repeats_every_year(tmp_path, banded_units):
    """A day-of-year table is expanded onto the dates already loaded."""
    dates = pd.date_range("2020-12-30", periods=4, freq="D")  # crosses the new year
    rows = [f"{d.strftime('%Y-%m-%d')},1,1,1,1" for d in dates]
    forcing = hb.Forcing(banded_units)
    forcing.load_spatialized_data_from_csv(
        _write_series(tmp_path / "p.csv", "date,1,2,3,4", rows),
        variable="precipitation",
        column_time="date",
    )

    # One row per day of the year, the value being the day of the year itself.
    rad_rows = [f"{doy}," + ",".join([str(doy)] * 4) for doy in range(1, 367)]
    forcing.load_spatialized_data_from_csv(
        _write_series(tmp_path / "rad.csv", "day_of_year,1,2,3,4", rad_rows),
        variable="solar_radiation",
        column_day_of_year="day_of_year",
    )

    idx = forcing.data2D.data_name.index(forcing.Variable.R_SOLAR)
    got = np.asarray(forcing.data2D.data[idx])[:, 0]
    # 2020 is a leap year: 30 and 31 December are days 365 and 366, then 1 and 2.
    assert got == pytest.approx([365, 366, 1, 2])


def test_spatialized_needs_exactly_one_time_specification(tmp_path, banded_units):
    path = _write_series(tmp_path / "p.csv", "date,1,2,3,4", ["2020-01-01,1,1,1,1"])
    forcing = hb.Forcing(banded_units)
    with pytest.raises(hb.ForcingError):
        forcing.load_spatialized_data_from_csv(path, variable="precipitation")
    with pytest.raises(hb.ForcingError):
        forcing.load_spatialized_data_from_csv(
            path,
            variable="precipitation",
            column_time="date",
            column_day_of_year="day_of_year",
        )


def test_spatialized_rejects_a_unit_without_a_column(tmp_path, banded_units):
    """A missing column is an error, not a silently dropped unit."""
    path = _write_series(tmp_path / "p.csv", "date,1,2,3", ["2020-01-01,1,1,1"])
    forcing = hb.Forcing(banded_units)
    with pytest.raises(hb.ForcingError, match="No column"):
        forcing.load_spatialized_data_from_csv(
            path, variable="precipitation", column_time="date"
        )


def test_spatialized_rejects_an_unknown_grouping_property(tmp_path, banded_units):
    path = _write_series(tmp_path / "p.csv", "date,10,20", ["2020-01-01,1,1"])
    forcing = hb.Forcing(banded_units)
    with pytest.raises(hb.ForcingError, match='no "zone" column'):
        forcing.load_spatialized_data_from_csv(
            path, variable="precipitation", column_time="date", columns_are="zone"
        )


def test_spatialized_climatology_needs_dates_first(tmp_path, banded_units):
    rad_rows = [f"{doy},1,1,1,1" for doy in range(1, 367)]
    path = _write_series(tmp_path / "rad.csv", "day_of_year,1,2,3,4", rad_rows)
    forcing = hb.Forcing(banded_units)
    with pytest.raises(hb.ForcingError, match="dated variable"):
        forcing.load_spatialized_data_from_csv(
            path, variable="solar_radiation", column_day_of_year="day_of_year"
        )


def _forcing_with_tmin_tmax(forcing: hb.Forcing, cross: bool):
    """Temperature from the station, plus Tmin/Tmax around it (crossed if asked)."""
    forcing.spatialize_from_station_data(
        variable="temperature",
        method="additive_elevation_gradient",
        ref_elevation=1250,
        gradient=-0.6,
    )
    forcing.apply_operations()
    t = forcing.data2D.data[forcing.data2D.data_name.index(forcing.Variable.T)]
    low, high = t - 4.0, t + 4.0
    if cross:
        # Every other day, the two are swapped (as independently lapsed series can be).
        low[::2], high[::2] = high[::2].copy(), low[::2].copy()
    forcing.data2D.data += [low, high]
    forcing.data2D.data_name += [forcing.Variable.T_MIN, forcing.Variable.T_MAX]
    return forcing


def test_apply_pet_hargreaves_with_crossed_tmin_tmax(
    forcing: hb.Forcing, hydro_units: hb.HydroUnits
):
    # Tmin above Tmax would give sqrt(tmax - tmin) = NaN: the two are swapped instead.
    if not hb.HAS_PYET:
        return
    use = ["t", "tmin", "tmax", "lat"]
    crossed = _forcing_with_tmin_tmax(forcing, cross=True)
    crossed._apply_pet_computation("Hargreaves", use, lat=47.3)
    pet_crossed = crossed.data2D.data[crossed.data2D.data_name.index("pet")]

    ordered = hb.Forcing(hydro_units)
    ordered.load_station_data_from_csv(
        CATCHMENT_DIR / "meteo.csv",
        column_time="date",
        time_format="%d/%m/%Y",
        content={"temperature": "temp(C)"},
    )
    ordered = _forcing_with_tmin_tmax(ordered, cross=False)
    ordered._apply_pet_computation("Hargreaves", use, lat=47.3)
    pet_ordered = ordered.data2D.data[ordered.data2D.data_name.index("pet")]

    assert not np.isnan(pet_crossed).any()
    np.testing.assert_allclose(pet_crossed, pet_ordered)


def test_apply_pet_nan_raises(forcing: hb.Forcing):
    # A NaN PET would disable the storage constraints in the model: it is refused.
    if not hb.HAS_PYET:
        return
    forcing = _forcing_with_tmin_tmax(forcing, cross=False)
    forcing.data2D.data[-1][3, 0] = np.nan
    with pytest.raises(hb.ForcingError, match="NaN"):
        forcing._apply_pet_computation(
            "Hargreaves", ["t", "tmin", "tmax", "lat"], lat=47.3
        )


def _three_unit_forcing() -> hb.Forcing:
    hydro_units = hb.HydroUnits(
        data=pd.DataFrame(
            {"area": [1.0, 1.0, 1.0], "elevation": [1000.0, 2000.0, 3000.0]}
        )
    )
    forcing = hb.Forcing(hydro_units)
    forcing.data1D.time = pd.Series(pd.date_range("2020-01-30", periods=4))
    forcing.data1D.data = [np.array([10.0, 10.0, 20.0, 20.0])]
    forcing.data1D.data_name = [forcing.Variable.P]
    return forcing


@pytest.mark.parametrize(
    "ref_elevation, expected",
    [
        # Station below the threshold (1500 m): units below use gradient 1 from the
        # station; units above get gradient 1 up to the threshold, then gradient 2.
        (1000.0, [1.0, 1.25 * 1.05, 1.25 * 1.15]),
        # Station above the threshold: gradient 2 from the station above it.
        (2500.0, [1.0 + 0.5 * -1.5, 1.0 + 0.1 * -0.5, 1.0 + 0.1 * 0.5]),
    ],
)
def test_spatialize_threshold_gradients(ref_elevation, expected):
    forcing = _three_unit_forcing()
    forcing._apply_spatialization_from_station_data(
        "precipitation",
        method="multiplicative_elevation_threshold_gradients",
        ref_elevation=ref_elevation,
        gradient=0.05,
        gradient_2=0.01,
        elevation_threshold=1500.0,
    )
    values = forcing.data2D.data[0]
    assert values.shape == (4, 3)
    np.testing.assert_allclose(values[0], 10.0 * np.array(expected))
    np.testing.assert_allclose(values[2], 20.0 * np.array(expected))


def test_spatialize_monthly_gradients_follow_the_month():
    forcing = _three_unit_forcing()
    gradients = [0.01 * (m + 1) for m in range(12)]  # January 0.01, February 0.02
    forcing._apply_spatialization_from_station_data(
        "precipitation",
        method="additive_elevation_gradient",
        ref_elevation=1000.0,
        gradient=gradients,
    )
    values = forcing.data2D.data[0]
    # 30-31 January, then 1-2 February.
    np.testing.assert_allclose(values[0], [10.0, 10.1, 10.2])
    np.testing.assert_allclose(values[2], [20.0, 20.2, 20.4])
    with pytest.raises(hb.ConfigurationError):
        forcing._apply_spatialization_from_station_data(
            "precipitation",
            method="additive_elevation_gradient",
            ref_elevation=1000.0,
            gradient=[0.1, 0.2],
        )


def test_fast_pyet_day_of_year_is_identical_and_restored():
    if not hb.HAS_PYET:
        return
    import pyet.combination
    import pyet.meteo_utils

    from hydrobricks.forcing import _day_of_year, _fast_pyet_day_of_year

    original = pyet.meteo_utils.day_of_year
    index = pd.date_range("1999-12-25", "2001-01-05")  # with a leap year
    expected = original(index)
    with _fast_pyet_day_of_year():
        with _fast_pyet_day_of_year():  # nested use keeps the patch
            assert pyet.combination.day_of_year is _day_of_year
        assert pyet.meteo_utils.day_of_year is _day_of_year
        assert pyet.meteo_utils.day_of_year(index).equals(expected)
    assert pyet.meteo_utils.day_of_year is original
    assert pyet.combination.day_of_year is original
