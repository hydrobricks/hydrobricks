"""Units of the forcing variables: conversion from the units of the source files, and
plausibility checks of the values the model is given.

The model reads each forcing variable in a fixed unit: temperatures in °C,
precipitation and PET as an amount per time step [mm], relative humidity in %, wind
speed in m s-1, pressure in kPa and sunshine duration in h. Gridded products often
use other units (ERA5 gives temperatures in K and precipitation in m, CORDEX gives
precipitation as a flux in kg m-2 s-1), and nothing in the numbers themselves tells
the model so: a temperature in K is read as a heat wave and a precipitation flux as a
drought. The conversion turns the unit declared by a file into the model unit, and the
plausibility checks catch what slips through (a file without units, a wrong 'units'
attribute, a station series in the wrong unit, missing-value codes such as -9999).

The units themselves (their spellings and conversions) are those of
:mod:`hydrobricks._units`. What is specific to the forcing lives here: the unit the
model reads for each variable, the amount per time step that a rate (mm d-1,
kg m-2 s-1) becomes, and the plausibility checks.

The radiation is in W m-2 (a mean over the time step): the unit of the potential
radiation the melt models use, computed by
:class:`~hydrobricks.preprocessing.PotentialSolarRadiation`. It is converted to the
MJ m-2 d-1 of pyet only when the PET is computed. A radiation given per step (ERA5
'ssrd' in J m-2) is divided by the length of the step.

The variables are named by their :class:`~hydrobricks.forcing.Forcing.Variable` values
('t', 'p', ...), so this module does not import the Forcing class.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import numpy as np

from hydrobricks._exceptions import DataError, ForcingError
from hydrobricks._units import Unit, convert_unit, get_unit_enum, unit_dimension

logger = logging.getLogger(__name__)

# The unit the model reads for each variable. The water amounts (precipitation and
# PET) are in mm per time step: a source can give them per step (any length unit)
# or as a rate (any speed unit), turned into the amount of one step.
_MODEL_UNIT: dict[str, Unit] = {
    "t": Unit.C,
    "t_min": Unit.C,
    "t_max": Unit.C,
    "t_dew_point": Unit.C,
    "p": Unit.MM,
    "pet": Unit.MM,
    "rh": Unit.PC,
    "rh_min": Unit.PC,
    "rh_max": Unit.PC,
    "wind": Unit.M_S,
    "pressure": Unit.KPA,
    "sd": Unit.H,
    "r_net": Unit.W_M2,
    "r_solar": Unit.W_M2,
}

# Variables a source can also give in the other form, per time step or per second:
# the dimension of that form, the unit the values are converted to first, and
# whether the step length then multiplies (a rate to an amount) or divides them (an
# amount to a rate).
_PER_STEP_FORM: dict[str, tuple[str, Unit, str]] = {
    "p": ("speed", Unit.MM_S, "multiply"),  # mm d-1, kg m-2 s-1 -> mm per step
    "pet": ("speed", Unit.MM_S, "multiply"),
    "r_net": ("energy", Unit.J_M2, "divide"),  # J m-2 per step -> W m-2
    "r_solar": ("energy", Unit.J_M2, "divide"),
}

# The model units as written in the messages.
_UNIT_LABEL: dict[Unit, str] = {
    Unit.C: "°C",
    Unit.MM: "mm per time step",
    Unit.PC: "%",
    Unit.M_S: "m s-1",
    Unit.KPA: "kPa",
    Unit.H: "h",
    Unit.W_M2: "W m-2",
}


_COLUMN_UNIT = re.compile(r"[\(\[]\s*([^\(\)\[\]]+?)\s*[\)\]]\s*$")


def unit_from_column_name(name: str) -> str | None:
    """
    The unit written at the end of a column name, in brackets or parentheses.

    'precip(mm/day)' gives 'mm/day', 'T [°C]' gives '°C', 'temperature' gives None.
    """
    match = _COLUMN_UNIT.search(str(name))
    return None if match is None else match.group(1)


def model_unit(variable: str) -> str | None:
    """The unit the model reads for a variable, or None if it is not handled here."""
    unit = _MODEL_UNIT.get(str(variable))
    return None if unit is None else _UNIT_LABEL[unit]


class UnitConversion:
    """
    How to bring a source in a given unit to the model unit.

    Built by :func:`resolve_unit`; :meth:`apply` converts values once the length of
    the time step is known (it is needed for rates only).

    Attributes
    ----------
    unit
        The source unit as declared, or None when the source declares none (the
        values are then used as they are).
    variable
        The forcing variable ('t', 'p', ...).
    """

    def __init__(
        self,
        unit: str | None,
        variable: str,
        source_unit: Unit | None = None,
    ) -> None:
        self.unit = unit
        self.variable = str(variable)
        self._source = source_unit
        self._target = _MODEL_UNIT.get(self.variable)
        # The other form (a rate of water, an amount of energy per step): converted
        # to a unit per second or per step, then scaled by the length of the step.
        per_step = _PER_STEP_FORM.get(self.variable)
        self._per_step = (
            per_step
            if source_unit is not None
            and per_step is not None
            and unit_dimension(source_unit) == per_step[0]
            else None
        )

    @property
    def is_identity(self) -> bool:
        """True when the values are used as they are."""
        return self._source is None or (
            self._per_step is None and self._source == self._target
        )

    def apply(self, values: Any, step_seconds: float | None) -> Any:
        """
        The values in the model unit.

        Parameters
        ----------
        values
            The values in the source unit (a number, array, DataFrame or DataArray).
        step_seconds
            Length of the time step [s]; only used (and then required) for a rate of
            water or an amount of energy per step.

        Raises
        ------
        ForcingError
            If the length of the time step is needed and unknown.
        """
        if self.is_identity:
            return values
        if self._per_step is None:
            return convert_unit(values, self._source, self._target)
        if step_seconds is None or step_seconds <= 0:
            raise ForcingError(
                f"The '{self.variable}' data are in {self.unit}: the length of the "
                f"time step is needed to convert them to "
                f"{model_unit(self.variable)}, but it could not be determined from "
                f"the time axis.",
                variable=self.variable,
            )
        _, via, operation = self._per_step
        values = convert_unit(values, self._source, via)
        if operation == "multiply":
            return values * step_seconds
        return values / step_seconds

    def describe(self, step_seconds: float | None) -> str:
        """Short description of the conversion, for the logs."""
        offset = float(self.apply(0.0, step_seconds))
        scale = float(self.apply(1.0, step_seconds)) - offset
        return (
            f"from {self.unit} to {model_unit(self.variable)} "
            f"(x {scale:.6g}, {offset:+.6g})"
        )


def resolve_unit(
    unit: str | None,
    variable: str,
    source: str,
    declared: bool = False,
) -> UnitConversion:
    """
    The conversion of a source unit to the model unit, warning when it is unknown.

    Parameters
    ----------
    unit
        The unit of the source data: the 'units' attribute of a netCDF variable, or
        the unit given by the user. None or an empty string: the data are taken to
        be in the model unit already.
    variable
        The forcing variable ('t', 'p', ...), as the Forcing.Variable value.
    source
        Description of the source, for the messages (e.g. the file and variable).
    declared
        True when the unit was given by the user rather than read from the file: an
        unrecognized unit is then an error instead of a warning.

    Returns
    -------
    The conversion; the identity when no conversion is needed or the unit read from
    the file is unknown (a warning is then logged).

    Raises
    ------
    ForcingError
        If the unit was given by the user and is not recognized for the variable.
    """
    target = _MODEL_UNIT.get(str(variable))
    if target is None or unit is None or str(unit).strip() == "":
        return UnitConversion(None, variable)

    try:
        source_unit = get_unit_enum(str(unit).strip())
    except DataError:
        source_unit = None

    if source_unit == Unit.NO_UNIT:
        return UnitConversion(None, variable)

    accepted = {unit_dimension(target)}
    if str(variable) in _PER_STEP_FORM:
        accepted.add(_PER_STEP_FORM[str(variable)][0])
    if source_unit is None or unit_dimension(source_unit) not in accepted:
        message = (
            f"The unit '{unit}' of {source} is not recognized for the variable "
            f"'{variable}', which the model reads in {model_unit(variable)}."
        )
        if declared:
            raise ForcingError(message, variable=str(variable))
        logger.warning(
            f"{message} The values are used as they are: pass 'unit' to have them "
            f"converted, or check that they are in {model_unit(variable)}."
        )
        return UnitConversion(None, variable)

    return UnitConversion(str(unit), variable, source_unit)


def check_plausible(
    variable: str,
    values: np.ndarray,
    step_days: float | None,
    source: str,
) -> None:
    """
    Refuse forcing values that cannot be right in the model unit.

    The bounds are wide: they do not judge the data, they catch values that are in
    another unit (K for °C, m or kg m-2 s-1 for mm, a fraction for %, Pa or hPa for
    kPa) or that hold missing-value codes (-9999). Non-finite values are ignored.
    Implausible radiation is only a warning (see ``fail`` below).

    Parameters
    ----------
    variable
        The forcing variable ('t', 'p', ...).
    values
        The values, in the model unit (any shape, the time along the first axis).
    step_days
        Length of the time step [d], or None if unknown (the checks on the
        precipitation and PET totals are then skipped).
    source
        Description of the source, for the messages.

    Raises
    ------
    ForcingError
        If the values are implausible for the variable.
    """
    target_unit = _MODEL_UNIT.get(str(variable))
    if target_unit is None:
        return
    quantity = {
        Unit.C: "temperature",
        Unit.MM: "water",
        Unit.PC: "humidity",
        Unit.M_S: "speed",
        Unit.KPA: "pressure",
        Unit.H: "duration",
        Unit.W_M2: "radiation",
    }[target_unit]

    try:
        values = np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        return  # not numeric: refused elsewhere, with a better message
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return

    v_min = float(finite.min())
    v_max = float(finite.max())
    v_mean = float(finite.mean())
    n_steps = values.shape[0] if values.ndim > 0 else 1
    span_days = n_steps * step_days if step_days else None
    target = _UNIT_LABEL[target_unit]

    def fail(problem: str, hint: str) -> None:
        message = (
            f"The '{variable}' data from {source} {problem} (min {v_min:.4g}, mean "
            f"{v_mean:.4g}, max {v_max:.4g}), which is not plausible in {target}. "
            f"{hint}"
        )
        if quantity == "radiation":
            # Only a warning: the melt models multiply the radiation by a
            # coefficient, so a dataset may come in its own unit along with the
            # coefficient calibrated for it (the PREVAH potential radiation). Only
            # the PET methods need W m-2.
            logger.warning(
                f"{message} This is fine for the melt models if the radiation "
                f"coefficient was calibrated for these values, but the PET methods "
                f"need W m-2."
            )
            return
        raise ForcingError(message, variable=str(variable))

    fill_hint = (
        "Check for missing-value codes (e.g. -9999) that should be NaN, and for "
        "data in another unit."
    )

    if quantity == "temperature":
        if v_mean > 150:
            fail(
                "average above 150",
                "They look like temperatures in K: convert them to °C, or, for a "
                "netCDF file, set its 'units' attribute (or pass unit='K').",
            )
        if v_min < -100 or v_max > 70:
            fail("fall outside [-100, 70]", fill_hint)

    elif quantity == "water":
        if v_min < -1:
            fail("hold negative values", fill_hint)
        max_amount = 2000.0 if variable == "p" else 50.0
        if v_max > max_amount:
            fail(f"exceed {max_amount:g} mm in a time step", fill_hint)
        min_peak = 0.2 if variable == "p" else 0.05
        if span_days is not None and span_days >= 365 and 0 < v_max < min_peak:
            fail(
                f"never exceed {min_peak:g} mm in a time step over "
                f"{span_days / 365.25:.1f} years",
                "They look like amounts in m, or a flux in kg m-2 s-1: convert them "
                "to mm per time step, or, for a netCDF file, set its 'units' "
                "attribute (or pass unit='m' or unit='kg m-2 s-1').",
            )

    elif quantity == "humidity":
        if v_min < -1 or v_max > 105:
            fail("fall outside [0, 100]", fill_hint)
        if n_steps >= 30 and v_max <= 1.0:
            fail(
                "never exceed 1",
                "They look like a fraction (0-1): convert them to %, or, for a "
                "netCDF file, pass unit='1'.",
            )

    elif quantity == "speed":
        if v_min < -0.5 or v_max > 120:
            fail("fall outside [0, 120]", fill_hint)
        if v_mean > 30:
            fail(
                "average above 30",
                "They look like speeds in km h-1: convert them to m s-1, or, for a "
                "netCDF file, pass unit='km/h'.",
            )

    elif quantity == "pressure":
        if v_mean > 200:
            fail(
                "average above 200",
                "They look like pressures in hPa or Pa: convert them to kPa, or, for "
                "a netCDF file, pass unit='hPa' or unit='Pa'.",
            )
        if v_min < 20 or v_max > 120:
            fail("fall outside [20, 120]", fill_hint)

    elif quantity == "radiation":
        # Means over the step: the solar radiation peaks around 1000-1400 W m-2
        # at noon, and averages a few hundred W m-2 over a summer day.
        lowest, highest = (-1, 1500) if variable == "r_solar" else (-500, 1500)
        if v_min < lowest or v_max > highest:
            fail(f"fall outside [{lowest}, {highest}]", fill_hint)
        min_peak = 50 if variable == "r_solar" else 30
        if span_days is not None and span_days >= 365 and 0 < v_max < min_peak:
            fail(
                f"never exceed {min_peak} W m-2 over {span_days / 365.25:.1f} years",
                "They look like radiation in MJ m-2 d-1: convert them to W m-2 "
                "(x 11.574), or, for a netCDF file, set its 'units' attribute (or "
                "pass unit='MJ m-2 d-1').",
            )

    elif quantity == "duration":
        if v_min < -0.01 or v_max > 24:
            fail(
                "fall outside [0, 24]",
                "They may be in minutes or seconds, or hold missing-value codes "
                "(e.g. -9999).",
            )
