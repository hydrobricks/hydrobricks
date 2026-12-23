from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

import numpy as np
import pandas as pd

from hydrobricks._exceptions import (
    ConfigurationError,
    DependencyError,
)
from hydrobricks._optional import HAS_SPOTPY, spotpy
from hydrobricks._utils import dump_config_file

logger = logging.getLogger(__name__)


#: The scales a parameter can be sampled and calibrated on.
SCALES = ("linear", "log", "asinh")

#: A positive range spanning at least this ratio (max / min, two orders of
#: magnitude) is sampled on a log scale: see :class:`ParamSpec`.
LOG_SCALE_RATIO = 100.0


@dataclass(frozen=True)
class ParamSpec:
    """Static specification for a parameter.

    ``scale`` is the space the parameter is sampled and calibrated in:
    ``'linear'`` (the default), ``'log'`` or ``'asinh'``. The rule, checked by the
    tests on every spec: a parameter whose range is positive and spans at least two
    orders of magnitude (``max / min >= LOG_SCALE_RATIO``) - rate constants,
    capacities, conductivities - is on a log scale, so the samplers draw as many
    values per decade instead of nearly all of them in the top one. ``'asinh'``
    is for a parameter that changes sign over a wide range (log-like away from
    zero, defined at zero). A model can still replace the scale with its own
    transform (e.g. a literature formulation); a user can change it with
    :meth:`ParameterSet.set_scale`.
    """

    name: str
    unit: str | None = None
    aliases: list[str] | None = None
    min: float | list[float] | None = None
    max: float | list[float] | None = None
    default: float | list[float] | None = None
    mandatory: bool = True
    scale: str = "linear"

    def to_kwargs(self) -> dict:
        # Return a dict suitable to unpack into define_parameter (excluding component)
        return {
            "name": self.name,
            "unit": self.unit,
            "aliases": None if self.aliases is None else list(self.aliases),
            "min_val": self.min,
            "max_val": self.max,
            "default": self.default,
            "mandatory": self.mandatory,
            "scale": self.scale,
        }


@dataclass(frozen=True)
class ParameterTransform:
    """Bijective transform between a parameter's real and transformed values.

    The *real* value is what the C++ engine uses (and what is stored in the
    parameter set). The *transformed* value is an alternative representation used
    either for optimisation (e.g. ``log`` of a capacity, so the optimizer searches
    a better-behaved space) or to express a parameter in its original literature
    formulation when that differs from our internal implementation.

    Both functions must be monotonic so that range bounds map consistently.
    ``scale`` names the kind of transform (``'log'``, ``'asinh'``), or is
    ``'custom'`` for any other.
    """

    to_transformed: Callable[[float], float]  # real -> transformed
    to_real: Callable[[float], float]  # transformed -> real
    scale: str = "custom"

    @classmethod
    def for_scale(cls, scale: str) -> ParameterTransform | None:
        """The transform of a named scale (None for ``'linear'``)."""
        if scale == "linear":
            return None
        if scale == "log":
            return cls(math.log, math.exp, scale="log")
        if scale == "asinh":
            return cls(math.asinh, math.sinh, scale="asinh")
        raise ConfigurationError(
            f"Unknown parameter scale '{scale}'; expected one of "
            f"{', '.join(SCALES)}.",
            item_name="scale",
            item_value=scale,
            reason="Invalid scale",
        )


#: The fields of a :class:`Parameter`, in the column order of
#: :meth:`ParameterSet.to_dataframe`.
PARAMETER_FIELDS = (
    "component",
    "name",
    "unit",
    "aliases",
    "value",
    "min",
    "max",
    "default",
    "mandatory",
    "prior",
    "transform",
)


@dataclass
class Parameter:
    """One parameter of a :class:`ParameterSet`.

    The value, bounds and default are either scalars or lists of the same length
    (one entry per element, e.g. a parameter with a value per glacier). ``value``
    is the real value the C++ engine uses; ``transform`` maps it to the space the
    parameter is sampled and calibrated in. Change a parameter through the methods
    of its :class:`ParameterSet` (``set_values``, ``change_range``, ...), which
    check the values and keep the name lookup up to date.
    """

    component: str | list[str]
    name: str
    unit: str | None = None
    aliases: list[str] = field(default_factory=list)
    value: float | list[float] | None = None
    min: float | list[float] | None = None
    max: float | list[float] | None = None
    default: float | list[float] | None = None
    mandatory: bool = True
    prior: Any = None  # a spotpy.parameter, in optimizer space
    transform: ParameterTransform | None = None

    @property
    def full_name(self) -> str:
        """The ``component:name`` identifier (e.g. ``slow_reservoir:capacity``)."""
        component = self.component
        if isinstance(component, (list, tuple)):
            component = ",".join(component)
        return f"{component}:{self.name}"

    @property
    def is_data(self) -> bool:
        """Whether the parameter relates to the forcing data, not the model."""
        return self.component == "data"

    @property
    def is_auxiliary(self) -> bool:
        """Whether the parameter only drives others (a link factor), not the model."""
        return self.component == "auxiliary"


# -----------------------------------------------------------------------------
# Channel routing between the subbasins of a river network (component 'channel').
# Distinct from the in-catchment 'routing:*' processes (unit hydrographs, MAXBAS).
# -----------------------------------------------------------------------------

_ROUTING_CELERITY = ParamSpec(
    name="celerity",
    unit="m/s",
    aliases=["channel_celerity"],
    min=0.1,
    max=5.0,
    default=1.0,
)

# Optional: a non-zero exponent makes the celerity vary with the discharge, as
# celerity (Q / reference_discharge) ** exponent. Manning gives about 0.4 for a wide
# channel. Zero (the default) keeps the celerity constant.
_ROUTING_CELERITY_VARIATION = [
    ParamSpec(
        name="celerity_exponent",
        unit="-",
        aliases=["channel_celerity_exponent"],
        min=0.0,
        max=0.8,
        default=0.0,
        mandatory=False,
    ),
    ParamSpec(
        name="reference_discharge",
        unit="m3/s",
        aliases=["channel_reference_discharge"],
        min=0.001,
        max=1000.0,
        scale="log",
        default=1.0,
        mandatory=False,
    ),
]

# Muskingum-Cunge: the channel geometry replaces the calibrated celerity. The reach
# length and slope come from the subbasin table (the delineation provides them).
_ROUTING_GEOMETRY = [
    ParamSpec(
        name="width",
        unit="m",
        aliases=["channel_width"],
        min=0.5,
        max=500.0,
        scale="log",
        default=10.0,
        mandatory=False,
    ),
    ParamSpec(
        name="manning",
        unit="s/m^(1/3)",
        aliases=["channel_manning"],
        min=0.01,
        max=0.15,
        default=0.035,
        mandatory=False,
    ),
]

CHANNEL_ROUTING_PARAM_SPECS: dict[str, list[ParamSpec]] = {
    "lag": [_ROUTING_CELERITY, *_ROUTING_CELERITY_VARIATION],
    "muskingum": [
        _ROUTING_CELERITY,
        ParamSpec(
            name="x",
            unit="-",
            aliases=["muskingum_x"],
            min=0.0,
            max=0.5,
            default=0.2,
        ),
        *_ROUTING_CELERITY_VARIATION,
    ],
    # Muskingum-Cunge needs no celerity: it is computed from the geometry and the
    # discharge at every time step.
    "muskingum_cunge": list(_ROUTING_GEOMETRY),
}

# -----------------------------------------------------------------------------
# Unified registry for process-like parameter specs.
# Bricks (e.g., reservoirs) keep a separate registry.
# -----------------------------------------------------------------------------

PROCESS_PARAM_SPECS: dict[str, list[ParamSpec]] = {
    # Simple linear reservoir
    "outflow:linear": [
        ParamSpec(
            name="response_factor",
            unit="1/d",
            aliases=[],
            min=0.0001,
            max=1,
            scale="log",
            mandatory=True,
        )
    ],
    # Non-linear reservoir outflow: k * S * (S / S_max)^(n - 1). The response factor
    # shares the linear outflow's name, so a model's aliases and transforms of it
    # hold whichever of the two outflows is used.
    "outflow:power_law": [
        ParamSpec(
            name="response_factor",
            unit="1/d",
            aliases=[],
            min=0.0001,
            max=1,
            scale="log",
            mandatory=True,
        ),
        ParamSpec(
            name="outflow_exponent",
            unit="-",
            aliases=[],
            min=1,
            max=6,
            default=1.0,
            mandatory=False,
        ),
    ],
    # Linear reservoir outflow above a storage threshold (PREVAH surface runoff:
    # Q0 = K0 * (SUZ - SGRLUZ)). The response factor carries a distinct name so the
    # process can share a brick with an 'outflow:linear'.
    "outflow:linear_threshold": [
        # The upper bound covers PREVAH's own calibration range for K0H (10..30 h
        # storage time, i.e. 0.8..2.4 /d). Safe with the analytic linear solver,
        # which integrates the reservoir with exp(-k*dt).
        ParamSpec(
            name="response_factor_threshold",
            unit="1/d",
            aliases=[],
            min=0.0001,
            max=3,
            scale="log",
            mandatory=True,
        ),
        ParamSpec(
            name="threshold",
            unit="mm",
            aliases=[],
            min=0,
            max=100,
            default=0.0,
            mandatory=True,
        ),
    ],
    # PREVAH percolation: constant maximum rate gated by the soil moisture state
    # (full rate at saturation, linear ramp between cu*FC and FC, none below cu*FC)
    "percolation:prevah": [
        # The upper bound covers PREVAH's own calibration range for PERC
        # (0.01..0.5 mm/h, i.e. up to 12 mm/d).
        ParamSpec(
            name="percolation_rate",
            unit="mm/d",
            aliases=["cperc"],
            min=0,
            max=12,
            default=0.1,
            mandatory=True,
        ),
        ParamSpec(
            name="threshold_fraction",
            unit="-",
            aliases=["cu_perc"],
            min=0,
            max=0.9,
            default=0.7,
            mandatory=False,
        ),
        # PREVAH's KWPER, from the soil hydraulic conductivity (usually per unit).
        ParamSpec(
            name="conductivity_factor",
            unit="-",
            aliases=["kwper"],
            min=0,
            max=10,
            default=1.0,
            mandatory=False,
        ),
        # Share of the unit percolating at the constant rate whatever the soil
        # moisture (PREVAH's built-up and rock surfaces; usually per unit).
        ParamSpec(
            name="constant_fraction",
            unit="-",
            aliases=["perc_const"],
            min=0,
            max=1,
            default=0.0,
            mandatory=False,
        ),
    ],
    # PREVAH canopy interception (Menzel asymptotic filling). The interception
    # capacity carries the 'ic' alias like the built-in canopy brick; in custom
    # structures with several canopies, set the brick 'alias_suffix' to keep it
    # globally unique.
    "interception:menzel": [
        ParamSpec(
            name="capacity",
            unit="mm",
            aliases=["ic"],
            min=0,
            max=10,
            default=2.0,
            mandatory=False,
        ),
    ],
    # Open-water (potential) evaporation with the PREVAH snow-albedo reduction and a
    # rate factor: Ea = min(et_factor * PET * (1 - albedo)/0.8, content/dt). Used for
    # canopy ET (registered separately with the canopy bricks) and for the PREVAH
    # wet-surface ET on a groundwater store. Process-prefixed aliases (ow_*) keep them
    # distinct from the et:prevah soil aliases.
    "et:open_water_prevah": [
        ParamSpec(
            name="albedo_land",
            unit="-",
            aliases=["ow_albedo_land"],
            min=0,
            max=0.4,
            default=0.2,
            mandatory=False,
        ),
        ParamSpec(
            name="et_factor",
            unit="-",
            aliases=["ow_et_factor"],
            min=0,
            max=1.5,
            default=1.0,
            mandatory=False,
        ),
    ],
    "et:wet_surface_prevah": [
        ParamSpec(
            name="albedo_land",
            unit="-",
            aliases=["wet_albedo_land"],
            min=0,
            max=0.4,
            default=0.2,
            mandatory=False,
        ),
        ParamSpec(
            name="et_factor",
            unit="-",
            aliases=["wet_et_factor"],
            min=0,
            max=1.5,
            default=1.0,
            mandatory=False,
        ),
    ],
    # PREVAH SLOWCOMP overflow of the fast baseflow store: the store fills
    # asymptotically toward max_content with its own baseflow time constant, and the
    # excess inflow overflows to the slow stores.
    "outflow:slowcomp": [
        ParamSpec(
            name="max_content",
            unit="mm",
            aliases=["slz1max"],
            min=0,
            max=1000,
            default=100.0,
            mandatory=False,
        ),
    ],
    # Fixed-ratio outflow split to two targets (PREVAH SLOWCOMP recharge split)
    "outflow:split": [
        ParamSpec(
            name="split_fraction",
            unit="-",
            aliases=[],
            min=0,
            max=1,
            default=0.8889,
            mandatory=False,
        ),
    ],
    # Socont quick flow
    "runoff:socont": [
        ParamSpec(
            name="beta",
            unit="m^(4/3)/s",
            aliases=["beta"],
            min=100,
            # The reservoir time constant scales with unit area / (beta sqrt(slope)):
            # large or flat units need a high beta to drain within the day.
            max=100000,
            # Below ~3000 beta shapes the hydrograph; above a threshold that grows
            # with unit area (and flatness) the reservoir empties within the day
            # and beta no longer matters. A linear search over [100, 1e5] would
            # spend nearly all draws on that plateau.
            scale="log",
            mandatory=True,
        )
    ],
    # Constant percolation
    "percolation:constant": [
        ParamSpec(
            name="percolation_rate",
            unit="mm/d",
            aliases=["percol"],
            min=0,
            max=10,
            mandatory=True,
        )
    ],
    # Percolation following the filling of the store: perc_max * (S / S_max)^exp
    "percolation:power_law": [
        ParamSpec(
            name="percolation_rate",
            unit="mm/d",
            aliases=["percol_max"],
            min=0,
            max=10,
            mandatory=True,
        ),
        ParamSpec(
            name="exponent",
            unit="-",
            aliases=["percol_exp"],
            min=0.5,
            max=5,
            default=1.0,
            mandatory=False,
        ),
    ],
    # Single-threshold snow/rain transition
    "transition:snow_rain:threshold": [
        ParamSpec(
            name="threshold",
            unit="°C",
            aliases=["prec_t"],
            min=-5,
            max=5,
            default=0,
            mandatory=False,
        ),
    ],
    # Snow/rain transition (pseudo-process)
    "transition:snow_rain:linear": [
        ParamSpec(
            name="transition_start",
            unit="°C",
            aliases=["prec_t_start"],
            min=-2,
            max=2,
            default=0,
            mandatory=False,
        ),
        ParamSpec(
            name="transition_end",
            unit="°C",
            aliases=["prec_t_end"],
            min=0,
            max=4,
            default=2,
            mandatory=False,
        ),
    ],
    # Precipitation correction factors (HBV RFCF/SFCF) applied at the snow/rain
    # splitter. Default 1.0 = no correction; optional (not mandatory).
    "correction:snow_rain": [
        # These correct gauge undercatch, which raises the measured amount and
        # is worse for snow: a few per cent for rain in summer, occasionally
        # over 40 % for snowfall at altitude (Sevruk 1985, and the MeteoSwiss
        # RhiresD product documentation). Hence +-30 % for rain and +-50 % for
        # snow. Both stay open below 1 because a calibrated factor also absorbs
        # the bias of the interpolation onto the catchment (PREVAH Ticino
        # calibrates 0.78).
        ParamSpec(
            name="rain_correction_factor",
            unit="-",
            aliases=["rain_correction_factor", "rain_corr_factor", "rfcf", "rcf"],
            min=0.7,
            max=1.3,
            default=1.0,
            mandatory=False,
        ),
        ParamSpec(
            name="snow_correction_factor",
            unit="-",
            aliases=["snow_correction_factor", "snow_corr_factor", "sfcf", "scf"],
            min=0.5,
            max=1.5,
            default=1.0,
            mandatory=False,
        ),
    ],
    # Rainfall correction factor for no-snow models (rain-only splitter).
    "correction:rain": [
        ParamSpec(
            name="rain_correction_factor",
            unit="-",
            aliases=["rain_correction_factor", "rain_corr_factor", "rfcf", "rcf"],
            min=0.7,
            max=1.3,
            default=1.0,
            mandatory=False,
        ),
    ],
    # Classic degree-day melt (snow + glacier unified specs)
    "melt:degree_day": [
        ParamSpec(
            name="degree_day_factor",
            unit="mm/d/°C",
            aliases=None,
            min=2,
            max=20,
            mandatory=True,
        ),
        ParamSpec(
            name="melting_temperature",
            unit="°C",
            aliases=None,
            min=0,
            max=5,
            default=0,
            mandatory=False,
        ),
    ],
    # Aspect-based degree-day melt
    "melt:degree_day_aspect": [
        ParamSpec(
            name="degree_day_factor_n",
            unit="mm/d/°C",
            aliases=None,
            min=1,
            max=20,
            mandatory=True,  # (snow 0-12, glacier 1-20)
        ),
        ParamSpec(
            name="degree_day_factor_s",
            unit="mm/d/°C",
            aliases=None,
            min=1,
            max=20,
            mandatory=True,  # (snow 2-12, glacier 5-20)
        ),
        ParamSpec(
            name="degree_day_factor_ew",
            unit="mm/d/°C",
            aliases=None,
            min=1,
            max=20,
            mandatory=True,  # (snow 2-12, glacier 5-20)
        ),
        ParamSpec(
            name="melting_temperature",
            unit="°C",
            aliases=None,
            min=0,
            max=5,
            default=0,
            mandatory=False,
        ),
    ],
    # CemaNeige snow melt process
    "melt:cemaneige": [
        ParamSpec(
            name="degree_day_factor",
            unit="mm/d/°C",
            aliases=None,
            min=1,
            max=10,
            mandatory=True,
        ),
        ParamSpec(
            name="cold_content_factor",
            unit="-",
            aliases=None,
            min=0,
            max=1,
            default=0.0,
            mandatory=False,
        ),
        ParamSpec(
            name="melting_temperature",
            unit="°C",
            aliases=None,
            min=0,
            max=5,
            default=0.0,
            mandatory=False,
        ),
        ParamSpec(
            name="mean_annual_snow",
            unit="mm",
            aliases=None,
            min=0,
            max=3000,
            mandatory=True,
        ),
    ],
    # Degree-day melt with a seasonal sine melt factor (PREVAH CRMFMIN/CRMFMAX)
    "melt:degree_day_seasonal": [
        ParamSpec(
            name="degree_day_factor_min",
            unit="mm/d/°C",
            aliases=["crmfmin"],
            min=0.5,
            max=6,
            mandatory=True,
        ),
        ParamSpec(
            name="degree_day_factor_max",
            unit="mm/d/°C",
            aliases=["crmfmax"],
            min=1.5,
            max=12,
            mandatory=True,
        ),
        ParamSpec(
            name="melting_temperature",
            unit="°C",
            aliases=None,
            min=-3,  # PREVAH calibrates a negative snowmelt threshold (T0)
            max=5,
            default=0,
            mandatory=False,
        ),
    ],
    # Temperature-index melt (Hock, 1999)
    "melt:temperature_index": [
        ParamSpec(
            name="melt_factor",
            unit="mm/d/°C",
            aliases=["hock_melt_factor"],
            # Strictly positive so that there is always some melt above the melting
            # temperature: with a zero factor and a small radiation term, the snow
            # piles up indefinitely (seen in calibrations reaching melt_factor ~ 0).
            min=0.5,
            max=12,
            mandatory=True,
        ),
        ParamSpec(
            name="radiation_coefficient",
            unit="m2/W*mm/d/°C",
            aliases=["hock_radiation_coefficient"],
            # Hock (1999) found 0.6-0.9e-3 on an hourly step (mm/h per W/m2 and
            # degree), i.e. ~0.015-0.02 at the daily step.
            min=0,
            max=0.05,
            mandatory=True,
        ),
        ParamSpec(
            name="melting_temperature",
            unit="°C",
            aliases=["hock_melting_temperature"],
            min=0,
            max=5,
            default=0,
            mandatory=False,
        ),
    ],
    # Constant-rate snow sublimation
    "sublimation:constant": [
        ParamSpec(
            name="sublimation_rate",
            unit="mm/d",
            aliases=["sublimation_rate"],
            min=0,
            max=2,
            default=0.1,
            mandatory=False,
        ),
    ],
    # PET-fraction snow sublimation (evapo-sublimation; Herrero & Polo, 2016)
    "sublimation:pet": [
        ParamSpec(
            name="sublimation_pet_factor",
            unit="-",
            aliases=["sublimation_pet_factor", "sublimation_factor"],
            min=0,
            max=1,
            default=0.2,
            mandatory=False,
        ),
    ],
    # PREVAH snow evaporation: at the albedo-reduced potential rate (no parameter; the
    # albedo comes from the snowpack's age-dependent snow albedo).
    "sublimation:prevah": [],
    # Snow/ice constant transformation (dynamic aliases per glacier snowpack)
    "transform:snow_ice_constant": [
        ParamSpec(
            name="snow_ice_transformation_rate",
            unit="mm/d",
            aliases=None,
            min=0,
            max=10,
            default=0.5,
            mandatory=True,
        ),
    ],
    # Snow/ice transformation based on SWAT
    "transform:snow_ice_swat": [
        ParamSpec(
            name="snow_ice_transformation_basal_acc_coeff",
            unit="-",
            aliases=None,
            min=0.001,
            max=0.006,
            default=0.0014,
            mandatory=False,
        ),
        ParamSpec(
            name="north_hemisphere",
            unit="-",
            aliases=None,
            min=0,
            max=1,
            default=1,
            mandatory=False,
        ),
    ],
    # HBV/PREVAH soil moisture recharge split (beta function). PREVAH calibrates
    # values below 1 (CBETA), so the lower bound admits them.
    "infiltration:hbv": [
        ParamSpec(
            name="beta",
            unit="-",
            aliases=["beta"],
            min=0.3,
            max=6,
            default=2.0,
            mandatory=True,
        ),
    ],
    # HBV actual evapotranspiration (limit LP as a fraction of FC)
    "et:hbv": [
        ParamSpec(
            name="lp",
            unit="-",
            aliases=["lp"],
            min=0.3,
            max=1,
            default=0.9,
            mandatory=True,
        ),
        ParamSpec(
            name="et_correction_factor",
            unit="-",
            aliases=["et_correction_factor", "et_corr_factor", "cevpf", "etcf"],
            min=0.5,
            max=2.0,
            default=1.0,
            mandatory=False,
        ),
    ],
    # PREVAH actual evapotranspiration: the HBV limitation with the PREVAH snow-albedo
    # reduction of the potential rate ((1 - albedo)/0.8, albedo interpolated between
    # albedo_land and albedo_snow by the unit's snow-covered fraction), and the choice
    # between the two branches of PREVAH's s_eta_soil (potential_fraction).
    "et:prevah": [
        ParamSpec(
            name="lp",
            unit="-",
            aliases=["lp"],
            min=0.3,
            max=1,
            default=0.9,
            mandatory=True,
        ),
        ParamSpec(
            name="et_correction_factor",
            unit="-",
            aliases=["et_correction_factor", "et_corr_factor", "cevpf", "etcf"],
            min=0.5,
            max=2.0,
            default=1.0,
            mandatory=False,
        ),
        ParamSpec(
            name="albedo_land",
            unit="-",
            aliases=["albedo_land"],
            min=0,
            max=0.4,
            default=0.2,
            mandatory=False,
        ),
        # Share of the unit evaporating at the potential rate whatever the soil
        # moisture (usually per unit). PREVAH takes that branch on its vegetated
        # covers when et_calc_method is 2 or 3; on the default branch, a zero
        # lp * fc means no ET at all rather than an unlimited rate.
        ParamSpec(
            name="potential_fraction",
            unit="-",
            aliases=["et_potential_fraction"],
            min=0,
            max=1,
            default=0.0,
            mandatory=False,
        ),
    ],
    # Power-law actual evapotranspiration (Ea = PET * (S/Smax)^exponent)
    "et:power_law": [
        ParamSpec(
            name="exponent",
            unit="-",
            aliases=["et_beta"],
            min=0.2,
            max=3.0,
            default=0.5,
            mandatory=True,
        ),
    ],
    # Exponential ET (Ea = PET * (1 - exp(-alpha * S/Smax)))
    "et:exponential": [
        ParamSpec(
            name="alpha",
            unit="-",
            aliases=["et_alpha"],
            min=0.5,
            max=10.0,
            default=2.0,
            mandatory=True,
        ),
    ],
    # HBV-96 non-linear upper zone runoff (Q0 = k * UZ^(1+alpha))
    "runoff:hbv": [
        ParamSpec(
            name="response_factor",
            unit="mm^(-alpha)/d",
            aliases=["k_uz"],
            min=0.0001,
            max=1,
            scale="log",
            mandatory=True,
        ),
        ParamSpec(
            name="alpha",
            unit="-",
            aliases=["alpha", "alfa"],
            min=0,
            max=2,  # beyond 2: so stiff that daily steps overshoot it
            default=1.0,
            mandatory=True,
        ),
    ],
    # HBV-96 capillary transport (upper zone -> soil moisture)
    "capillary:hbv": [
        ParamSpec(
            name="max_capillary_flux",
            unit="mm/d",
            aliases=["cflux"],
            min=0,
            max=3,
            default=0.0,
            mandatory=False,
        ),
    ],
    # Pure translation: the inflow leaves unchanged, a fixed duration later (the
    # translation element of PREVAH's glacier reservoirs, ITRTH, at most 24 h).
    "routing:delay": [
        ParamSpec(
            name="delay",
            unit="d",
            aliases=[],
            min=0,
            max=1,
            default=0.0,
            mandatory=False,
        ),
    ],
    # HBV triangular unit hydrograph (MAXBAS)
    "routing:hbv": [
        ParamSpec(
            name="maxbas",
            unit="d",
            aliases=["maxbas"],
            min=1,
            max=10,
            default=1.0,
            mandatory=True,
        ),
    ],
    # Snowpack liquid water refreezing (degree-day; HBV)
    "refreeze:degree_day": [
        ParamSpec(
            name="refreezing_factor",
            unit="-",
            aliases=["cfr"],
            min=0,
            max=0.1,
            default=0.05,
            mandatory=False,
        ),
    ],
    # Seasonal degree-day refreezing (PREVAH): own seasonal factor (CRMFMIN/CRMFMAX),
    # independent of the melt process — usable with melt:temperature_index.
    "refreeze:degree_day_seasonal": [
        ParamSpec(
            name="refreezing_factor",
            unit="-",
            aliases=["cfr"],
            min=0,
            max=0.1,
            default=0.05,
            mandatory=False,
        ),
        ParamSpec(
            name="degree_day_factor_min",
            unit="mm/d/°C",
            aliases=["cfr_ddf_min"],
            min=0,
            max=12,
            default=2.0,
            mandatory=False,
        ),
        ParamSpec(
            name="degree_day_factor_max",
            unit="mm/d/°C",
            aliases=["cfr_ddf_max"],
            min=0,
            max=12,
            default=6.0,
            mandatory=False,
        ),
        ParamSpec(
            name="melting_temperature",
            unit="°C",
            aliases=["cfr_melt_t"],
            min=-5,
            max=5,
            default=0,
            mandatory=False,
        ),
    ],
    # Snowpack liquid water holding capacity (HBV)
    "outflow:snow_holding": [
        ParamSpec(
            name="water_holding_capacity",
            unit="-",
            aliases=["cwh", "whc"],
            min=0,
            max=0.2,
            default=0.1,
            mandatory=False,
        ),
    ],
    # PREVAH snowpack liquid water release: holds cwh * SWE on cold days, but on melt
    # days (T > melting_temperature) the retention collapses to cwh * liquid,
    # draining ~(1 - cwh) of the store every melt day.
    "outflow:snow_holding_prevah": [
        ParamSpec(
            name="water_holding_capacity",
            unit="-",
            aliases=["cwh", "whc"],
            min=0,
            max=0.2,
            default=0.1,
            mandatory=False,
        ),
        ParamSpec(
            name="melting_temperature",
            unit="°C",
            aliases=["holding_melt_t"],
            min=-5,
            max=5,
            default=0,
            mandatory=False,
        ),
        ParamSpec(
            name="liquid_release_exponent",
            unit="-",
            aliases=["cexliq"],
            min=0,
            max=5,
            default=0.0,
            mandatory=False,
        ),
    ],
    # GR4J routing process (x2, x3, x4).
    "routing:gr4j": [
        ParamSpec(
            name="exchange_factor",
            unit="mm/d",
            aliases=["X2"],
            min=-10,
            max=5,
            default=0.0,
            mandatory=True,
        ),
        ParamSpec(
            name="routing_capacity",
            unit="mm",
            aliases=["X3"],
            min=1,
            max=500,
            scale="log",
            default=90.0,
            mandatory=True,
        ),
        ParamSpec(
            name="uh_base_time",
            unit="d",
            aliases=["X4"],
            min=0.5,
            max=4,
            default=1.7,
            mandatory=True,
        ),
    ],
    # GR6J routing process (x2, x3, x4, x5, x6).
    "routing:gr6j": [
        ParamSpec(
            name="exchange_factor",
            unit="mm/d",
            aliases=["X2"],
            min=-10,
            max=5,
            default=0.0,
            mandatory=True,
        ),
        ParamSpec(
            name="routing_capacity",
            unit="mm",
            aliases=["X3"],
            min=1,
            max=500,
            scale="log",
            default=90.0,
            mandatory=True,
        ),
        ParamSpec(
            name="uh_base_time",
            unit="d",
            aliases=["X4"],
            min=0.5,
            max=4,
            default=1.7,
            mandatory=True,
        ),
        ParamSpec(
            name="exchange_threshold",
            unit="-",
            aliases=["X5"],
            min=-2,
            max=2,
            default=0.0,
            mandatory=True,
        ),
        ParamSpec(
            name="exp_store_coeff",
            unit="mm",
            aliases=["X6"],
            min=0.05,
            max=20,
            scale="log",
            default=4.0,
            mandatory=True,
        ),
    ],
    # Snow redistribution processes
    "transport:snow_slide": [
        ParamSpec(
            name="coeff",
            unit="-",
            aliases=["snow_slide_coeff"],
            min=0,
            max=10000,
            default=3178.4,
            mandatory=False,
        ),
        ParamSpec(
            name="exp",
            unit="-",
            aliases=["snow_slide_exp"],
            min=-5,
            max=0,
            default=-1.998,
            mandatory=False,
        ),
        ParamSpec(
            name="min_slope",
            unit="°",
            aliases=["snow_slide_min_slope"],
            min=0,
            max=45,
            default=10,
            mandatory=False,
        ),
        ParamSpec(
            name="max_slope",
            unit="°",
            aliases=["snow_slide_max_slope"],
            min=45,
            max=90,
            default=75,
            mandatory=False,
        ),
        ParamSpec(
            name="min_snow_holding_depth",
            unit="mm",
            aliases=["snow_slide_min_snow_depth"],
            min=0,
            max=1000,
            # 5 cm SWE (Bernhardt & Schulz, 2010) as a snow depth (250 kg/m3).
            default=200,
            mandatory=False,
        ),
        ParamSpec(
            name="max_snow_depth",
            unit="mm",
            aliases=["snow_slide_max_snow_depth"],
            min=-1,
            max=50000,
            default=20000,
            mandatory=False,
        ),
    ],
    # Gravitational snow transport of wflow_sbm (Wflow.jl lateral_snow_transport!).
    "transport:snow_wflow": [
        ParamSpec(
            name="max_fraction",
            unit="-",
            aliases=["snow_wflow_max_fraction"],
            min=0,
            max=1,
            default=0.5,
            mandatory=False,
        ),
        ParamSpec(
            name="reference_slope",
            unit="°",
            aliases=["snow_wflow_reference_slope"],
            min=30,
            max=89,
            default=80,
            mandatory=False,
        ),
        ParamSpec(
            name="reference_swe",
            unit="mm",
            aliases=["snow_wflow_reference_swe"],
            min=100,
            max=20000,
            scale="log",
            default=10000,
            mandatory=False,
        ),
    ],
    "transport:snow_redistribution_frey": [
        ParamSpec(
            name="correction",
            unit="-",
            aliases=["snow_redist_frey_c"],
            min=0,
            max=10,
            default=1.0,
            mandatory=False,
        ),
        ParamSpec(
            name="snow_holding_capacity",
            unit="mm",
            aliases=["snow_redist_frey_holding_capacity"],
            min=0,
            max=5000,
            default=200,
            mandatory=False,
        ),
        ParamSpec(
            name="rho_max",
            unit="kg/m3",
            aliases=["snow_redist_frey_rho_max"],
            min=200,
            max=600,
            default=450,
            mandatory=False,
        ),
        ParamSpec(
            name="snow_density",
            unit="kg/m3",
            aliases=["snow_redist_frey_snow_density"],
            min=50,
            max=600,
            default=250,
            mandatory=False,
        ),
        ParamSpec(
            name="max_snow_depth",
            unit="mm",
            aliases=["snow_redist_frey_max_snow_depth"],
            min=-1,
            max=50000,
            default=20000,
            mandatory=False,
        ),
    ],
    "transport:snow_redistribution_frey_dynamic": [
        ParamSpec(
            name="correction",
            unit="-",
            aliases=["snow_redist_frey_dyn_c"],
            min=0,
            max=10,
            default=1.0,
            mandatory=False,
        ),
        ParamSpec(
            name="snow_holding_capacity",
            unit="mm",
            aliases=["snow_redist_frey_dyn_holding_capacity"],
            min=0,
            max=5000,
            default=200,
            mandatory=False,
        ),
        ParamSpec(
            name="rho_max",
            unit="kg/m3",
            aliases=["snow_redist_frey_dyn_rho_max"],
            min=200,
            max=600,
            default=450,
            mandatory=False,
        ),
        ParamSpec(
            name="rho_min",
            unit="kg/m3",
            aliases=["snow_redist_frey_dyn_rho_min"],
            min=50,
            max=300,
            default=100,
            mandatory=False,
        ),
        ParamSpec(
            name="rho_fresh_max",
            unit="kg/m3",
            aliases=["snow_redist_frey_dyn_rho_fresh_max"],
            min=100,
            max=500,
            default=300,
            mandatory=False,
        ),
        ParamSpec(
            name="rho_settling",
            unit="1/day",
            aliases=["snow_redist_frey_dyn_rho_settling"],
            min=0,
            max=1,
            default=0.1,
            mandatory=False,
        ),
        ParamSpec(
            name="rho_scale",
            unit="-",
            aliases=["snow_redist_frey_dyn_rho_scale"],
            min=0.1,
            max=10,
            scale="log",
            default=1.2,
            mandatory=False,
        ),
        ParamSpec(
            name="t_scale",
            unit="°C",
            aliases=["snow_redist_frey_dyn_t_scale"],
            min=-5,
            max=5,
            default=1.0,
            mandatory=False,
        ),
        ParamSpec(
            name="max_snow_depth",
            unit="mm",
            aliases=["snow_redist_frey_dyn_max_snow_depth"],
            min=-1,
            max=50000,
            default=20000,
            mandatory=False,
        ),
    ],
}

BRICK_PARAM_SPECS: dict[str, ParamSpec] = {
    # Storage capacity of a brick. The lower bound is not cosmetic: where a brick
    # drains by evapotranspiration the rate is scaled by the filling ratio
    # (ET = PET * (content / capacity) ** exponent), which is undefined at zero. It
    # stays small because thin soils are real - PREVAH forces 3 mm on its rock
    # hydrotopes and 0.1 mm on the ice ones - so only zero is excluded.
    # The upper bound stays generous because capacity means different things per
    # model - GR4J's production store X1 is a conceptual reservoir that calibrates
    # well above 1000 mm - so a model whose ET uses that filling ratio tightens it
    # itself through 'parameter_ranges' (see Socont), rather than every brick in
    # every model paying for one model's failure mode.
    "capacity": ParamSpec(
        name="capacity",
        unit="mm",
        aliases=[],
        min=0.1,
        max=3000,
        mandatory=True,
        scale="log",
    ),
}


# -----------------------------------------------------------------------------
# Validation & helper utilities for parameter specs
# -----------------------------------------------------------------------------
def _as_alias_list(aliases: str | list[str] | None) -> list[str]:
    """Aliases as a new list (a single alias may be given as a string)."""
    if aliases is None:
        return []
    if isinstance(aliases, str):
        return [aliases]
    return list(aliases)


def _copy_value(value: float | list[float] | None) -> float | list[float] | None:
    """A copy of a list value, so two fields never share (and co-mutate) a list."""
    return list(value) if isinstance(value, list) else value


def _is_scalar_bound(bound: float | list[float] | None) -> bool:
    """Whether a range bound is a defined number (not None, NaN or a list)."""
    if bound is None or isinstance(bound, list):
        return False
    return not math.isnan(float(bound))


def _has_snow(options: dict) -> bool:
    """Whether the model options configure a snow routine.

    An explicit ``with_snow: False`` wins over the presence of a snow melt
    process, as in the structure generation (Model._set_structure_basics):
    the precipitation then all goes to the rain splitter, with no snowpack.
    """
    if options.get("with_snow") is False:
        return False
    return (
        options.get("snow_rain_process") is not None
        or options.get("snow_melt_process") is not None
    )


def validate_process_param_specs(specs: dict[str, list[ParamSpec]] | None = None):
    """Validate static process parameter specs.

    Checks:
    - No duplicate (process, parameter name) pairs.
    Alias duplication across different processes is allowed because processes
    (e.g., alternative melt formulations) are mutually exclusive at runtime
    and runtime registration still enforces global alias uniqueness.
    """
    if specs is None:
        specs = PROCESS_PARAM_SPECS

    seen_pairs: set[tuple[str, str]] = set()
    for proc, spec_list in specs.items():
        for spec in spec_list:
            pair = (proc, spec.name)
            if pair in seen_pairs:
                raise ConfigurationError(
                    f'Duplicate parameter name "{spec.name}" in process "{proc}".',
                    item_name=spec.name,
                    reason="Duplicate definition",
                )
            seen_pairs.add(pair)


def get_process_param_specs() -> dict[str, list[dict]]:
    """Return a JSON-serializable snapshot of the process parameter specs."""
    catalog: dict[str, list[dict]] = {}
    for proc, spec_list in PROCESS_PARAM_SPECS.items():
        catalog[proc] = [spec.to_kwargs() for spec in spec_list]
    return catalog


class ParameterSet:
    """Class for the parameter sets"""

    def __init__(self) -> None:
        """
        Initialize a ParameterSet instance.

        Sets up empty containers for parameters, constraints, and the list of
        parameters to assess during calibration.
        """
        # The parameters, in definition order. The internal bookkeeping below refers
        # to a parameter by its position in this list.
        self._parameters: list[Parameter] = []
        # Lower-cased alias or 'component:name' -> position in _parameters. The
        # lookup is case-insensitive; on a clash the first definition wins.
        self._lookup: dict[str, int] = {}
        self.constraints: list[list[str]] = []
        self._allow_changing: list[str] = []
        #: Parameters that follow another one, as {dependent: (driver, factor)}:
        #: the dependent always takes the driver's value times the factor, a
        #: constant or the value of another parameter (by name).
        self._links: dict[str, tuple[str, float | str]] = {}
        #: The dependents whose out-of-range values reject the parameter set
        #: (see link_parameter's out_of_range) instead of being an error.
        self._rejecting_links: set[str] = set()
        # Monthly-varying parameters: position -> 12 monthly values (Jan..Dec).
        # The scalar 'value' still holds the annual mean as a baseline.
        self._monthly_values: dict[int, list[float]] = {}
        # Spatial (per-unit) parameters: position -> hydro-unit property name.
        # The scalar 'value' is kept as a fallback for units lacking the property.
        self._spatial: dict[int, str] = {}
        # Spatial and monthly parameters: position -> the 12 hydro-unit property
        # names (Jan..Dec). Each unit follows its own monthly series.
        self._spatial_monthly: dict[int, list[str]] = {}

    def __iter__(self) -> Iterator[Parameter]:
        """Iterate over the parameters (model and data ones), in definition order."""
        return iter(self._parameters)

    @property
    def parameters(self) -> pd.DataFrame:
        """
        A table of the parameters, one row per parameter (read-only snapshot).

        Kept for inspection and backward compatibility: the table is rebuilt on
        each access, so editing it does not change the parameter set. Use the
        setters (``set_values``, ``change_range``, ...) or :meth:`get_parameter`.
        """
        return self.to_dataframe()

    def to_dataframe(self) -> pd.DataFrame:
        """
        Return the parameters as a DataFrame, one row per parameter.

        The columns are the fields of :class:`Parameter`. The table is a copy:
        editing it does not change the parameter set.

        Returns
        -------
        pd.DataFrame
            The parameter table.
        """
        rows = []
        for param in self._parameters:
            row = {}
            for key in PARAMETER_FIELDS:
                value = getattr(param, key)
                # Copy the lists so editing the table leaves the set untouched.
                row[key] = list(value) if isinstance(value, list) else value
            rows.append(row)
        return pd.DataFrame(rows, columns=list(PARAMETER_FIELDS), dtype=object)

    def get_parameter(self, name: str) -> Parameter:
        """
        Return a parameter by name or alias.

        The returned object is the one held by the set: read its fields freely,
        but change them through the setters of the set, which check the values.

        Parameters
        ----------
        name
            The parameter name with its component (e.g. 'slow_reservoir:capacity')
            or one of its aliases (case-insensitive).

        Returns
        -------
        Parameter
            The parameter.
        """
        return self._parameters[self._get_parameter_index(name)]

    @property
    def allow_changing(self) -> list[str]:
        """
        Get the list of parameters to assess during calibration.

        Returns
        -------
        list[str]
            List of parameter names that are allowed to change.
        """
        return self._allow_changing

    @allow_changing.setter
    def allow_changing(self, allow_changing: list[str]) -> None:
        """
        Set the list of parameters to assess.

        Parameters
        ----------
        allow_changing
            A list of parameters to assess. Only the parameters in this list will be
            changed. If a parameter is related to data forcing, the spatialization
            will be performed again.
        """
        tied = [name for name in allow_changing if self._is_linked(name)]
        if tied:
            raise ConfigurationError(
                f"Parameter(s) {', '.join(tied)} follow another parameter and "
                "cannot be calibrated; calibrate the one they follow instead.",
                item_name="allow_changing",
                reason="Linked parameter cannot be free",
            )
        self._allow_changing = allow_changing

    def _is_linked(self, name: str) -> bool:
        """Whether this parameter (by any alias) mirrors another one."""
        if not self._links:
            return False
        index = self._get_parameter_index(name)
        return any(
            self._get_parameter_index(dependent) == index for dependent in self._links
        )

    def link_parameter(
        self,
        dependent: str,
        driver: str,
        factor: float | str = 1.0,
        out_of_range: str = "error",
    ) -> None:
        """Make one parameter always take the value of another (times a factor).

        Used to collapse two parameters into one degree of freedom - for example
        forcing the rain and snow correction factors to share a single value, so
        the model applies one bulk precipitation correction instead of two
        independent ones, or tying a storage coefficient to a fixed fraction of
        another (PREVAH's k_gw3 = k_gw1 / 9). The dependent is then no longer free:
        it is excluded from the calibrated vector and updated whenever values are
        set.

        The factor can also be another parameter, which is then calibrated in the
        dependent's place: the dependent keeps a fixed relation to the driver
        without being tied to it. For example, a snow correction factor at least
        as large as the rain one, with every draw of a calibration valid::

            parameter_set.add_auxiliary_parameter("snow_rain_ratio", 1.1, 1.0, 1.5)
            parameter_set.link_parameter(
                "snow_corr_factor", "rain_corr_factor", factor="snow_rain_ratio"
            )

        Parameters
        ----------
        dependent
            The parameter that follows (by name or alias).
        driver
            The parameter it follows.
        factor
            The dependent takes the driver's value multiplied by this factor
            (default 1: the same value): a strictly positive constant, or the name
            of a parameter with a strictly positive range (typically one added
            with :meth:`add_auxiliary_parameter`).
        out_of_range
            What a value of the dependent outside its range means. 'error'
            (default): the ranges must be such that it cannot happen, which is
            checked here. 'reject': the ranges only need to overlap, and a set
            whose dependent falls outside its range is rejected by the
            calibration like one breaking a constraint (no model run), e.g. a
            snow correction factor capped at 1.5 while the rain factor (up to 1.3)
            times the ratio (up to 1.5) could exceed it. Setting such values with
            a range check (``set_values``) raises.
        """
        if out_of_range not in ("error", "reject"):
            raise ConfigurationError(
                f"out_of_range must be 'error' or 'reject' (got {out_of_range!r}).",
                item_name=dependent,
                item_value=out_of_range,
                reason="Invalid link option",
            )
        dependent_index = self._get_parameter_index(dependent)
        driver_index = self._get_parameter_index(driver)
        if dependent_index == driver_index:
            raise ConfigurationError(
                f"'{dependent}' cannot follow itself.",
                item_name=dependent,
                reason="Self-referencing link",
            )
        if self._is_linked(driver):
            raise ConfigurationError(
                f"'{driver}' already follows another parameter; chained links "
                "are not supported.",
                item_name=driver,
                reason="Chained link",
            )
        if isinstance(factor, str):
            factor_range = self._check_factor_parameter(dependent, driver, factor)
            scaled = f" times '{factor}'"
        else:
            if not np.isfinite(factor) or factor <= 0:
                raise ConfigurationError(
                    f"The factor linking '{dependent}' to '{driver}' must be "
                    f"strictly positive (got {factor}).",
                    item_name=dependent,
                    item_value=factor,
                    reason="Invalid link factor",
                )
            factor = float(factor)
            factor_range = (factor, factor)
            scaled = "" if factor == 1 else f" times {factor:g}"
        # Every value the driver can take must suit the dependent too: otherwise
        # setting the driver fails part-way through a calibration, on the first
        # value the dependent cannot take.
        driver_param = self._parameters[driver_index]
        dependent_param = self._parameters[dependent_index]
        bounds = [
            driver_param.min,
            driver_param.max,
            dependent_param.min,
            dependent_param.max,
        ]
        # List-valued ranges are not compared (no list parameter is linked).
        if all(_is_scalar_bound(b) for b in bounds):
            # The factor is positive: the extremes are among the corner products.
            products = [
                d * f
                for d in (driver_param.min, driver_param.max)
                for f in factor_range
            ]
            low, high = min(products), max(products)
            if out_of_range == "reject":
                outside = high < dependent_param.min or low > dependent_param.max
            else:
                outside = low < dependent_param.min or high > dependent_param.max
            if outside:
                raise ConfigurationError(
                    f"'{dependent}' cannot follow '{driver}'{scaled}: the range of "
                    f"'{driver}'{scaled} [{low:g}, {high:g}] is not within that of "
                    f"'{dependent}' [{dependent_param.min:g}, "
                    f"{dependent_param.max:g}]. Narrow the range of '{driver}' "
                    "(or of the factor), e.g. in the 'parameters' section of the "
                    "project file, to the values both can take.",
                    item_name=dependent,
                    reason="Incompatible ranges",
                )
        # Replace any earlier link of the same parameter, whatever alias it used.
        self._remove_link(dependent_index)
        self._links[dependent] = (driver, factor)
        if out_of_range == "reject":
            self._rejecting_links.add(dependent)
        self._apply_links(check_range=out_of_range == "error")

    def _check_factor_parameter(
        self, dependent: str, driver: str, factor: str
    ) -> tuple[float, float]:
        """Check a parameter used as a link factor; return its range."""
        factor_index = self._get_parameter_index(factor)
        if factor_index in (
            self._get_parameter_index(dependent),
            self._get_parameter_index(driver),
        ):
            raise ConfigurationError(
                f"The factor linking '{dependent}' to '{driver}' cannot be one of "
                "the two parameters.",
                item_name=factor,
                reason="Self-referencing link",
            )
        if self._is_linked(factor):
            raise ConfigurationError(
                f"The factor '{factor}' follows another parameter; chained links "
                "are not supported.",
                item_name=factor,
                reason="Chained link",
            )
        param = self._parameters[factor_index]
        if not (_is_scalar_bound(param.min) and _is_scalar_bound(param.max)):
            raise ConfigurationError(
                f"The factor '{factor}' needs a scalar range (min and max).",
                item_name=factor,
                reason="Invalid link factor",
            )
        if param.min <= 0:
            raise ConfigurationError(
                f"The factor '{factor}' must have a strictly positive range "
                f"(got [{param.min:g}, {param.max:g}]).",
                item_name=factor,
                reason="Invalid link factor",
            )
        return float(param.min), float(param.max)

    def unlink_parameter(self, dependent: str) -> None:
        """Make a parameter that follows another one free again.

        It keeps its current value and can then be set and calibrated on its own.
        Does nothing if the parameter follows no other one.

        Parameters
        ----------
        dependent
            The parameter that follows another one (by name or alias).
        """
        self._remove_link(self._get_parameter_index(dependent))

    def get_link(self, name: str) -> tuple[str, float | str] | None:
        """The parameter this one follows, and the factor, or None if it is free.

        The factor is a constant, or the name of the parameter giving it.

        Parameters
        ----------
        name
            The parameter name or one of its aliases.

        Returns
        -------
        tuple[str, float | str] | None
            ``(driver, factor)`` if the parameter follows another one, else None.
        """
        index = self._get_parameter_index(name)
        for dependent, link in self._links.items():
            if self._get_parameter_index(dependent) == index:
                return link
        return None

    def _remove_link(self, dependent_index: int) -> None:
        """Drop the link of the parameter at this index, under whichever alias."""
        for key in list(self._links):
            if self._get_parameter_index(key) == dependent_index:
                del self._links[key]
                self._rejecting_links.discard(key)

    def _apply_links(self, check_range: bool = True) -> None:
        """Set each linked parameter to its driver's value times the factor.

        A dependent outside its range is an error, except for the links that
        reject the set (``out_of_range='reject'``) when ``check_range`` is False:
        the value is kept, and :meth:`range_satisfied` reports the set.
        """
        for dependent, (driver, factor) in self._links.items():
            value = self.get(driver)
            if isinstance(factor, str):
                factor = self.get(factor)
                if factor is None:
                    continue
            if value is None:
                continue
            if factor != 1:
                if isinstance(value, list):
                    value = [v * factor for v in value]
                else:
                    value = value * factor
            index = self._get_parameter_index(dependent)
            # The two may not share a range; a driver value the dependent cannot
            # take is a configuration error, not something to silently clip.
            if check_range or dependent not in self._rejecting_links:
                self._check_value_range(index, dependent, value, allow_adapt=False)
            self._parameters[index].value = value

    def define_parameter(
        self,
        component: str,
        name: str,
        unit: str | None = None,
        aliases: str | list[str] | None = None,
        min_val: float | list[float] | None = None,
        max_val: float | list[float] | None = None,
        default: float | list[float] | None = None,
        mandatory: bool = True,
        scale: str = "linear",
    ) -> None:
        """
        Define a parameter by setting its properties.

        Parameters
        ----------
        component
            The component (brick) name to which the parameter refer (e.g., snowpack,
            glacier, surface_runoff). It can be a string of a list of components when
            the parameter is shared between components (e.g., melt_factor in the
            temperature index method).
        name
            The name of the parameter in the C++ code of hydrobricks (e.g.,
            degree_day_factor, response_factor).
        unit
            The unit of the parameter.
        aliases
            Aliases to the parameter name, such as names used in other implementations
            (e.g., kgl, an). Aliases must be unique.
        min_val
            Minimum value allowed for the parameter.
        max_val
            Maximum value allowed for the parameter.
        default
            The parameter default value.
        mandatory
            If the parameter needs to be defined or if it can silently use the
            default value.
        scale
            The space the parameter is sampled and calibrated in: 'linear', 'log'
            or 'asinh' (see :class:`ParamSpec`). A log scale needs a positive
            range; a list-valued or non-positive range falls back to 'linear' (a
            spec's range overridden down to 0, e.g. the canopy capacity).
        """
        value = None
        if not mandatory and default is not None:
            value = _copy_value(default)

        aliases = _as_alias_list(aliases)
        self._check_aliases_uniqueness(aliases)
        self._check_min_max_consistency(min_val, max_val)
        transform = ParameterTransform.for_scale(scale)
        if transform is not None and not self._scale_fits(scale, min_val):
            transform = None

        self._add(
            Parameter(
                component=component,
                name=name,
                unit=unit,
                aliases=aliases,
                value=value,
                min=min_val,
                max=max_val,
                default=default,
                mandatory=mandatory,
                transform=transform,
            )
        )

    def _add(self, param: Parameter) -> None:
        """Append a parameter and register its names for the lookup."""
        index = len(self._parameters)
        self._parameters.append(param)
        self._lookup.setdefault(param.full_name.lower(), index)
        for alias in param.aliases:
            self._lookup.setdefault(alias.lower(), index)

    def add_aliases(self, parameter_name: str, aliases: list[str] | str) -> None:
        """
        Add aliases to a parameter.

        Parameters
        ----------
        parameter_name
            The name of the parameter with the related component (e.g.,
            snowpack:degree_day_factor).
        aliases
            Aliases to the parameter name, such as names used in other implementations
            (e.g., kgl, an). Aliases must be unique.
        """
        aliases = _as_alias_list(aliases)
        index = self._get_parameter_index(parameter_name)
        param = self._parameters[index]
        param.aliases = param.aliases + aliases
        for alias in aliases:
            self._lookup.setdefault(alias.lower(), index)

    def change_range(
        self,
        parameter: str,
        min_val: float | None = None,
        max_val: float | None = None,
    ) -> None:
        """
        Change the value range of a parameter.

        Only the bounds that are provided are changed; passing ``None`` (the
        default) leaves that bound untouched. This allows raising a lower bound
        without having to restate the maximum.

        Parameters
        ----------
        parameter
            Name (or alias) of the parameter
        min_val
            New minimum value, or None to keep the current minimum.
        max_val
            New maximum value, or None to keep the current maximum.

        Raises
        ------
        ConfigurationError
            If the parameter is on a log scale and the new minimum is not positive
            (change its scale first with :meth:`set_scale`).
        """
        index = self._get_parameter_index(parameter)
        if min_val is not None:
            transform = self._get_transform(index)
            if (
                transform is not None
                and transform.scale == "log"
                and not self._scale_fits("log", min_val)
            ):
                raise ConfigurationError(
                    f"The parameter '{parameter}' is calibrated on a log scale, "
                    f"which needs a positive minimum (got {min_val}). Set its "
                    f"scale to 'linear' first (set_scale, or 'calibration.scale' "
                    f"in a project file).",
                    item_name=parameter,
                    item_value=min_val,
                    reason="Range incompatible with the scale",
                )
            self._parameters[index].min = min_val
        if max_val is not None:
            self._parameters[index].max = max_val

    def set_transform(
        self,
        parameter: str,
        to_transformed: Callable[[float], float],
        to_real: Callable[[float], float],
        scale: str = "custom",
    ) -> None:
        """
        Attach a transform between the real and transformed values of a parameter.

        The real value (used by the C++ engine and stored in the parameter set) and
        the transformed value (used for optimisation or to express the parameter in
        its original formulation) are related by the two provided functions. Either
        representation can be set; the other is derived. Both functions must be
        monotonic.

        Parameters
        ----------
        parameter
            Name (or alias) of the parameter.
        to_transformed
            Function mapping the real value to the transformed value.
        to_real
            Function mapping the transformed value back to the real value.
        scale
            The kind of transform, for reporting: 'log' or 'asinh' when it is one
            of them up to a constant (e.g. log(k / 24)), otherwise 'custom'.

        Raises
        ------
        ConfigurationError
            If the parameter is list-valued (transforms are not supported for lists).
        """
        param = self.get_parameter(parameter)
        if isinstance(param.min, list) or isinstance(param.value, list):
            raise ConfigurationError(
                "Transforms on list-valued parameters are not supported.",
                item_name=parameter,
                reason="Unsupported parameter type",
            )
        param.transform = ParameterTransform(to_transformed, to_real, scale=scale)

    def set_scale(self, parameter: str, scale: str) -> None:
        """
        Set the space a parameter is sampled and calibrated in.

        Replaces any transform the parameter has (its default scale, or a model's
        own transform) by the one of the named scale.

        Parameters
        ----------
        parameter
            Name (or alias) of the parameter.
        scale
            'linear', 'log' (needs a positive minimum) or 'asinh'.

        Raises
        ------
        ConfigurationError
            If the scale is unknown, does not fit the parameter's range, or the
            parameter is list-valued.
        """
        transform = ParameterTransform.for_scale(scale)
        param = self.get_parameter(parameter)
        if transform is None:
            param.transform = None
            return
        if not self._scale_fits(scale, param.min):
            raise ConfigurationError(
                f"A {scale} scale does not fit the range of '{parameter}' (minimum "
                f"{param.min}).",
                item_name=parameter,
                item_value=scale,
                reason="Scale incompatible with the range",
            )
        self.set_transform(
            parameter, transform.to_transformed, transform.to_real, scale=scale
        )

    def get_scale(self, name: str) -> str:
        """
        The space a parameter is sampled and calibrated in.

        Returns
        -------
        str
            'linear' (no transform), 'log', 'asinh', or 'custom' for a model's
            own transform of another kind.
        """
        transform = self.get_transform(name)
        return "linear" if transform is None else transform.scale

    @staticmethod
    def _scale_fits(scale: str, min_val: float | list[float] | None) -> bool:
        """Whether a scale can apply to a parameter of this minimum."""
        if scale != "log":
            return not isinstance(min_val, list)
        return (
            min_val is not None and not isinstance(min_val, list) and float(min_val) > 0
        )

    def set_prior(self, parameter: str, prior: spotpy.parameter) -> None:
        """
        Set a prior distribution for a parameter.

        Assigns a prior probability distribution to a parameter for use in Bayesian
        calibration methods.

        Parameters
        ----------
        parameter
            Name (or alias) of the parameter
        prior
            The prior distribution (instance of spotpy.parameter)

        Raises
        ------
        ImportError
            If spotpy is not installed.
        """
        if not HAS_SPOTPY:
            raise DependencyError(
                "spotpy is required for parameter distributions.",
                package_name="spotpy",
                operation="ParameterSet.set_prior",
                install_command="pip install spotpy",
            )

        param = self.get_parameter(parameter)
        prior.name = parameter
        param.prior = prior

    def list_constraints(self) -> None:
        """
        List the constraints currently defined.

        Prints all defined parameter constraints to the console.
        """
        for constraint in self.constraints:
            print(" ".join(constraint))

    def define_constraint(
        self, parameter_1: str, operator: str, parameter_2: str
    ) -> None:
        """
        Defines a constraint between 2 parameters (e.g., paramA > paramB)

        Parameters
        ----------
        parameter_1
            The name of the first parameter.
        operator
            The operator (e.g. '<=').
        parameter_2
            The name of the second parameter.

        Examples
        --------
        parameter_set.define_constraint('paramA', '>=', 'paramB')
        """
        constraint = [parameter_1, operator, parameter_2]
        self.constraints.append(constraint)

    def remove_constraint(
        self, parameter_1: str, operator: str, parameter_2: str
    ) -> None:
        """
        Removes a constraint between 2 parameters (e.g., paramA > paramB)

        Parameters
        ----------
        parameter_1
            The name of the first parameter.
        operator
            The operator (e.g. '<=').
        parameter_2
            The name of the second parameter.

        Examples
        --------
        parameter_set.remove_constraint('paramA', '>=', 'paramB')
        """
        for i, constraint in enumerate(self.constraints):
            if (
                parameter_1 == constraint[0]
                and operator == constraint[1]
                and parameter_2 == constraint[2]
            ):
                del self.constraints[i]
                return

    def constraints_satisfied(self) -> bool:
        """
        Check if the constraints between parameters are satisfied.

        Returns
        -------
        bool
            True if constraints are satisfied, False otherwise.
        """
        for constraint in self.constraints:
            # Ignore constraints involving unused parameters
            if not self.has(constraint[0]) or not self.has(constraint[2]):
                continue

            val_1 = self.get(constraint[0])
            operator = constraint[1]
            val_2 = self.get(constraint[2])

            if isinstance(val_1, list) or isinstance(val_2, list):
                raise ConfigurationError(
                    "Constraints involving list parameters are not yet implemented.",
                    reason="Feature not yet implemented",
                )

            if operator in [">", "gt"]:
                if val_1 <= val_2:
                    return False
            elif operator in [">=", "ge"]:
                if val_1 < val_2:
                    return False
            elif operator in ["<", "lt"]:
                if val_1 >= val_2:
                    return False
            elif operator in ["<=", "le"]:
                if val_1 > val_2:
                    return False

        return True

    def range_satisfied(self) -> bool:
        """
        Check if the parameter value ranges are satisfied.

        Returns
        -------
        bool
            True if ranges are satisfied, False otherwise.
        """
        for param in self._parameters:
            min_val = param.min
            max_val = param.max
            value = param.value

            if value is None:
                return False

            if not isinstance(min_val, list):
                if max_val is not None and value > max_val:
                    return False
                if min_val is not None and value < min_val:
                    return False
            else:
                assert isinstance(max_val, list)
                assert isinstance(value, list)
                for min_v, max_v, val in zip(min_val, max_val, value):
                    if max_v is not None and val > max_v:
                        return False
                    if min_v is not None and val < min_v:
                        return False

        return True

    def set_values(
        self,
        values: dict,
        check_range: bool = True,
        allow_adapt: bool = False,
        transformed: bool = False,
    ) -> None:
        """
        Set the parameter values.

        Parameters
        ----------
        values
            The values must be provided as a dictionary with the parameter name with the
            related component or one of its aliases as the key.
            Example: {'k': 32, 'A': 300} or {'slow_reservoir:capacity': 300}
        check_range
            Check that the parameter value falls into the allowed range.
        allow_adapt
            Allow the parameter values to be adapted to enforce defined constraints
            (e.g.: min, max).
        transformed
            If True, the provided values are in transformed space and are mapped back
            to the real value (using each parameter's transform) before being stored.
            Parameters without a transform are treated as real values. The range check
            and storage always operate on the real value.
        """
        for key in values:
            index = self._get_parameter_index(key)
            value = values[key]
            if transformed:
                transform = self._get_transform(index)
                if transform is not None:
                    value = transform.to_real(value)
            if check_range:
                value = self._check_value_range(
                    index, key, value, allow_adapt=allow_adapt
                )
            self._parameters[index].value = value

        # A linked parameter follows its driver on every assignment, so the
        # constraint and range checks that follow see the value the model runs.
        self._apply_links(check_range=check_range)

        if self._links:
            self._warn_overridden_links(values)

    def _warn_overridden_links(self, values: dict) -> None:
        """Warn when a value given to a linked parameter was replaced by the link."""
        for key, given in values.items():
            link = self.get_link(key)
            if link is None or isinstance(given, list):
                continue
            kept = self.get(key)
            if kept is None or np.isclose(kept, given, rtol=1e-4, atol=0):
                continue
            driver, factor = link
            if isinstance(factor, str):
                relation = f"'{driver}' x '{factor}'"
            elif factor == 1:
                relation = f"'{driver}'"
            else:
                relation = f"'{driver}' x {factor:g}"
            logger.warning(
                "The value %g given to '%s' is ignored: it follows %s (now %g). "
                "Use unlink_parameter('%s') to set it freely.",
                given,
                key,
                relation,
                kept,
                key,
            )

    def set_monthly_values(
        self,
        name: str,
        values: list[float],
        check_range: bool = True,
        allow_adapt: bool = False,
    ) -> None:
        """
        Set 12 monthly values for a parameter (time-varying over the calendar year).

        The parameter value then follows the calendar month during the simulation
        (e.g. a monthly canopy interception capacity). The scalar value is set to the
        annual mean as a baseline (used before the first monthly update and by the
        parameter-validity check).

        Parameters
        ----------
        name
            The parameter name or one of its aliases.
        values
            The 12 monthly values, from January to December.
        check_range
            Check that each monthly value falls into the allowed range.
        allow_adapt
            Allow the monthly values to be clipped to the allowed range.
        """
        if len(values) != 12:
            raise ConfigurationError(
                f'Monthly values for "{name}" must have 12 entries (got '
                f"{len(values)}).",
                item_name=name,
                item_value=len(values),
                reason="Expected 12 monthly values",
            )

        index = self._get_parameter_index(name)
        self._check_not_spatial(index, name)
        checked = list(values)
        if check_range:
            checked = [
                self._check_value_range(index, name, float(v), allow_adapt=allow_adapt)
                for v in checked
            ]

        self._monthly_values[index] = checked
        # Keep the scalar value as the annual mean so validity checks pass and any
        # non-monthly consumer still sees a sensible value.
        self._parameters[index].value = sum(checked) / 12.0

    def get_monthly_parameters(self) -> list[tuple[str, str, list[float]]]:
        """
        Return the monthly-varying model parameters.

        Returns
        -------
        A list of ``(component, name, values)`` tuples (one per monthly parameter),
        used to push the monthly values to the model settings. Data parameters are
        excluded.
        """
        monthly = []
        for index, values in self._monthly_values.items():
            param = self._parameters[index]
            if param.is_data:
                continue
            monthly.append((param.component, param.name, values))
        return monthly

    def set_spatial(self, name: str, property_name: str) -> None:
        """
        Make a parameter spatial: each hydro unit uses its own value from a property.

        The per-unit values are taken from the hydro-unit property ``property_name``
        (added via ``HydroUnits.add_property``), giving each unit its own value for this
        parameter (e.g. a per-unit field capacity from soil data). The scalar value set
        via ``set_values`` is kept as a fallback for units lacking the property, so it
        must still be defined.

        Parameters
        ----------
        name
            The parameter name or one of its aliases.
        property_name
            The name of the hydro-unit property holding the per-unit values.
        """
        index = self._get_parameter_index(name)
        if index in self._monthly_values:
            raise ConfigurationError(
                f'The parameter "{name}" already has monthly values and cannot '
                f"also be spatial: the per-unit value takes precedence over the "
                f"shared one that the monthly update writes, so the monthly "
                f"variation would be silently lost. Use set_spatial_monthly() to "
                f"give each unit its own monthly series.",
                item_name=name,
                item_value=property_name,
                reason="Parameter is already monthly",
            )
        self._spatial.pop(index, None)
        self._spatial_monthly.pop(index, None)
        self._spatial[index] = property_name

    def set_spatial_monthly(self, name: str, property_names: list[str]) -> None:
        """
        Make a parameter spatial and monthly: each unit gets its own monthly series.

        Each hydro unit uses its own value for every calendar month, taken from 12
        hydro-unit properties (added via ``HydroUnits.add_property``), January first.
        This is the combination of ``set_spatial`` and ``set_monthly_values``, for a
        parameter that varies both in space and through the year — PREVAH's soil
        moisture capacity, for instance, which combines a per-unit soil map with a
        rooting depth that depends on the cover class and the month.

        The per-unit values are given as 12 properties rather than as a per-unit
        value times a monthly shape, because the two are not always separable: PREVAH
        caps the monthly rooting depth with the unit's own soil depth, so the shape of
        the year differs from unit to unit.

        The scalar value set via ``set_values`` is kept as a fallback for the units
        lacking the properties, so it must still be defined. A unit missing any of the
        12 properties falls back on it entirely.

        Parameters
        ----------
        name
            The parameter name or one of its aliases.
        property_names
            The 12 hydro-unit property names holding the per-unit values, from January
            to December.
        """
        if len(property_names) != 12:
            raise ConfigurationError(
                f'The spatial monthly properties for "{name}" must have 12 entries '
                f"(got {len(property_names)}).",
                item_name=name,
                item_value=len(property_names),
                reason="Expected 12 monthly properties",
            )

        index = self._get_parameter_index(name)
        if index in self._monthly_values:
            raise ConfigurationError(
                f'The parameter "{name}" already has shared monthly values and cannot '
                f"also take per-unit monthly values.",
                item_name=name,
                reason="Parameter is already monthly",
            )
        self._spatial.pop(index, None)
        self._spatial_monthly[index] = list(property_names)

    def check_spatial_values(self, hydro_units) -> None:
        """
        Check the per-unit values of the spatial parameters against their range.

        ``set_spatial`` and ``set_spatial_monthly`` only record which hydro-unit
        property a parameter reads; the values themselves live in the ``HydroUnits``
        and are only known once the two are brought together. This applies to them
        the range check that ``set_values`` applies to a scalar, so a per-unit value
        cannot reach the model unchecked. A property that no unit carries is skipped:
        those units fall back on the scalar value, which was checked when it was set.

        Parameters
        ----------
        hydro_units
            The hydro units holding the properties the parameters are bound to.

        Raises
        ------
        ConfigurationError
            If a per-unit value lies outside the parameter range.
        """
        if hydro_units is None or hydro_units.get_hydro_unit_count() == 0:
            return

        available = set(hydro_units.get_units())
        bindings = [(index, [prop], False) for index, prop in self._spatial.items()]
        bindings += [
            (index, props, True) for index, props in self._spatial_monthly.items()
        ]

        for index, properties, monthly in bindings:
            param = self._parameters[index]
            if param.is_data:
                continue
            key = param.aliases[0] if param.aliases else param.name
            for prop in properties:
                if prop not in available:
                    continue
                values = hydro_units.get(prop).astype(float)
                values = values[~np.isnan(values)]
                if values.size == 0:
                    continue
                for value in (values.min(), values.max()):
                    self._check_spatial_value(index, key, prop, monthly, float(value))

    def _check_spatial_value(
        self, index: int, key: str, prop: str, monthly: bool, value: float
    ) -> None:
        """
        Range-check one per-unit value, naming the property it came from.

        Parameters
        ----------
        index
            Position of the parameter in the set.
        key
            Parameter name or alias (for error messages).
        prop
            The hydro-unit property the value was read from.
        monthly
            Whether the binding came from ``set_spatial_monthly``.
        value
            The value to check.

        Raises
        ------
        ConfigurationError
            If the value lies outside the parameter range.
        """
        try:
            self._check_value_range(index, key, value)
        except ConfigurationError as error:
            setter = "set_spatial_monthly" if monthly else "set_spatial"
            raise ConfigurationError(
                f"{error.args[0]} The value comes from the hydro-unit property "
                f"'{prop}', bound to the parameter by {setter}().",
                item_name=key,
                item_value=value,
                reason="Spatial value out of range",
            ) from None

    def get_spatial_parameters(self) -> list[tuple[str, str, str]]:
        """
        Return the spatial (per-unit) model parameters.

        Returns
        -------
        A list of ``(component, name, property)`` tuples (one per spatial parameter),
        used to push the bindings to the model settings. Data parameters are excluded.
        """
        spatial = []
        for index, property_name in self._spatial.items():
            param = self._parameters[index]
            if param.is_data:
                continue
            spatial.append((param.component, param.name, property_name))
        return spatial

    def get_spatial_monthly_parameters(self) -> list[tuple[str, str, list[str]]]:
        """
        Return the spatial and monthly (per-unit, per-month) model parameters.

        Returns
        -------
        A list of ``(component, name, properties)`` tuples (one per parameter), used to
        push the bindings to the model settings. Data parameters are excluded.
        """
        spatial_monthly = []
        for index, property_names in self._spatial_monthly.items():
            param = self._parameters[index]
            if param.is_data:
                continue
            spatial_monthly.append((param.component, param.name, property_names))
        return spatial_monthly

    def get_transform(self, name: str) -> ParameterTransform | None:
        """
        Return the transform attached to a parameter, or None.

        Parameters
        ----------
        name
            The name or one of the aliases of the parameter.

        Returns
        -------
        ParameterTransform | None
            The transform if one is set, otherwise None. Parameters without a
            transform (or unknown names) return None.
        """
        index = self._get_parameter_index(name, raise_exception=False)
        if index is None:
            return None
        return self._get_transform(index)

    def has(self, name: str) -> bool:
        """
        Check if a parameter exists.

        Parameters
        ----------
        name
            The name of the parameter.

        Returns
        -------
        bool
            True if found, False otherwise.
        """
        index = self._get_parameter_index(name, raise_exception=False)
        return index is not None

    def get(self, name: str) -> float:
        """
        Get the value of a parameter by name.

        Parameters
        ----------
        name
            The name of the parameter.

        Returns
        -------
        float
            The parameter value.
        """
        return self.get_parameter(name).value

    def get_transformed(self, name: str) -> float:
        """
        Get the transformed value of a parameter by name.

        Returns the parameter value mapped through its transform (if any). If the
        parameter has no transform, the real value is returned unchanged.

        Parameters
        ----------
        name
            The name of the parameter.

        Returns
        -------
        float
            The transformed parameter value.
        """
        param = self.get_parameter(name)
        if param.transform is None:
            return param.value
        return param.transform.to_transformed(param.value)

    def are_valid(self) -> bool:
        """
        Check if all the parameters are defined and have a value.
        Alias of is_valid.

        Returns
        -------
        bool
            True if all parameters are defined and have a value, False otherwise.
        """
        return self.is_valid()

    def is_valid(self) -> bool:
        """
        Check if all the parameters are defined and have a value.

        Returns
        -------
        bool
            True if all parameters are defined and have a value, False otherwise.
        """
        return all(param.value is not None for param in self._parameters)

    def get_undefined(self) -> list[str]:
        """
        Get the undefined parameters.

        Returns
        -------
        list[str]
            List of the undefined parameter names.
        """
        return [param.name for param in self._parameters if param.value is None]

    def get_model_parameters(self) -> list[Parameter]:
        """
        Get the model-only parameters (excluding data-related parameters).

        Returns
        -------
        list[Parameter]
            The model parameters, in definition order.
        """
        return [
            param
            for param in self._parameters
            if not param.is_data and not param.is_auxiliary
        ]

    def add_data_parameter(
        self,
        name: str,
        value: float | list[float] | None = None,
        min_val: float | list[float] | None = None,
        max_val: float | list[float] | None = None,
        unit: str | None = None,
    ) -> None:
        """
        Add a parameter related to the data.

        Parameters
        ----------
        name
            The name of the parameter.
        value
            The parameter value.
        min_val
            Minimum value allowed for the parameter.
        max_val
            Maximum value allowed for the parameter.
        unit
            The unit of the parameter.
        """
        aliases = [name]

        self._check_aliases_uniqueness(aliases)
        self._check_min_max_consistency(min_val, max_val)

        self._add(
            Parameter(
                component="data",
                name=name,
                unit=unit,
                aliases=aliases,
                value=value,
                min=min_val,
                max=max_val,
                default=_copy_value(value),
                mandatory=False,
            )
        )

    def add_auxiliary_parameter(
        self,
        name: str,
        value: float | None = None,
        min_val: float | None = None,
        max_val: float | None = None,
        unit: str | None = None,
    ) -> None:
        """
        Add a parameter that drives others without entering the model.

        Its use is as the factor of a link (see :meth:`link_parameter`): it is
        calibrated like any other parameter, but it is neither passed to the model
        nor applied to the forcing.

        Parameters
        ----------
        name
            The name of the parameter.
        value
            The parameter value.
        min_val
            Minimum value allowed for the parameter.
        max_val
            Maximum value allowed for the parameter.
        unit
            The unit of the parameter.
        """
        aliases = [name]

        self._check_aliases_uniqueness(aliases)
        self._check_min_max_consistency(min_val, max_val)

        self._add(
            Parameter(
                component="auxiliary",
                name=name,
                unit=unit,
                aliases=aliases,
                value=value,
                min=min_val,
                max=max_val,
                default=value,
                mandatory=False,
            )
        )

    def is_for_forcing(self, parameter_name: str) -> bool:
        """
        Check if the parameter relates to forcing data.

        Parameters
        ----------
        parameter_name
            The name of the parameter.

        Returns
        -------
        bool
            True if relates to forcing data, False otherwise.
        """
        return self.get_parameter(parameter_name).is_data

    def set_random_values(self, parameters: list[str]) -> dict:
        """
        Set the provided parameter to random values.

        Randomly assigns values to specified parameters within their defined ranges.
        Iterates until all constraints are satisfied.

        Parameters
        ----------
        parameters
            The name or alias of the parameters to set to random values.
            Example: ['kr', 'A']

        Returns
        -------
        dict
            The assigned values, keyed by the given names (copies of the lists for
            list-valued parameters).

        Raises
        ------
        ValueError
            If parameter constraints cannot be satisfied after 1000 iterations.
        """
        assigned_values = {}

        for i in range(1100):
            for key in parameters:
                param = self.get_parameter(key)
                if isinstance(param.min, list):
                    param.value = [
                        random.uniform(min_v, max_v)
                        for min_v, max_v in zip(param.min, param.max)
                    ]
                    assigned_values[key] = list(param.value)
                else:
                    param.value = random.uniform(param.min, param.max)
                    assigned_values[key] = param.value

            if self.constraints_satisfied():
                break

            if i >= 1000:
                raise ConfigurationError(
                    "The parameter constraints could not be "
                    "satisfied after 1000 iterations."
                )

        return assigned_values

    def needs_random_forcing(self) -> bool:
        """
        Check if one of the parameters to assess involves the meteorological data.

        Returns
        -------
        True if one of the parameters to assess involves the meteorological data.
        """
        for param in self.allow_changing:
            if not self.has(param):
                raise ConfigurationError(
                    f"The parameter {param} was not found.",
                    item_name=param,
                    reason="Parameter not found",
                )
            if self.is_for_forcing(param):
                return True
        return False

    def get_for_spotpy(self) -> list[spotpy.parameter]:
        """
        Get the parameters to assess ready to be used in spotpy.

        Returns
        -------
        A list of the parameters as spotpy objects.
        """
        if not HAS_SPOTPY:
            raise DependencyError(
                "spotpy is required for parameter optimization.",
                package_name="spotpy",
                operation="ParameterSet.get_for_spotpy",
                install_command="pip install spotpy",
            )

        spotpy_params = []
        for param_name in self.allow_changing:
            param = self.get_parameter(param_name)
            if param.prior is not None:
                # A supplied prior is assumed to already be in optimizer space.
                spotpy_params.append(param.prior)
            else:
                low, high = param.min, param.max
                transform = param.transform
                if transform is not None:
                    # The optimizer searches in transformed space; map the real
                    # bounds through the transform (sorted to handle decreasing maps).
                    low, high = sorted(
                        [transform.to_transformed(low), transform.to_transformed(high)]
                    )
                spotpy_params.append(
                    spotpy.parameter.Uniform(param_name, low=low, high=high)
                )

        return spotpy_params

    def save_as(self, directory: str, name: str, file_type: str = "both"):
        """
        Create a configuration file containing the parameter values.

        Such a file can be used when using the command-line version of hydrobricks. It
        contains the model parameter values.

        Parameters
        ----------
        directory
            The directory to write the file.
        name
            The name of the generated file.
        file_type
            The type of file to generate: 'json', 'yaml', or 'both'.
        """
        # Grouped by component, in the order the components first appear.
        file_content: dict[str, dict] = {}
        for param in self._parameters:
            component = param.component
            if isinstance(component, (list, tuple)):
                component = ",".join(component)
            file_content.setdefault(component, {})[param.name] = param.value

        dump_config_file(file_content, directory, name, file_type)

    def generate_parameters(
        self,
        land_cover_types: list[str],
        land_cover_names: list[str],
        options: dict,
        structure: dict,
    ):
        """
        Generate a parameters object for the provided model options and structure.

        Parameters
        ----------
        land_cover_types
            The land cover types.
        land_cover_names
            The land cover names.
        options
            The model options.
        structure
            The model structure.
        """
        # General parameters
        self._generate_snow_parameters(options, land_cover_types, land_cover_names)
        self._generate_precipitation_correction_parameters(options)
        self._generate_channel_routing_parameters(options)

        # Parameters for the glaciers
        self._generate_glacier_parameters(land_cover_types, land_cover_names, structure)

        # Parameters for the canopies (interception capacity), only when the
        # canopy interception is enabled (the canopy bricks are then generated).
        if options.get("forest_interception", False) or options.get(
            "interception_covers"
        ):
            self._generate_canopy_parameters(
                land_cover_types, land_cover_names, options
            )

        # Parameters for the different bricks
        for key, brick in structure.items():
            self._generate_brick_parameters(key, brick)
            self._generate_process_parameters(key, brick)

    def _register(
        self,
        component: str,
        spec: ParamSpec,
        alias_suffix: str = "",
        **overrides: dict,
    ) -> None:
        """Register a parameter based on a ParamSpec.

        Parameters
        ----------
        component: str
            Component name used in define_parameter.
        spec: ParamSpec
            The static specification.
        alias_suffix: str
            Suffix appended to every alias of the spec (e.g. '_forest'). Used when
            the same process/brick parameter exists on several land covers, so the
            literature aliases (beta, lp, ...) stay unique per cover. Empty by
            default (single occurrence keeps the bare alias).
        overrides: dict
            Any field accepted by define_parameter to override spec values.
        """
        kwargs = spec.to_kwargs()
        # Apply overrides if supplied
        for key, val in overrides.items():
            if key in kwargs:
                kwargs[key] = val
        if alias_suffix and kwargs.get("aliases"):
            kwargs["aliases"] = [alias + alias_suffix for alias in kwargs["aliases"]]
        self.define_parameter(component=component, **kwargs)

    def _generate_canopy_parameters(
        self,
        land_cover_types: list,
        land_cover_names: list,
        options: dict | None = None,
    ) -> None:
        """Register the interception capacity of each canopy.

        The canopy bricks (``<cover>_canopy``) are created in the C++ base structure
        (like the snowpacks), so their capacity is registered here rather than from
        the model structure dict. The literature alias is ``ic`` (interception
        capacity), suffixed per cover (``ic_<cover>``) when several canopies coexist.
        By default the covers of type ``forest`` get a canopy; the model option
        ``interception_covers`` (cover names) overrides that (PREVAH intercepts on
        every vegetated cover). With the ``et:open_water_prevah`` canopy ET, the
        process' ``et_factor`` (PREVAH's vegetation-cover fraction, monthly-settable)
        is registered too, alias ``canopy_et_factor[_<cover>]``, with the canopy's
        own ``albedo_land``, alias ``canopy_albedo_land[_<cover>]``.

        Parameters
        ----------
        land_cover_types
            The land cover types.
        land_cover_names
            The land cover names.
        options
            The model options (``interception_covers``, ``canopy_et_process``).
        """
        options = options or {}
        canopy_covers = options.get("interception_covers")
        if canopy_covers is None:
            canopy_covers = [
                name
                for cover_type, name in zip(land_cover_types, land_cover_names)
                if cover_type == "forest"
            ]
        multi = len(canopy_covers) > 1
        prevah_canopy_et = options.get("canopy_et_process") == "et:open_water_prevah"
        for cover_name in canopy_covers:
            self._register(
                component=f"{cover_name}_canopy",
                spec=BRICK_PARAM_SPECS["capacity"],
                alias_suffix=f"_{cover_name}" if multi else "",
                aliases=["ic"],
                min_val=0.0,
                max_val=10.0,
                default=2.0,
                mandatory=False,
            )
            if prevah_canopy_et:
                self._register(
                    component=f"{cover_name}_canopy",
                    spec=ParamSpec(
                        name="et_factor",
                        unit="-",
                        aliases=["canopy_et_factor"],
                        min=0,
                        max=1.5,
                        default=1.0,
                        mandatory=False,
                    ),
                    alias_suffix=f"_{cover_name}" if multi else "",
                )
                # The canopy evaporates at the albedo-reduced potential rate like
                # the soil below it, with the albedo of its own cover (PREVAH's
                # monthly land-use albedo). The soil store carries the bare
                # 'albedo_land' alias, so this one is prefixed.
                self._register(
                    component=f"{cover_name}_canopy",
                    spec=ParamSpec(
                        name="albedo_land",
                        unit="-",
                        aliases=["canopy_albedo_land"],
                        min=0,
                        max=0.4,
                        default=0.2,
                        mandatory=False,
                    ),
                    alias_suffix=f"_{cover_name}" if multi else "",
                )

    def _generate_process_parameters(self, key: str, brick: dict) -> None:
        """
        Register parameters for all processes in a brick.

        Parameters
        ----------
        key
            The brick component name.
        brick
            Dictionary containing the brick structure with 'processes' key.
        """
        if "processes" not in brick:
            return

        alias_suffix = brick.get("alias_suffix", "")

        skip = {
            # No parameters
            "infiltration:socont",
            "outflow:rest",
            "outflow:direct",
            "et:socont",
            "et:open_water",
            "et:linear",
            "overflow",
            "interception:gr4j",
            "infiltration:gr4j",
            "production:gr4j",
            "et:gr4j",
            "percolation:gr4j",
            # Defined elsewhere (glacier/snow generation logic)
            "melt:degree_day",
            "melt:degree_day_aspect",
            "melt:degree_day_seasonal",
            "melt:temperature_index",
            "melt:cemaneige",
        }

        for _, process in brick["processes"].items():
            kind = process["kind"]
            if kind in skip:
                continue
            if kind in PROCESS_PARAM_SPECS:
                for spec in PROCESS_PARAM_SPECS[kind]:
                    self._register(component=key, spec=spec, alias_suffix=alias_suffix)
            else:
                raise ConfigurationError(
                    f"The process {kind} is not recognised in parameters generation.",
                    item_value=kind,
                    reason="Unknown process type",
                )

    def _generate_brick_parameters(self, key: str, brick: dict) -> None:
        """
        Register parameters defined in a brick structure.

        Parameters
        ----------
        key
            The brick component name.
        brick
            Dictionary containing the brick structure with 'parameters' key.
        """
        if "parameters" not in brick:
            return

        alias_suffix = brick.get("alias_suffix", "")
        skip = {"no_melt_when_snow_cover", "infinite_storage"}

        for param_name, _ in brick["parameters"].items():
            if param_name in skip:
                continue
            if param_name in BRICK_PARAM_SPECS:
                self._register(
                    component=key,
                    spec=BRICK_PARAM_SPECS[param_name],
                    alias_suffix=alias_suffix,
                )
            else:
                raise ConfigurationError(
                    f"Parameter {param_name} is not recognised in params generation.",
                    item_name=param_name,
                    reason="Unknown parameter",
                )

    def _generate_glacier_parameters(
        self, land_cover_types: list[str], land_cover_names: list[str], structure: dict
    ) -> None:
        """
        Register parameters for glacier processes.

        Generates parameters specific to glacier melt methods, handling multiple
        glaciers with appropriate aliases and component names.

        Parameters
        ----------
        land_cover_types
            List of land cover types (e.g., 'glacier', 'ground').
        land_cover_names
            List of land cover names corresponding to types.
        structure
            Model structure dictionary containing glacier configuration.
        """
        if "glacier" not in land_cover_types:
            return

        glacier_names = [
            cover_name
            for cover_type, cover_name in zip(land_cover_types, land_cover_names)
            if cover_type == "glacier"
        ]

        for i, cover_name in enumerate(glacier_names):
            melt_method = structure[cover_name]["processes"]["melt"]["kind"]

            if len(glacier_names) == 1:
                t_aliases = ["melt_t_ice"]
            else:
                t_aliases = [
                    f'melt_t_ice_{cover_name.replace("-", "_")}',
                    f"melt_t_ice_{i}",
                ]

            if melt_method not in PROCESS_PARAM_SPECS:
                raise ConfigurationError(
                    f"The glacier melt method {melt_method} is not recognised "
                    f"in parameters generation.",
                    item_name="melt_method",
                    item_value=melt_method,
                    reason="Unknown melt method",
                )

            # Build dynamic alias mapping per parameter name
            alias_map: dict[str, list[str]] = {}
            if melt_method == "melt:degree_day":
                if len(glacier_names) == 1:
                    a_aliases = ["a_ice"]
                else:
                    a_aliases = [f'a_ice_{cover_name.replace("-", "_")}', f"a_ice_{i}"]
                alias_map = {
                    "degree_day_factor": a_aliases,
                    "melting_temperature": t_aliases,
                }
            elif melt_method == "melt:degree_day_aspect":
                if len(glacier_names) == 1:
                    a_n_aliases = ["a_ice_n"]
                    a_s_aliases = ["a_ice_s"]
                    a_ew_aliases = ["a_ice_ew"]
                else:
                    a_n_aliases = [
                        f'a_ice_n_{cover_name.replace("-", "_")}',
                        f"a_ice_n_{i}",
                    ]
                    a_s_aliases = [
                        f'a_ice_s_{cover_name.replace("-", "_")}',
                        f"a_ice_s_{i}",
                    ]
                    a_ew_aliases = [
                        f'a_ice_ew_{cover_name.replace("-", "_")}',
                        f"a_ice_ew_{i}",
                    ]
                alias_map = {
                    "degree_day_factor_n": a_n_aliases,
                    "degree_day_factor_s": a_s_aliases,
                    "degree_day_factor_ew": a_ew_aliases,
                    "melting_temperature": t_aliases,
                }
            elif melt_method == "melt:degree_day_seasonal":
                if len(glacier_names) == 1:
                    a_min_aliases = ["a_ice_min"]
                    a_max_aliases = ["a_ice_max"]
                else:
                    a_min_aliases = [
                        f'a_ice_min_{cover_name.replace("-", "_")}',
                        f"a_ice_min_{i}",
                    ]
                    a_max_aliases = [
                        f'a_ice_max_{cover_name.replace("-", "_")}',
                        f"a_ice_max_{i}",
                    ]
                alias_map = {
                    "degree_day_factor_min": a_min_aliases,
                    "degree_day_factor_max": a_max_aliases,
                    "melting_temperature": t_aliases,
                }
            elif melt_method == "melt:temperature_index":
                if len(glacier_names) == 1:
                    r_aliases = ["r_ice"]
                else:
                    r_aliases = [f'r_ice_{cover_name.replace("-", "_")}', f"r_ice_{i}"]
                alias_map = {
                    "radiation_coefficient": r_aliases,
                    "melting_temperature": t_aliases,
                }

            # Register parameters from specs with aliases
            for spec in PROCESS_PARAM_SPECS[melt_method]:
                if spec.name == "melt_factor":  # already registered for snow & glacier
                    continue
                self._register(
                    component=cover_name,
                    spec=spec,
                    aliases=alias_map.get(spec.name, []),
                )

            with_glacier_debris = (
                len(glacier_names) > 1 and cover_name == "glacier_debris"
            )
            # Constraints
            if melt_method == "melt:degree_day":
                if with_glacier_debris:
                    self.define_constraint(
                        "a_ice_glacier_debris", "<", "a_ice_glacier_ice"
                    )
                self.define_constraint("a_snow", "<", alias_map["degree_day_factor"][0])
            elif melt_method == "melt:degree_day_aspect":
                if with_glacier_debris:
                    self.define_constraint(
                        "a_ice_n_glacier_debris", "<", "a_ice_n_glacier_ice"
                    )
                    self.define_constraint(
                        "a_ice_s_glacier_debris", "<", "a_ice_s_glacier_ice"
                    )
                    self.define_constraint(
                        "a_ice_ew_glacier_debris", "<", "a_ice_ew_glacier_ice"
                    )
                self.define_constraint(
                    "a_snow", "<", alias_map["degree_day_factor_n"][0]
                )
                self.define_constraint(
                    "a_snow", "<", alias_map["degree_day_factor_s"][0]
                )
                self.define_constraint(
                    "a_snow", "<", alias_map["degree_day_factor_ew"][0]
                )
                self.define_constraint(
                    "a_snow_n", "<", alias_map["degree_day_factor_n"][0]
                )
                self.define_constraint(
                    "a_snow_s", "<", alias_map["degree_day_factor_s"][0]
                )
                self.define_constraint(
                    "a_snow_ew", "<", alias_map["degree_day_factor_ew"][0]
                )
            elif melt_method == "melt:degree_day_seasonal":
                if with_glacier_debris:
                    self.define_constraint(
                        "a_ice_min_glacier_debris", "<", "a_ice_min_glacier_ice"
                    )
                    self.define_constraint(
                        "a_ice_max_glacier_debris", "<", "a_ice_max_glacier_ice"
                    )
                self.define_constraint(
                    "a_snow_min", "<", alias_map["degree_day_factor_min"][0]
                )
                self.define_constraint(
                    "a_snow_max", "<", alias_map["degree_day_factor_max"][0]
                )
            elif melt_method == "melt:temperature_index":
                if with_glacier_debris:
                    self.define_constraint(
                        "r_ice_glacier_debris", "<", "r_ice_glacier_ice"
                    )
                self.define_constraint(
                    "r_snow", "<", alias_map["radiation_coefficient"][0]
                )

    def _generate_channel_routing_parameters(self, options: dict) -> None:
        """Register the channel routing parameters of a river network.

        The routing along the reaches is a model-wide setting (option
        ``channel_routing``):
        ``lag`` needs the wave celerity (the travel time of a reach is its length
        over the celerity), ``muskingum`` needs the celerity and the weighting
        factor. Nothing is registered without channel routing.

        Parameters
        ----------
        options
            Model options dictionary (uses 'channel_routing').
        """
        scheme = str(options.get("channel_routing", "none") or "none")
        if scheme == "none":
            return
        for spec in CHANNEL_ROUTING_PARAM_SPECS[scheme]:
            self._register(component="channel", spec=spec)

    def _generate_precipitation_correction_parameters(self, options: dict) -> None:
        """Register the optional precipitation correction factors.

        The correction factors (HBV RFCF/SFCF) live on the precipitation splitter
        and default to 1.0 (no correction). The relevant splitter depends on
        whether the model has snow: the snow/rain splitter ('snow_rain_transition')
        carries both the rain and snow factors, whereas the rain-only splitter
        ('rain', used by no-snow models) carries only the rain factor. This mirrors
        the splitter generation in SettingsModel::GeneratePrecipitationSplitters.

        Parameters
        ----------
        options
            Model options dictionary (uses 'with_snow', 'snow_melt_process' and
            'snow_rain_process' to decide whether snow is configured).
        """
        if _has_snow(options):
            # The two factors are independent: a factor also absorbs the bias of
            # the interpolation onto the catchment, which need not follow the
            # undercatch (larger for snow), so the snow factor may fall below
            # the rain factor.
            for spec in PROCESS_PARAM_SPECS["correction:snow_rain"]:
                self._register(component="snow_rain_transition", spec=spec)
        else:
            for spec in PROCESS_PARAM_SPECS["correction:rain"]:
                self._register(component="rain", spec=spec)

    def _generate_snow_parameters(
        self, options: dict, land_cover_types: list[str], land_cover_names: list[str]
    ) -> None:
        """
        Register parameters for snow processes.

        Generates parameters for snow melt and redistribution based on model options,
        handling multiple snow types with appropriate aliases.

        Parameters
        ----------
        options
            Model options dictionary containing snow configuration.
        land_cover_types
            List of land cover types (e.g., 'glacier', 'ground').
        land_cover_names
            List of land cover names corresponding to types.
        """
        if "snow_melt_process" in options or "with_snow" in options:
            if not _has_snow(options):
                return  # no snow configured at all
            # Snow/rain transition specs (pseudo-process)
            srp = options.get("snow_rain_process")
            smp = options.get("snow_melt_process")
            if srp == "snow_rain:threshold":
                transition_key = "transition:snow_rain:threshold"
            elif srp == "snow_rain:cemaneige" or smp == "melt:cemaneige":
                transition_key = None  # no calibrated params — uses Tmin/Tmax forcings
            else:
                transition_key = "transition:snow_rain:linear"
            if transition_key is not None:
                for spec in PROCESS_PARAM_SPECS[transition_key]:
                    self._register(component="snow_rain_transition", spec=spec)

            if "snow_melt_process" in options:
                smp = options["snow_melt_process"]
                if smp is None:
                    return
                if smp in PROCESS_PARAM_SPECS:
                    snow_alias_map: dict[str, list[str]] = {}
                    if smp == "melt:degree_day":
                        snow_alias_map = {
                            "degree_day_factor": ["a_snow"],
                            "melting_temperature": ["melt_t_snow"],
                        }
                    elif smp == "melt:degree_day_aspect":
                        snow_alias_map = {
                            "degree_day_factor_n": ["a_snow_n"],
                            "degree_day_factor_s": ["a_snow_s"],
                            "degree_day_factor_ew": ["a_snow_ew"],
                            "melting_temperature": ["melt_t_snow"],
                        }
                    elif smp == "melt:degree_day_seasonal":
                        snow_alias_map = {
                            "degree_day_factor_min": ["a_snow_min", "crmfmin"],
                            "degree_day_factor_max": ["a_snow_max", "crmfmax"],
                            "melting_temperature": ["melt_t_snow"],
                        }
                    elif smp == "melt:temperature_index":
                        snow_alias_map = {
                            "melt_factor": ["melt_factor", "mf"],
                            "radiation_coefficient": ["r_snow"],
                            "melting_temperature": ["melt_t_snow"],
                        }
                    elif smp == "melt:cemaneige":
                        snow_alias_map = {
                            "degree_day_factor": ["Kf"],
                            "cold_content_factor": ["CTG"],
                            "melting_temperature": ["Tmelt"],
                            "mean_annual_snow": ["Cn"],
                        }
                    for spec in PROCESS_PARAM_SPECS[smp]:
                        component = "type:snowpack"
                        if spec.name == "melt_factor":
                            # Shared between snowpack & glacier
                            component = "type:snowpack,type:glacier"
                        self._register(
                            component=component,
                            spec=spec,
                            aliases=snow_alias_map.get(spec.name, []),
                        )
                    if smp == "melt:degree_day_seasonal":
                        self.define_constraint("a_snow_min", "<", "a_snow_max")
                else:
                    raise ConfigurationError(
                        f"The snow melt process option {smp} is not recognised.",
                        item_name="snow_melt_process",
                        item_value=smp,
                        reason="Unknown process",
                    )

            # Snowpack liquid water retention and refreezing (e.g., HBV)
            for option_key in [
                "snow_water_retention_process",
                "snow_refreezing_process",
            ]:
                process = options.get(option_key)
                if process is None:
                    continue
                if process not in PROCESS_PARAM_SPECS:
                    raise ConfigurationError(
                        f"The {option_key} option {process} is not recognised.",
                        item_name=option_key,
                        item_value=process,
                        reason="Unknown process",
                    )
                for spec in PROCESS_PARAM_SPECS[process]:
                    self._register(component="type:snowpack", spec=spec)

            # Snow sublimation (snow container to the atmosphere)
            sublimation = options.get("snow_sublimation_process")
            if sublimation is not None:
                if sublimation not in PROCESS_PARAM_SPECS:
                    raise ConfigurationError(
                        f"The snow_sublimation_process option {sublimation} is "
                        f"not recognised.",
                        item_name="snow_sublimation_process",
                        item_value=sublimation,
                        reason="Unknown process",
                    )
                for spec in PROCESS_PARAM_SPECS[sublimation]:
                    self._register(component="type:snowpack", spec=spec)

            # Snow/ice transformation
            algo = options.get("snow_ice_transformation")
            if algo is not None:
                if algo not in PROCESS_PARAM_SPECS:
                    raise ConfigurationError(
                        f"The snow/ice transformation option {algo} is not recognised.",
                        item_name="snow_ice_transformation",
                        item_value=algo,
                        reason="Unknown transformation algorithm",
                    )
                glacier_names = [
                    cover_name
                    for cover_type, cover_name in zip(
                        land_cover_types, land_cover_names
                    )
                    if cover_type == "glacier"
                ]
                for i, cover_name in enumerate(glacier_names):
                    # Dynamic aliases per glacier snowpack
                    alias_map: dict[str, list[str]] = {}
                    multi = len(glacier_names) > 1
                    c_name_s = cover_name.replace("-", "_")
                    if algo == "transform:snow_ice_constant":
                        if multi:
                            a_rate = [
                                f"snow_ice_rate_{c_name_s}",
                                f"snow_ice_rate_{i}",
                            ]
                        else:
                            a_rate = ["snow_ice_rate"]
                        alias_map = {
                            "snow_ice_transformation_rate": a_rate,
                        }
                    elif algo == "transform:snow_ice_swat":
                        if multi:
                            a_coeff = [
                                f"snow_ice_basal_acc_coeff_{c_name_s}",
                                f"snow_ice_basal_acc_coeff_{i}",
                            ]
                        else:
                            a_coeff = ["snow_ice_basal_acc_coeff"]
                        alias_map = {
                            "snow_ice_transformation_basal_acc_coeff": a_coeff,
                            "north_hemisphere": ["north_hemisphere"],
                        }
                    for spec in PROCESS_PARAM_SPECS[algo]:
                        self._register(
                            component=f"{cover_name}_snowpack",
                            spec=spec,
                            aliases=alias_map.get(spec.name, []),
                        )

            # Snow redistribution
            if "snow_redistribution" in options:
                red = options["snow_redistribution"]
                if red is None:
                    return
                if red in PROCESS_PARAM_SPECS:
                    multi = len(land_cover_names) > 1
                    for spec in PROCESS_PARAM_SPECS[red]:
                        if spec.name == "snow_holding_capacity":
                            # The snow holding capacity is land-cover specific
                            # (vegetation / surface roughness), so register it per
                            # snowpack with a per-cover alias suffix.
                            for cover_name in land_cover_names:
                                suffix = f"_{cover_name}" if multi else ""
                                self._register(
                                    component=f"{cover_name}_snowpack",
                                    spec=spec,
                                    alias_suffix=suffix,
                                )
                        else:
                            self._register(
                                component="type:snowpack",
                                spec=spec,
                                aliases=spec.aliases or [],
                            )
                elif red is not None:
                    raise ConfigurationError(
                        f"The snow redistribution option {red} is not recognised.",
                        item_name="snow_redistribution",
                        item_value=red,
                        reason="Unknown option",
                    )

    @staticmethod
    def _check_min_max_consistency(
        min_val: float | None, max_val: float | None
    ) -> None:
        """
        Validate that minimum value is less than maximum value.

        Parameters
        ----------
        min_val
            Minimum value to check, or None.
        max_val
            Maximum value to check, or None.

        Raises
        ------
        ValueError
            If min_val >= max_val (when both are provided).
        """
        if min_val is None or max_val is None:
            return

        if not isinstance(min_val, list) and not isinstance(max_val, list):
            if max_val < min_val:
                raise ConfigurationError(
                    f"The provided min value ({min_val}) is greater "
                    f"than the max value ({max_val}).",
                    reason="Invalid range",
                )
            return

        if not isinstance(min_val, list) or not isinstance(max_val, list):
            raise ConfigurationError(
                "Mixing lists and floats for the definition of min/max values.",
                reason="Inconsistent parameter types",
            )

        if len(min_val) != len(max_val):
            raise ConfigurationError(
                "The length of the min/max lists are not equal.",
                reason="Mismatched array lengths",
            )

        for min_v, max_v in zip(min_val, max_val):
            if max_v < min_v:
                raise ConfigurationError(
                    f"The provided min value ({min_v}) in list is greater "
                    f"than max value ({max_v}).",
                    reason="Invalid range",
                )

    def _check_aliases_uniqueness(self, aliases: list[str] | None) -> None:
        """
        Validate that all aliases are unique across all parameters.

        Parameters
        ----------
        aliases
            List of aliases to check for uniqueness.

        Raises
        ------
        ValueError
            If any alias already exists in the parameters list.
        """
        if not aliases:
            return

        # Aliases must be unique case-insensitively, as the parameter lookup is
        # case-insensitive.
        existing_aliases = {
            alias.lower() for param in self._parameters for alias in param.aliases
        }
        for alias in aliases:
            if alias.lower() in existing_aliases:
                raise ConfigurationError(
                    f'The alias "{alias}" already exists. It must be unique.',
                    item_name=alias,
                    reason="Duplicate alias",
                )

    def _check_not_spatial(self, index: int, name: str) -> None:
        """
        Reject shared monthly values on a parameter that is already spatial.

        The two mechanisms cannot be combined this way: a spatial parameter is read
        from a per-unit override, which takes precedence over the shared value that
        the monthly update writes, so the monthly variation would never reach the
        units carrying the property. Use ``set_spatial_monthly`` instead, which gives
        each unit its own monthly series.

        Parameters
        ----------
        index
            Position of the parameter in the set.
        name
            The parameter name or alias, for the error message.

        Raises
        ------
        ConfigurationError
            If the parameter is already bound to hydro-unit properties.
        """
        if index in self._spatial:
            raise ConfigurationError(
                f'The parameter "{name}" is spatial (bound to the hydro-unit '
                f'property "{self._spatial[index]}") and cannot also take shared '
                f"monthly values: the per-unit value takes precedence over the shared "
                f"one that the monthly update writes, so the monthly variation would "
                f"be silently lost. Use set_spatial_monthly() to give each unit its "
                f"own monthly series.",
                item_name=name,
                item_value=self._spatial[index],
                reason="Parameter is already spatial",
            )

        if index in self._spatial_monthly:
            raise ConfigurationError(
                f'The parameter "{name}" already has per-unit monthly values (bound '
                f"to 12 hydro-unit properties) and cannot also take shared monthly "
                f"values.",
                item_name=name,
                reason="Parameter is already spatial and monthly",
            )

    def _check_value_range(
        self, index: int, key: str, value: float, allow_adapt: bool = False
    ) -> float:
        """
        Validate that a parameter value is within its allowed range.

        Checks if a value falls within the minimum and maximum bounds defined for
        the parameter. Can optionally adapt the value to fit the bounds.

        Parameters
        ----------
        index
            Position of the parameter in the set.
        key
            Parameter name or alias (for error messages).
        value
            The value to check.
        allow_adapt
            If True, adapt the value to fit within bounds instead of raising error.

        Returns
        -------
        float
            The validated (and possibly adapted) value.

        Raises
        ------
        ValueError
            If value is out of range and allow_adapt is False.
        """
        max_val = self._parameters[index].max
        min_val = self._parameters[index].min

        if not isinstance(min_val, list):
            if max_val is not None and value > max_val:
                if allow_adapt:
                    return max_val
                raise ConfigurationError(
                    f'The value {value} for the parameter "{key}" is '
                    f"above the maximum threshold ({max_val}).",
                    item_name=key,
                    item_value=value,
                    reason="Value exceeds maximum",
                )
            if min_val is not None and value < min_val:
                if allow_adapt:
                    return min_val
                raise ConfigurationError(
                    f'The value {value} for the parameter "{key}" is '
                    f"below the minimum threshold ({min_val}).",
                    item_name=key,
                    item_value=value,
                    reason="Value below minimum",
                )
        else:
            assert isinstance(max_val, list)
            assert isinstance(value, list)
            for i, (min_v, max_v, val) in enumerate(zip(min_val, max_val, value)):
                if max_v is not None and val > max_v:
                    if allow_adapt:
                        value[i] = max_v
                    else:
                        raise ConfigurationError(
                            f'The value {val} for the parameter "{key}" is '
                            f"above the maximum threshold ({max_v}).",
                            item_name=key,
                            item_value=val,
                            reason="Value exceeds maximum",
                        )
                if min_v is not None and val < min_v:
                    if allow_adapt:
                        value[i] = min_v
                    else:
                        raise ConfigurationError(
                            f'The value {val} for the parameter "{key}" is '
                            f"below the minimum threshold ({min_v}).",
                            item_name=key,
                            item_value=val,
                            reason="Value below minimum",
                        )

        return value

    def _get_transform(self, index: int) -> ParameterTransform | None:
        """
        Return the transform attached to a parameter, or None.

        Parameters
        ----------
        index
            Position of the parameter in the set.

        Returns
        -------
        ParameterTransform | None
            The transform if one is set, otherwise None.
        """
        return self._parameters[index].transform

    def _get_parameter_index(
        self, name: str, raise_exception: bool = True
    ) -> int | None:
        """
        Get the index of a parameter by name or alias.

        Parameters
        ----------
        name
            The parameter name or alias.
        raise_exception
            If True, raise ConfigurationError if parameter not found. If False,
            return None.

        Returns
        -------
        int | None
            The position of the parameter in the set, or None if not found and
            raise_exception is False.

        Raises
        ------
        ConfigurationError
            If the parameter is not found and raise_exception is True.
        """
        # The matching is case-insensitive (e.g. 'PERC' and 'perc' are equivalent).
        index = self._lookup.get(name.lower())
        if index is not None:
            return index

        if raise_exception:
            raise ConfigurationError(
                f'The parameter "{name}" was not found.',
                item_name=name,
                reason="Parameter not found",
            )

        return None
