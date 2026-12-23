.. _parameters:

Parameters and calibration
==========================

All parameters for a model run are held in a single ``ParameterSet`` object.
Each parameter is a ``Parameter`` object with the following attributes
(more information in :ref:`the Python API <api_parameterset>`):

* **component**: the model component it belongs to (e.g., ``glacier``, ``slow_reservoir``)
* **name**: the full parameter name (e.g., ``degree_day_factor``)
* **unit**: the physical unit (e.g., ``mm/d/°C``)
* **aliases**: short names accepted by ``set_values()`` (e.g., ``a_snow``)
* **value**: the currently assigned value
* **min** / **max**: the valid range, used during calibration and for validation
* **default**: a pre-set value, if any. Parameters with defaults (such as melt
  temperatures) are optional — you only need to set them if you want to deviate from
  the default.
* **mandatory**: whether the user must supply a value (i.e., the parameter has no default)
* **prior**: prior distribution for Bayesian or Monte Carlo calibration —
  see :ref:`the calibration page <calibration>`
* **transform**: an optional monotonic mapping between the parameter's real value
  and a transformed value used during calibration —
  see :ref:`Parameter transforms <parameter-transforms>`


Creating a parameter set
-------------------------

For pre-built models, call ``generate_parameters()`` on the model instance.
This produces a ``ParameterSet`` populated with all parameters appropriate for
the chosen model configuration, including their names, aliases, units, and
default ranges:

.. code-block:: python

   socont = models.Socont(soil_storage_nb=2)
   parameters = socont.generate_parameters()


Assigning parameter values
---------------------------

Use ``set_values()`` with a dictionary. Keys can be either the full parameter
name (e.g., ``snowpack:degree_day_factor``) or any alias (e.g., ``a_snow``).
The matching is case-insensitive, so the literature capitalisation can be used
as is (e.g., ``PERC`` and ``perc`` are equivalent):

.. code-block:: python

   parameters.set_values({'A': 100, 'k_slow': 0.01, 'a_snow': 5})


Inspecting parameters
----------------------

``get()`` returns the value of a parameter, and ``get_parameter()`` the whole
``Parameter`` object, by full name or alias. Iterating over a parameter set gives
its parameters in definition order:

.. code-block:: python

   parameters.get('a_snow')                    # -> 5
   a_snow = parameters.get_parameter('a_snow')
   a_snow.min, a_snow.max, a_snow.unit         # -> (2, 20, 'mm/d/°C')
   a_snow.full_name                            # -> 'type:snowpack:degree_day_factor'

   for parameter in parameters:
       print(parameter.full_name, parameter.value)

``get_model_parameters()`` gives the same list without the data parameters (those of
the forcing spatialization, such as lapse rates). ``to_dataframe()`` gives the
parameters as a table, one row per parameter, which is convenient for a look at the
whole set:

.. code-block:: python

   print(parameters.to_dataframe()[['name', 'aliases', 'value', 'min', 'max']])

The table is a copy: editing it, or the objects returned by ``get_parameter()``,
bypasses the range and constraint checks. Change a parameter through the methods of
the parameter set (``set_values()``, ``change_range()``, ``set_scale()``, ...).


Parameter constraints
----------------------

Constraints enforce ordering relationships between parameters. They are checked
during calibration — any parameter set that violates a constraint is rejected.
To add a custom constraint:

.. code-block:: python

   parameters.define_constraint('k_slow_1', '<', 'k_quick')

Supported operators: ``>`` (or ``gt``), ``>=`` (or ``ge``), ``<`` (or ``lt``),
``<=`` (or ``le``).

Models define some constraints automatically — for example, GSM-Socont requires
``a_snow < a_ice`` because the ice melt factor must exceed the snow melt factor.
These built-in constraints can be removed when needed:

.. code-block:: python

   parameters.remove_constraint('a_snow', '<', 'a_ice')

.. note::

   A rejected parameter set still counts towards the calibration budget, but no
   simulation is run for it. Narrow default ranges keep the constraints from
   binding often. For example, the PREVAH-UniBE storage ranges are disjoint enough
   that about 90 % of random parameter sets satisfy the ordering constraints.
   When adding constraints, check that the ranges leave most of the space
   feasible.


.. _linked-parameters:

Linked parameters
------------------

A parameter can be tied to another so that it always takes the driver's value,
optionally multiplied by a strictly positive factor. The dependent is then no
longer free: it is excluded from the calibrated parameters and updated whenever
values are set.

.. code-block:: python

   # One bulk precipitation correction instead of two independent ones:
   parameters.link_parameter('snow_correction_factor', 'rain_correction_factor')

   # A storage coefficient tied to a fixed fraction of another:
   parameters.link_parameter('k_gw3', 'k_gw1', factor=1 / 9)

   parameters.get_link('k_gw3')        # -> ('k_gw1', 0.111...)
   parameters.unlink_parameter('k_gw3')  # free it again

The driver's range, multiplied by the factor, must lie within the dependent's
range. Chained links (linking to a parameter that is itself linked) are not
supported. A value given to a linked parameter in ``set_values()`` is overridden
by the linked value, and a warning is logged; call ``unlink_parameter()`` first to
set it independently. Some models define links by default, such as
PREVAH-UniBE's ``k_gw3 = k_gw1 / 9``.

The factor can also be a parameter, calibrated in the dependent's place. The
dependent then keeps a fixed relation to the driver without being tied to it: a
snow correction factor at least as large as the rain one (gauges catch less snow
than rain), for example, with every parameter set drawn by the calibration
valid, where a constraint (``define_constraint``) would reject part of them. A
parameter that only drives a link, and does not enter the model, is added with
``add_auxiliary_parameter()``:

.. code-block:: python

   parameters.add_auxiliary_parameter('snow_rain_ratio', 1.1, 1.0, 1.5)
   parameters.link_parameter('snow_corr_factor', 'rain_corr_factor',
                             factor='snow_rain_ratio')
   parameters.allow_changing = ['rain_corr_factor', 'snow_rain_ratio', ...]

The range of the driver times that of the factor must lie within the dependent's
range. In a project file, ``calibration.link`` takes the driver and the factor;
a factor the model does not know is such a parameter, whose value and range go
in the ``parameters`` section:

.. code-block:: yaml

   parameters:
     rain_corr_factor: {value: 1.0, min: 0.7, max: 1.3}
     snow_corr_factor: {value: 1.1, min: 0.5, max: 2.0}
     snow_rain_ratio: {value: 1.1, min: 1.0, max: 1.5}
   calibration:
     parameters: [..., rain_corr_factor, snow_rain_ratio]
     link:
       snow_corr_factor: {driver: rain_corr_factor, factor: snow_rain_ratio}

By default, every value the driver times the factor can take must lie within the
dependent's range. To keep a narrower range for the dependent, such as a snow
correction factor capped at 1.5 while the rain factor (up to 1.3) times the
ratio (up to 1.5) could reach 1.95, let the link reject the sets above it
(``out_of_range='reject'`` in ``link_parameter()``, ``out_of_range: reject`` in
the link of a project file). The calibration then skips them, as it does the
sets breaking a constraint (without a model run); the ranges only need to
overlap.

.. code-block:: yaml

   parameters:
     snow_corr_factor: {value: 1.1, min: 0.5, max: 1.5}
   calibration:
     link:
       snow_corr_factor:
         {driver: rain_corr_factor, factor: snow_rain_ratio, out_of_range: reject}


Parameter ranges
-----------------

Each parameter is generated with a default range. The calibration algorithm
samples within this range, and values outside it are rejected. To adjust the
range for a parameter:

.. code-block:: python

   parameters.change_range('a_snow', 2, 5)


.. _parameter-transforms:

Parameter transforms
---------------------

A parameter can carry a **transform**: a monotonic mapping between its *real*
value (the one passed to the C++ engine and stored in the parameter set) and a
*transformed* value used during calibration. Searching in transformed space makes
the optimisation better behaved — a storage capacity that spans orders of
magnitude is calibrated in log space, while an exchange coefficient that may be
negative or positive is calibrated through an inverse hyperbolic sine.

Sampling scales
^^^^^^^^^^^^^^^

Every parameter declares the **scale** it is sampled and calibrated in:
``linear``, ``log`` or ``asinh``. One rule sets it, the same in every model: a
parameter whose range is positive and spans at least two orders of magnitude
(``max / min >= 100``) is on a log scale. A uniform draw on a linear scale over
[0.0001, 1] puts 90 % of the samples above 0.1; on a log scale, each decade gets
the same share. This is also the uninformative prior for a parameter whose order
of magnitude is unknown.

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - On a log scale (all models)
     - Examples
   * - Reservoir response factors
     - Socont ``k_slow_1``, ``k_slow_2``; HBV ``k_uz``, ``k_lz``; PREVAH ``k0``,
       ``k1``, ``k_gw1``, ``k_gw2``
   * - Brick capacities
     - Socont ``A``, HBV ``fc``, PREVAH ``fc``, GR4J ``X1``
   * - Other wide positive ranges
     - Socont ``beta``, GR4J/GR6J ``X3``, ``X6``, the channel width and
       reference discharge, ``reference_swe``, ``rho_scale``

The other parameters (melt factors, correction factors, thresholds, fractions,
any range starting at 0) are linear. A spec whose range is lowered to 0 for a
given brick (e.g. the canopy capacity ``ic``) falls back to linear.

Change the scale of a parameter with ``set_scale()``, or with
``calibration.scale`` in a :doc:`project file <project-files>`:

.. code-block:: python

   parameters.get_scale('k_slow_1')         # -> 'log'
   parameters.set_scale('k_slow_1', 'linear')
   parameters.change_range('k_slow_1', 0, 0.5)

.. code-block:: yaml

   calibration:
     scale:
       k_slow_1: linear

A log scale needs a positive minimum: lowering the minimum of a log-scaled
parameter to 0 is refused until its scale is made linear.

Some models replace the scale of a parameter by a transform of their own, to
follow a literature formulation. GR4J and GR6J follow the airGR ``TransfoParam``
conventions:

.. list-table::
   :header-rows: 1
   :widths: 22 26 52

   * - Parameter
     - Transform (real → transformed)
     - Rationale
   * - X1 (production store capacity)
     - ``log``
     - spans orders of magnitude, > 0
   * - X2 (groundwater exchange)
     - ``asinh``
     - signed (import or export)
   * - X3 (routing store capacity)
     - ``log``
     - spans orders of magnitude, > 0
   * - X4 (unit-hydrograph base time)
     - ``log(X4 - 0.5)``
     - log-like, enforces X4 > 0.5
   * - X5 (exchange threshold, GR6J)
     - ``asinh``
     - signed
   * - X6 (exponential store, GR6J)
     - ``log``
     - > 0

GSM-Socont calibrates the slow-reservoir response factors ``k_slow_1`` and
``k_slow_2`` [1/d] as :math:`\log(k/24)`, the logarithm of the rate in 1/h used by
the reference implementation: a log scale, in the reference's units. Its
quickflow coefficient ``beta`` ([100, 100000]) is on a log scale by the rule
above; the discharge responds to relative rather than absolute changes of
``beta``.

The parameter ensembles measure the distance between sets (``dedup_tol``) and
their spread in the same space: a log-scaled parameter in decades (see
:ref:`parameter ensembles <parameter-ensembles>`).

How it works:

* The model always keeps and runs the **real** value; the transform is used only
  to map to and from the optimiser's search space.
* ``get_for_spotpy()`` maps each parameter's real ``min``/``max`` through its
  transform, so the optimiser searches the transformed bounds.
* During calibration, the sampled (transformed) values are mapped back to real
  values automatically before each model run.
* A ``log`` transform is undefined at zero, so where the default lower bound would
  fall there it is raised slightly for calibration (e.g. GR4J/GR6J X1 to 1 mm and
  X4 to 0.51 d).

Inspect or set transformed values directly:

.. code-block:: python

   import math

   parameters.set_values({'X1': 350})                 # real value
   parameters.get_transformed('X1')                   # -> log(350)

   # Set a value given in transformed space (mapped back to the real value):
   parameters.set_values({'X1': math.log(500)}, transformed=True)
   parameters.get('X1')                               # -> 500.0

Attach a custom transform to any parameter with a ``(real → transformed,
transformed → real)`` pair of monotonic functions:

.. code-block:: python

   parameters.set_transform('k_slow', math.log, math.exp, scale='log')

Transforms are not supported on list-valued parameters.


Calibratable forcing parameters
---------------------------------

Some aspects of forcing data preparation — elevation gradients, correction
factors — can themselves be calibrated. Because these depend on the input data
rather than the model structure, they are not generated automatically and must
be added explicitly:

.. code-block:: python

   parameters.add_data_parameter('precip_corr_factor', 1, min_value=0.7, max_value=1.3)
   parameters.add_data_parameter('precip_gradient', 0.05, min_value=0, max_value=0.2)
   parameters.add_data_parameter('temp_gradients', -0.6, min_value=-1, max_value=0)

The first argument is the parameter name, the second is the initial value.
For details on how these parameters link to spatialization operations, see the
:ref:`Spatialization <spatialization>` section on the :ref:`forcing page <forcing-data>`.

For seasonally varying quantities such as temperature lapse rates, monthly
values and ranges can be specified:

.. code-block:: python

   parameters.add_data_parameter(
      'temp_gradients',
      [-0.6, -0.6, -0.6, -0.6, -0.7, -0.7, -0.8, -0.8, -0.8, -0.7, -0.7, -0.6],
      min_value=[-0.8]*12,
      max_value=[-0.3]*12
   )



.. _monthly-parameters:

Monthly parameters
------------------

A parameter can follow the calendar month instead of holding a single value for
the whole simulation. This reproduces the seasonal tables of the vegetation
parameters — the interception capacity and the vegetation cover fraction of
:ref:`PREVAH-UniBE <prevah-unibe>`, for instance:

.. code-block:: python

   # January to December
   parameters.set_monthly_values('ic', [0.5, 0.5, 0.8, 1.4, 2.1, 2.4,
                                        2.4, 2.3, 1.9, 1.2, 0.7, 0.5])

The twelve values are given from January to December. The parameter then changes
at the start of every month during the simulation. The scalar value of the
parameter is set to the annual mean and is kept as a baseline (it is what a
model reports when the monthly values are not applied, e.g. before a run).

Monthly values can be read back with ``parameters.get_monthly_parameters()``.
A parameter that varies monthly is not a good calibration target on its own:
calibrate the scalar first, then apply a monthly pattern around it.

These values are shared by every hydro unit. To vary a parameter in space *and*
through the year, see :ref:`spatial monthly parameters <spatial-monthly-parameters>`
below; combining ``set_monthly_values`` with ``set_spatial`` on the same parameter
raises an error instead, because the per-unit value would take precedence over the
shared one the monthly update writes and the monthly variation would be lost.


.. _spatial-parameters:

Spatial (per-unit) parameters
-----------------------------

A parameter can also take a different value in every hydro unit, read from a
hydro unit property rather than calibrated globally. This is how a field
capacity derived from a soil map, or the wet-surface fraction of each unit,
enters the model:

.. code-block:: python

   # The property is given with one value per hydro unit, and its unit.
   hydro_units.add_property('fc', field_capacities, 'mm')

   parameters = model.generate_parameters()
   parameters.set_spatial('fc', 'fc')      # parameter name, property name

The values are absolute (they replace the global value, they do not scale it).
The global scalar set with ``set_values`` is kept as a fallback for the units
that do not carry the property, so it must still be defined. Adding a property
after the hydro units have been loaded refreshes the spatial structure
automatically.

The bound parameters can be listed with ``parameters.get_spatial_parameters()``.
Both brick and process parameters can be bound this way.

The per-unit values are range-checked against the parameter definition, like the
values given to ``set_values``. The check happens when the parameters meet the
hydro units, at ``setup()`` or ``run()``, since that is where the values become
known, and the error names the property the offending value came from.


.. _spatial-monthly-parameters:

Spatial monthly parameters
--------------------------

A parameter can vary in space and through the year at once, each hydro unit
following its own monthly series. The series are given as twelve hydro unit
properties, January first:

.. code-block:: python

   for month in range(1, 13):
       # one value per hydro unit, for that month
       hydro_units.add_property(f'fc_{month:02d}', capacities[:, month - 1], 'mm')

   parameters.set_spatial_monthly(
       'fc', [f'fc_{month:02d}' for month in range(1, 13)]
   )

Each unit's value is rewritten at the start of every month during the simulation.
As for a plain spatial parameter, the global scalar is kept as a fallback: a unit
missing any of the twelve properties falls back on it entirely. Before the first
month is reached the unit holds the mean of its own twelve values.

The full per-unit table is asked for, rather than a per-unit value scaled by a
shared monthly shape, because the two are not always separable. In
:ref:`PREVAH-UniBE <prevah-unibe>` the soil moisture capacity is built from a soil
map and from a rooting depth that depends on the cover class and the month, but each
unit's own soil depth caps its rooting depth, so the shape of the year differs from
unit to unit. ``PrevahUniBE.apply_cover_field_capacity`` builds that table and
binds it in one call.

The bound parameters can be listed with
``parameters.get_spatial_monthly_parameters()``.


.. _calibration:

Calibration using SPOTPY
--------------------------

Hydrobricks uses the `SPOTPY package <https://spotpy.readthedocs.io/en/latest/>`_ for
parameter calibration and sensitivity analysis. SPOTPY provides a unified interface to
many optimization and sampling algorithms and records every model evaluation so results
can be analysed after sampling.

.. note::

   The canonical single-objective workflow described here can also be run
   declaratively, without this boilerplate: a ``calibration`` section in a
   :ref:`project file <project-files-calibration>` (one call,
   ``project.calibrate()``), or a :ref:`study file <study-files>` to compare
   several settings (catchments, models, objectives, transformations, ...) in
   one experiment. The trainer API below remains the way to customize beyond
   that (auxiliary observations, Pareto, parallel backends, ...).

By default, all parameters generated by ``generate_parameters()`` are eligible for
calibration. To restrict calibration to a specific subset, list the aliases or full
names of the parameters that should vary:

.. code-block:: python

   parameters.allow_changing = ['a_snow', 'k_quick', 'A', 'k_slow_1', 'percol',
                                'k_slow_2', 'precip_corr_factor']

Create a SPOTPY setup object that bundles the model, parameters, forcing, observations,
and objective function. The calibration helpers live in the ``hydrobricks.trainer``
module. The ``warmup`` argument (in days) excludes the opening period of each run from
the objective function to avoid spin-up artefacts — see the
:ref:`spin-up section <spinup>` for background. Alternatively, declare explicit
:ref:`calibration/validation periods <periods>` with a built-in spin-up, which scores
the whole calibration period instead of trimming its start:

.. code-block:: python

   import hydrobricks.trainer as trainer

   spot_setup = trainer.SpotpySetup(
      socont,
      parameters,
      forcing,
      obs,
      warmup=365,
      obj_func='nse'
   )

.. note::

   You do not need to worry about the sign of the objective function. Hydrobricks
   always computes it as a **skill** (higher is better): metrics that are naturally
   maximized (NSE, KGE, ...) are used as-is, while error metrics (MSE, RMSE, ...) are
   negated internally so that higher is still better. The sign each SPOTPY algorithm
   expects is then applied automatically from the algorithm's optimization direction
   (some minimize, e.g. SCE-UA and NSGA-II; most maximize). There is therefore no
   ``invert_obj_func`` flag: just pass a metric name (or a "higher is better" callable)
   as ``obj_func`` and run the calibration through
   :func:`trainer.calibrate <hydrobricks.trainer.calibrate>` (below), which applies the
   correct sign for the chosen algorithm.

.. note::

   ``obj_func`` accepts any `HydroErr
   <https://hydroerr.readthedocs.io/en/stable/list_of_metrics.html>`_ metric name, plus
   ``'kge_np'`` (alias ``'kge_non_parametric'``) for the non-parametric Kling-Gupta
   Efficiency (:cite:t:`Pool2018`). When ``obj_func`` is omitted, the non-parametric KGE
   is used by default.

A ``transform`` argument shifts the discharge objective's emphasis across the flow
regime — e.g. towards low flows, using a power or log transform (see
:ref:`discharge transformations <discharge-transformations>`):

.. code-block:: python

   spot_setup = trainer.SpotpySetup(
      socont,
      parameters,
      forcing,
      obs,
      warmup=365,
      obj_func='nse',
      transform='power(0.2)',
   )

It applies to the discharge objective only (never to the auxiliary
``extra_observations`` signals), including when it is combined and normalized
with those signals.

With the setup object ready, run the calibration with
:func:`trainer.calibrate <hydrobricks.trainer.calibrate>`, choosing an algorithm based
on the goal:

**Optimization** (finding the best parameter set): DDS (Dynamically Dimensioned
Search) is the recommended algorithm. Compared with the other SPOTPY algorithms on
Socont and HBV-96 in four Swiss catchments, it found the best calibrations, with the
smallest scatter between seeds, and reached its best score within the first few
thousand runs; a budget of about 5000 is enough for a dozen parameters. SCE-UA did
as well on HBV-96 but no better than random sampling on Socont:

.. code-block:: python

   sampler = trainer.calibrate(
      spot_setup,
      'dds',
      5000,
      dbname='socont_DDS',
      dbformat='csv',
   )

**Sensitivity analysis** (understanding which parameters matter): Monte Carlo sampling
covers the full parameter space without steering towards any optimum:

.. code-block:: python

   sampler = trainer.calibrate(
      spot_setup,
      'mc',
      10000,
      dbname='socont_MC',
      dbformat='csv',
      save_sim=False,
   )

After sampling, retrieve the best parameter set and its score with
:func:`trainer.get_best <hydrobricks.trainer.get_best>`, and the full table of evaluated
sets with :func:`trainer.get_results <hydrobricks.trainer.get_results>`. Both report the
score in **metric space** (higher is better, with the optimizer sign undone), so a KGE of
0.7 reads as ``0.7``, never ``-0.7``:

.. code-block:: python

   best = trainer.get_best(sampler)
   print(best['score'], best['parameters'])   # e.g. 0.83 {'a_snow': 4.2, ...}

   results = trainer.get_results(sampler)      # pandas DataFrame: a 'score' column + params

SPOTPY's own analysis tools also work on the raw records from ``sampler.getdata()``,
e.g. to visualize parameter interactions and isolate high-performing samples (note that
``getdata()`` stores the raw, possibly sign-flipped objective):

.. code-block:: python

   records = sampler.getdata()

   # Plot parameter interactions across all samples
   spotpy.analyser.plot_parameterInteraction(records)
   plt.tight_layout()
   plt.show()

   # Restrict to the top-performing 10 % (posterior distribution)
   posterior = spotpy.analyser.get_posterior(records, percentage=10)
   spotpy.analyser.plot_parameterInteraction(posterior)
   plt.tight_layout()
   plt.show()


.. _periods:

Calibration, validation and simulation periods
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

For split-sample testing, the periods can be declared once and drive the whole
workflow — the model setup, the calibration and the per-period evaluation:

.. code-block:: python

   periods = hb.Periods(
      calibration=('1981-01-01', '2000-12-31'),
      validation=('2001-01-01', '2020-12-31'),
      spinup='4y',
   )

The ``simulation`` span defaults to the union of the declared periods (earliest
start to latest end). The ``spinup`` (see the :ref:`spin-up section <spinup>`)
replaces the ``warmup``: each model replays the first years of its own period to
warm the storages, so the **whole** declared period is evaluated and the
calibration and validation periods can be contiguous without losing a year of
observations.

Set the calibration model up over the calibration period and pass ``periods``
to the setup (``warmup`` must then be left unset):

.. code-block:: python

   socont.setup(
      spatial_structure=hydro_units,
      output_path='/path/to/dir',
      period=periods.calibration,
      spinup=periods.spinup,
   )

   obs = hb.DischargeObservations(periods)   # loaded over the full span
   obs.load_from_csv(...)

   spot_setup = trainer.SpotpySetup(
      socont, parameters, forcing, obs,
      obj_func='kge_2012',
      periods=periods,
   )
   sampler = trainer.calibrate(spot_setup, 'dds', 5000)

For the validation, do **not** restart cold on the validation period: re-run the
best parameters once over the full span (continuous, warm states) and read the
score of every period from its date slice:

.. code-block:: python

   best = trainer.get_best(sampler)

   # A fresh model over the full span (a model instance is single-use).
   socont_full.setup(
      spatial_structure=hydro_units,
      output_path='/path/to/dir',
      period=periods.simulation,
      spinup=periods.spinup,
   )
   parameters.set_values(best['parameters'])
   socont_full.run(parameters, forcing)

   scores = hb.evaluate_periods(socont_full, obs, periods,
                                metrics=('kge_2012', 'nse'))
   print(scores)   # one row per period, one column per metric

``evaluate_periods()`` also accepts a ``transform`` (see :ref:`discharge
transformations <discharge-transformations>`), applied to each period's observed
and simulated series before computing its metrics; with an ``'auto'`` epsilon it
is resolved separately per period, from that period's own observations. A
**list** of transforms evaluates them all at once — the columns then become a
``(transform, metric)`` MultiIndex:

.. code-block:: python

   scores = hb.evaluate_periods(socont_full, obs, periods,
                                metrics=('kge_2012', 'nse'),
                                transform=[None, 'power(0.2)'])
   scores['power(0.2)']   # the low-flow-emphasis columns

The same forcing object serves every period (the forcing may be longer than the
modelling period; only coverage is required). A single date slice can also be
scored directly with ``model.eval(metric, obs, period=periods.validation)``.
See the complete example in ``examples/basics/calibrate_validate_periods.py``.


.. _parameter-ensembles:

Parameter uncertainty (ensembles)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A calibration returns one best parameter set, but many sets usually fit the
observations almost as well — and they disagree on everything the observations
do not constrain. :class:`~hydrobricks.ParameterEnsemble` keeps those sets and
:func:`~hydrobricks.run_ensemble` runs them all, so a simulation comes with a
band instead of a single line.

Select the sets out of a finished calibration:

.. code-block:: python

   sampler = trainer.calibrate(spot_setup, 'mc', 5000)

   ens = hb.ParameterEnsemble.from_sampler(sampler, threshold=0.7, keep=50)
   ens.to_csv('parameter_sets.csv')     # one row per set, real values

   print(len(ens))
   print(ens.spread())       # per parameter: min/median/max, range covered

``from_sampler`` reads the sampled sets through
:func:`trainer.get_results <hydrobricks.trainer.get_results>`, so the stored
values are mapped back to **real** parameter values (undoing any
:ref:`transform <parameter-transforms>`) and the scores are always skills where
higher is better, whatever the algorithm's optimization direction. The sets the
calibration rejected (constraints, out-of-range draws) are dropped. The
selection combines:

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - Argument
     - Meaning
   * - ``keep``
     - How many sets at most, the best ones.
   * - ``threshold``
     - Keep the sets scoring at least this much — a behavioural threshold, the
       GLUE way of defining an ensemble.
   * - ``quantile``
     - Keep the sets at or above this quantile of the scores (``0.99``: the
       best percent).
   * - ``pareto``
     - Keep the non-dominated front of a multi-objective calibration
       (``combine='pareto'``).
   * - ``dedup_tol``
     - Drop a set that repeats one already kept, as a fraction of the parameter
       range (``0.01``: within 1 % on *every* parameter), in the space the
       parameter was sampled in (a log-scaled one in decades).
   * - ``objective``
     - Which score column to rank on, for a multi-objective calibration.

.. warning::

   The best 50 sets of a **converging** optimizer (``dds``, ``sceua``) are
   variations of one solution — that is what convergence means — and their band
   is meaninglessly narrow. A parameter uncertainty sample comes from ``'mc'``,
   ``'lhs'``, ``'dream'`` or ``'demcz'`` with a behavioural ``threshold``, or
   from the Pareto front of a multi-objective run. The selection warns when the
   retained sets cover less than 1 % of the parameter ranges.

Then run them. The model is **not** set up again: it is reset between runs, as
during a calibration, so N sets cost N simulations and nothing more:

.. code-block:: python

   run = hb.run_ensemble(
      socont_full, parameters, ens,
      forcing=forcing,
      observations=obs,
      periods=periods,
      metrics=['kge_2012', 'nse'],
      transform=[None, 'power(0.2)'],
   )

   run.discharge              # one column per set, indexed by date
   run.quantiles([0.05, 0.5, 0.95])    # the uncertainty band
   run.scores                 # per set: (period, transform, metric) columns
   run.score_summary()        # the spread of the scores over the sets
   run.coverage(obs, periods) # share of observations inside the band
   run.to_csv('ensemble/')    # sets, series, band, scores

The parameter values of the ``ParameterSet`` are restored when the run returns:
an ensemble is an analysis, not a change of the calibrated parameters. A set
that cannot be run (out of range, constraints not satisfied, a model failure)
is reported in ``run.skipped`` rather than aborting the whole ensemble, and
``keep_discharge=False`` keeps only the scores when the series of every set
would not fit in memory.

``coverage`` gives the numbers a band is judged on, per period: the share of
the observations it contains (``coverage``) — the closer to its nominal width
(90 % for a 5-95 % band) the better calibrated the ensemble is — the shares
under and over it (``below``: the model too high there; ``above``: too low),
how wide it had to be (``band_width``, and ``relative_width`` over the mean
observed discharge, comparable between catchments), and the coverage of the
high and low flows alone (``coverage_high``: observations above their 90th
percentile; ``coverage_low``: below their 10th), where a band usually fails
first. The observations are matched to the simulation by date, so a record
that starts later or has gaps is compared on the days it has.

Two more columns put these numbers in perspective. ``nominal`` is the share the
band should hold: ``upper - lower`` for a quantile band, but ``(n - 1) / (n +
1)`` for the envelope of ``n`` sets (``lower=0, upper=1``) — the chance that a
new member falls between the extremes of ``n`` others, 0.82 for 10 sets. With
few sets, a 5-95 % band is the envelope anyway, so compare its coverage to that
value, not to 0.90. ``interval_score`` (and ``relative_interval_score``, over
the mean observed discharge) is the interval score of Gneiting and Raftery
(2007): the band width plus, for every observation outside it, its distance to
the band divided by the share left out on that side. Lower is better, and it is
the one number to rank bands by: a band cannot score well by being wide (which
buys coverage) nor by being narrow (which buys width), only by being both
narrow and right.

``plot`` draws the band against the observations, with the median, the set
with the best selection score and, in the legend, the share of observations
inside the band (the same number as ``coverage``). It needs matplotlib.

.. code-block:: python

   ax = run.plot(obs, period='validation', periods=periods)
   run.plot(obs, period=('2015-10-01', '2016-09-30'), log=True,
            path='band_2016.png')       # log axis for the low flows

A period name, a :class:`~hydrobricks.periods.Period` or a ``(start, end)`` pair
selects the window: decades of daily values make an unreadable figure. The
band spans ``lower`` to ``upper`` (5 % and 95 % by default); ``ax=`` draws on
existing axes and the axes are returned for further styling.

A band built from the parameters alone ignores the errors of the forcing, of
the observations and of the model structure, so it usually holds well under
its nominal share of the observations. A low coverage is therefore expected;
what it tells is where the model misses (often the peaks and the recessions)
rather than how wide the true uncertainty is.

A parameter feeding the forcing spatialization (a ``data`` parameter such as a
precipitation correction factor) is handled as during a calibration: the
forcing operations are replayed for every set, so the new value actually
reaches the model. The ``forcing`` argument is then required.

The sets are independent, so they can run side by side: with ``workers=N`` they
are shared out between N threads, each running its own model (the simulation
releases the GIL, so the threads really run in parallel). A model cannot run
two sets at once, so the ``N - 1`` extra models come from a ``setup_factory``,
a callable returning a new ``(model, parameters, forcing)`` triple set up like
the first one. The parameter values not in the sets are copied from
``parameters`` onto every worker, and the result is identical to a sequential
run, in the same order.

.. code-block:: python

   def setup_factory():
       model = hb.models.Socont(soil_storage_nb=2)
       model.setup(spatial_structure=hydro_units, output_path='outputs',
                   start_date='1981-01-01', end_date='2020-12-31')
       return model, model.generate_parameters(), forcing

   run = hb.run_ensemble(
      socont_full, parameters, ens,
      forcing=forcing, observations=obs, periods=periods,
      workers=8, setup_factory=setup_factory,
   )

Every worker holds a full model in memory and costs one setup. A
:ref:`project <project-files-ensemble>` builds the workers itself
(``workers`` in its ``ensemble`` section, or ``project.run_ensemble(workers=8)``).

The sets need not come from a calibration at all: a CSV with one column per
parameter is enough, which is how a published or hand-made collection of sets
is run.

.. code-block:: python

   ens = hb.ParameterEnsemble.from_csv('parameter_sets.csv')
   ens.check(parameters)      # names, ranges and constraints, all at once

The same workflow is declared as data in a :ref:`project file
<project-files-ensemble>`, and aggregated over a whole comparison matrix in a
:ref:`study file <study-files>`.


.. _parallel_calibration:

Parallel calibration
^^^^^^^^^^^^^^^^^^^^^

Depending on the calibration approach, the model can be run many times with independent 
parameter sets, so it can be spread across CPU cores. SPOTPY ships parallel backends 
(``parallel='mpc'`` for multiprocessing), but to use them the setup has to be sent to
worker processes. The model, forcing, and observations are backed by the C++ core and
cannot be pickled, so they must be **rebuilt inside each worker** rather than shipped.

The simplest way to do this is
:func:`calibrate_from_factory <hydrobricks.trainer.calibrate_from_factory>`. You write a
single *factory* — a module-level function that builds everything and returns a
``(model, parameters, forcing, obs)`` tuple — and one call does the rest. The same code
runs sequentially or in parallel; only ``parallel`` changes.

.. code-block:: python

   import hydrobricks.trainer as trainer

   def build():
       # Build the model, parameters, forcing and observations here, then:
       return socont, parameters, forcing, obs

   if __name__ == '__main__':
       sampler = trainer.calibrate_from_factory(
           build,
           'mc',
           10000,
           warmup=365,
           obj_func='nse',
           dbname='socont_MC',
           dbformat='csv',
           parallel='mpc',     # 'seq' for a single process
           n_workers=4,        # optional; default is all logical CPUs
       )
       results = sampler.getdata()

.. note::

   - The ``'mpc'`` backend requires the optional `pathos <https://pypi.org/project/pathos/>`_
     package (``pip install pathos``).
   - The factory must be a top-level (module-level) function so it can be pickled; lambdas
     and closures will not work.
   - On Windows (and any platform that spawns workers) the call must run under an
     ``if __name__ == '__main__':`` guard.
   - Not every algorithm benefits equally: independent samplers such as ``mc``, ``lhs``,
     ``rope`` and the ``dream`` chains scale close to linearly with the number of cores,
     whereas DDS and SCE-UA improve their best set step by step and see a smaller
     speedup.

For finer control you can assemble the pieces yourself:
:meth:`SpotpySetup.from_factory <hydrobricks.trainer.SpotpySetup.from_factory>` (whose
factory returns just ``(model, forcing, obs)``, with ``parameters`` passed separately)
builds the picklable setup, and
:func:`calibrate <hydrobricks.trainer.calibrate>` runs a given setup with the chosen
backend and ``n_workers``. The single-process path is unchanged: a ``SpotpySetup`` built
directly from objects (no factory) still works with ``parallel='seq'`` (the default).

.. _glacier_mass_balance_calibration:

Calibrating on glacier mass balance
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

On glacierized catchments, the observed glacier **mass balance** (e.g. from
`GLAMOS <https://www.glamos.ch>`_) is a strong, independent constraint on the snow and
ice melt parameters.
Hydrobricks can use it alongside discharge during calibration. Everything happens on the
Python side; the simulation itself is unchanged (there is no data assimilation).

Observed mass balance is loaded from a CSV file with
:class:`GlacierMassBalanceObservations
<hydrobricks.evaluation.glacier_mass_balance.GlacierMassBalanceObservations>`, one of the
auxiliary observation classes in the :mod:`hydrobricks.evaluation` subpackage. The GLAMOS
"fixdate" products have a dedicated preset (whole-glacier or per elevation band; annual,
winter and summer balances), with the observation periods taken from the per-row dates in
the file, so calendar and hydrological years are both handled:

.. code-block:: python

   glacier_mb = hb.GlacierMassBalanceObservations.from_glamos(
       '/path/to/massbalance_fixdate.csv',
       kind='whole',                 # or 'elevationbins'
       glacier_id='B43-03',
       balance_types=('annual', 'winter', 'summer'),
   )

For non-GLAMOS data, ``from_csv`` reads any tabular CSV: map the value and period
columns (explicit ``date_start_col`` / ``date_end_col``, or a ``year_col`` with a
``hydro_year_start`` month), optionally add elevation-band columns, and set the units:

.. code-block:: python

   glacier_mb = hb.GlacierMassBalanceObservations.from_csv(
       '/path/to/mass_balance.csv',
       value_col='Ba', balance_type='annual',
       year_col='year', hydro_year_start='October',   # or date_start_col/date_end_col
       value_unit='mm_we',
   )

.. _glacier_mass_balance_by_type:

Seasonal balances as separate signals
"""""""""""""""""""""""""""""""""""""

``from_glamos`` with several ``balance_types`` **pools** them: the annual, winter and
summer values are concatenated into a single vector scored by a single metric. When the
file reports the three, that is rarely what you want. The benchmark an error metric is
normalized against (see *Comparable ranges* below) is then the spread of the pooled
vector, which is dominated by the winter/summer contrast — their means have opposite
signs and are hundreds to thousands of mm w.e. apart — rather than by the interannual
variability the melt parameters control. A model that merely reproduces the seasonal
cycle already scores well, while possibly being *worse* than the per-season climatology
on each season taken alone.

:meth:`from_glamos_by_type
<hydrobricks.evaluation.glacier_mass_balance.GlacierMassBalanceObservations.from_glamos_by_type>`
loads the same file as **one signal per balance type** instead, returning a list ready to
be passed as ``extra_observations``:

.. code-block:: python

   glacier_mb = hb.GlacierMassBalanceObservations.from_glamos_by_type(
       '/path/to/massbalance_fixdate.csv',
       kind='whole',
       glacier_id='B43-03',
       metric='rmse',
       total_weight=0.5,   # weight of the mass balance as a whole
       weight_shares={'annual': 2.0, 'winter': 1.0, 'summer': 1.0},
   )

Each signal is then scored against **its own** benchmark, carries its own ``weight`` and
— in ``'constraint'`` mode — its own tolerance, relative to its own observed mean.
``total_weight`` is distributed over the returned signals following ``weight_shares``;
only the ratios matter, so the example above gives the annual balance twice the weight of
each season. Every signal knows its ``balance_type``, which labels it in reports and
plots:

.. code-block:: python

   for signal in glacier_mb:
       print(signal.balance_type, len(signal), signal.weight)
   # annual 11 0.25
   # winter 11 0.125
   # summer 12 0.125

Giving the annual balance a larger share is usually the right default: it is the quantity
the glacier's fate depends on, and since it is (to the fixed-date bookkeeping) the sum of
the winter and summer balances, an even split lets the optimizer buy two seasonal
improvements with one worse annual value.

**Missing balance types.** Seasonal balances are not always reported: many series (WGMS
entries, geodetic surveys, most non-Swiss monitoring) carry the annual balance only, and
GLAMOS itself leaves the winter date and the ``Bw`` / ``Bs`` columns empty for some
glaciers and years. A requested type with no usable row is **skipped** (with a log
message) rather than returned as an empty signal, and ``weight_shares`` is renormalized
over the types actually found — so an annual-only source gets the whole
``total_weight`` instead of a third of it. A ``DataError`` is raised if none of the
requested types has a usable observation.

.. note::

   An empty auxiliary signal cannot be scored, and :class:`SpotpySetup
   <hydrobricks.trainer.SpotpySetup>` rejects one at construction with a ``DataError``
   naming it (each signal exposes a ``name``, e.g.
   ``glacier mass balance (winter, whole)``). Left in place it would make every parameter
   set score the rejection penalty, which looks like a calibration that never finds a
   behavioural run.

Use plain ``from_glamos`` when a single, pooled signal is what you want — with a
single balance type the two are equivalent. ``from_csv`` already loads one balance type
per call, so build the list yourself (and set each ``weight``) for a non-GLAMOS source
that reports several.

What is compared (glaciological vs. geodetic)
"""""""""""""""""""""""""""""""""""""""""""""

Hydrobricks computes the **glaciological (surface) mass balance** — accumulation minus
ablation at the glacier surface, which is exactly what the glaciological method (stakes,
as used by GLAMOS) measures. Per glacier hydro unit and observation period:

.. math::

   B = \Delta S - \sum_t M_\text{ice} + \sum_t T

where :math:`S` is the glacier snowpack water equivalent (a stock),
:math:`M_\text{ice}` the glacier ice-melt flux and :math:`T` the snow transformed into
ice. This follows from
:math:`B = (P_\text{snow} + \text{refreeze}) - (M_\text{snow} + M_\text{ice})` together
with :math:`\mathrm{d}S/\mathrm{d}t = P_\text{snow} + \text{refreeze} - M_\text{snow} - T`,
so the snowfall, snowmelt and refreezing terms collapse into :math:`\Delta S` and only the
snowpack stock, the ice melt and the snow-to-ice transfer are needed.

The transfer term matters only when snow is turned into ice: that snow leaves the
snowpack but not the glacier, so it must not count as ablation. Both mechanisms are
accounted for automatically:

* the continuous :ref:`snow-to-ice transformation process
  <snow-to-ice-transformation-process>` (``snow_ice_transformation`` model option), whose
  output is read from the recorded series;
* the :ref:`ActionGlacierSnowToIceTransformation <snow-to-ice-transformation>` action,
  which moves the whole glacier snowpack to the ice at the start of its date. The amount
  it transfers is the snowpack recorded at the end of the previous time step; the action
  dates are taken from the actions registered with ``model.add_action()``.

Without any transformation, :math:`T = 0` and the balance reduces to
:math:`\Delta S - \sum_t M_\text{ice}`.

This **flux-based surface** balance is preferred over a state difference
:math:`\Delta(\text{snow} + \text{ice})`. With a delta-h evolution, the state difference
per elevation band is contaminated by the dynamic ice redistribution and becomes a
*geodetic* per-band balance, whereas GLAMOS reports the *glaciological* (surface) balance
per band. The flux formula excludes dynamics and stays a clean surface balance whether or
not the geometry evolves, and works with both the default infinite ice storage and a
finite ice storage. Per-band values are normalized by the model's own (time-varying)
glacier area, for self-consistency with the simulated geometry.

.. note::

   The glacier snowpack and ice-melt series (and the snow-to-ice transformation output,
   when the model has that process) must be recorded so they can be read from memory
   each iteration (no file dump). Two options:

   * create the model with ``record_all=True`` (records everything), or
   * record only what the signal needs by calling ``glacier_mb.configure_recording(model)``
     **before** ``model.setup()`` — a lightweight, targeted alternative that logs just the
     required stores and fluxes (see :ref:`selective_recording`).

   Both a **static glacier** (the default ``glacier_infinite_storage=True``) and an
   evolving glacier (delta-h or area-scaling action) work in a calibration loop: the
   glacier extent and ice volume are automatically reset to their initial state at the
   start of every run, so the model re-runs cleanly across the many iterations.

Three ways to use the mass balance
""""""""""""""""""""""""""""""""""

Discharge stays the **primary** signal (the ``discharge`` argument of
:class:`SpotpySetup <hydrobricks.trainer.SpotpySetup>`); auxiliary signals such as
glacier mass balance are passed as a list to ``extra_observations``. Each auxiliary
signal carries its own ``metric``, ``weight``, ``mode`` and ``tolerance`` (set on the
object), and the setup-level ``combine`` argument selects how the objective terms are
aggregated:

* ``mode='objective'`` with ``combine='weighted'`` — a single score combining the
  discharge and mass-balance goodness of fit, ``discharge_weight * f(Q) + weight *
  f(MB)``. Works with every SPOTPY algorithm (including SCE-UA).
* ``mode='objective'`` with ``combine='pareto'`` — returns a
  ``[discharge, *objective signals]`` objective vector for a multi-objective sampler
  (SPOTPY's ``NSGAII``), yielding a Pareto front rather than a single best run. The
  vector has one component per ``'objective'`` signal plus the discharge; read its length
  from ``SpotpySetup.n_objectives`` rather than counting by hand, and pass it as the
  sampler's ``n_obj`` so the two always agree.

.. note::

   **Comparable ranges.** Mixing a discharge KGE/NSE (≤ 1, where 1 is perfect) with an
   auxiliary RMSE (in the signal's units, where 0 is perfect) in a weighted sum would let
   the largest-magnitude term dominate and make the weights meaningless. By default
   (``normalize=True``, for ``combine='weighted'``) each term is therefore combined as a
   **benchmark skill score**: an error metric ``E`` becomes ``1 - E / E_ref`` where
   ``E_ref`` is the error of predicting the mean/climatology of that signal's
   observations (for RMSE, an NSE-like score), while skill metrics (NSE, KGE, ...) are
   used as they are. Every term then shares the same scale — **1 = perfect, 0 = no better
   than the benchmark** — so ``discharge_weight`` and each signal's ``weight`` are
   directly comparable. Pass ``normalize=False`` to combine the raw oriented metrics
   instead. With ``combine='pareto'`` each component is oriented (and normalized) the
   same way, but they are neither weighted nor summed — the sampler optimizes them
   separately, which is the point of a Pareto front.

* ``mode='constraint'`` — a behavioural pass/fail filter: runs whose mean absolute
  mass-balance error exceeds a tolerance are rejected, while the discharge metric remains
  the objective. The tolerance is either absolute, in the signal's units, via
  ``tolerance`` (mm w.e.), or relative via ``relative_tolerance`` (a fraction of the mean
  absolute observed value, e.g. ``0.1`` for 10 %). Set exactly one of the two. With one
  signal per balance type a run must pass every filter, and a relative tolerance is taken
  against each type's own observed mean instead of the pooled one. Weights play no role
  here: constraints filter, they do not score.

.. code-block:: python

   # Weighted multi-objective (discharge KGE + mass-balance NSE)
   glacier_mb.metric, glacier_mb.weight, glacier_mb.mode = 'nse', 1.0, 'objective'
   spot_setup = trainer.SpotpySetup(
       socont, parameters, forcing, discharge,
       warmup=365,
       obj_func='kge_2012',
       extra_observations=[glacier_mb],
       combine='weighted',
       discharge_weight=1.0,
   )
   sampler = trainer.calibrate(spot_setup, 'dds', 5000, dbformat='ram')

   # Pareto front (NSGAII needs n_obj via sample_kwargs)
   spot_setup = trainer.SpotpySetup(
       socont, parameters, forcing, discharge, warmup=365,
       obj_func='kge_2012',
       extra_observations=glacier_mb, combine='pareto',
   )
   sampler = trainer.calibrate(
       spot_setup, 'NSGAII', 5000, dbformat='ram',
       sample_kwargs={'n_obj': spot_setup.n_objectives, 'n_pop': 50},
   )

   # Behavioural filter (reject runs whose mass balance is off by > 500 mm w.e.)
   glacier_mb_constraint = hb.GlacierMassBalanceObservations.from_glamos_by_type(
       '/path/to/massbalance_fixdate.csv', kind='whole', glacier_id='B43-03',
       mode='constraint', tolerance=500.0,   # or relative_tolerance=0.1
   )
   spot_setup = trainer.SpotpySetup(
       socont, parameters, forcing, discharge, warmup=365,
       obj_func='kge_2012',
       extra_observations=glacier_mb_constraint,
   )

The simulated mass balance can also be computed on its own (for plotting or evaluation)
with the observation's ``simulated`` method after a run — once per signal when the
balance types are split:

.. code-block:: python

   socont.run(parameters=parameters, forcing=forcing)
   for signal in glacier_mb:
       sim_mb = signal.simulated(socont)      # aligned with signal.observed()
       print(signal.balance_type, hb.evaluate(sim_mb, signal.observed(), 'rmse'))

A complete example is available in
`calibrate_with_glacier_mass_balance.py
<https://github.com/hydrobricks/hydrobricks/blob/main/examples/advanced/calibrate_with_glacier_mass_balance.py>`_.

.. _snow_cover_calibration:

Calibrating on snow cover
^^^^^^^^^^^^^^^^^^^^^^^^^^

Observed **snow cover fraction** from remote sensing (e.g. `MODIS
<https://nsidc.org/data/modis>`_) is another independent constraint, particularly on the
snow accumulation and melt parameters. It is used alongside discharge with
:class:`SnowCoverObservations <hydrobricks.evaluation.snow_cover.SnowCoverObservations>`,
another auxiliary observation class in the :mod:`hydrobricks.evaluation` subpackage,
scored by RMSE by default. As with glacier mass balance, everything happens on the Python
side; the simulation itself is unchanged (there is no data assimilation).

From SWE to a snow-cover fraction
"""""""""""""""""""""""""""""""""

The model stores only the snow water equivalent (SWE) per hydro unit, with no explicit
snow-cover-fraction state. The fraction of a hydro unit that is snow-covered is therefore
derived from the recorded SWE at evaluation time, through a simple linear depletion curve:

.. math::

   f = \min\!\left(1, \frac{\text{SWE}}{\text{SWE}_\text{full}}\right)

i.e. the covered fraction grows linearly with SWE until it reaches a full-cover threshold
``swe_full`` [mm w.e.] (a fixed, configurable argument of the observation; default
``100``). When a hydro unit carries several land covers (open ground, glacier, ...), each
with its own snowpack, the unit-level fraction is the land-cover-fraction-weighted mean of
the per-cover fractions. Pass ``land_covers=['open']`` to restrict the signal to specific
land covers (e.g. to ignore snow on glaciers).

Loading the observations
""""""""""""""""""""""""

The observations are per ``(hydro unit, date)`` fractions in ``[0, 1]``. A remote-sensing
raster stack is aggregated per hydro unit (reusing the raster of hydro-unit ids, as for the
gridded forcing); cloud/nodata pixels are ignored, ``value_scale`` rescales e.g. a 0–100 %
product to a fraction, and ``valid_min`` / ``valid_max`` drop out-of-range **quality/error
codes** (many snow products encode clouds, water or no-decision as values above 100). Four
loaders are available, all sharing the aggregation and filtering options:

``from_modis`` reads the MODIS daily snow products (MOD10A1 / MYD10A1), distributed as
HDF-EOS tiles in the sinusoidal projection, one date per file. It parses the date from the
file name, mosaics the tiles of a date, reprojects to the hydro-unit raster's CRS, and
aggregates. The HDF-EOS georeferencing is read from the file's ``StructMetadata`` and the
files are read with xarray's ``netcdf4`` engine, so **no special HDF4/GDAL build is
needed**:

.. code-block:: python

   snow_cover = hb.SnowCoverObservations.from_modis(
       '/path/to/MOD10A1_tiles/',        # a folder of tiles (or a single file)
       raster_hydro_units='/path/to/unit_ids.tif',
       hydro_units=catchment.hydro_units,
       file_pattern='MOD10A1*.hdf',
       variable='NDSI_Snow_Cover',
       value_scale=0.01,                 # 0-100 % -> 0-1
       valid_min=0, valid_max=100,       # drop quality/error codes (> 100)
       min_valid_ratio=0.5,              # drop a unit/date with too many cloudy pixels
       swe_full=100.0,
       cache_dir='/path/to/cache',       # optional: cache the aggregated result
   )

Aggregating a multi-year archive of daily tiles is slow (it reprojects and reduces one
tile per date), so pass ``cache_dir`` to store the per-``(unit, date)`` result as a CSV
named ``snow_cover_<hash>.csv``. The hash is built from the hydro-unit id raster (the
discretization), the aggregation options and a signature of the input tiles, so a later
run with the same inputs loads the CSV directly — while different discretizations or
options never collide. The cache uses the same long format as ``from_csv``. The same
``cache_dir`` option is available on ``from_netcdf`` and ``from_hdf5`` (whose spatial
reprojection and per-unit extraction are likewise worth caching).

For data already stacked into a NetCDF (or HDF5) file with a time dimension, use
``from_netcdf`` (or ``from_hdf5``, which needs the ``h5netcdf`` package):

.. code-block:: python

   snow_cover = hb.SnowCoverObservations.from_netcdf(
       '/path/to/snow_cover.nc',
       raster_hydro_units='/path/to/unit_ids.tif',
       hydro_units=catchment.hydro_units,
       var_name='NDSI_Snow_Cover',
       value_scale=0.01, nodata=255, valid_max=100, swe_full=100.0,
   )

Pre-aggregated per-unit fractions (prepared externally) load from a long-format CSV with
``from_csv`` by mapping the date, unit-id and value columns:

.. code-block:: python

   snow_cover = hb.SnowCoverObservations.from_csv(
       '/path/to/snow_cover.csv',
       date_col='date', unit_col='unit_id', value_col='scf',
       value_scale=1.0, swe_full=100.0,
   )

.. note::

   The snowpack snow-content series (and the land-cover fractions) must be recorded so they
   can be read from memory each iteration. As for glacier mass balance, either create the
   model with ``record_all=True``, or record only what the signal needs by calling
   ``snow_cover.configure_recording(model)`` **before** ``model.setup()`` (see
   :ref:`selective_recording`).

Using the snow cover
""""""""""""""""""""

Snow cover is combined with discharge exactly like glacier mass balance — the same
``mode`` (``'objective'`` / ``'constraint'``), ``weight``, ``tolerance`` /
``relative_tolerance`` and setup-level ``combine`` apply (see
:ref:`glacier_mass_balance_calibration`). The observation's units here are a fraction in
``[0, 1]``, so a constraint ``tolerance`` is also a fraction:

.. code-block:: python

   spot_setup = trainer.SpotpySetup(
       socont, parameters, forcing, discharge,
       warmup=365,
       obj_func='kge_2012',
       extra_observations=[snow_cover],   # metric defaults to 'rmse'
       combine='weighted',
   )
   sampler = trainer.calibrate(spot_setup, 'dds', 5000, dbformat='ram')

The simulated snow cover can also be computed on its own (for plotting or evaluation) with
the observation's ``simulated`` method after a run:

.. code-block:: python

   socont.run(parameters=parameters, forcing=forcing)
   sim_scf = snow_cover.simulated(socont)

A complete example is available in
`calibrate_with_snow_cover.py
<https://github.com/hydrobricks/hydrobricks/blob/main/examples/advanced/calibrate_with_snow_cover.py>`_.

Prior distributions
^^^^^^^^^^^^^^^^^^^

The default prior distribution is uniform over the parameter range defined by ``min``
and ``max``. A non-uniform prior can be assigned when prior knowledge — from the
literature or previous calibrations — justifies concentrating the search:

.. code-block:: python

   parameters.set_prior('a_snow', spotpy.parameter.Normal(mean=4, stddev=2))

Prior distributions provided by SPOTPY: ``Uniform``, ``Normal``, ``logNormal``,
``Chisquare``, ``Exponential``, ``Gamma``, ``Wald``, ``Weibull``.
