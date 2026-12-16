from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

import HydroErr
import numpy as np
import pandas as pd

from hydrobricks._area_basis import (
    check_area_basis,
    convert_area_basis,
    land_cover_of_label,
)
from hydrobricks._exceptions import ConfigurationError, ModelError
from hydrobricks._hydrobricks import ModelHydro
from hydrobricks._utils import Timer, date_as_mjd, dump_config_file, validate_kwargs
from hydrobricks.actions.action import Action
from hydrobricks.forcing import Forcing
from hydrobricks.hydro_units import HydroUnits
from hydrobricks.land_covers import GENERIC_COVER_ALIASES, GENERIC_SOIL_COVER_TYPES
from hydrobricks.models.model_settings import ModelSettings
from hydrobricks.modules.glacier import GlacierModule
from hydrobricks.network import RiverNetworkGraph
from hydrobricks.parameters import ParameterSet
from hydrobricks.periods import Period, spinup_to_days
from hydrobricks.structure import StructureGraph
from hydrobricks.trainer import evaluate

if TYPE_CHECKING:
    from pathlib import Path

    from hydrobricks.evaluation.base import RecordingRequest
    from hydrobricks.results import Results

logger = logging.getLogger(__name__)

#: The unit strings understood as a volumetric discharge by the discharge getters.
VOLUMETRIC_UNITS = ("m3/s", "m^3/s", "m³/s", "cms", "cumecs")


def _is_volumetric(units: str) -> bool:
    """Whether a discharge unit string asks for m³/s rather than mm per time step."""
    key = str(units).replace(" ", "").lower()
    if key in VOLUMETRIC_UNITS:
        return True
    if key in ("mm", "mm/step", "mm/d", "mm/day", "mm/h", "mm/hour"):
        return False
    raise ConfigurationError(
        f"Unknown discharge units '{units}': expected 'mm' (per time step) or 'm3/s'.",
        item_name="units",
        item_value=units,
        reason="Unknown units",
    )


# Name of the netCDF file written by dump_outputs() into the output directory.
RESULTS_FILENAME = "results.nc"

# The snow options and their defaults. A model sets them with _set_snow_defaults,
# passing the values it changes; a model that does not declare them gets these.
# 'snow_melt_process': None means no snow at all.
SNOW_DEFAULTS: dict[str, Any] = {
    "snow_melt_process": "melt:degree_day",
    "snow_rain_process": None,
    "snow_redistribution": None,
    # Whether the liquid water held in the snowpack moves with the redistributed snow.
    # None: as the method does (wflow moves it; SnowSlide and Frey & Holzmann do not).
    "snow_redistribution_liquid_water": None,
    "snow_sublimation_process": None,
    "snow_water_retention_process": None,
    "snow_refreezing_process": None,
    "rain_to_snowpack": False,
}

# The melt processes the 'refreeze:degree_day' process can pair with (it reads the
# melting temperature of a degree-day melt process on the same snowpack).
DEGREE_DAY_MELT_PROCESSES = ("melt:degree_day", "melt:degree_day_seasonal")


class Model(ABC):
    """Base abstract class for hydrological models"""

    @abstractmethod
    def __init__(self, name: str | None = None, **kwargs: Any) -> None:
        """
        Initialize the Model base class.

        Parameters
        ----------
        name
            Name identifier for the model instance. Default: None
        **kwargs
            Additional keyword arguments for model configuration.
            Allowed keys: 'solver', 'record_all', 'channel_routing',
            'route_local_runoff', 'land_cover_types', 'land_cover_names'

        Raises
        ------
        TypeError
            If unsupported keyword arguments are provided.
        """
        self.name: str | None = name
        self.model: ModelHydro = ModelHydro()
        self.spatial_structure: HydroUnits | None = None
        self.start_date: str | None = None
        self.end_date: str | None = None
        self.period: Period | None = None
        self.spinup_days: int = 0
        self.time_step: int = 1
        self.time_step_unit: str = "day"
        self.output_path: str | None = None
        self.allowed_kwargs: set[str] = {
            "solver",
            "record_all",
            "channel_routing",
            "route_local_runoff",
            "land_cover_types",
            "land_cover_names",
        }
        self._is_initialized: bool = False
        # The actions added to the model, in order (read by the evaluation layer,
        # e.g. the glacier mass balance needs the snow-to-ice transformation dates).
        self.actions: list[Action] = []

        # Default options
        self.options: dict[str, Any] = dict()
        self.solver: str = "exponential_euler"
        self.record_all: bool = False
        # Channel routing between the subbasins of a river network ('none', 'lag' or
        # 'muskingum'); irrelevant for a catchment without a declared network. Not to be
        # confused with the in-catchment 'routing:*' processes of a model structure.
        self.channel_routing: str = "none"
        # Whether a subbasin's own runoff travels through half of its reach.
        self.route_local_runoff: bool = False
        self.land_cover_types: list[str] = ["open"]
        self.land_cover_names: list[str] = ["open"]
        self.allowed_land_cover_types: list[str] = ["open"]

        self._set_basic_options(kwargs)

        # Structure
        self.structure: dict[str, Any] = dict()
        # Optional glacier formulation (set by models that support glaciers, from the
        # 'glacier_module' option). Used to build the glacier bricks, the glacier-free
        # vs with-glacier structure variants, and the glacier parameter aliases.
        self._glacier_module: Any = None
        self.parameter_aliases: dict[str, str] = dict()
        self.parameter_constraints: list[tuple[str, ...]] = []
        # {name: (to_transformed, to_real)} or (to_transformed, to_real, scale),
        # the scale naming the kind of transform ('log', 'asinh'; else 'custom').
        self.parameter_transforms: dict[str, tuple] = dict()
        self.parameter_ranges: dict[str, tuple[float, float]] = dict()
        # Parameters tied to another one, as {dependent: (driver, factor)}: the
        # dependent is not calibrated and always equals driver * factor.
        self.parameter_links: dict[str, tuple[str, float]] = dict()
        # Initial values that differ from the default of the process kind, for a
        # parameter the model wants to start elsewhere (keyed by name or alias).
        self.parameter_defaults: dict[str, float] = dict()

        # Setting base settings
        self.settings: ModelSettings = ModelSettings(
            solver=self.solver,
            record_all=self.record_all,
            channel_routing=self.channel_routing,
            route_local_runoff=self.route_local_runoff,
        )

    def __del__(self) -> None:
        """Clean up resources when model is deleted."""
        self._cleanup()

    @property
    def name(self) -> str | None:
        """Get the model name."""
        return self._name

    @name.setter
    def name(self, name: str | None) -> None:
        """Set the model name."""
        self._name = name

    def setup(
        self,
        spatial_structure: HydroUnits,
        output_path: str | Path,
        start_date: str | None = None,
        end_date: str | None = None,
        period: Period | tuple | None = None,
        spinup: int | str = 0,
        time_step: int = 1,
        time_step_unit: str = "day",
    ) -> None:
        """
        Setup and initialize the model for simulation.

        Parameters
        ----------
        spatial_structure
            The spatial structure of the catchment (hydro units).
        output_path
            Path to directory where results will be saved.
        start_date
            Starting date of the computation (format: 'YYYY-MM-DD').
        end_date
            Ending date of the computation (format: 'YYYY-MM-DD').
            If None, uses last date in time series. Default: None
        period
            The modelling period, as a :class:`~hydrobricks.periods.Period` or a
            ``(start, end)`` pair (e.g. ``periods.calibration`` from a
            :class:`~hydrobricks.periods.Periods`). Mutually exclusive with
            ``start_date``/``end_date``.
        spinup
            The spin-up duration: the first days/years of the modelling period are
            replayed (unlogged) on every run to initialize the states, then the run
            restarts at the period start with the warmed-up states. Either a number
            of days (int) or a string like ``'4y'`` (calendar years). A spin-up
            longer than the period is clamped to it. Default: 0 (no spin-up)
        time_step
            Length of the computation time step, in ``time_step_unit``. Default: 1
        time_step_unit
            Unit of the computation time step: ``'day'``, ``'hour'`` or
            ``'minute'``. The forcing must be provided at the same resolution.
            Default: ``'day'``

        Raises
        ------
        RuntimeError
            If the model has already been initialized.
        TypeError
            If arguments have incorrect types.
        FileNotFoundError
            If the output path cannot be created.

        Examples
        --------
        >>> model = SomeModel()
        >>> model.setup(hydro_units, './output', '2020-01-01', '2020-12-31')
        >>> model.setup(hydro_units, './output', period=periods.calibration,
        ...             spinup='4y')
        >>> model.setup(hydro_units, './output', '2020-01-01', '2020-12-31',
        ...             time_step=1, time_step_unit='hour')
        """
        if self._is_initialized:
            raise ModelError(
                "The model has already been initialized. Please create a new instance.",
                is_initialized=True,
            )

        if period is not None:
            if start_date is not None or end_date is not None:
                raise ConfigurationError(
                    "Pass either a period or start_date/end_date, not both.",
                    item_name="period",
                    reason="Conflicting period specification",
                )
            self.period = Period.coerce(period)
            start_date, end_date = self.period.bounds
        elif start_date is None:
            raise ConfigurationError(
                "A modelling period is required: pass start_date (and end_date) "
                "or period.",
                item_name="start_date",
                reason="Missing modelling period",
            )

        # Fail early and clearly if the land cover declared on the model and on the
        # hydro units disagree (they are provided in two places and must match).
        self._check_land_cover_matches_structure(spatial_structure)

        try:
            if isinstance(output_path, str) and not os.path.isdir(output_path):
                os.mkdir(output_path)

            self.spatial_structure = spatial_structure
            self.start_date = start_date
            self.end_date = end_date
            self.output_path = str(output_path)

            # The model's own log file: several models can then live (and run) side by
            # side without closing or writing into each other's logs.
            self.model.open_log(str(output_path))

            # Modelling period
            self.time_step = int(time_step)
            self.time_step_unit = time_step_unit
            self.settings.set_timer(start_date, end_date, time_step, time_step_unit)

            # Spin-up (replays the first days of the period, unlogged, on every run)
            self.spinup_days = spinup_to_days(spinup, start_date)
            if self.spinup_days > 0:
                self.settings.set_spinup_days(self.spinup_days)

            # Initialize the model (with sub basin creation)
            self.model.init_with_basin(
                self.settings.settings, spatial_structure.settings
            )

            self._is_initialized = True

        except ModelError:
            logger.error("Model initialization failed", exc_info=True)
            raise
        except OSError as e:
            logger.error(
                f"Error creating output directory {output_path}: {e}", exc_info=True
            )
            raise ModelError(f"Failed to create output directory: {e}") from e
        except (TypeError, ValueError) as e:
            logger.error(
                f"Invalid argument type or value in model setup: {e}", exc_info=True
            )
            raise ConfigurationError(f"Invalid configuration: {e}") from e

    def add_recordings(self, request: RecordingRequest) -> None:
        """
        Enable the recording of specific stores/fluxes.

        A targeted alternative to ``record_all=True``: records only the items needed
        (e.g. by an auxiliary calibration observation). Must be called before
        :meth:`setup` (the recordings are part of the model settings used to build
        the model).

        Parameters
        ----------
        request
            The stores/fluxes to record (see
            :class:`~hydrobricks.evaluation.base.RecordingRequest`).

        Raises
        ------
        ModelError
            If the model has already been initialized.
        """
        if self._is_initialized:
            raise ModelError(
                "Cannot configure recordings after the model has been initialized; "
                "call add_recordings() (or obs.configure_recording()) before setup().",
                is_initialized=True,
            )
        for brick, item in request.brick_states:
            self.settings.record_brick_state(brick, item)
        for brick, process, item in request.process_outputs:
            self.settings.record_process_output(brick, process, item)
        if request.fractions:
            self.settings.record_fractions()

    def run(self, parameters: ParameterSet, forcing: Forcing | None = None) -> None:
        """
        Setup and run the model.

        Parameters
        ----------
        parameters
            The parameters for the given model.
        forcing
            The forcing data.
        """
        logger.debug(f"Running model: {self.name}")

        if not self._is_initialized:
            raise ModelError(
                "The model has not been initialized. Please run setup() first.",
                is_initialized=False,
            )

        if not parameters.is_valid():
            undefined = parameters.get_undefined()
            logger.debug(f"Invalid parameters: {undefined}")
            raise ConfigurationError(
                f"Some parameters were not defined: " f'{",".join(undefined)}.'
            )

        try:
            logger.debug("Resetting model state")
            self.model.reset()

            if forcing is not None and not forcing.is_initialized():
                logger.debug("Applying forcing operations")
                forcing.apply_operations(parameters)

            logger.debug("Setting parameter values")
            self._set_parameter_values(parameters)

            logger.debug("Setting forcing data")
            self._set_forcing(forcing)

            if not self.model.is_valid():
                raise ConfigurationError("The model is not properly configured.")

            logger.debug("Starting model simulation")
            timer = Timer(text="Model simulation completed in {seconds:.2f} seconds")
            # Route the per-run timing to debug so it does not flood the output
            # during calibration (thousands of runs); visible with debug logging.
            timer.logger = logger.debug
            timer.start()

            self.model.run()

            timer.stop()

        except ModelError:
            logger.error("Model execution failed", exc_info=True)
            raise
        except ConfigurationError:
            logger.error("Configuration error during model run", exc_info=True)
            raise
        except (TypeError, ValueError) as e:
            logger.error(f"Model run failed: {e}", exc_info=True)
            raise ModelError(f"Model run failed: {e}") from e

    def _cleanup(self) -> None:
        model = getattr(self, "model", None)
        if model is not None:
            model.close_log()

    def initialize_state_variables(
        self, parameters: ParameterSet, forcing: Forcing | None = None
    ) -> None:
        """
        Run the model and save the state variables as initial values.

        Parameters
        ----------
        parameters
            The parameters for the given model.
        forcing
            The forcing data.
        """
        self.run(parameters, forcing)
        self.model.save_as_initial_state()

    def set_forcing(self, forcing: Forcing) -> None:
        """
        Set the forcing data.

        Parameters
        ----------
        forcing
            The forcing data.
        """
        if not self._is_initialized:
            raise ModelError(
                "The model has not been initialized. "
                "Please run setup() before setting forcing data.",
                is_initialized=False,
            )
        self.model.clear_time_series()
        self._check_forcing_resolution(forcing)
        time = forcing.data2D.time.to_numpy()
        time = date_as_mjd(time)
        ids = self.spatial_structure.get_ids().to_numpy().flatten()
        for data_name, data in zip(forcing.data2D.data_name, forcing.data2D.data):
            data_name = str(data_name)
            if data is None:
                raise ModelError(
                    f"The forcing {data_name} has not been spatialized.",
                    is_initialized=True,
                )
            if not self.model.create_time_series(data_name, time, ids, data):
                raise ModelError("Failed adding time series.")

        if not self.model.attach_time_series_to_hydro_units():
            raise ModelError("Attaching time series failed.")

    @property
    def time_step_in_days(self) -> float:
        """The computation time step, in days."""
        per_day = {"day": 1.0, "hour": 24.0, "minute": 1440.0}
        divisor = per_day.get(str(self.time_step_unit).lower())
        if divisor is None:
            return float(self.time_step)

        return float(self.time_step) / divisor

    def _check_forcing_resolution(self, forcing: Forcing) -> None:
        """
        Check that the forcing spacing is the computation time step.

        The forcing is advanced one record per time step, so the two must agree: a daily
        series on an hourly model runs out of records after a day, and an hourly series
        on a daily model reads one value in twenty-four and drops the rest of the water
        without saying anything.

        Parameters
        ----------
        forcing
            The forcing data about to be attached.

        Raises
        ------
        ConfigurationError
            If the forcing spacing differs from the computation time step.
        """
        time = getattr(forcing.data2D, "time", None)
        if time is None or len(time) < 2:
            return

        spacing = pd.Timestamp(time[1]) - pd.Timestamp(time[0])
        data_step = spacing.total_seconds() / 86400.0
        model_step = self.time_step_in_days
        if data_step <= 0 or abs(data_step - model_step) < 1e-9:
            return

        raise ConfigurationError(
            f"The forcing is provided every {data_step:g} day(s) but the model runs on "
            f"a time step of {model_step:g} day(s); they have to match. Provide the "
            f"forcing at the resolution of the computation time step, or set the time "
            f"step of the model to the resolution of the forcing.",
            item_name="forcing",
            item_value=data_step,
            reason="Forcing resolution differs from the time step",
        )

    def add_action(self, action: Action) -> bool:
        """
        Add an action to the model.

        Parameters
        ----------
        action
            The action object. The dates must be sorted.

        Returns
        -------
        True once the action is added.

        Raises
        ------
        ModelError
            If the action or the model is not initialized, or if the model rejects
            the action (e.g. a glacier lookup table that does not match the glacier
            cover of the hydro units; the reason is in the log).
        """
        if not action.is_initialized:
            raise ModelError(f"The action {action.name} has not been initialized.")

        if not self._is_initialized:
            raise ModelError(
                "The model has not been initialized. "
                "Please run setup() before adding actions.",
                is_initialized=False,
            )

        # A rejected action would otherwise leave the model running without it
        # (e.g. a static glacier during a whole calibration).
        if not self.model.add_action(action.action):
            raise ModelError(
                f"The action {action.name} could not be added to the model: its "
                f"initialization failed (see the logged error for the reason)."
            )
        self.actions.append(action)

        return True

    def get_action_count(self) -> int:
        """
        Get the number of actions (types of actions) registered in the model.
        """
        return self.model.get_action_count()

    def get_sporadic_action_item_count(self) -> int:
        """
        Get the number of sporadic (non-recursive) action items (individual triggers)
        registered in the model.
        """
        return self.model.get_sporadic_action_item_count()

    def create_config_file(
        self, directory: str, name: str, file_type: str = "both"
    ) -> None:
        """
        Create a configuration file describing the model structure.

        Such a file can be used when using the command-line version of hydrobricks. It
        contains the options to generate the corresponding model structure.

        Parameters
        ----------
        directory
            The directory to write the file.
        name
            The name of the generated file.
        file_type
            The type of file to generate: 'json', 'yaml', or 'both'.
        """
        settings = {
            "base": self.name,
            "solver": self.solver,
            "channel_routing": self.channel_routing,
            "route_local_runoff": self.route_local_runoff,
            "options": self.options,
            "land_covers": {
                "names": self.land_cover_names,
                "types": self.land_cover_types,
            },
            "logger": "all" if self.record_all else "",
        }
        dump_config_file(settings, directory, name, file_type)

    def get_outlet_discharge(self, units: str = "mm") -> np.ndarray:
        """
        Get the computed outlet discharge.

        Parameters
        ----------
        units
            ``"mm"`` (default) for mm per time step over the catchment area, as the
            model computes it, or ``"m3/s"`` for the volumetric discharge a gauge
            records.
        """
        discharge = self.model.get_outlet_discharge()
        if _is_volumetric(units):
            return discharge * self._volumetric_factor(self.get_subbasin_ids()[-1])
        return discharge

    def get_subbasin_discharge(self, subbasin_id: int, units: str = "mm") -> np.ndarray:
        """
        Get the computed discharge at the outlet of a subbasin.

        Parameters
        ----------
        subbasin_id
            The ID of the subbasin (see :meth:`get_subbasin_ids`).
        units
            ``"mm"`` (default) for mm per time step over the area drained at the
            subbasin outlet, or ``"m3/s"`` for the volumetric discharge.

        Returns
        -------
        The discharge time series. In mm, it is expressed over the area drained at
        the subbasin outlet (its own hydro units plus every upstream subbasin). For
        the terminal subbasin this is :meth:`get_outlet_discharge`.
        """
        discharge = self.model.get_subbasin_discharge(int(subbasin_id))
        if _is_volumetric(units):
            return discharge * self._volumetric_factor(int(subbasin_id))
        return discharge

    def _volumetric_factor(self, subbasin_id: int) -> float:
        """The factor turning mm per time step at a subbasin outlet into m³/s."""
        areas = self.get_subbasin_areas()
        if subbasin_id not in areas.index:
            raise ConfigurationError(
                f"Unknown subbasin {subbasin_id}; declared: {list(areas.index)}.",
                item_name="subbasin_id",
                item_value=subbasin_id,
                reason="Unknown subbasin",
            )
        drained_area = float(areas.at[subbasin_id, "drained"])
        step_seconds = self.time_step_in_days * 86400.0

        return drained_area / 1000.0 / step_seconds

    def get_subbasin_ids(self) -> list[int]:
        """
        Get the IDs of the subbasins, in processing order (upstream first, the
        catchment outlet last). A catchment without a declared network has one
        subbasin with the ID 1.
        """
        return list(self.model.get_subbasin_ids())

    def get_subbasin_downstream_ids(self) -> list[int]:
        """
        Get the downstream subbasin ID of every subbasin (0 for the catchment outlet),
        in the order of :meth:`get_subbasin_ids`.
        """
        return list(self.model.get_subbasin_downstream_ids())

    def get_subbasin_areas(self) -> pd.DataFrame:
        """
        Get the areas of the subbasins.

        Returns
        -------
        A DataFrame indexed by subbasin ID with the columns ``local`` (the area of the
        subbasin's own hydro units) and ``drained`` (the area drained at its outlet),
        in m2.
        """
        return pd.DataFrame(
            {
                "local": np.asarray(self.model.get_subbasin_local_areas()),
                "drained": np.asarray(self.model.get_subbasin_drained_areas()),
            },
            index=pd.Index(self.get_subbasin_ids(), name="subbasin"),
        )

    def get_total_outlet_discharge(self) -> float:
        """
        Get the outlet discharge total.
        """
        return self.model.get_total_outlet_discharge()

    def get_total_et(self) -> float:
        """
        Get the total amount of water lost by evapotranspiration.
        """
        return self.model.get_total_et()

    def get_total_water_storage_changes(self) -> float:
        """
        Get the total change in water storage.
        """
        return self.model.get_total_water_storage_changes()

    def get_total_snow_storage_changes(self) -> float:
        """
        Get the total change in snow storage.
        """
        return self.model.get_total_snow_storage_changes()

    def dump_outputs(self, path: str | Path | None = None) -> str:
        """
        Write the model outputs to a netCDF file.

        Parameters
        ----------
        path
            Path to the output *directory* in which the ``results.nc`` file is
            written. If None, the output path given to :meth:`setup` is used.

        Returns
        -------
        str
            The full path to the written netCDF file (``<path>/results.nc``), ready to
            pass to :class:`~hydrobricks.results.Results`.

        Raises
        ------
        ModelError
            If no path is given and the model has no output path (setup not called).
        """
        if path is None:
            path = self.output_path
        if path is None:
            raise ModelError(
                "No output path is available; pass a path to dump_outputs() or call "
                "setup() first.",
                is_initialized=self._is_initialized,
            )
        self.model.dump_outputs(str(path))
        return os.path.join(str(path), RESULTS_FILENAME)

    def get_results(self, output_path: str | Path | None = None) -> Results:
        """
        Dump the outputs and return a :class:`~hydrobricks.results.Results` reader.

        Convenience wrapper around :meth:`dump_outputs` and ``Results`` that removes
        the need to know the ``results.nc`` filename convention: it writes the outputs
        and returns a ready-to-use reader.

        Parameters
        ----------
        output_path
            Output directory to write ``results.nc`` into. If None, the output path
            given to :meth:`setup` is used.

        Returns
        -------
        Results
            A reader opened on the freshly written results file.
        """
        from hydrobricks.results import Results

        results_path = self.dump_outputs(output_path)
        return Results(results_path)

    def get_recorded_labels(self) -> list[str]:
        """
        Get the labels of the recorded hydro-unit components (in-memory).

        These are the components that can be retrieved with
        :meth:`get_recorded_hydro_unit_values` without dumping the outputs to a
        netCDF file. The set depends on what was recorded (use ``record_all=True``
        to record everything).

        Returns
        -------
        The list of recorded component labels (e.g. 'glacier:melt:output').
        """
        return list(self.model.get_recorded_hydro_unit_labels())

    def get_recorded_hydro_unit_values(
        self, label: str, basis: str | None = None
    ) -> np.ndarray:
        """
        Get a recorded hydro-unit component series directly from memory.

        Reads the in-memory logger (no netCDF dump), which makes it suitable for
        use inside a calibration loop. The component must have been recorded (see
        ``record_all``).

        Parameters
        ----------
        label
            The recorded component label (e.g. 'glacier_snowpack:snow_content').
        basis
            The area to express the values over: 'land_cover', 'hydro_unit' or
            'subbasin'. None (default) returns them as recorded, over the area given
            by :meth:`get_recorded_hydro_unit_basis`. Converting to or from a land
            cover needs the land-cover fractions (``record_all``).

        Returns
        -------
        The recorded series as a 2D array of shape (n_hydro_units, n_timesteps),
        matching the convention of ``Results.get_hydro_units_values``. Values are
        NaN for hydro units to which the component does not apply.
        """
        # The engine stores the series as (time, units); transpose to the
        # (units, time) convention used by the Results reader.
        values = np.asarray(self.model.get_hydro_unit_values(label)).T
        if basis is None:
            return values

        check_area_basis(basis)
        cover = land_cover_of_label(
            label, list(self.model.get_recorded_hydro_unit_fraction_labels())
        )
        fraction = (
            self.get_recorded_hydro_unit_fractions(cover) if cover is not None else None
        )
        return convert_area_basis(
            values,
            label,
            source=self.get_recorded_hydro_unit_basis(label),
            target=basis,
            land_cover_fraction=fraction,
            subbasin_fraction=np.asarray(
                self.model.get_hydro_unit_subbasin_fractions()
            ),
        )

    def get_recorded_hydro_unit_basis(self, label: str) -> str:
        """
        Get the area a recorded hydro-unit component is expressed over.

        Parameters
        ----------
        label
            The recorded component label (e.g. 'glacier:melt:output').

        Returns
        -------
        'land_cover' (over the area of its land cover), 'hydro_unit' (over the
        unit) or 'subbasin' (a flux to the outlet or to a subbasin brick, over the
        local area of the subbasin).
        """
        return str(self.model.get_hydro_unit_label_basis(label))

    def get_recorded_hydro_unit_fractions(self, label: str) -> np.ndarray:
        """
        Get a recorded land-cover fraction series directly from memory.

        Fractions are recorded only when ``record_all`` is enabled. With a glacier
        evolution action the fraction evolves over time; otherwise it is constant.

        Parameters
        ----------
        label
            The land cover name (e.g. 'glacier').

        Returns
        -------
        The fraction series as a 2D array of shape (n_hydro_units, n_timesteps),
        matching the convention of ``Results.get_hydro_units_values``.
        """
        # The engine stores the series as (time, units); transpose to (units, time).
        return np.asarray(self.model.get_hydro_unit_fractions(label)).T

    def get_recorded_hydro_unit_ids(self) -> np.ndarray:
        """Get the hydro unit ids, in the order of the recorded series."""
        return np.asarray(self.model.get_hydro_unit_ids())

    def get_recorded_hydro_unit_areas(self) -> np.ndarray:
        """Get the hydro unit areas [m2], in the order of the recorded series."""
        return np.asarray(self.model.get_hydro_unit_areas())

    def get_recorded_time(self) -> pd.DatetimeIndex:
        """
        Reconstruct the daily date axis of the recorded series.

        The model runs on a daily time step, so the axis is rebuilt from the
        modelling period rather than read from the engine.

        Returns
        -------
        A daily ``DatetimeIndex`` spanning the modelling period.
        """
        if self.start_date is None or self.end_date is None:
            raise ModelError(
                "The model has no modelling period; call setup() first.",
                is_initialized=self._is_initialized,
            )
        return pd.date_range(start=self.start_date, end=self.end_date, freq="D")

    def eval(
        self,
        metric: str,
        observations: np.ndarray | Any,
        warmup: int = 0,
        period: Period | tuple | None = None,
    ) -> float:
        """
        Evaluate the simulation using the provided metric (goodness of fit).

        Parameters
        ----------
        metric
            The abbreviation of the function as defined in HydroErr
            (https://hydroerr.readthedocs.io/en/stable/list_of_metrics.html)
            Examples: nse, kge_2012, ...
        observations
            The observations: an array with dates matching the simulated series, or
            a :class:`~hydrobricks.evaluation.discharge.DischargeObservations`
            (sliced by its own dates when a period is given). A gauge on a subbasin
            (``subbasin`` set) is compared with that subbasin's outlet discharge.
        warmup
            The number of days of warmup period. This option is used to
            discard the warmup period from the evaluation. It is useful when
            conducting a run with a specific parameter set and comparing
            its score with those from the calibration. By setting the 'warmup'
            value, you can ensure fair assessments by discarding outputs
            from the specified warmup period (as is done automatically during
            calibration). Not needed when the model was set up with a spin-up.
        period
            Evaluate on this date slice of the simulation only (a
            :class:`~hydrobricks.periods.Period` or ``(start, end)`` pair). The
            period must be covered by the modelling period. Mutually exclusive
            with ``warmup``.

        Returns
        -------
        The value of the selected metric.
        """
        if isinstance(observations, np.ndarray):
            sim = self.get_outlet_discharge()
            obs_values = observations
        else:
            sim = observations.simulated_series(self)
            obs_values = observations.data[0]

        if period is None:
            return evaluate(sim[warmup:], obs_values[warmup:], metric)

        if warmup:
            raise ConfigurationError(
                "Pass either a period or a warmup, not both.",
                item_name="period",
                reason="Conflicting evaluation options",
            )

        period = Period.coerce(period)
        time = self.get_recorded_time()
        if period.start < time[0] or period.end > time[-1]:
            raise ConfigurationError(
                f"The evaluation period ({period.start.date()}.."
                f"{period.end.date()}) is not covered by the modelling period "
                f"({time[0].date()}..{time[-1].date()}).",
                item_name="period",
                reason="Period not covered by the simulation",
            )

        sim_slice = sim[period.mask(time)]
        if isinstance(observations, np.ndarray):
            if len(obs_values) != len(sim):
                raise ConfigurationError(
                    f"The observations array ({len(obs_values)} values) does not "
                    f"match the simulated series ({len(sim)} values); pass a "
                    "DischargeObservations to slice by dates instead.",
                    item_name="observations",
                    reason="Length mismatch",
                )
            obs_slice = obs_values[period.mask(time)]
        else:
            obs_slice = obs_values[period.mask(observations.time)]
            if len(obs_slice) != len(sim_slice):
                raise ConfigurationError(
                    f"The observations cover {len(obs_slice)} days of the "
                    f"evaluation period but the simulation covers "
                    f"{len(sim_slice)}.",
                    item_name="observations",
                    reason="Observations do not cover the period",
                )

        return evaluate(sim_slice, obs_slice, metric)

    def generate_parameters(self) -> ParameterSet:
        """
        Generate a ParameterSet for the model based on its structure.

        Automatically creates parameter definitions based on the model structure,
        applies any defined aliases, and applies any defined constraints.

        Returns
        -------
        ParameterSet
            A ParameterSet object with all model parameters defined.
        """
        ps = ParameterSet()
        ps.generate_parameters(
            self.land_cover_types, self.land_cover_names, self.options, self.structure
        )

        for alias_key, alias_value in self.parameter_aliases.items():
            if ps.has(alias_key):
                ps.add_aliases(alias_key, alias_value)

        # Apply range overrides after aliases so keys may be aliases or names.
        for key, (min_val, max_val) in self.parameter_ranges.items():
            if ps.has(key):
                ps.change_range(key, min_val, max_val)

        # Then the model's own starting values, inside the (possibly widened) ranges.
        for key, value in self.parameter_defaults.items():
            if ps.has(key):
                ps.set_values({key: value})

        # Apply transforms after aliases so keys may be aliases or "component:name".
        # They replace the default scale of the parameter specs.
        for key, (to_transformed, to_real, *scale) in self.parameter_transforms.items():
            if ps.has(key):
                ps.set_transform(key, to_transformed, to_real, *scale)

        for constraint in self.parameter_constraints:
            ps.define_constraint(*constraint)

        # Links last: they check the driver's range against the dependent's, so
        # they need the final ranges.
        for dependent, (driver, factor) in self.parameter_links.items():
            if ps.has(dependent) and ps.has(driver):
                ps.link_parameter(dependent, driver, factor)

        return ps

    def get_structure_graph(
        self, structure_id: int = 1, with_forcing: bool = True
    ) -> StructureGraph:
        """
        Build the model structure graph (bricks, processes, fluxes, splitters).

        The graph reflects the complete structure (including the snow routine, the
        precipitation splitters, the forest canopy and the glacier reservoirs), is
        available right after model construction (no setup/run needed), and can be
        serialized, summarized and plotted.

        Parameters
        ----------
        structure_id
            The structure variant to inspect (default 1, the primary). Models with
            glacier/water covers define several variants.
        with_forcing
            Include the meteorological forcing inputs (precipitation, temperature,
            pet) as source nodes. Set to False for a less cluttered graph.

        Returns
        -------
        StructureGraph
            The structure graph object.
        """
        return StructureGraph.from_settings(
            self.settings.get_structure(),
            structure_id=structure_id,
            model_name=type(self).__name__,
            solver=self.solver,
            with_forcing=with_forcing,
        )

    def summary(self, structure_id: int = 1) -> str:
        """Return a compact textual summary of the model structure."""
        return self.get_structure_graph(structure_id).to_text()

    def get_network_graph(self) -> RiverNetworkGraph:
        """
        Build the river network graph: the subbasin tree, its reaches and its travel
        times.

        The reach properties are read from the model, so they are the ones the routing
        uses, the per-subbasin overrides included. The model must have been set up; the
        sub reach counts of the Muskingum-Cunge scheme are known only after the first
        time step has been run.

        Returns
        -------
        RiverNetworkGraph
            The network graph object, which can be tabulated
            (:meth:`~hydrobricks.network.RiverNetworkGraph.to_dataframe`), summarized
            (:meth:`~hydrobricks.network.RiverNetworkGraph.to_text`) and plotted
            (:meth:`~hydrobricks.network.RiverNetworkGraph.plot`).

        Raises
        ------
        ModelError
            If the model has not been set up.
        """
        if not self._is_initialized:
            raise ModelError(
                "The model must be set up before its river network can be inspected: "
                "call setup() first.",
                is_initialized=False,
            )
        return RiverNetworkGraph.from_model(self)

    def network_summary(self) -> str:
        """Return a textual report of the river network and its travel times."""
        return self.get_network_graph().to_text()

    def print_network(self) -> None:
        """Print a textual report of the river network and its travel times."""
        print(self.network_summary())

    def plot_network(self, path: str | None = None, **kwargs):
        """Plot the subbasin tree with its travel times (requires ``graphviz``).

        Parameters
        ----------
        path
            Output file path without extension; if None, the graph object is returned
            without writing a file.
        kwargs
            Passed to :meth:`~hydrobricks.network.RiverNetworkGraph.plot` (``fmt``,
            ``view``, ``legend``, ``nodesep``, ``ranksep``, ``dpi``).

        Returns
        -------
        The ``graphviz.Digraph`` object.
        """
        return self.get_network_graph().plot(path, **kwargs)

    def print_structure(self, structure_id: int = 1) -> None:
        """Print a compact textual summary of the model structure."""
        print(self.summary(structure_id))

    def plot_structure(
        self,
        path: str | None = None,
        fmt: str = "png",
        view: bool = False,
        legend: bool = True,
        with_forcing: bool = True,
        nodesep: float = 0.5,
        ranksep: float = 0.7,
        dpi: int = 200,
        structure_id: int = 1,
    ):
        """Plot the model structure as a directed graph (requires ``graphviz``).

        Parameters
        ----------
        path
            Output file path without extension; if None, the graph object is returned
            without writing a file.
        fmt
            Output format (e.g. 'png', 'pdf', 'svg'). Vector formats ('pdf', 'svg')
            are resolution-independent and give the sharpest result.
        view
            Open the rendered file with the default viewer.
        legend
            Add a legend describing the node and flux styles (default True).
        with_forcing
            Include the meteorological forcing inputs (precipitation, temperature,
            pet). Set to False for a less cluttered diagram.
        nodesep, ranksep
            Graphviz spacing (inches) between nodes in a rank and between ranks;
            larger values give the diagram more breathing room.
        dpi
            Raster (e.g. PNG) resolution in dots per inch; raise it for a crisper
            image. Ignored for vector formats.
        structure_id
            The structure variant to plot (default 1, the primary).

        Returns
        -------
        The ``graphviz.Digraph`` object.
        """
        return self.get_structure_graph(structure_id, with_forcing=with_forcing).plot(
            path=path,
            fmt=fmt,
            view=view,
            legend=legend,
            nodesep=nodesep,
            ranksep=ranksep,
            dpi=dpi,
        )

    @abstractmethod
    def _define_structure(self) -> None:
        raise ConfigurationError(
            f"The structure has to be defined by the child class (named {self.name}).",
            reason="Abstract method not implemented",
        )

    @abstractmethod
    def _set_specific_options(self, kwargs: dict[str, Any]) -> None:
        raise ConfigurationError(
            f"The specific options have to be defined by "
            f"the child class (named {self.name}).",
            reason="Abstract method not implemented",
        )

    def _define_parameter_transforms(self) -> None:
        """Define parameter transforms (real <-> transformed). Override if needed."""
        self.parameter_transforms = dict()

    def _set_options(self, kwargs: dict[str, Any]) -> None:
        """
        Internal method to configure model options.

        Processes keyword arguments, validates them against allowed options,
        applies basic and specific options, and validates cover types.

        Parameters
        ----------
        kwargs
            Keyword arguments containing model configuration options.

        Raises
        ------
        RuntimeError
            If land cover names and types don't match or invalid types are provided.
        """
        self._add_allowed_kwargs(self.options.keys())
        self._validate_kwargs(kwargs)

        for key, value in kwargs.items():
            if key in ["solver", "record_all", "land_cover_types", "land_cover_names"]:
                continue
            self.options[key] = value
        # The channel routing is a basic option, but the parameter generation reads it.
        self.options["channel_routing"] = self.channel_routing
        self.options["route_local_runoff"] = self.route_local_runoff

        self._set_specific_options(kwargs)
        self._check_cover_types()
        self._check_snow_options()
        # The glacier module is loaded only with glacier covers: check its name now,
        # so a typo fails whatever the covers.
        if "glacier_module" in self.options:
            GlacierModule.check_module(self.options["glacier_module"])

    def _check_cover_types(self) -> None:
        """
        Validate that land cover names and types are consistent.

        Verifies that:
        - Names and types lists have same length
        - All cover types are in the allowed list for this model

        Raises
        ------
        RuntimeError
            If validation fails.
        """
        if len(self.land_cover_names) != len(self.land_cover_types):
            raise ConfigurationError(
                "The length of the land cover names and types do not match.",
                reason="Mismatched array sizes",
            )

        # Check the allowed land cover types. The generic cover aliases (ground,
        # generic, ...) are accepted wherever the canonical generic cover (open) is
        # allowed, so older 'ground'-based configurations keep working. The generic
        # soil covers (e.g. wetland) are likewise accepted wherever a generic cover
        # is allowed, so they are available in every model without being listed.
        allowed = set(self.allowed_land_cover_types)
        allows_generic = bool(allowed & GENERIC_COVER_ALIASES)
        for cover_type in self.land_cover_types:
            accepted = cover_type in allowed or (
                allows_generic
                and cover_type in (GENERIC_COVER_ALIASES | GENERIC_SOIL_COVER_TYPES)
            )
            if not accepted:
                raise ConfigurationError(
                    f"The land cover type '{cover_type}' is not supported by "
                    f"{type(self).__name__}.",
                    item_name="land_cover_types",
                    item_value=cover_type,
                    reason="Invalid land cover type",
                )

    @staticmethod
    def _same_cover_type(type_a: str, type_b: str) -> bool:
        """Whether two land cover types are equivalent (generic aliases included)."""
        if type_a == type_b:
            return True
        return type_a in GENERIC_COVER_ALIASES and type_b in GENERIC_COVER_ALIASES

    def _check_land_cover_matches_structure(
        self, spatial_structure: HydroUnits
    ) -> None:
        """
        Check that the model land cover matches the spatial structure land cover.

        The land cover names/types are declared twice (once on the ``HydroUnits`` and
        once on the model), and they must agree. A mismatch would otherwise surface as
        a confusing low-level error when the C++ model is built. This validates the two
        definitions up front and reports the exact difference.

        Parameters
        ----------
        spatial_structure
            The hydro units passed to :meth:`setup`.

        Raises
        ------
        ConfigurationError
            If the model and hydro units define different land covers.
        """
        hu_names = list(getattr(spatial_structure, "land_cover_names", []) or [])
        hu_types = list(getattr(spatial_structure, "land_cover_types", []) or [])
        model_map = dict(zip(self.land_cover_names, self.land_cover_types))
        hu_map = dict(zip(hu_names, hu_types))

        matches = set(model_map) == set(hu_map) and all(
            self._same_cover_type(model_map[name], hu_map[name]) for name in model_map
        )
        if not matches:
            raise ConfigurationError(
                "The land cover definition of the model does not match that of the "
                "hydro units (spatial structure); they must be identical. Pass the "
                "same land_cover_names/land_cover_types to both HydroUnits (or "
                "Catchment) and the model.\n"
                f"  Model:      names={self.land_cover_names}, "
                f"types={self.land_cover_types}\n"
                f"  HydroUnits: names={hu_names}, types={hu_types}",
                item_name="land_cover",
                reason="Land cover mismatch between model and hydro units",
            )

    def _set_basic_options(self, kwargs: dict[str, Any]) -> None:
        """
        Set basic solver and model configuration options from kwargs.

        Extracts and applies the following options if present:
        - 'solver': Numerical solver name
        - 'record_all': Whether to record all state/flux values
        - 'channel_routing': Channel routing scheme between subbasins
        - 'route_local_runoff': Whether the local runoff travels through the reach
        - 'land_cover_types': List of land cover types
        - 'land_cover_names': List of land cover names

        Parameters
        ----------
        kwargs
            Keyword arguments containing basic options.
        """
        if "solver" in kwargs:
            self.solver = kwargs["solver"]
        if "record_all" in kwargs:
            self.record_all = kwargs["record_all"]
        if "channel_routing" in kwargs:
            self.channel_routing = str(kwargs["channel_routing"])
        if "route_local_runoff" in kwargs:
            self.route_local_runoff = bool(kwargs["route_local_runoff"])
        if "land_cover_types" in kwargs:
            self.land_cover_types = kwargs["land_cover_types"]
        if "land_cover_names" in kwargs:
            self.land_cover_names = kwargs["land_cover_names"]

    def _add_allowed_kwargs(self, kwargs: Any) -> None:
        """
        Add keys to the set of allowed keyword arguments.

        Parameters
        ----------
        kwargs
            Keys (as iterable) to add to allowed_kwargs set.
        """
        self.allowed_kwargs.update(kwargs)

    def _validate_kwargs(self, kwargs: dict[str, Any]) -> None:
        """
        Validate that all provided keyword arguments are allowed.

        Parameters
        ----------
        kwargs
            Keyword arguments to validate against allowed_kwargs.

        Raises
        ------
        TypeError
            If any kwargs are not in the allowed set.
        """
        # Validate optional keyword arguments.
        validate_kwargs(kwargs, self.allowed_kwargs)

    def _generate_structure(self) -> None:
        """
        Generate the complete model structure.

        Creates all bricks (land covers, storages, etc.) and their processes
        based on the model's structure definition. This includes:
        - Creating basic structure elements
        - Adding all defined bricks
        - Adding brick parameters
        - Adding brick processes
        - Setting up logging

        Raises
        ------
        RuntimeError
            If structure creation fails.
        """
        # Structure variants, in order: the first is the primary (structure 1), which
        # also defines the catchment-level sub-basin components. Units are auto-assigned
        # (in the C++ core) to the variant matching their land covers, so a unit lacking
        # a cover carries no zero-area brick for it. Most models have a single variant.
        # A variant may optionally carry a 4th element: an options override (a dict
        # merged over self.options for that variant only, e.g. {"with_snow": False} for
        # a water variant whose precipitation goes directly into open water).
        for i, variant in enumerate(self._define_structure_variants()):
            if len(variant) == 4:
                land_cover_names, land_cover_types, structure, options_override = (
                    variant
                )
            else:
                land_cover_names, land_cover_types, structure = variant
                options_override = None

            if i > 0:
                self.settings.add_structure()
            saved = (
                self.land_cover_names,
                self.land_cover_types,
                self.structure,
                self.options,
            )
            self.land_cover_names = land_cover_names
            self.land_cover_types = land_cover_types
            self.structure = structure
            if options_override:
                self.options = {**self.options, **options_override}
            try:
                self._generate_one_structure()
            finally:
                (
                    self.land_cover_names,
                    self.land_cover_types,
                    self.structure,
                    self.options,
                ) = saved

    def _generate_one_structure(self) -> None:
        """Generate one structure variant from the current land covers and structure."""
        # Generate basic elements
        self._set_structure_basics()

        # Generate the structure
        for key, brick in self.structure.items():

            # Select or add the brick
            self._set_structure_brick(brick, key)

            # Mark the brick as computed directly (explicit, no ODE solver) if requested
            if brick.get("computed_directly", False):
                self.settings.set_current_brick_computed_directly()

            # Make the brick represent a land cover's area instead of the unit's
            if "area_of" in brick:
                self.settings.set_current_brick_area_of(brick["area_of"])

            # Add brick parameters if any
            if "parameters" in brick:
                for param, value in brick["parameters"].items():
                    self.settings.add_brick_parameter(param, value)

            # Add brick processes if any
            if "processes" in brick:
                for process, process_data in brick["processes"].items():
                    self._set_structure_process(key, process, process_data)

        self.settings.add_logging_to("outlet")
        # The reach values (in mm over the drained area, like the outlet) are logged
        # whenever the channel routing is on: three series per subbasin, the state of
        # the routing. A catchment without a network has no use for them, and adding
        # labels would change the recorded set of existing runs.
        if self.channel_routing != "none":
            for item in ("reach:inflow", "reach:outflow", "reach:storage"):
                self.settings.add_logging_to(item)

    def _define_structure_variants(
        self,
    ) -> list[tuple[list[str], list[str], dict[str, Any]]]:
        """Define the ordered structure variants of the model.

        Each entry is a (land_cover_names, land_cover_types, structure) tuple emitted
        as a separate model structure. The **first** is the primary (structure 1); the
        rest are alternative variants. Units, and the subbasins for their
        catchment-level components, are auto-assigned (in the C++ core) to the variant
        whose land-cover set matches their present land covers, so a unit lacking a
        cover carries no zero-area brick for it. The default splits the glacier covers
        off (see ``_split_glacier_variants``): a glacier-free base variant plus a
        with-glacier one, or the model's own structure alone when it has no glacier.
        Models override this for other splits (e.g. the HBV water variant).

        An entry may optionally be a 4-tuple
        ``(names, types, structure, options_override)`` where ``options_override`` is a
        dict merged over ``self.options`` while that variant is generated (e.g.
        ``{"with_snow": False}`` for an HBV water variant, whose precipitation goes
        directly into open water with no snowpack).
        """
        return self._split_glacier_variants(
            self.land_cover_names, self.land_cover_types, self.structure
        )

    def _set_snow_defaults(self, **overrides: Any) -> None:
        """Set the snow options: the shared defaults, with the model's own values.

        Called in the model constructor before the user options are applied.

        Parameters
        ----------
        **overrides
            The snow options the model sets differently (keys of ``SNOW_DEFAULTS``).
            ``snow_melt_process=None`` builds no snow unless the user sets one.
        """
        unknown = set(overrides) - set(SNOW_DEFAULTS)
        if unknown:
            raise ValueError(f"Unknown snow options: {sorted(unknown)}")
        self.options.update({**SNOW_DEFAULTS, **overrides})

    def _check_snow_options(self) -> None:
        """Check that the snow options are compatible, before building anything.

        The water retention requirements (for refreezing and for routing the rain to
        the snowpacks) are checked when the snowpacks are generated.
        """
        if self.options.get("snow_redistribution_liquid_water"):
            missing = [
                name
                for name in ("snow_redistribution", "snow_water_retention_process")
                if self.options.get(name) is None
            ]
            if missing:
                raise ConfigurationError(
                    f"Moving the snowpack liquid water with the redistributed snow "
                    f"('snow_redistribution_liquid_water') needs "
                    f"{' and '.join(repr(name) for name in missing)}.",
                    item_name="snow_redistribution_liquid_water",
                    item_value=True,
                    reason="Missing snow option",
                )

        refreezing = self.options.get("snow_refreezing_process")
        melt = self.options.get("snow_melt_process")
        if (
            melt is not None
            and refreezing == "refreeze:degree_day"
            and melt not in DEGREE_DAY_MELT_PROCESSES
        ):
            raise ConfigurationError(
                "The refreeze:degree_day process requires a degree-day snow melt "
                "process (melt:degree_day or melt:degree_day_seasonal). Use "
                "'refreeze:degree_day_seasonal' (own seasonal factor, PREVAH) with "
                "other melt processes.",
                item_name="snow_melt_process",
                item_value=melt,
                reason="Incompatible option",
            )

    def _snow_redistribution_liquid_water(self) -> bool:
        """Whether the liquid water held in the snowpack moves with its snow.

        Unset ('snow_redistribution_liquid_water' None), it follows the method: wflow
        moves the liquid water, SnowSlide and Frey & Holzmann do not. There is liquid
        water to move only with a snow water retention process.
        """
        redistribution = self.options.get("snow_redistribution")
        if redistribution is None:
            return False
        if self.options.get("snow_water_retention_process") is None:
            return False
        liquid = self.options.get("snow_redistribution_liquid_water")
        if liquid is None:
            return redistribution == "transport:snow_wflow"
        return bool(liquid)

    def _set_glacier_defaults(self, module: str = "gsm") -> None:
        """Set the glacier options and allow the glacier land cover type.

        For the models that support glaciers, called in their constructor before the
        user options are applied.

        Parameters
        ----------
        module
            The default glacier formulation (the 'glacier_module' option).
        """
        self.options["glacier_infinite_storage"] = True
        self.options["glacier_module"] = module
        self.options["snow_ice_transformation"] = None
        if "glacier" not in self.allowed_land_cover_types:
            self.allowed_land_cover_types.append("glacier")

    @property
    def _glacier_cover_names(self) -> list[str]:
        """The names of the glacier land covers, in declaration order."""
        return [
            name
            for name, cover_type in zip(self.land_cover_names, self.land_cover_types)
            if cover_type == "glacier"
        ]

    def _add_glacier_bricks(self, melt_process: str | None) -> None:
        """Set the glacier module and add its bricks to the structure.

        The module is set (from the 'glacier_module' option) only when the model has
        glacier covers, so ``self._glacier_module is not None`` means the model has
        glaciers. Models call this where the brick order requires it in their
        ``_define_structure``.

        Parameters
        ----------
        melt_process
            The ice melt process (usually the snow melt process).

        Raises
        ------
        ConfigurationError
            If the model has glacier covers but no melt process (no snow).
        """
        self._glacier_module = None
        if not self._glacier_cover_names:
            return
        if melt_process is None:
            raise ConfigurationError(
                f"A glacier land cover needs a snow melt process in "
                f"{type(self).__name__} (the glacier melts only when snow-free, and "
                f"with the same melt formulation); set 'snow_melt_process'.",
                item_name="snow_melt_process",
                item_value=None,
                reason="Glacier without snow",
            )
        self._glacier_module = GlacierModule.get_module(self.options["glacier_module"])
        self._glacier_module.add_bricks(
            self.structure,
            self._glacier_cover_names,
            melt_process=melt_process,
            options=self.options,
        )

    def _add_glacier_parameter_aliases(self) -> None:
        """Add the glacier module's parameter aliases and default values."""
        if self._glacier_module is None:
            return
        names = self._glacier_cover_names
        self.parameter_aliases.update(self._glacier_module.parameter_aliases(names))
        self.parameter_defaults.update(self._glacier_module.parameter_defaults(names))

    def _split_glacier_variants(
        self,
        names: list[str],
        types: list[str],
        structure: dict[str, Any],
    ) -> list[tuple[list[str], list[str], dict[str, Any]]]:
        """Split a structure that may contain glacier covers into glacier variants.

        Returns a glacier-free **base** variant (the glacier land covers dropped, and
        the catchment-level bricks the glacier module lists with them) plus a
        **with-glacier** variant (all covers), so glacier-free units carry no glacier
        brick while glacierized units do. Each subbasin builds its catchment-level
        bricks from the variant matching the covers of its units, so a subbasin
        without glaciers carries no glacier reservoir either. Returns the single input
        variant when there is no glacier cover or no glacier module is set.

        The default ``_define_structure_variants`` calls this; a model overriding it
        calls this on its own structures (e.g. HBV on its non-water covers). The
        glacier handling is thus shared, with the formulation pluggable via the glacier
        module.
        """
        glacier_names = [
            name for name, cover_type in zip(names, types) if cover_type == "glacier"
        ]
        if not glacier_names or self._glacier_module is None:
            return [(names, types, structure)]

        land_cover_keys = self._glacier_module.land_cover_keys(glacier_names)
        base_names = [
            name for name, cover_type in zip(names, types) if cover_type != "glacier"
        ]
        base_types = [cover_type for cover_type in types if cover_type != "glacier"]
        base_structure = {
            key: brick for key, brick in structure.items() if key not in land_cover_keys
        }

        # Glacier-free base first (primary), then the with-glacier variant.
        return [
            (base_names, base_types, base_structure),
            (names, types, structure),
        ]

    def _set_structure_basics(self) -> None:
        """
        Generate basic model structure elements.

        Sets up the fundamental structure including precipitation splitting,
        land covers, and snowpack processes based on model options.

        This method extracts relevant options and calls settings methods
        to generate the base structure.
        """
        snow = {
            key: self.options.get(key, value) for key, value in SNOW_DEFAULTS.items()
        }
        snow_melt_process = snow["snow_melt_process"]
        # No snow melt process means no snow. An explicit 'with_snow' wins (e.g. the
        # HBV water variant sets it False to send all precipitation directly into
        # open water, with no snowpack).
        with_snow = self.options.get("with_snow", snow_melt_process is not None)

        self.settings.generate_base_structure(
            self.land_cover_names,
            self.land_cover_types,
            with_snow=with_snow,
            # Unused without snow, but the settings need a valid name.
            snow_melt_process=snow_melt_process or "melt:degree_day",
            # Which splitter divides precipitation into rain and snow. None keeps
            # the default (linear, or CemaNeige when the melt is CemaNeige);
            # 'snow_rain:threshold' switches to a single calibrated temperature.
            snow_rain_process=snow["snow_rain_process"],
            snow_ice_transformation=self.options.get("snow_ice_transformation"),
            snow_redistribution=snow["snow_redistribution"],
            snow_redistribution_liquid_water=self._snow_redistribution_liquid_water(),
            snow_water_retention_process=snow["snow_water_retention_process"],
            snow_refreezing_process=snow["snow_refreezing_process"],
            snow_sublimation_process=snow["snow_sublimation_process"],
            rain_to_snowpack=snow["rain_to_snowpack"],
            forest_interception=self.options.get("forest_interception", False),
            canopy_interception_process=self.options.get(
                "canopy_interception_process", "outflow:threshold"
            ),
            canopy_et_process=self.options.get("canopy_et_process", "et:open_water"),
            interception_covers=self.options.get("interception_covers"),
        )

    def _set_structure_brick(self, brick: dict[str, Any], key: str) -> None:
        """
        Add or select a brick in the model structure.

        Parameters
        ----------
        brick
            Brick definition dictionary containing 'kind' and 'attach_to' keys.
        key
            Name/identifier for the brick.

        Raises
        ------
        RuntimeError
            If brick has an invalid 'attach_to' value.
        """
        if brick["kind"] == "land_cover":
            self.settings.select_hydro_unit_brick(key)
        else:
            if brick["attach_to"] == "hydro_unit":
                self.settings.add_hydro_unit_brick(key, brick["kind"])
            elif brick["attach_to"] in ("subbasin", "sub_basin"):
                self.settings.add_subbasin_brick(key, brick["kind"])
            else:
                raise ConfigurationError(
                    f'Brick {key} has an invalid "attach_to" value.',
                    item_name="attach_to",
                    item_value=brick.get("attach_to"),
                    reason="Invalid value",
                )

    def _set_structure_process(
        self, key: str, process: str, process_data: dict[str, Any]
    ) -> None:
        """
        Add a process to a brick in the model structure.

        Parameters
        ----------
        key
            Name of the brick containing this process.
        process
            Name/identifier for the process.
        process_data
            Process definition dictionary containing 'kind', 'target', and optional
            'log', 'instantaneous' and 'gate' keys ('gate' names a brick whose state
            modulates the process rate without receiving its flux, e.g. the soil
            moisture store gating the PREVAH percolation).

        Raises
        ------
        RuntimeError
            If process lacks a required target (unless it's an ET process).
        """
        instantaneous = False
        if "instantaneous" in process_data:
            instantaneous = process_data["instantaneous"]

        log = False
        if "log" in process_data:
            log = process_data["log"]

        # A process may target a single brick ('target') or fan out to several
        # bricks ('targets', a list — e.g. the HBV-96 capillary to per-class soils).
        targets: list[str] = []
        if "targets" in process_data:
            targets = list(process_data["targets"])
        elif "target" in process_data:
            targets = [process_data["target"]]
        else:
            kind = process_data["kind"]
            if not (kind.startswith("et:") or kind.startswith("interception:")):
                raise ConfigurationError(
                    f"Brick {key} has a process ({process}) without a target.",
                    item_name="target",
                    reason="Missing required target",
                )

        first_target = targets[0] if targets else ""
        self.settings.add_brick_process(
            process,
            process_data["kind"],
            first_target,
            log=log,
            instantaneous=instantaneous,
        )
        for extra_target in targets[1:]:
            self.settings.add_process_output(extra_target)
        if "gate" in process_data:
            # A process can read the state of several bricks (e.g. one soil moisture
            # store per land cover); each is registered in turn.
            gates = process_data["gate"]
            if isinstance(gates, str):
                gates = [gates]
            for gate in gates:
                self.settings.set_process_gate_brick(gate)

    def _set_parameter_values(self, parameters: ParameterSet) -> None:
        """
        Apply parameter values to the model.

        Iterates through model parameters and sets them in the model settings,
        then updates the underlying C++ model with the new parameters.

        Parameters
        ----------
        parameters
            ParameterSet containing the parameter values to apply.

        Raises
        ------
        RuntimeError
            If setting parameter values fails.
        """
        model_params = parameters.get_model_parameters()
        for _, param in model_params.iterrows():
            if not self.settings.set_parameter_value(
                param["component"], param["name"], param["value"]
            ):
                raise ModelError("Failed setting parameter values.")
        # Push any monthly-varying values (e.g. monthly canopy capacity) so their
        # modifier is (re)attached before update_parameters registers it.
        for component, name, values in parameters.get_monthly_parameters():
            if isinstance(component, (list, tuple)):
                component = ",".join(component)
            if not self.settings.set_parameter_monthly_values(component, name, values):
                raise ModelError("Failed setting monthly parameter values.")
        # The per-unit values are only known once the parameters meet the hydro
        # units, so this is where they get the range check a scalar gets when set.
        if self.spatial_structure is not None:
            parameters.check_spatial_values(self.spatial_structure)
        # Push any spatial (per-unit) bindings so each unit reads its own value.
        for component, name, prop in parameters.get_spatial_parameters():
            if isinstance(component, (list, tuple)):
                component = ",".join(component)
            self.settings.set_parameter_spatial_from_property(component, name, prop)
        # Push the bindings of the parameters that are both spatial and monthly: each
        # unit then follows its own monthly series.
        for component, name, props in parameters.get_spatial_monthly_parameters():
            if isinstance(component, (list, tuple)):
                component = ",".join(component)
            self.settings.set_parameter_spatial_monthly_from_properties(
                component, name, props
            )
        self.model.update_parameters(self.settings.settings)

    def _set_forcing(self, forcing: Forcing | None) -> None:
        """
        Attach forcing data to the model.

        If forcing is provided, spatializes it and attaches it to hydro units.
        If no forcing is provided, verifies that forcing was previously loaded.

        Parameters
        ----------
        forcing
            Forcing object with meteorological data, or None if already set.

        Raises
        ------
        RuntimeError
            If no forcing data is available.
        """
        if forcing is not None:
            self.set_forcing(forcing)
        elif not self.model.forcing_loaded():
            raise ModelError(
                "Please provide the forcing data at least once.", is_initialized=False
            )
