# pytest: filterwarnings = ignore:angle from rectified to skew grid parameter lost
# in conversion to CF:UserWarning
"""Units of the forcing: conversion of netCDF data and plausibility checks."""

import logging
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import hydrobricks as hb
from hydrobricks._exceptions import DataError, ForcingError
from hydrobricks._forcing_units import (
    check_plausible,
    resolve_unit,
    unit_from_column_name,
)
from hydrobricks._units import Unit, convert_unit, get_unit_enum

CATCHMENT_DIR = Path(
    os.path.dirname(os.path.realpath(__file__)),
    "..",
    "..",
    "tests",
    "files",
    "catchments",
    "ch_sitter_appenzell",
)

DAY = 86400.0
HOUR = 3600.0

needs_gridded_packages = pytest.mark.skipif(
    not (hb.HAS_RASTERIO and hb.HAS_NETCDF and hb.HAS_RIOXARRAY and hb.HAS_XARRAY),
    reason="Gridded forcing needs xarray, rioxarray, rasterio and netCDF4",
)


# --- Conversion table ---------------------------------------------------------


@pytest.mark.parametrize(
    "unit, variable, step, expected",
    [
        # Temperatures
        ("degC", "t", DAY, (1.0, 0.0)),
        ("degree_Celsius", "t_min", DAY, (1.0, 0.0)),
        ("°C", "t_max", DAY, (1.0, 0.0)),
        ("K", "t", DAY, (1.0, -273.15)),
        ("kelvin", "t_dew_point", DAY, (1.0, -273.15)),
        # Precipitation and PET, to mm per time step
        ("mm", "p", DAY, (1.0, 0.0)),
        ("millimeter", "p", DAY, (1.0, 0.0)),
        ("kg m-2", "pet", DAY, (1.0, 0.0)),
        ("m", "p", HOUR, (1000.0, 0.0)),  # ERA5 'tp'
        ("mm/d", "p", DAY, (1.0, 0.0)),
        ("mm day-1", "p", HOUR, (1.0 / 24.0, 0.0)),
        ("mm/h", "p", DAY, (24.0, 0.0)),
        ("kg m-2 s-1", "p", DAY, (86400.0, 0.0)),  # CORDEX 'pr'
        ("kg m**-2 s**-1", "p", HOUR, (3600.0, 0.0)),  # ERA5 mean rates
        ("m s-1", "pet", DAY, (86400000.0, 0.0)),
        # Others
        ("%", "rh", DAY, (1.0, 0.0)),
        ("1", "rh_max", DAY, (100.0, 0.0)),
        ("m s-1", "wind", DAY, (1.0, 0.0)),
        ("km/h", "wind", DAY, (1.0 / 3.6, 0.0)),
        ("Pa", "pressure", DAY, (1e-3, 0.0)),
        ("hPa", "pressure", DAY, (0.1, 0.0)),
        ("s", "sd", DAY, (1.0 / 3600.0, 0.0)),
        # No unit declared: used as it is
        (None, "t", DAY, (1.0, 0.0)),
        ("", "p", DAY, (1.0, 0.0)),
        # Radiation, to W m-2 (a mean over the step)
        ("W m-2", "r_solar", DAY, (1.0, 0.0)),
        ("MJ m-2 d-1", "r_solar", HOUR, (1e6 / 86400, 0.0)),
        ("J m-2", "r_solar", HOUR, (1.0 / 3600, 0.0)),  # ERA5 'ssrd'
        ("MJ m-2", "r_net", DAY, (1e6 / 86400, 0.0)),
    ],
)
def test_unit_conversion_factors(unit, variable, step, expected):
    conversion = resolve_unit(unit, variable, "test data")
    offset = conversion.apply(0.0, step)
    scale = conversion.apply(1.0, step) - offset
    assert scale == pytest.approx(expected[0])
    assert offset == pytest.approx(expected[1])


def test_unit_conversion_unknown_unit_from_file_warns(caplog):
    with caplog.at_level(logging.WARNING):
        conversion = resolve_unit("furlongs", "p", "test data")
    assert conversion.is_identity
    assert "not recognized" in caplog.text


def test_unit_conversion_unknown_declared_unit_raises():
    with pytest.raises(ForcingError, match="not recognized"):
        resolve_unit("furlongs", "p", "test data", declared=True)


def test_unit_conversion_wrong_kind_of_unit_raises():
    # A unit of another quantity (a temperature for precipitation) is not accepted.
    with pytest.raises(ForcingError, match="not recognized"):
        resolve_unit("K", "p", "test data", declared=True)


def test_unit_conversion_rate_needs_the_time_step():
    conversion = resolve_unit("kg m-2 s-1", "p", "test data")
    with pytest.raises(ForcingError, match="time step"):
        conversion.apply(1.0, None)


def test_unit_conversion_rate_for_a_non_water_variable_is_refused():
    # A rate is turned into an amount per step for precipitation and PET only.
    with pytest.raises(ForcingError, match="not recognized"):
        resolve_unit("mm/d", "t", "test data", declared=True)


# --- The generic units --------------------------------------------------------


@pytest.mark.parametrize(
    "spelling, expected",
    [
        ("kg m**-2 s**-1", Unit.MM_S),
        ("kg m-2 s-1", Unit.MM_S),
        ("degree_Celsius", Unit.C),
        ("DEGC", Unit.C),
        ("W m^-2", Unit.W_M2),
        ("square meter", Unit.M2),  # had a space, never matched before
        ("hPa", Unit.HPA),
        ("1", Unit.FRAC),
        ("(mm/day)", Unit.MM_D),
        ("-", Unit.NO_UNIT),
    ],
)
def test_get_unit_enum_spellings(spelling, expected):
    assert get_unit_enum(spelling) == expected


@pytest.mark.parametrize(
    "value, unit_from, unit_to, expected",
    [
        # The conversions that existed before, exact as before
        (1234.0, Unit.MM, Unit.M, 1234.0 / 1000),
        (1.234, Unit.M, Unit.MM, 1.234 * 1000),
        (1234.0, Unit.M, Unit.KM, 1234.0 / 1000),
        (3.3, Unit.KM2, Unit.M2, 3.3 * 1000000),
        (3.3e6, Unit.M2, Unit.KM2, 3.3e6 / 1000000),
        (2.5, Unit.DAY, Unit.H, 2.5 * 24),
        (7.0, Unit.S, Unit.DAY, 7.0 / 86400),
        (13.0, Unit.MM_D, Unit.MM_H, 13.0 / 24),
        # New ones
        (273.15, Unit.K, Unit.C, 0.0),
        (-5.0, Unit.C, Unit.K, 268.15),
        (100.0, Unit.W_M2, Unit.MJ_M2_D, 8.64),
        (850.0, Unit.HPA, Unit.KPA, 85.0),
        (36.0, Unit.KM_H, Unit.M_S, 10.0),
        (0.7, Unit.FRAC, Unit.PC, 70.0),
        (1.0, Unit.MM_S, Unit.MM_D, 86400.0),
    ],
)
def test_convert_unit(value, unit_from, unit_to, expected):
    assert convert_unit(value, unit_from, unit_to) == pytest.approx(expected, abs=1e-12)


def test_convert_unit_keeps_exact_divisions():
    # 0.3 / 1000 and 0.3 * 0.001 differ in the last bit: the division is kept.
    assert convert_unit(0.3, Unit.MM, Unit.M) == 0.3 / 1000


def test_convert_unit_across_dimensions_raises():
    with pytest.raises(DataError, match="not implemented"):
        convert_unit(1.0, Unit.MM, Unit.C)
    with pytest.raises(DataError, match="not implemented"):
        convert_unit(1.0, Unit.YEAR, Unit.DAY)


# --- Plausibility checks ------------------------------------------------------


def _seasonal(n_days: int, mean: float, amplitude: float) -> np.ndarray:
    t = np.arange(n_days)
    return mean + amplitude * np.sin(2 * np.pi * t / 365.25)


def test_plausible_values_pass():
    rng = np.random.default_rng(42)
    n = 3 * 365
    check_plausible("t", _seasonal(n, 5, 10), 1.0, "test")
    check_plausible("p", rng.gamma(0.5, 6, n), 1.0, "test")
    check_plausible("pet", np.clip(_seasonal(n, 2, 2), 0, None), 1.0, "test")
    check_plausible("rh", np.clip(_seasonal(n, 70, 20), 0, 100), 1.0, "test")
    check_plausible("wind", np.full(n, 3.0), 1.0, "test")
    check_plausible("pressure", np.full(n, 85.0), 1.0, "test")
    check_plausible("sd", np.clip(_seasonal(n, 5, 5), 0, None), 1.0, "test")
    check_plausible("r_solar", np.clip(_seasonal(n, 150, 120), 0, None), 1.0, "test")
    # The net radiation is negative in winter.
    check_plausible("r_net", _seasonal(n, 60, 90), 1.0, "test")


def test_plausible_radiation_in_another_unit_only_warns(caplog):
    # The melt models can take radiation in any unit, with a coefficient calibrated
    # for it, so implausible radiation is a warning, not an error.
    values = np.clip(_seasonal(2 * 365, 13, 10), 0, None)  # MJ m-2 d-1
    with caplog.at_level(logging.WARNING):
        check_plausible("r_solar", values, 1.0, "test")
    assert "MJ m-2 d-1" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        check_plausible("r_solar", np.full(365, 6000.0), 1.0, "test")  # Wh m-2 d-1
    assert "outside" in caplog.text


def test_potential_radiation_file_is_plausible():
    import xarray as xr

    path = CATCHMENT_DIR / ".." / "ch_rhone_gletsch" / "daily_potential_radiation.nc"
    with xr.open_dataset(path) as ds:
        values = ds["radiation"].values
    check_plausible("r_solar", values, 1.0, "potential radiation")


def test_plausible_temperature_in_kelvin_raises():
    with pytest.raises(ForcingError, match="in K"):
        check_plausible("t", _seasonal(400, 278, 10), 1.0, "test")


def test_plausible_temperature_with_fill_values_raises():
    values = _seasonal(400, 5, 10)
    values[100] = -9999
    with pytest.raises(ForcingError, match="missing-value"):
        check_plausible("t", values, 1.0, "test")


def test_plausible_precipitation_with_fill_values_raises():
    values = np.full(400, 2.0)
    values[50] = -9999
    with pytest.raises(ForcingError, match="missing-value"):
        check_plausible("p", values, 1.0, "test")


def test_plausible_precipitation_in_metres_raises():
    rng = np.random.default_rng(1)
    values = rng.gamma(0.5, 6, 2 * 365) / 1000  # metres
    with pytest.raises(ForcingError, match="in m"):
        check_plausible("p", values, 1.0, "test")


def test_plausible_precipitation_short_dry_period_passes():
    # A short series may be dry: the check on small totals needs a year of data.
    check_plausible("p", np.full(60, 0.01), 1.0, "test")


def test_plausible_humidity_as_fraction_raises():
    with pytest.raises(ForcingError, match="fraction"):
        check_plausible("rh", np.clip(_seasonal(400, 0.7, 0.2), 0, 1), 1.0, "test")


def test_plausible_pressure_in_hpa_raises():
    with pytest.raises(ForcingError, match="hPa"):
        check_plausible("pressure", np.full(100, 850.0), 1.0, "test")


def test_plausible_ignores_nan():
    values = _seasonal(400, 5, 10)
    values[::7] = np.nan
    check_plausible("t", values, 1.0, "test")


# --- Station data -------------------------------------------------------------


def _hydro_units() -> hb.HydroUnits:
    hydro_units = hb.HydroUnits()
    hydro_units.load_from_csv(
        CATCHMENT_DIR / "hydro_units_elevation.csv",
        column_elevation="elevation",
        column_area="area",
    )
    return hydro_units


def test_station_data_in_kelvin_raises(tmp_path):
    meteo = pd.read_csv(CATCHMENT_DIR / "meteo.csv")
    meteo["temp(C)"] = meteo["temp(C)"] + 273.15
    meteo.to_csv(tmp_path / "meteo.csv", index=False)

    forcing = hb.Forcing(_hydro_units())
    with pytest.raises(ForcingError, match="in K"):
        forcing.load_station_data_from_csv(
            tmp_path / "meteo.csv",
            column_time="date",
            time_format="%d/%m/%Y",
            content={"temperature": "temp(C)"},
        )


@pytest.mark.parametrize(
    "name, expected",
    [
        ("precip(mm/day)", "mm/day"),
        ("temp(C)", "C"),
        ("T [°C]", "°C"),
        ("rs (W m-2)", "W m-2"),
        ("temperature", None),
        ("pet_sim", None),
    ],
)
def test_unit_from_column_name(name, expected):
    assert unit_from_column_name(name) == expected


def _station_forcing(path: Path, content: dict, **kwargs) -> hb.Forcing:
    forcing = hb.Forcing(_hydro_units())
    forcing.load_station_data_from_csv(
        path, column_time="date", time_format="%d/%m/%Y", content=content, **kwargs
    )
    return forcing


def _station_values(forcing: hb.Forcing, variable: str) -> np.ndarray:
    name = forcing.get_variable_enum(variable)
    return np.asarray(forcing.data1D.data[forcing.data1D.data_name.index(name)])


def test_station_units_from_column_names(tmp_path):
    meteo = pd.read_csv(CATCHMENT_DIR / "meteo.csv")
    reference = _station_forcing(
        CATCHMENT_DIR / "meteo.csv",
        {"precipitation": "precip(mm/day)", "temperature": "temp(C)"},
    )
    variant = pd.DataFrame(
        {
            "date": meteo["date"],
            "precip(mm/h)": meteo["precip(mm/day)"] / 24,  # a daily file
            "temp(K)": meteo["temp(C)"] + 273.15,
        }
    )
    variant.to_csv(tmp_path / "meteo.csv", index=False)
    converted = _station_forcing(
        tmp_path / "meteo.csv",
        {"precipitation": "precip(mm/h)", "temperature": "temp(K)"},
    )
    for variable in ("precipitation", "temperature"):
        np.testing.assert_allclose(
            _station_values(converted, variable),
            _station_values(reference, variable),
            atol=1e-9,
        )


def test_station_units_argument_overrides_the_column_name(tmp_path):
    meteo = pd.read_csv(CATCHMENT_DIR / "meteo.csv")
    pd.DataFrame({"date": meteo["date"], "temp": meteo["temp(C)"] + 273.15}).to_csv(
        tmp_path / "meteo.csv", index=False
    )
    forcing = _station_forcing(
        tmp_path / "meteo.csv", {"temperature": "temp"}, units={"temp": "K"}
    )
    np.testing.assert_allclose(
        _station_values(forcing, "temperature"), meteo["temp(C)"], atol=1e-9
    )


def test_station_units_for_an_unknown_variable_raise():
    with pytest.raises(ForcingError, match="not in 'content'"):
        _station_forcing(
            CATCHMENT_DIR / "meteo.csv",
            {"temperature": "temp(C)"},
            units={"precipitation": "mm"},
        )


def test_station_column_name_without_a_unit_warns(tmp_path, caplog):
    meteo = pd.read_csv(CATCHMENT_DIR / "meteo.csv")
    pd.DataFrame({"date": meteo["date"], "temp (Sion)": meteo["temp(C)"]}).to_csv(
        tmp_path / "meteo.csv", index=False
    )
    with caplog.at_level(logging.WARNING):
        forcing = _station_forcing(tmp_path / "meteo.csv", {"t": "temp (Sion)"})
    assert "not recognized" in caplog.text
    np.testing.assert_allclose(
        _station_values(forcing, "temperature"), meteo["temp(C)"]
    )


def test_spatialized_data_unit(tmp_path):
    hydro_units = _hydro_units()
    ids = hydro_units.hydro_units["id"].to_numpy().flatten()
    dates = pd.date_range("2000-01-01", periods=400, freq="D")
    celsius = np.outer(_seasonal(400, 5, 10), np.ones(len(ids)))
    table = pd.DataFrame(celsius + 273.15, columns=[str(int(i)) for i in ids])
    table.insert(0, "date", dates.strftime("%Y-%m-%d"))
    table.to_csv(tmp_path / "t.csv", index=False)

    forcing = hb.Forcing(hydro_units)
    forcing.load_spatialized_data_from_csv(
        tmp_path / "t.csv", variable="temperature", column_time="date", unit="K"
    )
    np.testing.assert_allclose(forcing.data2D.data[0], celsius, atol=1e-9)


def test_pet_reads_radiation_in_mj():
    """The radiation is kept in W m-2 and handed to pyet in MJ m-2 d-1."""
    forcing = hb.Forcing(_hydro_units())
    n = len(forcing.hydro_units)
    forcing.data2D.time = pd.date_range("2000-06-01", periods=3, freq="D")
    forcing.data2D.data_name = [hb.Forcing.Variable.R_SOLAR]
    forcing.data2D.data = [np.full((3, n), 250.0)]  # W m-2
    args = forcing._set_pyet_variables_data({}, ["r_solar"], 0)
    np.testing.assert_allclose(args["rs"].to_numpy(), 250.0 * 0.0864)


def test_station_data_unchanged_file_passes():
    forcing = hb.Forcing(_hydro_units())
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


# --- Gridded data -------------------------------------------------------------


def _regrid(path: Path, variable: str = "precipitation", **kwargs) -> np.ndarray:
    forcing = hb.Forcing(_hydro_units())
    forcing.spatialize_from_gridded_data(
        variable=variable,
        path=path,
        data_crs=2056,
        var_name="RhiresD",
        dim_x="E",
        dim_y="N",
        raster_hydro_units=CATCHMENT_DIR / "unit_ids.tif",
        apply_data_gradient=False,
        **kwargs,
    )
    forcing.apply_operations()
    return forcing.data2D.data[0]


def _write_variant(tmp_path: Path, name: str, transform, units: str | None) -> Path:
    """A copy of the gridded precipitation with transformed values and units."""
    import xarray as xr

    with xr.open_dataset(CATCHMENT_DIR / "gridded_precip.nc") as ds:
        ds = ds.load()
    with xr.set_options(keep_attrs=True):
        ds["RhiresD"] = transform(ds["RhiresD"])
    if units is None:
        ds["RhiresD"].attrs.pop("units", None)
    else:
        ds["RhiresD"].attrs["units"] = units
    path = tmp_path / f"{name}.nc"
    ds.to_netcdf(path)
    return path


@needs_gridded_packages
def test_gridded_precipitation_in_metres_is_converted(tmp_path):
    reference = _regrid(CATCHMENT_DIR / "gridded_precip.nc")
    path = _write_variant(tmp_path, "precip_m", lambda v: v / 1000, "m")
    np.testing.assert_allclose(_regrid(path), reference, rtol=1e-5)


@needs_gridded_packages
def test_gridded_precipitation_flux_is_converted(tmp_path):
    reference = _regrid(CATCHMENT_DIR / "gridded_precip.nc")
    path = _write_variant(tmp_path, "precip_flux", lambda v: v / DAY, "kg m-2 s-1")
    np.testing.assert_allclose(_regrid(path), reference, rtol=1e-5)


@needs_gridded_packages
def test_gridded_temperature_in_kelvin_is_converted(tmp_path):
    # The precipitation grid stands in for a temperature field: the conversion must
    # give the same field as the same data in °C, missing cells included.
    celsius = _write_variant(tmp_path, "t_celsius", lambda v: v - 10, "degC")
    kelvin = _write_variant(tmp_path, "t_kelvin", lambda v: v - 10 + 273.15, "K")
    reference = _regrid(celsius, variable="temperature")
    np.testing.assert_allclose(
        _regrid(kelvin, variable="temperature"), reference, atol=1e-4
    )


@needs_gridded_packages
def test_gridded_unit_argument_overrides_the_file(tmp_path):
    reference = _regrid(CATCHMENT_DIR / "gridded_precip.nc")
    # The file has no unit: the user declares it.
    path = _write_variant(tmp_path, "precip_no_unit", lambda v: v / 1000, None)
    np.testing.assert_allclose(_regrid(path, unit="m"), reference, rtol=1e-5)


@needs_gridded_packages
def test_gridded_kelvin_without_units_raises(tmp_path):
    path = _write_variant(tmp_path, "t_no_unit", lambda v: v - 10 + 273.15, None)
    with pytest.raises(ForcingError, match="in K"):
        _regrid(path, variable="temperature")


@needs_gridded_packages
def test_gridded_conversion_is_part_of_the_cache_key(tmp_path):
    """A converted result is not served from a cache entry of the raw data."""
    cache = tmp_path / "cache"
    path = _write_variant(tmp_path, "t_kelvin", lambda v: v - 10 + 273.15, "K")

    def regrid(unit=None):
        forcing = hb.Forcing(_hydro_units(), cache_dir=cache)
        forcing.spatialize_from_gridded_data(
            variable="temperature",
            path=path,
            data_crs=2056,
            var_name="RhiresD",
            dim_x="E",
            dim_y="N",
            raster_hydro_units=CATCHMENT_DIR / "unit_ids.tif",
            apply_data_gradient=False,
            unit=unit,
        )
        forcing.apply_operations()
        return forcing.data2D.data[0]

    first = regrid()
    second = regrid()  # from the cache
    np.testing.assert_allclose(second, first)
    assert np.nanmean(first) < 100  # converted to °C
