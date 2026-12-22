from __future__ import annotations

import contextlib
import importlib
import logging
import sys
import threading
from collections.abc import Iterator
from enum import StrEnum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd
from cftime import num2date

from hydrobricks import caching
from hydrobricks._constants import TO_RAD
from hydrobricks._exceptions import (
    ConfigurationError,
    DataError,
    DependencyError,
    ForcingError,
)
from hydrobricks._forcing_units import (
    check_plausible,
    resolve_unit,
    unit_from_column_name,
)
from hydrobricks._optional import HAS_NETCDF, HAS_PYET, Dataset, pyet
from hydrobricks._units import Unit, convert_unit
from hydrobricks.parameters import ParameterSet
from hydrobricks.time_series import TimeSeries1D, TimeSeries2D

logger = logging.getLogger(__name__)

_PYET_PATCH_LOCK = threading.Lock()
_pyet_patch_users = 0
_pyet_patched: list[tuple[Any, Any]] = []


def _step_in_days(time: Any) -> float:
    """
    Spacing of the first two records of a time axis, in days.

    Returns
    -------
    The spacing in days, or 1 when the series is too short to tell.
    """
    if time is None or len(time) < 2:
        return 1.0

    time = np.asarray(time)
    spacing = pd.Timestamp(time[1]) - pd.Timestamp(time[0])
    step = spacing.total_seconds() / 86400.0

    return step if step > 0 else 1.0


def _day_of_year(tindex: pd.DatetimeIndex) -> pd.Series:
    """Day of the year of each date, as pyet.meteo_utils.day_of_year returns it."""
    return pd.Series(np.asarray(tindex.dayofyear), tindex, dtype=int)


@contextlib.contextmanager
def _fast_pyet_day_of_year() -> Iterator[None]:
    """
    Use a fast day of the year in pyet for the duration of the block.

    pyet (1.4) computes the day of the year by formatting every date as a string and
    parsing it back, which takes most of the time of a PET computation on a long
    series and is repeated for every hydro unit. The replacement returns the same
    integers from the date index directly. The original is restored when the last
    concurrent user leaves the block.
    """
    global _pyet_patch_users
    with _PYET_PATCH_LOCK:
        if _pyet_patch_users == 0:
            # pyet is imported lazily: load it so that its modules can be patched.
            importlib.import_module("pyet")
            for name, module in list(sys.modules.items()):
                if name != "pyet" and not name.startswith("pyet."):
                    continue
                original = getattr(module, "day_of_year", None)
                if original is None or original is _day_of_year:
                    continue
                _pyet_patched.append((module, original))
                module.day_of_year = _day_of_year
        _pyet_patch_users += 1
    try:
        yield
    finally:
        with _PYET_PATCH_LOCK:
            _pyet_patch_users -= 1
            if _pyet_patch_users == 0:
                for module, original in _pyet_patched:
                    module.day_of_year = original
                _pyet_patched.clear()


# Maps canonical PET method names (and their short aliases) to pyet function names.
_PET_METHOD_MAP: dict[str, str] = {
    "Penman": "penman",
    "penman": "penman",
    "Penman-Monteith": "pm",
    "pm": "pm",
    "ASCE-PM": "pm_asce",
    "pm_asce": "pm_asce",
    "FAO-56": "pm_fao56",
    "pm_fao56": "pm_fao56",
    "Priestley-Taylor": "priestley_taylor",
    "priestley_taylor": "priestley_taylor",
    "Kimberly-Penman": "kimberly_penman",
    "kimberly_penman": "kimberly_penman",
    "Thom-Oliver": "thom_oliver",
    "thom_oliver": "thom_oliver",
    "Blaney-Criddle": "blaney_criddle",
    "blaney_criddle": "blaney_criddle",
    "Hamon": "hamon",
    "hamon": "hamon",
    # Vapour-density Hamon (Schulla & Jasper 2000; used by PREVAH). Computed by
    # hydrobricks itself (see _HAMON_VAPOR_DENSITY / _hamon_vapor_density), not by
    # pyet, whose hamon(method=2) is a different formula. The default 'Hamon' uses
    # pyet's method=0, an exponential variant.
    "Hamon_vapor_density": "hamon",
    "hamon_vapor_density": "hamon",
    "Romanenko": "romanenko",
    "romanenko": "romanenko",
    "Linacre": "linacre",
    "linacre": "linacre",
    "Haude": "haude",
    "haude": "haude",
    "Turc": "turc",
    "turc": "turc",
    "Jensen-Haise": "jensen_haise",
    "jensen_haise": "jensen_haise",
    "McGuinness-Bordne": "mcguinness_bordne",
    "mcguinness_bordne": "mcguinness_bordne",
    "Hargreaves": "hargreaves",
    "hargreaves": "hargreaves",
    "FAO-24 radiation": "fao_24",
    "fao_24": "fao_24",
    "Abtew": "abtew",
    "abtew": "abtew",
    "Makkink": "makkink",
    "makkink": "makkink",
    "Oudin": "oudin",
    "oudin": "oudin",
}

# PET method names that select pyet's vapour-density Hamon variant (method=2).
_HAMON_VAPOR_DENSITY: frozenset[str] = frozenset(
    {"Hamon_vapor_density", "hamon_vapor_density"}
)

# Accepted method names for each forcing operation, validated eagerly at call time so
# a typo raises at the call site rather than later inside apply_operations().
_CORRECTION_METHODS: frozenset[str] = frozenset({"additive", "multiplicative"})
_STATION_SPATIALIZE_METHODS: frozenset[str] = frozenset(
    {
        "default",
        "constant",
        "additive_elevation_gradient",
        "multiplicative_elevation_gradient",
        "multiplicative_elevation_threshold_gradients",
    }
)
_GRIDDED_SPATIALIZE_METHODS: frozenset[str] = frozenset(
    {"default", "regrid_from_netcdf"}
)

if TYPE_CHECKING:
    from hydrobricks.catchment import Catchment
    from hydrobricks.hydro_units import HydroUnits


class Forcing:
    """Class for managing forcing (meteorological) data for hydrological models."""

    class Variable(StrEnum):
        """Enumeration of supported meteorological variables."""

        P = auto()  # Precipitation [mm]
        T = auto()  # Temperature [°C]
        T_MIN = auto()  # Minimum temperature [°C]
        T_MAX = auto()  # Maximum temperature [°C]
        T_DEW_POINT = auto()  # Dew point temperature [°C]
        PET = auto()  # Potential evapotranspiration [mm]
        RH = auto()  # Relative humidity [%]
        RH_MIN = auto()  # Minimum relative humidity [%]
        RH_MAX = auto()  # Maximum relative humidity [%]
        R_NET = auto()  # Net radiation [W m-2], mean over the time step
        R_SOLAR = auto()  # Solar radiation [W m-2], mean over the time step
        SD = auto()  # Sunshine duration [h]
        WIND = auto()  # Wind speed [m s-1]
        PRESSURE = auto()  # Atmospheric pressure [kPa]

    def __init__(
        self,
        spatial_entity: HydroUnits | Catchment,
        cache_dir: str | Path | None = None,
    ) -> None:
        """
        Initialize Forcing object for a spatial entity.

        Parameters
        ----------
        spatial_entity
            Either a HydroUnits or Catchment object defining the spatial structure.
        cache_dir
            Directory where expensive spatialization results (e.g. regridding
            from gridded data) are cached, keyed by a hash of the inputs and
            options, and automatically reloaded when the same setup is reused.
            Default: None (caching disabled).

        Raises
        ------
        TypeError
            If spatial_entity is not HydroUnits or Catchment.
        ValueError
            If the hydro_units object is empty.
        """
        # Import here to avoid circular imports
        from hydrobricks.catchment import Catchment
        from hydrobricks.hydro_units import HydroUnits

        if isinstance(spatial_entity, HydroUnits):
            hydro_units = spatial_entity
            catchment = None
        elif isinstance(spatial_entity, Catchment):
            hydro_units = spatial_entity.hydro_units
            catchment = spatial_entity
        else:
            raise ConfigurationError(
                f"The spatial_entity argument must be a HydroUnits or "
                f"Catchment object, not {type(spatial_entity)}.",
                item_name="spatial_entity",
                item_value=type(spatial_entity).__name__,
                reason="Invalid type",
            )

        # Check hydro units
        if len(hydro_units.hydro_units) == 0:
            raise ConfigurationError(
                "The hydro_units object contains no hydrological units.",
                reason="Empty hydro units",
            )

        super().__init__()
        self.data1D: TimeSeries1D = TimeSeries1D()
        self.data2D: TimeSeries2D = TimeSeries2D()
        self.catchment: Catchment | None = catchment
        self.hydro_units: pd.DataFrame = hydro_units.hydro_units
        self.cache_dir: Path | None = Path(cache_dir) if cache_dir is not None else None
        self._operations: list[dict[str, Any]] = []
        self._is_initialized: bool = False
        # The station series as loaded, for every variable a prior correction
        # touches: a correction is computed from the uncorrected data, so
        # applying the operations again (every calibration iteration, every
        # parameter set of an ensemble) replaces the correction instead of
        # compounding with the one already applied.
        self._uncorrected: dict[int, np.ndarray] = {}

    def is_initialized(self) -> bool:
        """
        Check if the forcing has been initialized.

        Returns
        -------
        bool
            True if the forcing has been initialized, False otherwise.
        """
        return self._is_initialized

    def get_variable_enum(self, variable: str) -> Variable:
        """
        Match a variable name string to the corresponding Variable enum value.

        Parameters
        ----------
        variable
            Variable name or alias (e.g., 'precipitation', 'precip', 'p', 'P').

        Returns
        -------
        Variable
            The corresponding Variable enum value.

        Raises
        ------
        ValueError
            If the variable name is not recognized.

        Examples
        --------
        >>> forcing = Forcing(hydro_units)
        >>> var = forcing.get_variable_enum('precip')
        >>> var == Forcing.Variable.P
        True
        """
        if variable in self.Variable.__members__:
            return self.Variable[variable]

        # Dictionary mapping variable aliases to Variable enum
        variable_aliases = {
            "precipitation": self.Variable.P,
            "precip": self.Variable.P,
            "p": self.Variable.P,
            "temperature": self.Variable.T,
            "temp": self.Variable.T,
            "t": self.Variable.T,
            "temperature_min": self.Variable.T_MIN,
            "min_temperature": self.Variable.T_MIN,
            "t_min": self.Variable.T_MIN,
            "tmin": self.Variable.T_MIN,
            "temperature_max": self.Variable.T_MAX,
            "max_temperature": self.Variable.T_MAX,
            "t_max": self.Variable.T_MAX,
            "tmax": self.Variable.T_MAX,
            "pet": self.Variable.PET,
            "relative_humidity": self.Variable.RH,
            "rh": self.Variable.RH,
            "relative_humidity_min": self.Variable.RH_MIN,
            "min_relative_humidity": self.Variable.RH_MIN,
            "rh_min": self.Variable.RH_MIN,
            "rhmin": self.Variable.RH_MIN,
            "relative_humidity_max": self.Variable.RH_MAX,
            "max_relative_humidity": self.Variable.RH_MAX,
            "rh_max": self.Variable.RH_MAX,
            "rhmax": self.Variable.RH_MAX,
            "net_radiation": self.Variable.R_NET,
            "r_net": self.Variable.R_NET,
            "r_n": self.Variable.R_NET,
            "rn": self.Variable.R_NET,
            "solar_radiation": self.Variable.R_SOLAR,
            "r_solar": self.Variable.R_SOLAR,
            "r_s": self.Variable.R_SOLAR,
            "rs": self.Variable.R_SOLAR,
            "sunshine_duration": self.Variable.SD,
            "sd": self.Variable.SD,
            "wind_speed": self.Variable.WIND,
            "wind": self.Variable.WIND,
            "pressure": self.Variable.PRESSURE,
        }

        if variable in variable_aliases:
            logger.debug(
                f"Resolved variable alias '{variable}' to {variable_aliases[variable]}"
            )
            return variable_aliases[variable]

        raise ForcingError(f"Variable {variable} is not recognized.", variable=variable)

    def _can_be_negative(self, variable: Variable) -> bool:
        """
        Check if a given variable can have negative values.

        Parameters
        ----------
        variable
            The Variable to check.

        Returns
        -------
        bool
            True if the variable can be negative, False otherwise.

        Raises
        ------
        ValueError
            If the variable is not recognized.
        """
        if variable in [
            self.Variable.P,
            self.Variable.PET,
            self.Variable.RH,
            self.Variable.RH_MIN,
            self.Variable.RH_MAX,
            self.Variable.R_SOLAR,
            self.Variable.SD,
            self.Variable.WIND,
            self.Variable.PRESSURE,
        ]:
            return False
        elif variable in [
            self.Variable.T,
            self.Variable.T_MIN,
            self.Variable.T_MAX,
            self.Variable.T_DEW_POINT,
            self.Variable.R_NET,  # negative at night and over snow in winter
        ]:
            return True
        else:
            raise ForcingError(
                f"Undefined if variable {variable} can be negative.", variable=variable
            )

    def load_station_data_from_csv(
        self,
        path: str | Path,
        column_time: str,
        time_format: str,
        content: dict[str, str] | None = None,
        start_date: str | pd.Timestamp | None = None,
        end_date: str | pd.Timestamp | None = None,
        units: dict[str, str] | None = None,
    ) -> None:
        """
        Read 1D time series data from CSV file for a single station.

        The values are converted to the units the model reads (see
        :ref:`forcing units <forcing-units>`). The unit of a column is the one at
        the end of its name, in parentheses or brackets ('temp(C)', 'P [mm/h]'), or
        the one given in ``units``; a column without either is used as it is.

        Parameters
        ----------
        path
            Path to the CSV file containing station data.
        column_time
            Column name containing the time values.
        time_format
            Format string for parsing time values (e.g., '%Y-%m-%d').
        content
            Dictionary mapping variable names/aliases to CSV column names.
            Example: {'precipitation': 'Precipitation (mm)', 'temperature': 'Temp (C)'}
            Default: None
        start_date, end_date
            Modelling period the data is restricted to; either bound can be given
            on its own. Default: None = the whole file is kept.
        units
            Units of the columns, by variable name or alias, overriding the units
            read from the column names. Example: {'temperature': 'K'}.
            Default: None = the units of the column names.

        Raises
        ------
        FileNotFoundError
            If the CSV file does not exist.
        KeyError
            If required columns are not found in the CSV file.

        Examples
        --------
        >>> forcing.load_station_data_from_csv(
        ...     'weather.csv',
        ...     'Date',
        ...     '%Y-%m-%d',
        ...     {'precipitation': 'P (mm)', 'temperature': 'T (C)'}
        ... )
        """
        # Change the variable names (key) to the enum corresponding values
        for key in list(content.keys()):
            enum_val = self.get_variable_enum(key)
            content[enum_val] = content.pop(key)
        declared_units = {
            self.get_variable_enum(key): unit for key, unit in (units or {}).items()
        }
        for variable in declared_units:
            if variable not in content:
                raise ForcingError(
                    f"A unit is given for '{variable}', which is not in 'content'.",
                    variable=str(variable),
                )

        self.data1D.load_from_csv(
            path,
            column_time,
            time_format,
            content,
            start_date=start_date,
            end_date=end_date,
        )
        self._uncorrected = {}

        # To the model units, then checked: the spatialization clips the negative
        # values to zero, which would hide missing-value codes (-9999).
        step_days = _step_in_days(self.data1D.time)
        for variable, column in content.items():
            idx = self.data1D.data_name.index(variable)
            source = f"column '{column}' of {Path(path).name}"
            if variable in declared_units:
                conversion = resolve_unit(
                    declared_units[variable], variable, source, declared=True
                )
            else:
                conversion = resolve_unit(
                    unit_from_column_name(column), variable, source
                )
            if not conversion.is_identity:
                logger.info(
                    f"Converting {source} "
                    f"{conversion.describe(step_days * 86400.0)}."
                )
                self.data1D.data[idx] = conversion.apply(
                    np.asarray(self.data1D.data[idx], dtype=float),
                    step_days * 86400.0,
                )
            check_plausible(
                variable,
                self.data1D.data[idx],
                step_days,
                f"column '{column}' of {Path(path).name}",
            )

    def load_spatialized_data_from_csv(
        self,
        path: str | Path,
        variable: str,
        column_time: str | None = None,
        time_format: str = "%Y-%m-%d",
        column_day_of_year: str | None = None,
        columns_are: str = "id",
        start_date: str | None = None,
        end_date: str | None = None,
        unit: str | None = None,
    ) -> None:
        """
        Load forcing that is already spatialized, one column per unit or per group.

        Use this when the data do not come from a station to be interpolated but are
        already resolved in space: a distributed product, or a series computed per
        elevation band. No gradient or correction is applied, the values are taken as
        they are, so this replaces the
        ``load_station_data_from_csv`` / ``spatialize_from_station_data`` pair rather
        than feeding it.

        The file holds one time column and one data column per hydro unit
        (``columns_are='id'``) or per group of units (``columns_are`` naming a
        hydro-unit property, e.g. an elevation-band or meteorological-zone number).
        Grouped columns are shared: every unit whose property matches a header reads
        that column.

        Parameters
        ----------
        path
            Path to the CSV file.
        variable
            Name of the variable the file holds (e.g. ``'precipitation'``); see
            :meth:`get_variable_enum` for the accepted aliases.
        column_time
            Name of the column holding the dates. Mutually exclusive with
            ``column_day_of_year``.
        time_format
            Format of the dates, when ``column_time`` is used.
        column_day_of_year
            Name of the column holding the day of the year (1-366), for a climatology
            that repeats every year. The values are expanded onto the dates already
            loaded, so load a dated variable first.
        columns_are
            What the column headers mean: ``'id'`` for hydro unit ids, or the name of
            a hydro-unit property whose value selects the column.
        start_date
            Keep only the records from this date on (dated series only).
        end_date
            Keep only the records up to this date (dated series only).
        unit
            Unit of the values (e.g. 'K', 'mm/h', 'MJ m-2 d-1'), converted to the
            unit the model reads (see :ref:`forcing units <forcing-units>`).
            Default: None = the values are in the model unit already.

        Raises
        ------
        ForcingError
            If the time specification is ambiguous, if a hydro unit has no matching
            column, or if a climatology is loaded before any dated variable.

        Examples
        --------
        >>> # One column per hydro unit
        >>> forcing.load_spatialized_data_from_csv(
        ...     'precipitation.csv', variable='precipitation',
        ...     column_time='date', time_format='%Y-%m-%d',
        ... )
        >>> # One column per elevation band, units assigned by their 'mez' property
        >>> forcing.load_spatialized_data_from_csv(
        ...     'temperature.csv', variable='temperature',
        ...     column_time='date', time_format='%Y-%m-%d', columns_are='mez',
        ... )
        """
        if (column_time is None) == (column_day_of_year is None):
            raise ForcingError(
                "Provide either column_time (a dated series) or column_day_of_year "
                "(a climatology repeating every year), not both and not neither.",
                variable=variable,
            )

        var = self.get_variable_enum(variable)
        time_column = column_time if column_time is not None else column_day_of_year
        content = pd.read_csv(path)
        if time_column not in content.columns:
            raise ForcingError(
                f'The column "{time_column}" was not found in {Path(path).name}.',
                variable=variable,
            )

        if column_time is not None and (start_date is not None or end_date is not None):
            dates = pd.to_datetime(content[time_column], format=time_format)
            keep = pd.Series(True, index=content.index)
            if start_date is not None:
                keep &= dates >= pd.Timestamp(start_date)
            if end_date is not None:
                keep &= dates <= pd.Timestamp(end_date)
            content = content[keep.to_numpy()].reset_index(drop=True)

        values = content.drop(columns=[time_column])
        columns = {str(name).strip(): i for i, name in enumerate(values.columns)}
        data = values.to_numpy(dtype=float)

        # Map every hydro unit to the column it reads.
        keys = self._spatialized_column_keys(columns_are, variable)
        try:
            indices = np.array([columns[key] for key in keys])
        except KeyError as exc:
            raise ForcingError(
                f"No column {exc} in {Path(path).name} for the hydro units. The "
                f"columns available are: {', '.join(sorted(columns))}.",
                variable=variable,
            ) from exc

        if column_day_of_year is not None:
            if self.data2D.time is None or len(self.data2D.time) == 0:
                raise ForcingError(
                    "A climatology is expanded onto the dates of the other forcing, "
                    "so load a dated variable before this one.",
                    variable=variable,
                )
            days = pd.DatetimeIndex(self.data2D.time).day_of_year.to_numpy()
            unit_values = data[days - 1, :][:, indices]
        else:
            time = pd.to_datetime(content[time_column], format=time_format)
            unit_values = data[:, indices]
            if self.data2D.time is None or len(self.data2D.time) == 0:
                self.data2D.time = pd.DatetimeIndex(time)

        step_days = self._forcing_step_in_days()
        if unit is not None:
            conversion = resolve_unit(unit, var, Path(path).name, declared=True)
            if not conversion.is_identity:
                logger.info(
                    f"Converting {Path(path).name} "
                    f"{conversion.describe(step_days * 86400.0)}."
                )
                unit_values = conversion.apply(unit_values, step_days * 86400.0)
        check_plausible(var, unit_values, step_days, Path(path).name)

        if var in self.data2D.data_name:
            self.data2D.data[self.data2D.data_name.index(var)] = unit_values
        else:
            self.data2D.data_name.append(var)
            self.data2D.data.append(unit_values)

    def _spatialized_column_keys(self, columns_are: str, variable: str) -> list[str]:
        """
        The column header each hydro unit reads, in hydro-unit order.

        Parameters
        ----------
        columns_are
            ``'id'`` for hydro unit ids, or the name of a hydro-unit property.
        variable
            Variable being loaded, for the error message.

        Returns
        -------
        One header per hydro unit.
        """
        if columns_are not in self.hydro_units.columns:
            raise ForcingError(
                f'The hydro units carry no "{columns_are}" column to match the file '
                f"columns against.",
                variable=variable,
            )

        keys = self.hydro_units[columns_are].to_numpy().flatten()

        # Headers are text; an integer-valued property must not become "28.0".
        return [str(int(key)) if float(key).is_integer() else str(key) for key in keys]

    def correct_station_data(
        self,
        variable: str,
        method: str = "multiplicative",
        correction_factor: float | str | None = None,
    ) -> None:
        """
        Define a prior correction operation to apply to station forcing data.

        The operation is stored and applied later (deferred execution). The
        ``variable`` and ``method`` are validated immediately so mistakes are reported
        at the call site.

        Parameters
        ----------
        variable
            Name or alias of the variable to correct (e.g. 'precipitation', 'p').
        method
            Correction method: 'multiplicative' (default) or 'additive'.
        correction_factor
            Value of the correction factor (to add or multiply). A ``'param:<name>'``
            string can be given to have the value taken from the parameter set at
            calibration time.

        Raises
        ------
        ForcingError
            If the variable/method is not recognized or ``correction_factor`` is
            missing.

        Examples
        --------
        >>> forcing.correct_station_data(
        ...     variable='temperature',
        ...     method='additive',
        ...     correction_factor=0.5  # Add 0.5 degrees
        ... )
        """
        self.get_variable_enum(variable)  # eager validation of the variable name
        if method not in _CORRECTION_METHODS:
            raise ForcingError(
                f"Unknown correction method: '{method}'. Expected one of "
                f"{sorted(_CORRECTION_METHODS)}.",
                variable=variable,
                method=method,
            )
        if correction_factor is None:
            raise ForcingError(
                "A 'correction_factor' must be provided for correct_station_data().",
                variable=variable,
                method=method,
            )

        self._operations.append(
            {
                "type": "prior_correction",
                "variable": variable,
                "method": method,
                "correction_factor": correction_factor,
            }
        )

    def spatialize_from_station_data(
        self,
        variable: str,
        method: str = "default",
        ref_elevation: float | str | None = None,
        gradient: float | list | str | None = None,
        gradient_1: float | list | str | None = None,
        gradient_2: float | list | str | None = None,
        elevation_threshold: float | str | None = None,
    ) -> None:
        """
        Define a spatialization operation from station data to all hydro units.

        The operation is stored and applied later (deferred execution). The
        ``variable`` and ``method`` are validated immediately. Any of the numeric
        options may be given as a ``'param:<name>'`` string to be resolved from the
        parameter set at calibration time.

        Parameters
        ----------
        variable
            Name or alias of the variable to spatialize (e.g. 'temperature', 't').
        method
            Name of the method to use:

            * 'default': pick a sensible method for the variable (additive gradient for
              temperature, multiplicative for precipitation, constant for PET).
            * 'constant': the same value is used for every hydro unit.
            * 'additive_elevation_gradient': additive elevation gradient, constant or
              one value per month. Uses 'ref_elevation' and 'gradient'.
            * 'multiplicative_elevation_gradient': multiplicative elevation gradient,
              constant or one value per month. Uses 'ref_elevation' and 'gradient'.
            * 'multiplicative_elevation_threshold_gradients': as above but with a
              gradient below and above an elevation threshold. Uses 'ref_elevation',
              'gradient', 'gradient_2' and 'elevation_threshold'.
        ref_elevation
            Reference (station) elevation. Required for the gradient methods.
        gradient
            Gradient of the variable per 100 m (e.g. °C/100 m). Either a single value
            or a list of 12 monthly values.
        gradient_1
            Alias of ``gradient`` (used if ``gradient`` is not provided).
        gradient_2
            Gradient per 100 m for the units above ``elevation_threshold`` (threshold
            method only).
        elevation_threshold
            Threshold elevation to switch from ``gradient`` to ``gradient_2``.

        Raises
        ------
        ForcingError
            If the variable or method is not recognized.
        """
        self.get_variable_enum(variable)  # eager validation of the variable name
        if method not in _STATION_SPATIALIZE_METHODS:
            raise ForcingError(
                f"Unknown spatialization method: '{method}'. Expected one of "
                f"{sorted(_STATION_SPATIALIZE_METHODS)}.",
                variable=variable,
                method=method,
            )

        operation: dict[str, Any] = {
            "type": "spatialize_from_station",
            "variable": variable,
            "method": method,
        }
        # Only store options that were explicitly provided, so the executor keeps
        # applying its per-method defaults for the rest.
        for key, value in (
            ("ref_elevation", ref_elevation),
            ("gradient", gradient),
            ("gradient_1", gradient_1),
            ("gradient_2", gradient_2),
            ("elevation_threshold", elevation_threshold),
        ):
            if value is not None:
                operation[key] = value

        self._operations.append(operation)

    def spatialize_from_gridded_data(
        self,
        variable: str,
        method: str = "default",
        path: str | Path | None = None,
        file_pattern: str | None = None,
        data_crs: int | None = None,
        var_name: str | None = None,
        dim_time: str | None = None,
        dim_x: str | None = None,
        dim_y: str | None = None,
        raster_hydro_units: str | Path | None = None,
        apply_data_gradient: bool | None = None,
        gradient_type: str | None = None,
        start_date: str | pd.Timestamp | None = None,
        end_date: str | pd.Timestamp | None = None,
        unit: str | None = None,
    ) -> None:
        """
        Define a spatialization operation from gridded data to all hydro units.

        The operation is stored and applied later (deferred execution). The
        ``variable`` and ``method`` are validated immediately.

        Parameters
        ----------
        variable
            Name or alias of the variable to spatialize.
        method
            Name of the method to use. Currently only 'regrid_from_netcdf' (the
            'default').
        path
            Path to the file containing the data or to a folder containing multiple
            files.
        file_pattern
            Pattern of the files to read. If None, the path is considered a single file.
        data_crs
            CRS (as EPSG id) of the data file. If None, the CRS is read from the file.
        var_name
            Name of the variable to read in the netCDF file.
        dim_time
            Name of the time dimension (default 'time').
        dim_x
            Name of the x dimension (default 'x').
        dim_y
            Name of the y dimension (default 'y').
        raster_hydro_units
            Path to a raster containing the hydro unit ids used for the spatialization.
        apply_data_gradient
            If True, elevation-based gradients are retrieved from the data and applied
            to the hydro units (e.g. for temperature and precipitation). If None, the
            default depends on the variable (True for temperature and precipitation,
            False otherwise). Requires the Forcing to be built from a Catchment with a
            single DEM.
        gradient_type
            'additive' or 'multiplicative'. If None, a per-variable default is used.
        start_date, end_date
            Modelling period the data is restricted to: the steps outside it are
            dropped before the regridding, so they are neither computed nor kept in
            memory. The data must cover the period. Default: None = no trimming.
        unit
            Unit of the data in the file, overriding its 'units' attribute (for a
            file that declares none, or a wrong one), e.g. 'K', 'kg m-2 s-1', 'm',
            'mm/d', '1' (a relative humidity as a fraction), 'km/h' or 'hPa'.
            Default: None = the 'units' attribute of the file. Either way the data
            are converted to the unit the model reads (°C, mm per time step, %,
            m s-1, kPa, h); data without a declared unit are used as they are.

        Raises
        ------
        ForcingError
            If the variable or method is not recognized.

        Notes
        -----
        The regridded values are checked for plausibility in the model unit (e.g.
        temperatures averaging above 150 are taken for Kelvin, and missing-value
        codes such as -9999 are refused); an implausible variable raises a
        ForcingError when the operations are applied. The radiation variables are
        neither converted nor checked.
        """
        self.get_variable_enum(variable)  # eager validation of the variable name
        if method not in _GRIDDED_SPATIALIZE_METHODS:
            raise ForcingError(
                f"Unknown spatialization method: '{method}'. Expected one of "
                f"{sorted(_GRIDDED_SPATIALIZE_METHODS)}.",
                variable=variable,
                method=method,
            )

        operation: dict[str, Any] = {
            "type": "spatialize_from_grid",
            "variable": variable,
            "method": method,
        }
        # Only store options that were explicitly provided, so the executor keeps
        # applying its per-variable defaults for the rest (e.g. apply_data_gradient).
        for key, value in (
            ("path", path),
            ("file_pattern", file_pattern),
            ("data_crs", data_crs),
            ("var_name", var_name),
            ("dim_time", dim_time),
            ("dim_x", dim_x),
            ("dim_y", dim_y),
            ("raster_hydro_units", raster_hydro_units),
            ("apply_data_gradient", apply_data_gradient),
            ("gradient_type", gradient_type),
            ("start_date", start_date),
            ("end_date", end_date),
            ("unit", unit),
        ):
            if value is not None:
                operation[key] = value

        self._operations.append(operation)

    def compute_pet(
        self,
        method: str,
        use: list[str],
        lat: float | None = None,
        **kwargs: Any,
    ) -> None:
        """
        Define a PET computation operation using the pyet library. The PET is computed
        for all hydro units.

        The operation is stored and applied later (deferred execution). The ``method``
        is validated immediately.

        Parameters
        ----------
        method
            Name of the method to use. Possible values are those provided in the table
            from the pyet documentation: https://pypi.org/project/pyet/. The method
            name or the pyet function name can be used. In addition to pyet's default
            'Hamon' (an exponential variant), 'Hamon_vapor_density' selects the
            vapour-density Hamon (Schulla & Jasper 2000; used by PREVAH), computed with
            temperature and latitude only.
        use
            List of the meteorological variables to use to compute the PET. Only the
            variables listed here will be used. The variables must be named according
            to the pyet naming convention (see the pyet API documentation:
            https://pyet.readthedocs.io/en/latest/api/index.html) and must be available
            (loaded in the forcing) and spatialized.
            Example: use=['t', 'tmin', 'tmax', 'lat', 'elevation']
        lat
            Latitude of the catchment (degrees). If not provided, the latitude computed
            for each hydro unit is used.
        **kwargs
            Additional function-specific options passed through to the pyet function
            (see the pyet documentation). ``daylight_offset`` is handled by
            hydrobricks instead: hours added to the astronomical day length of the
            vapour-density Hamon, PREVAH and WaSiM adding 0.277 h of twilight to it
            (2 to 3 % on the PET).

        Notes
        -----
        The pyet methods are daily formulations, and the model reads the PET as the
        amount demanded during one time step. The computed daily demand is therefore
        shared between the steps of its day when the forcing is sub-daily; on a daily
        forcing nothing is scaled.

        Raises
        ------
        DependencyError
            If pyet is not installed.
        ForcingError
            If the PET method is not recognized.
        """
        if not HAS_PYET:
            raise DependencyError(
                "PyEt is required for PET computation.",
                package_name="pyet",
                operation="Forcing.compute_pet",
                install_command="pip install pyet",
            )

        if method not in _PET_METHOD_MAP:
            raise ForcingError(
                f"Unknown PET method: '{method}'. Expected one of "
                f"{sorted(set(_PET_METHOD_MAP))}.",
                variable="PET",
                method=method,
            )

        operation: dict[str, Any] = {
            "type": "compute_pet",
            "method": method,
            "use": use,
        }
        if lat is not None:
            operation["lat"] = lat
        operation.update(kwargs)

        self._operations.append(operation)

    def apply_operations(
        self, parameters: ParameterSet | None = None, apply_to_all: bool = True
    ) -> None:
        """
        Apply the pre-defined operations.

        Executes all spatialization, correction, and PET computation operations
        that were previously defined. Operations are applied in a fixed order:
        1. Prior corrections
        2. Station data spatialization
        3. Gridded data spatialization
        4. PET computation

        Parameters
        ----------
        parameters
            The parameter object instance. Required if operations reference parameters
            using the 'param:' prefix.
        apply_to_all
            If True, the operations will be applied to all variables. If False, the
            operations will only be applied to the variables related to parameters
            defined in the parameters.allow_changing list. This is useful to avoid
            re-applying, during the calibration phase, operations that have already
            been applied previously. Default: True

        Raises
        ------
        ValueError
            If operations reference parameters but no parameter object is provided.
        """
        logger.debug(
            f"Applying forcing operations: apply_to_all={apply_to_all}, "
            f"parameters={'provided' if parameters else 'None'}"
        )

        # The corrections come first: they change the station series every
        # later operation of that variable derives from. Which variables they
        # changed is carried along, because with apply_to_all=False the
        # spatialization of a corrected variable must be replayed too - its own
        # options hold no parameter, but the data it reads just changed.
        logger.debug("  Applying prior_correction operations")
        changed = self._apply_prior_corrections(parameters, apply_to_all)

        for operation_type in (
            "spatialize_from_station",
            "spatialize_from_grid",
            "compute_pet",
        ):
            logger.debug(f"  Applying {operation_type} operations")
            self._apply_operations_of_type(
                operation_type, parameters, apply_to_all, changed
            )

        logger.debug("All forcing operations completed successfully")
        self._is_initialized = True

    def save_as(self, path: str | Path, max_compression: bool = False) -> None:
        """
        Create a netCDF file with the forcing data.

        Saves the 2D spatialized forcing data to a netCDF4 file with the structure
        suitable for later loading with load_from().

        Parameters
        ----------
        path
            Path of the file to create.
        max_compression
            Option to allow maximum compression for data in file. When True, uses
            compression with least_significant_digit=3 for better storage efficiency.
            Default: False

        Raises
        ------
        ImportError
            If netcdf4 is not installed.

        Notes
        -----
        If apply_operations() has not been called, it will be called automatically
        before saving to ensure data is properly spatialized.
        """
        if not HAS_NETCDF:
            raise ImportError("netcdf4 is required to do this.")

        if not self.is_initialized():
            logger.info("Applying operations before saving...")
            self.apply_operations()
            self._is_initialized = True

        time = self.data2D.get_dates_as_mjd()

        # Create netCDF file using context manager for proper resource handling
        logger.debug(f"Creating netCDF file: {path}")
        with Dataset(path, "w", "NETCDF4") as nc:
            # Dimensions
            nc.createDimension("hydro_units", len(self.hydro_units))
            nc.createDimension("time", len(time))

            # Variables
            var_id = nc.createVariable("id", "int", ("hydro_units",))
            var_id[:] = self.hydro_units["id"]

            var_time = nc.createVariable("time", "float32", ("time",))
            var_time[:] = time
            var_time.units = "days since 1858-11-17 00:00:00"
            var_time.comment = "Modified Julian Day Number"

            for idx, variable in enumerate(self.data2D.data_name):
                if max_compression:
                    var_data = nc.createVariable(
                        variable,
                        "float32",
                        ("time", "hydro_units"),
                        zlib=True,
                        least_significant_digit=3,
                    )
                else:
                    var_data = nc.createVariable(
                        variable, "float32", ("time", "hydro_units"), zlib=True
                    )
                var_data[:, :] = self.data2D.data[idx]

        logger.debug("NetCDF file created successfully")

    def load_from(self, path: str | Path) -> None:
        """
        Load data from a netCDF file created using save_as().

        Reads a previously saved netCDF file containing spatialized forcing data
        and loads it into the Forcing object's data2D structure.

        Parameters
        ----------
        path
            Path of the file to read.

        Raises
        ------
        ImportError
            If netcdf4 is not installed.
        ValueError
            If the hydro units in the file don't match the Forcing object's hydro units.

        Notes
        -----
        The loaded data will have the same structure as if it was created through
        spatialization operations. The Forcing object will be marked as initialized
        after successful loading.
        """
        if not HAS_NETCDF:
            raise ImportError("netcdf4 is required to do this.")

        # Open and read netCDF file using context manager for proper resource handling
        logger.debug(f"Loading forcing data from netCDF file: {path}")
        with Dataset(path, "r", "NETCDF4") as nc:
            # Check that hydro units are the same
            hydro_units_nc = nc.variables["id"][:]
            hydro_units_def = self.hydro_units["id"].to_numpy()
            if not np.array_equal(hydro_units_nc, hydro_units_def):
                raise DataError(
                    "The hydrological units in the netCDF file are not "
                    "the same as those in the forcing object. The netCDF file "
                    "contains hydrological units with ids: "
                    f"{hydro_units_nc}. The model contains hydrological "
                    f"units with ids: {hydro_units_def}.",
                    data_type="netCDF hydro units",
                    reason="ID mismatch",
                )

            # Load time
            ts = num2date(nc.variables["time"][:], units=nc.variables["time"].units)
            self.data2D.time = [pd.Timestamp(dt.year, dt.month, dt.day) for dt in ts]
            self.data2D.time = pd.Series(self.data2D.time)

            # Load variable names
            self.data2D.data_name = [
                self.get_variable_enum(var)
                for var in nc.variables
                if var not in ["id", "time"]
            ]

            # Load data
            self.data2D.data = []
            for variable in self.data2D.data_name:
                self.data2D.data.append(nc.variables[variable][:])

        logger.debug(
            f"Successfully loaded forcing data with "
            f"{len(self.data2D.data_name)} variables"
        )

    def get_total_precipitation(self) -> float:
        """
        Calculate the catchment-average total precipitation.

        Computes the weighted average precipitation across all hydro units based on
        their areas.

        Returns
        -------
        float
            Total precipitation in mm (or original units if data is in different units).
        """
        idx = self.data2D.data_name.index(self.Variable.P)
        data = self.data2D.data[idx].sum(axis=0)
        areas = self.hydro_units["area"]
        tot_precip = data * areas.values / areas.sum()
        return tot_precip.sum()

    def _apply_operations_of_type(
        self,
        operation_type: str,
        parameters: ParameterSet | None = None,
        apply_to_all: bool = True,
        changed: set | None = None,
    ) -> None:
        """
        Apply operations of a specific type in sequence.

        Iterates through operations of the given type and applies them with the
        appropriate parameters. Substitutes parameter references (param: prefix)
        with actual parameter values.

        Parameters
        ----------
        operation_type
            Type of operations to apply:
            - 'prior_correction': Applies additive/multiplicative corr. to station data
            - 'spatialize_from_station': Converts point obs. to distributed values
            - 'spatialize_from_grid': Resamples gridded data to hydro units
            - 'compute_pet': Calculates potential evapotranspiration
        parameters
            Parameter object for substituting parameter references. Required if
            operations use 'param:' prefix.
        apply_to_all
            If False, only apply operations for variables in allow_changing list.
        changed
            The variables a prior correction just changed: their operations are
            applied whether or not their own options hold a parameter, since the
            data they read is no longer the one they were last applied to.

        Raises
        ------
        ValueError
            If operation references parameters but no parameter object provided.
        """
        # Dictionary mapping operation types to their handler methods
        operation_handlers = {
            "spatialize_from_station": self._apply_spatialization_from_station_data,
            "spatialize_from_grid": self._apply_spatialization_from_gridded_data,
            "compute_pet": self._apply_pet_computation,
        }
        changed = changed or set()

        for operation_ref in self._operations:
            operation = operation_ref.copy()

            if operation["type"] != operation_type:
                continue

            # Remove the type key
            operation.pop("type")

            # An operation reading data that a correction just changed, even
            # though none of its own options is a calibrated parameter.
            apply_operation = self._reads_changed_data(
                operation_type, operation, changed
            )

            # Extract the operation options
            for key in operation:
                value = operation[key]
                if isinstance(value, str) and value.startswith("param:"):
                    if parameters is None:
                        raise ConfigurationError(
                            "A parameters object must be provided "
                            "to apply the operations as it is "
                            f'required by the "{value}" option.',
                            item_name="forcing",
                            reason="Missing required parameter",
                        )
                    parameter_name = value.replace("param:", "")
                    operation[key] = parameters.get(parameter_name)
                    if not apply_to_all:  # Restrict to parameters that changed
                        if parameter_name in parameters.allow_changing:
                            apply_operation = True

            # Apply the operation (or not)
            if apply_to_all or apply_operation:
                if operation_type not in operation_handlers:
                    raise ConfigurationError(
                        f"Unknown operation type: {operation_type}",
                        item_name="operation_type",
                        item_value=operation_type,
                        reason="Unknown operation",
                    )
                logger.debug(f"Applying {operation_type} operation")
                operation_handlers[operation_type](**operation)

    def _reads_changed_data(
        self, operation_type: str, operation: dict, changed: set
    ) -> bool:
        """Whether an operation reads a variable a prior correction changed."""
        if not changed:
            return False
        if operation_type == "compute_pet":
            used = operation.get("use") or []
            if isinstance(used, str):
                used = [used]
            return any(self.get_variable_enum(name) in changed for name in used)
        variable = operation.get("variable")
        return variable is not None and self.get_variable_enum(variable) in changed

    def _apply_prior_corrections(
        self,
        parameters: ParameterSet | None = None,
        apply_to_all: bool = True,
    ) -> set:
        """
        Apply the prior corrections of every variable, as a chain.

        A correction multiplies (or shifts) the station series, so applying it a
        second time on top of the first would compound the two - which is what
        happens whenever the operations are replayed with a new value of a
        ``param:`` correction factor (every calibration iteration, every
        parameter set of an ensemble). The uncorrected series is therefore kept
        aside the first time, and a variable whose correction must be (re)applied
        is restored from it before its whole chain of corrections is replayed in
        declaration order - with the current parameter values.

        Parameters
        ----------
        parameters
            Parameter object for substituting ``param:`` references.
        apply_to_all
            If False, only the variables whose correction factor is a parameter
            being calibrated (``parameters.allow_changing``) are replayed; the
            others keep the correction they already carry.

        Returns
        -------
        set
            The variables whose station series this call changed, so that the
            operations deriving from them can be replayed as well.
        """
        corrected: set = set()
        by_variable: dict[Any, list[dict]] = {}
        for operation_ref in self._operations:
            if operation_ref["type"] != "prior_correction":
                continue
            variable = self.get_variable_enum(operation_ref["variable"])
            by_variable.setdefault(variable, []).append(operation_ref)

        for variable, operations in by_variable.items():
            resolved = []
            parameterized = False
            for operation_ref in operations:
                operation = operation_ref.copy()
                operation.pop("type")
                for key, value in operation.items():
                    if not (isinstance(value, str) and value.startswith("param:")):
                        continue
                    if parameters is None:
                        raise ConfigurationError(
                            "A parameters object must be provided "
                            "to apply the operations as it is "
                            f'required by the "{value}" option.',
                            item_name="forcing",
                            reason="Missing required parameter",
                        )
                    parameter_name = value.replace("param:", "")
                    operation[key] = parameters.get(parameter_name)
                    if parameter_name in (parameters.allow_changing or []):
                        parameterized = True
                resolved.append(operation)

            if not (apply_to_all or parameterized):
                continue

            index = self.data1D.data_name.index(variable)
            if index not in self._uncorrected:
                self._uncorrected[index] = np.array(self.data1D.data[index], copy=True)
            else:
                self.data1D.data[index] = np.array(self._uncorrected[index], copy=True)
            for operation in resolved:
                logger.debug("Applying prior_correction operation")
                self._apply_prior_correction(**operation)
            corrected.add(variable)

        return corrected

    def _apply_prior_correction(
        self, variable: str, method: str = "multiplicative", **kwargs: Any
    ) -> None:
        """
        Apply a prior correction to 1D station data.

        Modifies the loaded station data by applying an additive or multiplicative
        correction factor to a specific variable.

        Parameters
        ----------
        variable
            Name or alias of the variable to correct.
        method
            Correction method: 'multiplicative' (default) or 'additive'.
        **kwargs
            Must contain 'correction_factor' key with the factor value.

        Raises
        ------
        ValueError
            If correction_factor not provided or unknown method used.
        """
        variable = self.get_variable_enum(variable)
        idx = self.data1D.data_name.index(variable)

        # Extract kwargs (None if not provided)
        correction_factor = kwargs.get("correction_factor", None)
        if correction_factor is None:
            raise ForcingError(
                "Correction factor not provided.", variable=str(variable), method=method
            )

        if method == "multiplicative":
            correction_factor = kwargs["correction_factor"]
            # Do not use in-place mutation (*=) to avoid issues with read-only arrays
            self.data1D.data[idx] = self.data1D.data[idx] * correction_factor
        elif method == "additive":
            correction_factor = kwargs["correction_factor"]
            # Do not use in-place mutation (+=) to avoid issues with read-only arrays
            self.data1D.data[idx] = self.data1D.data[idx] + correction_factor
        else:
            raise ForcingError(
                f"Unknown correction method: {method}",
                variable=str(variable),
                method=method,
            )

    def _apply_spatialization_from_station_data(
        self, variable: str, method: str = "default", **kwargs: Any
    ) -> None:
        """
        Spatialize 1D station data to 2D hydro units using elevation gradients.

        Converts point observations from a station to distributed values across
        hydro units using elevation-dependent methods (additive or multiplicative
        gradients).

        Parameters
        ----------
        variable
            Name or alias of the variable to spatialize.
        method
            Spatialization method: 'constant', 'additive_elevation_gradient',
            'multiplicative_elevation_gradient', or
            'multiplicative_elevation_threshold_gradients'.
        **kwargs
            Required/optional parameters depend on the method:
            - ref_elevation: Reference station elevation (required for gradient methods)
            - gradient: Elevation gradient value(s)
            - gradient_2: Second gradient for threshold method

        Raises
        ------
        ValueError
            If required parameters are missing or invalid method specified.
        """
        # Checking that the correction_factor option is not used here anymore
        if "correction_factor" in kwargs:
            raise ConfigurationError(
                "The correction_factor option is to be used only "
                "in the correct_station_data() method.",
                item_name="correction_factor",
                reason="Wrong method for this option",
            )

        variable = self.get_variable_enum(variable)
        unit_values = np.zeros((len(self.data1D.time), len(self.hydro_units)))
        hydro_units = self.hydro_units.reset_index()
        idx_1d = self.data1D.data_name.index(variable)
        data_raw = self.data1D.data[idx_1d].copy()

        # Specify default methods
        if method == "default":
            if variable == self.Variable.T:
                method = "additive_elevation_gradient"
            elif variable == self.Variable.P:
                method = "multiplicative_elevation_gradient"
            elif variable == self.Variable.PET:
                method = "constant"
            else:
                raise ForcingError(
                    f"Unknown default method for variable: {variable}",
                    variable=str(variable),
                    method="spatialization",
                )

        # Extract kwargs (None if not provided)
        ref_elevation = kwargs.get("ref_elevation", None)
        gradient = kwargs.get("gradient", None)

        # Check inputs
        if gradient is None:
            gradient = kwargs.get("gradient_1", None)

        if isinstance(gradient, list):
            if len(gradient) not in [1, 12]:
                raise ConfigurationError(
                    f"The gradient should have a length of 1 or 12. "
                    f"Here: {len(gradient)}",
                    item_name="gradient",
                    item_value=len(gradient),
                    reason="Invalid length",
                )

        # Apply the method to all the units at once: one column per hydro unit. The
        # expressions keep the order of the operations of a per-unit computation, so
        # the values are the same as unit by unit.
        elevations = hydro_units["elevation"].to_numpy(dtype=float)

        if method == "constant":
            unit_values[:] = data_raw[:, None]

        elif method in (
            "additive_elevation_gradient",
            "multiplicative_elevation_gradient",
        ):
            if ref_elevation is None:
                raise ConfigurationError(
                    "Reference elevation not provided.",
                    item_name="ref_elevation",
                    reason="Missing required parameter",
                )
            step_gradient = self._gradient_per_time_step(gradient)
            shift = step_gradient * (elevations - ref_elevation) / 100
            if method == "additive_elevation_gradient":
                unit_values[:] = data_raw[:, None] + shift
            else:
                unit_values[:] = data_raw[:, None] * (1 + shift)

        elif method == "multiplicative_elevation_threshold_gradients":
            gradient_2 = kwargs.get("gradient_2", None)
            elevation_threshold = kwargs.get("elevation_threshold", None)
            below = elevations < elevation_threshold
            values_below = data_raw[:, None] * (
                1 + gradient * (elevations - ref_elevation) / 100
            )
            if ref_elevation > elevation_threshold:
                values_above = data_raw[:, None] * (
                    1 + gradient_2 * (elevations - ref_elevation) / 100
                )
            else:
                precip_below = data_raw * (
                    1 + gradient * (elevation_threshold - ref_elevation) / 100
                )
                values_above = precip_below[:, None] * (
                    1 + gradient_2 * (elevations - elevation_threshold) / 100
                )
            unit_values[:] = np.where(below, values_below, values_above)

        else:
            raise ForcingError(
                f"Unknown method: {method}", variable=str(variable), method=method
            )

        # Check outputs
        if not self._can_be_negative(variable):
            unit_values[unit_values < 0] = 0

        # Store outputs
        if variable in self.data2D.data_name:
            idx_2d = self.data2D.data_name.index(variable)
            self.data2D.data[idx_2d] = unit_values
        else:
            self.data2D.data.append(unit_values)
            self.data2D.data_name.append(variable)
            self.data2D.time = self.data1D.time

    def _gradient_per_time_step(
        self, gradient: float | list[float] | None
    ) -> float | np.ndarray:
        """
        The elevation gradient of each time step of the station data.

        Parameters
        ----------
        gradient
            A single gradient (a float or a list of one), or 12 monthly gradients
            (January first).

        Returns
        -------
        float | np.ndarray
            The single gradient, or an array of shape (n_time_steps, 1) holding the
            gradient of the month of each time step (broadcast over the units).

        Raises
        ------
        ConfigurationError
            If the gradient has another format.
        """
        if isinstance(gradient, float):
            return gradient
        if isinstance(gradient, list) and len(gradient) == 1:
            return gradient[0]
        if isinstance(gradient, list) and len(gradient) == 12:
            months = self.data1D.time.dt.month.to_numpy()
            return np.asarray(gradient, dtype=float)[months - 1][:, None]
        raise ConfigurationError(
            f"Wrong gradient format: {gradient}",
            item_name="gradient",
            item_value=gradient,
            reason="Invalid format",
        )

    def _apply_spatialization_from_gridded_data(
        self, variable: str, method: str = "default", **kwargs: Any
    ) -> None:
        """
        Spatialize 2D gridded data to hydro units with optional elevation gradients.

        Regrids spatial meteorological data from netCDF files to hydro units,
        optionally applying elevation-based corrections.

        Parameters
        ----------
        variable
            Name or alias of the variable to spatialize.
        method
            Spatialization method. Default is 'regrid_from_netcdf'.
        **kwargs
            Parameters for the regridding operation including:
            - path: Path to netCDF file(s)
            - file_pattern: Glob pattern for multiple files
            - data_crs: CRS of the data (as EPSG code)
            - var_name: Name of variable in the netCDF file
            - raster_hydro_units: Path to hydro unit IDs raster
            - apply_data_gradient: Whether to apply elevation gradients
            - gradient_type: 'additive' or 'multiplicative'
            - start_date, end_date: Modelling period the data is trimmed to

        Raises
        ------
        ValueError
            If required parameters missing or invalid method specified.
        """
        variable = self.get_variable_enum(variable)

        # Specify default methods
        if method == "default":
            method = "regrid_from_netcdf"

        if method == "regrid_from_netcdf":
            path = kwargs.get("path", "")
            file_pattern = kwargs.get("file_pattern", None)
            data_crs = kwargs.get("data_crs", None)
            var_name = kwargs.get("var_name", "")
            dim_time = kwargs.get("dim_time", "time")
            dim_x = kwargs.get("dim_x", "x")
            dim_y = kwargs.get("dim_y", "y")
            raster_hydro_units = kwargs.get("raster_hydro_units", "")
            start_date = kwargs.get("start_date", None)
            end_date = kwargs.get("end_date", None)
            # The minimum and maximum temperatures are temperatures: they vary
            # with elevation exactly as the mean does, and a gridded product
            # smooths the relief, so without the gradient they arrive biased at
            # altitude (a 1 km grid spans a few hundred metres where the
            # catchment spans well over a thousand). They therefore default to
            # the same additive gradient as 't'.
            gradient_by_default = {
                self.Variable.P,
                self.Variable.T,
                self.Variable.T_MIN,
                self.Variable.T_MAX,
            }
            if variable in gradient_by_default:
                apply_data_gradient = kwargs.get("apply_data_gradient", True)
                if variable == self.Variable.P:
                    gradient_type = kwargs.get("gradient_type", "multiplicative")
                else:
                    gradient_type = kwargs.get("gradient_type", "additive")
            else:
                apply_data_gradient = kwargs.get("apply_data_gradient", False)
                gradient_type = kwargs.get("gradient_type", "additive")

            dem_path = None
            dem_signature = None
            if apply_data_gradient:
                if self.catchment is None:
                    raise DataError(
                        "apply_data_gradient is True, but no catchment "
                        "is defined. The catchment is required to "
                        "retrieve the elevation-based gradients.",
                        data_type="catchment",
                        reason="Missing catchment",
                    )
                if self.catchment.dem is None:
                    raise DataError(
                        "apply_data_gradient is True, but no DEM is "
                        "defined in the catchment. The DEM is required "
                        "to retrieve the elevation-based gradients.",
                        data_type="DEM",
                        reason="Missing DEM",
                    )

                dem_path = self.catchment.dem.files
                # Drop items with .aux.xml extension
                dem_path = [p for p in dem_path if not p.endswith(".aux.xml")]
                if len(dem_path) > 1:
                    raise DataError(
                        "apply_data_gradient is True, but the catchment "
                        "contains multiple DEM files. Only one DEM file "
                        "is supported for the elevation-based gradients.",
                        data_type="DEM",
                        reason="Multiple DEM files",
                    )
                dem_path = dem_path[0]

                # A cropped DEM (Catchment.extract_dem) is served from memory under
                # a per-run name: the cache key must use the source file and the
                # window instead, or it would never hit again.
                if self.catchment.dem_path is not None:
                    dem_signature = [
                        caching.source_signature([self.catchment.dem_path]),
                        tuple(self.catchment.dem.bounds),
                        self.catchment.dem.shape,
                    ]

            self.data2D.regrid_from_netcdf(
                path,
                file_pattern=file_pattern,
                data_crs=data_crs,
                var_name=var_name,
                dim_time=dim_time,
                dim_x=dim_x,
                dim_y=dim_y,
                hydro_units=self.hydro_units,
                raster_hydro_units=raster_hydro_units,
                apply_data_gradient=apply_data_gradient,
                gradient_type=gradient_type,
                dem_path=dem_path,
                dem_signature=dem_signature,
                start_date=start_date,
                end_date=end_date,
                cache_dir=self.cache_dir,
                variable=str(variable),
                unit=kwargs.get("unit", None),
            )
            try:
                check_plausible(
                    variable,
                    self.data2D.data[-1],
                    self._forcing_step_in_days(),
                    f"'{var_name}' in {Path(path).name}",
                )
            except ForcingError:
                self.data2D.data.pop()  # keep data and data_name paired
                raise
            self.data2D.data_name.append(variable)
        else:
            raise ForcingError(
                f"Unknown method: {method}", variable=str(variable), method=method
            )

    def _apply_pet_computation(
        self, method: str, use: list[str], **kwargs: Any
    ) -> None:
        """
        Compute potential evapotranspiration (PET) for all hydro units.

        Uses the pyet library to compute PET based on available meteorological data
        and the specified method.

        Parameters
        ----------
        method
            Name of the PET computation method (e.g., 'penman', 'pm', 'hargreaves').
        use
            List of variables to use for computation. Can include 'elevation',
            'latitude'/'lat'.
        **kwargs
            Additional parameters for the PET method and unit-specific data.

        Raises
        ------
        ImportError
            If pyet library is not installed.
        ValueError
            If required variables are not available.
        """
        if not HAS_PYET:
            raise ImportError("pyet is required to do this.")

        pyet_args = {}
        daylight_offset = float(kwargs.pop("daylight_offset", 0.0))

        use_unit_elevation = False
        use_unit_latitude = False
        if "elevation" in use:
            use_unit_elevation = True
        if "latitude" in use or "lat" in use:
            # If latitude provided in the arguments
            if "latitude" in kwargs:
                pyet_args["lat"] = kwargs["latitude"] * TO_RAD
            elif "lat" in kwargs:
                pyet_args["lat"] = kwargs["lat"] * TO_RAD
            else:
                use_unit_latitude = True

        use = self._remove_lat_elevation_options(use)
        self._check_variables_available(use)

        # Loop over the hydro units to compute the PET (pyet xarray implementation is
        # not working as expected in multiplicative operations)
        pet = np.zeros((len(self.data2D.time), len(self.hydro_units)))
        if use_unit_elevation:
            elevations = self.hydro_units["elevation"].to_numpy(dtype=float)
        if use_unit_latitude:
            latitudes = self.hydro_units["latitude"].to_numpy(dtype=float)
        with _fast_pyet_day_of_year():
            for i_unit in range(len(self.hydro_units)):
                if use_unit_elevation:
                    pyet_args["elevation"] = elevations[i_unit]
                if use_unit_latitude:
                    pyet_args["lat"] = latitudes[i_unit] * TO_RAD
                pyet_args = self._set_pyet_variables_data(pyet_args, use, i_unit)
                pet[:, i_unit] = self._compute_pet(method, pyet_args, daylight_offset)

        # The model cannot use a NaN PET: it would disable the storage constraints of
        # the bricks evaporating from it. Missing inputs must be filled beforehand.
        n_nan = int(np.isnan(pet).sum())
        if n_nan:
            units = np.flatnonzero(np.isnan(pet).any(axis=0))
            raise ForcingError(
                f"The {method} PET is NaN for {n_nan} value(s), in {len(units)} "
                f"hydro unit(s) (positions {units[:10].tolist()}). Check the inputs "
                f"({', '.join(use)}) for missing or inconsistent values.",
                variable="PET",
                method=method,
            )

        # The pyet methods are daily formulations: each timestamp gets the evaporative
        # demand of a whole day. The model reads the PET as the amount demanded during
        # one time step, so a sub-daily series is shared between the steps of its day.
        # The factor is 1 on a daily series, which leaves those untouched.
        pet = pet * self._forcing_step_in_days()

        # Store outputs
        if self.Variable.PET not in self.data2D.data_name:
            self.data2D.data.append(pet)
            self.data2D.data_name.append(self.Variable.PET)
        else:
            idx = self.data2D.data_name.index(self.Variable.PET)
            self.data2D.data[idx] = pet

    def _forcing_step_in_days(self) -> float:
        """
        Spacing of the forcing records, in days.

        Returns
        -------
        The spacing in days, or 1 when the series is too short to tell.
        """
        return _step_in_days(getattr(self.data2D, "time", None))

    @staticmethod
    def _compute_pet(
        method: str, pyet_args: dict, daylight_offset: float = 0.0
    ) -> np.ndarray:
        """
        Compute PET using the pyet library.

        Routes the computation to the appropriate pyet method based on the
        specified method name. The vapour-density Hamon is computed here instead
        (see :meth:`_hamon_vapor_density`).

        Parameters
        ----------
        method
            Name of the PET computation method.
        pyet_args
            Dictionary of arguments to pass to the pyet method.
        daylight_offset
            Hours added to the day length of the vapour-density Hamon.

        Returns
        -------
        np.ndarray
            Array of computed PET values.

        Raises
        ------
        ValueError
            If the method name is not recognized.
        """
        pyet_func_name = _PET_METHOD_MAP.get(method)
        if pyet_func_name is None:
            raise ForcingError(
                f"Unknown PET method: {method}", variable="PET", method=method
            )
        if method in _HAMON_VAPOR_DENSITY:
            missing = [key for key in ("tmean", "lat") if key not in pyet_args]
            if missing:
                raise ForcingError(
                    f"The vapour-density Hamon PET needs {' and '.join(missing)}: "
                    "call compute_pet with use=['t', 'lat'].",
                    variable="PET",
                    method=method,
                )
            return Forcing._hamon_vapor_density(
                pyet_args["tmean"], pyet_args["lat"], daylight_offset
            )
        return getattr(pyet, pyet_func_name)(**pyet_args)

    @staticmethod
    def _hamon_vapor_density(
        tmean: pd.Series, lat: float, daylight_offset: float = 0.0
    ) -> pd.Series:
        """
        Vapour-density Hamon PET (Schulla & Jasper 2000; used by PREVAH).

        .. math:: PET = 0.1651 \\frac{S_0}{12}
                        \\frac{216.7 \\, e_s(T)}{T + 273.3}

        with the saturation vapour pressure :math:`e_s` in hPa (Magnus-Tetens) and
        the day length :math:`S_0` in hours: the second factor is the saturation
        vapour density in g m\\ :sup:`-3`.

        Computed here rather than through pyet's ``hamon(method=2)``, which puts
        ``T + 273.3`` in the exponent of the saturation vapour pressure where the
        Magnus-Tetens expression needs ``T + 237.3``, and so damps the seasonal
        amplitude (8 % low at 10 °C, 14 % at 18 °C, 18 % at 25 °C, 5 % high at
        -5 °C).

        Parameters
        ----------
        tmean
            Mean daily air temperature [°C].
        lat
            Latitude [rad].
        daylight_offset
            Hours added to the astronomical day length. PREVAH and WaSiM add
            0.277 h of twilight to it, which raises the PET by 2 to 3 %.

        Returns
        -------
        The potential evapotranspiration [mm d-1].
        """
        from pyet.meteo_utils import daylight_hours

        day_length = daylight_hours(tmean.index, lat) + daylight_offset
        vapor_pressure = 6.1078 * np.exp(17.27 * tmean / (tmean + 237.3))

        pet = 0.1651 * (day_length / 12.0) * 216.7 * vapor_pressure / (tmean + 273.3)

        return np.maximum(pet, 0.0)

    def _set_pyet_variables_data(
        self, pyet_args: dict, use: list[str], i_unit: int
    ) -> dict:
        """
        Set meteorological variables for pyet computation.

        Extracts spatialized meteorological data for a specific hydro unit and
        adds it to the pyet arguments dictionary using pyet-compatible variable names.

        Parameters
        ----------
        pyet_args
            Dictionary of arguments for pyet. Will be updated with variable data.
        use
            List of variable names to extract and add.
        i_unit
            Index of the hydro unit.

        Returns
        -------
        dict
            Updated pyet_args dictionary with meteorological variables added.
        """
        for v in use:
            v = self.get_variable_enum(v)
            idx = self.data2D.data_name.index(v)
            pyet_var_name = {
                self.Variable.T: "tmean",
                self.Variable.T_MIN: "tmin",
                self.Variable.T_MAX: "tmax",
                self.Variable.T_DEW_POINT: "tdew",
                self.Variable.RH: "rh",
                self.Variable.RH_MIN: "rhmin",
                self.Variable.RH_MAX: "rhmax",
                self.Variable.R_NET: "rn",
                self.Variable.R_SOLAR: "rs",
                self.Variable.WIND: "wind",
                self.Variable.PRESSURE: "pressure",
            }

            values = self.data2D.data[idx][:, i_unit]
            if v in (self.Variable.R_NET, self.Variable.R_SOLAR):
                # Kept in W m-2 (the unit of the potential radiation used by the
                # melt); pyet reads the radiation in MJ m-2 d-1.
                values = convert_unit(values, Unit.W_M2, Unit.MJ_M2_D)
            pyet_args[pyet_var_name.get(v)] = pd.Series(values, index=self.data2D.time)

        # Tmin and Tmax are spatialized independently (each with its own gradient), so
        # on days with a small diurnal range they can cross. Methods using the range
        # (Hargreaves: sqrt(tmax - tmin)) would then return NaN: take the lower of the
        # two as the minimum and the higher as the maximum.
        if "tmin" in pyet_args and "tmax" in pyet_args:
            tmin, tmax = pyet_args["tmin"], pyet_args["tmax"]
            pyet_args["tmin"] = np.minimum(tmin, tmax)
            pyet_args["tmax"] = np.maximum(tmin, tmax)

        return pyet_args

    def _check_variables_available(self, use: list[str]) -> None:
        """
        Validate that all required variables are available in data2D.

        Parameters
        ----------
        use
            List of variable names to check.

        Raises
        ------
        ValueError
            If any variable is not available in data2D.
        """
        # Check if all variables are available
        use = [self.get_variable_enum(v) for v in use]
        for v in use:
            if v not in self.data2D.data_name:
                raise DataError(
                    f"Variable {v} is not available.",
                    data_type="forcing variable",
                    reason="Variable not in data",
                )

    @staticmethod
    def _remove_lat_elevation_options(use: list[str]) -> list[str]:
        """
        Remove latitude and elevation options from variable list.

        These are special options that don't correspond to meteorological variables
        in the data but rather to spatial parameters.

        Parameters
        ----------
        use
            List of variable names.

        Returns
        -------
        list[str]
            Filtered list with latitude and elevation removed.
        """
        # Remove latitude and elevation from the list
        use = [u for u in use if u not in ["latitude", "lat", "elevation"]]
        return use
