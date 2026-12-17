import os.path
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import hydrobricks as hb
import hydrobricks.actions as actions
from hydrobricks._exceptions import DataError

TEST_FILES_DIR = Path(
    os.path.dirname(os.path.realpath(__file__)),
    "..",
    "..",
    "tests",
    "files",
    "catchments",
)
HYDRO_UNITS_SYNTH = TEST_FILES_DIR / "synthetic_delta_h" / "hydro_units_100m.csv"
GLACIER_PROFILE_SYNTH = (
    TEST_FILES_DIR / "synthetic_delta_h" / "glacier_profile_id_100m.csv"
)

CATCHMENT_OUTLINE = TEST_FILES_DIR / "ch_rhone_gletsch" / "outline.shp"
CATCHMENT_DEM = TEST_FILES_DIR / "ch_rhone_gletsch" / "dem.tif"
GLACIER_OUTLINE = TEST_FILES_DIR / "ch_rhone_gletsch" / "glaciers" / "sgi_2016.shp"
GLACIER_ICE_THICKNESS = (
    TEST_FILES_DIR / "ch_rhone_gletsch" / "glaciers" / "ice_thickness.tif"
)
HUS_RADIATION = (
    TEST_FILES_DIR / "ch_rhone_gletsch" / "hydro_units_elevation_radiation.csv"
)
MAP_HUS_RADIATION = TEST_FILES_DIR / "ch_rhone_gletsch" / "unit_ids_radiation.tif"


def test_glacier_evolution_delta_h_lookup_table():
    with tempfile.TemporaryDirectory() as tmp_dir:
        working_dir = Path(tmp_dir)

        # Hydro units
        hydro_units = hb.HydroUnits()
        hydro_units.load_from_csv(
            HYDRO_UNITS_SYNTH, column_elevation="elevation", column_area="area"
        )

        # Glacier evolution
        glacier_evolution = hb.preprocessing.GlacierEvolutionDeltaH(hydro_units)
        # In Seibert et al. (2018), the glacier width is not updated during the
        # iterations (update_width=False), but we would recommend to do so.
        glacier_evolution.compute_lookup_table(
            glacier_profile_csv=GLACIER_PROFILE_SYNTH,
            update_width=False,
            nb_increments=100,
        )
        glacier_evolution.save_as_csv(working_dir)
        lookup_table = glacier_evolution.lookup_table_area

        # Load reference results as numpy array
        ref_file = TEST_FILES_DIR / "synthetic_delta_h" / "lookup_table_100m.csv"
        ref_lookup_table = np.loadtxt(ref_file, delimiter=",")

        assert np.allclose(ref_lookup_table, lookup_table)


def test_glacier_lookup_table_cache_roundtrip(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"

    hydro_units = hb.HydroUnits()
    hydro_units.load_from_csv(
        HYDRO_UNITS_SYNTH, column_elevation="elevation", column_area="area"
    )

    glacier_evolution = hb.preprocessing.GlacierEvolutionDeltaH(hydro_units)
    glacier_evolution.compute_lookup_table(
        glacier_profile_csv=GLACIER_PROFILE_SYNTH,
        update_width=False,
        nb_increments=100,
        cache_dir=cache_dir,
    )
    assert len(list(cache_dir.glob("glacier_lookup_*"))) == 1

    # The second run must be served from the cache without running the
    # increment loop.
    glacier_evolution2 = hb.preprocessing.GlacierEvolutionDeltaH(hydro_units)

    def _fail(*args, **kwargs):
        raise AssertionError("cache miss: the lookup table was recomputed")

    monkeypatch.setattr(glacier_evolution2, "_compute_delta_h", _fail)
    glacier_evolution2.compute_lookup_table(
        glacier_profile_csv=GLACIER_PROFILE_SYNTH,
        update_width=False,
        nb_increments=100,
        cache_dir=cache_dir,
    )

    assert np.allclose(
        glacier_evolution.get_lookup_table_area().to_numpy(),
        glacier_evolution2.get_lookup_table_area().to_numpy(),
    )
    assert np.allclose(
        glacier_evolution.get_lookup_table_volume().to_numpy(),
        glacier_evolution2.get_lookup_table_volume().to_numpy(),
    )

    # save_as_csv after a cache hit writes the lookup tables but not the
    # details CSVs (the detail containers are not populated on a hit).
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    glacier_evolution2.save_as_csv(out_dir)
    assert (out_dir / "glacier_evolution_lookup_table_area.csv").exists()
    assert (out_dir / "glacier_evolution_lookup_table_volume.csv").exists()
    assert not (out_dir / "details_glacier_areas_evolution.csv").exists()
    assert not (out_dir / "details_glacier_we_evolution.csv").exists()

    # A different option is a different key.
    glacier_evolution3 = hb.preprocessing.GlacierEvolutionDeltaH(hydro_units)
    glacier_evolution3.compute_lookup_table(
        glacier_profile_csv=GLACIER_PROFILE_SYNTH,
        update_width=False,
        nb_increments=50,
        cache_dir=cache_dir,
    )
    assert len(list(cache_dir.glob("glacier_lookup_*"))) == 2


def test_glacier_initial_ice_thickness_computation():
    if not hb.HAS_RASTERIO:
        return

    with tempfile.TemporaryDirectory():
        # Loading tiff file to numpy array
        with hb.rasterio.open(GLACIER_ICE_THICKNESS) as src:
            # Read the data into a NumPy array
            thickness_data = src.read(1)

        # Total volume of the glacier
        volume_tot = float(np.sum(thickness_data[thickness_data > 0])) * 100

        # Prepare catchment data
        catchment = hb.Catchment(
            CATCHMENT_OUTLINE,
            land_cover_types=["ground", "glacier"],
            land_cover_names=["ground", "glacier"],
        )
        catchment.extract_dem(CATCHMENT_DEM)

        # Create elevation bands
        catchment.create_elevation_bands(method="equal_intervals", distance=100)

        # Glacier evolution
        glacier_evolution = hb.preprocessing.GlacierEvolutionDeltaH()
        glacier_df = glacier_evolution.compute_initial_ice_thickness(
            catchment, ice_thickness=GLACIER_ICE_THICKNESS
        )

        assert glacier_df is not None

        # Check if the initial ice thickness is correct
        volume_df = float(
            (glacier_df["glacier_thickness"] * glacier_df["glacier_area"]).sum()
        )

        assert volume_df == pytest.approx(volume_tot, rel=0.0005), (
            f"Volume of the glacier is not correct. Expected: {volume_tot}, "
            f"got: {volume_df}"
        )


def test_glacier_evolution_different_discretizations():
    if not hb.HAS_RASTERIO:
        return

    with tempfile.TemporaryDirectory():
        # Prepare catchment data
        catchment_elev_bands = hb.Catchment(
            CATCHMENT_OUTLINE,
            land_cover_types=["ground", "glacier"],
            land_cover_names=["ground", "glacier"],
        )
        catchment_radiation = hb.Catchment(
            CATCHMENT_OUTLINE,
            land_cover_types=["ground", "glacier"],
            land_cover_names=["ground", "glacier"],
        )

        catchment_elev_bands.extract_dem(CATCHMENT_DEM)
        catchment_radiation.extract_dem(CATCHMENT_DEM)

        # Create elevation bands
        catchment_elev_bands.create_elevation_bands(
            method="equal_intervals", distance=100
        )

        # Discretize by radiation and elevation
        catchment_radiation.hydro_units.load_from_csv(
            HUS_RADIATION, column_elevation="elevation", column_area="area"
        )
        catchment_radiation.load_unit_ids_from_raster(MAP_HUS_RADIATION)

        # Glacier evolution initialization
        glacier_evolution_elev = hb.preprocessing.GlacierEvolutionDeltaH()
        glacier_evolution_elev.compute_initial_ice_thickness(
            catchment_elev_bands,
            ice_thickness=GLACIER_ICE_THICKNESS,
            pixel_based_approach=False,
        )
        glacier_evolution_rad = hb.preprocessing.GlacierEvolutionDeltaH()
        glacier_evolution_rad.compute_initial_ice_thickness(
            catchment_radiation,
            ice_thickness=GLACIER_ICE_THICKNESS,
            pixel_based_approach=False,
        )

        # Compute lookup tables
        glacier_evolution_elev.compute_lookup_table(update_width=False)
        glacier_evolution_rad.compute_lookup_table(update_width=False)

        assert np.allclose(
            glacier_evolution_elev.elev_bands, glacier_evolution_rad.elev_bands
        )
        assert np.allclose(
            glacier_evolution_elev.norm_delta_we_bands,
            glacier_evolution_rad.norm_delta_we_bands,
        )
        assert np.allclose(
            glacier_evolution_elev.norm_elevations_bands,
            glacier_evolution_rad.norm_elevations_bands,
        )
        assert np.allclose(
            glacier_evolution_elev.we_bands, glacier_evolution_rad.we_bands, atol=0.3
        )
        assert np.allclose(
            glacier_evolution_elev.areas_pc_bands, glacier_evolution_rad.areas_pc_bands
        )


def test_glacier_evolution_different_discretizations_width_update():
    if not hb.HAS_RASTERIO:
        return

    with tempfile.TemporaryDirectory():
        # Prepare catchment data
        catchment_elev_bands = hb.Catchment(
            CATCHMENT_OUTLINE,
            land_cover_types=["ground", "glacier"],
            land_cover_names=["ground", "glacier"],
        )
        catchment_radiation = hb.Catchment(
            CATCHMENT_OUTLINE,
            land_cover_types=["ground", "glacier"],
            land_cover_names=["ground", "glacier"],
        )

        catchment_elev_bands.extract_dem(CATCHMENT_DEM)
        catchment_radiation.extract_dem(CATCHMENT_DEM)

        # Create elevation bands
        catchment_elev_bands.create_elevation_bands(
            method="equal_intervals", distance=100
        )

        # Discretize by radiation and elevation
        catchment_radiation.hydro_units.load_from_csv(
            HUS_RADIATION, column_elevation="elevation", column_area="area"
        )
        catchment_radiation.load_unit_ids_from_raster(MAP_HUS_RADIATION)

        # Glacier evolution initialization
        glacier_evolution_elev = hb.preprocessing.GlacierEvolutionDeltaH()
        glacier_evolution_elev.compute_initial_ice_thickness(
            catchment_elev_bands,
            ice_thickness=GLACIER_ICE_THICKNESS,
            pixel_based_approach=False,
        )
        glacier_evolution_rad = hb.preprocessing.GlacierEvolutionDeltaH()
        glacier_evolution_rad.compute_initial_ice_thickness(
            catchment_radiation,
            ice_thickness=GLACIER_ICE_THICKNESS,
            pixel_based_approach=False,
        )

        # Compute lookup tables
        glacier_evolution_elev.compute_lookup_table(
            update_width=True, nb_increments=100
        )
        glacier_evolution_rad.compute_lookup_table(update_width=True, nb_increments=100)

        assert np.allclose(
            glacier_evolution_elev.elev_bands, glacier_evolution_rad.elev_bands
        )
        assert np.allclose(
            glacier_evolution_elev.norm_delta_we_bands,
            glacier_evolution_rad.norm_delta_we_bands,
        )
        assert np.allclose(
            glacier_evolution_elev.norm_elevations_bands,
            glacier_evolution_rad.norm_elevations_bands,
        )
        assert np.allclose(
            glacier_evolution_elev.we_bands, glacier_evolution_rad.we_bands, atol=0.3
        )
        assert np.allclose(
            glacier_evolution_elev.areas_pc_bands,
            glacier_evolution_rad.areas_pc_bands,
            atol=2e-8,
        )


def test_delta_h_action_lookup_table_binding():
    # Hydro units
    hydro_units = hb.HydroUnits()
    hydro_units.load_from_csv(
        HYDRO_UNITS_SYNTH, column_elevation="elevation", column_area="area"
    )

    # Glacier evolution preprocessing
    glacier_evolution = hb.preprocessing.GlacierEvolutionDeltaH(hydro_units)
    glacier_evolution.compute_lookup_table(
        glacier_profile_csv=GLACIER_PROFILE_SYNTH, update_width=False
    )
    lookup_table_area = glacier_evolution.get_lookup_table_area()
    lookup_table_volume = glacier_evolution.get_lookup_table_volume()
    hydro_unit_ids = lookup_table_area.columns

    # Corresponding action
    action = actions.ActionGlacierEvolutionDeltaH()
    action.load_from(glacier_evolution)

    assert action.get_land_cover_name() == "glacier"
    assert np.array_equal(action.get_hydro_unit_ids(), hydro_unit_ids.values)
    assert np.array_equal(action.get_lookup_table_area(), lookup_table_area.values)
    assert np.array_equal(action.get_lookup_table_volume(), lookup_table_volume.values)


def test_delta_h_action_lookup_table_binding_from_file():
    with tempfile.TemporaryDirectory() as tmp_dir:
        working_dir = Path(tmp_dir)

        # Hydro units
        hydro_units = hb.HydroUnits()
        hydro_units.load_from_csv(
            HYDRO_UNITS_SYNTH, column_elevation="elevation", column_area="area"
        )

        # Glacier evolution preprocessing
        glacier_evolution = hb.preprocessing.GlacierEvolutionDeltaH(hydro_units)
        glacier_evolution.compute_lookup_table(
            glacier_profile_csv=GLACIER_PROFILE_SYNTH, update_width=False
        )
        glacier_evolution.save_as_csv(working_dir)

        lookup_table_area = glacier_evolution.get_lookup_table_area()
        lookup_table_volume = glacier_evolution.get_lookup_table_volume()
        hydro_unit_ids = lookup_table_area.columns

        # Corresponding action
        action = actions.ActionGlacierEvolutionDeltaH()
        action.load_from_csv(working_dir)

        assert action.get_land_cover_name() == "glacier"
        assert action.get_hydro_unit_ids().shape == hydro_unit_ids.values.shape
        assert np.array_equal(action.get_hydro_unit_ids(), hydro_unit_ids.values)
        assert action.get_lookup_table_area().shape == lookup_table_area.values.shape
        assert np.allclose(action.get_lookup_table_area(), lookup_table_area.values)
        assert (
            action.get_lookup_table_volume().shape == lookup_table_volume.values.shape
        )
        assert np.allclose(action.get_lookup_table_volume(), lookup_table_volume.values)


def test_glacier_evolution_area_scaling():
    if not hb.HAS_RASTERIO:
        return

    with tempfile.TemporaryDirectory() as tmp_dir:
        # Prepare catchment data
        catchment = hb.Catchment(
            CATCHMENT_OUTLINE,
            land_cover_types=["ground", "glacier"],
            land_cover_names=["ground", "glacier"],
        )

        catchment.extract_dem(CATCHMENT_DEM)
        catchment.hydro_units.load_from_csv(
            HUS_RADIATION, column_elevation="elevation", column_area="area"
        )
        catchment.load_unit_ids_from_raster(MAP_HUS_RADIATION)

        # Compute lookup tables
        glacier_evolution = hb.preprocessing.GlacierEvolutionAreaScaling()
        glacier_evolution.compute_lookup_table(
            catchment, ice_thickness=GLACIER_ICE_THICKNESS
        )

        glacier_evolution.save_as_csv(tmp_dir)

        assert glacier_evolution.lookup_table_area is not None
        assert glacier_evolution.lookup_table_volume is not None

        lookup_table_volume = glacier_evolution.lookup_table_volume
        volume_diff = lookup_table_volume[0:-1, :] - lookup_table_volume[1:, :]

        # Assert that the volume difference is constant across the rows
        assert np.allclose(
            volume_diff, volume_diff[0, :], rtol=1e-3
        ), "Volume difference is not constant across the rows."


def _build_glacier_catchment():
    catchment = hb.Catchment(
        CATCHMENT_OUTLINE,
        land_cover_types=["ground", "glacier"],
        land_cover_names=["ground", "glacier"],
    )
    catchment.extract_dem(CATCHMENT_DEM)
    catchment.create_elevation_bands(method="equal_intervals", distance=100)
    return catchment


def test_initialize_glacier_cover_from_extent_matches_delta_h():
    if not hb.HAS_RASTERIO:
        return

    # Reference: the delta-h initializer (which also discretizes into 10 m bands).
    reference = _build_glacier_catchment()
    hb.preprocessing.GlacierEvolutionDeltaH().compute_initial_ice_thickness(
        reference, ice_thickness=GLACIER_ICE_THICKNESS
    )
    reference_fractions = reference.hydro_units.hydro_units[
        "fraction-glacier"
    ].to_numpy()

    # The lightweight initializer must set the exact same per-unit glacier fractions
    # without the elevation-band discretization.
    simple = _build_glacier_catchment()
    hb.preprocessing.initialize_glacier_cover_from_extent(
        simple, ice_thickness=GLACIER_ICE_THICKNESS
    )
    simple_fractions = simple.hydro_units.hydro_units["fraction-glacier"].to_numpy()

    assert simple_fractions.max() > 0  # the glacier is actually present
    assert np.allclose(reference_fractions, simple_fractions)


def test_initial_ice_thickness_covers_merged_elevation_bands():
    """With min_unit_area, the top elevation band can be merged into the band below,
    leaving no hydro unit with its elevation. The glacier cells of that band must
    still be counted, else the lookup table misses area that the glacier cover
    holds ("glacier area fraction ... does not match the lookup table")."""
    if not hb.HAS_RASTERIO:
        return

    def build():
        catchment = hb.Catchment(
            CATCHMENT_OUTLINE,
            land_cover_types=["ground", "glacier"],
            land_cover_names=["ground", "glacier"],
        )
        catchment.extract_dem(CATCHMENT_DEM)
        catchment.discretize_by(
            criteria=["elevation"],
            elevation_method="equal_intervals",
            elevation_distance=100,
            min_unit_area=5e5,
        )
        return catchment

    reference = build()
    hb.preprocessing.initialize_glacier_cover_from_extent(
        reference, ice_thickness=GLACIER_ICE_THICKNESS
    )
    reference_fractions = reference.hydro_units.hydro_units[
        "fraction-glacier"
    ].to_numpy()

    catchment = build()
    # The merge removed the top band(s) from the hydro unit elevations.
    elevations = catchment.hydro_units.hydro_units["elevation"].to_numpy()
    assert elevations.max() + 50 < np.nanmax(catchment.dem_data)

    glacier_df = (
        hb.preprocessing.GlacierEvolutionDeltaH().compute_initial_ice_thickness(
            catchment, ice_thickness=GLACIER_ICE_THICKNESS
        )
    )
    fractions = catchment.hydro_units.hydro_units["fraction-glacier"].to_numpy()

    _, mask = hb.preprocessing.glacier_cover.extract_ice_thickness_and_mask(
        catchment, GLACIER_ICE_THICKNESS
    )
    full_area = (
        np.count_nonzero((mask > 0) & (catchment.map_unit_ids > 0))
        * catchment.get_dem_pixel_area()
    )

    assert glacier_df["glacier_area"].sum() == pytest.approx(full_area)
    assert np.allclose(fractions, reference_fractions)


def test_initialize_glacier_cover_from_extent_from_shapefile():
    if not hb.HAS_RASTERIO:
        return

    catchment = _build_glacier_catchment()
    hb.preprocessing.initialize_glacier_cover_from_extent(
        catchment, glacier_outline=GLACIER_OUTLINE
    )
    fractions = catchment.hydro_units.hydro_units["fraction-glacier"]

    assert not fractions.isnull().values.any()
    assert fractions.max() > 0


def test_initialize_glacier_cover_from_extent_requires_one_source():
    if not hb.HAS_RASTERIO:
        return

    catchment = _build_glacier_catchment()

    # Neither source provided.
    with pytest.raises(DataError):
        hb.preprocessing.initialize_glacier_cover_from_extent(catchment)

    # Both sources provided.
    with pytest.raises(DataError):
        hb.preprocessing.initialize_glacier_cover_from_extent(
            catchment,
            ice_thickness=GLACIER_ICE_THICKNESS,
            glacier_outline=GLACIER_OUTLINE,
        )


def _setup_glacier_model(catchment, tmp_dir):
    model = hb.models.Socont(
        soil_storage_nb=2,
        surface_runoff="linear_storage",
        glacier_infinite_storage=False,
        land_cover_types=["ground", "glacier"],
        land_cover_names=["ground", "glacier"],
    )
    model.setup(
        spatial_structure=catchment.hydro_units,
        output_path=str(tmp_dir),
        start_date="2010-01-01",
        end_date="2010-12-31",
    )
    return model


def test_add_action_raises_on_mismatched_glacier_lookup_table(tmp_path):
    """A rejected action must not leave the model running without it (a static
    glacier for a whole calibration, with only a logged error)."""
    if not hb.HAS_RASTERIO:
        return

    catchment = _build_glacier_catchment()
    ge = hb.preprocessing.GlacierEvolutionDeltaH()
    ge.compute_initial_ice_thickness(
        catchment, ice_thickness=GLACIER_ICE_THICKNESS, pixel_based_approach=False
    )
    ge.compute_lookup_table(nb_increments=20)

    # A consistent table is accepted.
    model = _setup_glacier_model(catchment, tmp_path)
    action = actions.ActionGlacierEvolutionDeltaH()
    action.load_from(ge)
    assert model.add_action(action)

    # A table whose initial area differs from the glacier cover is rejected.
    ge.lookup_table_area[0, 0] *= 1.1
    model = _setup_glacier_model(catchment, tmp_path)
    action = actions.ActionGlacierEvolutionDeltaH()
    action.load_from(ge)
    with pytest.raises(hb.ModelError):
        model.add_action(action)


def test_bahr_mean_ice_thickness():
    from hydrobricks.preprocessing.glacier_evolution_delta_h import (
        bahr_mean_ice_thickness,
    )

    # V = 0.034 km3 for 1 km2: 34 m.
    assert bahr_mean_ice_thickness(1e6) == pytest.approx(34.0)
    # V = 0.034 * 10^1.375 km3 for 10 km2.
    assert bahr_mean_ice_thickness(1e7) == pytest.approx(0.034 * 10**1.375 * 1e9 / 1e7)
    assert bahr_mean_ice_thickness(0) == 0


@pytest.mark.parametrize("pixel_based_approach", [True, False])
def test_delta_h_from_glacier_outline(pixel_based_approach):
    """The outline path estimates the thickness with Bahr et al. (1997) and works
    with both approaches (it crashed with the default pixel_based_approach)."""
    if not hb.HAS_RASTERIO:
        return

    from hydrobricks.preprocessing.glacier_evolution_delta_h import (
        bahr_mean_ice_thickness,
    )

    catchment = _build_glacier_catchment()
    ge = hb.preprocessing.GlacierEvolutionDeltaH()
    glacier_df = ge.compute_initial_ice_thickness(
        catchment,
        glacier_outline=GLACIER_OUTLINE,
        pixel_based_approach=pixel_based_approach,
    )
    areas = glacier_df["glacier_area"].to_numpy().ravel()
    thicknesses = glacier_df["glacier_thickness"].to_numpy().ravel()
    total_area = areas.sum()
    expected = bahr_mean_ice_thickness(total_area)
    assert 50 < expected < 150  # ~100 m for the ~18 km2 of the Rhone glacier
    assert np.allclose(thicknesses[areas > 0], expected)

    ge.compute_lookup_table(catchment, nb_increments=20)
    lookup_area = ge.lookup_table_area
    lookup_volume = ge.lookup_table_volume
    assert not np.isnan(lookup_area).any()
    assert not np.isnan(lookup_volume).any()
    assert lookup_area[0].sum() == pytest.approx(total_area)
    assert lookup_volume[0].sum() == pytest.approx(total_area * expected, rel=1e-6)
    assert lookup_volume[-1].sum() == 0
    assert np.all(np.diff(lookup_volume.sum(axis=1)) <= 0)


def test_delta_h_single_elevation_band():
    """A glacier within a single band used to give NaN (zero elevation range) or an
    infinite scaling factor (the small-glacier curve is 0 at the top)."""
    hydro_units = hb.HydroUnits()
    hydro_units.load_from_csv(
        HYDRO_UNITS_SYNTH, column_elevation="elevation", column_area="area"
    )
    glacier_df = pd.DataFrame(
        [[1650.0, 2500.0, 20.0, 1]],
        columns=["elevation", "glacier_area", "glacier_thickness", "hydro_unit_id"],
    )
    ge = hb.preprocessing.GlacierEvolutionDeltaH(hydro_units)
    ge.compute_lookup_table(glacier_df=glacier_df, update_width=False, nb_increments=10)

    volume = ge.lookup_table_volume[:, 0]
    assert not np.isnan(ge.lookup_table_area).any()
    assert not np.isnan(volume).any()
    # The volume decreases by equal increments down to 0.
    assert volume[0] == pytest.approx(2500.0 * 20.0)
    assert np.allclose(np.diff(volume), -volume[0] / 10)


def _write_on_dem_grid(path, data):
    with hb.rasterio.open(CATCHMENT_DEM) as src:
        profile = src.profile
    profile.update(dtype="float32", count=1, nodata=None)
    with hb.rasterio.open(path, "w", **profile) as dst:
        dst.write(data.astype("float32"), 1)


def _thickness_change_rasters(tmp_path, new_band_floor=3000.0, nodata_cells=False):
    with hb.rasterio.open(CATCHMENT_DEM) as src:
        dem = src.read(1).astype(float)
    glacier = dem > 3000
    old = np.where(glacier, 50.0, 0.0)
    new = np.where(glacier & (dem >= new_band_floor), 40.0, 0.0)
    if nodata_cells:
        rows, cols = np.nonzero(glacier)
        new[rows[::10], cols[::10]] = -9999.0
    old_path = tmp_path / "old.tif"
    new_path = tmp_path / "new.tif"
    _write_on_dem_grid(old_path, old)
    _write_on_dem_grid(new_path, new)
    return old_path, new_path


def test_ice_thickness_change_negative_nodata(tmp_path):
    """A negative nodata value was clipped to 0 (ice-free) before being flagged."""
    if not hb.HAS_RASTERIO:
        return

    old_path, new_path = _thickness_change_rasters(tmp_path, nodata_cells=True)
    catchment = _build_glacier_catchment()
    change_df = hb.preprocessing.GlacierEvolutionDeltaH().compute_ice_thickness_change(
        catchment, old_path, new_path, nodata=-9999, smooth_window=None
    )

    # The nodata cells are ignored: every band thins by exactly 10 m.
    assert len(change_df) > 0
    assert np.allclose(change_df["glacier_thickness_new"], 40.0)
    assert np.allclose(change_df["glacier_thickness_diff"], -10.0)


def test_ice_thickness_change_extent(tmp_path):
    """'new' keeps the bands still glacierized, 'old' also the vanished ones."""
    if not hb.HAS_RASTERIO:
        return

    # The glacier vanishes below 3200 m.
    old_path, new_path = _thickness_change_rasters(tmp_path, new_band_floor=3200.0)
    catchment = _build_glacier_catchment()
    ge = hb.preprocessing.GlacierEvolutionDeltaH()

    df_new = ge.compute_ice_thickness_change(catchment, old_path, new_path)
    df_old = ge.compute_ice_thickness_change(
        catchment, old_path, new_path, extent="old"
    )

    assert df_new["elevation"].min() > 3200
    assert df_old["elevation"].min() < 3010
    assert len(df_old) > len(df_new)
    # The normalized elevation spans [0, 1] over the chosen extent.
    for df in (df_new, df_old):
        assert df["normalized_elevation"].min() == pytest.approx(0)
        assert df["normalized_elevation"].max() == pytest.approx(1)

    with pytest.raises(hb.ConfigurationError):
        ge.compute_ice_thickness_change(catchment, old_path, new_path, extent="x")


def test_glacier_table_csv_with_and_without_units_row(tmp_path):
    from hydrobricks.preprocessing.glacier_cover import (
        read_glacier_table,
        save_glacier_table,
    )

    table = read_glacier_table(GLACIER_PROFILE_SYNTH)
    assert list(table.columns) == [
        "elevation",
        "glacier_area",
        "glacier_thickness",
        "hydro_unit_id",
    ]

    # Saved with a units row, read back identical.
    path = tmp_path / "profile.csv"
    save_glacier_table(table, path)
    assert path.read_text().splitlines()[1] == "m,m2,m,-"
    pd.testing.assert_frame_equal(read_glacier_table(path), table)

    # Without the units row, the values are taken in the standard units.
    table.to_csv(tmp_path / "plain.csv", index=False)
    pd.testing.assert_frame_equal(read_glacier_table(tmp_path / "plain.csv"), table)


def test_glacier_table_units_are_converted(tmp_path):
    from hydrobricks.preprocessing.glacier_cover import read_glacier_table

    path = tmp_path / "profile_km.csv"
    path.write_text(
        "elevation,glacier_area,glacier_thickness,hydro_unit_id\n"
        "km,km2,m,-\n"
        "2.5,0.01,30,1\n"
    )
    table = read_glacier_table(path)
    assert table["elevation"].iloc[0] == pytest.approx(2500)
    assert table["glacier_area"].iloc[0] == pytest.approx(1e4)

    path.write_text("elevation,glacier_area\nm,mm/d\n2500,1\n")
    with pytest.raises(hb.DataError):
        read_glacier_table(path)


def test_glacier_table_with_unit_columns_is_deprecated():
    from hydrobricks.preprocessing.glacier_cover import flatten_glacier_table

    old = pd.DataFrame(
        [[1650.0, 0.0025, 1]],
        columns=[("elevation", "m"), ("glacier_area", "km2"), ("hydro_unit_id", "-")],
    )
    with pytest.warns(DeprecationWarning):
        table = flatten_glacier_table(old)
    assert list(table.columns) == ["elevation", "glacier_area", "hydro_unit_id"]
    assert table["glacier_area"].iloc[0] == pytest.approx(2500)


def test_glacier_profile_cache_key_unchanged_for_csv_files():
    # The lookup-table cache hashes the profile: for a profile read from a file, the
    # hashed text must stay what it was with (name, unit) columns, so that existing
    # caches are still hit.
    from hydrobricks.preprocessing.glacier_cover import (
        glacier_table_with_units,
        read_glacier_table,
    )

    before = pd.read_csv(GLACIER_PROFILE_SYNTH, header=[0, 1])
    before = before.drop(before[before[("glacier_area", "m2")] == 0].index)
    after = read_glacier_table(GLACIER_PROFILE_SYNTH)
    after = after.drop(after[after["glacier_area"] == 0].index)
    assert glacier_table_with_units(after).to_csv(index=False) == before.to_csv(
        index=False
    )
