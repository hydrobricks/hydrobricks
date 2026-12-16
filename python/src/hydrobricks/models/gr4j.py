from __future__ import annotations

import logging
import math
from typing import Any

from hydrobricks._exceptions import ConfigurationError, ModelError
from hydrobricks.models.model import Model

logger = logging.getLogger(__name__)


class GR4J(Model):
    """GR4J daily rainfall-runoff model (Perrin et al., 2003).

    Parameters
    ----------
    X1 : float
        Production store capacity [mm].
    X2 : float
        Groundwater exchange coefficient [mm/d]. Negative = loss, positive = gain.
    X3 : float
        Routing store maximum capacity [mm].
    X4 : float
        Unit hydrograph time base [d]. Must be > 0.5.

    Options
    -------
    discrete : bool
        Build method for the production store and routing. True (default) computes
        them directly, reproducing the exact discrete GR4J equations. False
        integrates them with the ODE solver; provided for comparison, it differs
        from the reference GR4J (continuous integration is not the exact discrete map).
        In this mode the model defaults to the ``heun_explicit`` solver rather than
        the global default: the sequential solvers route the whole store-routing
        cascade within a single step and would shift the hydrograph too early. Pass
        ``solver=`` explicitly to override.
    lumped_runoff : bool
        Run the production store and the routing once for the whole subbasin
        (default: False, one per hydro unit). The hydro units then only carry the
        snow: each passes its rain and melt to the subbasin, whose interception,
        production store and routing work on the area-weighted mean of the unit
        water and PET. This is the GR-CemaNeige set-up on elevation bands (Valery
        et al., 2014), the bands being the hydro units. With a single hydro unit it
        changes nothing.
    snow_melt_process : str or None
        Snowmelt method: 'melt:cemaneige' (default), 'melt:degree_day',
        'melt:degree_day_aspect', 'melt:temperature_index', or None (no snow, the
        original model). CemaNeige needs the 'temperature' forcing, and
        'temperature_min' and 'temperature_max' below 1500 m.
        'melt:temperature_index' requires a 'solar_radiation' forcing, and
        'melt:degree_day_aspect' an 'aspect_class' hydro unit property.
    snow_redistribution : str or None
        Optional snow redistribution process (e.g. 'transport:snow_slide').
    snow_sublimation_process : str or None
        Optional snow sublimation process removing snow directly to the atmosphere
        (default: None). One of 'sublimation:constant' or 'sublimation:pet'.
    snow_water_retention_process : str or None
        Optional liquid water holding in the snowpack (default: None), e.g.
        'outflow:snow_holding'.
    snow_refreezing_process : str or None
        Optional refreezing of the retained liquid water (default: None), e.g.
        'refreeze:degree_day'. Needs a water retention process.
    rain_to_snowpack : bool
        Whether the rain on a snowpack enters it (default: False). Needs a water
        retention process.
    glacier_infinite_storage : bool
        Treat the glacier ice as an infinite storage (default: True). Set to False
        to track the ice (glacier evolution, snow-to-ice transformation).
    glacier_module : str
        Glacier formulation (default: 'gsm', the Glacier Sub-Model of GSM-SOCONT).
    snow_ice_transformation : str or None
        Continuous transformation of the glacier snowpack into ice (default: None):
        'transform:snow_ice_constant' or 'transform:snow_ice_swat'.

    Notes
    -----
    The soil cover (``open``, the first non-glacier cover) runs the GR production
    store and routing. ``glacier`` covers follow the GSM (Schaefli et al., 2005),
    as in Socont: their rain + snowmelt and their ice melt drain through two
    catchment-level linear reservoirs (``k_snow``, ``k_ice``) straight to the
    outlet, bypassing the GR stores, which keep their equations for the ice-free
    area. A glacier needs a snow melt process; the ice melts with it (degree-day
    with CemaNeige, whose cold content and snow cover terms describe snow), and only
    when snow-free. With ``lumped_runoff``, the glacier covers stay on the hydro
    units.
    """

    def __init__(self, name: str = "gr4j", **kwargs: Any) -> None:
        super().__init__(name=name, **kwargs)

        # Default options
        self.options["discrete"] = True
        self.options["lumped_runoff"] = False
        self._set_snow_defaults(snow_melt_process="melt:cemaneige")
        self._set_glacier_defaults()

        self._set_options(kwargs)
        self._pin_continuous_mode_solver(kwargs)

        try:
            self._define_structure()
            self._generate_structure()
            self._define_parameter_aliases()
            self._define_parameter_constraints()
            self._define_parameter_transforms()

        except RuntimeError as err:
            raise ModelError(f"GR4J model initialization raised an exception: {err}")

    def _glacier_melt_process(self) -> str | None:
        """The ice melt process: the snow melt one, but degree-day for CemaNeige.

        CemaNeige's cold content and snow cover terms describe a snowpack, not ice.
        None without snow (a glacier then raises an error).
        """
        snow_melt = self.options.get("snow_melt_process")
        if snow_melt == "melt:cemaneige":
            return "melt:degree_day"
        return snow_melt

    def _pin_continuous_mode_solver(self, kwargs: dict[str, Any]) -> None:
        """Pin an explicit solver for the continuous (discrete=False) GR formulation.

        The GR continuous mode approximates the discrete GR map by integrating the
        production store and routing with the solver. The discrete map carries an
        inherent step delay through the store -> routing -> outlet cascade, which the
        staged explicit solvers reproduce (they route water across one brick per step)
        but the sequential solvers remove (they route the whole cascade within a step),
        shifting the hydrograph far too early. The global default (exponential_euler)
        is sequential, so pin the explicit Heun solver for this mode to stay faithful to
        the reference GR timing, unless the user chose a solver explicitly. Shared by
        GR4J and GR6J.
        """
        if not self.options["discrete"] and "solver" not in kwargs:
            self.solver = "heun_explicit"
            self.settings.set_solver(self.solver)

    def _define_structure(self) -> None:
        """Define the GR4J model structure with all bricks and processes.

        Two equivalent formulations are available via the 'discrete' option:
          - discrete=True (default): the production store and routing are computed
            directly (no ODE solver), reproducing the exact discrete GR4J equations.
          - discrete=False: the production store and routing are integrated by the
            ODE solver. Provided for comparison; it differs from the reference GR4J
            because continuous integration is not the exact discrete map.
        """
        discrete = self.options["discrete"]

        # Glaciers (GSM-style, via the pluggable glacier module): the glacierized
        # area drains through two catchment-level linear reservoirs to the outlet,
        # bypassing the GR production store and routing.
        self._add_glacier_bricks(self._glacier_melt_process())

        # The (single) soil land cover name follows the first non-glacier land cover,
        # defaulting to 'open'; an explicit 'ground' is still accepted (backward
        # compatibility). The soil store is named after it (``<cover>_soil``).
        cover = next(
            (
                name
                for name, cover_type in zip(
                    self.land_cover_names, self.land_cover_types
                )
                if cover_type != "glacier"
            ),
            "open",
        )
        self._cover_name = cover
        soil = f"{cover}_soil"

        # ------------------------------------------------------------------ #
        # Land cover (open areas)
        # ------------------------------------------------------------------ #
        # P–E neutralization: interception sends min(P, E) to atmosphere. The net
        # precipitation Pn is passed instantaneously onward (to the production store
        # in the discrete formulation, or to the soil store in the solver-based one).
        # This mirrors the GR4J paper: "an interception storage of zero capacity".
        self.structure[cover] = {
            "attach_to": "hydro_unit",
            "kind": "land_cover",
            "processes": {
                "interception": {
                    "kind": "interception:gr4j",
                },
                "throughfall": {
                    "kind": "outflow:rest",
                    "target": "production_store" if discrete else soil,
                    "instantaneous": True,
                },
            },
        }

        if discrete:
            self._define_structure_discrete()
        else:
            self._define_structure_solver()

        if self.options["lumped_runoff"]:
            self._lump_runoff_routine()

    def _lump_runoff_routine(self) -> None:
        """Move the interception, production store and routing to the subbasin.

        The land cover of each hydro unit passes its rain and melt on to a subbasin
        brick holding the interception, which then feeds the production store as the
        land cover does otherwise. The subbasin-level processes read the area-weighted
        mean of the hydro unit PET. The bricks keep their names, so the parameters do
        too.
        """
        cover = self._cover_name
        land_cover = self.structure[cover]
        unit_level = {
            cover: {
                **land_cover,
                "processes": {
                    "outflow": {
                        "kind": "outflow:direct",
                        "target": "runoff_input",
                        "instantaneous": True,
                    },
                },
            }
        }
        # The glacier bricks keep their own level: the glacier covers stay on the
        # hydro units, and their reservoirs are already catchment-level bricks.
        glacier_keys = (
            self._glacier_module.land_cover_keys(self._glacier_cover_names)
            if self._glacier_module is not None
            else set()
        )
        glacier_bricks = {
            key: brick for key, brick in self.structure.items() if key in glacier_keys
        }
        # Computed directly as the land cover it replaces, after the hydro units.
        subbasin_level = {
            "runoff_input": {
                "attach_to": "subbasin",
                "kind": "storage",
                "computed_directly": True,
                "processes": land_cover["processes"],
            }
        }
        for key, brick in self.structure.items():
            if key != cover and key not in glacier_keys:
                subbasin_level[key] = {**brick, "attach_to": "subbasin"}
        self.structure = {**glacier_bricks, **unit_level, **subbasin_level}

    def _define_structure_discrete(self) -> None:
        """Discrete (exact) GR4J: production store and routing computed directly."""
        # ------------------------------------------------------------------ #
        # Production store (capacity X1)
        # ------------------------------------------------------------------ #
        # A single discrete process applies the exact per-step update
        # (infiltration Ps, percolation Perc) and routes PR = (Pn − Ps) + Perc to
        # the unit hydrograph input, while the et process draws the evaporation Es
        # to the atmosphere. The brick is computed directly (no ODE solver).
        self.structure["production_store"] = {
            "attach_to": "hydro_unit",
            "kind": "storage",
            "parameters": {"capacity": 350},
            "computed_directly": True,
            "processes": {
                "production": {
                    "kind": "production:gr4j",
                    "target": "uh_input",
                },
                "et": {
                    "kind": "et:gr4j",
                },
            },
        }

        # ------------------------------------------------------------------ #
        # UH input buffer (accumulates PR = Pn − Ps + Perc each timestep)
        # ------------------------------------------------------------------ #
        self.structure["uh_input"] = {
            "attach_to": "hydro_unit",
            "kind": "storage",
            "computed_directly": True,
            "processes": {
                "routing": {
                    "kind": "routing:gr4j",
                    "target": "outlet",
                },
            },
        }

    def _define_structure_solver(self) -> None:
        """Solver-based GR4J (for comparison): bricks integrated by the ODE solver."""
        # ------------------------------------------------------------------ #
        # Ground soil (zero-capacity pass-through)
        # ------------------------------------------------------------------ #
        # Splits Pn into infiltration (Ps → production store) and the direct routing
        # branch (Pn − Ps → UH input). runoff:outflow:rest is the complement of
        # infiltration and must be declared after it.
        self.structure[f"{self._cover_name}_soil"] = {
            "attach_to": "hydro_unit",
            "kind": "storage",
            "processes": {
                "production": {
                    "kind": "infiltration:gr4j",
                    "target": "production_store",
                },
                "runoff": {
                    "kind": "outflow:rest",
                    "target": "uh_input",
                },
            },
        }

        # ------------------------------------------------------------------ #
        # Production store (capacity X1): percolation and ET integrated by the solver
        # ------------------------------------------------------------------ #
        self.structure["production_store"] = {
            "attach_to": "hydro_unit",
            "kind": "storage",
            "parameters": {"capacity": 350},
            "processes": {
                "percolation": {
                    "kind": "percolation:gr4j",
                    "target": "uh_input",
                },
                "et": {
                    "kind": "et:gr4j",
                },
            },
        }

        # ------------------------------------------------------------------ #
        # UH input buffer
        # ------------------------------------------------------------------ #
        self.structure["uh_input"] = {
            "attach_to": "hydro_unit",
            "kind": "storage",
            "processes": {
                "routing": {
                    "kind": "routing:gr4j",
                    "target": "outlet",
                },
            },
        }

    def _define_parameter_aliases(self) -> None:
        """Define user-friendly parameter aliases for the GR4J model."""
        self.parameter_aliases = {
            "production_store:capacity": ["X1"]
            # Others were already defined in parameter specs.
        }
        # Glacier reservoir response factors (k_snow, k_ice), from the glacier module.
        self._add_glacier_parameter_aliases()

        sp = f"{self._cover_name}_snowpack"
        if self.options["snow_melt_process"] == "melt:cemaneige":
            self.parameter_aliases.update(
                {
                    f"{sp}:degree_day_factor": ["Kf"],
                    f"{sp}:cold_content_factor": ["CTG"],
                    f"{sp}:melting_temperature": ["Tmelt"],
                    f"{sp}:mean_annual_snow": ["Cn"],
                }
            )
        elif self.options["snow_melt_process"] == "melt:degree_day":
            self.parameter_aliases.update(
                {
                    f"{sp}:degree_day_factor": ["a_snow", "Kf"],
                    f"{sp}:melting_temperature": ["Tmelt"],
                }
            )
        elif self.options["snow_melt_process"] == "melt:degree_day_aspect":
            self.parameter_aliases.update(
                {
                    f"{sp}:degree_day_factor_n": ["a_snow_n", "kf_n"],
                    f"{sp}:degree_day_factor_s": ["a_snow_s", "kf_s"],
                    f"{sp}:degree_day_factor_ew": ["a_snow_ew", "kf_ew"],
                    f"{sp}:melting_temperature": ["Tmelt"],
                }
            )
        elif self.options["snow_melt_process"] == "melt:temperature_index":
            self.parameter_aliases.update(
                {
                    f"{sp}:melt_factor": ["a_snow", "Kf"],
                    f"{sp}:melting_temperature": ["Tmelt"],
                }
            )

    def _define_parameter_constraints(self) -> None:
        """Define parameter constraints for the GR4J model."""
        # X4 must be positive (enforced by the routing process)
        self.parameter_constraints = []

    def _define_parameter_transforms(self) -> None:
        """Define real <-> transformed parameter mappings for the GR4J model.

        Some parameters calibrate better when the optimizer searches a transformed
        space while the model keeps the real value. Each entry maps a parameter
        (by ``component:name`` or alias) to a ``(to_transformed, to_real)`` pair of
        monotonic callables. The real value is always what is sent to the C++ engine.

        X1, X2 and X3 follow the airGR ``TransfoParam_GR4J`` transforms (Coron et
        al., 2017): X1/X3 in log space, X2 via the inverse hyperbolic sine (it spans
        negative to positive exchange). X4 uses the original GR4J spreadsheet
        transform, real = exp(t) + 0.5 (inverse log(X4 - 0.5)), which is log-like and
        enforces the physical floor X4 > 0.5.

        Both X1 and X4 use a log that is undefined at their default lower bounds
        (X1 at 0, X4 at 0.5), so those lower bounds are raised via ``parameter_ranges``
        (X4 to 0.51, the minimum useful unit-hydrograph length). Only the lower bound
        is overridden; the upper bound keeps flowing from the parameter specs.
        """
        self.parameter_ranges = {
            # X1's log transform needs X1 > 0; raise the lower bound (spec min is 0).
            "production_store:capacity": (1.0, None),
            # X4's log(X4 - 0.5) transform needs X4 > 0.5; raise the lower bound to
            # the minimum useful UH length (spec min is 0.5).
            "uh_input:uh_base_time": (0.51, None),
        }
        self.parameter_transforms = {
            # X1 (production store capacity): log space (X1 > 0, see parameter_ranges).
            "production_store:capacity": (math.log, math.exp, "log"),
            # X2 (groundwater exchange): inverse hyperbolic sine (handles sign).
            "uh_input:exchange_factor": (math.asinh, math.sinh, "asinh"),
            # X3 (routing store capacity): log space (X3 > 0).
            "uh_input:routing_capacity": (math.log, math.exp, "log"),
            # X4 (unit hydrograph time base): original GR4J spreadsheet transform,
            # real = exp(t) + 0.5 (inverse log(X4 - 0.5)); needs X4 > 0.5.
            "uh_input:uh_base_time": (
                lambda x4: math.log(x4 - 0.5),  # real -> transformed
                lambda t: math.exp(t) + 0.5,  # transformed -> real
            ),
        }

    def _set_specific_options(self, kwargs: dict[str, Any]) -> None:
        """Set GR4J-specific configuration options."""
        if "discrete" in kwargs:
            val = kwargs["discrete"]
            if not isinstance(val, bool):
                raise ConfigurationError(
                    f"The option 'discrete' must be a boolean (got '{val}').",
                    item_name="discrete",
                    item_value=val,
                    reason="Invalid option value",
                )
            self.options["discrete"] = val

        if "snow_melt_process" in kwargs:
            allowed = (
                None,
                "melt:degree_day",
                "melt:degree_day_aspect",
                "melt:temperature_index",
                "melt:cemaneige",
            )
            val = kwargs["snow_melt_process"]
            if val not in allowed:
                raise ConfigurationError(
                    f"The option 'snow_melt_process' value '{val}' is not "
                    f"recognised in {type(self).__name__}. Allowed values: {allowed}",
                    item_name="snow_melt_process",
                    item_value=val,
                    reason="Invalid option value",
                )
            self.options["snow_melt_process"] = val
