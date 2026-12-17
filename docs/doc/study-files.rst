.. _study-files:

Study files (comparing settings)
================================

A **study file** declares a whole comparison experiment as data: a base
:ref:`project configuration <project-files>` plus a ``matrix`` — in the spirit
of a GitHub Actions matrix — whose dimensions are crossed into independent
**jobs**, one calibration and assessment per combination. This makes
*multi-anything* comparisons (catchments × model structures × objective
functions × discharge transformations × ...) a one-file affair:

.. code-block:: console

   $ hydrobricks study list my_study.yaml          # the jobs and their status
   $ hydrobricks study validate my_study.yaml      # check every job up front
   $ hydrobricks study run my_study.yaml <job_id>  # run ONE job
   $ hydrobricks study run my_study.yaml --all     # or everything pending
   $ hydrobricks study assess my_study.yaml        # aggregate + comparison pivot

Each job is fully independent and **idempotent** (a finished job writes a JSON
record and is skipped on re-run), so a big grid parallelizes by simply
launching one process per job — see :ref:`below <study-files-parallel>`.


An annotated example
--------------------

.. code-block:: yaml

   name: my-study
   output: results            # study directory: jobs/, results/, cache/

   base:                      # a project-config skeleton: everything shared
     periods:
       calibration: [1981-01-01, 2000-12-31]
       validation: [2001-01-01, 2020-12-31]
       spinup: 4y
     forcing:
       time: {column: date, format: "%d/%m/%Y"}
       columns:
         precipitation: precip(mm/day)
         temperature: temp(C)
         pet: pet(mm/day)
     calibration:
       algorithm: dds
       repetitions: 5000

   variants:                  # named config patches, per dimension
     catchment:
       appenzell:
         hydro_units: {file: appenzell/hydro_units.csv}
         forcing: {file: appenzell/meteo.csv, ref_elevation: 1253}
         observations:
           file: appenzell/discharge.csv
           time: {column: Date, format: "%d/%m/%Y"}
           column: Discharge (mm/d)
       stgallen:
         # ... same structure ...
     model:
       socont2:
         model:
           name: socont
           options: {soil_storage_nb: 2, surface_runoff: linear_storage}
         calibration:
           parameters: [a_snow, A, k_slow_1, k_slow_2, k_quick, percol]
       gr4j:
         model: {name: gr4j, options: {snow_melt_process: "melt:degree_day"}}
         calibration:
           parameters: [X1, X2, X3, X4, a_snow]

   matrix:                    # the grid: dimensions are crossed into jobs
     catchment: [appenzell, stgallen]
     model: [socont2, gr4j]
     objective: [kge_2012, kge_np]      # shorthand -> calibration.objective
     transform: [none, "power(0.2)"]    # shorthand -> calibration.transform
     exclude:                           # remove combinations (partial match)
       - {model: gr4j, transform: "power(0.2)"}
     include:                           # append extra combinations
       - {catchment: appenzell, model: socont2,
          objective: nse, transform: none}

   evaluation:                # cross-assessment of every finished job
     metrics: [kge_2012, kge_np, nse]
     transforms: [none, "power(0.2)"]

This study crosses 2 catchments × 2 models × 2 objectives × 2 transforms
(minus the excluded combinations, plus the included one). Every job
calibrates on the calibration period, re-runs the best parameter set over the
full span, and scores every declared period × evaluation transform × metric.


How matrix values are applied
-----------------------------

Any project-configuration key can be a dimension — that is what makes the
formulation generic. For a dimension ``d`` with value ``v``:

1. **Variant patch** — if the dimension appears under ``variants``, ``v``
   names a patch (``variants.d.v``) that is deep-merged onto the base config.
   Use this for anything structural: catchments, models, forcing datasets, ...
2. **Dotted config path** — if ``d`` contains a dot, it is a config path set
   to ``v`` directly, e.g. ``calibration.algorithm: [dds, mc]`` or
   ``model.options.soil_storage_nb: [1, 2]``.
3. **Shorthand** — ``objective`` maps to ``calibration.objective`` and
   ``transform`` to ``calibration.transform``, so the two most common
   comparison axes stay terse. A list there gives the values of the dimension,
   one per job; a combined objective (a list of transforms whose metrics are
   averaged, see :ref:`discharge transformations <discharge-transformations>`)
   goes into a variant patch instead, e.g. ``calibration: {transform: [none,
   "power(0.2)"]}``.

``exclude`` entries remove every combination matching *all* their items
(partial match, like GitHub Actions); ``include`` entries — which must give a
value for every dimension — are appended after the exclusions, so they can
re-add or extend the grid.

Each job then gets its own output directory (``<output>/jobs/<job_id>``) and
shares the study cache (``<output>/cache``): identical expensive steps, such
as regridding the same gridded forcing for two model structures, run once.
The job id is the sanitized matrix values joined with ``__`` — e.g.
``appenzell__socont2__kge_2012__power-0.2`` — and doubles as the result file
name.


Results
-------

A finished job writes ``<output>/results/<job_id>.json`` holding the matrix
values, the calibration score, the wall-clock time the calibration took, the
best parameter values and the long-format scores (period × transform ×
metric). ``assess`` aggregates all finished jobs into a tidy table,
``<output>/results/scores.csv``, with one column per matrix dimension plus
``period``, ``eval_transform``, ``eval_metric``, ``score``,
``calibration_score`` and ``calibration_seconds`` — ready to pivot however you
like:

.. code-block:: text

   eval_transform                            none              power(0.2)
   eval_metric                           kge_2012 kge_np   nse   kge_2012 kge_np   nse
   catchment model   objective transform
   appenzell socont2 kge_2012  none         0.512  0.535 0.427      0.777  0.774 0.412
   ...

A job whose ``calibration.repetitions`` is 0 is not calibrated: it runs with
the parameter values of its configuration and is assessed like the others — for
instance a model with a published parameter set next to its recalibrations:

.. code-block:: yaml

   variants:
     setup:
       recalibrated: {}
       published: {calibration: {repetitions: 0}}

Its record carries no algorithm, a calibration time of 0, and the values of the
``calibration.parameters`` as its best parameters.

The evaluation metrics/transforms are decoupled from the calibration ones
(the ``evaluation`` section), so you can, for instance, compare how a KGE′
calibration and a non-parametric-KGE calibration each score on a low-flow
(``power(0.2)``) evaluation.

``calibration_seconds`` measures the calibration alone (the model build and
the assessment are excluded), which is what makes a comparison of calibration
algorithms — ``matrix: {calibration.algorithm: [sceua, dds, ...]}`` — tell you
what each of them costs as well as what it achieves. It is wall-clock time, so
only jobs run on comparable hardware, and with the same number of
``repetitions``, are comparable.


Parameter ensembles per job
---------------------------

A job whose configuration carries an :ref:`ensemble section
<project-files-ensemble>` also runs its parameter ensemble: it keeps the
behavioural sets of its own calibration, runs them all and records the score of
every set. This is what tells two formulations apart when their best scores are
within noise of each other — the one whose behavioural sets agree is the one to
trust:

.. code-block:: yaml

   base:
     calibration:
       algorithm: mc
       repetitions: 5000
       parameters: [a_snow, A]
     ensemble:
       threshold: 0.7
       keep: 50
       dedup_tol: 0.01

Each job then writes its sets to ``jobs/<job_id>/parameter_sets.csv`` and its
ensemble outputs to ``jobs/<job_id>/ensemble/``, and its record carries the
score of every set, on every period, transform and metric of the
``evaluation`` section. Aggregated over the matrix:

.. code-block:: python

   table = study.assess_ensemble()        # results/ensemble_scores.csv
   print(study.band(period='validation')) # the score band per matrix cell
   coverage = study.assess_coverage()     # results/ensemble_coverage.csv

.. code-block:: bash

   hydrobricks study assess my_study.yaml --ensemble

``assess_ensemble`` is the long-format table (one row per job, set, period,
transform and metric) and ``band`` pivots it into the quantiles of the score
per matrix cell — the counterpart of :meth:`Study.pivot
<hydrobricks.Study.pivot>`, which reports the best set alone. A job that is
not calibrated (``repetitions: 0``) has no sets to select from: it is still
assessed on its single parameter set, and simply contributes no ensemble.

``assess_coverage`` tells whether the bands are honest: one row per job and
period with the share of the observations inside the band against its nominal
width, the shares under and over it, its width relative to the mean flow and
the coverage of the high and low flows (see :meth:`EnsembleRun.coverage
<hydrobricks.EnsembleRun.coverage>`). ``study assess --ensemble`` prints it for
the compared period.

An ensemble multiplies a job's model runs by the number of retained sets, so it
costs about as much as a short calibration per job; ``keep`` is the knob.

Combining jobs: calibration seeds and pools
-------------------------------------------

The jobs that differ only by one dimension — typically the calibration seed —
are calibrations of the same setup. :meth:`Study.combine_ensembles
<hydrobricks.Study.combine_ensembles>` gathers their parameter sets into one
ensemble per remaining cell, runs it over the full span and reports its
coverage, without any further calibration:

.. code-block:: yaml

   base:
     ensemble: {keep: 100}          # every job retains its best 100 sets
   variants:
     seed:
       seed01: {calibration: {seed: 9000}}
       seed02: {calibration: {seed: 9001}}
       # ...
   matrix:
     method: [dds, lhs]
     seed: [seed01, seed02]          # ...

.. code-block:: python

   study.combine_ensembles(across='seed', how='best')     # one optimum per seed
   study.combine_ensembles(across='seed', how='pooled',   # best 10 of all seeds
                           keep=10, dedup_tol=0.01)
   study.combine_ensembles(across=None, how='pooled',     # within each job:
                           keep=10, dedup_tol=0.1,        # 10 sets that differ
                           name='spread')

``how='best'`` takes the best set of each job; ``how='pooled'`` selects again
among the sets every job retained — the best ``keep`` of all the samples, since
a job's retained sets are its best ones. With ``across=None`` each job is its
own cell, which chooses a second ensemble out of one calibration (e.g. the best
10 that differ by more than 10 % of a parameter range, rather than the best 10
as they come, which for an optimizer are near-copies). Each cell is written to
``<output>/combined/<name>/<cell>/ensemble/``, and the coverage and per-set
scores of all the cells to ``results/combined_<name>_coverage.csv`` and
``..._scores.csv``. From the command line:

.. code-block:: bash

   hydrobricks study combine my_study.yaml --across seed --how pooled --keep 10


Using studies from Python
-------------------------

:func:`hydrobricks.load_study` returns a :class:`~hydrobricks.Study` with the
resolved jobs:

.. code-block:: python

   import hydrobricks as hb

   study = hb.load_study('my_study.yaml')

   [job.id for job in study.jobs]      # the grid
   study.validate()                    # optional: check every job's files

   study.run('appenzell__socont2__kge_2012__none')   # one job
   study.run_all()                                   # everything pending
   study.run_all(workers=8)                          # ... 8 at a time

   scores = study.assess()             # tidy long-format DataFrame
   print(study.pivot(period='validation'))

``load_study`` validates the study structure (dimensions, variants,
include/exclude, calibration settings) and reports every problem at once,
prefixed with the job id. The per-job project configurations (declared files,
CSV columns, ...) are checked when a job runs — or all at once with
``study.validate()`` / ``hydrobricks study validate``.

Each ``StudyJob`` exposes its resolved project ``config`` (a plain mapping
accepted by :func:`hydrobricks.load_project`), so a single job can also be
inspected or run manually.


.. _study-files-parallel:

Parallelizing the jobs
----------------------

The jobs are independent and idempotent, and the model itself is
single-threaded, so a study uses a multi-core machine by running several jobs
at once — one **process** per job. On a single machine, ``--workers`` does it
for you:

.. code-block:: bash

   hydrobricks study run my_study.yaml --all --workers 70

Each job runs in its own process, a failing one is reported without taking the
others down, and finished jobs are skipped — so the run can be interrupted and
restarted. The same from Python: ``study.run_all(workers=70)``, with an
optional ``on_done`` callback for progress.

Before fanning out, the **shared forcing** of each distinct setup is computed
once (``Study.warm_up``, in parallel as well; ``--no-warmup`` skips it). This
matters: the expensive step is regridding the gridded forcing onto the hydro
units, it is cached, and it depends only on the catchment — so without the
warm-up every job of a catchment would recompute it simultaneously, none of
them able to reuse the others' result. The workers are also pinned to a single
BLAS thread each, as a thread per core in every worker would only thrash.

For a cluster, keep launching one process per job with your own scheduler:

Bash / GNU parallel:

.. code-block:: bash

   hydrobricks study list my_study.yaml | awk '/pending/{print $2}' \
     | parallel -j 8 hydrobricks study run my_study.yaml {}

SLURM array (one array task per job):

.. code-block:: bash

   mapfile -t JOBS < <(hydrobricks study list my_study.yaml | awk '/pending/{print $2}')
   sbatch --array=0-$(( ${#JOBS[@]} - 1 )) --wrap \
     'hydrobricks study run my_study.yaml ${JOBS[$SLURM_ARRAY_TASK_ID]}'

Windows PowerShell:

.. code-block:: powershell

   hydrobricks study list my_study.yaml |
     Select-String '\[pending\]\s+(\S+)' |
     ForEach-Object { $_.Matches[0].Groups[1].Value } |
     ForEach-Object { Start-Job { hydrobricks study run my_study.yaml $using:_ } }
   Get-Job | Wait-Job

When enough jobs have finished, ``hydrobricks study assess`` (or
``study.assess()``) aggregates whatever is there — it does not require the
whole grid to be done.


Section reference
-----------------

``name``
   Optional study name (shown by ``study list``).

``output``
   The study directory (default: ``study`` next to the study file). Holds
   ``jobs/<job_id>/`` (each job's model outputs, and its ensemble when it runs
   one), ``results/`` (the JSON records, ``scores.csv``,
   ``ensemble_scores.csv`` and ``ensemble_coverage.csv``) and ``cache/``
   (shared across jobs).

``base``
   A project-configuration skeleton (see :ref:`project files
   <project-files>`), holding everything shared across jobs — typically the
   ``periods``, the shared ``forcing`` settings, ``data_parameters`` and the
   ``calibration`` defaults. It does not need to be complete on its own; the
   variant patches complete it.

``variants``
   Named config patches per dimension: ``variants.<dimension>.<name>`` is
   deep-merged onto the base when the matrix selects ``<name>``. A patch can
   touch any project section, including the model options and the
   :ref:`actions <project-files-actions>`: e.g. comparing
   :ref:`snow-to-ice methods <project-files-snow-to-ice>` (``none: {}``,
   ``swat: {model: {options: {snow_ice_transformation:
   transform:snow_ice_swat}}}``, ``yearly: {actions: {snow_to_ice: true}}``).
   An action can be switched off over the base with ``false`` (e.g.
   ``actions: {snow_to_ice: false}``).

``matrix``
   The dimensions (each a non-empty list of values) plus the optional
   ``exclude`` and ``include`` lists. Every job needs a resolved
   ``calibration`` section with ``repetitions`` and ``parameters``.

``evaluation``
   The cross-assessment applied to every finished job: ``metrics`` (metric
   names) and ``transforms`` (:ref:`discharge transformations
   <discharge-transformations>` specifications). Defaults to the job's own
   calibration objective and transform.

The ``base`` (or a variant patch) may also carry an ``ensemble`` section, which
makes every job run its own :ref:`parameter ensemble
<project-files-ensemble>`.
