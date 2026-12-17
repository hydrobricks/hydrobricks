Components
==========

.. automodule:: hydrobricks

.. _api_project:

Project files
-------------

.. autofunction:: hydrobricks.load_project

.. autoclass:: Project
   :members: setup, run, calibrate, run_ensemble, ensemble_coverage, parameter_sets_file
   :show-inheritance:

.. _api_study:

Study files
-----------

.. autofunction:: hydrobricks.load_study

.. autoclass:: Study
   :members:
   :show-inheritance:

.. autoclass:: hydrobricks.study.StudyJob
   :members:
   :show-inheritance:

.. _api_catchment:

Catchment
---------

.. autoclass:: Catchment
   :members:
   :undoc-members:
   :show-inheritance:

.. _api_hydrounits:

HydroUnits
----------

.. autoclass:: HydroUnits
   :members:
   :undoc-members:
   :show-inheritance:

.. _api_land_covers:

Land cover types
----------------

.. automodule:: hydrobricks.land_covers
   :members:

.. currentmodule:: hydrobricks

.. _api_soils:

Soil parameter tables
---------------------

.. automodule:: hydrobricks.soils
   :members:

.. currentmodule:: hydrobricks

.. _api_parameterset:

ParameterSet
------------

.. autoclass:: ParameterSet
   :members:
   :undoc-members:
   :show-inheritance:

.. autoclass:: Parameter
   :members:

.. _api_forcing:

Forcing
-------

.. autoclass:: Forcing
   :members:
   :undoc-members:
   :show-inheritance:

Discharge observations
----------------------

.. autoclass:: DischargeObservations
   :members:
   :undoc-members:
   :show-inheritance:

.. autoclass:: DischargeTransform
   :members:
   :undoc-members:
   :show-inheritance:

.. _api_periods:

Periods
-------

.. autoclass:: Period
   :members:
   :undoc-members:
   :show-inheritance:

.. autoclass:: Periods
   :members:
   :undoc-members:
   :show-inheritance:

.. autofunction:: hydrobricks.evaluate_periods

Results
-------

.. autoclass:: Results
   :members:
   :undoc-members:
   :show-inheritance:

TimeSeries
----------

.. autoclass:: TimeSeries
   :members:
   :undoc-members:
   :show-inheritance:

StructureGraph
--------------

.. autoclass:: hydrobricks.structure.StructureGraph
   :members:
   :undoc-members:
   :show-inheritance:

.. _api_river_network_graph:

RiverNetworkGraph
-----------------

.. autoclass:: hydrobricks.network.RiverNetworkGraph
   :members:
   :undoc-members:
   :show-inheritance:

.. autoclass:: hydrobricks.network.Subbasin
   :members:
   :undoc-members:

Trainer
-------

.. automodule:: hydrobricks.trainer

.. autoclass:: hydrobricks.trainer.SpotpySetup
   :members:
   :undoc-members:
   :show-inheritance:

.. autofunction:: hydrobricks.trainer.calibrate

.. autofunction:: hydrobricks.trainer.calibrate_from_factory

.. autofunction:: hydrobricks.trainer.get_best

.. autofunction:: hydrobricks.trainer.get_results

.. _api_ensemble:

Parameter ensembles
-------------------

.. automodule:: hydrobricks.ensemble

.. autoclass:: hydrobricks.ParameterEnsemble
   :members:
   :show-inheritance:

.. autoclass:: hydrobricks.EnsembleRun
   :members:
   :show-inheritance:

.. autofunction:: hydrobricks.run_ensemble

Evaluation (auxiliary observations)
-----------------------------------

.. automodule:: hydrobricks.evaluation

.. autoclass:: hydrobricks.evaluation.AuxiliaryObservation
   :members:
   :show-inheritance:

.. autoclass:: hydrobricks.evaluation.RecordingRequest
   :members:
   :show-inheritance:

.. autoclass:: hydrobricks.evaluation.GlacierMassBalanceObservations
   :members:
   :undoc-members:
   :show-inheritance:

.. autoclass:: hydrobricks.evaluation.SnowCoverObservations
   :members:
   :undoc-members:
   :show-inheritance:
