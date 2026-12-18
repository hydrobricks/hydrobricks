.. _basics:

The basics
==========

Model structure
---------------

Hydrobricks models are built from three kinds of objects: **bricks**,
**processes**, and **fluxes**.

A **brick** is any storage that holds water — a snowpack, a glacier, a soil
reservoir, and so on. Each brick can contain multiple water containers: the
snowpack, for instance, tracks snow and liquid water separately.

A **process** extracts water from a brick. Snowmelt, evapotranspiration (ET),
and reservoir outflow are all processes. Each brick can have one or more
processes assigned to it.

A **flux** carries extracted water somewhere: to another brick, to the
atmosphere, or to the basin outlet. Together, bricks, processes, and fluxes
form a directed water-transport graph that is solved at each time step.

Currently, only pre-built model structures are available. An instance is
created by calling the model class with the desired options:

.. code-block:: python

   socont = models.Socont(soil_storage_nb=2)

The available models and their options are described on the
:ref:`models page <models>`.


.. _inspecting-structure:

Inspecting the structure
~~~~~~~~~~~~~~~~~~~~~~~~~~

The structure of a model can be inspected right after construction (no ``setup()`` or
``run()`` needed). It reflects the complete structure, including the auto-generated parts
(snow routine, precipitation splitters, forest canopy, glacier reservoirs), and each flux
is labelled with the **process** that withdraws the water.

.. code-block:: python

   model = models.HBV96()

   # Textual summary (à la model.summary() in deep-learning frameworks)
   model.print_structure()

   # A serializable graph object
   graph = model.get_structure_graph()
   graph.to_dict()      # nested dict (nodes + edges)
   graph.to_json()      # JSON string
   graph.to_yaml()      # YAML string
   graph.to_dot()       # Graphviz DOT string (no extra dependency)

   # A rendered diagram (requires the optional `graphviz` package)
   model.plot_structure('model_structure', fmt='png')

The diagram can be tuned with several options (also available on
``graph.plot()`` / ``graph.to_dot()``):

.. code-block:: python

   model.plot_structure(
       'model_structure',
       fmt='pdf',           # 'png', 'pdf' or 'svg' ('pdf'/'svg' are vector = sharpest)
       dpi=200,             # raster resolution for PNG (default 150); ignored for vector
       with_forcing=False,  # drop the meteo forcing inputs for a cleaner diagram
       legend=False,        # omit the legend
       nodesep=0.8,         # spacing between nodes in a rank
       ranksep=1.0,         # spacing between ranks
       structure_id=2,      # which structure variant to draw
   )

Models with glacier or open-water covers define several structure *variants* (e.g. a
glacier-free base and a with-glacier variant); pass ``structure_id=`` to inspect a
specific one. ``with_forcing`` is also available on ``get_structure_graph()``.


.. _spatial-structure:

Spatial structure
-----------------

.. _catchment-class:

The Catchment object
~~~~~~~~~~~~~~~~~~~~~

:class:`Catchment` is the central object for defining the study area. It is
initialized with a catchment outline shapefile and then provides access to the
DEM, hydro unit properties, and the preprocessing sub-modules:

* ``catchment.topography`` — slope, aspect, hillshade
  (see :ref:`catchment-topography`)
* ``catchment.discretization`` — splitting the catchment into hydro units
  (see :ref:`catchment-discretization`)
* ``catchment.connectivity`` — lateral connectivity between units
  (see :ref:`catchment-connectivity`)
* ``catchment.solar_radiation`` — potential direct solar radiation
  (see :ref:`potential-solar-radiation`)

.. code-block:: python

   import hydrobricks as hb

   catchment = hb.Catchment(outline='path/to/watershed.shp')
   catchment.extract_dem('path/to/dem.tif')

``Catchment`` can also be used as a context manager to ensure file handles are
released automatically when preprocessing is complete:

.. code-block:: python

   with hb.Catchment(outline='path/to/watershed.shp') as catchment:
       catchment.extract_dem('path/to/dem.tif')
       ...

See the :ref:`API reference <api_catchment>` for the full method list.


Hydro units
~~~~~~~~~~~~

The catchment is discretized into sub-units called **hydro units**, which can
represent elevation bands, hydrological response units (HRUs), raster pixels,
or any other spatial partition. Hydro units can be defined in two ways: loaded
from a CSV file, or generated automatically from a DEM.

.. image:: images/hydro_units.png
   :alt: Example of discretization of a catchment into hydro units.
   :width: 680px
   :align: center

*Example of discretization of a catchment based on (a) elevation bands,
(b) aspect, and (c) potential solar radiation. Aspect or potential 
solar radiation is then combined with elevation bands to form hydro units. 
Source:* :cite:t:`Argentin2025`


Loading hydro units from a CSV file
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The simplest way to define hydro units is to load them from a CSV file. At
minimum, the file must contain the area and mean elevation of each unit:

.. code-block:: python

   hydro_units = hb.HydroUnits()
   hydro_units.load_from_csv(
      'path/to/file.csv', 
      column_elevation='elevation', 
      column_area='area'
   )

The CSV must have two header rows: the first with column names, the second
with units. A minimal example:

.. code-block:: text
   :caption: Example of a CSV file with hydro unit areas.

   num, elevation, area
   -, m, m^2
   0, 790, 2457500
   1, 840, 4481250
   2, 890, 5630625
   3, 940, 5598125
   4, 990, 4551250
   5, 1040, 4579375
   6, 1090, 4128125
   7, 1140, 4807500
   8, 1190, 4643750
   9, 1240, 4662500
   10, 1290, 4158750
   11, 1340, 3496875
   12, 1390, 2361250

.. _hydro-unit-properties:

Units of the hydro unit properties
**********************************

The known properties are stored in a standard unit, and values given in another
unit are converted when they are loaded:

* ``area``: m² (e.g. km² in the file is converted)
* ``elevation``, ``elevation_min``, ``elevation_max``, ``elevation_mean``: m
* ``slope``, ``slope_min``, ``slope_max``, ``aspect``, ``latitude``, ``longitude``:
  degrees
* the land cover fractions (``fraction-<cover>``): fraction

A unit that cannot be converted to the standard one (e.g. an area in mm) is
rejected. Any other property keeps the unit it is given in, which the model
converts when a process reads it.

The properties are read with ``get()`` and their unit with ``get_unit()``, and
added (or replaced) with ``add_property()``, which takes the unit:

.. code-block:: python

   hydro_units.get('elevation')             # one value per hydro unit, in m
   hydro_units.get_unit('area')             # -> 'm2'
   hydro_units.add_property('fc', field_capacities, 'mm')

``hydro_units.hydro_units`` gives a copy of the whole table, one column per
property, and ``to_dataframe(with_units=True)`` the same table with the
(property, unit) columns of the CSV files. Editing these copies does not change
the hydro units.

Hydro units can also be built from a DataFrame, with the units given apart:
``hb.HydroUnits(data=df, units={'area': 'km2', 'fc': 'mm'})``. A known property
without a unit is taken to be in its standard unit.

By default, each hydro unit has a single ``open`` land cover. Catchments
with glaciers or other distinct surface types require multiple land covers.
Each land cover has a type (which determines its physical behaviour) and a
name (which distinguishes it from other land covers of the same type).

The available land cover types are:

* ``open`` (aliases ``ground``, ``generic``, ``generic_land_cover``): the default
  soil-bearing surface — the HBV "open areas" class; its behaviour comes entirely from
  the processes the model attaches to it. (``ground`` was the former default and is kept
  as an alias for backward compatibility.)
* ``glacier``: a glacierized surface with ice melt, handled by the model's
  :ref:`glacier module <glacier-modules>` (e.g. draining to dedicated reservoirs).
* ``forest``: a soil-bearing surface that can optionally intercept rain in a canopy
  store (HBV only, enabled with ``forest_interception=True``; see
  :ref:`HBV land covers <hbv-land-covers>`).
* ``water``: an exclusive open-water surface — all precipitation enters the open water,
  which evaporates at the potential rate and drains through a linear outflow (HBV only).
  (The name ``lake`` is reserved for a future distinct cover — a regulated lake or
  reservoir with its own release rules — and is not accepted as a cover type.)
* ``wetland``, ``urban``, ``rock``: generic soil covers. They behave like ``open`` (the
  same soil routine) but keep a distinct identity for the land-cover extraction, the
  labelling and their own per-cover parameters, and a model may give them a specific
  behaviour — :ref:`PREVAH-UniBE <prevah-unibe>` routes part of a ``wetland`` cover's
  input straight to the groundwater. They are accepted by every model that accepts
  ``open``.

Which types a given model accepts depends on the model (see :ref:`Models <models>`);
all models support ``open`` and ``glacier``. For example, a catchment with bare-ice
and debris-covered glacier areas uses three land covers:

.. code-block:: python

   land_cover_names = ['open', 'glacier_ice', 'glacier_debris']
   land_cover_types = ['open', 'glacier', 'glacier']

   hydro_units = hb.HydroUnits(land_cover_types, land_cover_names)
   hydro_units.load_from_csv(
      'path/to/file.csv', 
      column_elevation='Elevation',
      columns_areas={
         'open': 'Area Non Glacier',
         'glacier_ice': 'Area Ice',
         'glacier_debris': 'Area Debris'
      }
   )

The CSV must list the area of each land cover per hydro unit
(more information in :ref:`the Python API <api_hydrounits>`):

.. code-block:: text
   :caption: Example of a CSV file with areas for multiple land cover types.

   Elevation, Area Non Glacier, Area Ice, Area Debris
   m, km2, km2, km2
   3986, 2.408, 0, 0
   4022, 2.516, 0, 0
   4058, 2.341, 0, 0.003
   4094, 2.351, 0, 0.006
   4130, 2.597, 0, 0.01
   4166, 2.726, 0, 0.006
   4202, 2.687, 0, 0.061
   4238, 2.947, 0, 0.065
   4274, 2.924, 0.013, 0.06
   4310, 2.785, 0.019, 0.058
   4346, 2.578, 0.052, 0.176
   4382, 2.598, 0.072, 0.369
   4418, 2.427, 0.129, 0.384
   4454, 2.433, 0.252, 0.333
   4490, 2.210, 0.288, 0.266
   4526, 2.136, 0.341, 0.363
   4562, 1.654, 0.613, 0.275


.. _subbasins:

Declaring subbasins (river network)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A basin can be described as a tree of **subbasins**, each holding its own
hydro units and draining into one downstream subbasin (the terminal subbasin is
the basin outlet). The hydro units carry a ``subbasin`` column giving the
subbasin each unit drains to; it is picked up from the CSV file when present
(``id``, ``subbasin`` with unit ``-``) or added afterwards:

.. code-block:: python

   hydro_units.add_property("subbasin", subbasin_ids, "-")

The network itself is a table with one row per subbasin, given as a DataFrame or
a CSV path:

.. code-block:: python

   import pandas as pd

   hydro_units.set_subbasins(pd.DataFrame({
       "id": [1, 2],
       "downstream": [0, 1],           # 0: the basin outlet
       "name": ["St. Gallen", "Appenzell"],
       "length": [12500.0, 8300.0],   # reach length [m], and any other property
   }))

The tree is validated when set (unique IDs, exactly one outlet, no cycle, every
unit on a declared subbasin, no empty subbasin) and saved with the hydro units
by ``save_as()`` (a ``subbasin`` variable and a ``subbasins`` dimension in the
NetCDF file). ``get_subbasin_ids()`` lists the subbasins.

The model then runs the subbasins upstream first, each with its own solver. The
water leaving a subbasin enters the reach of its downstream subbasin and joins
that subbasin's own runoff at its outlet. By default the routing is instantaneous
(``channel_routing="none"``); with ``channel_routing="lag"`` or
``channel_routing="muskingum"`` the water
travels along the reach for ``length / celerity`` (see :ref:`channel routing
<channel-routing>`), which is why the subbasin table above carries the reach
``length``. After a run, the discharge at every subbasin outlet is available, in
mm per time step over the area drained at that outlet (its own units plus every
upstream subbasin), which is what a gauge normalized by its basin area
shows:

.. code-block:: python

   model.get_subbasin_ids()            # [2, 1]: upstream first, outlet last
   model.get_subbasin_discharge(2)     # the upper Sitter at Appenzell
   model.get_outlet_discharge()        # the basin outlet (subbasin 1)
   model.get_subbasin_areas()          # local and drained areas [m2]
   model.get_outlet_discharge(units='m3/s')   # the same series as a gauge records

A basin without a declared network is a single subbasin and runs exactly as
before. The subbasin-level stores of the model (e.g. the slow reservoirs of
SOCONT) are built once per subbasin, with the same parameters, from the
structure variant matching the land covers of the subbasin's units: a subbasin
without glaciers carries no glacier reservoir, like a hydro unit without a
glacier carries no glacier brick. The results file records the variant of each
subbasin (``subbasin_structure_ids``).


Generating hydro units from a DEM
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

When spatial data are available, hydro units can be generated automatically
from a DEM, with discretization criteria chosen to match the melt model in use:

* **Elevation only** — sufficient for ``'degree_day'``
* **Elevation + aspect** — required for ``'degree_day_aspect'``
* **Elevation + radiation** — recommended for ``'temperature_index'``

See :ref:`melt models<melt-models>` for a description of each.

The following example discretizes a study area into 50 m elevation bands
combined with aspect classes. The elevation range covers the entire catchment
(1912–2893 m), with some margin added for the bands:

.. code-block:: python

   study_area = catchment.Catchment(outline='path/to/watershed/shapefile.shp')
   success = study_area.extract_dem('path/to/dem.tif')
   study_area.discretize_by(
      ['elevation', 'aspect'],
      elevation_method='equal_intervals',
      elevation_distance=50,
      min_elevation=1900,
      max_elevation=2900,
   )


Discretizing by potential solar radiation
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The ``'temperature_index'`` melt model requires per-unit radiation values.
Hydrobricks computes the daily mean potential clear-sky direct solar radiation
at the DEM surface [W/m²] using the equation of :cite:t:`Hock1999`. The radiation
resolution defaults to the DEM resolution; for high-resolution DEMs, specify
a coarser resolution to keep computation times reasonable.

.. code-block:: python

   study_area = catchment.Catchment(outline='path/to/watershed/shapefile.shp')
   success = study_area.extract_dem('path/to/dem.tif')
   study_area.calculate_daily_potential_radiation('path/to/file', resolution)

Because radiation depends only on topography, not on the simulation year, the
result can be saved to a GeoTIFF and reloaded in future runs. The default
filename is ``'annual_potential_radiation.tif'``:

.. code-block:: python

   study_area = catchment.Catchment(outline='path/to/watershed/shapefile.shp')
   success = study_area.extract_dem('path/to/dem.tif')
   study_area.load_mean_annual_radiation_raster(
      'path/to/file', 
      filename='annual_potential_radiation.tif'
   )

With the radiation loaded, pass it as a discretization criterion:

.. code-block:: python

   study_area.discretize_by(
      ['elevation', 'radiation'],
      elevation_method='equal_intervals',
      elevation_distance=50,
      min_elevation=1900,
      max_elevation=2900,
      radiation_method='equal_intervals',
      radiation_distance=65,
      min_radiation=0,
      max_radiation=260
   )


.. _running:

.. _model-instance:

Running the model
------------------

Once you have defined the :ref:`hydro units <spatial-structure>`,
:ref:`parameters <parameters>`, and :ref:`forcing <forcing-data>`, set up and
run the model:

.. code-block:: python

   socont.setup(
      spatial_structure=hydro_units, 
      output_path='/path/to/dir',
      start_date='1981-01-01', 
      end_date='2020-12-31'
   )

   socont.run(parameters=parameters, forcing=forcing)

The outlet discharge (in mm/d) can then be retrieved:

.. code-block:: python

   sim_ts = socont.get_outlet_discharge()

To export all internal fluxes and states to a NetCDF file for further analysis:

.. code-block:: python

   socont.dump_outputs('/output/dir/')

See :ref:`exploring-results` for reading this file back.


.. _computation-time-step:

Computation time step
~~~~~~~~~~~~~~~~~~~~~~

The model runs on a daily step by default. ``setup()`` takes ``time_step`` and
``time_step_unit`` (``'day'``, ``'hour'`` or ``'minute'``) to run it on a shorter
one:

.. code-block:: python

   socont.setup(
      spatial_structure=hydro_units,
      output_path='/output/dir/',
      start_date='2020-01-01',
      end_date='2020-12-31',
      time_step=1,
      time_step_unit='hour',
   )

Two conventions matter when the step is not a day, and they differ from each other:

* **The parameters and the process rates are per day, always.** A response factor is
  in d\ :sup:`-1` and a degree-day factor in mm d\ :sup:`-1` °C\ :sup:`-1` whatever
  the step, so the values and the ranges of a calibrated parameter set carry over
  unchanged. Nothing has to be rescaled when the step changes.
* **The forcing is an amount per time step.** Precipitation and potential
  evapotranspiration are the water that falls or is demanded *during one step*, so an
  hourly run takes hourly totals, not daily ones. Temperature and radiation are
  instantaneous values and are read as they are.

The forcing must be provided at the resolution of the computation step. A mismatch is
refused when the forcing is attached, naming both resolutions, rather than running on
whatever the two happen to do together. ``compute_pet()`` takes care of its own side:
the pyet methods are daily formulations, so their daily demand is shared between the
steps of its day when the forcing is sub-daily.

Refining the step changes the result, because the reservoirs and the non-linear soil
function are then integrated over shorter intervals. The difference shrinks as the step
shrinks, and a step of 24 hours is exactly the daily run.

A shorter step alone changes the result little: the gain comes from forcing that varies
within the day, such as an hourly temperature or precipitation. On the
Ticino-Bellinzona catchment of ``examples/advanced/prevah_ticino.py``, moving
PREVAH-UniBE from a daily to an hourly step while keeping the daily information (the
precipitation shared evenly over the 24 hours, the temperature held at the daily value)
changes the discharge by 0.9 % in volume, and the hourly run agrees with the daily one
to a Nash-Sutcliffe efficiency of 0.98. Giving that same hourly run a temperature that 
swings 8 °C through the day, around exactly the same daily mean, changes it by 2.3 % 
in volume and by 25 % in the winter months. A sub-daily step is therefore worth using 
only with sub-daily forcing.

That also means a parameter set calibrated on daily forcing does not automatically
transfer to a sub-daily run of the same catchment. The rates carry over unchanged, but
the processes that switch on a threshold see a different signal: see the
:ref:`PREVAH snow water release <prevah-snow-release>` for the clearest case.

.. note::

   :ref:`GR4J <gr4j>` and :ref:`GR6J <gr6j>` stay daily: their production store works
   on step volumes and their unit hydrographs advance by one slot per step, so the model
   is a discrete daily formulation rather than a continuous one sampled at a step. Giving
   one of them a shorter step is refused at ``setup()``, naming the process that cannot
   honour it, rather than silently reinterpreting its parameters as hours.
   :ref:`GSM-Socont <gsm-socont>`, :ref:`HBV-96 <hbv96>` and
   :ref:`PREVAH-UniBE <prevah-unibe>` follow the step: their reservoirs, snow routine and
   evapotranspiration are continuous in time, and the MAXBAS routing of HBV-96 is a
   duration in days that is resolved on whatever grid the step gives it.


Initializing state variables
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

By default, all water storages (snowpack, soil reservoirs, etc.) start empty at
the beginning of the simulation. To initialize them to more realistic values,
call ``initialize_state_variables()`` between ``setup()`` and ``run()``:

.. code-block:: python

   socont.initialize_state_variables(
      parameters=parameters, 
      forcing=forcing
   )
   socont.run(parameters=parameters, forcing=forcing)

This runs the model once over the full simulation period, captures the final
storage values, and uses them as the starting point for subsequent runs. When
the model is run multiple times — as during calibration — it resets to these
saved values at the start of each run rather than to empty reservoirs.


.. _spinup:

Spin-up and warmup
~~~~~~~~~~~~~~~~~~~

The very first years of a simulation are typically unreliable because the
storages start empty and have not yet settled into a realistic seasonal cycle.
Two mechanisms address this:

**Spin-up (recommended).** Pass ``spinup`` to ``setup()`` and the model replays
the first years of its own period (without logging) to initialize the storages,
then restarts at the period start with the warmed-up states:

.. code-block:: python

   socont.setup(
      spatial_structure=hydro_units,
      output_path='/path/to/dir',
      start_date='1981-01-01',
      end_date='2020-12-31',
      spinup='4y',   # or a number of days, e.g. 1461
   )

The spin-up happens transparently on **every** run (including each calibration
run), no forcing data before ``start_date`` is needed, and the **whole**
declared period can be evaluated — no year of observations is discarded. The
land cover area fractions are restored to their initial values after the
spin-up (only the storage states are kept), and a spin-up longer than the
period is clamped to a single replay of the whole period.

**Warmup trimming (legacy alternative).** Without a spin-up, the opening period
of each run can instead be excluded from the evaluation: the calibration setup
accepts a ``warmup`` argument (in days) for this purpose — see the
:ref:`calibration page <calibration>`. The evaluated span is then shorter than
the declared one.


Evaluation
~~~~~~~~~~~

After a run, performance metrics can be computed by comparing the simulated
discharge to observations. Load observations from a CSV file (discharge in
mm/d):

.. code-block:: python

   obs = hb.DischargeObservations('1981-01-01', '2020-12-31')
   obs.load_from_csv(
      '/path/to/obs.csv', 
      column_time='Date', 
      time_format='%d/%m/%Y',
      content={'discharge': 'Discharge (mm/d)'}
   )
   obs_ts = obs.data[0]

   nse = socont.eval('nse', obs_ts)
   kge_2012 = socont.eval('kge_2012', obs_ts)

Discharge recorded in m³/s can be loaded directly by declaring its units and the
area drained at the gauge (in m²). The series is then converted to mm per time
step on loading, so it is used exactly as above:

.. code-block:: python

   area = hydro_units.get_subbasin_areas()['drained'].max()  # at the outlet [m2]

   obs = hb.DischargeObservations(
      '1981-01-01', '2020-12-31', units='m3/s', drained_area=area
   )
   obs.load_from_csv(
      '/path/to/obs.csv',
      column_time='Date',
      time_format='%d/%m/%Y',
      content={'discharge': 'Discharge (m3/s)'}
   )

Metrics are provided by the `HydroErr package <https://hydroerr.readthedocs.io>`_.
Any metric from their
`full list <https://hydroerr.readthedocs.io/en/stable/list_of_metrics.html>`_
can be used by passing its function name as a string. In addition, ``'kge_np'``
(alias ``'kge_non_parametric'``) selects the non-parametric Kling-Gupta Efficiency
(:cite:t:`Pool2018`), which is computed via the optional SPOTPY dependency.

``eval()`` also accepts a ``period`` to score a date slice of the simulation
only (e.g. a validation period), and a whole simulation can be scored on
several declared periods at once with ``evaluate_periods()`` — see
:ref:`calibration and validation periods <periods>`.


.. _discharge-transformations:

Discharge transformations
~~~~~~~~~~~~~~~~~~~~~~~~~~

Squared-error-based metrics (NSE, KGE and its variants, RMSE, ...) computed on
raw discharge are dominated by high flows. A :class:`~hydrobricks.DischargeTransform`
can be applied to both the observed and simulated series before scoring, to shift
that emphasis — the *streamflow transformations* of :cite:t:`Thirel2024`:

.. code-block:: python

   nse_low_flows = hb.evaluate(sim_ts, obs_ts, 'nse', transform='power(0.2)')

``transform`` accepts anything :meth:`DischargeTransform.from_spec
<hydrobricks.evaluation.transforms.DischargeTransform.from_spec>` understands: a
string, a dict, a :class:`~hydrobricks.DischargeTransform` instance, or a custom
callable ``f(q) -> q_t``. Available kinds:

* ``'power(exponent)'`` — ``(q + epsilon) ** exponent``. A small exponent (e.g.
  0.2) emphasizes low flows while keeping the whole regime in play.
* ``'sqrt'`` — the power transform with exponent 0.5, a balanced weighting.
* ``'log(epsilon)'`` — ``ln(q + epsilon)``, a strong low-flow emphasis.
* ``'inverse(epsilon)'`` — ``1 / (q + epsilon)``, an even stronger low-flow
  emphasis.
* ``'identity'`` (alias ``'none'``) — no transformation (the default).

``log`` and ``inverse`` diverge at zero flow, so they need a small ``epsilon``
offset when the series contains zero flows. Left unset, ``epsilon`` defaults to
``'auto'`` for these two kinds — one-hundredth of the mean observed flow
(:cite:t:`Pushpalatha2011`) — and to 0 otherwise; it is resolved once from the
observations and applied identically to both series.

This same ``transform`` argument is accepted by :func:`hb.evaluate
<hydrobricks.evaluation.metrics.evaluate>`, :func:`hb.evaluate_periods
<hydrobricks.periods.evaluate_periods>`, and :class:`trainer.SpotpySetup
<hydrobricks.trainer.SpotpySetup>` for calibration — see the
:ref:`calibration page <calibration>`.

For calibration, the transform can also be a **list**: the objective is then the
mean of the metric over the transforms, e.g. ``['none', 'power(0.2)']`` for the
high and the low flows together (:cite:t:`Garcia2017`). A transform listed twice
weighs twice. In project files, this is ``calibration.transform: [none,
"power(0.2)"]``.


Outputs
-------

Results are available at three levels of detail:

1. `Direct outputs`_ — scalar or time-series summaries available immediately
   after a run.
2. A `NetCDF output file`_ — per-hydro-unit fluxes and states, exported on
   demand.
3. :ref:`Auxiliary files <others>` — spatialized forcing, log files, and
   calibration records.


Direct outputs
~~~~~~~~~~~~~~

The following outputs are accessible on the model object after a run:

**Time series:**

* ``get_outlet_discharge()``: daily discharge at the basin outlet (mm/d)

**Integrated totals over the simulation period:**

* ``get_total_outlet_discharge()``: total discharge at the outlet
* ``get_total_et()``: total evapotranspiration
* ``get_total_water_storage_changes()``: net change in total water storage
  from the start to the end of the simulation
* ``get_total_snow_storage_changes()``: net change in snow storage


.. _netcdf-output-file:

NetCDF output file
~~~~~~~~~~~~~~~~~~

A detailed NetCDF file is exported with ``model.dump_outputs('some/path')``.
How much data it contains depends on the ``record_all`` option set at model
creation:

* ``record_all=False`` (default): only outlet discharge and a few selected
  time series are stored. Use this during calibration.
* ``record_all=True``: every flux and state variable is recorded at every
  time step. This is useful for diagnosing model behaviour but slows execution
  and produces large files.

.. _selective_recording:

Recording specific stores and fluxes
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

When only a few internal series are needed — for example an auxiliary calibration
signal such as glacier mass balance — recording *everything* with ``record_all=True``
is wasteful. Instead, record just the required items. The recordings must be configured
**before** ``model.setup()`` (they are part of the model build).

An auxiliary observation knows what it needs; let it configure the model for you:

.. code-block:: python

   glacier_mb.configure_recording(model)   # before model.setup()
   model.setup(...)

To record specific items by hand, build a
:class:`RecordingRequest <hydrobricks.evaluation.base.RecordingRequest>` and pass it to
``model.add_recordings``:

.. code-block:: python

   from hydrobricks.evaluation import RecordingRequest

   model.add_recordings(RecordingRequest(
       brick_states=[('glacier_snowpack', 'snow_content')],   # '<brick>:<item>'
       process_outputs=[('glacier', 'melt', 'output')],       # '<brick>:<process>:<item>'
       fractions=True,                                        # land-cover fractions over time
   ))
   model.setup(...)

The recorded series are read from memory (``model.get_recorded_hydro_unit_values(label)``)
or written to the NetCDF output, exactly like those from ``record_all``.

**File structure**

Dimensions:

* ``time``: the temporal axis
* ``hydro_units``: one entry per hydro unit (e.g., per elevation band)
* ``aggregated_values``: catchment-scale (lumped) quantities
* ``distributed_values``: per-hydro-unit quantities
* ``land_covers``: one entry per land cover

Global attributes that map variable indices to names:

* ``labels_aggregated``: names of lumped elements (fluxes and states)
* ``labels_distributed``: names of distributed elements
* ``labels_distributed_basis``: the area each distributed element is expressed
  over (see :ref:`below <area-basis>`), in the order of ``labels_distributed``
* ``labels_land_covers``: names of land covers

To inspect the available labels:

.. code-block:: python

   results = hb.Results('path/to/netcdf_results_file')
   print(results.results.attrs)

Example output for GSM-Socont (``soil_storage_nb=2``,
``surface_runoff='linear_storage'``) with two glacier types, with the basis of each
distributed label from ``labels_distributed_basis`` shown alongside:

.. code-block:: text

   labels_aggregated =
      "outlet",
      "glacier_area_rain_snowmelt_storage:water_content",
      "glacier_area_rain_snowmelt_storage:outflow:output",
      "glacier_area_icemelt_storage:water_content",
      "glacier_area_icemelt_storage:outflow:output";

   labels_distributed =
      "open:water_content",                           land_cover
      "open:infiltration:output",                     hydro_unit
      "open:runoff:output",                           hydro_unit
      "open_snowpack:water_content",                  land_cover
      "open_snowpack:snow_content",                   land_cover
      "open_snowpack:melt:output",                    land_cover
      "slow_reservoir:water_content",                 hydro_unit
      "slow_reservoir:et:output",                     hydro_unit
      "slow_reservoir:outflow:output",                subbasin
      "slow_reservoir:overflow:output",               subbasin
      "slow_reservoir:percolation:output",            hydro_unit
      "slow_reservoir_2:water_content",               hydro_unit
      "slow_reservoir_2:outflow:output",              subbasin
      "surface_runoff:water_content",                 hydro_unit
      "surface_runoff:runoff:output",                 subbasin
      "glacier_ice:water_content",                    land_cover
      "glacier_ice:ice_content",                      land_cover
      "glacier_ice:outflow_rain_snowmelt:output",     subbasin
      "glacier_ice:melt:output",                      subbasin
      "glacier_debris:water_content",                 land_cover
      "glacier_debris:ice_content",                   land_cover
      "glacier_debris:outflow_rain_snowmelt:output",  subbasin
      "glacier_debris:melt:output",                   subbasin
      "glacier_ice_snowpack:water_content",           land_cover
      "glacier_ice_snowpack:snow_content",            land_cover
      "glacier_ice_snowpack:melt:output",             land_cover
      "glacier_debris_snowpack:water_content",        land_cover
      "glacier_debris_snowpack:snow_content",         land_cover
      "glacier_debris_snowpack:melt:output";          land_cover

   labels_land_covers =
      "open",
      "glacier_ice",
      "glacier_debris";

**Variables in the file:**

* ``time`` (1D): dates as Modified Julian Dates (days since 1858-11-17 00:00)
* ``hydro_units_ids`` (1D): IDs of the hydro units
* ``hydro_units_areas`` (1D): area of each hydro unit [m²]
* ``hydro_units_subbasin_fractions`` (1D): share of its subbasin's area covered
  by each hydro unit (unit area / subbasin area)
* ``subbasin_ids``, ``subbasin_downstream_ids``, ``subbasin_local_areas``,
  ``subbasin_drained_areas`` (1D): the subbasins of the river network, in
  processing order (the catchment outlet last); a single entry without a network
* ``subbasin_values`` (3D, ``aggregated_values`` x ``subbasins`` x ``time``):
  the lumped time series of each subbasin, indexed by ``labels_aggregated``;
  the ``outlet`` of a subbasin is in mm over its drained area, the other
  components in mm over its own area. Read them with
  ``results.get_subbasin_values("outlet", subbasin_id)`` (the catchment outlet
  when no id is given). Files written before v0.10 hold a 2D
  ``sub_basin_values`` (one subbasin), which the same method reads.
* ``hydro_units_values`` (2D): distributed time series, indexed by
  ``labels_distributed``, in mm over the area given by
  ``labels_distributed_basis`` (see :ref:`below <area-basis>`). To aggregate a
  state over the catchment, the :class:`Results <hydrobricks.results.Results>`
  class provides helpers that weight it for you:
  :meth:`get_mean_hydro_units_values() <hydrobricks.results.Results.get_mean_hydro_units_values>`
  (area-weighted catchment mean of any component for one land cover),
  :meth:`get_land_cover_areas() <hydrobricks.results.Results.get_land_cover_areas>`
  (per-unit area of a land cover over time), and, specifically for snow water
  equivalent,
  :meth:`get_total_swe() <hydrobricks.results.Results.get_total_swe>` (per-unit
  SWE aggregated across all land covers) and
  :meth:`get_mean_swe() <hydrobricks.results.Results.get_mean_swe>` (the
  catchment-wide mean). Land covers without a snowpack (e.g. open water)
  contribute zero SWE over their area.

* ``land_cover_fractions`` (2D, optional): time series of land cover fractions,
  present when glacier or other land cover evolution is active.

.. _area-basis:

Area basis of the distributed values
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Every distributed value is a depth in mm, but not over the same area. A state is
expressed over the area of the brick that holds it, and a flux over the area of the
element that *receives* it, so that the recorded amounts are exactly the ones the
model exchanges and their sums close the water balance. The area of each value is
its *basis*:

* ``land_cover``: mm over the area of the land cover. The content of a land cover
  and of its surface components (snowpack, canopy), and the fluxes that stay on
  that land cover (e.g. the snowmelt of ``open_snowpack`` into ``open``).
* ``hydro_unit``: mm over the hydro unit. The content of the bricks spanning the
  whole unit (e.g. the soil reservoirs), the fluxes between them, and the fluxes
  from a land cover to them, weighted by its fraction (e.g.
  ``open:infiltration:output``).
* ``subbasin``: mm over the local area of the subbasin. The fluxes delivered to
  the outlet or to a subbasin brick (e.g. ``slow_reservoir:outflow:output``, or
  the glacier melt routed by the subbasin-level glacier reservoirs). Summed over
  the hydro units of a subbasin, they give its total directly.

The basis of a label is read with ``model.get_recorded_hydro_unit_basis(label)`` or
``results.get_hydro_units_basis(label)``. Both readers convert the values to another
basis on request, from the recorded areas and land-cover fractions:

.. code-block:: python

   # Snow water equivalent over the whole unit rather than over the glacier
   swe = results.get_hydro_units_values('glacier_snowpack:snow_content',
                                        basis='hydro_unit')

   # Outflow of each unit in mm over that unit, rather than its share of the subbasin
   q = model.get_recorded_hydro_unit_values('slow_reservoir:outflow:output',
                                            basis='hydro_unit')

Converting to or from a land cover needs the land-cover fractions, which are recorded
with ``record_all=True`` (or ``fractions=True`` in a
:class:`RecordingRequest <hydrobricks.evaluation.base.RecordingRequest>`). Values
over a land cover are NaN where that land cover is absent from the unit. Without the
``basis`` argument, the values are returned as recorded. Files written before the
basis was recorded cannot be converted.

.. _exploring-results:

Exploring the results
^^^^^^^^^^^^^^^^^^^^^

The :class:`Results <hydrobricks.results.Results>` class reads the NetCDF file
(it needs ``xarray``) and returns plain numpy arrays. The steps below follow
`examples/basics/plot_results_socont.py
<https://github.com/hydrobricks/hydrobricks/blob/main/examples/basics/plot_results_socont.py>`_,
which runs Socont on the Sitter catchment with ``record_all=True``.

Dump the outputs after the run and open the file:

.. code-block:: python

   path = model.dump_outputs('/output/dir/')   # returns '/output/dir/results.nc'
   results = hb.Results(path)

   results.list_hydro_units_components()   # distributed labels
   results.list_subbasin_components()      # lumped labels

The time axis is decoded to dates, so periods are selected with ``'YYYY-MM-DD'``
strings. Lumped series are 1D (time), distributed ones 2D (hydro units x time):

.. code-block:: python

   q = results.get_discharge()                        # outlet, m3/s
   q_mm = results.get_discharge(units='mm')           # mm per time step
   swe = results.get_hydro_units_values('open_snowpack:snow_content',
                                        '2020-01-01', '2020-12-31')
   swe.shape                                          # (n_units, n_days)

   # A single date gives one value per hydro unit
   swe_day = results.get_hydro_units_values('open_snowpack:snow_content',
                                            '2020-02-15')

A component name can be shortened to a unique suffix of its label (e.g.
``'slow_reservoir_2:water_content'``).

Catchment-scale series are obtained with the area-weighted helpers, and plotted
against the time axis of the file:

.. code-block:: python

   import matplotlib.pyplot as plt

   start, end = '2019-10-01', '2020-09-30'
   time = results.get_time_array(start, end)

   mean_swe = results.get_mean_swe(start, end)            # all land covers
   open_swe = results.get_mean_hydro_units_values(        # one land cover
       'open', 'open_snowpack:snow_content', start, end)

   fig, ax = plt.subplots()
   ax.plot(time, mean_swe, label='Catchment')
   ax.plot(time, open_swe, label='Open land cover')
   ax.set_ylabel('SWE [mm]')
   ax.legend()
   plt.show()

The distributed values are mapped with the raster of hydro unit IDs produced
during the :doc:`preprocessing <preprocessing>` (``unit_ids.tif``), optionally
over a hillshade of the DEM, as a single map or as an animation saved to a
folder:

.. code-block:: python

   hb.Plotter.plot_map_hydro_unit_value(
       results, 'unit_ids.tif', 'open_snowpack:snow_content', '2020-02-15',
       dem_path='dem.tif', max_val=300)

   hb.Plotter.create_animated_map_hydro_unit_value(
       results, 'unit_ids.tif', 'open_snowpack:snow_content',
       '2020-01-01', '2020-03-31', save_path='/output/dir/', dem_path='dem.tif',
       max_val=300)

For anything not covered by the helpers, the underlying ``xarray.Dataset`` is
available as ``results.results``; the label lists described above give the index
of each component along ``distributed_values`` or ``aggregated_values``. Call
``results.close()`` (or use ``with hb.Results(...) as results:``) to release the
file before overwriting it.


.. _others:

Auxiliary outputs
~~~~~~~~~~~~~~~~~

* **Spatialized forcing** (``forcing.nc``): the per-unit forcing time series,
  saved with ``forcing.create_file()``. Useful for inspecting what the model
  actually received as input.
* **Log files** (``hydrobricks_...log``): execution logs that record warnings
  and errors, useful for debugging.
* **Hydro units raster** (``hydro_units.tif``): a GeoTIFF with unit IDs as
  pixel values, useful for spatial visualization.
* **Hydro units table** (``hydro_units.csv``): unit properties (elevation,
  area, land cover fractions) in tabular form.
* **Annual radiation raster** (``annual_potential_radiation.tif``): potential
  clear-sky solar radiation, saved during preprocessing.
* **Calibration records**: SPOTPY saves every model evaluation to CSV or SQL
  during calibration.
