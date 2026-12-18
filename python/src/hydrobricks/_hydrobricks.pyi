"""
hydrobricks Python interface
"""

from __future__ import annotations

import collections.abc
import typing

import numpy
import numpy.typing

__all__: list[str] = [
    "Action",
    "ActionGlacierEvolutionAreaScaling",
    "ActionGlacierEvolutionDeltaH",
    "ActionGlacierSnowToIceTransformation",
    "ActionLandCoverChange",
    "LogNull",
    "ModelHydro",
    "Parameter",
    "ParameterModifier",
    "ParameterModifierType",
    "SettingsBasin",
    "SettingsModel",
    "Subbasin",
    "TimeSeries",
    "close_log",
    "compute_cast_shadows",
    "compute_daily_potential_radiation_sums",
    "init",
    "init_log",
    "set_debug_log_level",
    "set_max_log_level",
    "set_message_log_level",
]

class SettingsModel:
    def __init__(self) -> None: ...
    def add_brick_logging(self, name: str) -> None:
        """
        Add logging of an item (e.g. a state) to the selected brick.
        """

    def add_brick_parameter(
        self,
        name: str,
        value: typing.SupportsFloat | typing.SupportsIndex,
        kind: str = "constant",
    ) -> None:
        """
        Add a brick parameter.
        """

    def add_brick_process(
        self, name: str, kind: str, target: str = "", log: bool = False
    ) -> None:
        """
        Add a process to a brick.
        """

    def add_hydro_unit_brick(self, name: str, kind: str = "storage") -> None:
        """
        Add a hydro unit brick.
        """

    def add_land_cover_brick(self, name: str, kind: str) -> None:
        """
        Add a land cover brick.
        """

    def add_logging_to(self, name: str) -> None:
        """
        Add logging to the item.
        """

    def add_process_forcing(self, name: str) -> None:
        """
        Add a process forcing.
        """

    def add_process_logging(self, name: str) -> None:
        """
        Add logging of an item (e.g. 'output') to the selected process.
        """

    def add_process_output(self, target: str) -> None:
        """
        Add an output target to the selected process.
        """

    def add_process_parameter(
        self,
        name: str,
        value: typing.SupportsFloat | typing.SupportsIndex,
        kind: str = "constant",
    ) -> None:
        """
        Add a process parameter.
        """

    def add_snow_ice_transformation(
        self, transformation_process: str = "transform:snow_ice_swat"
    ) -> None:
        """
        Add the snow-ice transformation process.
        """

    def add_snow_redistribution(
        self,
        redistribution_process: str = "transport:snow_slide",
        skip_glaciers: bool = False,
        move_liquid_water: bool = False,
    ) -> None:
        """
        Add the snow redistribution process.
        """

    def add_snowpack_refreezing(
        self, refreezing_process: str = "refreeze:degree_day"
    ) -> None:
        """
        Add a refreezing process to the snowpacks (requires water retention).
        """

    def add_snowpack_sublimation(self, sublimation_process: str) -> None:
        """
        Add a sublimation process to the snowpacks (snow to the atmosphere).
        """

    def add_structure(self) -> int:
        """
        Add a new (empty) model-structure variant and select it. Returns its id.
        """

    def add_subbasin_brick(self, name: str, kind: str = "storage") -> None:
        """
        Add a subbasin brick.
        """

    def generate_canopy_interception(
        self,
        cover_name: str,
        throughfall_target: str,
        throughfall_process: str = "outflow:threshold",
        interception_et_process: str = "et:open_water",
    ) -> None:
        """
        Generate a canopy interception store on a cover's rain path.
        """

    def generate_precipitation_splitters(
        self, with_snow: bool = True, splitter_type: str = "snow_rain:linear"
    ) -> None:
        """
        Generate the precipitation splitters.
        """

    def generate_snowpacks(self, snow_melt_process: str) -> None:
        """
        Generate the snowpack.
        """

    def generate_snowpacks_with_water_retention(
        self,
        snow_melt_process: str,
        outflow_process: str,
        rain_to_snowpack: bool = False,
    ) -> None:
        """
        Generate the snowpack with liquid water retention.
        """

    def get_structure(self) -> list:
        """
        Export the model structure (bricks, processes, fluxes, splitters) as a list of structure-variant dicts, for inspection/visualization.
        """

    def log_all(self, log_all: bool = True) -> None:
        """
        Logging all components.
        """

    def record_fractions(self, record: bool = True) -> None:
        """
        Record the land-cover fractions over time (selective recording).
        """

    def select_hydro_unit_brick(self, name: str) -> None:
        """
        Select a hydro unit brick.
        """

    def select_process(self, name: str) -> None:
        """
        Select a process of the selected brick by name.
        """

    def set_channel_routing(
        self, scheme: str, route_local_runoff: bool = False
    ) -> None:
        """
        Set the channel routing scheme between the subbasins ('none', 'lag', 'muskingum' or 'muskingum_cunge') and whether the local runoff is routed too.
        """

    def set_current_brick_area_of(self, land_cover: str) -> None:
        """
        Make the selected brick represent the area of a land cover (scales its capacity and ET).
        """

    def set_current_brick_computed_directly(self) -> None:
        """
        Mark the selected brick as computed directly (explicitly, without the ODE solver).
        """

    def set_parameter_monthly_values(
        self,
        component: str,
        name: str,
        values: collections.abc.Sequence[typing.SupportsFloat | typing.SupportsIndex],
    ) -> bool:
        """
        Setting monthly-varying values (12) for one of the model parameters.
        """

    def set_parameter_spatial_from_property(
        self, component: str, name: str, property: str
    ) -> None:
        """
        Bind a parameter to a per-unit hydro-unit property (spatial parameter).
        """

    def set_parameter_spatial_monthly_from_properties(
        self, component: str, name: str, properties: collections.abc.Sequence[str]
    ) -> None:
        """
        Bind a parameter to 12 per-unit hydro-unit properties, one per calendar month.
        """

    def set_parameter_value(
        self,
        component: str,
        name: str,
        value: typing.SupportsFloat | typing.SupportsIndex,
    ) -> bool:
        """
        Setting one of the model parameter.
        """

    def set_process_gate_brick(self, name: str) -> None:
        """
        Set the gate brick of the selected process (read-only state access; no flux).
        """

    def set_process_outputs_as_instantaneous(self) -> None:
        """
        Set the process outputs as instantaneous.
        """

    def set_process_outputs_as_static(self) -> None:
        """
        Set the process outputs as static.
        """

    def set_solver(self, name: str) -> None:
        """
        Set the solver.
        """

    def set_spinup_days(self, days: typing.SupportsInt | typing.SupportsIndex) -> None:
        """
        Set the spin-up duration: the first days of the modelling period are replayed (unlogged) to initialize the states before the run restarts at the period start.
        """

    def set_timer(
        self,
        start_date: str,
        end_date: str,
        time_step: typing.SupportsInt | typing.SupportsIndex,
        time_step_unit: str,
    ) -> None:
        """
        Set the modelling time properties.
        """

class SettingsBasin:
    def __init__(self) -> None: ...
    def add_hydro_unit(
        self,
        id: typing.SupportsInt | typing.SupportsIndex,
        area: typing.SupportsFloat | typing.SupportsIndex,
        elevation: typing.SupportsFloat | typing.SupportsIndex = -9999,
        subbasin_id: typing.SupportsInt | typing.SupportsIndex = 1,
    ) -> None:
        """
        Add a hydro unit to the spatial structure.
        """

    def add_hydro_unit_property_double(
        self, name: str, value: typing.SupportsFloat | typing.SupportsIndex, unit: str
    ) -> None:
        """
        Set a hydro unit property.
        """

    def add_hydro_unit_property_str(self, name: str, value: str) -> None:
        """
        Set a hydro unit property.
        """

    def add_land_cover(
        self,
        name: str,
        kind: str,
        fraction: typing.SupportsFloat | typing.SupportsIndex,
    ) -> None:
        """
        Add a land cover element.
        """

    def add_lateral_connection(
        self,
        giver_hydro_unit_id: typing.SupportsInt | typing.SupportsIndex,
        receiver_hydro_unit_id: typing.SupportsInt | typing.SupportsIndex,
        fraction: typing.SupportsFloat | typing.SupportsIndex,
        type: str = "",
    ) -> None:
        """
        Add a lateral connection between two hydro units.
        """

    def add_subbasin(
        self,
        id: typing.SupportsInt | typing.SupportsIndex,
        downstream_id: typing.SupportsInt | typing.SupportsIndex = 0,
        name: str = "",
    ) -> None:
        """
        Add a subbasin to the river network (and select it for the following properties).
        """

    def add_subbasin_property_double(
        self,
        name: str,
        value: typing.SupportsFloat | typing.SupportsIndex,
        unit: str = "",
    ) -> None:
        """
        Set a numeric property of the selected subbasin.
        """

    def add_subbasin_property_str(self, name: str, value: str) -> None:
        """
        Set a string property of the selected subbasin.
        """

    def clear(self) -> None:
        """
        Clear the basin settings.
        """

    def get_hydro_unit_count(self) -> int:
        """
        Get the number of hydro units.
        """

    def get_hydro_unit_subbasin_ids(self) -> list[int]:
        """
        Get the subbasin ID of every hydro unit, in declaration order.
        """

    def get_lateral_connection_count(self) -> int:
        """
        Get the number of lateral connections.
        """

    def get_subbasin_count(self) -> int:
        """
        Get the number of declared subbasins.
        """

    def get_subbasin_downstream_ids(self) -> list[int]:
        """
        Get the downstream IDs of the declared subbasins (0: terminal outlet).
        """

    def get_subbasin_ids(self) -> list[int]:
        """
        Get the IDs of the declared subbasins.
        """

    def get_subbasin_property_double(
        self, index: typing.SupportsInt | typing.SupportsIndex, name: str
    ) -> float:
        """
        Get a numeric property of a subbasin by index.
        """

    def parse(self, path: str) -> bool:
        """
        Load the hydro units (and the river network) from a netCDF file.
        """

    def validate_network(self) -> None:
        """
        Check the river network (subbasin tree and hydro unit assignment); raises on error.
        """

class Subbasin:
    def __init__(self) -> None: ...
    def init(self, spatial_structure: SettingsBasin) -> None:
        """
        Initialize the basin.
        """

class Parameter:
    name: str
    def __init__(
        self, name: str, value: typing.SupportsFloat | typing.SupportsIndex
    ) -> None: ...
    def __repr__(self) -> str: ...
    def get_name(self) -> str:
        """
        Get the parameter name.
        """

    def get_value(self) -> float:
        """
        Get the parameter value.
        """

    def has_modifier(self) -> bool:
        """
        Check if the parameter has a modifier.
        """

    def set_modifier(self, modifier: ParameterModifier) -> None:
        """
        Set the parameter modifier.
        """

    def set_name(self, name: str) -> None:
        """
        Set the parameter name.
        """

    def set_value(self, value: typing.SupportsFloat | typing.SupportsIndex) -> None:
        """
        Set the parameter value.
        """

    def update_from_modifier(
        self, date: typing.SupportsFloat | typing.SupportsIndex
    ) -> bool:
        """
        Update the parameter value using its modifier.
        """

    @property
    def value(self) -> float: ...
    @value.setter
    def value(self, value: typing.SupportsFloat | typing.SupportsIndex) -> None: ...

class ParameterModifierType:
    """
    Members:

      Yearly

      Monthly

      Dates
    """

    Dates: typing.ClassVar[ParameterModifierType]
    Monthly: typing.ClassVar[ParameterModifierType]
    Yearly: typing.ClassVar[ParameterModifierType]
    __members__: typing.ClassVar[dict[str, ParameterModifierType]]
    @typing.overload
    def __eq__(self, other: ParameterModifierType) -> bool: ...
    @typing.overload
    def __eq__(self, other: typing.Any) -> bool: ...
    def __getstate__(self) -> int: ...
    def __hash__(self) -> int: ...
    def __index__(self) -> int: ...
    def __init__(self, value: typing.SupportsInt | typing.SupportsIndex) -> None: ...
    def __int__(self) -> int: ...
    @typing.overload
    def __ne__(self, other: ParameterModifierType) -> bool: ...
    @typing.overload
    def __ne__(self, other: typing.Any) -> bool: ...
    def __repr__(self) -> str: ...
    def __setstate__(
        self, state: typing.SupportsInt | typing.SupportsIndex
    ) -> None: ...
    def __str__(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def value(self) -> int: ...

class ParameterModifier:
    @typing.overload
    def __init__(self) -> None: ...
    @typing.overload
    def __init__(self, type: ParameterModifierType) -> None: ...
    def get_type(self) -> ParameterModifierType:
        """
        Get the modifier type.
        """

    def set_dates_and_values(
        self,
        dates: collections.abc.Sequence[typing.SupportsFloat | typing.SupportsIndex],
        values: collections.abc.Sequence[typing.SupportsFloat | typing.SupportsIndex],
    ) -> bool:
        """
        Set the parameter values for specific dates.
        """

    def set_monthly_values(
        self,
        values: collections.abc.Sequence[typing.SupportsFloat | typing.SupportsIndex],
    ) -> bool:
        """
        Set the parameter values for each month (12 values).
        """

    def set_type(self, type: ParameterModifierType) -> None:
        """
        Set the modifier type.
        """

    def set_yearly_values(
        self,
        year_start: typing.SupportsInt | typing.SupportsIndex,
        year_end: typing.SupportsInt | typing.SupportsIndex,
        values: collections.abc.Sequence[typing.SupportsFloat | typing.SupportsIndex],
    ) -> bool:
        """
        Set the parameter values for a range of years.
        """

    def update_value(self, date: typing.SupportsFloat | typing.SupportsIndex) -> float:
        """
        Update the parameter value based on date.
        """

    def updates_on_date_change(self) -> bool: ...
    def updates_on_month_change(self) -> bool: ...
    def updates_on_year_change(self) -> bool: ...

class TimeSeries:
    @staticmethod
    def create(
        data_name: str,
        time: typing.Annotated[numpy.typing.ArrayLike, numpy.float64, "[m, 1]"],
        ids: typing.Annotated[numpy.typing.ArrayLike, numpy.int32, "[m, 1]"],
        data: typing.Annotated[numpy.typing.ArrayLike, numpy.float64, "[m, n]"],
    ) -> TimeSeries: ...

class ModelHydro:
    def __init__(self) -> None: ...
    def add_action(self, action: Action) -> bool:
        """
        Adding a action to the model.
        """

    def add_time_series(self, time_series: TimeSeries) -> bool:
        """
        Adding a time series to the model, which takes its ownership (the Python object is unusable afterwards).
        """

    def attach_time_series_to_hydro_units(self) -> bool:
        """
        Attach the time series.
        """

    def clear_time_series(self) -> None:
        """
        Clear time series. Use only if the time series were created with ModelHydro::ClearTimeSeries.
        """

    def close_log(self) -> None:
        """
        Flush and close the model's own log file.
        """

    def create_time_series(
        self,
        data_name: str,
        time: typing.Annotated[numpy.typing.ArrayLike, numpy.float64, "[m, 1]"],
        ids: typing.Annotated[numpy.typing.ArrayLike, numpy.int32, "[m, 1]"],
        data: typing.Annotated[numpy.typing.ArrayLike, numpy.float64, "[m, n]"],
    ) -> bool:
        """
        Create a time series and add it to the model.
        """

    def dump_outputs(self, path: str) -> bool:
        """
        Dump the model outputs to file.
        """

    def forcing_loaded(self) -> bool:
        """
        Check if the forcing data were loaded.
        """

    def get_action_count(self) -> int:
        """
        Get the number of actions.
        """

    def get_channel_routing_scheme(self) -> str:
        """
        Get the name of the channel routing scheme in use.
        """

    def get_hydro_unit_areas(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, 1]"]:
        """
        Get the hydro unit areas in recorded order.
        """

    def get_hydro_unit_fractions(
        self, label: str
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, n]"]:
        """
        Get the recorded land-cover fraction series for a label (time x units).
        """

    def get_hydro_unit_ids(self) -> list[int]:
        """
        Get the hydro unit ids in recorded order.
        """

    def get_hydro_unit_label_basis(self, label: str) -> str:
        """
        Get the area a recorded hydro unit component is expressed over.
        """

    def get_hydro_unit_subbasin_fractions(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, 1]"]:
        """
        Get the share of its subbasin's area covered by each hydro unit, in recorded order.
        """

    def get_hydro_unit_values(
        self, label: str
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, n]"]:
        """
        Get the recorded hydro unit series for a component label (time x units).
        """

    def get_outlet_discharge(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, 1]"]:
        """
        Get the outlet discharge (mm over the catchment area).
        """

    def get_reach_lengths(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, 1]"]:
        """
        Get the length of each subbasin's reach [m], in the order of get_subbasin_ids().
        """

    def get_reach_slopes(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, 1]"]:
        """
        Get the slope of each subbasin's reach [m/m], in the order of get_subbasin_ids().
        """

    def get_reach_subreach_counts(self) -> list[int]:
        """
        Get the number of sub reaches each subbasin's reach is divided into.
        """

    def get_reach_travel_times(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, 1]"]:
        """
        Get the travel time of each subbasin's reach at the reference discharge [days].
        """

    def get_recorded_hydro_unit_fraction_labels(self) -> list[str]:
        """
        Get the labels of the recorded land-cover fractions.
        """

    def get_recorded_hydro_unit_labels(self) -> list[str]:
        """
        Get the labels of the recorded hydro unit components.
        """

    def get_sporadic_action_item_count(self) -> int:
        """
        Get the number of action items.
        """

    def get_subbasin_count(self) -> int:
        """
        Get the number of subbasins.
        """

    def get_subbasin_discharge(
        self, subbasin_id: typing.SupportsInt | typing.SupportsIndex
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, 1]"]:
        """
        Get the discharge at a subbasin outlet (mm over its drained area).
        """

    def get_subbasin_downstream_ids(self) -> list[int]:
        """
        Get the downstream subbasin ids (0: catchment outlet).
        """

    def get_subbasin_drained_areas(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, 1]"]:
        """
        Get the area drained at each subbasin outlet [m2].
        """

    def get_subbasin_ids(self) -> list[int]:
        """
        Get the subbasin ids (processing order, outlet last).
        """

    def get_subbasin_local_areas(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, 1]"]:
        """
        Get the area of each subbasin's own hydro units [m2].
        """

    def get_total_et(self) -> float:
        """
        Get the total amount of water lost by evapotranspiration.
        """

    def get_total_outlet_discharge(self) -> float:
        """
        Get the outlet discharge total.
        """

    def get_total_snow_storage_changes(self) -> float:
        """
        Get the total change in snow storage.
        """

    def get_total_water_storage_changes(self) -> float:
        """
        Get the total change in water storage.
        """

    def init_with_basin(
        self, model_settings: SettingsModel, basin_settings: SettingsBasin
    ) -> None:
        """
        Initialize the model and create the subbasin.
        """

    def is_valid(self) -> bool:
        """
        Check if the model is correctly set up.
        """

    def open_log(self, directory: str) -> None:
        """
        Open the model's own log file (hydrobricks_<timestamp>.log) in the given directory.
        """

    def reset(self) -> None:
        """
        Reset the model before another run.
        """

    def run(self) -> None:
        """
        Run the model.
        """

    def save_as_initial_state(self) -> None:
        """
        Save the model state as initial conditions.
        """

    def update_parameters(self, model_settings: SettingsModel) -> None:
        """
        Update the parameters with the provided values.
        """

class Action:
    def __init__(self) -> None: ...

class ActionLandCoverChange(Action):
    def __init__(self) -> None: ...
    def add_change(
        self,
        date: typing.SupportsFloat | typing.SupportsIndex,
        hydro_unit_id: typing.SupportsInt | typing.SupportsIndex,
        land_cover: str,
        area: typing.SupportsFloat | typing.SupportsIndex,
    ) -> None: ...
    def get_change_count(self) -> int: ...
    def get_land_cover_count(self) -> int: ...

class ActionGlacierEvolutionDeltaH(Action):
    def __init__(self) -> None: ...
    def add_lookup_tables(
        self,
        month_num: typing.SupportsInt | typing.SupportsIndex,
        land_cover: str,
        hu_ids: typing.Annotated[numpy.typing.ArrayLike, numpy.int32, "[m, 1]"],
        areas: typing.Annotated[numpy.typing.ArrayLike, numpy.float64, "[m, n]"],
        volumes: typing.Annotated[numpy.typing.ArrayLike, numpy.float64, "[m, n]"],
    ) -> None: ...
    def get_hydro_unit_ids(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.int32], "[m, 1]"]:
        """
        Get the hydro unit ids of the glacier.
        """

    def get_land_cover_name(self) -> str:
        """
        Get the land cover name (glacier name).
        """

    def get_lookup_table_area(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, n]"]:
        """
        Get the area lookup table.
        """

    def get_lookup_table_volume(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, n]"]:
        """
        Get the volumes lookup table.
        """

class ActionGlacierEvolutionAreaScaling(Action):
    def __init__(self) -> None: ...
    def add_lookup_tables(
        self,
        month_num: typing.SupportsInt | typing.SupportsIndex,
        land_cover: str,
        hu_ids: typing.Annotated[numpy.typing.ArrayLike, numpy.int32, "[m, 1]"],
        areas: typing.Annotated[numpy.typing.ArrayLike, numpy.float64, "[m, n]"],
        volumes: typing.Annotated[numpy.typing.ArrayLike, numpy.float64, "[m, n]"],
    ) -> None: ...
    def get_hydro_unit_ids(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.int32], "[m, 1]"]:
        """
        Get the hydro unit ids of the glacier.
        """

    def get_land_cover_name(self) -> str:
        """
        Get the land cover name (glacier name).
        """

    def get_lookup_table_area(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, n]"]:
        """
        Get the area lookup table.
        """

    def get_lookup_table_volume(
        self,
    ) -> typing.Annotated[numpy.typing.NDArray[numpy.float64], "[m, n]"]:
        """
        Get the volumes lookup table.
        """

class ActionGlacierSnowToIceTransformation(Action):
    def __init__(
        self,
        month: typing.SupportsInt | typing.SupportsIndex,
        day: typing.SupportsInt | typing.SupportsIndex,
        land_cover: str,
    ) -> None: ...
    def apply(self, date: typing.SupportsFloat | typing.SupportsIndex) -> bool:
        """
        Apply the action.
        """

    def get_day(self) -> int:
        """
        Get the day of the month the action is applied (1-31).
        """

    def get_land_cover_name(self) -> str:
        """
        Get the land cover name (glacier name).
        """

    def get_month(self) -> int:
        """
        Get the month the action is applied (1-12).
        """

    def init(self) -> bool:
        """
        Initialize the action.
        """

    def reset(self) -> None:
        """
        Reset the action.
        """

class LogNull:
    """
    Suppress the log output below the error level, e.g. in a 'with' block.
    """

    def __enter__(self) -> typing.Any: ...
    def __exit__(self, *args) -> None: ...
    def __init__(self) -> None: ...

def close_log() -> None:
    """
    Closes the log.
    """

def compute_cast_shadows(
    dem: numpy.ndarray,
    masked_dem: numpy.ndarray,
    pixel_size: typing.SupportsFloat | typing.SupportsIndex,
    tan_zenith: typing.SupportsFloat | typing.SupportsIndex,
    ray_angle: typing.SupportsFloat | typing.SupportsIndex,
    octant: typing.SupportsInt | typing.SupportsIndex,
) -> numpy.typing.NDArray[numpy.float64]:
    """
    Cast shadows of one sun position (1: shadowed, 0: sunlit, NaN outside the catchment).
    """

def compute_daily_potential_radiation_sums(
    dem: numpy.ndarray,
    masked_dem: numpy.ndarray,
    cos_slope: numpy.ndarray,
    sin_slope: numpy.ndarray,
    aspect_rad: numpy.ndarray,
    pixel_size: typing.SupportsFloat | typing.SupportsIndex,
    positions: typing.Annotated[numpy.typing.ArrayLike, numpy.float64],
    day_offsets: typing.Annotated[numpy.typing.ArrayLike, numpy.int32],
    with_cast_shadows: bool,
    n_threads: typing.SupportsInt | typing.SupportsIndex = 1,
) -> tuple:
    """
    Sum the potential radiation of the sun positions of each day (C++ kernel of PotentialSolarRadiation.calculate_daily_potential_radiation). Returns the sums and the largest excess of the incidence cosine over 1.
    """

def init() -> bool:
    """
    Initializes hydrobricks.
    """

def init_log(path: str) -> None:
    """
    Initializes log.
    """

def set_debug_log_level() -> None:
    """
    Set the log level to debug.
    """

def set_max_log_level() -> None:
    """
    Set the log level to max (max verbosity).
    """

def set_message_log_level() -> None:
    """
    Set the log level to message (standard).
    """
