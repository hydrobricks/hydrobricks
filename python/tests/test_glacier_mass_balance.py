import os.path
import tempfile
import types
import uuid
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import hydrobricks as hb
import hydrobricks.models as models
import hydrobricks.trainer as trainer
from hydrobricks._exceptions import ConfigurationError, DataError
from hydrobricks.evaluation import GlacierMassBalanceObservations

TEST_FILES_DIR = Path(
    os.path.dirname(os.path.realpath(__file__)),
    "..",
    "..",
    "tests",
    "files",
    "catchments",
)
GLETSCH_DIR = TEST_FILES_DIR / "ch_rhone_gletsch"
GLACIER_DIR = GLETSCH_DIR / "glaciers"
MB_WHOLE = GLACIER_DIR / "massbalance_fixdate.csv"
MB_BINS = GLACIER_DIR / "massbalance_fixdate_elevationbins.csv"

START_DATE = "2014-01-01"
END_DATE = "2018-12-31"


# --------------------------------------------------------------------------- #
# Loader tests (no model needed)
# --------------------------------------------------------------------------- #
def test_load_whole_glacier_annual():
    obs = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE, kind="whole", glacier_id="B43-03", balance_types=("annual",)
    )
    assert len(obs) > 0
    assert obs.granularity == "whole"
    # All annual targets, no elevation band, span ~ one hydrological year.
    t = obs.targets[0]
    assert t["balance_type"] == "annual"
    assert t["band_lo"] is None
    assert (t["t1"] - t["t0"]).days > 300


def test_periods_follow_hydrological_year_and_seasons():
    obs = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE,
        kind="whole",
        glacier_id="B43-03",
        balance_types=("annual", "winter", "summer"),
    )
    # Pick the three balances of one observation row (annual & winter share the
    # start date; summer starts at the winter end and ends with the annual).
    annual = next(t for t in obs.targets if t["balance_type"] == "annual")
    winter = next(
        t
        for t in obs.targets
        if t["balance_type"] == "winter" and t["t0"] == annual["t0"]
    )
    summer = next(
        t
        for t in obs.targets
        if t["balance_type"] == "summer" and t["t1"] == annual["t1"]
    )
    # Hydrological year starts in October, winter ends in spring, summer ends in fall.
    assert annual["t0"].month == 10
    assert annual["t1"].month == 9
    assert winter["t1"] == summer["t0"]


def test_mixed_date_formats_parse_correctly():
    # GLAMOS mixes yyyy-mm-dd and dd/mm/yyyy in the same column. October starts must
    # never be parsed as January (the dayfirst trap), and 1900+ rows use dd/mm/yyyy.
    obs = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE, kind="whole", glacier_id="B43-03", balance_types=("annual",)
    )
    assert all(t["t0"].month == 10 for t in obs.targets)
    assert any(t["t0"].year >= 1900 for t in obs.targets)


def test_load_elevation_bins():
    obs = GlacierMassBalanceObservations.from_glamos(
        MB_BINS, kind="elevationbins", balance_types=("annual",)
    )
    assert obs.granularity == "elevationbins"
    t = obs.targets[0]
    assert t["band_lo"] is not None
    assert t["band_hi"] > t["band_lo"]


def test_restrict_to_period():
    obs = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE,
        kind="whole",
        glacier_id="B43-03",
        balance_types=("annual",),
        start_date="2010-01-01",
        end_date="2020-12-31",
    )
    assert len(obs) > 0
    for t in obs.targets:
        assert t["t0"] >= pd.Timestamp("2010-01-01")
        assert t["t1"] <= pd.Timestamp("2020-12-31")


def test_unknown_glacier_id_raises():
    with pytest.raises(DataError):
        GlacierMassBalanceObservations.from_glamos(
            MB_WHOLE, kind="whole", glacier_id="does-not-exist"
        )


def test_invalid_kind_and_balance_type_raise():
    with pytest.raises(ConfigurationError):
        GlacierMassBalanceObservations.from_glamos(MB_WHOLE, kind="nonsense")
    with pytest.raises(ConfigurationError):
        GlacierMassBalanceObservations.from_glamos(
            MB_WHOLE, kind="whole", balance_types=("nonsense",)
        )


def test_from_csv_explicit_dates(tmp_path):
    """A generic (non-GLAMOS) CSV with explicit period columns loads correctly."""
    csv = tmp_path / "mb.csv"
    csv.write_text(
        "start,end,mb\n2015-10-01,2016-09-30,-500\n2016-10-01,2017-09-30,300\n"
    )
    obs = GlacierMassBalanceObservations.from_csv(
        csv, value_col="mb", date_start_col="start", date_end_col="end"
    )
    assert len(obs) == 2
    assert obs.targets[0]["t0"] == pd.Timestamp("2015-10-01")
    assert obs.targets[0]["t1"] == pd.Timestamp("2016-09-30")
    assert obs.values.tolist() == [-500.0, 300.0]


def test_from_csv_year_convention(tmp_path):
    """Periods can be derived from a year column with a hydrological-year start."""
    csv = tmp_path / "mb_year.csv"
    csv.write_text("year,mb\n2015,-0.5\n2016,0.3\n")
    obs = GlacierMassBalanceObservations.from_csv(
        csv,
        value_col="mb",
        year_col="year",
        hydro_year_start="October",
        value_unit="m_we",  # converted to mm w.e.
    )
    assert len(obs) == 2
    assert obs.targets[0]["t0"] == pd.Timestamp("2015-10-01")
    assert obs.targets[0]["t1"] == pd.Timestamp("2016-09-30")
    assert obs.values.tolist() == [-500.0, 300.0]


# --------------------------------------------------------------------------- #
# Model-based tests (a small static-glacier run, reused across tests)
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def glacier_run():
    """Set up and run a small static-glacier SOCONT model on the Rhone catchment."""
    pytest.importorskip("rasterio")
    work_dir = Path(tempfile.gettempdir()) / f"hb_mbtest_{uuid.uuid4().hex}"
    work_dir.mkdir(parents=True, exist_ok=True)

    catchment = hb.Catchment(
        GLETSCH_DIR / "outline.shp",
        land_cover_types=["open", "glacier"],
        land_cover_names=["open", "glacier"],
    )
    catchment.extract_dem(GLETSCH_DIR / "dem.tif")
    catchment.create_elevation_bands(method="equal_intervals", distance=200)

    ge = hb.preprocessing.GlacierEvolutionDeltaH()
    # compute_initial_ice_thickness initializes the glacier cover fractions by default
    # (initialize_cover=True), so no separate initialize_area_from_land_cover_change
    # call is needed (doing so would apply the glacier area twice).
    ge.compute_initial_ice_thickness(
        catchment, ice_thickness=GLACIER_DIR / "ice_thickness.tif"
    )

    model = models.Socont(
        soil_storage_nb=2,
        surface_runoff="linear_storage",
        record_all=True,
        land_cover_types=["open", "glacier"],
        land_cover_names=["open", "glacier"],
    )
    params = model.generate_parameters()
    params.set_values(
        {
            "A": 458,
            "a_snow": 4,
            "a_ice": 8,
            "k_slow_1": 0.9,
            "k_slow_2": 0.8,
            "k_quick": 1,
            "percol": 9.8,
            "k_snow": 0.1,
            "k_ice": 0.5,
        }
    )

    forcing = hb.Forcing(catchment.hydro_units)
    forcing.load_station_data_from_csv(
        GLETSCH_DIR / "meteo.csv",
        column_time="date",
        time_format="%d/%m/%Y",
        content={"precipitation": "precip(mm/day)", "temperature": "temp(C)"},
    )
    forcing.spatialize_from_station_data(
        variable="temperature", ref_elevation=2702, gradient=-0.6
    )
    forcing.spatialize_from_station_data(
        variable="precipitation", ref_elevation=2702, gradient=0.05
    )
    forcing.compute_pet(method="Oudin", use=["t", "lat"], lat=46.6)

    model.setup(
        spatial_structure=catchment.hydro_units,
        output_path=str(work_dir),
        start_date=START_DATE,
        end_date=END_DATE,
    )
    model.run(parameters=params, forcing=forcing)
    return model, params, forcing, catchment


def test_in_memory_accessor_matches_netcdf(glacier_run):
    """The in-memory glacier series equal the ones read back from netCDF."""
    model, _, _, _ = glacier_run
    work_dir = Path(tempfile.gettempdir()) / f"hb_mbdump_{uuid.uuid4().hex}"
    work_dir.mkdir(parents=True, exist_ok=True)
    model.dump_outputs(str(work_dir))
    results = hb.Results(str(work_dir) + "/results.nc")

    for label in ("glacier:melt:output", "glacier_snowpack:snow_content"):
        mem = model.get_recorded_hydro_unit_values(label)
        nc = results.get_hydro_units_values(label)
        assert mem.shape == nc.shape  # (units, time)
        assert np.allclose(np.nan_to_num(mem), np.nan_to_num(nc), atol=1e-9)


def test_recorded_time_axis_length(glacier_run):
    model, _, _, _ = glacier_run
    time = model.get_recorded_time()
    melt = model.get_recorded_hydro_unit_values("glacier:melt:output")
    assert len(time) == melt.shape[1]


def test_simulated_mass_balance_tracks_observations(glacier_run):
    """The simulated whole-glacier mass balance correlates with the observations."""
    model, _, _, _ = glacier_run
    obs = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE,
        kind="whole",
        glacier_id="B43-03",
        balance_types=("annual", "winter", "summer"),
        start_date=START_DATE,
        end_date=END_DATE,
    )
    sim = obs.simulated(model)
    assert sim.shape == (len(obs),)
    mask = np.isfinite(sim)
    assert mask.sum() >= 3
    # Winter balances are positive (accumulation), summer balances negative.
    winter = np.array(
        [s for t, s in zip(obs.targets, sim) if t["balance_type"] == "winter"]
    )
    summer = np.array(
        [s for t, s in zip(obs.targets, sim) if t["balance_type"] == "summer"]
    )
    assert np.nanmean(winter) > 0 > np.nanmean(summer)
    # The seasonal/annual signal should track the observations.
    corr = np.corrcoef(obs.values[mask], sim[mask])[0, 1]
    assert corr > 0.7


class _StubModel:
    """Minimal model exposing what ``simulated()`` reads, with known series.

    Reproduces the two area conventions of the recorded output: a brick *state*
    (``snow_content``) is a depth over its own land-cover area, while a process
    *output* (``melt:output``) is a flux already scaled to the whole sub-basin
    (unit area / basin area * land-cover fraction).
    """

    land_cover_names = ["open", "glacier"]
    land_cover_types = ["open", "glacier"]

    def __init__(self, time, areas, fractions, snow, melt_over_glacier):
        self._time = time
        self._areas = np.asarray(areas, dtype=float)
        self._fractions = np.asarray(fractions, dtype=float)
        self._snow = np.asarray(snow, dtype=float)
        # Convert the per-glacier-area melt into the basin-normalized flux the
        # engine actually records.
        cover_area = self._fractions * self._areas[:, None]
        self._melt = np.asarray(melt_over_glacier, dtype=float) * (
            cover_area / self._areas.sum()
        )
        ids = np.arange(1, len(self._areas) + 1)
        self.spatial_structure = hb.HydroUnits(
            data=pd.DataFrame(
                {
                    "id": ids,
                    "area": self._areas,
                    "elevation": 2500.0 + 100.0 * np.arange(len(ids)),
                }
            )
        )

    def get_recorded_time(self):
        return self._time

    def get_recorded_hydro_unit_areas(self):
        return self._areas

    def get_recorded_hydro_unit_ids(self):
        return np.arange(1, len(self._areas) + 1)

    def get_recorded_hydro_unit_fractions(self, label):
        return self._fractions

    def get_recorded_hydro_unit_values(self, label):
        if label.endswith("snow_content"):
            return self._snow
        if label.endswith("melt:output"):
            return self._melt
        raise KeyError(label)


def test_simulated_rescales_the_basin_normalized_ice_melt():
    """The ice-melt flux is converted back to the glacier area before subtraction.

    Process outputs are recorded as depths over the whole sub-basin, snowpack
    states as depths over their land-cover area. Subtracting them as-is silently
    under-counts the ablation by the flux area fraction (one to two orders of
    magnitude on a partly glacierized band), leaving a balance driven by the
    snowpack change alone.
    """
    time = pd.date_range("2014-01-01", "2014-12-31", freq="D")
    n = len(time)
    areas = np.array([1.0e6, 3.0e6])  # 4 km2 basin
    fractions = np.tile(np.array([[0.1], [0.5]]), (1, n))  # 1.6 km2 of glacier

    # Snowpack: 1000 mm w.e. on both units, fully melted out by mid-year.
    snow = np.tile(np.linspace(1000.0, 0.0, n), (2, 1))
    # Ice melt: a constant 10 mm/d over the glacier area of each unit.
    melt_over_glacier = np.full((2, n), 10.0)

    model = _StubModel(time, areas, fractions, snow, melt_over_glacier)
    obs = GlacierMassBalanceObservations()
    obs.targets = [
        {
            "t0": pd.Timestamp("2014-01-01"),
            "t1": pd.Timestamp("2014-12-31"),
            "value": 0.0,
            "balance_type": "annual",
            "band_lo": None,
            "band_hi": None,
        }
    ]

    # B = dS - sum(ice melt) = -1000 - 10 * (n - 1), identical on both units and
    # therefore unchanged by the area weighting.
    expected = -1000.0 - 10.0 * (n - 1)
    assert obs.simulated(model)[0] == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("mechanism", ["action", "process"])
def test_snow_to_ice_transformation_is_not_a_loss(glacier_run, mechanism):
    """Snow turned into ice stays on the glacier and must not lower the balance.

    With a finite ice storage and no glacier evolution, the surface balance equals
    the change of the glacier water stock ``Δ(snow + ice)`` exactly. The snow→ice
    transfer empties the snowpack into the ice, so it has to be added back to the
    flux-based balance (``ΔS − Σ M_ice``), for both the action (whole snowpack moved
    on a fixed date) and the continuous transformation process.
    """
    _, _, forcing, catchment = glacier_run

    kwargs = {}
    if mechanism == "process":
        kwargs["snow_ice_transformation"] = "transform:snow_ice_constant"
    model = models.Socont(
        soil_storage_nb=2,
        surface_runoff="linear_storage",
        record_all=True,
        land_cover_types=["open", "glacier"],
        land_cover_names=["open", "glacier"],
        glacier_infinite_storage=False,
        **kwargs,
    )
    run_params = model.generate_parameters()
    run_params.set_values(
        {
            "A": 458,
            "a_snow": 4,
            "a_ice": 8,
            "k_snow": 0.1,
            "k_slow_1": 0.9,
            "k_slow_2": 0.8,
            "k_quick": 1,
            "percol": 9.8,
            "k_ice": 0.5,
        }
    )
    if mechanism == "process":
        run_params.set_values({"snow_ice_rate": 2.0})

    work_dir = Path(tempfile.gettempdir()) / f"hb_mbs2i_{uuid.uuid4().hex}"
    work_dir.mkdir(parents=True, exist_ok=True)
    model.setup(
        spatial_structure=catchment.hydro_units,
        output_path=str(work_dir),
        start_date=START_DATE,
        end_date=END_DATE,
    )
    if mechanism == "action":
        # Default date (September 30): the last day of the hydrological year.
        model.add_action(hb.actions.ActionGlacierSnowToIceTransformation())
    model.run(parameters=run_params, forcing=forcing)

    obs = GlacierMassBalanceObservations()
    obs.targets = [
        {
            "t0": pd.Timestamp(f"{year}-10-01"),
            "t1": pd.Timestamp(f"{year + 1}-09-30"),
            "value": 0.0,
            "balance_type": "annual",
            "band_lo": None,
            "band_hi": None,
        }
        for year in (2014, 2015, 2016, 2017)
    ]
    simulated = obs.simulated(model)

    # Reference: change of the glacier water stock, area-weighted over the units.
    snow = np.nan_to_num(
        model.get_recorded_hydro_unit_values("glacier_snowpack:snow_content")
    )
    ice = np.nan_to_num(model.get_recorded_hydro_unit_values("glacier:ice_content"))
    area = (
        np.nan_to_num(model.get_recorded_hydro_unit_fractions("glacier"))
        * model.get_recorded_hydro_unit_areas()[:, None]
    )
    time = model.get_recorded_time()
    expected = []
    for target in obs.targets:
        i0, i1 = time.get_loc(target["t0"]), time.get_loc(target["t1"])
        stock_change = (snow[:, i1] + ice[:, i1]) - (snow[:, i0] + ice[:, i0])
        weight = area[:, i0]
        keep = weight > 0
        expected.append(np.sum(stock_change[keep] * weight[keep]) / weight[keep].sum())

    assert np.all(np.isfinite(simulated))
    np.testing.assert_allclose(simulated, expected, rtol=1e-6, atol=1e-6)


def test_per_band_mass_balance_runs(glacier_run):
    model, _, _, _ = glacier_run
    obs = GlacierMassBalanceObservations.from_glamos(
        MB_BINS,
        kind="elevationbins",
        balance_types=("annual",),
        start_date=START_DATE,
        end_date=END_DATE,
    )
    sim = obs.simulated(model)
    assert sim.shape == (len(obs),)
    assert np.isfinite(sim).sum() > 0


def _load_discharge():
    """Load the Gletsch discharge, restricted to the test period."""
    obs = hb.DischargeObservations(START_DATE, END_DATE)
    obs.load_from_csv(
        GLETSCH_DIR / "discharge.csv",
        column_time="Date",
        time_format="%d/%m/%Y",
        content={"discharge": "Discharge (mm/d)"},
    )
    return obs


@pytest.mark.parametrize("mode", ["objective", "constraint"])
def test_calibration_with_glacier_mb_runs(glacier_run, mode):
    """A small calibration with a glacier mass-balance term runs end-to-end."""
    pytest.importorskip("spotpy")
    model, params, forcing, _ = glacier_run
    params.allow_changing = ["a_snow", "a_ice"]
    obs = _load_discharge()

    kwargs = {"mode": mode}
    if mode == "constraint":
        kwargs["tolerance"] = 5000.0
    mb = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE, kind="whole", glacier_id="B43-03", balance_types=("annual",), **kwargs
    )

    spot_setup = trainer.SpotpySetup(
        model,
        params,
        forcing,
        obs,
        warmup=180,
        obj_func="kge_2012",
        extra_observations=[mb],
        combine="weighted",
    )
    # The targets were restricted to the post-warmup simulation period.
    assert sum(spot_setup._extra_lengths) > 0
    sampler = trainer.calibrate(spot_setup, "sceua", 12, dbformat="ram")
    results = sampler.getdata()
    assert len(results) > 0
    # At least one behavioural run was found (finite objective).
    assert np.isfinite(results["like1"]).any()


def test_pareto_objective_returns_vector(glacier_run):
    """combine='pareto' yields a [discharge, mass_balance] objective vector."""
    model, params, forcing, _ = glacier_run
    obs = _load_discharge()
    mb = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE, kind="whole", glacier_id="B43-03", balance_types=("annual",)
    )
    spot_setup = trainer.SpotpySetup(
        model,
        params,
        forcing,
        obs,
        warmup=180,
        obj_func="kge_2012",
        extra_observations=[mb],
        combine="pareto",
    )
    # A rejected run still returns a consistent-length objective vector.
    worst = spot_setup._worst_score()
    assert isinstance(worst, list) and len(worst) == 2

    # A real evaluation returns the [discharge, mass_balance] objective vector.
    # spotpy hands simulation() an object exposing .name/.random; build one here.
    pars = spot_setup.parameters()
    x = types.SimpleNamespace(name=list(pars["name"]), random=list(pars["random"]))
    sim = spot_setup.simulation(x)
    like = spot_setup.objectivefunction(sim, spot_setup.evaluation(), x)
    assert isinstance(like, list) and len(like) == 2
    assert all(np.isfinite(v) for v in like)


def test_from_glamos_by_type_splits_and_distributes_weight():
    """One signal per balance type, weights following the requested shares."""
    signals = GlacierMassBalanceObservations.from_glamos_by_type(
        MB_WHOLE,
        kind="whole",
        glacier_id="B43-03",
        start_date=START_DATE,
        end_date=END_DATE,
        total_weight=0.5,
        weight_shares={"annual": 2.0, "winter": 1.0, "summer": 1.0},
    )
    assert [sig.balance_type for sig in signals] == ["annual", "winter", "summer"]
    assert all(len(sig) > 0 for sig in signals)
    assert sum(sig.weight for sig in signals) == pytest.approx(0.5)
    assert signals[0].weight == pytest.approx(2 * signals[1].weight)
    # Each signal holds a single type, so it can label itself.
    assert signals[1].balance_types == ("winter",)
    assert "winter" in signals[1].name


def test_from_glamos_by_type_renormalizes_over_available_types():
    """Shares are renormalized so the total weight is kept whatever is available."""
    signals = GlacierMassBalanceObservations.from_glamos_by_type(
        MB_WHOLE,
        kind="whole",
        glacier_id="B43-03",
        balance_types=("annual", "winter"),
        start_date=START_DATE,
        end_date=END_DATE,
        total_weight=0.5,
        weight_shares={"annual": 2.0, "winter": 1.0},
    )
    assert [sig.balance_type for sig in signals] == ["annual", "winter"]
    assert sum(sig.weight for sig in signals) == pytest.approx(0.5)
    assert signals[0].weight == pytest.approx(1 / 3)

    # An annual-only source gets the whole weight rather than a third of it.
    only = GlacierMassBalanceObservations.from_glamos_by_type(
        MB_WHOLE,
        kind="whole",
        glacier_id="B43-03",
        balance_types=("annual",),
        start_date=START_DATE,
        end_date=END_DATE,
        total_weight=0.5,
    )
    assert len(only) == 1
    assert only[0].weight == pytest.approx(0.5)


def test_from_glamos_by_type_skips_missing_types():
    """A type with no usable row is skipped, not returned as an empty signal."""
    # Only the summer 1900 balance falls fully inside this window.
    signals = GlacierMassBalanceObservations.from_glamos_by_type(
        MB_WHOLE,
        kind="whole",
        glacier_id="B43-03",
        start_date="1900-01-01",
        end_date="1901-01-01",
        total_weight=0.5,
    )
    assert [sig.balance_type for sig in signals] == ["summer"]
    assert signals[0].weight == pytest.approx(0.5)


def test_from_glamos_by_type_without_any_type_raises():
    """No balance type at all is an error, not an empty list."""
    with pytest.raises(DataError, match="None of the balance types"):
        GlacierMassBalanceObservations.from_glamos_by_type(
            MB_WHOLE,
            kind="whole",
            glacier_id="B43-03",
            start_date="1800-01-01",
            end_date="1801-01-01",
        )


def test_pooled_signal_has_no_single_balance_type():
    """from_glamos keeps pooling; balance_type is None, balance_types lists them."""
    pooled = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE,
        kind="whole",
        glacier_id="B43-03",
        balance_types=("annual", "winter", "summer"),
        start_date=START_DATE,
        end_date=END_DATE,
    )
    assert pooled.balance_type is None
    assert pooled.balance_types == ("annual", "winter", "summer")


def test_n_objectives_matches_the_objective_vector(glacier_run):
    """SpotpySetup.n_objectives is the length objectivefunction returns."""
    pytest.importorskip("spotpy")
    model, params, forcing, _ = glacier_run
    obs = _load_discharge()
    signals = GlacierMassBalanceObservations.from_glamos_by_type(
        MB_WHOLE, kind="whole", glacier_id="B43-03", total_weight=0.5
    )
    weighted = trainer.SpotpySetup(
        model,
        params,
        forcing,
        obs,
        warmup=180,
        obj_func="kge_2012",
        extra_observations=signals,
        combine="weighted",
    )
    assert weighted.n_objectives == 1

    pareto = trainer.SpotpySetup(
        model,
        params,
        forcing,
        obs,
        warmup=180,
        obj_func="kge_2012",
        extra_observations=signals,
        combine="pareto",
    )
    assert pareto.n_objectives == 1 + len(signals)
    assert len(pareto._worst_score()) == pareto.n_objectives
    pars = pareto.parameters()
    x = types.SimpleNamespace(name=list(pars["name"]), random=list(pars["random"]))
    like = pareto.objectivefunction(pareto.simulation(x), pareto.evaluation(), x)
    assert len(like) == pareto.n_objectives


def test_split_balance_types_are_scored_separately(glacier_run):
    """One signal per balance type gives one objective component per type."""
    pytest.importorskip("spotpy")
    model, params, forcing, _ = glacier_run
    obs = _load_discharge()
    balance_types = ("annual", "winter", "summer")
    signals = [
        GlacierMassBalanceObservations.from_glamos(
            MB_WHOLE,
            kind="whole",
            glacier_id="B43-03",
            balance_types=(bt,),
            weight=0.5 / len(balance_types),
        )
        for bt in balance_types
    ]
    spot_setup = trainer.SpotpySetup(
        model,
        params,
        forcing,
        obs,
        warmup=180,
        obj_func="kge_2012",
        extra_observations=signals,
        combine="pareto",
    )
    # Each signal keeps its own length, and contributes its own Pareto component.
    assert len(spot_setup._extra_lengths) == len(balance_types)
    assert all(length > 0 for length in spot_setup._extra_lengths)
    assert len(spot_setup._worst_score()) == 1 + len(balance_types)

    pars = spot_setup.parameters()
    x = types.SimpleNamespace(name=list(pars["name"]), random=list(pars["random"]))
    like = spot_setup.objectivefunction(
        spot_setup.simulation(x), spot_setup.evaluation(), x
    )
    assert len(like) == 1 + len(balance_types)
    assert all(np.isfinite(v) for v in like)


def test_annual_only_signal_still_works(glacier_run):
    """A source providing the annual balance alone needs no seasonal signals."""
    pytest.importorskip("spotpy")
    model, params, forcing, _ = glacier_run
    obs = _load_discharge()
    mb = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE, kind="whole", glacier_id="B43-03", balance_types=("annual",)
    )
    spot_setup = trainer.SpotpySetup(
        model,
        params,
        forcing,
        obs,
        warmup=180,
        obj_func="kge_2012",
        extra_observations=[mb],
        combine="weighted",
    )
    assert spot_setup._extra_lengths == [len(mb)]
    pars = spot_setup.parameters()
    x = types.SimpleNamespace(name=list(pars["name"]), random=list(pars["random"]))
    like = spot_setup.objectivefunction(
        spot_setup.simulation(x), spot_setup.evaluation(), x
    )
    assert np.isfinite(like)


def test_empty_extra_observation_is_rejected(glacier_run):
    """An unscorable (empty) signal fails loudly instead of rejecting every run.

    A balance type the source does not report loads as an empty signal. Left in
    place it would make ``objectivefunction`` return the rejection penalty for
    every parameter set, which looks like a calibration that finds nothing.
    """
    pytest.importorskip("spotpy")
    model, params, forcing, _ = glacier_run
    obs = _load_discharge()
    mb = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE, kind="whole", glacier_id="B43-03", balance_types=("annual",)
    )
    empty = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE,
        kind="whole",
        glacier_id="B43-03",
        balance_types=("annual",),
        start_date="1900-01-01",
        end_date="1901-01-01",
    )
    assert len(empty) == 0
    with pytest.raises(DataError, match="no value in the post-warmup"):
        trainer.SpotpySetup(
            model,
            params,
            forcing,
            obs,
            warmup=180,
            obj_func="kge_2012",
            extra_observations=[mb, empty],
        )


def _make_glacier_model(catchment, record_all):
    """Build and set up a 2-cover (open/glacier) Socont on the Gletsch catchment."""
    model = models.Socont(
        soil_storage_nb=2,
        surface_runoff="linear_storage",
        record_all=record_all,
        land_cover_types=["open", "glacier"],
        land_cover_names=["open", "glacier"],
    )
    return model


def test_recording_required(glacier_run):
    """Without record_all nor configure_recording, the needed series are missing."""
    pytest.importorskip("spotpy")
    _, params, forcing, catchment = glacier_run

    model = _make_glacier_model(catchment, record_all=False)
    work_dir = Path(tempfile.gettempdir()) / f"hb_norec_{uuid.uuid4().hex}"
    work_dir.mkdir(parents=True, exist_ok=True)
    model.setup(
        spatial_structure=catchment.hydro_units,
        output_path=str(work_dir),
        start_date=START_DATE,
        end_date=END_DATE,
    )
    obs = _load_discharge()
    mb = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE, kind="whole", glacier_id="B43-03", balance_types=("annual",)
    )

    with pytest.raises(ConfigurationError, match="record_all"):
        trainer.SpotpySetup(
            model, params, forcing, obs, warmup=180, extra_observations=[mb]
        )


def test_configure_recording_replaces_record_all(glacier_run):
    """configure_recording() lets the calibration run without record_all=True."""
    pytest.importorskip("spotpy")
    _, params, forcing, catchment = glacier_run
    params.allow_changing = ["a_snow", "a_ice"]

    model = _make_glacier_model(catchment, record_all=False)
    mb = GlacierMassBalanceObservations.from_glamos(
        MB_WHOLE, kind="whole", glacier_id="B43-03", balance_types=("annual",)
    )
    # Target only the series the mass balance needs, instead of record_all.
    mb.configure_recording(model)

    work_dir = Path(tempfile.gettempdir()) / f"hb_selrec_{uuid.uuid4().hex}"
    work_dir.mkdir(parents=True, exist_ok=True)
    model.setup(
        spatial_structure=catchment.hydro_units,
        output_path=str(work_dir),
        start_date=START_DATE,
        end_date=END_DATE,
    )
    obs = _load_discharge()

    # Only the requested series are recorded (record_all would log many more).
    labels = set(model.get_recorded_labels())
    assert "glacier:melt:output" in labels
    assert "glacier_snowpack:snow_content" in labels

    spot_setup = trainer.SpotpySetup(
        model,
        params,
        forcing,
        obs,
        warmup=180,
        obj_func="kge_2012",
        extra_observations=[mb],
    )
    assert sum(spot_setup._extra_lengths) > 0
    sampler = trainer.calibrate(spot_setup, "sceua", 12, dbformat="ram")
    assert len(sampler.getdata()) > 0
