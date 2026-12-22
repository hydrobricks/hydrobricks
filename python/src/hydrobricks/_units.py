from __future__ import annotations

import math
from enum import StrEnum, auto
from pathlib import Path

import pandas as pd

from hydrobricks._exceptions import DataError


class Unit(StrEnum):
    """Enumeration of the units used in HydroBricks."""

    NO_UNIT = auto()  # [-]
    MM = auto()  # [mm]
    M = auto()  # [m]
    KM = auto()  # [km]
    M2 = auto()  # [m2]
    KM2 = auto()  # [km2]
    DEG = auto()  # [degree] for lat/lon
    RAD = auto()  # [radian]
    YEAR = auto()  # [year]
    MONTH = auto()  # [month]
    DAY = auto()  # [day]
    H = auto()  # [h]
    MIN = auto()  # [min]
    S = auto()  # [s]
    MM_D = auto()  # [mm d-1]
    MM_H = auto()  # [mm h-1]
    MM_S = auto()  # [mm s-1], equal to [kg m-2 s-1] of water
    M_D = auto()  # [m d-1]
    M_S = auto()  # [m s-1]
    KM_H = auto()  # [km h-1]
    C = auto()  # [°C]
    K = auto()  # [K]
    PC = auto()  # [%]
    FRAC = auto()  # [fraction]
    MJ_M2_D = auto()  # [MJ m-2 d-1]
    W_M2 = auto()  # [W m-2]
    J_M2 = auto()  # [J m-2]
    MJ_M2 = auto()  # [MJ m-2]
    KPA = auto()  # [kPa]
    HPA = auto()  # [hPa]
    PA = auto()  # [Pa]


# Spellings of the units. They are matched as written first, then with the case,
# spaces and exponent markers ignored (see _normalize), so 'kg m**-2 s**-1' finds
# 'kg m-2 s-1' and 'degree_Celsius' finds 'degree_celsius'. The CF spellings of the
# netCDF 'units' attributes are included.
_UNIT_ALIASES: dict[str, Unit] = {
    "mm": Unit.MM,
    "millimeter": Unit.MM,
    "millimeters": Unit.MM,
    "millimetre": Unit.MM,
    "millimetres": Unit.MM,
    "kg m-2": Unit.MM,  # of water
    "kg/m2": Unit.MM,
    "m": Unit.M,
    "meter": Unit.M,
    "meters": Unit.M,
    "metre": Unit.M,
    "metres": Unit.M,
    "m of water equivalent": Unit.M,
    "km": Unit.KM,
    "kilometer": Unit.KM,
    "m2": Unit.M2,
    "m^2": Unit.M2,
    "m**2": Unit.M2,
    "square meter": Unit.M2,
    "km2": Unit.KM2,
    "km^2": Unit.KM2,
    "km**2": Unit.KM2,
    "square kilometer": Unit.KM2,
    "deg": Unit.DEG,
    "degree": Unit.DEG,
    "degrees": Unit.DEG,
    "°": Unit.DEG,
    "rad": Unit.RAD,
    "radian": Unit.RAD,
    "radians": Unit.RAD,
    "year": Unit.YEAR,
    "years": Unit.YEAR,
    "month": Unit.MONTH,
    "months": Unit.MONTH,
    "day": Unit.DAY,
    "days": Unit.DAY,
    "h": Unit.H,
    "hr": Unit.H,
    "hour": Unit.H,
    "hours": Unit.H,
    "min": Unit.MIN,
    "minute": Unit.MIN,
    "minutes": Unit.MIN,
    "s": Unit.S,
    "sec": Unit.S,
    "second": Unit.S,
    "seconds": Unit.S,
    "mm/d": Unit.MM_D,
    "mm/day": Unit.MM_D,
    "mm d-1": Unit.MM_D,
    "mm day-1": Unit.MM_D,
    "mm/24h": Unit.MM_D,
    "mm_d": Unit.MM_D,
    "mm_day": Unit.MM_D,
    "millimeter per day": Unit.MM_D,
    "mm/h": Unit.MM_H,
    "mm/hr": Unit.MM_H,
    "mm/hour": Unit.MM_H,
    "mm h-1": Unit.MM_H,
    "mm hr-1": Unit.MM_H,
    "mm hour-1": Unit.MM_H,
    "mm_h": Unit.MM_H,
    "mm_hour": Unit.MM_H,
    "millimeter per hour": Unit.MM_H,
    "mm/s": Unit.MM_S,
    "mm s-1": Unit.MM_S,
    "kg m-2 s-1": Unit.MM_S,  # of water
    "kg/m2/s": Unit.MM_S,
    "kg/m2s": Unit.MM_S,
    "m/d": Unit.M_D,
    "m/day": Unit.M_D,
    "m d-1": Unit.M_D,
    "m day-1": Unit.M_D,
    "m/s": Unit.M_S,
    "m s-1": Unit.M_S,
    "m/second": Unit.M_S,
    "m_s": Unit.M_S,
    "m_second": Unit.M_S,
    "meter per second": Unit.M_S,
    "km/h": Unit.KM_H,
    "km h-1": Unit.KM_H,
    "km/hr": Unit.KM_H,
    "kph": Unit.KM_H,
    "°C": Unit.C,
    "C": Unit.C,
    "celsius": Unit.C,
    "degC": Unit.C,
    "deg_C": Unit.C,
    "degree_Celsius": Unit.C,
    "degrees_Celsius": Unit.C,
    "degree Celsius": Unit.C,
    "degrees Celsius": Unit.C,
    "°K": Unit.K,
    "K": Unit.K,
    "kelvin": Unit.K,
    "kelvins": Unit.K,
    "degK": Unit.K,
    "degree_Kelvin": Unit.K,
    "degrees_Kelvin": Unit.K,
    "%": Unit.PC,
    "percent": Unit.PC,
    "pct": Unit.PC,
    "frac": Unit.FRAC,
    "fraction": Unit.FRAC,
    "1": Unit.FRAC,  # CF dimensionless, as for a relative humidity
    "0-1": Unit.FRAC,
    "MJ/m2/d": Unit.MJ_M2_D,
    "MJ/m2/day": Unit.MJ_M2_D,
    "MJ m-2 d-1": Unit.MJ_M2_D,
    "MJ m-2 day-1": Unit.MJ_M2_D,
    "MJ_m2_d": Unit.MJ_M2_D,
    "MJ_m2_day": Unit.MJ_M2_D,
    "W/m2": Unit.W_M2,
    "W m-2": Unit.W_M2,
    "W_m2": Unit.W_M2,
    "W/m^2": Unit.W_M2,
    "W/m**2": Unit.W_M2,
    "Watt per square meter": Unit.W_M2,
    "J m-2": Unit.J_M2,
    "J/m2": Unit.J_M2,
    "MJ m-2": Unit.MJ_M2,
    "MJ/m2": Unit.MJ_M2,
    "kPa": Unit.KPA,
    "kilopascal": Unit.KPA,
    "kilopascals": Unit.KPA,
    "hPa": Unit.HPA,
    "hectopascal": Unit.HPA,
    "mbar": Unit.HPA,
    "mb": Unit.HPA,
    "millibar": Unit.HPA,
    "Pa": Unit.PA,
    "pascal": Unit.PA,
    "pascals": Unit.PA,
}


def _normalize(unit: str) -> str:
    """Spelling of a unit with the case, spaces, brackets and exponent markers removed.

    'kg m**-2 s**-1', 'kg m-2 s-1' and 'kg m^-2 s^-1' all become 'kgm-2s-1';
    'degree_Celsius' becomes 'degree_celsius'.
    """
    unit = unit.lower().replace("**", "").replace("^", "")
    return remove_chars(unit, "([{<)]}> \t")


def _build_normalized_aliases() -> dict[str, Unit]:
    """The aliases keyed by their normalized spelling, refusing ambiguous ones."""
    normalized: dict[str, Unit] = {}
    for spelling, unit in [(name, Unit[name]) for name in Unit.__members__] + list(
        _UNIT_ALIASES.items()
    ):
        key = _normalize(spelling)
        if normalized.setdefault(key, unit) != unit:
            raise RuntimeError(
                f"The unit spelling '{spelling}' is ambiguous once normalized "
                f"('{key}'): {normalized[key]} or {unit}."
            )
    return normalized


_NORMALIZED_ALIASES: dict[str, Unit] = {}  # filled below, after remove_chars


def get_unit_enum(unit: str) -> Unit:
    """
    Convert a string representation to a Unit enum value.

    Parameters
    ----------
    unit
        String representation of the unit. Can be in various formats:
        - Enum member name (e.g., 'MM', 'M2')
        - Full names (e.g., 'millimeter', 'square meter')
        - Symbols (e.g., 'mm', 'm', 'm2')
        - Alternative notations (e.g., 'm^2', 'm**2', 'mm/d')
        - CF spellings of netCDF files (e.g., 'degC', 'kg m**-2 s**-1')
        The exact spelling is tried first, then the spelling with the case,
        spaces and exponent markers ignored.

    Returns
    -------
    Unit
        The corresponding Unit enum value.

    Raises
    ------
    ValueError
        If the unit string is not recognized.

    Examples
    --------
    >>> get_unit_enum('mm')
    Unit.MM
    >>> get_unit_enum('square meter')
    Unit.M2
    """
    if unit in Unit.__members__:
        return Unit[unit]

    # Remove brackets, parentheses and spaces
    unit = remove_chars(unit, "([{<)]}> ")

    if unit in ["-", ""] or "Unnamed" in unit:
        return Unit.NO_UNIT

    result = _UNIT_ALIASES.get(unit)
    if result is None:
        result = _NORMALIZED_ALIASES.get(_normalize(unit))
    if result is None:
        raise DataError(
            f"Unknown unit: {unit}", data_type="unit", reason="Unsupported unit type"
        )
    return result


def get_unit_from_df_column(df: pd.DataFrame) -> Unit:
    """
    Get the unit from a DataFrame column header.

    Parameters
    ----------
    df
        A single-column DataFrame with a unit specification in the column name.
        Column name should be a tuple (name, unit) or a string with unit info.

    Returns
    -------
    Unit
        The Unit enum value extracted from the column specification.

    Raises
    ------
    ValueError
        If the DataFrame has more than one column.

    Examples
    --------
    >>> df = pd.DataFrame({('elevation', 'm'): [100, 200, 300]})
    >>> get_unit_from_df_column(df)
    Unit.M
    """
    if len(df.columns) != 1:
        raise DataError(
            "Only single column dataframes are supported.",
            data_type="unit",
            reason="Multiple columns provided",
        )

    return get_unit_enum(df.columns[0])


def convert_unit_df(df: pd.DataFrame, new_unit: Unit | str) -> pd.DataFrame:
    """
    Convert a single-column DataFrame to a new unit.

    The current unit is extracted from the column name (typically a tuple).
    Conversion factors are applied based on source and target units.

    Parameters
    ----------
    df
        Single-column DataFrame with unit specification in column name.
    new_unit
        Target Unit (as Unit enum or string) to convert to.

    Returns
    -------
    pd.DataFrame
        New DataFrame with converted values and updated column name.

    Raises
    ------
    ValueError
        If conversion is not possible or unsupported between the units.

    Examples
    --------
    >>> df = pd.DataFrame({('area', 'km2'): [1.0, 2.0]})
    >>> converted = convert_unit_df(df, Unit.M2)
    """
    unit_from = get_unit_from_df_column(df)
    unit_to = get_unit_enum(new_unit)
    if unit_from == unit_to:
        return df

    return convert_unit(df, unit_from, unit_to)


def convert_unit(
    value: float | pd.DataFrame, unit_from: Unit | str, unit_to: Unit | str
) -> float | pd.DataFrame:
    """
    Convert a numeric value or DataFrame from one unit to another.

    Parameters
    ----------
    value
        The value or DataFrame to convert.
    unit_from
        The source unit (as Unit enum or string).
    unit_to
        The target unit (as Unit enum or string).

    Returns
    -------
    float | pd.DataFrame
        The converted value(s) in the same type as input.

    Raises
    ------
    ValueError
        If the conversion is not implemented for the given unit pair.

    Examples
    --------
    >>> convert_unit(1000.0, Unit.MM, Unit.M)
    1.0
    >>> convert_unit(5.0, 'km', 'm')
    5000.0
    """
    if isinstance(unit_from, str):
        unit_from = get_unit_enum(unit_from)
    if isinstance(unit_to, str):
        unit_to = get_unit_enum(unit_to)

    if unit_from == unit_to:
        return value

    # Angles: kept as their own expressions (pi is not a whole number).
    if unit_from == Unit.DEG and unit_to == Unit.RAD:
        return value * (math.pi / 180)
    if unit_from == Unit.RAD and unit_to == Unit.DEG:
        return value * (180 / math.pi)

    # Temperatures: an offset.
    if unit_from == Unit.K and unit_to == Unit.C:
        return value - 273.15
    if unit_from == Unit.C and unit_to == Unit.K:
        return value + 273.15

    dimension_from = unit_dimension(unit_from)
    if dimension_from is None or dimension_from != unit_dimension(unit_to):
        raise DataError(
            f"Conversion from {unit_from} to {unit_to} not implemented.",
            data_type="unit",
            reason="Unsupported conversion",
        )

    # The factors are whole numbers: when one divides the other, the conversion is a
    # single exact multiplication or division (mm to m divides by exactly 1000).
    factor_from = _LINEAR_UNITS[unit_from][1]
    factor_to = _LINEAR_UNITS[unit_to][1]
    if factor_from % factor_to == 0:
        return value * (factor_from // factor_to)
    if factor_to % factor_from == 0:
        return value / (factor_to // factor_from)
    return value * factor_from / factor_to


def unit_dimension(unit: Unit | str) -> str | None:
    """
    The physical dimension of a unit (e.g. 'length', 'speed', 'temperature').

    Units of the same dimension can be converted into one another with
    :func:`convert_unit`. A depth of water per time (mm d-1) and a speed (m s-1)
    share the 'speed' dimension.

    Parameters
    ----------
    unit
        The unit (as Unit enum or string).

    Returns
    -------
    The dimension, or None for a unit that converts to no other (e.g. a year).
    """
    if isinstance(unit, str) and not isinstance(unit, Unit):
        unit = get_unit_enum(unit)
    if unit in (Unit.C, Unit.K):
        return "temperature"
    if unit in (Unit.DEG, Unit.RAD):
        return "angle"
    entry = _LINEAR_UNITS.get(unit)
    return None if entry is None else entry[0]


# Units converted by a factor, as (dimension, size in the smallest unit of that
# dimension). The sizes are whole numbers, so that the conversions are exact
# whenever the result can be.
_LINEAR_UNITS: dict[Unit, tuple[str, int]] = {
    # Length, in mm (a depth of water: 1 mm = 1 kg m-2)
    Unit.MM: ("length", 1),
    Unit.M: ("length", 1_000),
    Unit.KM: ("length", 1_000_000),
    # Area, in m2
    Unit.M2: ("area", 1),
    Unit.KM2: ("area", 1_000_000),
    # Duration, in s
    Unit.S: ("duration", 1),
    Unit.MIN: ("duration", 60),
    Unit.H: ("duration", 3_600),
    Unit.DAY: ("duration", 86_400),
    # Speed, also a depth of water per time, in mm d-1
    Unit.MM_D: ("speed", 1),
    Unit.MM_H: ("speed", 24),
    Unit.MM_S: ("speed", 86_400),
    Unit.M_D: ("speed", 1_000),
    Unit.M_S: ("speed", 86_400_000),
    Unit.KM_H: ("speed", 24_000_000),
    # Fraction, in %
    Unit.PC: ("fraction", 1),
    Unit.FRAC: ("fraction", 100),
    # Pressure, in Pa
    Unit.PA: ("pressure", 1),
    Unit.HPA: ("pressure", 100),
    Unit.KPA: ("pressure", 1_000),
    # Energy flux, in J m-2 d-1
    Unit.W_M2: ("energy_flux", 86_400),
    Unit.MJ_M2_D: ("energy_flux", 1_000_000),
    # Energy per area, in J m-2
    Unit.J_M2: ("energy", 1),
    Unit.MJ_M2: ("energy", 1_000_000),
}


def remove_chars(input_string: str, chars_to_remove: str) -> str:
    """
    Remove specified characters from a string.

    Parameters
    ----------
    input_string
        The string to remove characters from.
    chars_to_remove
        String containing all characters to be removed.

    Returns
    -------
    str
        The string with specified characters removed.

    Examples
    --------
    >>> remove_chars("hello world", " ")
    'helloworld'
    >>> remove_chars("(value)", "()")
    'value'
    """
    result: str = ""

    for char in input_string:
        if char not in chars_to_remove:
            result += char

    return result


def csv_has_units_row(path: str | Path) -> bool:
    """
    Whether the second row of a CSV file holds units rather than values.

    hydrobricks writes tables with a header row for the names and one for the
    units. A row is taken as units when none of its filled cells is a number: a row
    of values has at least one (a cell can hold text, such as a connectivity
    dictionary, but an id or a value is numeric).

    Parameters
    ----------
    path
        Path to the CSV file.

    Returns
    -------
    bool
        True if the file has a second header row with the units.
    """
    rows = pd.read_csv(path, header=None, nrows=2, dtype=str, keep_default_na=False)
    if len(rows) < 2:
        return False
    cells = [cell for cell in rows.iloc[1] if cell.strip() != ""]
    return bool(cells) and not any(_is_number(cell) for cell in cells)


def _is_number(cell: str) -> bool:
    try:
        float(cell)
    except ValueError:
        return False
    return True


_NORMALIZED_ALIASES.update(_build_normalized_aliases())
