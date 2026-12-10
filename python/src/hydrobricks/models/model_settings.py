from typing import Any

from hydrobricks._exceptions import ConfigurationError
from hydrobricks._hydrobricks import SettingsModel
from hydrobricks.land_covers import (
    GENERIC_COVER_ALIASES,
    GENERIC_SOIL_COVER_TYPES,
    WATER_COVER_TYPE,
)


class ModelSettings:
    """Base class for the model settings"""

    def __init__(
        self,
        solver: str = "exponential_euler",
        record_all: bool = False,
        channel_routing: str = "none",
        route_local_runoff: bool = False,
        **kwargs: Any,
    ) -> None:
        """
        Parameters
        ----------
        solver
            Numerical solver used to integrate the reservoir ODEs. One of:

            - ``"crank_nicolson"`` (alias ``"trapezoidal"``) --
              implicit trapezoidal rule, second-order and unconditionally
              stable for any process; no transit lag.
            - ``"heun_explicit"`` -- explicit, second-order; good
              accuracy/cost compromise but only conditionally stable.
            - ``"euler_explicit"`` -- explicit, first-order; fastest but
              least accurate and only conditionally stable.
            - ``"runge_kutta"`` (alias ``"rk4"``) -- explicit, fourth-order
              for smooth dynamics; conditionally stable.
            - ``"analytic_linear"`` (alias ``"analytic"``) -- exact
              integration of linear reservoirs; unconditionally stable, no
              transit lag.
            - ``"implicit_euler"`` (alias ``"euler_implicit"``) -- backward
              Euler, first-order; unconditionally stable for any process, no
              transit lag; most robust for very stiff reservoirs.
            - ``"exponential_euler"`` -- default; analytic integration of the
              per-step linearized system; unconditionally stable, no
              transit lag.

            See the solvers documentation for details and guidance on how to
            choose: https://hydrobricks.readthedocs.io/en/latest/doc/solvers.html
        record_all
            Record all state and flux values
        channel_routing
            Channel routing scheme between the subbasins of a river network (see
            :meth:`set_channel_routing`). Default: ``"none"``
        route_local_runoff
            Whether a subbasin's own runoff travels through half of its reach
            instead of joining at its outlet. Default: False
        kwargs
            Keyword arguments
        """
        self.settings: SettingsModel = SettingsModel()
        self.settings.log_all(record_all)
        self.settings.set_solver(solver)
        self.settings.set_channel_routing(channel_routing, route_local_runoff)

    def set_channel_routing(
        self, scheme: str, route_local_runoff: bool = False
    ) -> None:
        """
        Set the channel routing scheme between the subbasins of a river network.

        This is the routing along the reaches of the network, not the in-catchment
        ``routing:*`` processes of a model structure (unit hydrographs, MAXBAS, ...).

        Parameters
        ----------
        scheme
            One of:

            - ``"none"`` -- the water leaving a subbasin reaches the outlet of the
              downstream subbasin within the same time step (default).
            - ``"lag"`` -- pure translation by the travel time ``length / celerity``
              of each reach.
            - ``"muskingum"`` -- the Muskingum method with ``K = length / celerity``
              and the weighting factor ``x``.
            - ``"muskingum_cunge"`` -- the Muskingum method with ``K`` and ``x``
              derived at every time step from the channel geometry (reach length,
              slope, width and Manning roughness) and the discharge, so nothing has
              to be calibrated.

            The reach ``length`` [m] and ``slope`` [m/m] are subbasin properties;
            ``celerity`` [m/s], ``x`` [-], ``width`` [m] and ``manning``
            [s/m^(1/3)] are model parameters (component ``channel``), which the
            subbasin properties ``celerity``, ``muskingum_x``, ``width`` and
            ``manning`` override reach by reach. With ``lag`` and ``muskingum``,
            a non-zero ``celerity_exponent`` makes the celerity vary with the
            discharge, as ``celerity (Q / reference_discharge) ** exponent``.

        route_local_runoff
            Whether a subbasin's own runoff travels through half of its reach
            (it is generated along the reach, so it travels half of it on average)
            instead of joining at its outlet with no delay. Default: False
        """
        self.settings.set_channel_routing(scheme, route_local_runoff)

    def set_solver(self, solver: str) -> None:
        """
        Set the numerical solver.

        Parameters
        ----------
        solver
            Name (or alias) of the numerical solver used to integrate the
            reservoir ODEs. See :meth:`__init__` for the list of choices, or
            the solvers documentation:
            https://hydrobricks.readthedocs.io/en/latest/doc/solvers.html
        """
        self.settings.set_solver(solver)

    def set_timer(
        self,
        start_date: str,
        end_date: str,
        time_step: int = 1,
        time_step_unit: str = "day",
    ) -> None:
        """
        Set the timer

        Parameters
        ----------
        start_date
            Start date of the simulation
        end_date
            End date of the simulation
        time_step
            Time step
        time_step_unit
            Time step unit
        """
        self.settings.set_timer(start_date, end_date, int(time_step), time_step_unit)

    def set_spinup_days(self, days: int) -> None:
        """
        Set the spin-up duration.

        The first days of the modelling period are replayed (unlogged) on every run
        to initialize the states, then the run restarts at the period start.

        Parameters
        ----------
        days
            Number of days of the modelling period replayed as spin-up.
        """
        self.settings.set_spinup_days(int(days))

    def set_parameter_value(self, component: str, name: str, value: float) -> bool:
        """
        Set a parameter value

        Parameters
        ----------
        component
            Name of the component
        name
            Name of the parameter
        value
            Value of the parameter

        Returns
        -------
        True if the parameter was set successfully, False otherwise.
        """
        return self.settings.set_parameter_value(component, name, float(value))

    def set_parameter_monthly_values(
        self, component: str, name: str, values: list[float]
    ) -> bool:
        """
        Set 12 monthly values for a parameter (time-varying over the year).

        Parameters
        ----------
        component
            Name of the component (a comma-separated list sets several components).
        name
            Name of the parameter.
        values
            The 12 monthly values (January to December).

        Returns
        -------
        True if the parameter was set successfully, False otherwise.
        """
        return self.settings.set_parameter_monthly_values(
            component, name, [float(v) for v in values]
        )

    def set_parameter_spatial_from_property(
        self, component: str, name: str, property_name: str
    ) -> None:
        """
        Bind a parameter to a per-unit hydro-unit property (spatial parameter).

        Parameters
        ----------
        component
            Name of the component (brick) owning the parameter.
        name
            Name of the parameter.
        property_name
            Name of the hydro-unit property holding the per-unit values.
        """
        self.settings.set_parameter_spatial_from_property(
            component, name, property_name
        )

    def set_parameter_spatial_monthly_from_properties(
        self, component: str, name: str, property_names: list[str]
    ) -> None:
        """
        Bind a parameter to 12 per-unit hydro-unit properties, one per calendar month.

        Each hydro unit then follows its own monthly series for this parameter.

        Parameters
        ----------
        component
            Name of the component (brick) owning the parameter.
        name
            Name of the parameter.
        property_names
            Names of the 12 hydro-unit properties holding the per-unit values, from
            January to December.
        """
        self.settings.set_parameter_spatial_monthly_from_properties(
            component, name, [str(p) for p in property_names]
        )

    def get_structure(self) -> list:
        """
        Export the model structure (bricks, processes, fluxes, splitters).

        Returns
        -------
        A list of structure-variant dicts (see SettingsModel.get_structure in the C++
        bindings); used to build the model structure graph.
        """
        return self.settings.get_structure()

    def generate_base_structure(
        self,
        land_cover_names: list[str],
        land_cover_types: list[str],
        with_snow: bool = True,
        snow_melt_process: str = "melt:degree_day",
        snow_rain_process: str | None = None,
        snow_ice_transformation: str | None = None,
        snow_redistribution: str | None = None,
        snow_redistribution_liquid_water: bool = False,
        snow_water_retention_process: str | None = None,
        snow_refreezing_process: str | None = None,
        snow_sublimation_process: str | None = None,
        rain_to_snowpack: bool = False,
        forest_interception: bool = False,
        canopy_interception_process: str = "outflow:threshold",
        canopy_et_process: str = "et:open_water",
        interception_covers: list[str] | None = None,
    ) -> None:
        """
        Generate basic elements

        Parameters
        ----------
        land_cover_names
            List of land cover names
        land_cover_types
            List of land cover types
        with_snow
            Account for snow
        snow_melt_process
            Snow melt process
        snow_rain_process
            Rain/snow partitioning method (overrides the
            default derived from snow_melt_process)
        snow_ice_transformation
            Snow and ice transformation method (optional)
        snow_redistribution
            Snow redistribution method (optional)
        snow_redistribution_liquid_water
            Move the liquid water held in the snowpack with its snow (needs
            snow_redistribution and snow_water_retention_process; ignored otherwise).
        snow_water_retention_process
            Outflow process of the snowpack liquid water storage (optional). When
            provided, the snowpacks are generated with liquid water retention: the
            melt water is kept in the snowpack water container and released by the
            given process (e.g. 'outflow:snow_holding').
        snow_refreezing_process
            Refreezing process of the retained liquid water (optional; requires
            snow_water_retention_process). E.g. 'refreeze:degree_day'.
        snow_sublimation_process
            Sublimation process removing snow water equivalent directly to the
            atmosphere (optional). One of 'sublimation:constant' or
            'sublimation:pet'.
        rain_to_snowpack
            Route the rain to the snowpack liquid water storage instead of the
            land cover (requires snow_water_retention_process).
            The rain is retained in the snowpack (up to the holding capacity)
            and exposed to refreezing; without snow, it reaches the land cover
            within the same time step.
        forest_interception
            Add a canopy interception store on each ``forest`` land cover (default
            False). When False, forest covers behave like a generic soil cover.
        canopy_interception_process
            Throughfall process of the forest canopy (default 'outflow:threshold',
            fill-then-spill). Use 'interception:menzel' for the PREVAH asymptotic
            filling (Menzel, 1997).
        canopy_et_process
            Evaporation process of the forest canopy (default 'et:open_water', the
            potential rate). Use 'et:open_water_prevah' to apply PREVAH's
            snow-albedo reduction of the potential rate.
        interception_covers
            Names of the land covers to equip with a canopy interception store
            (default None: the covers of type ``forest`` when forest_interception
            is enabled). PREVAH applies interception to every vegetated cover, not
            only forests; list the cover names here to reproduce that. Providing a
            list activates the interception regardless of forest_interception.
        """
        if len(land_cover_names) != len(land_cover_types):
            raise ConfigurationError(
                "The length of the land cover names and types do not match.",
                reason="Mismatched array sizes",
            )

        # Precipitation
        if snow_rain_process is not None:
            splitter_type = snow_rain_process
        elif snow_melt_process == "melt:cemaneige":
            splitter_type = "snow_rain:cemaneige"
        else:
            splitter_type = "snow_rain:linear"
        self.settings.generate_precipitation_splitters(with_snow, splitter_type)

        # Add the land covers, each by its own name: generic-behaviour covers (incl.
        # forest, which is generic plus a canopy) map to the generic_land_cover brick,
        # while special covers (e.g. glacier) keep their type. Several generic covers
        # can coexist (e.g. open and forest), each getting its own snowpack and
        # soil routine.
        # Covers that map to the generic land-cover brick: the generic aliases
        # (open/ground/...), the generic soil covers (wetland, urban, rock), and the
        # covers whose special behaviour is layered on top of a generic brick (forest =
        # generic + optional canopy; water = generic + open-water routine).
        generic_covers = (
            GENERIC_COVER_ALIASES
            | GENERIC_SOIL_COVER_TYPES
            | {WATER_COVER_TYPE, "forest"}
        )
        for cover_type, cover_name in zip(land_cover_types, land_cover_names):
            if cover_type in generic_covers:
                self.settings.add_land_cover_brick(cover_name, "generic_land_cover")
            else:
                self.settings.add_land_cover_brick(cover_name, cover_type)

        # Forest canopy interception (opt-in), on the rain path upstream of the
        # snowpack. Generated before the snowpacks so the canopy (a surface component)
        # is declared/computed before the snowpack it feeds; the throughfall rejoins the
        # original rain target (the snowpack when the rain is routed to it, otherwise
        # the land cover). When disabled, forest covers behave like a generic soil cover
        # and interception can be accounter for through ET correction.
        if interception_covers is not None:
            unknown = set(interception_covers) - set(land_cover_names)
            if unknown:
                raise ConfigurationError(
                    f"Unknown land cover(s) in interception_covers: {sorted(unknown)}.",
                    item_name="interception_covers",
                    reason="Cover name not in land_cover_names",
                )
            covers_with_canopy = list(interception_covers)
        elif forest_interception:
            covers_with_canopy = [
                cover_name
                for cover_type, cover_name in zip(land_cover_types, land_cover_names)
                if cover_type == "forest"
            ]
        else:
            covers_with_canopy = []
        rain_to_snowpack_active = with_snow and rain_to_snowpack
        for cover_name in covers_with_canopy:
            if rain_to_snowpack_active:
                throughfall_target = f"{cover_name}_snowpack"
            else:
                throughfall_target = cover_name
            self.settings.generate_canopy_interception(
                cover_name,
                throughfall_target,
                canopy_interception_process,
                canopy_et_process,
            )

        # Snowpack
        if with_snow:
            if snow_refreezing_process and not snow_water_retention_process:
                raise ConfigurationError(
                    "Snow refreezing requires a snow water retention process.",
                    item_name="snow_refreezing_process",
                    item_value=snow_refreezing_process,
                    reason="Missing snow water retention process",
                )
            if rain_to_snowpack and not snow_water_retention_process:
                raise ConfigurationError(
                    "Routing the rain to the snowpacks requires a snow water "
                    "retention process.",
                    item_name="rain_to_snowpack",
                    item_value=rain_to_snowpack,
                    reason="Missing snow water retention process",
                )
            if snow_water_retention_process:
                self.settings.generate_snowpacks_with_water_retention(
                    snow_melt_process,
                    snow_water_retention_process,
                    rain_to_snowpack,
                )
                if snow_refreezing_process:
                    self.settings.add_snowpack_refreezing(snow_refreezing_process)
            else:
                self.settings.generate_snowpacks(snow_melt_process)
            if snow_ice_transformation:
                self.settings.add_snow_ice_transformation(snow_ice_transformation)
            if snow_redistribution:
                self.settings.add_snow_redistribution(
                    snow_redistribution,
                    move_liquid_water=bool(
                        snow_redistribution_liquid_water
                        and snow_water_retention_process
                    ),
                )
            if snow_sublimation_process:
                self.settings.add_snowpack_sublimation(snow_sublimation_process)

    def add_land_cover_brick(self, name: str, kind: str) -> None:
        """
        Add a land cover brick

        Parameters
        ----------
        name
            Name of the land cover brick
        kind
            Type of the land cover brick
        """
        self.settings.add_land_cover_brick(name, kind)

    def add_hydro_unit_brick(self, name: str, kind: str) -> None:
        """
        Add a hydro unit brick

        Parameters
        ----------
        name
            Name of the hydro unit brick
        kind
            Type of the hydro unit brick
        """
        self.settings.add_hydro_unit_brick(name, kind)

    def add_subbasin_brick(self, name: str, kind: str) -> None:
        """
        Add a sub basin brick

        Parameters
        ----------
        name
            Name of the sub basin brick
        kind
            Type of the sub basin brick
        """
        self.settings.add_subbasin_brick(name, kind)

    # Former spelling, kept for one release.
    add_sub_basin_brick = add_subbasin_brick

    def select_hydro_unit_brick(self, name: str) -> None:
        """
        Select a hydro unit brick

        Parameters
        ----------
        name
            Name of the hydro unit brick
        """
        self.settings.select_hydro_unit_brick(name)

    def add_brick_process(
        self,
        name: str,
        kind: str,
        target: str = "",
        log: bool = False,
        instantaneous: bool = False,
    ) -> None:
        """
        Add a brick process

        Parameters
        ----------
        name
            Name of the brick process
        kind
            Type of the brick process
        target
            Target of the process output
        log
            Log the brick process
        instantaneous
            Process outputs are instantaneous
        """
        self.settings.add_brick_process(name, kind, target, log)

        # Define output as static
        if kind in ["outflow:direct", "outflow:rest"]:
            self.settings.set_process_outputs_as_static()

        # Define output as instantaneous
        if instantaneous:
            self.settings.set_process_outputs_as_instantaneous()

    def add_process_output(self, target: str) -> None:
        """
        Add an extra output target to the most recently added process.

        Parameters
        ----------
        target
            Target brick of the additional output.
        """
        self.settings.add_process_output(target)

    def set_process_gate_brick(self, name: str) -> None:
        """
        Set the gate brick of the most recently added process.

        The gate brick's state modulates the process rate without receiving its
        flux (e.g. the soil moisture store gating the PREVAH percolation).

        Parameters
        ----------
        name
            Name of the gate brick.
        """
        self.settings.set_process_gate_brick(name)

    def add_brick_parameter(
        self, name: str, value: int | float | bool, kind: str = "constant"
    ) -> None:
        """
        Add a brick parameter

        Parameters
        ----------
        name
            Name of the brick parameter
        value
            Value of the brick parameter
        kind
            Type of the brick parameter (for now has to be 'constant')
        """
        self.settings.add_brick_parameter(name, float(value), kind)

    def set_current_brick_computed_directly(self) -> None:
        """
        Mark the selected brick as computed directly (explicitly, without the ODE
        solver). Used for fully explicit formulations such as the GR4J production
        store and routing, where processes apply an exact discrete update each step.
        """
        self.settings.set_current_brick_computed_directly()

    def set_current_brick_area_of(self, land_cover: str) -> None:
        """
        Make the selected brick represent the area of a land cover.

        For a per-cover store (e.g. a per-land-cover soil moisture store): its
        capacity parameter applies to that cover's area, and the capacity and the
        evapotranspiration are scaled by the cover's area fraction in each hydro unit
        (zero where the cover is absent). The fraction is read live, so land cover
        changes apply during the run.

        Parameters
        ----------
        land_cover
            Name of the land cover.
        """
        self.settings.set_current_brick_area_of(land_cover)

    def add_process_parameter(
        self, name: str, value: int | float | bool, kind: str = "constant"
    ) -> None:
        """
        Add a process parameter

        Parameters
        ----------
        name
            Name of the process parameter
        value
            Value of the process parameter
        kind
            Type of the process parameter (for now has to be 'constant')
        """
        self.settings.add_process_parameter(name, float(value), kind)

    def add_logging_to(self, item: str) -> None:
        """
        Add logging to an item

        Parameters
        ----------
        item
            Name of the item
        """
        self.settings.add_logging_to(item)

    def record_fractions(self, record: bool = True) -> None:
        """
        Record the time-varying land-cover fractions.

        Enabled automatically with ``record_all``; can be enabled on its own for
        selective recording (e.g. when an auxiliary observation needs the land-cover
        areas without logging every component).

        Parameters
        ----------
        record
            True to record the fractions.
        """
        self.settings.record_fractions(record)

    def record_brick_state(self, brick: str, item: str) -> None:
        """
        Record a state (e.g. a content) of a hydro-unit brick.

        Parameters
        ----------
        brick
            Name of the brick (e.g. ``'glacier_snowpack'``).
        item
            Name of the item to log (e.g. ``'snow_content'``). The recorded label
            is ``'{brick}:{item}'``.
        """
        self.settings.select_hydro_unit_brick(brick)
        self.settings.add_brick_logging(item)

    def record_process_output(
        self, brick: str, process: str, item: str = "output"
    ) -> None:
        """
        Record an output of a process of a hydro-unit brick.

        Parameters
        ----------
        brick
            Name of the brick holding the process (e.g. ``'glacier'``).
        process
            Name of the process (e.g. ``'melt'``).
        item
            Name of the item to log (default ``'output'``). The recorded label is
            ``'{brick}:{process}:{item}'``.
        """
        self.settings.select_hydro_unit_brick(brick)
        self.settings.select_process(process)
        self.settings.add_process_logging(item)

    def add_structure(self) -> int:
        """
        Add a new (empty) model-structure variant and select it.

        Subsequent structure-building calls populate the newly selected structure.
        Units are auto-assigned (in the core) to the variant matching their land
        covers.

        Returns
        -------
        The id of the newly created structure.
        """
        return self.settings.add_structure()

    def set_process_outputs_as_instantaneous(self) -> None:
        """Set all process outputs as instantaneous"""
        self.settings.set_process_outputs_as_instantaneous()

    def set_process_outputs_as_static(self) -> None:
        """Set all process outputs as static"""
        self.settings.set_process_outputs_as_static()
