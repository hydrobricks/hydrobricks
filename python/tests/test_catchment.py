import logging
import math
import os.path
import shutil
import tempfile
import uuid
from pathlib import Path

import numpy as np
import pytest

import hydrobricks as hb
from hydrobricks._exceptions import ConfigurationError
from hydrobricks.preprocessing.catchment_discretization import (
    CatchmentDiscretization,
)

logger = logging.getLogger(__name__)

FILES_DIR = Path(
    os.path.dirname(os.path.realpath(__file__)),
    "..",
    "..",
    "tests",
    "files",
    "catchments",
)
SITTER_OUTLINE = FILES_DIR / "ch_sitter_appenzell" / "outline.shp"
SITTER_DEM = FILES_DIR / "ch_sitter_appenzell" / "dem.tif"
RHONE_OUTLINE = FILES_DIR / "ch_rhone_gletsch" / "outline.shp"
RHONE_DEM = FILES_DIR / "ch_rhone_gletsch" / "dem.tif"
RHONE_UIDS = FILES_DIR / "ch_rhone_gletsch" / "unit_ids_radiation.tif"
RHONE_HUS = FILES_DIR / "ch_rhone_gletsch" / "hydro_units_elevation_radiation.csv"


def has_required_packages() -> bool:
    return hb.HAS_RASTERIO and hb.HAS_GEOPANDAS and hb.HAS_SHAPELY


def test_shapefile_parsing():
    if not has_required_packages():
        return
    hb.Catchment(SITTER_OUTLINE)


def test_dem_extraction():
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    assert catchment.extract_dem(SITTER_DEM)


def test_dem_is_cropped_around_the_catchment():
    """Only the outline plus a margin is read, on a round coordinate grid."""
    if not has_required_packages():
        return
    catchment = hb.Catchment(RHONE_OUTLINE)
    catchment.extract_dem(RHONE_DEM, margin=1000, snap=1000)

    outline = catchment.outline[0].bounds
    bounds = catchment.dem.bounds
    # The window covers the outline with at least the margin (unless the raster
    # itself stops earlier), and its bounds are multiples of the snapping step.
    assert bounds.left <= outline[0] - 1000 or bounds.left == 2669000
    assert bounds.right >= outline[2] + 1000
    assert bounds.right % 1000 == 0
    assert catchment.dem_path == RHONE_DEM
    assert catchment.dem.shape == catchment.dem_data.shape


def test_dem_cropping_can_be_disabled():
    """Without cropping, the whole raster is read (the historical behaviour)."""
    if not has_required_packages():
        return
    cropped = hb.Catchment(RHONE_OUTLINE)
    cropped.extract_dem(RHONE_DEM, margin=0, snap=0)
    whole = hb.Catchment(RHONE_OUTLINE)
    whole.extract_dem(RHONE_DEM, crop=False)

    assert cropped.dem.shape[0] < whole.dem.shape[0]
    assert cropped.dem.shape[1] < whole.dem.shape[1]
    # The catchment itself is untouched: same area, same mean elevation.
    assert math.isclose(
        np.nansum(cropped.dem_data), np.nansum(whole.dem_data), rel_tol=1e-9
    )


def test_elevation_bands_are_the_same_on_a_cropped_dem():
    """Cropping the DEM does not change the delineated hydro units."""
    if not has_required_packages():
        return
    cropped = hb.Catchment(RHONE_OUTLINE)
    cropped.extract_dem(RHONE_DEM, margin=0, snap=0)
    cropped.create_elevation_bands(method="equal_intervals", distance=100)

    whole = hb.Catchment(RHONE_OUTLINE)
    whole.extract_dem(RHONE_DEM, crop=False)
    whole.create_elevation_bands(method="equal_intervals", distance=100)

    for column in ("area", "elevation", "slope"):
        assert np.allclose(
            cropped.hydro_units.hydro_units[column].to_numpy(),
            whole.hydro_units.hydro_units[column].to_numpy(),
        )


def test_hydro_units_always_carry_the_slope():
    """The slope of every unit is available even when it is not a criterion."""
    if not has_required_packages():
        return
    catchment = hb.Catchment(RHONE_OUTLINE)
    catchment.extract_dem(RHONE_DEM)
    catchment.create_elevation_bands(method="equal_intervals", distance=100)

    slopes = catchment.hydro_units.hydro_units["slope"].to_numpy().squeeze()
    assert len(slopes) == catchment.hydro_units.get_hydro_unit_count()
    assert np.all((slopes >= 0) & (slopes <= 90))


def test_elevation_bands_equal_intervalss():
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.create_elevation_bands(method="equal_intervals", distance=50)
    area_sum = catchment.hydro_units.hydro_units["area"].sum()
    assert 74430000 < area_sum < 74450000


def test_elevation_bands_quantiles():
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.create_elevation_bands(method="quantiles", number=25)
    area_sum = catchment.hydro_units.hydro_units["area"].sum()
    assert 74430000 < area_sum < 74450000


def test_elevation_bands_quantiles_gives_the_number_of_bands():
    """'number' equal-area bands, of about the same area each."""
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.create_elevation_bands(method="quantiles", number=5)
    areas = catchment.hydro_units.hydro_units["area"].to_numpy().ravel()
    assert len(areas) == 5
    assert areas.max() / areas.min() < 1.05


def test_get_mean_elevation():
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    mean_elevation = catchment.get_mean_elevation()
    assert 1200 < mean_elevation < 1300


def test_save_unit_ids_raster():
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.create_elevation_bands(method="equal_intervals", distance=50)
    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment.save_unit_ids_raster(Path(tmp_dir))
        assert (Path(tmp_dir) / "unit_ids.tif").exists()


def test_load_units_from_raster():
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.create_elevation_bands(method="equal_intervals", distance=50)
    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment.save_unit_ids_raster(Path(tmp_dir))

        catchment2 = hb.Catchment(SITTER_OUTLINE)
        catchment2.extract_dem(SITTER_DEM)
        catchment2.load_unit_ids_from_raster(Path(tmp_dir))
        assert np.allclose(catchment2.map_unit_ids, catchment.map_unit_ids)


def test_load_units_from_raster_prepare_attributes():
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.create_elevation_bands(method="equal_intervals", distance=50)
    df1 = catchment.hydro_units.hydro_units

    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment.save_unit_ids_raster(Path(tmp_dir))

        catchment2 = hb.Catchment(SITTER_OUTLINE)
        catchment2.extract_dem(SITTER_DEM)
        catchment2.load_unit_ids_from_raster(Path(tmp_dir))
        df2 = catchment2.get_hydro_units_attributes().hydro_units

        assert np.allclose(df1["area"], df2["area"])
        assert np.allclose(df1["elevation_mean"], df2["elevation_mean"])
        assert np.allclose(df1["slope"], df2["slope"])
        assert np.allclose(df1["aspect"], df2["aspect"])


def test_discretize_by_elevation_and_aspect():
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.discretize_by(
        criteria=["elevation", "aspect"],
        elevation_method="equal_intervals",
        elevation_distance=100,
    )
    # 4 combinations are empty; 'FLAT' gathers the cells with no aspect and
    # those flatter than the default threshold (3.2 % of the area here).
    assert len(catchment.hydro_units.hydro_units) == 87


def test_discretize_by_aspect_conserves_the_area():
    """The aspect classes must cover the catchment: the cells with no aspect (flat
    terrain, marked -1 by the aspect computation) used to match no class and were
    silently dropped, so the hydro units covered less than the catchment."""
    if not has_required_packages():
        return
    areas = {}
    for criteria in (["elevation"], ["elevation", "aspect"]):
        catchment = hb.Catchment(SITTER_OUTLINE)
        catchment.extract_dem(SITTER_DEM)
        catchment.discretize_by(
            criteria=criteria,
            elevation_method="equal_intervals",
            elevation_distance=100,
        )
        units = catchment.hydro_units.hydro_units
        areas[criteria[-1]] = float(np.sum(units["area"].values))

    assert areas["aspect"] == pytest.approx(areas["elevation"])


def test_discretize_by_aspect_eight_classes():
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.discretize_by(
        criteria=["elevation", "aspect"],
        elevation_method="equal_intervals",
        elevation_distance=100,
        aspect_classes=8,
    )
    units = catchment.hydro_units.hydro_units
    classes = set(units["aspect_class"].values.ravel())
    assert {"N", "NE", "E", "SE", "S", "SW", "W", "NW"} <= classes

    # Each unit's cells must fall in the 45° sector centred on its direction.
    centres = {
        "N": 0,
        "NE": 45,
        "E": 90,
        "SE": 135,
        "S": 180,
        "SW": 225,
        "W": 270,
        "NW": 315,
    }
    aspect = catchment.topography.aspect
    for _, row in units.iterrows():
        aspect_class = row["aspect_class"]
        if aspect_class == "FLAT":
            continue
        aspects = aspect[catchment.map_unit_ids == int(row["id"])]
        # Angular distance to the sector centre, wrapped to [-180, 180].
        offset = (aspects - centres[aspect_class] + 180) % 360 - 180
        assert np.all(np.abs(offset) <= 22.5)


def test_discretize_by_aspect_flat_slope_threshold():
    """Below the threshold a cell goes to 'FLAT' rather than to a direction, so the
    flat class grows and the directional ones shrink, without losing any area."""
    if not has_required_packages():
        return
    areas = {}
    for threshold in (0.0, 2.0):
        catchment = hb.Catchment(SITTER_OUTLINE)
        catchment.extract_dem(SITTER_DEM)
        catchment.discretize_by(
            criteria=["elevation", "aspect"],
            elevation_method="equal_intervals",
            elevation_distance=100,
            flat_slope_threshold=threshold,
        )
        units = catchment.hydro_units.hydro_units
        flat = units["aspect_class"].values.ravel() == "FLAT"
        areas[threshold] = (
            float(np.sum(units["area"].values[flat])),
            float(np.sum(units["area"].values)),
        )

    assert areas[2.0][0] > areas[0.0][0]
    assert areas[2.0][1] == pytest.approx(areas[0.0][1])


def test_discretize_by_aspect_rejects_other_class_counts():
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    with pytest.raises(hb.ConfigurationError):
        catchment.discretize_by(
            criteria=["elevation", "aspect"],
            elevation_method="equal_intervals",
            elevation_distance=100,
            aspect_classes=6,
        )


@pytest.mark.parametrize("criterion", ["elevation", "slope", "radiation"])
def test_discretize_by_quantiles_conserves_the_area(criterion):
    """The cells at the maximum belong to the last band: the upper edge of the
    bands is exclusive, so they used to be left out of the hydro units."""
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    if criterion == "radiation":
        # Any field with a value in every cell will do.
        catchment.solar_radiation.mean_annual_radiation = catchment.dem_data / 10
    catchment.discretize_by(
        criteria=[criterion],
        **{f"{criterion}_method": "quantiles", f"{criterion}_number": 4},
    )

    inside = ~np.isnan(catchment.dem_data)
    assert len(catchment.hydro_units.hydro_units) == 4
    assert np.all(catchment.map_unit_ids[inside] > 0)


def test_discretize_by_warns_about_cells_outside_the_limits(caplog):
    """Cells beyond fixed limits belong to no hydro unit: it must not be silent."""
    if not has_required_packages():
        return
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    with caplog.at_level(logging.WARNING):
        catchment.discretize_by(["elevation"], elevation_distance=100)
    assert "belong to no hydro unit" not in caplog.text

    with caplog.at_level(logging.WARNING):
        catchment = hb.Catchment(SITTER_OUTLINE)
        catchment.extract_dem(SITTER_DEM)
        catchment.discretize_by(
            ["elevation"], elevation_distance=100, max_elevation=1500
        )
    n_outside = np.count_nonzero(catchment.dem_data >= 1500)
    assert n_outside > 0
    assert f"{n_outside} cells" in caplog.text
    assert "belong to no hydro unit" in caplog.text
    assert "'max_elevation'" in caplog.text


def test_solar_declination_jan():
    res = math.radians(-22.019)  # From https://www.suncalc.org/
    assert hb.Catchment.get_solar_declination_rad(10) == pytest.approx(res, abs=0.001)


def test_solar_declination_aug():
    doy = 218  # August 6th
    res = math.radians(16.523)  # From https://www.suncalc.org/
    assert hb.Catchment.get_solar_declination_rad(doy) == pytest.approx(res, abs=0.001)


def test_solar_zenith_jan():
    lat_rad = math.radians(47)
    solar_declination = hb.Catchment.get_solar_declination_rad(10)
    # Solar noon for location and date: 12:35:06 (https://gml.noaa.gov/grad/solcalc/)
    noon_dt = 35 / 60 + 6 / 3600
    hour_dt = -2  # 10h local time
    hour_angle = math.radians(15 * (hour_dt - noon_dt))
    zenith = hb.Catchment.get_solar_zenith(hour_angle, lat_rad, solar_declination)
    res = 90 - 12.69  # From https://www.suncalc.org/
    assert zenith == pytest.approx(res, abs=0.05)


def test_solar_zenith_aug():
    lat_rad = math.radians(47.31759)
    solar_declination = hb.Catchment.get_solar_declination_rad(218)
    # Solar noon for location and date: 13:28:22 (https://gml.noaa.gov/grad/solcalc/)
    noon_dt = 1 + 28 / 60 + 22 / 3600
    hour_dt = 7  # 19h local time
    hour_angle = math.radians(15 * (hour_dt - noon_dt))
    zenith = hb.Catchment.get_solar_zenith(hour_angle, lat_rad, solar_declination)
    res = 90 - 16.86  # From https://www.suncalc.org/
    assert zenith == pytest.approx(res, abs=0.08)


def test_solar_azimuth_jan():
    lat_rad = math.radians(47)
    solar_declin = hb.Catchment.get_solar_declination_rad(10)
    # Solar noon for location and date: 12:35:06 (https://gml.noaa.gov/grad/solcalc/)
    noon_dt = 35 / 60 + 6 / 3600
    hour_dt = -2  # 10h local time
    hour_angle = math.radians(15 * (hour_dt - noon_dt))
    azimuth = hb.Catchment.get_solar_azimuth_to_north(hour_angle, lat_rad, solar_declin)
    res = 143.45  # From https://www.suncalc.org/
    assert azimuth == pytest.approx(res, abs=0.04)


def test_solar_azimuth_aug():
    lat_rad = math.radians(47.31759)
    solar_declin = hb.Catchment.get_solar_declination_rad(218)
    # Solar noon for location and date: 13:28:22 (https://gml.noaa.gov/grad/solcalc/)
    noon_dt = 1 + 28 / 60 + 22 / 3600
    hour_dt = 7  # 19h local time
    hour_angle = math.radians(15 * (hour_dt - noon_dt))
    azimuth = hb.Catchment.get_solar_azimuth_to_north(hour_angle, lat_rad, solar_declin)
    res = 276.36  # From https://www.suncalc.org/
    assert azimuth == pytest.approx(res, abs=0.06)


def test_radiation_calculation():
    dem_path = FILES_DIR / ".." / "others" / "dem_small_tile.tif"
    ref_radiation_path = FILES_DIR / ".." / "others" / "radiation_annual_mean.tif"

    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment = hb.Catchment()
        catchment.extract_dem(dem_path)

        catchment.calculate_daily_potential_radiation(
            str(Path(tmp_dir)), with_cast_shadows=False
        )

        assert (Path(tmp_dir) / "annual_potential_radiation.tif").exists()
        assert (Path(tmp_dir) / "daily_potential_radiation.nc").exists()

        ref_radiation = hb.rasterio.open(ref_radiation_path).read(1)
        calc_radiation = hb.rasterio.open(
            Path(tmp_dir) / "annual_potential_radiation.tif"
        ).read(1)

        # Shift the calculated radiation to match the reference (likely due to the
        # slope and aspect calculations)
        calc_radiation = np.roll(calc_radiation, 1, axis=0)
        calc_radiation = np.roll(calc_radiation, -1, axis=1)

        # Crop 2 pixels around the edges for both arrays
        ref_radiation = ref_radiation[2:-2, 2:-2]
        calc_radiation = calc_radiation[2:-2, 2:-2]

        diff = ref_radiation - calc_radiation
        average_diff = np.mean(diff)

        assert abs(average_diff) < 4


def test_radiation_calculation_with_cast_shadows():
    dem_path = FILES_DIR / ".." / "others" / "dem_small_tile.tif"
    ref_radiation_path = FILES_DIR / ".." / "others" / "radiation_annual_mean.tif"

    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment = hb.Catchment()
        catchment.extract_dem(dem_path)

        catchment.calculate_daily_potential_radiation(
            str(Path(tmp_dir)), with_cast_shadows=True
        )

        assert (Path(tmp_dir) / "annual_potential_radiation.tif").exists()
        assert (Path(tmp_dir) / "daily_potential_radiation.nc").exists()

        ref_radiation = hb.rasterio.open(ref_radiation_path).read(1)
        calc_radiation = hb.rasterio.open(
            Path(tmp_dir) / "annual_potential_radiation.tif"
        ).read(1)

        # Shift the calculated radiation to match the reference (likely due to the
        # slope and aspect calculations)
        calc_radiation = np.roll(calc_radiation, 1, axis=0)
        calc_radiation = np.roll(calc_radiation, -1, axis=1)

        # Crop 2 pixels around the edges for both arrays
        ref_radiation = ref_radiation[2:-2, 2:-2]
        calc_radiation = calc_radiation[2:-2, 2:-2]

        diff = ref_radiation - calc_radiation
        average_diff = np.mean(diff)

        # The reference raster predates the correction of the Earth-Sun distance
        # ratio (true anomaly) in _calculate_radiation_hock_equation, which shifts
        # the annual mean by ~0.19 W/m². Tolerance relaxed accordingly.
        assert abs(average_diff) < 0.25  # Different from the previous test


def test_radiation_calculation_resolution():
    dem_path = FILES_DIR / ".." / "others" / "dem_small_tile.tif"

    working_dir = Path(tempfile.gettempdir()) / f"tmp_{uuid.uuid4().hex}"
    working_dir.mkdir(parents=True, exist_ok=True)

    catchment = hb.Catchment()
    catchment.extract_dem(dem_path)

    catchment.calculate_daily_potential_radiation(
        str(working_dir), resolution=100, with_cast_shadows=False
    )

    assert (working_dir / "annual_potential_radiation.tif").exists()
    assert (working_dir / "daily_potential_radiation.nc").exists()

    try:
        shutil.rmtree(working_dir)
    except Exception:
        logger.debug("Failed to clean up temporary directory %s", working_dir)


def test_radiation_cache_roundtrip(tmp_path, monkeypatch):
    dem_path = FILES_DIR / ".." / "others" / "dem_small_tile.tif"
    cache_dir = tmp_path / "cache"
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    out1.mkdir()
    out2.mkdir()

    catchment = hb.Catchment()
    catchment.extract_dem(dem_path)
    catchment.calculate_daily_potential_radiation(
        str(out1), resolution=100, with_cast_shadows=False, cache_dir=cache_dir
    )
    assert len(list(cache_dir.glob("potential_radiation_*"))) == 1

    # The second run must be served from the cache without any computation.
    catchment2 = hb.Catchment()
    catchment2.extract_dem(dem_path)

    def _fail(*args, **kwargs):
        raise AssertionError("cache miss: the radiation was recomputed")

    monkeypatch.setattr(
        catchment2.topography, "resample_dem_and_calculate_slope_aspect", _fail
    )
    catchment2.calculate_daily_potential_radiation(
        str(out2), resolution=100, with_cast_shadows=False, cache_dir=cache_dir
    )

    assert (out2 / "annual_potential_radiation.tif").exists()
    assert (out2 / "daily_potential_radiation.nc").exists()
    assert catchment2.solar_radiation.mean_annual_radiation is not None

    # The call below rewrites out1/annual_potential_radiation.tif. Closing explicitly
    # rather than relying on the temporary being refcounted away keeps that safe on
    # Windows, where replacing a file with an open handle fails.
    with hb.rasterio.open(out1 / "annual_potential_radiation.tif") as src:
        rad1 = src.read(1)
    with hb.rasterio.open(out2 / "annual_potential_radiation.tif") as src:
        rad2 = src.read(1)
    assert np.allclose(rad1, rad2, equal_nan=True)

    # A different option is a different key.
    catchment.calculate_daily_potential_radiation(
        str(out1), resolution=100, with_cast_shadows=True, cache_dir=cache_dir
    )
    assert len(list(cache_dir.glob("potential_radiation_*"))) == 2


@pytest.mark.filterwarnings("ignore:`in1d` is deprecated:DeprecationWarning")
def test_single_connectivity_on_elevation_bands():
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.discretize_by(["elevation"], elevation_distance=100)

    df = catchment.calculate_connectivity(mode="single", force_connectivity=False)

    assert list(df.columns) == ["id", "connectivity"]
    assert df.loc[df["id"] == 1, "connectivity"][0] == {}

    for i in range(2, 19):
        keys = df.loc[df["id"] == i, "connectivity"].values[0].keys()
        key = list(keys)[0]
        assert key == i - 1


@pytest.mark.filterwarnings("ignore:`in1d` is deprecated:DeprecationWarning")
def test_connectivity_on_discontinuous_hydro_units():
    catchment = hb.Catchment(RHONE_OUTLINE)
    catchment.extract_dem(RHONE_DEM)
    catchment.load_hydro_units_from_csv(RHONE_HUS)
    catchment.load_unit_ids_from_raster(RHONE_UIDS)

    df = catchment.calculate_connectivity(mode="multiple", force_connectivity=True)

    assert df.empty is False


@pytest.mark.filterwarnings("ignore:`in1d` is deprecated:DeprecationWarning")
@pytest.mark.parametrize("site", ["sitter", "rhone"])
def test_within_unit_flow_accumulation_matches_per_unit_pysheds_runs(site):
    from hydrobricks._optional import pyshedsGrid
    from hydrobricks.preprocessing.catchment_connectivity import (
        _within_unit_flow_accumulation,
    )

    if site == "sitter":
        catchment = _discretize_sitter()
    else:
        catchment = hb.Catchment(RHONE_OUTLINE)
        catchment.extract_dem(RHONE_DEM)
        catchment.load_hydro_units_from_csv(RHONE_HUS)
        catchment.load_unit_ids_from_raster(RHONE_UIDS)

    grid = pyshedsGrid.from_raster(catchment.dem.files[0])
    dem = grid.read_raster(catchment.dem.files[0])
    dem = grid.resolve_flats(grid.fill_depressions(grid.fill_pits(dem)))
    flow_dir = grid.flowdir(dem, routing="d8", nodata_out=np.int64(0))
    unit_ids = catchment.hydro_units.get("id")

    # The former implementation: one masked pysheds accumulation per unit.
    expected = np.zeros(catchment.map_unit_ids.shape)
    for unit_id in unit_ids:
        acc = grid.accumulation(
            flow_dir,
            mask=catchment.map_unit_ids == unit_id,
            routing="d8",
            nodata_out=np.float64(0),
        )
        expected = np.maximum(expected, acc.view(np.ndarray))

    result = _within_unit_flow_accumulation(
        np.asarray(flow_dir.view(np.ndarray), dtype=np.int64),
        catchment.map_unit_ids,
        np.asarray(unit_ids),
    )

    np.testing.assert_array_equal(result, expected)


def test_units_mean_lat_lon_match_the_per_unit_values():
    catchment = _discretize_sitter()
    unit_ids = catchment.hydro_units.get("id").tolist()

    lat, lon = catchment._extract_units_mean_lat_lon(unit_ids)

    expected = [
        catchment.extract_unit_mean_lat_lon(catchment.map_unit_ids == unit_id)
        for unit_id in unit_ids
    ]
    np.testing.assert_array_equal(lat, [value[0] for value in expected])
    np.testing.assert_array_equal(lon, [value[1] for value in expected])


def test_unit_attributes_match_the_values_of_a_mask_per_unit():
    catchment = _discretize_sitter()
    for name in ("elevation", "elevation_min", "elevation_max"):
        catchment.hydro_units.remove_property(name)
    catchment.get_hydro_units_attributes()

    topography = catchment.topography
    cell_area = catchment.dem.res[0] * catchment.dem.res[1]
    extractors = {
        "area": lambda mask: round(np.count_nonzero(mask) * cell_area, 2),
        "elevation": topography.extract_unit_mean_elevation,
        "elevation_min": topography.extract_unit_min_elevation,
        "elevation_max": topography.extract_unit_max_elevation,
        "elevation_mean": topography.extract_unit_mean_elevation,
        "slope": topography.extract_unit_mean_slope,
        "aspect": topography.extract_unit_mean_aspect,
    }
    masks = [
        catchment.map_unit_ids == unit_id for unit_id in catchment.hydro_units.get("id")
    ]
    for name, extract in extractors.items():
        expected = [extract(mask) for mask in masks]
        np.testing.assert_array_equal(
            catchment.hydro_units.get(name), expected, err_msg=name
        )


def _discretize_sitter(**kwargs) -> "hb.Catchment":
    """Discretize the Sitter catchment by elevation and aspect (87 units)."""
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.discretize_by(
        criteria=["elevation", "aspect"],
        elevation_method="equal_intervals",
        elevation_distance=100,
        **kwargs,
    )
    return catchment


def _count_patches(map_unit_ids, unit_id, connectivity=8) -> int:
    """Number of spatially connected patches of a given hydro unit."""
    from scipy import ndimage

    structure = ndimage.generate_binary_structure(2, 2 if connectivity == 8 else 1)
    _, n_patches = ndimage.label(map_unit_ids == unit_id, structure=structure)
    return n_patches


def _patches_per_unit(catchment, connectivity=8) -> list[int]:
    ids = catchment.hydro_units.hydro_units["id"].values
    return [_count_patches(catchment.map_unit_ids, i, connectivity) for i in ids]


def test_discretization_units_are_discontinuous_by_default():
    if not has_required_packages() or not hb.HAS_SCIPY:
        return
    catchment = _discretize_sitter()

    # Hydro units are defined by criteria combinations, so they can span several
    # spatially distant patches. This is the default behaviour and must be kept.
    assert max(_patches_per_unit(catchment)) > 1


def test_split_discontinuous_units():
    if not has_required_packages() or not hb.HAS_SCIPY:
        return
    reference = _discretize_sitter()
    catchment = _discretize_sitter(split_discontinuous=True)

    units = catchment.hydro_units.hydro_units
    ids = units["id"].values

    # Every unit is now a single connected patch.
    assert max(_patches_per_unit(catchment)) == 1

    # The splitting refines the discretization and keeps the ids dense.
    assert len(units) > len(reference.hydro_units.hydro_units)
    assert np.array_equal(np.sort(ids), np.arange(1, len(units) + 1))
    assert catchment.map_unit_ids.dtype == np.uint16

    # No area is lost nor duplicated.
    assert catchment.hydro_units.hydro_units["area"].sum() == pytest.approx(
        reference.hydro_units.hydro_units["area"].sum()
    )


def test_split_discontinuous_preserves_criteria_columns():
    if not has_required_packages() or not hb.HAS_SCIPY:
        return
    flat_threshold = 3.0
    catchment = _discretize_sitter(
        split_discontinuous=True, flat_slope_threshold=flat_threshold
    )
    units = catchment.hydro_units.hydro_units
    aspect = catchment.topography.aspect
    slope = catchment.topography.slope

    for _, row in units.iterrows():
        unit_id = int(row["id"])
        mask = catchment.map_unit_ids == unit_id
        elevations = catchment.dem_data[mask]

        # The criteria values must follow the units through the split.
        assert elevations.min() >= row["elevation_min"]
        assert elevations.max() < row["elevation_max"]
        assert row["elevation_min"] <= row["elevation_mean"]
        assert row["elevation_mean"] <= row["elevation_max"]

        aspects = aspect[mask]
        aspect_class = row["aspect_class"]
        if aspect_class == "N":
            assert np.all((aspects >= 315) | ((aspects >= 0) & (aspects < 45)))
        elif aspect_class == "E":
            assert np.all((aspects >= 45) & (aspects < 135))
        elif aspect_class == "S":
            assert np.all((aspects >= 135) & (aspects < 225))
        elif aspect_class == "FLAT":
            # No aspect at all, or too little slope for the aspect to mean anything.
            assert np.all(~(aspects >= 0) | (slope[mask] < flat_threshold))
        else:
            assert np.all((aspects >= 225) & (aspects < 315))


def test_split_discontinuous_min_patch_area():
    if not has_required_packages() or not hb.HAS_SCIPY:
        return
    reference = _discretize_sitter()
    all_patches = _discretize_sitter(split_discontinuous=True)
    catchment = _discretize_sitter(split_discontinuous=True, min_patch_area=200000)

    n_ref = len(reference.hydro_units.hydro_units)
    n_all = len(all_patches.hydro_units.hydro_units)
    n_units = len(catchment.hydro_units.hydro_units)

    # The threshold keeps the small patches attached to the largest one.
    assert n_ref <= n_units < n_all

    # The small patches are merged back, not dropped: the area is preserved.
    assert catchment.hydro_units.hydro_units["area"].sum() == pytest.approx(
        reference.hydro_units.hydro_units["area"].sum()
    )


def test_split_discontinuous_connectivity_4_vs_8():
    if not has_required_packages() or not hb.HAS_SCIPY:
        return
    units_8 = _discretize_sitter(split_discontinuous=True, connectivity=8)
    units_4 = _discretize_sitter(split_discontinuous=True, connectivity=4)

    # Diagonal neighbours are connected with 8-connectivity, so it splits less.
    assert len(units_4.hydro_units.hydro_units) >= len(units_8.hydro_units.hydro_units)


def test_split_discontinuous_invalid_connectivity():
    if not has_required_packages():
        return
    with pytest.raises(ConfigurationError):
        _discretize_sitter(split_discontinuous=True, connectivity=6)


def test_split_discontinuous_invalid_min_patch_area():
    if not has_required_packages():
        return
    with pytest.raises(ConfigurationError):
        _discretize_sitter(split_discontinuous=True, min_patch_area=0)


class _DummyCatchment:
    """Minimal catchment stub for the unit-splitting logic (100 m2 pixels)."""

    @staticmethod
    def get_dem_pixel_area() -> float:
        return 100.0


def _splitter() -> CatchmentDiscretization:
    splitter = CatchmentDiscretization.__new__(CatchmentDiscretization)
    splitter.catchment = _DummyCatchment()
    return splitter


# Unit 1 is made of a 4-cell patch and an isolated 1-cell patch, unit 2 of a
# single patch.
DISCONTINUOUS_MAP = np.array(
    [
        [1, 1, 0, 1],
        [1, 1, 0, 0],
        [0, 0, 0, 0],
        [2, 2, 0, 0],
    ],
    dtype=float,
)


def test_split_units_relabels_each_patch():
    if not hb.HAS_SCIPY:
        return
    new_map, origins = _splitter()._split_discontinuous_units(DISCONTINUOUS_MAP, 2)

    # The largest patch of a unit keeps the first of the new ids.
    assert np.array_equal(
        new_map,
        [[1, 1, 0, 2], [1, 1, 0, 0], [0, 0, 0, 0], [3, 3, 0, 0]],
    )
    assert origins == [0, 0, 1]


def test_split_units_merges_patches_below_the_threshold():
    if not hb.HAS_SCIPY:
        return
    # 300 m2 = 3 cells: the isolated cell of unit 1 goes back to its largest patch.
    new_map, origins = _splitter()._split_discontinuous_units(
        DISCONTINUOUS_MAP, 2, min_patch_area=300
    )
    assert np.array_equal(new_map, DISCONTINUOUS_MAP)
    assert origins == [0, 1]


def test_split_units_keeps_the_unit_whole_if_no_patch_qualifies():
    if not hb.HAS_SCIPY:
        return
    new_map, origins = _splitter()._split_discontinuous_units(
        DISCONTINUOUS_MAP, 2, min_patch_area=1e9
    )
    assert np.array_equal(new_map, DISCONTINUOUS_MAP)
    assert origins == [0, 1]


def test_split_units_connectivity():
    if not hb.HAS_SCIPY:
        return
    diagonal = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=float)
    splitter = _splitter()

    # Diagonal cells are a single patch with 8-connectivity, three with 4.
    assert splitter._split_discontinuous_units(diagonal, 1, connectivity=8)[1] == [0]
    assert splitter._split_discontinuous_units(diagonal, 1, connectivity=4)[1] == [
        0,
        0,
        0,
    ]


def test_split_units_nested_in_another_unit_and_without_cells():
    if not hb.HAS_SCIPY:
        return
    # Unit 2 lies within the bounding box of unit 1, and unit 3 has no cell.
    nested = np.array(
        [[1, 1, 1, 1], [1, 2, 0, 1], [1, 0, 2, 1], [0, 0, 0, 1]], dtype=float
    )
    splitter = _splitter()

    new_map, origins = splitter._split_discontinuous_units(nested, 3, connectivity=8)
    assert np.array_equal(new_map, nested)
    assert origins == [0, 1, 2]

    # With 4-connectivity, the two cells of unit 2 are two patches.
    new_map, origins = splitter._split_discontinuous_units(nested, 3, connectivity=4)
    assert np.array_equal(
        new_map, [[1, 1, 1, 1], [1, 2, 0, 1], [1, 0, 3, 1], [0, 0, 0, 1]]
    )
    assert origins == [0, 1, 1, 2]


# Unit 3 is a single cell sharing three edges with unit 1 and one with unit 2.
SMALL_UNIT_MAP = np.array(
    [
        [1, 1, 1],
        [1, 3, 1],
        [2, 2, 2],
    ],
    dtype=float,
)


def test_merge_units_into_the_longest_border():
    # 200 m2 = 2 cells: unit 3 is too small and goes to unit 1.
    new_map, origins = _splitter()._merge_small_units(
        SMALL_UNIT_MAP, 3, 200, [None] * 3, [0, 0, 0]
    )
    assert np.array_equal(new_map, [[1, 1, 1], [1, 1, 1], [2, 2, 2]])
    assert origins == [0, 1]


def test_merge_units_prefers_the_closest_level():
    # Unit 3 is in the elevation band of unit 2: it goes there despite the
    # shorter border.
    new_map, origins = _splitter()._merge_small_units(
        SMALL_UNIT_MAP, 3, 200, [None] * 3, [0, 1, 1]
    )
    assert np.array_equal(new_map, [[1, 1, 1], [1, 2, 1], [2, 2, 2]])
    assert origins == [0, 1]


def test_merge_units_stays_within_its_container():
    splitter = _splitter()
    # Unit 3 shares its sub-catchment with unit 2 only.
    new_map, origins = splitter._merge_small_units(
        SMALL_UNIT_MAP, 3, 200, ["a", "b", "b"], [0, 0, 0]
    )
    assert np.array_equal(new_map, [[1, 1, 1], [1, 2, 1], [2, 2, 2]])
    assert origins == [0, 1]

    # Alone in its sub-catchment, it is kept as it is.
    new_map, origins = splitter._merge_small_units(
        SMALL_UNIT_MAP, 3, 200, ["a", "b", "c"], [0, 0, 0]
    )
    assert np.array_equal(new_map, SMALL_UNIT_MAP)
    assert origins == [0, 1, 2]


def test_merge_units_repeats_until_the_threshold():
    # 500 m2 = 5 cells: unit 3 (1 cell) joins unit 1 first, then unit 2 (3 cells)
    # is still too small and joins it too.
    new_map, origins = _splitter()._merge_small_units(
        SMALL_UNIT_MAP, 3, 500, [None] * 3, [0, 0, 0]
    )
    assert np.array_equal(new_map, np.where(SMALL_UNIT_MAP > 0, 1, 0))
    assert origins == [0]


def test_min_unit_area_on_a_catchment():
    if not has_required_packages():
        return
    reference = _discretize_sitter()
    catchment = _discretize_sitter(min_unit_area=200000)
    ref_units = reference.hydro_units.hydro_units
    units = catchment.hydro_units.hydro_units

    assert len(units) < len(ref_units)
    assert units["area"].min() >= 200000
    # The small units are merged, not dropped: the area is preserved.
    assert units["area"].sum() == pytest.approx(ref_units["area"].sum())
    # The ids stay dense and match the table.
    ids = np.unique(catchment.map_unit_ids)
    assert np.array_equal(ids[ids > 0], units["id"].values)


def test_min_unit_area_then_split_discontinuous():
    if not has_required_packages() or not hb.HAS_SCIPY:
        return
    merged = _discretize_sitter(min_unit_area=200000)
    split = _discretize_sitter(min_unit_area=200000, split_discontinuous=True)

    # The merged units are split into their patches afterwards.
    assert len(split.hydro_units.hydro_units) > len(merged.hydro_units.hydro_units)
    assert max(_patches_per_unit(split)) == 1


def test_invalid_min_unit_area():
    if not has_required_packages():
        return
    with pytest.raises(ConfigurationError):
        _discretize_sitter(min_unit_area=0)


# ---------------------------------------------------------------------------
# Soil properties from rasters
# ---------------------------------------------------------------------------


def _write_raster(path, data, like) -> None:
    """Write an array on the grid of an existing raster (for synthetic soil maps)."""
    import rasterio

    with rasterio.open(like) as src:
        profile = src.profile
    profile.update(dtype="float32", count=1, nodata=None, tiled=False)
    for key in ("blockxsize", "blockysize"):
        profile.pop(key, None)
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data.astype("float32"), 1)


def _sitter_with_soil(tmp_dir, data_by_name):
    """Discretize the Sitter and write synthetic soil rasters on the DEM grid."""
    catchment = hb.Catchment(SITTER_OUTLINE)
    catchment.extract_dem(SITTER_DEM)
    catchment.create_elevation_bands(method="equal_intervals", distance=100)
    paths = {}
    for name, data in data_by_name.items():
        paths[name] = Path(tmp_dir) / f"{name}.tif"
        _write_raster(paths[name], data, SITTER_DEM)
    return catchment, paths


def test_extract_unit_property_from_raster_mean():
    if not has_required_packages():
        return
    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment = hb.Catchment(SITTER_OUTLINE)
        catchment.extract_dem(SITTER_DEM)
        catchment.create_elevation_bands(method="equal_intervals", distance=100)

        # A raster holding the elevation itself: the per-unit mean must match the
        # mean elevation hydrobricks computes on its own.
        path = Path(tmp_dir) / "elev.tif"
        _write_raster(path, np.nan_to_num(catchment.dem_data), SITTER_DEM)
        values = catchment.extract_unit_property_from_raster(path, "elev_check", "m")

        # Reference: the zonal mean of the DEM, computed directly.
        unit_ids = np.unique(catchment.map_unit_ids)
        unit_ids = unit_ids[unit_ids != 0]
        reference = [
            np.nanmean(catchment.dem_data[catchment.map_unit_ids == i])
            for i in unit_ids
        ]
        assert len(values) == len(reference)
        assert np.allclose(values, reference, atol=0.01)


def test_extract_unit_property_reclassify():
    if not has_required_packages():
        return
    with tempfile.TemporaryDirectory() as tmp_dir:
        # Two classes split by elevation, so each unit is fully in one class.
        catchment = hb.Catchment(SITTER_OUTLINE)
        catchment.extract_dem(SITTER_DEM)
        catchment.create_elevation_bands(method="equal_intervals", distance=100)
        classes = np.where(catchment.dem_data < 1000, 2, 5)
        path = Path(tmp_dir) / "nfk.tif"
        _write_raster(path, classes, SITTER_DEM)

        values = catchment.extract_unit_property_from_raster(
            path, "awc", "%", reclassify=hb.soils.SWISS_SOIL_SUITABILITY_AWC_CLASSES
        )

        # Only the two mapped values appear, and the property is in the table.
        assert set(np.unique(np.round(values, 6))) <= {4.5, 16.0}
        assert catchment.hydro_units.has("awc")
        units = catchment.hydro_units.hydro_units
        elevations = units["elevation"].values.ravel()
        for elevation, value in zip(elevations, values):
            if elevation < 900:  # fully below the class boundary
                assert value == pytest.approx(4.5)
            elif elevation > 1100:
                assert value == pytest.approx(16.0)


def test_extract_unit_property_ignores_unmapped_classes():
    if not has_required_packages():
        return
    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment = hb.Catchment(SITTER_OUTLINE)
        catchment.extract_dem(SITTER_DEM)
        catchment.create_elevation_bands(method="equal_intervals", distance=100)
        # Class 99 is in no table: those cells must not drag the mean down.
        classes = np.where(catchment.dem_data < 1000, 99, 5)
        path = Path(tmp_dir) / "nfk.tif"
        _write_raster(path, classes, SITTER_DEM)

        values = catchment.extract_unit_property_from_raster(
            path, "awc", "%", reclassify=hb.soils.SWISS_SOIL_SUITABILITY_AWC_CLASSES
        )
        finite = values[~np.isnan(values)]
        assert np.all(finite == pytest.approx(16.0))
        # The units made only of unmapped cells have no value at all.
        assert np.isnan(values).any()


def test_extract_soil_properties():
    if not has_required_packages():
        return
    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment, paths = _sitter_with_soil(
            tmp_dir,
            {
                "awc_classes": np.full((1, 1), 3.0),
                "depth_classes": np.full((1, 1), 4.0),
                "k_classes": np.full((1, 1), 6.0),
            },
        )
        shape = catchment.dem_data.shape
        for name, value in (("awc_classes", 3), ("depth_classes", 4), ("k_classes", 6)):
            _write_raster(paths[name], np.full(shape, value), SITTER_DEM)

        catchment.extract_soil_properties(
            available_water_content=paths["awc_classes"],
            soil_depth=paths["depth_classes"],
            conductivity=paths["k_classes"],
            reclassify="swiss_soil_suitability",
        )

        units = catchment.hydro_units.hydro_units
        assert np.all(units["awc"].values == pytest.approx(8.0))
        assert np.all(units["soil_depth"].values == pytest.approx(1.0))
        assert np.all(units["conductivity"].values == pytest.approx(500.0))


def test_extract_soil_properties_feeds_the_prevah_tables():
    """The properties must be usable as they are by the PREVAH cover methods."""
    if not has_required_packages():
        return
    import hydrobricks.models as models

    with tempfile.TemporaryDirectory() as tmp_dir:
        catchment, paths = _sitter_with_soil(tmp_dir, {"awc": np.full((1, 1), 1.0)})
        shape = catchment.dem_data.shape
        _write_raster(paths["awc"], np.full(shape, 4), SITTER_DEM)
        _write_raster(Path(tmp_dir) / "depth.tif", np.full(shape, 3), SITTER_DEM)
        _write_raster(Path(tmp_dir) / "k.tif", np.full(shape, 2), SITTER_DEM)
        catchment.extract_soil_properties(
            available_water_content=paths["awc"],
            soil_depth=Path(tmp_dir) / "depth.tif",
            conductivity=Path(tmp_dir) / "k.tif",
            reclassify="swiss_soil_suitability",
        )

        hydro_units = catchment.hydro_units
        model = models.PrevahUniBE(land_cover_names=["open"], land_cover_types=["open"])
        parameters = model.generate_parameters()
        parameters.set_values({"cu_perc": 0.7})

        def column(name):
            return hydro_units.hydro_units[name].to_numpy().flatten()

        model.apply_cover_field_capacity(
            parameters,
            hydro_units,
            "pasture",
            available_water_content=column("awc"),
            soil_depth=column("soil_depth"),
        )
        model.apply_cover_percolation(
            parameters,
            hydro_units,
            "pasture",
            available_water_content=column("awc"),
            soil_depth=column("soil_depth"),
            conductivity=column("conductivity"),
        )

        assert parameters.has("kwper")
        assert hydro_units.has("kwper")
        # A uniform conductivity gives no spatial contrast: KWPER is 1 everywhere.
        assert np.all(column("kwper") == pytest.approx(1.0))


def _small_tile_daily_radiation(out_dir, **kwargs):
    xr = pytest.importorskip("xarray")
    catchment = hb.Catchment()
    catchment.extract_dem(FILES_DIR / ".." / "others" / "dem_small_tile.tif")
    out_dir.mkdir()
    catchment.calculate_daily_potential_radiation(str(out_dir), **kwargs)
    with xr.open_dataset(out_dir / "daily_potential_radiation.nc") as nc:
        return nc["radiation"].to_numpy()


@pytest.mark.parametrize("implementation", ["cpp", "python"])
def test_radiation_does_not_depend_on_the_number_of_threads(tmp_path, implementation):
    results = [
        _small_tile_daily_radiation(
            tmp_path / f"threads_{n_threads}",
            with_cast_shadows=True,
            n_threads=n_threads,
            implementation=implementation,
        )
        for n_threads in (1, 4)
    ]
    np.testing.assert_array_equal(results[0], results[1])


@pytest.mark.parametrize("with_cast_shadows", [True, False])
def test_radiation_compiled_kernel_matches_the_python_implementation(
    tmp_path, with_cast_shadows
):
    cpp, python = (
        _small_tile_daily_radiation(
            tmp_path / implementation,
            with_cast_shadows=with_cast_shadows,
            implementation=implementation,
        )
        for implementation in ("cpp", "python")
    )
    np.testing.assert_array_equal(np.isnan(cpp), np.isnan(python))
    # Same operations: only the rounding of the cosine may differ by platform.
    np.testing.assert_allclose(cpp, python, rtol=0, atol=1e-9)
    assert np.nansum(python) > 0


def test_radiation_falls_back_to_python_without_the_compiled_kernel(
    tmp_path, monkeypatch
):
    from hydrobricks.preprocessing import potential_solar_radiation as module

    reference = _small_tile_daily_radiation(
        tmp_path / "python", with_cast_shadows=False, implementation="python"
    )
    monkeypatch.delattr(module._hydrobricks, "compute_daily_potential_radiation_sums")
    fallback = _small_tile_daily_radiation(tmp_path / "auto", with_cast_shadows=False)
    np.testing.assert_array_equal(fallback, reference)
    with pytest.raises(hb.ConfigurationError, match="no potential radiation kernel"):
        _small_tile_daily_radiation(
            tmp_path / "cpp", with_cast_shadows=False, implementation="cpp"
        )


def test_radiation_rejects_an_unknown_implementation(tmp_path):
    with pytest.raises(hb.ConfigurationError, match="Unknown implementation"):
        _small_tile_daily_radiation(tmp_path / "out", implementation="fortran")


def test_compiled_cast_shadows_match_the_python_ones():
    import rasterio

    from hydrobricks import _hydrobricks
    from hydrobricks._constants import TO_RAD
    from hydrobricks.preprocessing.potential_solar_radiation import (
        PotentialSolarRadiation,
    )

    dem_path = FILES_DIR / ".." / "others" / "dem_small_tile.tif"
    with rasterio.open(dem_path) as dem:
        dem_array = dem.read(1)
        pixel_size = abs(dem.res[0])
    masked = dem_array.copy()
    masked[:3, :] = np.nan  # Some cells outside the catchment.
    # Two sun positions in each octant.
    for azimuth in np.linspace(-170, 170, 16):
        for zenith in (40.0, 75.0):
            octant, angle = PotentialSolarRadiation._shadow_ray_geometry(azimuth)
            compiled = _hydrobricks.compute_cast_shadows(
                dem_array,
                masked,
                float(pixel_size),
                np.tan(zenith * TO_RAD),
                angle,
                octant,
            )
            python = PotentialSolarRadiation._cast_shadows(
                dem_array, pixel_size, masked, zenith, azimuth
            )
            np.testing.assert_array_equal(compiled, python, err_msg=f"{azimuth}")


def test_public_cast_shadows_match_the_internal_computation():
    import rasterio

    from hydrobricks.preprocessing.potential_solar_radiation import (
        PotentialSolarRadiation,
    )

    dem_path = FILES_DIR / ".." / "others" / "dem_small_tile.tif"
    with rasterio.open(dem_path) as dem:
        dem_array = dem.read(1).astype(float)
        for zenith, azimuth in ((60.0, -100.0), (45.0, 10.0), (70.0, 150.0)):
            public = hb.Catchment.calculate_cast_shadows(
                dem, dem_array, zenith, azimuth
            )
            internal = PotentialSolarRadiation._cast_shadows(
                dem.read(1), abs(dem.res[0]), dem_array, zenith, azimuth
            )
            np.testing.assert_array_equal(public, internal)
            assert np.nansum(public) > 0  # some shadows at these sun positions
