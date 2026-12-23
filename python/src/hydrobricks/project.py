"""Load a ready-to-run model setup from a declarative YAML project file.

A *project file* describes the canonical station-CSV, elevation-band workflow as
data: which model to build, where the hydro units / meteo / discharge files are,
how to spatialize the forcing, the modelling periods and the parameter values.
:func:`load_project` validates the whole file up front (reporting every problem
at once, with file and column checks) and returns the wired-up objects — the
same ones the step-by-step API produces — so anything the file does not cover
can still be done in Python on the returned :class:`Project`.

Example project file::

    model:
      name: socont
      options:
        soil_storage_nb: 2
        surface_runoff: linear_storage

    hydro_units:
      file: hydro_units.csv

    forcing:
      file: meteo.csv
      time: {column: date, format: "%d/%m/%Y"}
      columns:
        precipitation: precip(mm/day)
        temperature: temp(C)
      ref_elevation: 1253
      precipitation: {correction_factor: 0.75, gradient: 0.05}
      pet: {method: Oudin, lat: 47.3}

    observations:
      file: discharge.csv
      time: {column: Date, format: "%d/%m/%Y"}
      column: Discharge (mm/d)

    periods:
      calibration: [1981-01-01, 2000-12-31]
      validation: [2001-01-01, 2020-12-31]
      spinup: 2y

    parameters:
      A: 458
      a_snow: 2

    calibration:
      algorithm: dds
      repetitions: 300
      objective: kge_2012
      transform: power(0.2)
      parameters: [a_snow, A]
      database: csv          # optional: keep every sampled set (see below)

The optional ``calibration`` section declares how to optimize the parameters
(see :meth:`Project.calibrate`); ``observations`` and a calibration period are
then required. The algorithm defaults to ``dds`` (Dynamically Dimensioned
Search), the best and most consistent of the SPOTPY algorithms on Socont and
HBV-96. Only the best set is kept by default; ``database`` writes every
sampled set and its objective value to ``<output>/calibration.<format>``
(``csv``, ``sql`` or ``hdf5``), which is what a convergence analysis needs::

    calibration:
      database:
        format: csv
        path: sampled/runs         # default: <output>/calibration
        save_simulations: false    # default: the series are NOT kept

``save_simulations`` stores the whole simulated series of every iteration —
one column per time step, per repetition — so it is off unless asked for.

Several parameter sets usually fit the observations almost as well as the best
one. The optional ``ensemble`` section keeps them, and runs them all, so the
simulation comes with a parameter uncertainty band (see
:mod:`hydrobricks.ensemble`)::

    calibration:
      algorithm: mc            # a sampler that explores, not one that converges
      repetitions: 5000
      objective: kge_2012
      parameters: [a_snow, A, k_quick]

    ensemble:
      threshold: 0.7           # keep every set scoring at least 0.7 (GLUE)
      keep: 50                 # at most this many, the best ones
      dedup_tol: 0.01          # drop sets repeating another within 1 % of the range
      file: parameter_sets.csv # written after the calibration, read back to run
      metrics: [kge_2012, nse] # scored per set, per period
      quantiles: [0.05, 0.5, 0.95]
      workers: 4               # sets run at the same time (one model each)
      plot: true               # band_<period>.png, needs matplotlib

:meth:`Project.calibrate` then writes the retained sets to ``file`` (a plain
CSV, one row per set) and :meth:`Project.run_ensemble` runs the model once per
set, writing the series, the band and the per-set scores under
``<output>/ensemble/``. A section with a ``file`` but no selection key runs the
sets of an existing file, wherever they come from::

    ensemble:
      file: parameter_sets.csv

The best 50 sets of a converging optimizer (``dds``, ``sceua``) are variations
of one solution and their band is meaningless; sample with ``mc``, ``lhs`` or
``dream`` and select on a threshold.

``calibration.options`` carries the algorithm's own settings, forwarded to its
SPOTPY ``sample()`` — DDS's ``trials``, SCE-UA's ``ngs`` (number of complexes),
``kstop``, ``pcento`` and ``peps``, and so on::

    calibration:
      algorithm: sceua
      repetitions: 5000
      options: {ngs: 8, kstop: 20}

They matter more than they look: with the default ``ngs`` of 20 and 11
parameters, SCE-UA spends 20 x (2 x 11 + 1) = 460 runs on its initial population
before any evolution, and it stops once the next loop would not fit in the
budget — so it uses well under the repetitions it is given. DDS needs no
setting: it spends the whole budget.

The forcing can also come from gridded netCDF data — per variable, mixable
with the station CSV — using a ``gridded`` section (the hydro units then need
a ``unit_ids_raster`` to aggregate the grid cells, and optionally an
``outline`` + ``dem`` to derive elevation gradients from the data)::

    hydro_units:
      file: hydro_units.csv
      unit_ids_raster: unit_ids.tif

    forcing:
      gridded:
        precipitation:
          path: RhiresD_v2.0_swiss.lv95
          file_pattern: "RhiresD_*.nc"
          var_name: RhiresD
          data_crs: 2056
          dim_x: E
          dim_y: N

A radiation-driven snow melt (e.g. ``melt:temperature_index``, the default of
PREVAH-UniBE) needs a potential clear-sky radiation forcing. It can be computed
from the catchment DEM (the hydro units then need an ``outline`` + ``dem`` and
either a ``discretization`` or a ``unit_ids_raster``), once per day of the year,
and is cached with the other preprocessing results::

    forcing:
      radiation:
        resolution: 100            # optional: grid [m], default the DEM's
        with_cast_shadows: true    # optional (default true)

A radiation series of your own can instead be given as any other variable
(``solar_radiation`` in ``columns``, ``gridded`` or ``spatialized``).

Land covers beyond the single default soil cover are declared on the model
(the ``land_cover_types`` / ``land_cover_names`` options); the data they are
initialized from goes in ``hydro_units.land_covers``. A glacier extent (an
outline shapefile or an ice-thickness raster) sets the glacier fraction of every
hydro unit, optionally split at the equilibrium line altitude into ice (below)
and firn (above), the PREVAH-style two-cover setup::

    model:
      name: socont
      options:
        land_cover_types: [ground, glacier]
        land_cover_names: [ground, glacier]

    hydro_units:
      discretization: {method: equal_intervals, distance: 100}
      outline: catchment.shp
      dem: dem.tif
      land_covers:
        glacier: {outline: glaciers.shp}    # or ice_thickness: thickness.tif

A model that declares no glacier cover ignores the glacier source (the
glacierized area stays in the soil cover), so one catchment section serves every
model of a comparison.

PREVAH-UniBE parameterizes its covers from PREVAH's cover class tables (monthly
interception, vegetation cover, albedo and rooting depth) and from a soil map. The
optional ``prevah`` section applies them: each cover stands for the PREVAH class it
is named after (``pasture``, ``coniferous_forest``, ...) or the one given in
``cover_classes``, and the hydro unit columns holding the soil give each cover's
monthly field capacity per unit (which needs a soil store per cover, the
``share_soil: false`` option, when there are several soil covers)::

    model:
      name: prevah_unibe
      options:
        land_cover_names: [coniferous_forest, pasture, open]
        land_cover_types: [forest, open, open]
        share_soil: false

    hydro_units:
      file: hydro_units.csv
      columns: {awc: awc, soil_depth: soil_depth}
      columns_areas:
        coniferous_forest: area_coniferous_forest
        pasture: area_pasture
        open: area_open

    prevah:
      cover_classes: {open: alpine_meadow}   # covers not named after a class
      available_water_content: awc           # [Vol-%], a hydro unit property
      soil_depth: soil_depth                 # [m], optional

The lateral processes (e.g. the snow redistribution) need to know how the hydro
units drain into each other, and the per-unit slope. Both come from the
preprocessing: the connectivity table produced by
``Catchment.calculate_connectivity`` is declared as
``hydro_units.connectivity``, and the slope is always part of the hydro units
(computed at discretization, and read back from a hydro units CSV)::

    hydro_units:
      file: hydro_units.csv
      unit_ids_raster: unit_ids.tif
      connectivity: connectivity.csv

A glacier evolution can be replayed during the simulation from a precomputed
lookup table (``GlacierEvolutionDeltaH`` / ``GlacierEvolutionAreaScaling``, see
the preprocessing examples), through the optional ``actions`` section::

    actions:
      glacier_evolution:
        method: delta_h            # or 'area_scaling'
        lookup_tables: glacier/    # the directory holding the two lookup CSVs
        land_cover: glacier        # default: 'glacier'
        update_month: October      # default: 'October'

The snow left on a glacier can be turned into ice in two ways. Continuously,
by a process of the glacier snowpack (the ``snow_ice_transformation`` model
option: ``transform:snow_ice_constant`` or ``transform:snow_ice_swat``, with
their parameters in the parameter set), or once a year, at the end of the
accumulation season, by the ``snow_to_ice`` action, which moves the whole
remaining snowpack into the ice::

    model:
      name: socont
      options:
        glacier_infinite_storage: false
        snow_ice_transformation: transform:snow_ice_swat   # continuous

    actions:
      snow_to_ice:                 # yearly ('snow_to_ice: true' for the defaults)
        land_cover: glacier        # or a list; default: 'glacier'
        update_month: September    # default: 'September'
        update_day: 30             # default: 30

The action needs a finite ice storage (``glacier_infinite_storage: false``).

The model can also be a custom structure declared as data (see
:class:`~hydrobricks.models.custom.CustomModel`): use
``model: {structure: my_structure.yaml}`` instead of a pre-built ``name``.

Relative paths are resolved against the project file location. For anything
beyond these canonical cases (custom calibration logic, land cover changes)
use the Python API, starting from the objects returned by
:func:`load_project`.
"""

from __future__ import annotations

import difflib
import inspect
import logging
import numbers
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from hydrobricks._exceptions import (
    ConfigurationError,
    DependencyError,
    HydroBricksError,
)
from hydrobricks.evaluation.discharge import DischargeObservations
from hydrobricks.forcing import Forcing
from hydrobricks.hydro_units import HydroUnits
from hydrobricks.models.model import Model
from hydrobricks.parameters import Parameter, ParameterSet
from hydrobricks.periods import Period, Periods

logger = logging.getLogger(__name__)

_TOP_LEVEL_KEYS = {
    "model",
    "hydro_units",
    "subbasins",
    "forcing",
    "observations",
    "periods",
    "parameters",
    "data_parameters",
    "actions",
    "calibration",
    "ensemble",
    "prevah",
    "output",
    "cache",
}
_REQUIRED_TOP_LEVEL_KEYS = ("model", "hydro_units", "forcing", "periods")


def _model_registry() -> dict[str, type[Model]]:
    """The available model classes, keyed by normalized name (e.g. 'socont')."""
    import hydrobricks.models as models

    registry = {}
    for attr in models.__all__:
        obj = getattr(models, attr)
        # Abstract bases (e.g. HBV, refined by HBV96) cannot be instantiated.
        if (
            isinstance(obj, type)
            and issubclass(obj, Model)
            and obj is not Model
            and not inspect.isabstract(obj)
            and getattr(obj, "registrable", True)
        ):
            registry[attr.lower()] = obj
    return registry


@dataclass
class Project:
    """The wired-up objects built from a project file by :func:`load_project`.

    Attributes
    ----------
    model
        The model instance, already ``setup()`` over the full simulation span
        (with the project spin-up). Call :meth:`run` or ``model.run(...)``.
    forcing
        The :class:`~hydrobricks.forcing.Forcing` with its spatialization
        operations defined (applied lazily at run time).
    parameters
        The generated :class:`~hydrobricks.parameters.ParameterSet`, with the
        values from the project file applied. If the file does not value every
        parameter, set the remaining ones before running.
    observations
        The loaded observed discharge (the primary gauge: the first entry of the
        ``observations`` section), or ``None`` when the project file has no
        ``observations`` section.
    gauges
        The additional gauges declared in the ``observations`` section (a list,
        empty without a river network); passed as extra signals to
        :meth:`calibrate`.
    periods
        The :class:`~hydrobricks.periods.Periods` (calibration / validation /
        simulation and spin-up policy) declared in the project file.
    config
        The raw configuration mapping the project was built from.
    path
        The project file path, or ``None`` when built from a dict.
    output_dir
        The resolved output directory the model writes to.
    hydro_units
        The :class:`~hydrobricks.hydro_units.HydroUnits` (loaded or delineated).
    catchment
        The :class:`~hydrobricks.catchment.Catchment`, when the project
        declares an ``outline``/``dem``; otherwise ``None``.
    calibration
        The validated ``calibration`` section (algorithm, repetitions,
        objective, transform, parameters), or ``None`` when the project file
        has none. Used as the defaults of :meth:`calibrate`.
    ensemble
        The validated ``ensemble`` section (how many parameter sets to keep and
        how to run them), or ``None`` when the project file has none. Used as
        the defaults of :meth:`run_ensemble`.
    parameter_sets
        The :class:`~hydrobricks.ensemble.ParameterEnsemble` the last
        :meth:`calibrate` retained, or ``None``. :meth:`run_ensemble` falls back
        to the declared file when this is empty.
    base_dir
        The directory the configuration paths were resolved against.
    """

    model: Model
    forcing: Forcing
    parameters: ParameterSet
    observations: DischargeObservations | None
    periods: Periods
    config: dict = field(repr=False)
    path: Path | None = None
    output_dir: Path | None = None
    hydro_units: HydroUnits | None = None
    catchment: Any | None = None
    calibration: dict | None = field(default=None, repr=False)
    ensemble: dict | None = field(default=None, repr=False)
    parameter_sets: Any | None = field(default=None, repr=False)
    base_dir: Path | None = None
    actions: list = field(default_factory=list, repr=False)
    gauges: list = field(default_factory=list, repr=False)

    def setup(self, period: Period | tuple | str | None = None) -> None:
        """Set the model up, over the full simulation span or a given period.

        Only needed when the project was loaded with ``setup=False`` (e.g. to
        configure recordings for auxiliary observations first), or to set the
        model up over one declared period instead of the full span (e.g. the
        calibration period for a calibration run).

        Parameters
        ----------
        period
            ``None`` (default) for the full simulation span with the declared
            spin-up; a declared period name (``'calibration'``, ``'validation'``,
            ``'simulation'``); or a :class:`~hydrobricks.periods.Period` /
            ``(start, end)`` pair. Named or explicit periods use the spin-up
            policy clamped to the period (``periods.spinup_days_for``).
        """
        if period is None:
            span = self.periods.full_span
            spinup: int | str = self.periods.spinup
        else:
            if isinstance(period, str):
                declared = self.periods.defined_periods()
                if period not in declared:
                    raise ConfigurationError(
                        f"Unknown period '{period}'. Declared periods: "
                        f"{', '.join(declared)}.",
                        item_name="period",
                        item_value=period,
                        reason="Unknown period name",
                    )
                span = declared[period]
            else:
                span = Period.coerce(period)
            spinup = self.periods.spinup_days_for(span)
        start_date, end_date = span.bounds
        self.model.setup(
            spatial_structure=self.hydro_units,
            output_path=str(self.output_dir),
            start_date=start_date,
            end_date=end_date,
            spinup=spinup,
        )
        # The actions can only be registered on a model that is set up.
        for action in self.actions:
            self.model.add_action(action)

    def run(self) -> pd.Series:
        """Run the model over the simulation span and return the discharge.

        Returns
        -------
        The simulated outlet discharge as a date-indexed series.

        Raises
        ------
        ConfigurationError
            If some parameters still have no value (they are listed with their
            valid ranges).
        """
        if not self.parameters.is_valid():
            missing = []
            for param in self.parameters:
                if param.value is not None:
                    continue
                missing.append(f"{_parameter_label(param)} {_parameter_range(param)}")
            raise ConfigurationError(
                "Some parameters have no value; add them to the 'parameters' "
                "section of the project file or set them on project.parameters "
                "before running:\n- " + "\n- ".join(missing),
                item_name="parameters",
                reason="Undefined parameter values",
            )
        self.model.run(parameters=self.parameters, forcing=self.forcing)
        discharge = self.model.get_outlet_discharge()
        time = self.model.get_recorded_time()
        return pd.Series(discharge, index=time, name="discharge")

    def calibrate(
        self,
        algorithm: str | None = None,
        repetitions: int | None = None,
        objective: str | None = None,
        transform: Any = None,
        parameters: list[str] | None = None,
        dbname: str | None = None,
        dbformat: str | None = None,
        save_sim: bool | None = None,
        parallel: str = "seq",
        **calibrate_kwargs: Any,
    ) -> dict:
        """Calibrate the project parameters on the calibration period.

        The settings come from the project file's ``calibration`` section;
        every argument given here overrides its file counterpart. The best
        parameter values are applied to :attr:`parameters` on return, so a
        subsequent :meth:`run` simulates the calibrated model over the full
        span (the recommended flow: calibrate, run, then
        :func:`~hydrobricks.periods.evaluate_periods`).

        The model cannot be set up twice, so the calibration runs on a fresh
        internal build of the project over the calibration period; this
        project's model stays set up over the full simulation span.

        Parameters
        ----------
        algorithm
            SPOTPY algorithm name (e.g. ``'dds'``, ``'sceua'``, ``'mc'``).
            Default: the file value, or ``'dds'``.
        repetitions
            Number of runs the algorithm may use. Required here or in the file.
        objective
            Metric name to optimize (e.g. ``'kge_2012'``). Default: the file
            value, or the trainer default (non-parametric KGE).
        transform
            Discharge transformation applied within the objective — anything
            :meth:`DischargeTransform.from_spec
            <hydrobricks.evaluation.transforms.DischargeTransform.from_spec>`
            accepts (e.g. ``'power(0.2)'``), or a list of them (the objective is
            then the mean of the metric over the transforms). Default: the file
            value, or none.
        parameters
            Names of the parameters to calibrate (model parameters or
            data_parameters). Required here or in the file.
        dbname, dbformat, save_sim
            Where and how SPOTPY stores every sampled parameter set, its
            objective value and (with ``save_sim``) its simulated series.
            Default: the file's ``calibration.database`` section, or — without
            one — an in-memory database holding no simulation, which is all
            :func:`~hydrobricks.trainer.get_best` needs. Keeping the
            simulations is expensive: one series per iteration, held for the
            whole calibration (e.g. ~1 GB for 10 000 repetitions over 40 years).
        parallel, **calibrate_kwargs
            Forwarded to :func:`hydrobricks.trainer.calibrate`. The file's
            ``calibration.options`` reach the algorithm's ``sample()`` the same
            way; a ``sample_kwargs`` given here overrides them entry by entry.

        Returns
        -------
        dict
            The :func:`~hydrobricks.trainer.get_best` record (``score``,
            ``parameters``, ``index``) extended with ``sampler``,
            ``algorithm``, ``repetitions`` and ``model_runs`` (the parameter
            sets actually simulated, rejected ones excluded; ``None`` for a
            parallel calibration, whose workers count separately). With an
            ``ensemble`` section that selects sets, the retained
            :class:`~hydrobricks.ensemble.ParameterEnsemble` is added as
            ``ensemble`` (and written to its file).
        """
        import hydrobricks.trainer as trainer

        if self.observations is None:
            raise ConfigurationError(
                "The project has no observed discharge; add an 'observations' "
                "section to calibrate.",
                item_name="observations",
                reason="Missing observations",
            )
        if self.periods.calibration is None:
            raise ConfigurationError(
                "The project declares no calibration period; add one to the "
                "'periods' section to calibrate.",
                item_name="periods.calibration",
                reason="Missing calibration period",
            )

        defaults = self.calibration or {}
        algorithm = algorithm or defaults.get("algorithm") or "dds"
        repetitions = repetitions or defaults.get("repetitions")
        if repetitions == 0:
            raise ConfigurationError(
                "calibration.repetitions is 0: the project declares no calibration "
                "(run() simulates it with the parameter values of the file).",
                item_name="calibration.repetitions",
                reason="No calibration",
            )
        if not repetitions:
            raise ConfigurationError(
                "The number of repetitions is required: pass repetitions= or "
                "set calibration.repetitions in the project file.",
                item_name="calibration.repetitions",
                reason="Missing repetitions",
            )
        objective = objective or defaults.get("objective")
        if transform is None:
            transform = defaults.get("transform")
        parameters = parameters or defaults.get("parameters")
        if not parameters:
            raise ConfigurationError(
                "The parameters to calibrate are required: pass parameters= or "
                "set calibration.parameters in the project file.",
                item_name="calibration.parameters",
                reason="Missing parameters to calibrate",
            )
        errors: list[str] = []
        _check_parameter_names(
            self.parameters, parameters, errors, section="calibration.parameters"
        )
        _raise_if_errors(errors, self.path)

        # Fresh build over the calibration period (a model cannot be re-setup).
        calib = load_project(self.config, base_dir=self.base_dir, setup=False)
        calib.setup(period="calibration")
        calib.parameters.allow_changing = list(parameters)

        spot_setup = trainer.SpotpySetup(
            calib.model,
            calib.parameters,
            calib.forcing,
            calib.observations,
            obj_func=objective,
            transform=transform,
            periods=calib.periods,
            extra_observations=calib.gauges or None,
        )
        database = defaults.get("database")
        if dbformat is None:
            # Without a declared database, the sampled sets are kept in memory
            # only: get_best reads them from there and nothing is written.
            dbformat = database["format"] if database else "ram"
        if dbname is None and database:
            path = database["path"] or "calibration"
            path = Path(path)
            if not path.is_absolute():
                path = (self.output_dir or Path()) / path
            path.parent.mkdir(parents=True, exist_ok=True)
            dbname = str(path)
        if save_sim is None:
            # The simulated series of *every* iteration, kept for the whole
            # calibration: hundreds of megabytes for a long period, for data
            # nothing here reads. Opt in through the project file instead.
            save_sim = bool(database["save_simulations"]) if database else False

        # The algorithm's own settings go to its sample(), which is where SPOTPY
        # puts them; an explicit sample_kwargs here wins over the file's.
        sample_kwargs = {
            **(defaults.get("options") or {}),
            **(calibrate_kwargs.pop("sample_kwargs", None) or {}),
        }
        # SPOTPY seeds numpy and random in the sampler's constructor, not in
        # sample(), so the seed travels with the algorithm arguments rather than
        # with 'options'. Without one, every run draws its own seed, which is
        # what makes repeated calibrations differ.
        seed = calibrate_kwargs.pop("seed", None)
        if seed is None:
            seed = defaults.get("seed")
        if seed is not None:
            calibrate_kwargs.setdefault("random_state", int(seed))

        sampler = trainer.calibrate(
            spot_setup,
            algorithm,
            repetitions,
            dbname=dbname,
            dbformat=dbformat,
            save_sim=save_sim,
            parallel=parallel,
            sample_kwargs=sample_kwargs or None,
            **calibrate_kwargs,
        )
        best = trainer.get_best(sampler)
        self.parameters.set_values(best["parameters"])
        record = {
            **best,
            "sampler": sampler,
            "algorithm": algorithm,
            "repetitions": repetitions,
            # Counted in this process only: parallel workers count in their own copy.
            "model_runs": spot_setup.model_runs if parallel == "seq" else None,
        }
        retained = self._retain_ensemble(sampler)
        if retained is not None:
            record["ensemble"] = retained
        return record

    def _retain_ensemble(self, sampler: Any) -> Any | None:
        """Select the ensemble the file declares out of a finished calibration.

        The sets are read from the sampler (so they are available whatever the
        ``calibration.database`` format, in-memory included), selected as the
        ``ensemble`` section asks, stored on :attr:`parameter_sets` and written
        to the declared file.
        """
        spec = self.ensemble
        if spec is None or not spec.get("selects"):
            return None

        from hydrobricks.ensemble import ParameterEnsemble

        ensemble = ParameterEnsemble.from_sampler(
            sampler,
            keep=spec["keep"],
            threshold=spec["threshold"],
            quantile=spec["quantile"],
            pareto=spec["pareto"],
            dedup_tol=spec["dedup_tol"],
            objective=spec["objective"],
        )
        self.parameter_sets = ensemble
        ensemble.to_csv(self._ensemble_file(write=True))
        return ensemble

    def _ensemble_file(self, write: bool = False) -> Path:
        """Where the parameter sets are written to, or read from.

        An absolute path is taken as given. A relative one lives in the output
        directory (so the jobs of a study never collide); when reading, a file
        of that name next to the project file is used when the output directory
        has none - which is how a hand-made set of parameter sets is declared.
        """
        name = (self.ensemble or {}).get("file") or "parameter_sets.csv"
        path = Path(name)
        if path.is_absolute():
            return path
        in_output = (self.output_dir or Path()) / path
        if write or in_output.is_file():
            return in_output
        beside_project = (self.base_dir or Path()) / path
        return beside_project if beside_project.is_file() else in_output

    @property
    def parameter_sets_file(self) -> Path:
        """The file :meth:`run_ensemble` reads the parameter sets from.

        Where :meth:`calibrate` writes them too, unless a file of that name
        sits next to the project file (see the ``ensemble`` section).
        """
        return self._ensemble_file()

    def _worker_bundle(self) -> tuple:
        """A new copy of the project for one more ensemble worker.

        Built from the project file and set up over the full simulation span,
        as a loaded project is (a model cannot run two sets at once, nor be set
        up twice).
        """
        copy = load_project(self.config, base_dir=self.base_dir)
        return copy.model, copy.parameters, copy.forcing

    def run_ensemble(
        self,
        sets: Any = None,
        metrics: list[str] | None = None,
        transforms: Any = None,
        quantiles: list[float] | None = None,
        save: bool | None = None,
        keep_discharge: bool | None = None,
        on_done: Any = None,
        workers: int | None = None,
        plot: bool | None = None,
    ) -> Any:
        """Run the model once per parameter set and return the ensemble run.

        The model keeps the setup it already has (the full simulation span with
        the project spin-up), so every declared period is scored for every set.
        The project parameter values are left as they were.

        Parameters
        ----------
        sets
            The parameter sets to run: a
            :class:`~hydrobricks.ensemble.ParameterEnsemble`, a path to a CSV
            file, a DataFrame or a list of ``{name: value}`` mappings. Default:
            the sets the last :meth:`calibrate` retained, or the file the
            ``ensemble`` section declares.
        metrics
            Metric names scored per set and period. Default: the file's
            ``ensemble.metrics``, else the calibration objective, else
            ``'kge_2012'``.
        transforms
            Discharge transformation(s) applied before the metrics. Default:
            the file's ``ensemble.transforms``, else the calibration transform.
        quantiles
            The quantiles of the band written with ``save``. Default: the
            file's ``ensemble.quantiles`` (5th, 50th and 95th percentiles).
        save
            Whether to write the sets, the series, the band and the scores to
            ``<output>/ensemble/``. Default: the file's ``ensemble.save``
            (true).
        keep_discharge
            Whether to keep every simulated series in memory (needed for the
            band). Default: the file's ``ensemble.keep_discharge`` (true).
        on_done
            Called with ``(position, set_id, reason or None)`` as each set
            finishes, for progress reporting.
        workers
            The number of sets run at the same time, in threads. Default: the
            file's ``ensemble.workers`` (1). Every worker beyond the first runs
            its own copy of the project, built from the project file and set up
            over the full simulation span (one setup each, and one model in
            memory each); the parameters left out of the sets keep the values
            they have on :attr:`parameters`.
        plot
            Whether to also draw the band against the observations, one figure
            per declared period (``band_calibration.png``, ...), next to the
            other outputs (so only with ``save``). Default: the file's
            ``ensemble.plot`` (false). Needs matplotlib.

        Returns
        -------
        hydrobricks.ensemble.EnsembleRun
            The series per set, the scores per set and the sets skipped.
        """
        from hydrobricks.ensemble import run_ensemble as _run_ensemble

        spec = self.ensemble or {}
        if sets is None:
            sets = self.parameter_sets
        if sets is None:
            path = self._ensemble_file()
            if not path.is_file():
                raise ConfigurationError(
                    f"No parameter sets to run: '{path}' does not exist. "
                    "Calibrate first (with an 'ensemble' section that selects "
                    "sets), pass sets= or declare the file holding them.",
                    item_name="ensemble.file",
                    item_value=str(path),
                    reason="No parameter sets",
                )
            sets = path

        if metrics is None:
            metrics = spec.get("metrics")
        if metrics is None:
            objective = (self.calibration or {}).get("objective")
            metrics = [objective] if objective else ["kge_2012"]
        if transforms is None:
            transforms = spec.get("transforms")
        if transforms is None:
            transforms = (self.calibration or {}).get("transform")
        if not isinstance(transforms, list):
            transforms = [transforms]
        if save is None:
            save = spec.get("save", True)
        if keep_discharge is None:
            keep_discharge = spec.get("keep_discharge", True)
        if quantiles is None:
            quantiles = spec.get("quantiles") or [0.05, 0.5, 0.95]
        if workers is None:
            workers = spec.get("workers", 1)
        if plot is None:
            plot = spec.get("plot", False)

        run = _run_ensemble(
            self.model,
            self.parameters,
            sets,
            forcing=self.forcing,
            observations=self.observations,
            periods=self.periods if self.observations is not None else None,
            metrics=metrics,
            transform=transforms,
            keep_discharge=keep_discharge,
            on_done=on_done,
            workers=workers,
            setup_factory=self._worker_bundle,
        )
        if save:
            directory = (self.output_dir or Path()) / "ensemble"
            run.to_csv(directory)
            if run.discharge is not None:
                run.quantiles(quantiles).to_csv(
                    directory / "quantiles.csv", index_label="date"
                )
            coverage = self.ensemble_coverage(run, quantiles)
            if coverage is not None:
                coverage.to_csv(directory / "coverage.csv", index_label="period")
            if plot and run.discharge is not None:
                self._plot_ensemble(run, directory, quantiles)
        return run

    def ensemble_coverage(
        self, run: Any, quantiles: list[float] | None = None
    ) -> pd.DataFrame | None:
        """How well the band of an ensemble run holds the observations.

        :meth:`EnsembleRun.coverage <hydrobricks.EnsembleRun.coverage>` on
        every declared period, for the band spanning the outermost of the
        ``quantiles`` (default: the file's ``ensemble.quantiles``, i.e. 5-95 %).
        Written to ``<output>/ensemble/coverage.csv`` by :meth:`run_ensemble`.

        Returns
        -------
        pandas.DataFrame or None
            One row per period, plus the ``lower`` and ``upper`` quantiles of
            the band; ``None`` without observations or without the series
            (``keep_discharge: false``).
        """
        if self.observations is None or run.discharge is None:
            return None
        if quantiles is None:
            quantiles = (self.ensemble or {}).get("quantiles") or [0.05, 0.95]
        lower, upper = _band_edges(quantiles)
        table = run.coverage(self.observations, self.periods, lower, upper)
        table.insert(0, "upper", upper)
        table.insert(0, "lower", lower)
        return table

    def _plot_ensemble(self, run: Any, directory: Path, quantiles: list) -> None:
        """Draw the band on every declared period, one PNG file each.

        The band spans the outermost of the requested quantiles. The whole
        simulation is only drawn when no other period is declared: decades of
        daily values make an unreadable figure.
        """
        from hydrobricks._optional import plt

        names = [
            name for name in self.periods.defined_periods() if name != "simulation"
        ] or ["simulation"]
        label = Path(self.output_dir).name if self.output_dir else None
        lower, upper = _band_edges(quantiles)
        for name in names:
            ax = run.plot(
                observations=self.observations,
                period=name,
                periods=self.periods,
                lower=lower,
                upper=upper,
                path=directory / f"band_{name}.png",
                # The output folder names the run (the job id in a study).
                title=f"{label} - {name}" if label else None,
            )
            plt.close(ax.figure)


def _band_edges(quantiles: Sequence[float]) -> tuple[float, float]:
    """The band of a list of quantiles: its outermost two (5-95 % without two)."""
    lower, upper = min(quantiles), max(quantiles)
    if lower == upper:
        return 0.05, 0.95
    return float(lower), float(upper)


def load_project(
    source: str | Path | dict,
    base_dir: str | Path | None = None,
    setup: bool = True,
) -> Project:
    """Build a ready-to-run model setup from a YAML project file (or dict).

    The configuration is validated as a whole before anything is built: unknown
    keys (with 'did you mean' suggestions), missing files, missing CSV columns,
    wrong types and unknown model or parameter names are all reported together
    in a single :class:`~hydrobricks._exceptions.ConfigurationError`.

    Parameters
    ----------
    source
        Path to a YAML project file, or an equivalent (already parsed) mapping.
    base_dir
        Directory used to resolve the relative paths in the configuration.
        Defaults to the project file directory (or the current working
        directory when ``source`` is a dict).
    setup
        Whether to ``setup()`` the model over the full simulation span
        (default). Pass ``False`` when something must happen between the model
        construction and its setup — e.g. configuring recordings for auxiliary
        observations — then call :meth:`Project.setup` yourself.

    Returns
    -------
    Project
        The wired ``(model, forcing, parameters, observations, periods)``
        bundle.
    """
    path: Path | None = None
    if isinstance(source, (str, Path)):
        path = Path(source)
        if not path.is_file():
            raise ConfigurationError(
                f"The project file '{path}' does not exist.",
                item_name="source",
                item_value=str(path),
                reason="File not found",
            )
        try:
            with open(path, encoding="utf-8") as f:
                config = yaml.safe_load(f)
        except yaml.YAMLError as err:
            raise ConfigurationError(
                f"The project file '{path}' is not valid YAML: {err}",
                item_name="source",
                reason="Invalid YAML",
            ) from None
        base = Path(base_dir) if base_dir is not None else path.parent
    elif isinstance(source, dict):
        config = source
        base = Path(base_dir) if base_dir is not None else Path.cwd()
    else:
        raise ConfigurationError(
            "The project source must be a path to a YAML file or a dict, "
            f"not {type(source).__name__}.",
            item_name="source",
            reason="Invalid type",
        )

    if not isinstance(config, dict):
        raise ConfigurationError(
            "The project file must contain a mapping of sections "
            "(model, hydro_units, forcing, periods, ...).",
            item_name="source",
            reason="Not a mapping",
        )

    errors: list[str] = []
    cfg = _validate_config(config, base, errors)
    _raise_if_errors(errors, path)

    return _build_project(cfg, config, path, errors, setup)


# --- Validation -------------------------------------------------------------


def _raise_if_errors(errors: list[str], path: Path | None) -> None:
    if not errors:
        return
    where = f" '{path}'" if path is not None else ""
    plural = "s" if len(errors) > 1 else ""
    raise ConfigurationError(
        f"The project file{where} has {len(errors)} problem{plural}:\n- "
        + "\n- ".join(errors),
        item_name="project",
        reason="Invalid project configuration",
    )


def _suggest(key: str, valid: set[str]) -> str:
    matches = difflib.get_close_matches(key, sorted(valid), n=1)
    return f" (did you mean '{matches[0]}'?)" if matches else ""


def _check_keys(section: dict, valid: set[str], where: str, errors: list[str]) -> None:
    for key in section:
        if key not in valid:
            errors.append(
                f"{where}: unknown key '{key}'{_suggest(str(key), valid)}. "
                f"Valid keys: {', '.join(sorted(valid))}."
            )


def _get_mapping(
    config: dict, key: str, errors: list[str], required: bool
) -> dict | None:
    if key not in config or config[key] is None:
        if required:
            errors.append(f"{key}: this section is required.")
        return None
    if not isinstance(config[key], dict):
        errors.append(f"{key}: this section must be a mapping.")
        return None
    return config[key]


def _get_str(section: dict, key: str, where: str, errors: list[str]) -> str | None:
    value = section.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        errors.append(f"{where}.{key}: expected a string, got {value!r}.")
        return None
    return value


def _get_bool(section: dict, key: str, where: str, errors: list[str]) -> bool | None:
    value = section.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        errors.append(f"{where}.{key}: expected a boolean, got {value!r}.")
        return None
    return value


def _get_number(section: dict, key: str, where: str, errors: list[str]) -> float | None:
    value = section.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        errors.append(f"{where}.{key}: expected a number, got {value!r}.")
        return None
    return float(value)


def _get_number_or_param(
    section: dict, key: str, where: str, errors: list[str]
) -> float | str | None:
    """A number, or a 'param:<name>' reference to a calibratable data parameter."""
    value = section.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        if re.fullmatch(r"param:\w+", value):
            return value
        errors.append(
            f"{where}.{key}: expected a number or a 'param:<name>' reference, "
            f"got {value!r}."
        )
        return None
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        errors.append(
            f"{where}.{key}: expected a number or a 'param:<name>' reference, "
            f"got {value!r}."
        )
        return None
    return float(value)


def _resolve_file(
    section: dict, base: Path, where: str, errors: list[str]
) -> Path | None:
    name = _get_str(section, "file", where, errors)
    if name is None:
        if "file" not in section:
            errors.append(f"{where}.file: a file path is required.")
        return None
    file = Path(name)
    if not file.is_absolute():
        file = base / file
    if not file.is_file():
        errors.append(f"{where}.file: '{file}' does not exist.")
        return None
    return file


def _csv_columns(file: Path, where: str, errors: list[str]) -> list[str] | None:
    try:
        return list(pd.read_csv(file, nrows=0).columns)
    except Exception as err:
        errors.append(f"{where}.file: cannot read '{file}' as CSV ({err}).")
        return None


def _check_columns(
    needed: dict[str, str],
    available: list[str] | None,
    file: Path | None,
    errors: list[str],
) -> None:
    if available is None or file is None:
        return
    for where, column in needed.items():
        if column not in available:
            errors.append(
                f"{where}: column '{column}' not found in '{file.name}'"
                f"{_suggest(column, set(available))}. Available columns: "
                f"{', '.join(available)}."
            )


def _validate_time_section(
    section: dict, where: str, errors: list[str]
) -> tuple[str, str]:
    time = section.get("time")
    if time is None:
        return "date", "%Y-%m-%d"
    if not isinstance(time, dict):
        errors.append(f"{where}.time: expected a mapping (column, format).")
        return "date", "%Y-%m-%d"
    _check_keys(time, {"column", "format"}, f"{where}.time", errors)
    column = _get_str(time, "column", f"{where}.time", errors) or "date"
    fmt = _get_str(time, "format", f"{where}.time", errors) or "%Y-%m-%d"
    return column, fmt


def _validate_model(config: dict, base: Path, errors: list[str]) -> dict:
    out: dict[str, Any] = {}
    section = _get_mapping(config, "model", errors, required=True)
    if section is None:
        return out
    _check_keys(section, {"name", "structure", "options"}, "model", errors)

    structure = section.get("structure")
    if structure is not None and "name" in section:
        errors.append(
            "model: 'name' and 'structure' are mutually exclusive (use 'name' "
            "for a pre-built model, 'structure' for a custom one)."
        )
    if isinstance(structure, str):
        # A path to a structure file, validated/loaded by CustomModel.
        path = Path(structure)
        if not path.is_absolute():
            path = base / path
        if not path.is_file():
            errors.append(f"model.structure: '{path}' does not exist.")
        else:
            out["structure"] = path
    elif isinstance(structure, dict):
        # An inline structure definition.
        out["structure"] = structure
    elif structure is not None:
        errors.append(
            "model.structure: expected a path to a structure file or an "
            "inline structure mapping."
        )

    registry = _model_registry()
    name = _get_str(section, "name", "model", errors)
    if name is None:
        if "name" not in section and structure is None:
            errors.append(
                "model: a pre-built model 'name' or a custom 'structure' is "
                "required."
            )
    else:
        normalized = name.lower().replace("-", "").replace("_", "")
        if normalized not in registry:
            errors.append(
                f"model.name: unknown model '{name}'"
                f"{_suggest(normalized, set(registry))}. Available models: "
                f"{', '.join(sorted(registry))}."
            )
        else:
            out["class"] = registry[normalized]

    options = section.get("options", {}) or {}
    if not isinstance(options, dict):
        errors.append("model.options: expected a mapping of model options.")
        options = {}
    out["options"] = options
    out["land_cover_types"], out["land_cover_names"] = _validate_land_cover_options(
        options, errors
    )
    return out


def _validate_land_cover_options(
    options: dict, errors: list[str]
) -> tuple[list[str], list[str]]:
    """The land covers declared in the model options (a single soil cover by default).

    Only used for the cross-checks against the hydro units; the options themselves
    are passed to the model class, which validates the cover types it allows.
    """
    declared: dict[str, list[str]] = {}
    for key in ("land_cover_types", "land_cover_names"):
        value = options.get(key)
        if value is None:
            continue
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            errors.append(f"model.options.{key}: expected a list of names.")
            continue
        declared[key] = list(value)

    types = declared.get("land_cover_types")
    names = declared.get("land_cover_names")
    if types is None and names is None:
        return ["open"], ["open"]
    if types is None or names is None:
        errors.append(
            "model.options: 'land_cover_types' and 'land_cover_names' must be "
            "declared together (one type and one name per land cover)."
        )
        return ["open"], ["open"]
    if len(types) != len(names):
        errors.append(
            "model.options: 'land_cover_types' and 'land_cover_names' must have "
            f"the same length (got {len(types)} and {len(names)})."
        )
        return ["open"], ["open"]
    return types, names


def _resolve_optional_path(
    section: dict, key: str, base: Path, where: str, errors: list[str]
) -> Path | None:
    """Resolve an optional file path in a section (error if given but missing)."""
    name = _get_str(section, key, where, errors)
    if name is None:
        return None
    path = Path(name)
    if not path.is_absolute():
        path = base / path
    if not path.exists():
        errors.append(f"{where}.{key}: '{path}' does not exist.")
        return None
    return path


def _validate_discretization(section: dict, errors: list[str]) -> dict | None:
    discretization = section.get("discretization")
    if discretization is None:
        return None
    if not isinstance(discretization, dict):
        errors.append(
            "hydro_units.discretization: expected a mapping (method, "
            "distance/number)."
        )
        return None
    where = "hydro_units.discretization"
    valid = {
        "method",
        "distance",
        "number",
        "min_elevation",
        "max_elevation",
        "split_discontinuous",
        "min_patch_area",
        "connectivity",
        "min_unit_area",
    }
    _check_keys(discretization, valid, where, errors)

    out: dict[str, Any] = {}
    method = _get_str(discretization, "method", where, errors) or "equal_intervals"
    if method not in ("equal_intervals", "quantiles"):
        errors.append(
            f"{where}.method: expected 'equal_intervals' or 'quantiles', got "
            f"'{method}'."
        )
        method = "equal_intervals"
    out["method"] = method
    for key in ("distance", "number", "min_elevation", "max_elevation"):
        out[key] = _get_number(discretization, key, where, errors)

    # Spatially discontinuous hydro units (several patches sharing an id) are the
    # default; they can optionally be split into one hydro unit per patch.
    out["split_discontinuous"] = _get_bool(
        discretization, "split_discontinuous", where, errors
    )
    out["min_patch_area"] = _get_number(discretization, "min_patch_area", where, errors)
    out["min_unit_area"] = _get_number(discretization, "min_unit_area", where, errors)
    connectivity = _get_number(discretization, "connectivity", where, errors)
    if connectivity is not None and connectivity not in (4, 8):
        errors.append(f"{where}.connectivity: expected 4 or 8, got {connectivity!r}.")
        connectivity = None
    out["connectivity"] = None if connectivity is None else int(connectivity)
    return out


def _validate_land_covers(section: dict, base: Path, errors: list[str]) -> dict:
    """Validate the data sources the land cover fractions are initialized from.

    Only the glacier cover can be derived from data (a glacier outline or an
    ice-thickness raster); the other covers are given as area columns of the hydro
    units CSV ('columns_areas').
    """
    covers = section.get("land_covers")
    if covers is None:
        return {}
    if not isinstance(covers, dict) or not covers:
        errors.append(
            "hydro_units.land_covers: expected a mapping of land cover type to "
            "its data source, e.g. {glacier: {outline: glaciers.shp}}."
        )
        return {}

    out: dict[str, dict] = {}
    for cover_type, spec in covers.items():
        where = f"hydro_units.land_covers.{cover_type}"
        if cover_type != "glacier":
            errors.append(
                f"{where}: unsupported land cover source '{cover_type}'; only "
                "'glacier' can be initialized from data (give the other covers "
                "as area columns of the hydro units CSV, see 'columns_areas')."
            )
            continue
        if not isinstance(spec, dict):
            errors.append(
                f"{where}: expected a mapping (outline or ice_thickness, ela)."
            )
            continue
        _check_keys(spec, {"outline", "ice_thickness", "ela"}, where, errors)
        if ("outline" in spec) == ("ice_thickness" in spec):
            errors.append(
                f"{where}: provide either 'outline' (a glacier outline "
                "shapefile) or 'ice_thickness' (a thickness raster), not both."
            )
        out[cover_type] = {
            "outline": _resolve_optional_path(spec, "outline", base, where, errors),
            "ice_thickness": _resolve_optional_path(
                spec, "ice_thickness", base, where, errors
            ),
            "ela": _get_number(spec, "ela", where, errors),
        }
    return out


def _validate_hydro_units(config: dict, base: Path, errors: list[str]) -> dict:
    out: dict[str, Any] = {}
    section = _get_mapping(config, "hydro_units", errors, required=True)
    if section is None:
        return out
    valid = {
        "file",
        "columns",
        "columns_areas",
        "unit_ids_raster",
        "connectivity",
        "outline",
        "dem",
        "discretization",
        "land_covers",
    }
    _check_keys(section, valid, "hydro_units", errors)

    out["discretization"] = _validate_discretization(section, errors)
    out["land_covers"] = _validate_land_covers(section, base, errors)

    file = None
    if "file" in section:
        file = _resolve_file(section, base, "hydro_units", errors)
        if out["discretization"] is not None:
            errors.append(
                "hydro_units: 'file' and 'discretization' are mutually "
                "exclusive; load the hydro units from the CSV or delineate "
                "them from the DEM, not both."
            )
    elif out["discretization"] is None:
        errors.append(
            "hydro_units: provide either 'file' (a CSV of hydro units) or "
            "'discretization' (elevation bands delineated from the DEM)."
        )
    if out["discretization"] is not None:
        if "outline" not in section or "dem" not in section:
            errors.append(
                "hydro_units.discretization: requires 'outline' and 'dem' "
                "(the catchment to delineate)."
            )
        for key in ("columns", "columns_areas"):
            if key in section:
                errors.append(
                    f"hydro_units.{key}: only applies when the hydro units "
                    "are loaded from a CSV 'file'."
                )
        if "unit_ids_raster" in section:
            errors.append(
                "hydro_units.unit_ids_raster: not needed with "
                "'discretization' (the raster is generated in the output "
                "directory)."
            )
    out["file"] = file

    out["unit_ids_raster"] = _resolve_optional_path(
        section, "unit_ids_raster", base, "hydro_units", errors
    )
    out["connectivity"] = _resolve_optional_path(
        section, "connectivity", base, "hydro_units", errors
    )
    out["outline"] = _resolve_optional_path(
        section, "outline", base, "hydro_units", errors
    )
    out["dem"] = _resolve_optional_path(section, "dem", base, "hydro_units", errors)
    if ("outline" in section) != ("dem" in section):
        errors.append(
            "hydro_units: 'outline' and 'dem' must be provided together (they "
            "define the catchment used to derive elevation gradients)."
        )

    if out["land_covers"]:
        # The fractions are computed on the DEM grid, per hydro unit.
        if out["outline"] is None or out["dem"] is None:
            errors.append(
                "hydro_units.land_covers: requires 'outline' and 'dem' (the "
                "cover fractions are rasterized on the catchment DEM)."
            )
        if out["discretization"] is None and out["unit_ids_raster"] is None:
            errors.append(
                "hydro_units.land_covers: requires 'discretization' or "
                "'unit_ids_raster' (the hydro unit of every DEM cell must be "
                "known to compute the cover fractions)."
            )

    columns = section.get("columns", {}) or {}
    if not isinstance(columns, dict):
        errors.append("hydro_units.columns: expected a mapping.")
        columns = {}
    out["column_elevation"] = columns.get("elevation", "elevation")
    out["column_area"] = columns.get("area", "area")
    out["other_columns"] = {
        prop: col for prop, col in columns.items() if prop not in ("elevation", "area")
    }

    columns_areas = section.get("columns_areas")
    if columns_areas is not None and not isinstance(columns_areas, dict):
        errors.append(
            "hydro_units.columns_areas: expected a mapping of land cover "
            "name to area column."
        )
        columns_areas = None
    out["columns_areas"] = columns_areas

    if file is not None:
        available = _csv_columns(file, "hydro_units", errors)
        needed = {"hydro_units.columns.elevation": out["column_elevation"]}
        if columns_areas is None:
            needed["hydro_units.columns.area"] = out["column_area"]
        else:
            # With per-land-cover areas the total area column is not used.
            for name, col in columns_areas.items():
                needed[f"hydro_units.columns_areas.{name}"] = col
        for prop, col in out["other_columns"].items():
            needed[f"hydro_units.columns.{prop}"] = col
        _check_columns(needed, available, file, errors)
    return out


def _validate_station_forcing(section: dict, base: Path, errors: list[str]) -> dict:
    out: dict[str, Any] = {}
    file = _resolve_file(section, base, "forcing", errors)
    out["file"] = file
    out["time_column"], out["time_format"] = _validate_time_section(
        section, "forcing", errors
    )

    columns = section.get("columns")
    if not isinstance(columns, dict) or not columns:
        errors.append(
            "forcing.columns: a mapping of variable to CSV column is required, "
            "e.g. {precipitation: 'precip(mm/day)', temperature: 'temp(C)'}."
        )
        columns = {}
    out["columns"] = columns

    # Units of the columns, overriding those read from the column names (e.g.
    # 'temp(C)'); see Forcing.load_station_data_from_csv.
    units = section.get("units")
    if units is not None and (
        not isinstance(units, dict)
        or not all(isinstance(v, str) for v in units.values())
    ):
        errors.append(
            "forcing.units: expected a mapping of variable to unit, e.g. "
            "{temperature: K, precipitation: mm/h}."
        )
        units = None
    elif units is not None:
        for variable in units:
            if variable not in columns:
                errors.append(f"forcing.units.{variable}: not a variable of 'columns'.")
    out["units"] = units

    out["ref_elevation"] = _get_number(section, "ref_elevation", "forcing", errors)

    temperature = section.get("temperature", {}) or {}
    if not isinstance(temperature, dict):
        errors.append("forcing.temperature: expected a mapping (gradient).")
        temperature = {}
    _check_keys(temperature, {"gradient"}, "forcing.temperature", errors)
    gradient = _get_number_or_param(
        temperature, "gradient", "forcing.temperature", errors
    )
    out["temperature_gradient"] = -0.6 if gradient is None else gradient

    precipitation = section.get("precipitation", {}) or {}
    if not isinstance(precipitation, dict):
        errors.append(
            "forcing.precipitation: expected a mapping "
            "(correction_factor, gradient)."
        )
        precipitation = {}
    _check_keys(
        precipitation,
        {"correction_factor", "gradient"},
        "forcing.precipitation",
        errors,
    )
    out["precip_correction_factor"] = _get_number_or_param(
        precipitation, "correction_factor", "forcing.precipitation", errors
    )
    out["precip_gradient"] = _get_number_or_param(
        precipitation, "gradient", "forcing.precipitation", errors
    )

    needs_ref = "temperature" in columns or out["precip_gradient"] is not None
    if needs_ref and out["ref_elevation"] is None:
        errors.append(
            "forcing.ref_elevation: the station elevation is required to "
            "spatialize with elevation gradients."
        )

    if file is not None:
        available = _csv_columns(file, "forcing", errors)
        needed = {"forcing.time.column": out["time_column"]}
        for variable, col in columns.items():
            needed[f"forcing.columns.{variable}"] = col
        _check_columns(needed, available, file, errors)
    return out


def _validate_gridded_forcing(gridded: Any, base: Path, errors: list[str]) -> dict:
    if gridded is None:
        return {}
    if not isinstance(gridded, dict) or not gridded:
        errors.append(
            "forcing.gridded: expected a mapping of variable to netCDF source, "
            "e.g. {precipitation: {path: precip.nc, var_name: RhiresD}}."
        )
        return {}

    valid = {
        "path",
        "file_pattern",
        "var_name",
        "data_crs",
        "dim_time",
        "dim_x",
        "dim_y",
        "apply_data_gradient",
        "gradient_type",
        "unit",
    }
    out: dict[str, dict] = {}
    for variable, spec in gridded.items():
        where = f"forcing.gridded.{variable}"
        if not isinstance(spec, dict):
            errors.append(f"{where}: expected a mapping (path, var_name, ...).")
            continue
        _check_keys(spec, valid, where, errors)
        cfg: dict[str, Any] = {}

        name = _get_str(spec, "path", where, errors)
        path = None
        if name is None:
            if "path" not in spec:
                errors.append(f"{where}.path: a netCDF file or folder is required.")
        else:
            path = Path(name)
            if not path.is_absolute():
                path = base / path
            if not path.exists():
                errors.append(f"{where}.path: '{path}' does not exist.")
                path = None
        cfg["path"] = path

        cfg["file_pattern"] = _get_str(spec, "file_pattern", where, errors)
        if path is not None and path.is_dir():
            if cfg["file_pattern"] is None:
                errors.append(
                    f"{where}.file_pattern: required when 'path' is a folder."
                )
            elif not any(path.glob(cfg["file_pattern"])):
                errors.append(
                    f"{where}.file_pattern: no file in '{path}' matches "
                    f"'{cfg['file_pattern']}'."
                )

        var_name = _get_str(spec, "var_name", where, errors)
        if var_name is None and "var_name" not in spec:
            errors.append(f"{where}.var_name: the netCDF variable name is required.")
        cfg["var_name"] = var_name

        data_crs = spec.get("data_crs")
        if data_crs is not None and (
            isinstance(data_crs, bool) or not isinstance(data_crs, int)
        ):
            errors.append(
                f"{where}.data_crs: expected an EPSG integer, got {data_crs!r}."
            )
            data_crs = None
        cfg["data_crs"] = data_crs

        for dim in ("dim_time", "dim_x", "dim_y"):
            cfg[dim] = _get_str(spec, dim, where, errors)

        apply_data_gradient = spec.get("apply_data_gradient", False)
        if not isinstance(apply_data_gradient, bool):
            errors.append(f"{where}.apply_data_gradient: expected true or false.")
            apply_data_gradient = False
        cfg["apply_data_gradient"] = apply_data_gradient

        gradient_type = _get_str(spec, "gradient_type", where, errors)
        if gradient_type is not None and gradient_type not in (
            "additive",
            "multiplicative",
        ):
            errors.append(
                f"{where}.gradient_type: expected 'additive' or 'multiplicative', "
                f"got '{gradient_type}'."
            )
            gradient_type = None
        cfg["gradient_type"] = gradient_type

        # Overrides the 'units' attribute of the file (see
        # Forcing.spatialize_from_gridded_data).
        cfg["unit"] = _get_str(spec, "unit", where, errors)

        out[str(variable)] = cfg
    return out


def _validate_spatialized_forcing(
    spatialized: Any, base: Path, errors: list[str]
) -> dict:
    """
    Validate the 'spatialized' forcing sources: CSVs already resolved in space.

    Parameters
    ----------
    spatialized
        The 'forcing.spatialized' section, a mapping of variable to CSV source.
    base
        Directory the relative paths are resolved from.
    errors
        Collected validation errors, appended to.

    Returns
    -------
    The validated sources, as a mapping of variable name to its settings.
    """
    if spatialized is None:
        return {}
    if not isinstance(spatialized, dict) or not spatialized:
        errors.append(
            "forcing.spatialized: expected a mapping of variable to CSV source, "
            "e.g. {precipitation: {file: precip.csv, time: {column: date}}}."
        )
        return {}

    valid = {"file", "time", "day_of_year", "columns_are", "unit"}
    out: dict[str, dict] = {}
    for variable, spec in spatialized.items():
        where = f"forcing.spatialized.{variable}"
        if not isinstance(spec, dict):
            errors.append(f"{where}: expected a mapping (file, time, ...).")
            continue
        _check_keys(spec, valid, where, errors)
        cfg: dict[str, Any] = {"file": _resolve_file(spec, base, where, errors)}

        day_of_year = _get_str(spec, "day_of_year", where, errors)
        has_time = "time" in spec
        if has_time == (day_of_year is not None):
            errors.append(
                f"{where}: provide either 'time' (a dated series) or "
                f"'day_of_year' (a climatology repeating every year), not both "
                f"and not neither."
            )
        cfg["day_of_year"] = day_of_year
        if has_time:
            cfg["time_column"], cfg["time_format"] = _validate_time_section(
                spec, where, errors
            )
        else:
            cfg["time_column"], cfg["time_format"] = None, None

        cfg["columns_are"] = _get_str(spec, "columns_are", where, errors) or "id"
        cfg["unit"] = _get_str(spec, "unit", where, errors)
        out[str(variable)] = cfg

    return out


# Names under which a solar radiation source can be declared (Forcing aliases).
_RADIATION_NAMES = frozenset({"solar_radiation", "r_solar", "r_s", "rs"})


def _validate_radiation(spec: Any, errors: list[str]) -> dict | None:
    """
    Validate the 'forcing.radiation' section: the potential radiation from the DEM.

    Parameters
    ----------
    spec
        The section: a mapping of options, or the method name ('potential').
    errors
        Collected validation errors, appended to.

    Returns
    -------
    The options of the potential radiation computation, or None when absent.
    """
    where = "forcing.radiation"
    if spec is None:
        return None
    if isinstance(spec, str):
        spec = {"method": spec}
    if not isinstance(spec, dict):
        errors.append(
            f"{where}: expected a mapping of options (e.g. {{resolution: 100}}), or "
            f"'potential'."
        )
        return None

    valid = {
        "method",
        "resolution",
        "atmos_transmissivity",
        "steps_per_hour",
        "with_cast_shadows",
    }
    _check_keys(spec, valid, where, errors)
    method = _get_str(spec, "method", where, errors) or "potential"
    if method != "potential":
        errors.append(
            f"{where}.method: unknown method '{method}'; the only one is 'potential' "
            f"(the potential clear-sky radiation computed from the DEM)."
        )

    out: dict[str, Any] = {
        "resolution": _get_number(spec, "resolution", where, errors),
        "atmos_transmissivity": _get_number(
            spec, "atmos_transmissivity", where, errors
        ),
        "steps_per_hour": _get_number(spec, "steps_per_hour", where, errors),
        "with_cast_shadows": _get_bool(spec, "with_cast_shadows", where, errors),
    }
    if out["resolution"] is not None and out["resolution"] <= 0:
        errors.append(f"{where}.resolution: must be positive.")
    transmissivity = out["atmos_transmissivity"]
    if transmissivity is not None and not 0 < transmissivity <= 1:
        errors.append(f"{where}.atmos_transmissivity: must be in (0, 1].")
    steps = out["steps_per_hour"]
    if steps is not None and (steps < 1 or int(steps) != steps):
        errors.append(f"{where}.steps_per_hour: must be a positive integer.")

    return out


def _validate_forcing(config: dict, base: Path, errors: list[str]) -> dict:
    out: dict[str, Any] = {
        "station": None,
        "gridded": {},
        "spatialized": {},
        "radiation": None,
        "pet_method": "Oudin",
        "pet_use": ["t", "lat"],
        "pet_lat": None,
        "pet_daylight_offset": None,
        "variables": set(),
    }
    section = _get_mapping(config, "forcing", errors, required=True)
    if section is None:
        return out
    valid = {
        "file",
        "time",
        "columns",
        "units",
        "ref_elevation",
        "temperature",
        "precipitation",
        "pet",
        "gridded",
        "spatialized",
        "radiation",
    }
    _check_keys(section, valid, "forcing", errors)

    has_station = "file" in section or "columns" in section
    if has_station:
        out["station"] = _validate_station_forcing(section, base, errors)
    out["gridded"] = _validate_gridded_forcing(section.get("gridded"), base, errors)
    out["spatialized"] = _validate_spatialized_forcing(
        section.get("spatialized"), base, errors
    )
    out["radiation"] = _validate_radiation(section.get("radiation"), errors)

    if not has_station and not out["gridded"] and not out["spatialized"]:
        errors.append(
            "forcing: provide a station CSV ('file' and 'columns'), a 'gridded' "
            "section with netCDF sources, and/or a 'spatialized' section with "
            "per-unit CSV sources."
        )

    pet = section.get("pet", {}) or {}
    if not isinstance(pet, dict):
        errors.append("forcing.pet: expected a mapping (method, lat).")
        pet = {}
    _check_keys(pet, {"method", "lat", "use", "daylight_offset"}, "forcing.pet", errors)
    out["pet_method"] = _get_str(pet, "method", "forcing.pet", errors) or "Oudin"
    out["pet_lat"] = _get_number(pet, "lat", "forcing.pet", errors)
    # Hours added to the day length of the vapour-density Hamon (PREVAH and WaSiM
    # add 0.277 h of twilight to it).
    out["pet_daylight_offset"] = _get_number(
        pet, "daylight_offset", "forcing.pet", errors
    )

    # Which variables the pyet method is given. Temperature-only formulations
    # (Oudin, Hamon, McGuinness-Bordne) need just 't' and 'lat', but Hargreaves
    # works from the diurnal range and needs 'tmin' and 'tmax' as well, so the
    # inputs cannot be assumed from the method name.
    use = pet.get("use")
    if use is None:
        out["pet_use"] = ["t", "lat"]
    elif not isinstance(use, list) or not all(isinstance(v, str) for v in use):
        errors.append(
            "forcing.pet.use: expected a list of pyet variable names, e.g. "
            "[t, tmin, tmax, lat]."
        )
    else:
        out["pet_use"] = [str(v) for v in use]
        missing = [
            v
            for v in out["pet_use"]
            if v in {"tmin", "tmax"}
            and v not in set(out["gridded"]) | set(out["spatialized"])
            and v not in set((out["station"] or {}).get("columns", {}))
        ]
        if missing:
            errors.append(
                f"forcing.pet.use lists {', '.join(missing)}, but no source "
                "provides them; add them under 'gridded', 'spatialized' or the "
                "station columns."
            )

    sources = {
        "columns": set((out["station"] or {}).get("columns", {})),
        "gridded": set(out["gridded"]),
        "spatialized": set(out["spatialized"]),
    }
    labels = {
        "columns": "'columns' (station)",
        "gridded": "'gridded'",
        "spatialized": "'spatialized'",
    }
    for first, second in (
        ("columns", "gridded"),
        ("columns", "spatialized"),
        ("gridded", "spatialized"),
    ):
        for variable in sorted(sources[first] & sources[second]):
            errors.append(
                f"forcing: '{variable}' is defined both in {labels[first]} and "
                f"in {labels[second]}; pick one source per variable."
            )
    out["variables"] = set().union(*sources.values())

    declared = sorted(out["variables"] & _RADIATION_NAMES)
    if out["radiation"] is not None and declared:
        errors.append(
            f"forcing.radiation: the solar radiation is also given as a source "
            f"('{declared[0]}'); pick one."
        )

    if out["variables"] and "precipitation" not in out["variables"]:
        errors.append(
            "forcing: a 'precipitation' source is required (in 'columns', "
            "'gridded' or 'spatialized')."
        )
    if out["variables"] and "pet" not in out["variables"]:
        if "temperature" not in out["variables"]:
            errors.append(
                "forcing: a 'temperature' source is required to compute the "
                "PET, since no 'pet' source is given."
            )
    return out


def _validate_subbasins(config: dict, base: Path, errors: list[str]) -> dict | None:
    """The river network: the subbasin table and the hydro units column naming them."""
    section = _get_mapping(config, "subbasins", errors, required=False)
    if section is None:
        return None
    _check_keys(section, {"file", "hydro_units_column"}, "subbasins", errors)

    out: dict[str, Any] = {"ids": [], "names": {}}
    out["file"] = _resolve_file(section, base, "subbasins", errors)
    column = section.get("hydro_units_column", "subbasin")
    if not isinstance(column, str) or not column:
        errors.append("subbasins.hydro_units_column: expected a column name.")
        column = "subbasin"
    out["hydro_units_column"] = column

    if out["file"] is not None:
        try:
            table = pd.read_csv(out["file"])
        except Exception as err:  # noqa: BLE001 - reported as a validation error
            errors.append(f"subbasins.file: cannot read {out['file']}: {err}")
            return out
        for required in ("id", "downstream"):
            if required not in table.columns:
                errors.append(
                    f"subbasins.file: the column '{required}' is required (with "
                    "one row per subbasin)."
                )
        if "id" in table.columns:
            out["ids"] = [int(i) for i in table["id"]]
            if "name" in table.columns:
                out["names"] = {
                    str(name): int(i)
                    for name, i in zip(table["name"], table["id"])
                    if isinstance(name, str) and name
                }
    return out


def _validate_observations(
    config: dict, base: Path, errors: list[str]
) -> list[dict] | None:
    """The gauges: a single mapping (the outlet) or a list, the first being primary."""
    raw = config.get("observations")
    if raw is None:
        return None
    entries = raw if isinstance(raw, list) else [raw]
    if not entries:
        errors.append("observations: expected a mapping or a non-empty list.")
        return None

    out: list[dict] = []
    for index, section in enumerate(entries):
        where = (
            "observations" if not isinstance(raw, list) else f"observations[{index}]"
        )
        if not isinstance(section, dict):
            errors.append(f"{where}: expected a mapping.")
            continue
        _check_keys(
            section,
            {"file", "time", "column", "subbasin", "units", "metric", "weight"},
            where,
            errors,
        )
        entry: dict[str, Any] = {}
        file = _resolve_file(section, base, where, errors)
        entry["file"] = file
        entry["time_column"], entry["time_format"] = _validate_time_section(
            section, where, errors
        )
        column = _get_str(section, "column", where, errors)
        if column is None and "column" not in section:
            errors.append(f"{where}.column: the discharge column name is required.")
        entry["column"] = column
        entry["subbasin"] = section.get("subbasin")  # resolved against the network
        units = section.get("units", "mm")
        if not isinstance(units, str):
            errors.append(f"{where}.units: expected 'mm' or 'm3/s'.")
            units = "mm"
        entry["units"] = units
        entry["metric"] = section.get("metric")
        if entry["metric"] is not None and not isinstance(entry["metric"], str):
            errors.append(f"{where}.metric: expected a metric name.")
        weight = section.get("weight")
        if weight is not None and not isinstance(weight, (int, float)):
            errors.append(f"{where}.weight: expected a number.")
        entry["weight"] = weight

        if file is not None and column is not None:
            available = _csv_columns(file, where, errors)
            needed = {
                f"{where}.time.column": entry["time_column"],
                f"{where}.column": column,
            }
            _check_columns(needed, available, file, errors)
        out.append(entry)
    return out or None


def _validate_periods(config: dict, errors: list[str]) -> Periods | None:
    section = config.get("periods")
    if section is None:
        errors.append(
            "periods: this section is required (declare at least a "
            "'simulation: [start, end]' period)."
        )
        return None

    if isinstance(section, (list, tuple)) and len(section) == 2:
        section = {"simulation": list(section)}
    if not isinstance(section, dict):
        errors.append(
            "periods: expected a mapping (calibration/validation/simulation/"
            "spinup) or a [start, end] pair."
        )
        return None
    valid = {"calibration", "validation", "simulation", "spinup"}
    _check_keys(section, valid, "periods", errors)
    kwargs = {key: section[key] for key in valid & set(section)}
    if "spinup" not in kwargs:
        kwargs["spinup"] = 0
    try:
        return Periods(**kwargs)
    except ConfigurationError as err:
        errors.append(f"periods: {err.args[0]}")
        return None


def _validate_parameters(config: dict, errors: list[str]) -> tuple[dict, dict]:
    """
    Validate the parameters section: a value, or a value with its allowed range.

    A published parameter set does not always fall inside the default range of the
    model, so a parameter can widen its own with ``{value: -1, min: -3, max: 5}``.
    A parameter can also follow a hydro unit property, one value per unit, with
    ``{value: 200, property: mean_annual_snow}`` (the value is the fallback of the
    units lacking it); see :func:`_validate_parameter_properties`.

    Parameters
    ----------
    config
        The project configuration.
    errors
        Collected validation errors, appended to.

    Returns
    -------
    The values by parameter name, and the ranges to widen before setting them.
    """
    section = config.get("parameters")
    if section is None:
        return {}, {}
    if not isinstance(section, dict):
        errors.append(
            "parameters: expected a mapping of parameter name to a value or a "
            "{value, min, max} mapping."
        )
        return {}, {}

    values: dict[str, float] = {}
    ranges: dict[str, tuple[float, float]] = {}
    for name, spec in section.items():
        where = f"parameters.{name}"
        if not isinstance(spec, bool) and isinstance(spec, numbers.Real):
            values[str(name)] = float(spec)
            continue
        if not isinstance(spec, dict):
            errors.append(
                f"{where}: expected a number or a mapping (value, min, max), got "
                f"{spec!r}."
            )
            continue
        _check_keys(spec, {"value", "min", "max", "property"}, where, errors)
        value = _get_number(spec, "value", where, errors)
        if value is None:
            if "value" not in spec:
                errors.append(f"{where}.value: a value is required.")
            continue
        minimum = _get_number(spec, "min", where, errors)
        maximum = _get_number(spec, "max", where, errors)
        if (minimum is None) != (maximum is None):
            errors.append(f"{where}: give both 'min' and 'max', or neither.")
        elif minimum is not None:
            if minimum > maximum:
                errors.append(f"{where}: 'min' ({minimum}) is above 'max' ({maximum}).")
            elif not minimum <= value <= maximum:
                errors.append(
                    f"{where}.value: {value} is outside the range given for it "
                    f"[{minimum}, {maximum}]."
                )
            else:
                ranges[str(name)] = (float(minimum), float(maximum))
        values[str(name)] = float(value)

    return values, ranges


def _validate_parameter_properties(
    config: dict, cfg: dict, errors: list[str]
) -> dict[str, str]:
    """The parameters following a hydro unit property: name -> property.

    The property is a column of the hydro units CSV, declared in
    ``hydro_units.columns``.
    """
    section = config.get("parameters")
    if not isinstance(section, dict):
        return {}
    properties = set((cfg["hydro_units"] or {}).get("other_columns") or {})
    out = {}
    for name, spec in section.items():
        if not isinstance(spec, dict) or "property" not in spec:
            continue
        prop = spec["property"]
        if not isinstance(prop, str) or prop not in properties:
            errors.append(
                f"parameters.{name}.property: {prop!r} is not a hydro unit property; "
                f"declare it in hydro_units.columns."
            )
            continue
        out[str(name)] = prop
    return out


def _validate_data_parameters(config: dict, errors: list[str]) -> dict:
    """Validate the data_parameters section (forcing 'param:' references)."""
    section = config.get("data_parameters")
    if section is None:
        return {}
    if not isinstance(section, dict):
        errors.append(
            "data_parameters: expected a mapping of parameter name to a value "
            "or a {value, min, max} mapping."
        )
        return {}
    out: dict[str, dict] = {}
    for name, spec in section.items():
        where = f"data_parameters.{name}"
        if not isinstance(spec, bool) and isinstance(spec, numbers.Real):
            out[str(name)] = {"value": float(spec), "min": None, "max": None}
            continue
        if not isinstance(spec, dict):
            errors.append(f"{where}: expected a number or a mapping (value, min, max).")
            continue
        _check_keys(spec, {"value", "min", "max"}, where, errors)
        value = _get_number(spec, "value", where, errors)
        if value is None and "value" not in spec:
            errors.append(f"{where}.value: a value is required.")
        out[str(name)] = {
            "value": value,
            "min": _get_number(spec, "min", where, errors),
            "max": _get_number(spec, "max", where, errors),
        }
    return out


_DATABASE_FORMATS = ("csv", "sql", "hdf5")


def _validate_calibration_database(section: dict, errors: list[str]) -> dict | None:
    """Validate 'calibration.database' (keeping every sampled parameter set)."""
    spec = section.get("database")
    if spec is None:
        return None
    where = "calibration.database"
    if isinstance(spec, str):
        spec = {"format": spec}
    if not isinstance(spec, dict):
        errors.append(
            f"{where}: expected a format name ('csv') or a mapping "
            "(format, path, save_simulations)."
        )
        return None
    _check_keys(spec, {"format", "path", "save_simulations"}, where, errors)

    out: dict[str, Any] = {
        "format": "csv",
        "path": None,
        "save_simulations": False,
    }
    fmt = _get_str(spec, "format", where, errors)
    if fmt is not None:
        if fmt not in _DATABASE_FORMATS:
            errors.append(
                f"{where}.format: expected one of "
                f"{', '.join(_DATABASE_FORMATS)}, got '{fmt}'."
            )
        else:
            out["format"] = fmt

    path = _get_str(spec, "path", where, errors)
    if path is not None:
        out["path"] = path

    save_simulations = spec.get("save_simulations")
    if save_simulations is not None:
        if not isinstance(save_simulations, bool):
            errors.append(
                f"{where}.save_simulations: expected true or false, got "
                f"{save_simulations!r}."
            )
        else:
            out["save_simulations"] = save_simulations

    return out


def _validate_calibration_options(section: dict, errors: list[str]) -> dict:
    """Validate 'calibration.options', the algorithm's own settings.

    They are forwarded to the SPOTPY algorithm's ``sample()``, which is where
    the knobs live (SCE-UA's ``ngs``, ``kstop``, ``pcento``, ``peps``; DDS's
    ``trials``; ...). Their names and meanings belong to SPOTPY, so they are not
    enumerated here: only their shape is checked, and an unknown one fails when
    the calibration starts.
    """
    options = section.get("options")
    if options is None:
        return {}
    where = "calibration.options"
    if not isinstance(options, dict):
        errors.append(
            f"{where}: expected a mapping of the algorithm's settings, e.g. "
            "{ngs: 8, kstop: 20} for sceua."
        )
        return {}

    out: dict[str, Any] = {}
    for name, value in options.items():
        if not isinstance(name, str):
            errors.append(f"{where}: the setting names must be strings, got {name!r}.")
            continue
        if isinstance(value, (dict, list)):
            errors.append(f"{where}.{name}: expected a single value, got {value!r}.")
            continue
        out[str(name)] = value
    return out


def _validate_calibration_link(section: dict, errors: list[str]) -> dict:
    """Validate 'calibration.link', collapsing parameters into one freedom.

    A mapping {dependent: driver}: the dependent always takes the driver's value
    and is dropped from the calibrated vector, so the pair costs one dimension
    instead of two. The driver can also be a mapping {driver, factor}: the
    dependent then takes the driver's value times the factor, a number or the
    name of a parameter. A name the model does not know defines a new parameter,
    which only drives the link (its value and range go in the 'parameters'
    section, and it is calibrated when listed in 'calibration.parameters'), e.g.
    a snow correction at least as large as the rain one:

        link: {snow_corr_factor: {driver: rain_corr_factor, factor: snow_rain_ratio}}

    With ``out_of_range: reject``, the dependent's range may be narrower than the
    products can reach: a set whose dependent falls outside is rejected by the
    calibration (e.g. that snow factor capped at 1.5).

    Returns {dependent: (driver, factor, out_of_range)}.
    """
    spec = section.get("link")
    if spec is None:
        return {}
    where = "calibration.link"
    if not isinstance(spec, dict):
        errors.append(
            f"{where}: expected a mapping of parameter to the parameter it "
            "follows, e.g. {rain_correction_factor: snow_correction_factor}."
        )
        return {}
    out = {}
    for dependent, target in spec.items():
        if isinstance(target, dict):
            _check_keys(
                target,
                {"driver", "factor", "out_of_range"},
                f"{where}.{dependent}",
                errors,
            )
            driver = target.get("driver")
            factor = target.get("factor", 1.0)
            out_of_range = target.get("out_of_range", "error")
        else:
            driver, factor, out_of_range = target, 1.0, "error"
        if out_of_range not in ("error", "reject"):
            errors.append(
                f"{where}.{dependent}.out_of_range: expected 'error' or 'reject', "
                f"got {out_of_range!r}."
            )
            continue
        if not isinstance(dependent, str) or not isinstance(driver, str):
            errors.append(f"{where}: the parameter names must be strings.")
            continue
        if isinstance(factor, bool) or not isinstance(factor, (int, float, str)):
            errors.append(
                f"{where}.{dependent}.factor: expected a number or a parameter "
                f"name, got {factor!r}."
            )
            continue
        if not isinstance(factor, str):
            factor = float(factor)
        out[str(dependent)] = (str(driver), factor, out_of_range)
    return out


def _validate_calibration_scale(section: dict, errors: list[str]) -> dict:
    """Validate 'calibration.scale': {parameter: 'linear' | 'log' | 'asinh'}.

    Overrides the space a parameter is sampled and calibrated in (by default
    the one of its spec: log for positive ranges spanning two orders of
    magnitude, see :class:`~hydrobricks.parameters.ParamSpec`).
    """
    from hydrobricks.parameters import SCALES

    spec = section.get("scale")
    if spec is None:
        return {}
    where = "calibration.scale"
    if not isinstance(spec, dict):
        errors.append(
            f"{where}: expected a mapping of parameter to its scale "
            f"({', '.join(SCALES)}), e.g. {{k_slow_1: linear}}."
        )
        return {}
    out = {}
    for name, scale in spec.items():
        if scale not in SCALES:
            errors.append(
                f"{where}.{name}: expected one of {', '.join(SCALES)}, got {scale!r}."
            )
            continue
        out[str(name)] = str(scale)
    return out


def _validate_calibration(config: dict, errors: list[str]) -> dict | None:
    """Validate the calibration section (how to calibrate the parameters)."""
    section = config.get("calibration")
    if section is None:
        return None
    if not isinstance(section, dict):
        errors.append(
            "calibration: expected a mapping (algorithm, repetitions, "
            "objective, transform, parameters)."
        )
        return None
    valid = {
        "algorithm",
        "repetitions",
        "objective",
        "transform",
        "parameters",
        "database",
        "options",
        "seed",
        "link",
        "scale",
    }
    _check_keys(section, valid, "calibration", errors)

    out = {
        "algorithm": section.get("algorithm", "dds"),
        "repetitions": section.get("repetitions"),
        "objective": section.get("objective"),
        "transform": section.get("transform"),
        "parameters": section.get("parameters"),
        "database": _validate_calibration_database(section, errors),
        "options": _validate_calibration_options(section, errors),
        "seed": section.get("seed"),
        "link": _validate_calibration_link(section, errors),
        "scale": _validate_calibration_scale(section, errors),
    }
    if out["seed"] is not None and not isinstance(out["seed"], int):
        errors.append(f"calibration.seed: expected an integer, got {out['seed']!r}.")
        out["seed"] = None
    if not isinstance(out["algorithm"], str):
        errors.append(
            f"calibration.algorithm: expected an algorithm name (e.g. 'dds'), "
            f"got {out['algorithm']!r}."
        )
    reps = out["repetitions"]
    # 0 is a study job run with the parameter values of the file (no calibration).
    if reps is not None and (
        isinstance(reps, bool) or not isinstance(reps, int) or reps < 0
    ):
        errors.append(
            f"calibration.repetitions: expected a positive integer (or 0 for no "
            f"calibration), got {reps!r}."
        )
    if out["objective"] is not None and not isinstance(out["objective"], str):
        errors.append(
            f"calibration.objective: expected a metric name (e.g. 'kge_2012'), "
            f"got {out['objective']!r}."
        )
    if out["transform"] is not None:
        from hydrobricks.evaluation.transforms import DischargeTransform

        # A list: the objective is the mean of the metric over the transforms.
        specs = out["transform"]
        if not isinstance(specs, list):
            specs = [specs]
        elif not specs:
            errors.append("calibration.transform: the list of transforms is empty.")
        for spec in specs:
            try:
                DischargeTransform.from_spec(spec)
            except (HydroBricksError, ValueError, TypeError) as err:
                message = err.args[0] if getattr(err, "args", None) else str(err)
                errors.append(f"calibration.transform: {message}")
    params = out["parameters"]
    if params is not None and (
        not isinstance(params, list) or not all(isinstance(p, str) for p in params)
    ):
        errors.append(
            "calibration.parameters: expected a list of parameter names to "
            "calibrate."
        )
        out["parameters"] = None
    return out


_ENSEMBLE_SELECTION_KEYS = ("keep", "threshold", "quantile", "pareto")


def _validate_ensemble(config: dict, errors: list[str]) -> dict | None:
    """Validate the ensemble section (keeping and running several sets).

    Two roles in one section: which sets a calibration retains (the selection
    keys, see :meth:`ParameterEnsemble.select`), and how they are then run and
    scored. A section with ``file`` alone runs the sets of an existing file.
    """
    section = config.get("ensemble")
    if section is None:
        return None
    if not isinstance(section, dict):
        errors.append(
            "ensemble: expected a mapping (keep, threshold, file, metrics, ...)."
        )
        return None
    valid = {
        "keep",
        "threshold",
        "quantile",
        "pareto",
        "dedup_tol",
        "objective",
        "file",
        "metrics",
        "transforms",
        "quantiles",
        "save",
        "keep_discharge",
        "workers",
        "plot",
    }
    _check_keys(section, valid, "ensemble", errors)

    out: dict[str, Any] = {
        "keep": None,
        "threshold": None,
        "quantile": None,
        "pareto": False,
        "dedup_tol": 0.0,
        "objective": None,
        "file": "parameter_sets.csv",
        "metrics": None,
        "transforms": None,
        "quantiles": [0.05, 0.5, 0.95],
        "save": True,
        "keep_discharge": True,
        "workers": 1,
        "plot": False,
    }

    keep = section.get("keep")
    if keep is not None:
        if isinstance(keep, bool) or not isinstance(keep, int) or keep < 1:
            errors.append(
                f"ensemble.keep: expected the number of sets to keep (a positive "
                f"integer), got {keep!r}."
            )
        else:
            out["keep"] = int(keep)

    workers = section.get("workers")
    if workers is not None:
        if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
            errors.append(
                f"ensemble.workers: expected the number of sets run at the same "
                f"time (a positive integer), got {workers!r}."
            )
        else:
            out["workers"] = int(workers)

    for key in ("threshold", "quantile", "dedup_tol"):
        value = section.get(key)
        if value is None:
            continue
        number = _get_number(section, key, "ensemble", errors)
        if number is None:
            continue
        if key == "quantile" and not 0.0 <= number < 1.0:
            errors.append(
                f"ensemble.quantile: expected a quantile in [0, 1), got {number}."
            )
            continue
        if key == "dedup_tol" and number < 0:
            errors.append(
                f"ensemble.dedup_tol: expected a fraction of the parameter range "
                f"(0 or more), got {number}."
            )
            continue
        out[key] = float(number)

    pareto = _get_bool(section, "pareto", "ensemble", errors)
    if pareto is not None:
        out["pareto"] = pareto

    for key in ("save", "keep_discharge", "plot"):
        value = _get_bool(section, key, "ensemble", errors)
        if value is not None:
            out[key] = value

    objective = _get_str(section, "objective", "ensemble", errors)
    if objective is not None:
        out["objective"] = objective

    file = _get_str(section, "file", "ensemble", errors)
    if file is not None:
        out["file"] = file

    metrics = section.get("metrics")
    if metrics is not None:
        if isinstance(metrics, str):
            metrics = [metrics]
        if not isinstance(metrics, list) or not all(
            isinstance(m, str) for m in metrics
        ):
            errors.append("ensemble.metrics: expected a list of metric names.")
        else:
            out["metrics"] = list(metrics)

    transforms = section.get("transforms")
    if transforms is not None:
        if not isinstance(transforms, list):
            transforms = [transforms]
        from hydrobricks.evaluation.transforms import DischargeTransform

        for spec in transforms:
            try:
                DischargeTransform.from_spec(None if spec in (None, "none") else spec)
            except (HydroBricksError, ValueError, TypeError) as err:
                message = err.args[0] if getattr(err, "args", None) else str(err)
                errors.append(f"ensemble.transforms: {message}")
        out["transforms"] = list(transforms)

    quantiles = section.get("quantiles")
    if quantiles is not None:
        if not isinstance(quantiles, list) or not quantiles:
            errors.append(
                "ensemble.quantiles: expected a non-empty list of quantiles "
                "(e.g. [0.05, 0.5, 0.95])."
            )
        else:
            values = []
            for value in quantiles:
                if (
                    isinstance(value, bool)
                    or not isinstance(value, numbers.Real)
                    or not 0.0 <= float(value) <= 1.0
                ):
                    errors.append(
                        f"ensemble.quantiles: expected numbers in [0, 1], got "
                        f"{value!r}."
                    )
                else:
                    values.append(float(value))
            if values:
                out["quantiles"] = values

    selects = any(section.get(key) is not None for key in _ENSEMBLE_SELECTION_KEYS)
    if not selects and "file" not in section:
        errors.append(
            "ensemble: nothing to do; declare how the sets are selected from the "
            "calibration ('keep' and/or 'threshold') or the 'file' holding them."
        )
    out["selects"] = selects
    return out


def _check_lateral_processes(cfg: dict, errors: list[str]) -> None:
    """A lateral process needs to know how the hydro units are connected.

    Without the connectivity table the process has no target unit and silently
    redistributes nothing, which is worse than an error: the run looks fine and
    the process is simply absent.
    """
    options = (cfg.get("model") or {}).get("options") or {}
    lateral = sorted(
        str(value)
        for value in options.values()
        if isinstance(value, str) and value.startswith("transport:")
    )
    if not lateral:
        return
    if (cfg.get("hydro_units") or {}).get("connectivity") is None:
        errors.append(
            f"hydro_units.connectivity: required by the lateral process(es) "
            f"{', '.join(lateral)}, which move water between hydro units. "
            "Compute the table once with Catchment.calculate_connectivity and "
            "declare it here (without it the process has no target unit and "
            "does nothing)."
        )


def _validate_cross_checks(cfg: dict, errors: list[str]) -> None:
    """Checks spanning several sections (gridded forcing vs hydro units, PET)."""
    hu = cfg["hydro_units"]
    fc = cfg["forcing"]
    _check_land_covers(cfg, errors)
    _check_lateral_processes(cfg, errors)
    gridded = fc.get("gridded") or {}
    has_catchment = hu.get("outline") is not None and hu.get("dem") is not None

    if (
        gridded
        and hu.get("unit_ids_raster") is None
        and hu.get("discretization") is None
    ):
        errors.append(
            "hydro_units.unit_ids_raster: required with gridded forcing (a "
            "raster of the hydro unit ids, used to aggregate the grid cells)."
        )
    for variable, spec in gridded.items():
        if spec.get("apply_data_gradient") and not has_catchment:
            errors.append(
                f"forcing.gridded.{variable}.apply_data_gradient: requires "
                "'outline' and 'dem' in the hydro_units section (a DEM is "
                "needed to derive the gradients from the data)."
            )

    if fc.get("radiation") is not None:
        if not has_catchment:
            errors.append(
                "forcing.radiation: requires 'outline' and 'dem' in the hydro_units "
                "section (the radiation is computed from the catchment DEM)."
            )
        if hu.get("unit_ids_raster") is None and hu.get("discretization") is None:
            errors.append(
                "forcing.radiation: requires a 'discretization' or a "
                "'unit_ids_raster' in the hydro_units section (a raster of the hydro "
                "unit ids, used to aggregate the radiation grid)."
            )

    variables = fc.get("variables") or set()
    if variables and "pet" not in variables:
        if fc.get("pet_lat") is None and not has_catchment:
            errors.append(
                "forcing.pet.lat: required to compute the PET, since "
                "there is no 'pet' forcing source (provide a PET source, the "
                "catchment latitude, or an outline/dem to derive it from)."
            )

    # Every 'param:' forcing reference needs a data_parameters entry.
    station = fc.get("station") or {}
    references = [
        value
        for value in (
            station.get("temperature_gradient"),
            station.get("precip_gradient"),
            station.get("precip_correction_factor"),
        )
        if isinstance(value, str)
    ]
    for reference in references:
        name = reference.split(":", 1)[1]
        if name not in cfg["data_parameters"]:
            errors.append(
                f"forcing: '{reference}' has no matching entry in the "
                "data_parameters section (define its value and range there)."
            )


def _check_land_covers(cfg: dict, errors: list[str]) -> None:
    """Check the land covers the model declares against the hydro units data.

    The covers are declared on the model (its ``land_cover_types`` /
    ``land_cover_names`` options) and their areas come either from the hydro units
    CSV ('columns_areas') or from a data source ('land_covers').
    """
    hu = cfg["hydro_units"]
    names = cfg["model"].get("land_cover_names") or []
    types = cfg["model"].get("land_cover_types") or []
    glacier_names = [name for name, kind in zip(names, types) if kind == "glacier"]
    glacier = (hu.get("land_covers") or {}).get("glacier")
    columns_areas = hu.get("columns_areas")

    if glacier is not None:
        if len(glacier_names) > 2:
            errors.append(
                "hydro_units.land_covers.glacier: a glacier extent initializes "
                "one glacier cover, or two split at the equilibrium line (ice "
                f"and firn); the model declares {len(glacier_names)}."
            )
        elif len(glacier_names) == 2 and glacier["ela"] is None:
            errors.append(
                "hydro_units.land_covers.glacier.ela: required to split the "
                "glacier extent between the two declared glacier covers "
                f"('{glacier_names[0]}' below the equilibrium line altitude, "
                f"'{glacier_names[1]}' above it)."
            )
    elif glacier_names and columns_areas is None:
        errors.append(
            "hydro_units.land_covers.glacier: the model declares the glacier "
            f"cover(s) {', '.join(glacier_names)}, but no glacier extent "
            "('outline' or 'ice_thickness') and no 'columns_areas' give their "
            "area."
        )

    if columns_areas is not None and names:
        unknown = [cover for cover in columns_areas if cover not in names]
        missing = [cover for cover in names if cover not in columns_areas]
        if unknown or missing:
            errors.append(
                "hydro_units.columns_areas: one area column per land cover of "
                f"the model is required ({', '.join(names)}); "
                + (f"unknown: {', '.join(unknown)}. " if unknown else "")
                + (f"missing: {', '.join(missing)}." if missing else "")
            )


_GLACIER_EVOLUTION_METHODS = {
    "delta_h": "ActionGlacierEvolutionDeltaH",
    "area_scaling": "ActionGlacierEvolutionAreaScaling",
}
_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _validate_actions(config: dict, base: Path, errors: list[str]) -> dict:
    """Validate the optional 'actions' section (dynamic changes during the run)."""
    section = config.get("actions")
    if section is None:
        return {}
    if not isinstance(section, dict):
        errors.append(
            "actions: expected a mapping of action name to its settings, e.g. "
            "{glacier_evolution: {method: delta_h, lookup_tables: <dir>}}."
        )
        return {}
    _check_keys(section, {"glacier_evolution", "snow_to_ice"}, "actions", errors)

    out: dict[str, Any] = {}
    glacier_evolution = section.get("glacier_evolution")
    if glacier_evolution is not None:
        out["glacier_evolution"] = _validate_glacier_evolution(
            glacier_evolution, base, errors
        )
    snow_to_ice = section.get("snow_to_ice")
    if snow_to_ice is not None and snow_to_ice is not False:
        out["snow_to_ice"] = _validate_snow_to_ice(snow_to_ice, errors)
    return out


def _validate_glacier_evolution(spec: Any, base: Path, errors: list[str]) -> dict:
    """Validate 'actions.glacier_evolution' (a precomputed lookup table)."""
    where = "actions.glacier_evolution"
    out: dict[str, Any] = {
        "method": "delta_h",
        "lookup_tables": None,
        "land_cover": "glacier",
        "update_month": "October",
        "filename_area": "glacier_evolution_lookup_table_area.csv",
        "filename_volume": "glacier_evolution_lookup_table_volume.csv",
    }
    if not isinstance(spec, dict):
        errors.append(
            f"{where}: expected a mapping (method, lookup_tables, land_cover, "
            "update_month)."
        )
        return out
    _check_keys(spec, set(out), where, errors)

    method = _get_str(spec, "method", where, errors) or out["method"]
    if method not in _GLACIER_EVOLUTION_METHODS:
        errors.append(
            f"{where}.method: expected one of "
            f"{', '.join(sorted(_GLACIER_EVOLUTION_METHODS))}, got '{method}'."
        )
    out["method"] = method

    for key in ("filename_area", "filename_volume"):
        name = _get_str(spec, key, where, errors)
        if name is not None:
            out[key] = name

    if "lookup_tables" not in spec:
        errors.append(
            f"{where}.lookup_tables: the directory holding the precomputed "
            "lookup tables is required (produced by GlacierEvolutionDeltaH / "
            "GlacierEvolutionAreaScaling, see the preprocessing examples)."
        )
    else:
        tables = _resolve_optional_path(spec, "lookup_tables", base, where, errors)
        if tables is not None:
            if not tables.is_dir():
                errors.append(
                    f"{where}.lookup_tables: '{tables}' is not a directory (it "
                    "must hold the area and volume lookup table CSVs)."
                )
            else:
                for key in ("filename_area", "filename_volume"):
                    if not (tables / out[key]).is_file():
                        errors.append(
                            f"{where}.lookup_tables: '{out[key]}' is missing from "
                            f"'{tables}'."
                        )
            out["lookup_tables"] = tables

    land_cover = _get_str(spec, "land_cover", where, errors)
    if land_cover is not None:
        out["land_cover"] = land_cover

    month = _get_month(spec, "update_month", where, errors)
    if month is not None:
        out["update_month"] = month

    return out


def _get_month(spec: dict, key: str, where: str, errors: list[str]) -> str | int | None:
    """A month given by its English name or its number (1-12)."""
    month = spec.get(key)
    if month is None:
        return None
    if isinstance(month, bool) or not isinstance(month, (str, int)):
        errors.append(
            f"{where}.{key}: expected a month name or number (1-12), got {month!r}."
        )
    elif isinstance(month, int) and not 1 <= month <= 12:
        errors.append(f"{where}.{key}: expected a number in 1-12, got {month}.")
    elif isinstance(month, str) and month.capitalize() not in _MONTH_NAMES:
        errors.append(
            f"{where}.{key}: unknown month '{month}'; expected an English month "
            "name or a number in 1-12."
        )
    else:
        return month
    return None


def _validate_snow_to_ice(spec: Any, errors: list[str]) -> dict:
    """Validate 'actions.snow_to_ice' (the yearly snow-to-ice transformation)."""
    where = "actions.snow_to_ice"
    out: dict[str, Any] = {
        "land_cover": ["glacier"],
        "update_month": "September",
        "update_day": 30,
    }
    if spec is True or spec == {}:
        return out  # the defaults
    if not isinstance(spec, dict):
        errors.append(
            f"{where}: expected a mapping (land_cover, update_month, update_day) "
            "or 'true' for the defaults."
        )
        return out
    _check_keys(spec, set(out), where, errors)

    land_cover = spec.get("land_cover")
    if land_cover is not None:
        if isinstance(land_cover, str):
            out["land_cover"] = [land_cover]
        elif (
            isinstance(land_cover, list)
            and land_cover
            and all(isinstance(name, str) for name in land_cover)
        ):
            out["land_cover"] = list(land_cover)
        else:
            errors.append(
                f"{where}.land_cover: expected a glacier land cover name or a list "
                f"of them, got {land_cover!r}."
            )

    month = _get_month(spec, "update_month", where, errors)
    if month is not None:
        out["update_month"] = month

    day = spec.get("update_day")
    if day is not None:
        if isinstance(day, bool) or not isinstance(day, int) or not 1 <= day <= 31:
            errors.append(f"{where}.update_day: expected a day in 1-31, got {day!r}.")
        else:
            out["update_day"] = day

    return out


def _validate_prevah(config: dict, cfg: dict, errors: list[str]) -> dict | None:
    """Validate the PREVAH cover tables section (PREVAH-UniBE only)."""
    section = _get_mapping(config, "prevah", errors, required=False)
    if section is None:
        return None
    _check_keys(
        section,
        {"cover_classes", "available_water_content", "soil_depth"},
        "prevah",
        errors,
    )
    model_class = (cfg["model"] or {}).get("class")
    from hydrobricks.models import PrevahUniBE

    if model_class is not None and not (
        isinstance(model_class, type) and issubclass(model_class, PrevahUniBE)
    ):
        errors.append("prevah: this section applies to the 'prevah_unibe' model only.")

    from hydrobricks.land_covers import PREVAH_COVER_TYPES

    classes = section.get("cover_classes") or {}
    if not isinstance(classes, dict):
        errors.append("prevah.cover_classes: expected a mapping of cover to class.")
        classes = {}
    for cover, cover_class in classes.items():
        if cover_class not in PREVAH_COVER_TYPES:
            errors.append(
                f"prevah.cover_classes.{cover}: unknown PREVAH cover class "
                f"'{cover_class}'{_suggest(str(cover_class), set(PREVAH_COVER_TYPES))}."
            )

    # The soil comes from hydro unit properties, i.e. columns of the hydro units CSV.
    properties = set((cfg["hydro_units"] or {}).get("other_columns") or {})
    out = {"cover_classes": dict(classes)}
    for key in ("available_water_content", "soil_depth"):
        name = section.get(key)
        if name is not None and name not in properties:
            errors.append(
                f"prevah.{key}: '{name}' is not a hydro unit property; declare it in "
                f"hydro_units.columns."
            )
        out[key] = name
    if out["soil_depth"] is not None and out["available_water_content"] is None:
        errors.append(
            "prevah.soil_depth: the soil depth caps the rooting depth of the field "
            "capacity, which needs 'available_water_content' too."
        )
    return out


def _apply_prevah_tables(
    model: Any, parameters: Any, hydro_units: Any, spec: dict, errors: list[str]
) -> None:
    """Apply PREVAH's cover tables to the soil-bearing and canopy covers.

    Every cover stands for a PREVAH cover class: its own name, or the one given in
    ``cover_classes``. Each then gets the monthly canopy tables of its class (the
    covers named after a class already have them from generate_parameters), the
    monthly albedo of its soil store, and, from the soil of each hydro unit, the
    monthly field capacity of its soil store. The covers are taken one by one, so
    the soil stores must be per cover (``share_soil: false``) as soon as there are
    several soil-bearing covers. PREVAH's percolation tables are left out: they are
    set per hydrotope (one cover class per unit) and depend on ``cu_perc``.
    """
    from hydrobricks.land_covers import PREVAH_COVER_TYPES

    classes = spec["cover_classes"]
    unknown = sorted(set(classes) - set(model.land_cover_names))
    if unknown:
        errors.append(
            f"prevah.cover_classes: {', '.join(unknown)} is not a land cover of the "
            f"model (declared: {', '.join(model.land_cover_names)})."
        )
        return

    awc = depth = None
    if spec["available_water_content"] is not None:
        awc = hydro_units.get(spec["available_water_content"]).astype(float)
    if spec["soil_depth"] is not None:
        depth = hydro_units.get(spec["soil_depth"]).astype(float)

    soil_covers = []
    for name, cover_type in zip(model.land_cover_names, model.land_cover_types):
        if cover_type in ("glacier", "water"):
            continue
        cover_class = classes.get(name, name)
        if cover_class not in PREVAH_COVER_TYPES:
            errors.append(
                f"prevah: the land cover '{name}' is not named after a PREVAH cover "
                f"class; give its class in prevah.cover_classes."
            )
            continue
        soil_covers.append((name, cover_class))

    if (
        awc is not None
        and len(soil_covers) > 1
        and not parameters.has(f"fc_{soil_covers[0][0]}")
    ):
        errors.append(
            "prevah.available_water_content: the field capacity is set per cover, "
            "which needs a soil store per cover (model option 'share_soil: false')."
        )
        return

    for name, cover_class in soil_covers:
        if name != cover_class and (
            parameters.has(f"ic_{name}") or parameters.has("ic")
        ):
            model.apply_cover_parameters(parameters, cover_class, cover_name=name)
        if parameters.has(f"albedo_land_{name}") or parameters.has("albedo_land"):
            model.apply_cover_albedo(
                parameters, hydro_units, cover_class, cover_name=name
            )
        if awc is not None:
            model.apply_cover_field_capacity(
                parameters,
                hydro_units,
                cover_class,
                available_water_content=awc,
                soil_depth=depth,
                cover_name=name,
            )


def _validate_config(config: dict, base: Path, errors: list[str]) -> dict:
    _check_keys(config, _TOP_LEVEL_KEYS, "project", errors)
    for key in _REQUIRED_TOP_LEVEL_KEYS:
        if key not in config:
            errors.append(f"{key}: this section is required.")

    cfg = {
        "model": _validate_model(config, base, errors),
        "hydro_units": _validate_hydro_units(config, base, errors),
        "subbasins": _validate_subbasins(config, base, errors),
        "forcing": _validate_forcing(config, base, errors),
        "observations": _validate_observations(config, base, errors),
        "periods": _validate_periods(config, errors),
        "parameters": {},
        "parameter_ranges": {},
        "data_parameters": _validate_data_parameters(config, errors),
        "actions": _validate_actions(config, base, errors),
        "calibration": _validate_calibration(config, errors),
        "ensemble": _validate_ensemble(config, errors),
    }
    cfg["prevah"] = _validate_prevah(config, cfg, errors)
    cfg["parameters"], cfg["parameter_ranges"] = _validate_parameters(config, errors)
    cfg["parameter_properties"] = _validate_parameter_properties(config, cfg, errors)
    _validate_cross_checks(cfg, errors)
    _validate_network_checks(cfg, errors)

    if cfg["calibration"] is not None:
        if cfg["observations"] is None:
            errors.append(
                "calibration: an 'observations' section is required to calibrate."
            )
        if cfg["periods"] is not None and cfg["periods"].calibration is None:
            errors.append(
                "calibration: declare a calibration period in the 'periods' " "section."
            )

    if cfg["ensemble"] is not None:
        if cfg["ensemble"]["selects"] and cfg["calibration"] is None:
            errors.append(
                "ensemble: the sets are selected out of a calibration; add a "
                "'calibration' section, or declare only the 'file' holding the "
                "sets to run."
            )
        if cfg["observations"] is None and cfg["ensemble"]["metrics"]:
            errors.append(
                "ensemble.metrics: an 'observations' section is required to "
                "score the sets."
            )

    output = config.get("output")
    if output is not None and not isinstance(output, str):
        errors.append(f"output: expected a directory path, got {output!r}.")
        output = None
    out_dir = Path(output) if output is not None else Path("output")
    if not out_dir.is_absolute():
        out_dir = base / out_dir
    cfg["output"] = out_dir

    cache = config.get("cache")
    if cache is not None and not isinstance(cache, str):
        errors.append(f"cache: expected a directory path, got {cache!r}.")
        cache = None
    cache_dir = Path(cache) if cache is not None else out_dir / "cache"
    if not cache_dir.is_absolute():
        cache_dir = base / cache_dir
    cfg["cache"] = cache_dir

    cfg["base_dir"] = base
    return cfg


# --- Build ------------------------------------------------------------------


def _validate_network_checks(cfg: dict, errors: list[str]) -> None:
    """Tie the subbasins, the hydro units column and the gauges together."""
    network = cfg["subbasins"]
    hu = cfg["hydro_units"]
    if network is not None:
        column = network["hydro_units_column"]
        if hu.get("discretization") is not None:
            errors.append(
                "subbasins: the subbasin of each hydro unit must come from the "
                "hydro units 'file' (a column naming it); it cannot be derived "
                "from the DEM discretization yet."
            )
        elif hu.get("file") is not None:
            available = _csv_columns(hu["file"], "hydro_units", errors) or []
            if column not in available:
                errors.append(
                    f"subbasins.hydro_units_column: the column '{column}' is not "
                    f"in {hu['file']}."
                )
            else:
                other = dict(hu.get("other_columns") or {})
                other.setdefault("subbasin", column)
                hu["other_columns"] = other

    observations = cfg["observations"] or []
    for index, entry in enumerate(observations):
        where = "observations" if len(observations) == 1 else f"observations[{index}]"
        subbasin = entry["subbasin"]
        if subbasin is None:
            continue
        if network is None:
            errors.append(
                f"{where}.subbasin: a gauge on a subbasin needs a 'subbasins' "
                "section declaring the river network."
            )
            continue
        if isinstance(subbasin, bool) or not isinstance(subbasin, (int, str)):
            errors.append(f"{where}.subbasin: expected a subbasin ID or name.")
            continue
        if isinstance(subbasin, str):
            if subbasin not in network["names"]:
                errors.append(
                    f"{where}.subbasin: unknown subbasin name '{subbasin}' (declared: "
                    f"{sorted(network['names']) or 'none'})."
                )
                continue
            entry["subbasin"] = network["names"][subbasin]
        elif network["ids"] and subbasin not in network["ids"]:
            errors.append(
                f"{where}.subbasin: unknown subbasin ID {subbasin} (declared: "
                f"{network['ids']})."
            )


def _parameter_label(param: Parameter) -> str:
    if param.aliases:
        return param.aliases[0]
    component = param.component
    if isinstance(component, list):
        component = "/".join(component)
    return f"{component}:{param.name}"


def _parameter_range(param: Parameter) -> str:
    return f"[{param.min}..{param.max}]"


def _check_parameter_names(
    parameter_set: ParameterSet,
    values: dict | list,
    errors: list[str],
    section: str = "parameters",
) -> None:
    known: set[str] = set()
    labels = []
    for param in parameter_set.get_model_parameters():
        known.add(f"{param.component}:{param.name}")
        known.update(param.aliases)
        labels.append(f"{_parameter_label(param)} {_parameter_range(param)}")
    for name in values:
        if not parameter_set.has(name):
            errors.append(
                f"{section}.{name}: unknown parameter for this model"
                f"{_suggest(name, known)}. Model parameters: "
                f"{', '.join(labels)}."
            )


def _check_catchment_dependencies() -> None:
    """Fail early with the package list if a Catchment cannot be built."""
    from hydrobricks._optional import (
        HAS_GEOPANDAS,
        HAS_PYPROJ,
        HAS_RASTERIO,
        HAS_SHAPELY,
    )

    if not (HAS_GEOPANDAS and HAS_SHAPELY and HAS_RASTERIO and HAS_PYPROJ):
        raise DependencyError(
            "Using a catchment outline/DEM (delineation or gradients from "
            "gridded data) requires the optional packages geopandas, shapely, "
            "rasterio and pyproj.",
            operation="hydro_units.outline/dem",
            install_command="pip install geopandas shapely rasterio pyproj",
        )


def _check_gridded_dependencies() -> None:
    """Fail early with the package list if gridded forcing cannot be read."""
    from hydrobricks._optional import (
        HAS_NETCDF,
        HAS_RASTERIO,
        HAS_RIOXARRAY,
        HAS_XARRAY,
    )

    if not (HAS_XARRAY and HAS_RIOXARRAY and HAS_RASTERIO and HAS_NETCDF):
        raise DependencyError(
            "Gridded forcing requires the optional packages xarray, rioxarray, "
            "rasterio and netCDF4.",
            operation="forcing.gridded",
            install_command="pip install xarray rioxarray rasterio netCDF4",
        )


def _initialize_land_covers(catchment: Any, land_covers: dict, model: Model) -> None:
    """Set the land cover fractions of the hydro units from their data sources.

    A glacier extent (an outline or an ice-thickness raster) initializes the glacier
    cover of every hydro unit, split at the equilibrium line altitude when the model
    declares two glacier covers (ice below, firn above). A model without a glacier
    cover ignores the source: its glacierized area stays in the soil cover, so the
    same catchment description serves every model of a comparison.
    """
    glacier = (land_covers or {}).get("glacier")
    if glacier is None:
        return

    glacier_covers = [
        name
        for name, kind in zip(model.land_cover_names, model.land_cover_types)
        if kind == "glacier"
    ]
    if not glacier_covers:
        logger.warning(
            "The model declares no glacier land cover: the glacier extent of "
            "hydro_units.land_covers is ignored (the glacierized area stays in "
            "the soil cover)."
        )
        return

    from hydrobricks.preprocessing import (
        initialize_glacier_cover_from_extent,
        initialize_glacier_covers_split_by_elevation,
    )

    if glacier["outline"] is not None:
        source: dict[str, Any] = {"glacier_outline": glacier["outline"]}
    else:
        source = {"ice_thickness": glacier["ice_thickness"]}

    if len(glacier_covers) == 1:
        initialize_glacier_cover_from_extent(
            catchment, land_cover=glacier_covers[0], **source
        )
    else:
        # The validation guarantees the ELA and at most two glacier covers here.
        initialize_glacier_covers_split_by_elevation(
            catchment,
            ela=glacier["ela"],
            ice_cover=glacier_covers[0],
            firn_cover=glacier_covers[1],
            **source,
        )


def _build_project(
    cfg: dict, config: dict, path: Path | None, errors: list[str], setup: bool
) -> Project:
    periods: Periods = cfg["periods"]
    start_date, end_date = periods.full_span.bounds

    cfg["output"].mkdir(parents=True, exist_ok=True)

    # Model: a pre-built model by name, or a custom structure. It is built first
    # because its land covers are the ones the hydro units carry.
    try:
        if "structure" in cfg["model"]:
            from hydrobricks.models.custom import CustomModel

            model = CustomModel(cfg["model"]["structure"], **cfg["model"]["options"])
        else:
            model = cfg["model"]["class"](**cfg["model"]["options"])
    except (TypeError, RuntimeError, HydroBricksError) as err:
        # The message is args[0]; str(err) would render the whole args tuple.
        message = err.args[0] if getattr(err, "args", None) else str(err)
        errors.append(f"model: {message}")
        _raise_if_errors(errors, path)
        raise AssertionError("unreachable")  # pragma: no cover

    _check_radiation_needed(model, cfg["forcing"], errors)

    # Hydro units: loaded from a CSV or delineated from the DEM, optionally
    # within a Catchment (needed for the delineation and to derive elevation
    # gradients from gridded data).
    hu_cfg = cfg["hydro_units"]
    catchment = None
    if hu_cfg["outline"] is not None and hu_cfg["dem"] is not None:
        _check_catchment_dependencies()
        from hydrobricks.catchment import Catchment

        catchment = Catchment(
            hu_cfg["outline"],
            land_cover_types=list(model.land_cover_types),
            land_cover_names=list(model.land_cover_names),
        )
        catchment.extract_dem(hu_cfg["dem"])

    unit_ids_raster = hu_cfg["unit_ids_raster"]
    if hu_cfg["discretization"] is not None:
        # The validation guarantees the catchment here.
        discretization = hu_cfg["discretization"]
        kwargs: dict[str, Any] = {"method": discretization["method"]}
        if discretization["distance"] is not None:
            kwargs["distance"] = discretization["distance"]
        if discretization["number"] is not None:
            kwargs["number"] = int(discretization["number"])
        for key in ("min_elevation", "max_elevation"):
            if discretization[key] is not None:
                kwargs[key] = discretization[key]
        for key in (
            "split_discontinuous",
            "min_patch_area",
            "connectivity",
            "min_unit_area",
        ):
            if discretization[key] is not None:
                kwargs[key] = discretization[key]
        catchment.create_elevation_bands(**kwargs)
        _initialize_land_covers(catchment, hu_cfg["land_covers"], model)
        hydro_units = catchment.hydro_units
        if cfg["forcing"]["gridded"] or cfg["forcing"]["radiation"] is not None:
            # The gridded aggregation needs the unit ids as a raster.
            catchment.save_unit_ids_raster(cfg["output"])
            unit_ids_raster = cfg["output"] / "unit_ids.tif"
    else:
        hydro_units = (
            catchment.hydro_units
            if catchment
            else HydroUnits(
                land_cover_types=list(model.land_cover_types),
                land_cover_names=list(model.land_cover_names),
            )
        )
        if hu_cfg["columns_areas"] is not None:
            hydro_units.load_from_csv(
                hu_cfg["file"],
                column_elevation=hu_cfg["column_elevation"],
                columns_areas=hu_cfg["columns_areas"],
                other_columns=hu_cfg["other_columns"] or None,
            )
        else:
            hydro_units.load_from_csv(
                hu_cfg["file"],
                column_elevation=hu_cfg["column_elevation"],
                column_area=hu_cfg["column_area"],
                other_columns=hu_cfg["other_columns"] or None,
            )
        if catchment is not None and unit_ids_raster is not None:
            catchment.load_unit_ids_from_raster(str(unit_ids_raster))
            _initialize_land_covers(catchment, hu_cfg["land_covers"], model)

    # The river network: the subbasin table (the units carry their subbasin in the
    # column declared by the section, loaded as the 'subbasin' property above).
    if cfg["subbasins"] is not None:
        hydro_units.set_subbasins(cfg["subbasins"]["file"])

    # Lateral connectivity between the hydro units (needed by the lateral
    # processes, e.g. the snow redistribution). Set last: re-populating the basin
    # settings clears the connections.
    if hu_cfg["connectivity"] is not None:
        hydro_units.set_connectivity(hu_cfg["connectivity"])

    # Forcing: station CSV and/or gridded netCDF sources. Expensive gridded
    # spatializations are cached under <output>/cache (created on first write)
    # and reloaded when the same setup is reused. Note: in the discretization
    # path, unit_ids.tif is regenerated into the output dir on each load, but
    # the cache key hashes the raster's bytes (deterministic for identical
    # inputs), not its mtime, so the cache is not invalidated.
    fc = cfg["forcing"]
    station = fc["station"]
    forcing = Forcing(
        catchment if catchment is not None else hydro_units,
        cache_dir=cfg["cache"],
    )

    if station is not None:
        # The forcing is trimmed to the modelling period: the steps outside it
        # would be loaded, spatialized and carried to the model for nothing (the
        # spin-up replays the beginning of the period, so nothing earlier is used).
        forcing.load_station_data_from_csv(
            station["file"],
            column_time=station["time_column"],
            time_format=station["time_format"],
            content=dict(station["columns"]),
            start_date=start_date,
            end_date=end_date,
            units=station.get("units"),
        )

        # The station data must cover the simulation span (gridded sources are
        # read lazily, so they are checked at run time).
        time = pd.DatetimeIndex(forcing.data1D.time)
        if len(time) == 0:
            errors.append(
                f"periods: the forcing data holds no time step within the "
                f"simulation span ({start_date}..{end_date})."
            )
        elif periods.full_span.start < time[0] or periods.full_span.end > time[-1]:
            errors.append(
                f"periods: the simulation span ({start_date}..{end_date}) is "
                f"not covered by the forcing data ({time[0].date()}.."
                f"{time[-1].date()})."
            )

        if "temperature" in station["columns"]:
            forcing.spatialize_from_station_data(
                variable="temperature",
                method="additive_elevation_gradient",
                ref_elevation=station["ref_elevation"],
                gradient=station["temperature_gradient"],
            )
        if "precipitation" in station["columns"]:
            if station["precip_correction_factor"] is not None:
                forcing.correct_station_data(
                    variable="precipitation",
                    method="multiplicative",
                    correction_factor=station["precip_correction_factor"],
                )
            if station["precip_gradient"] is not None:
                forcing.spatialize_from_station_data(
                    variable="precipitation",
                    method="multiplicative_elevation_gradient",
                    ref_elevation=station["ref_elevation"],
                    gradient=station["precip_gradient"],
                )
            else:
                forcing.spatialize_from_station_data(
                    variable="precipitation", method="constant"
                )
        if "pet" in station["columns"]:
            forcing.spatialize_from_station_data(variable="pet", method="constant")
        # Any further variables (e.g. solar radiation) are used as constant
        # fields.
        for variable in station["columns"]:
            if variable not in ("precipitation", "temperature", "pet"):
                forcing.spatialize_from_station_data(
                    variable=variable, method="constant"
                )

    if fc["spatialized"]:
        # Dated series first: a climatology carries no dates of its own and is
        # expanded onto the ones already loaded.
        ordered = sorted(
            fc["spatialized"].items(),
            key=lambda item: item[1]["day_of_year"] is not None,
        )
        for variable, spec in ordered:
            forcing.load_spatialized_data_from_csv(
                spec["file"],
                variable=variable,
                column_time=spec["time_column"],
                time_format=spec["time_format"] or "%Y-%m-%d",
                column_day_of_year=spec["day_of_year"],
                columns_are=spec["columns_are"],
                start_date=start_date if spec["day_of_year"] is None else None,
                end_date=end_date if spec["day_of_year"] is None else None,
                unit=spec.get("unit"),
            )

        time = pd.DatetimeIndex(forcing.data2D.time)
        if len(time) == 0:
            errors.append(
                f"periods: the forcing data holds no time step within the "
                f"simulation span ({start_date}..{end_date})."
            )
        elif periods.full_span.start < time[0] or periods.full_span.end > time[-1]:
            errors.append(
                f"periods: the simulation span ({start_date}..{end_date}) is "
                f"not covered by the forcing data ({time[0].date()}.."
                f"{time[-1].date()})."
            )

    if fc["gridded"]:
        _check_gridded_dependencies()
        for variable, spec in fc["gridded"].items():
            forcing.spatialize_from_gridded_data(
                variable=variable,
                path=spec["path"],
                file_pattern=spec["file_pattern"],
                data_crs=spec["data_crs"],
                var_name=spec["var_name"],
                dim_time=spec["dim_time"],
                dim_x=spec["dim_x"],
                dim_y=spec["dim_y"],
                raster_hydro_units=unit_ids_raster,
                apply_data_gradient=spec["apply_data_gradient"],
                gradient_type=spec["gradient_type"],
                start_date=start_date,
                end_date=end_date,
                unit=spec.get("unit"),
            )

    if fc["radiation"] is not None and not errors:
        # Queued after the dated sources: the radiation is a day-of-year climatology,
        # expanded onto their dates.
        _add_potential_radiation(
            forcing, catchment, fc["radiation"], unit_ids_raster, cfg
        )

    if "pet" not in fc["variables"]:
        pet_lat = fc["pet_lat"]
        if pet_lat is None and not hydro_units.has("latitude"):
            # The PET needs a latitude: the per-unit one when the hydro units
            # carry it (delineation, or a CSV holding the column), the catchment
            # mean otherwise. The validation guarantees a catchment here.
            pet_lat = float(catchment.extract_unit_mean_lat_lon(catchment.dem_data)[0])
        pet_options = {}
        if fc["pet_daylight_offset"] is not None:
            pet_options["daylight_offset"] = fc["pet_daylight_offset"]
        forcing.compute_pet(
            method=fc["pet_method"],
            use=list(fc["pet_use"]),
            lat=pet_lat,
            **pet_options,
        )

    parameter_set = model.generate_parameters()
    for name, spec in cfg["data_parameters"].items():
        parameter_set.add_data_parameter(
            name, spec["value"], min_val=spec["min"], max_val=spec["max"]
        )
    calibration = cfg["calibration"]
    link = calibration.get("link") if calibration is not None else None
    for dependent, (_, factor, _) in (link or {}).items():
        # A factor the model does not know is a parameter of its own, which only
        # drives the link: defined first, so the 'parameters' section can set it.
        if isinstance(factor, str) and not parameter_set.has(factor):
            if factor not in cfg["parameter_ranges"]:
                errors.append(
                    f"calibration.link.{dependent}.factor: '{factor}' is not a "
                    "parameter of the model; define its value and range in the "
                    f"'parameters' section, e.g. {factor}: "
                    "{value: 1.1, min: 1.0, max: 1.5}."
                )
                continue
            parameter_set.add_auxiliary_parameter(factor)
    _check_parameter_names(parameter_set, cfg["parameters"], errors)
    if link:
        names = [
            name
            for dependent, (driver, factor, _) in link.items()
            for name in (dependent, driver, factor)
            if isinstance(name, str)
        ]
        _check_parameter_names(parameter_set, names, errors, section="calibration.link")
    scales = calibration.get("scale") if calibration is not None else None
    if scales:
        _check_parameter_names(
            parameter_set, list(scales), errors, section="calibration.scale"
        )
    if calibration is not None and calibration["parameters"]:
        _check_parameter_names(
            parameter_set,
            calibration["parameters"],
            errors,
            section="calibration.parameters",
        )
    _raise_if_errors(errors, path)
    scales = scales or {}
    # A linear scale before the ranges (it lets a range reach down to 0), the
    # others after (a log scale checks the final minimum).
    for name, scale in scales.items():
        if scale == "linear":
            parameter_set.set_scale(name, scale)
    if cfg["parameters"]:
        # Widen the ranges first: a value from a published set can sit outside the
        # default range of the model, and set_values would refuse it.
        for name, (minimum, maximum) in cfg["parameter_ranges"].items():
            parameter_set.change_range(name, minimum, maximum)
        parameter_set.set_values(cfg["parameters"])
    for name, scale in scales.items():
        if scale != "linear":
            parameter_set.set_scale(name, scale)
    for name, prop in cfg["parameter_properties"].items():
        parameter_set.set_spatial(name, prop)
    if link:
        # Applied on the parameter set itself, so the fresh build that
        # Project.calibrate() makes from the same config inherits it too; and after
        # the range overrides, which the link checks the two ranges against.
        for dependent, (driver, factor, out_of_range) in link.items():
            parameter_set.link_parameter(dependent, driver, factor, out_of_range)
    if cfg["prevah"] is not None:
        # After the values of the file: the tables bind the capacities and albedos
        # to monthly (and per unit) values, replacing a constant given there.
        _apply_prevah_tables(model, parameter_set, hydro_units, cfg["prevah"], errors)
        _raise_if_errors(errors, path)

    if setup:
        model.setup(
            spatial_structure=hydro_units,
            output_path=str(cfg["output"]),
            start_date=start_date,
            end_date=end_date,
            spinup=periods.spinup,
        )

    # Optional observed discharge, over the full simulation span: the first entry
    # is the primary gauge, the others additional gauges of the river network.
    observations = None
    gauges: list[DischargeObservations] = []
    if cfg["observations"] is not None:
        areas = None
        for index, obs_cfg in enumerate(cfg["observations"]):
            drained_area = None
            if obs_cfg["units"] != "mm":
                if areas is None:
                    areas = hydro_units.get_subbasin_areas()
                subbasin_id = obs_cfg["subbasin"]
                if subbasin_id is None:
                    subbasin_id = int(areas["drained"].idxmax())
                drained_area = float(areas.loc[int(subbasin_id), "drained"])
            gauge = DischargeObservations(
                start_date,
                end_date,
                subbasin=obs_cfg["subbasin"],
                units=obs_cfg["units"],
                drained_area=drained_area,
                metric=obs_cfg["metric"],
                weight=obs_cfg["weight"],
            )
            gauge.load_from_csv(
                obs_cfg["file"],
                column_time=obs_cfg["time_column"],
                time_format=obs_cfg["time_format"],
                content={"discharge": obs_cfg["column"]},
            )
            if index == 0:
                observations = gauge
            else:
                gauges.append(gauge)

    actions = _build_actions(cfg["actions"], model, errors)
    _raise_if_errors(errors, path)
    if setup:
        for action in actions:
            model.add_action(action)

    return Project(
        model=model,
        forcing=forcing,
        parameters=parameter_set,
        observations=observations,
        periods=periods,
        config=config,
        path=path,
        output_dir=cfg["output"],
        hydro_units=hydro_units,
        catchment=catchment,
        calibration=calibration,
        ensemble=cfg["ensemble"],
        base_dir=cfg["base_dir"],
        actions=actions,
        gauges=gauges,
    )


def _model_forcing_names(model: Model) -> set[str]:
    """The forcing variables the model structure reads (every structure variant)."""
    names: set[str] = set()
    for structure in model.settings.get_structure():
        for key in ("hydro_unit_bricks", "subbasin_bricks"):
            for brick in structure.get(key, []):
                names.update(brick.get("forcing", []))
                for process in brick.get("processes", []):
                    names.update(process.get("forcing", []))
        for key in ("hydro_unit_splitters", "subbasin_splitters"):
            for splitter in structure.get(key, []):
                names.update(splitter.get("forcing", []))
    return names


def _check_radiation_needed(model: Model, fc: dict, errors: list[str]) -> None:
    """Report a model that reads a solar radiation no forcing source provides."""
    if "solar_radiation" not in _model_forcing_names(model):
        return
    if fc["radiation"] is not None or fc["variables"] & _RADIATION_NAMES:
        return
    errors.append(
        "forcing: the model needs a solar radiation forcing (e.g. for its "
        "radiation-corrected snow melt, 'melt:temperature_index'). Add a "
        "'radiation' section to compute the potential radiation from the catchment "
        "DEM, give a 'solar_radiation' source ('columns', 'gridded' or "
        "'spatialized'), or select a melt process without radiation (e.g. "
        "snow_melt_process: melt:degree_day_seasonal)."
    )


def _add_potential_radiation(
    forcing: Forcing,
    catchment: Any,
    options: dict,
    unit_ids_raster: Path | None,
    cfg: dict,
) -> None:
    """Compute the potential radiation from the DEM and add it to the forcing."""
    _check_gridded_dependencies()
    radiation_dir = cfg["output"] / "radiation"
    radiation_dir.mkdir(parents=True, exist_ok=True)
    kwargs = {key: value for key, value in options.items() if value is not None}
    if "steps_per_hour" in kwargs:
        kwargs["steps_per_hour"] = int(kwargs["steps_per_hour"])
    logger.info("Computing the potential radiation from the catchment DEM.")
    catchment.calculate_daily_potential_radiation(
        str(radiation_dir), cache_dir=cfg["cache"], **kwargs
    )
    forcing.spatialize_from_gridded_data(
        variable="solar_radiation",
        path=radiation_dir / "daily_potential_radiation.nc",
        var_name="radiation",
        raster_hydro_units=unit_ids_raster,
    )


def _build_actions(cfg_actions: dict, model: Model, errors: list[str]) -> list:
    """Build the action objects declared in the 'actions' section.

    The actions are only registered on a model that is set up, so they are
    returned here and attached by :meth:`Project.setup` (and by
    :func:`load_project` when it sets the model up itself).
    """
    actions: list = []
    glacier_evolution = (cfg_actions or {}).get("glacier_evolution")
    if glacier_evolution is not None:
        action = _build_glacier_evolution(glacier_evolution, model, errors)
        if action is not None:
            actions.append(action)

    snow_to_ice = (cfg_actions or {}).get("snow_to_ice")
    if snow_to_ice is not None:
        actions.extend(_build_snow_to_ice(snow_to_ice, model, errors))

    return actions


def _build_snow_to_ice(spec: dict, model: Model, errors: list[str]) -> list:
    """Build one yearly snow-to-ice transformation action per glacier cover."""
    where = "actions.snow_to_ice"
    if model.options.get("glacier_infinite_storage"):
        errors.append(
            f"{where}: the snow is added to the glacier ice, which an infinite ice "
            "storage cannot hold; set model.options.glacier_infinite_storage to "
            "false."
        )
        return []

    glaciers = [
        name
        for name, kind in zip(model.land_cover_names, model.land_cover_types)
        if kind == "glacier"
    ]
    unknown = [name for name in spec["land_cover"] if name not in glaciers]
    if unknown:
        declared = ", ".join(glaciers) if glaciers else "none"
        errors.append(
            f"{where}.land_cover: {', '.join(unknown)} is not a glacier land cover "
            f"of the model (glacier covers: {declared})."
        )
        return []

    import hydrobricks.actions as hb_actions

    return [
        hb_actions.ActionGlacierSnowToIceTransformation(
            update_month=spec["update_month"],
            update_day=spec["update_day"],
            land_cover=land_cover,
        )
        for land_cover in spec["land_cover"]
    ]


def _build_glacier_evolution(spec: dict, model: Model, errors: list[str]):
    """Build the glacier evolution action (a precomputed lookup table)."""
    glacier_evolution = spec
    if not any(kind == "glacier" for kind in model.land_cover_types):
        errors.append(
            "actions.glacier_evolution: the model declares no glacier land "
            "cover; add one (model.options.land_cover_types) or drop the action."
        )
        return None
    if model.options.get("glacier_infinite_storage"):
        errors.append(
            "actions.glacier_evolution: the glacier evolution tracks the ice "
            "volume, which an infinite ice storage cannot hold; set "
            "model.options.glacier_infinite_storage to false."
        )
        return None
    if glacier_evolution["land_cover"] not in model.land_cover_names:
        errors.append(
            f"actions.glacier_evolution.land_cover: unknown land cover "
            f"'{glacier_evolution['land_cover']}'; the model declares "
            f"{', '.join(model.land_cover_names)}."
        )
        return None

    import hydrobricks.actions as hb_actions

    action_class = getattr(
        hb_actions, _GLACIER_EVOLUTION_METHODS[glacier_evolution["method"]]
    )
    action = action_class()
    action.load_from_csv(
        glacier_evolution["lookup_tables"],
        land_cover=glacier_evolution["land_cover"],
        filename_area=glacier_evolution["filename_area"],
        filename_volume=glacier_evolution["filename_volume"],
        update_month=glacier_evolution["update_month"],
    )
    return action
