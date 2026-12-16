from __future__ import annotations

import logging
import math
from typing import Any

from hydrobricks._exceptions import ModelError
from hydrobricks.models.gr4j import GR4J
from hydrobricks.models.model import Model

logger = logging.getLogger(__name__)


class GR6J(GR4J):
    """GR6J daily rainfall-runoff model (Pushpalatha et al., 2011).

    GR6J extends GR4J with two changes aimed at improving low-flow simulation,
    while keeping the production store, interception, throughfall and ET identical
    to GR4J:

      - a threshold-based groundwater exchange ``F = X2 (R/X3 - X5)`` (the GR5J
        formulation), and
      - an additional exponential routing store (coefficient X6) placed in
        parallel to the power routing store. The UH1 output is split 60% to the
        power store and 40% to the exponential store.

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
    X5 : float
        Groundwater exchange threshold [-]. Sets the routing-store filling ratio at
        which the exchange changes sign.
    X6 : float
        Exponential store coefficient [mm]. Must be > 0.

    Options
    -------
    discrete : bool
        Build method for the production store and routing. True (default) computes
        them directly, reproducing the exact discrete equations. False integrates
        them with the ODE solver (provided for comparison). In this mode the model
        defaults to the ``heun_explicit`` solver rather than the global default: the
        sequential solvers route the whole store-routing cascade within a single step
        and would shift the hydrograph too early. Pass ``solver=`` explicitly to
        override.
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
    snow_water_retention_process, snow_refreezing_process, rain_to_snowpack
        The snowpack liquid water options, as in :class:`~hydrobricks.models.GR4J`.
    glacier_infinite_storage, glacier_module, snow_ice_transformation
        The glacier options, as in :class:`~hydrobricks.models.GR4J`: ``glacier``
        covers follow the GSM, draining to the outlet through two linear reservoirs
        (``k_snow``, ``k_ice``) that bypass the GR stores.
    """

    def __init__(self, name: str = "gr6j", **kwargs: Any) -> None:
        # Mirror GR4J.__init__ so the error message and option defaults are correct
        # for GR6J; the structure/alias/transform hooks below are overridden.
        Model.__init__(self, name=name, **kwargs)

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
            raise ModelError(f"GR6J model initialization raised an exception: {err}")

    def _define_structure_discrete(self) -> None:
        """Discrete (exact) GR6J: same as GR4J but routed by GR6J routing."""
        super()._define_structure_discrete()
        self.structure["uh_input"]["processes"]["routing"]["kind"] = "routing:gr6j"

    def _define_structure_solver(self) -> None:
        """Solver-based GR6J (for comparison): same as GR4J but with GR6J routing."""
        super()._define_structure_solver()
        self.structure["uh_input"]["processes"]["routing"]["kind"] = "routing:gr6j"

    def _define_parameter_aliases(self) -> None:
        """Define user-friendly parameter aliases for the GR6J model (X1-X6)."""
        super()._define_parameter_aliases()

    def _define_parameter_transforms(self) -> None:
        """Define real <-> transformed parameter mappings for the GR6J model.

        Inherits the GR4J transforms (X1-X4) and adds:
          - X5 (exchange threshold): inverse hyperbolic sine (spans negative to
            positive, like X2).
          - X6 (exponential store coefficient): log space (X6 > 0).
        """
        super()._define_parameter_transforms()
        self.parameter_transforms.update(
            {
                "uh_input:exchange_threshold": (math.asinh, math.sinh, "asinh"),
                "uh_input:exp_store_coeff": (math.log, math.exp, "log"),
            }
        )
