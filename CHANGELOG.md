# Changelog
All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).


## Unreleased

### Added

- Ensemble coverage: the interval score (Gneiting and Raftery, 2007), absolute and relative to the mean observed discharge, to rank bands by width and misses together; the nominal share of the envelope of n sets (`lower=0, upper=1`) is `(n-1)/(n+1)` instead of 1. `hydrobricks study assess --ensemble` prints the relative interval score.
- `Study.combine_ensembles(across=..., how='best'|'pooled')` and `hydrobricks study combine`: one ensemble per matrix cell out of the parameter sets the jobs of a dimension retained (e.g. the best set of each calibration seed, or the best sets pooled over the seeds), or within each job (`across=None`), with no further calibration.
- Parameter scales: each parameter spec declares the space it is sampled and calibrated in (`ParamSpec.scale`: `linear`, `log` or `asinh`), by one rule: a positive range spanning two orders of magnitude or more is on a log scale. `ParameterSet.set_scale()` / `get_scale()`, and `calibration.scale` in project files (e.g. `{k_slow_1: linear}`) to override it.
- `hydrobricks.Parameter`: the parameters of a `ParameterSet` as dataclass objects. `ParameterSet.get_parameter(name)` returns one by name or alias, iterating over a set yields them, and `ParameterSet.to_dataframe()` gives them as a table.
- `HydroUnits.get(name)`, `get_unit(name)`, `get_units()`, `remove_property(name)` and `to_dataframe(with_units=...)`, and a `units` argument to build hydro units from a DataFrame with plain column names.
- Radians as a unit (`rad`, `radian`, `radians`): slopes and aspects given in radians are converted to degrees when added to the hydro units.

- Discretization: a warning gives the number of cells and the area left out of the hydro units by fixed limits (`min_`/`max_elevation`, `_slope`, `_radiation`) narrower than the range of the values. They used to be dropped silently.
- Type stubs of the compiled module (`_hydrobricks.pyi`), for code completion and type checking.
- Link factors that are parameters: `ParameterSet.link_parameter(dependent, driver, factor="name")` makes the dependent follow the driver times another parameter, which is calibrated in its place, and `ParameterSet.add_auxiliary_parameter()` adds a parameter that only drives such links (it does not enter the model). In project files, `calibration.link` takes `{driver, factor}`, and a factor the model does not know is defined from the `parameters` section. For example, a snow correction factor kept at least as large as the rain one: `snow_corr_factor = rain_corr_factor x snow_rain_ratio`, with the ratio in [1, 1.5], so that no parameter set drawn by the calibration is rejected. With `out_of_range="reject"` (`out_of_range: reject` in the link), the dependent may keep a narrower range than the products reach (e.g. that snow factor capped at 1.5): the calibration rejects the sets outside it.
- Socont preset `low_flows`: a groundwater layer fed by a power-law percolation (`soil_storage_nb: 2`, `percolation_process: percolation:power_law`), with `A` in [50, 1000], `lp` in [0.4, 1] and `k_slow_2` in [0.0005, 0.1]. Paired with a calibration on the mean KGE of q and q^0.2 (`transform: [none, "power(0.2)"]`), it scored a validation KGE of 0.915 on q^0.2 and 0.865 on q^-0.5 on four Swiss catchments, against 0.845 and 0.763 for the default model calibrated on q, for 0.005 less on q.

### Changed

- Socont `k_slow_1` ranges over [0.001, 1] instead of [0.0001, 1] (except with `preset: original`): below 0.001 1/d, the slow reservoir became a near-closed store that the calibration used to hide water, which cost validation skill on four Swiss catchments.
- The reservoir response factors, the brick capacities (Socont `A`, HBV `fc`, PREVAH `fc`), the channel width and reference discharge, `reference_swe` and `rho_scale` are now sampled on a log scale in every model, as Socont `k_slow`/`beta` and the GR4J stores already were. Monte Carlo and LHS runs of HBV-96, PREVAH and the Socont `A` therefore draw different sets than before. Lowering a log-scaled minimum to 0 now needs `calibration.scale: {name: linear}`.
- `ParameterSet` no longer stores its parameters in a pandas DataFrame, which makes looking a parameter up and setting values about 900 times faster (`set_values` of 6 Socont parameters: 12.6 ms to 0.014 ms). `ParameterSet.parameters` is now a read-only DataFrame snapshot, `get_model_parameters()` returns a list of `Parameter` objects and `set_random_values()` a dict.
- A single alias given as a string (`aliases="dd"`) is one alias; it used to be split into one alias per character.
- `HydroUnits` stores its table with one column per property and the units apart, instead of (property, unit) columns. `hydro_units.hydro_units` is now a read-only copy with plain column names (use `get()`/`get_unit()`, or `to_dataframe(with_units=True)` for the former layout). The CSV files keep their two header rows.
- `HydroUnits.add_property(name, values, unit)`: the name and the unit are given apart (the `(name, unit)` pair is deprecated), and an existing property is replaced instead of duplicated.
- The known hydro unit properties are converted to a standard unit when they are added: area in m2, elevations in m, slope, aspect and coordinates in degrees. An elevation in km now works; a unit that cannot be converted to the standard one is rejected.
- The glacier tables (the profile of `compute_initial_ice_thickness` and `compute_lookup_table`, and the thickness change of `compute_ice_thickness_change`) have plain column names, in the units of `hb.preprocessing.GLACIER_TABLE_UNITS`. Profile files may have a units row, whose values are converted (e.g. an area in km2), or none; `hb.preprocessing.save_glacier_table()` and `read_glacier_table()` write and read them. Tables with (name, unit) columns are still accepted, with a deprecation warning. Existing lookup-table caches built from profile files are still used.
- `Catchment.calculate_connectivity()` returns plain `id` and `connectivity` columns, so `to_csv` now writes a single header row. `HydroUnits.set_connectivity()` reads files with or without the units row; a table with (name, unit) columns is still accepted, with a deprecation warning.
- Faster potential solar radiation: the DEM and the terrain terms are read and computed once instead of at every sun position, the cast shadows are computed with fewer temporary arrays, and the days are computed in parallel threads (`n_threads`, by default the available CPUs). The per-cell work now runs in a compiled kernel by default, with the Python implementation kept as the fallback (`implementation='auto'`, `'cpp'` or `'python'`); their values differ by rounding only (2e-13 W/m2). On the Sitter test catchment (25 m DEM, with cast shadows), 740 s became about 20 s (180 s with the Python implementation). The values differ from the previous ones by at most 2e-13 W/m2: a surface facing away from the sun now gets exactly 0 (the cosine of the 90° cap was 6e-17), and the annual radiation and the hydro units discretized by radiation are unchanged.
- Potential solar radiation needs about half the memory: the daily array (days x cells x 8 bytes) is no longer allocated twice with the compiled kernel, and the mean annual radiation is averaged day by day instead of through a full-size temporary copy. Values are unchanged. The daily file (`daily_potential_radiation.nc`) is written as float32 with zlib compression, one day at a time (no float32 copy of the whole array), about 4.7 times smaller (it reached several GB per catchment on a 20 m DEM).
- The compiled module is built with pybind11 3.1.0 (was 3.0.1).
- C++ core: `processes/Process.h` is now `ProcessBase.h` (the class is still `Process`). As the core source folders are include directories, it stood for the system `<process.h>` on Windows (case-insensitive file names), which broke `<thread>`.
- Faster forcing preparation, with identical values: the station data are spatialized for all hydro units at once (monthly gradients on 2000 units and 40 years: 50 s to 0.3 s), and the PET no longer spends most of its time in pyet's day-of-year computation, which formats every date as text (Hamon on the same units: 433 s to 15 s).
- Faster hydro unit connectivity, with identical results: the flow accumulation of all hydro units is computed in a single pass instead of one pysheds run per unit, the flows between units are summed without a loop over the cells, and normalized in a plain loop instead of a pandas row-wise `apply`. Its time no longer grows with the number of units (Verzasca, 1300 units: 93 s to 4 s). The hydro unit attributes (area, elevations, slope, aspect, latitude and longitude) are also computed from the cells of each unit instead of a mask of the whole grid, with identical values (Emme, 21,000 units: 330 s to 6 s). Splitting discontinuous units (`split_discontinuous`) works on the bounding box of each unit and relabels its patches in one pass, with identical unit maps (Emme, 18,000 units: 52 s to 0.5 s).

### Fixed

- A period bound that is not a date (`nan`, `NaT`, empty) is reported when the project is loaded or validated; it was read as NaT and only failed at the calibration.
- The non-parametric KGE (`kge_np`, also the objective used when none is given) ignored errors in the flow variability: SPOTPY's implementation averages the differences between the flow duration curves where Pool et al. (2018) sum them, so this term was always close to 1 and damped flows were not penalized. It is now computed by hydrobricks, as published, ignores missing values (which gave NaN) and no longer needs SPOTPY. The `kge_np` scores change, and so do the calibrations on it.
- Building the extension with pip could use another Python than the running one (the highest version installed): `setup.py` passed the interpreter under a name CMake ignores. `PYBIND11_PYTHON_ROOT` is no longer needed for this.
- Compiled module: `ModelHydro.add_action()` keeps the action alive (the model was left with a dangling pointer if the caller dropped it) and rejects `None`; `ModelHydro.add_time_series()`, which always raised an error, works; `LogNull` can be used in a `with` block and restores the previous log level instead of always the standard one.
- The check of the incidence-angle cosine in the potential radiation raised a `TypeError` (wrong keyword arguments) instead of its `ConfigurationError`.
- `HydroUnits.set_connectivity()` always skipped the second line of a file, taking it for the units row: a connectivity file without one lost its first hydro unit.
- Discretization with the `quantiles` method (elevation, slope or radiation): the cells at the maximum value, usually a single one, belonged to no hydro unit and their area was lost. They are now in the last band.
- Ensemble selection: `dedup_tol`, the warning on nearly identical sets and `ParameterEnsemble.spread()` measured log-scaled parameters in real units, so a parameter spanning several decades counted as identical over all but its top one. They now measure every parameter in the space it was sampled in.


## 0.9.7 - 2026-12-11

### Added

- `calibration.transform` accepts a list of discharge transforms; the objective is the mean over them, e.g. `[none, "power(0.2)"]` for high and low flows together (Garcia et al., 2017).
- `outflow:power_law`: non-linear reservoir outflow `k * S * (S / S_max)^(n - 1)`, with `n` in [1, 6].
- Socont options (all off by default): `slow_outflow` (`outflow:power_law` for the slow reservoir), `interflow` (threshold outflow of the slow reservoir) and `routing` (`routing:hbv`).
- Snow water retention and refreezing options (`snow_water_retention_process`, `snow_refreezing_process`, `rain_to_snowpack`) in Socont, GR4J and GR6J: every model now accepts the same snow options. Off by default.
- Glacier covers in GR4J and GR6J, following the GSM as in Socont (glacier runoff bypasses the GR stores). The `snow_ice_transformation` option is also available in HBV-96 and PREVAH-UniBE, so the glacier actions now work with every model.
- `actions.snow_to_ice` in project and study files: the yearly snow-to-ice transformation at the end of the accumulation season (`snow_to_ice: true` for the defaults).
- `compute_ice_thickness_change(extent='new'|'old')`: the glacier extent spanned by the delta-h curve, for a simulation starting from the new (default) or the old state.
- `transport:snow_wflow`: the gravitational snow transport of wflow_sbm, shared among the connected downslope hydro units.
- Parameter ensembles for parameter uncertainty: `ParameterEnsemble` (from a calibration, by best `keep` sets or behavioural `threshold`, or from a CSV), `run_ensemble()` and `EnsembleRun` (quantile bands, score spread, coverage of the observations, plots), with parallel `workers`. Project files get an `ensemble` section and `hydrobricks run --ensemble [--parameter-sets FILE] [--workers N] [--plot]`; studies get `Study.assess_ensemble()` and `hydrobricks study assess --ensemble`.
- Option `snow_redistribution_liquid_water`: the liquid water of the snowpack moves with the redistributed snow (on by default for `transport:snow_wflow` only). Lateral fluxes between hydro units now also carry water into the receiving snowpacks.

### Changed

- GR4J and GR6J use CemaNeige by default, as in airGR. This requires `temperature` forcing (and `temperature_min`/`temperature_max` below 1500 m) and the `Kf` and `Cn` parameters; `snow_melt_process=None` restores the snow-free model.
- `snow_melt_process=None` now builds no snow in every model (Socont, HBV and PREVAH-UniBE silently used `melt:degree_day`). A glacier cover without snow raises a `ConfigurationError`.
- HBV's `refreeze:degree_day` also accepts `melt:degree_day_seasonal`.
- An unknown `glacier_module` always raises an error; the module is only loaded when the model has a glacier cover.

### Fixed

- `routing:hbv` and `routing:delay` were wrong with several hydro units (peaks shifted and overshooting). Results with `maxbas > 1` on several units change.
- `melt:degree_day_aspect` rejected the `FLAT` and intercardinal (`aspect_classes=8`) aspect classes. Aspect class names are now matched case-insensitively.
- Glacier delta-h preprocessing dropped glacier cells when `min_unit_area` merged the top or bottom elevation band, so the delta-h action failed to initialize.
- The simulated glacier mass balance counted the snow turned into ice (by the `snow_ice_transformation` process or the `ActionGlacierSnowToIceTransformation` action) as a loss. The transferred amount is now added back.
- A calibrated forcing prior correction (a `param:` correction factor) compounded with the correction of the previous iterations instead of replacing it, and the variables derived from the corrected one (spatialization, PET) were not recomputed.
- `Model.add_action()` raises a `ModelError` when the action is rejected, instead of returning an ignored `False` (which left the glacier static).
- `compute_initial_ice_thickness(glacier_outline=...)` set the thickness to the band area in m²; it now uses the Bahr et al. (1997) volume–area scaling. It also failed with `pixel_based_approach=True`.
- `compute_ice_thickness_change(nodata=...)` ignored negative nodata values.
- Delta-h of a glacier within a single elevation band gave NaN.
- The glacier evolution actions rejected slightly rounded initial glacier fractions (tolerance now relative to the unit area).
- Project files offered the abstract model `hbv`, which failed to instantiate (use `hbv96`).
- `ActionGlacierSnowToIceTransformation.get_month()` and `get_day()` always failed.


## 0.9.6 - 2026-11-12

### Added

- `ParameterSet.link_parameter()` takes a `factor` (dependent = driver × factor); new `unlink_parameter()` and `get_link()`. A value given to a linked parameter is now overridden with a warning instead of silently.
- GR4J and GR6J option `lumped_runoff`: interception, production store and routing run once for the subbasin on the area-weighted water and PET of the hydro units, which keep only the snow. With CemaNeige on elevation bands, this is the GR-CemaNeige set-up of airGR (Valéry et al., 2014).
- Subbasin-level bricks and processes can read forcing (the area-weighted mean of their hydro units, `AggregatedForcing`) and be computed directly (`computed_directly`), after the hydro units.
- Project files: a `prevah` section applies PREVAH's cover class tables (canopy, albedo, monthly field capacity from `available_water_content` and `soil_depth`) to PREVAH-UniBE's covers; `cover_classes` maps covers not named after a class.
- Project files: a parameter can follow a hydro unit property, one value per unit: `{value: 200, property: mean_annual_snow}`.
- Studies: a job with `calibration.repetitions: 0` is not calibrated; it runs with its configured parameter values and is assessed like the others.
- `percolation:power_law`: percolation at `percolation_rate * (S / S_max)^exponent`, following the wetness of the draining store. Socont's `percolation_process` selects it for the second soil layer (`percol_max`, `percol_exp`); constant percolation stays the default.

### Changed

- PREVAH-UniBE: `k_gw3` is tied to `k_gw1 / 9` (PREVAH's CG3H = 9 × CG1H) and no longer calibrated; `unlink_parameter('k_gw3')` frees it. The constraint `k_gw3 < k_gw2` is removed.
- PREVAH-UniBE: storage coefficient ranges from the PEST calibrations of 89 Swiss catchments: `k0` [0.4, 3], `k1` [0.08, 0.5], `k_gw1` [0.01, 0.15], `k_gw2` [0.001, 0.03] /d (were [0.0001, 1] or [0.0001, 3]). About 90 % of random parameter sets now meet the ordering constraints (was 3 %).
- Socont: removed the constraint `k_slow_2 < k_slow_1`. The two layers are in series with different inputs, and the constraint rejected half of the random parameter sets.
- Socont: `beta` range widened to [100, 100000] (was [100, 30000]) and calibrated in log space, as large or flat hydro units need a higher `beta`.
- `melt:temperature_index`: `melt_factor` minimum raised to 0.5 mm/d/°C (was 0), so calibrations can no longer switch melt off and let snow pile up. `radiation_coefficient` maximum lowered to 0.05 (was 1), and Socont's `r_snow` range set to [0.001, 0.03], in line with Hock (1999) at the daily step.
- `transport:snow_slide`: default `snow_slide_min_snow_depth` raised to 200 mm of snow depth (was 50 mm), the 5 cm SWE of Bernhardt & Schulz (2010). Runs with the snow slide change. The slope law defaults are now credited to the SnowSlide module of the Canadian Hydrological Model (Marsh et al., 2020).

### Fixed

- The `'quantiles'` method of `create_elevation_bands()` and `discretize_by()` created one class fewer than `number` and failed with `number=1`. Hydro units built with it now get one class more.
- GR4J/GR6J with CemaNeige failed at setup: the snow/rain split read an `elevation` property that the hydro units never passed.
- A forcing a model needs but given no data (e.g. CemaNeige's daily min/max temperature below 1500 m) crashed the run; it is now reported.
- Regridding gridded forcing onto a single hydro unit (lumped catchment) failed with `len() of unsized object`.
- Concurrent writes of the same regridded forcing cache entry (studies sharing a cache) failed with `FileNotFoundError`, and the study reported only the error number, not the file.
- Loading a day-of-year forcing cache (e.g. potential radiation) after spatialized CSV forcing failed, as its time has no `.dt` accessor.


## 0.9.5 - 2026-11-05

### Added

- `PrevahUniBE.apply_cover_albedo()`: sets the soil store's monthly albedo from `land_covers.PREVAH_COVER_ALBEDO`, per cover or per hydro unit; the canopy albedo (`canopy_albedo_land[_<cover>]`) is set by `apply_cover_parameters()`. Previously, every PREVAH-UniBE run used the neutral 0.2.
- `potential_fraction` (`et_potential_fraction`) on `et:prevah`: share of the unit evaporating at the potential rate regardless of soil moisture (PREVAH's second `s_eta_soil` branch). Default 0.
- Socont options `soil_et_process` (`et:hbv`, `et:power_law`, `et:exponential` or `et:socont`) and `infiltration_process` (`infiltration:hbv`, exponent `beta_soil`, or `infiltration:socont`). The original `et:socont` stays near 0.7 of PET on lowland catchments, and calibrations compensate with storage sinks.
- Socont option `preset`: `'original'` pins the published model (Schaefli et al., 2005); `'hydrobricks'` (default) uses the current defaults. Explicit options override the preset, with a warning.
- `min_unit_area` in `discretize_by()`, `create_elevation_bands()` and the project file (`hydro_units.discretization.min_unit_area`): hydro units smaller than this area (m²) are merged into a neighbour, never across sub-catchments or subbasins. Applied before `split_discontinuous`.
- `daylight_offset` in `Forcing.compute_pet()`: hours added to the day length of the vapour-density Hamon (PREVAH and WaSiM use 0.277 h, worth 2-3 % of PET).

### Changed

- `discretize_by()` assigns cells to hydro units in a single pass instead of masking the DEM per criteria combination. Same units, much faster (e.g. 5,702 units: 36 min → 2 min).
- Regridding gridded forcing extracts all hydro units at once: its cost no longer grows with the number of units (14,800 units: from > 25 min to 2.6 s). Results and cache unchanged.
- Socont's slow reservoir now uses `et:hbv` by default (was `et:socont`), adding `lp` (range [0.1, 1], default 0.5) to its parameters. This changes Socont results; use `preset='original'` or `soil_et_process='et:socont'` for the published model.
- Default range of `snow_correction_factor` is now [0.5, 1.5] (was [0.8, 1.6]).
- Removed the constraint `rain_correction_factor <= snow_correction_factor`.
- Wider PREVAH ranges, covering PREVAH's own calibration bounds: `response_factor_threshold` (`k0`) up to 3 /d (was 1) and `percolation_rate` (`cperc`) up to 12 mm/d (was 10).
- Lower bound of a brick's storage `capacity` is now 0.1 mm (was 10 mm), allowing thin soils.
- `set_spatial()` and `set_spatial_monthly()` values are now range-checked at `setup()`/`run()`, with the error naming the hydro-unit property.
- Default calibration algorithm of project files and `Project.calibrate()` is now `dds` (was `sceua`). The calibration examples use DDS and are renamed `calibrate_dds_socont.py` and `calibrate_dds_socont_parallel.py`.

### Fixed

- Regridding gridded forcing kept a full-raster mask per hydro unit, running out of memory on fine discretizations. Results unchanged.
- `et:prevah` evaporated at the potential rate where `lp * fc` is zero; like PREVAH, it now evaporates nothing there (e.g. bare rock).
- `Forcing.compute_pet(method='Hamon_vapor_density')` used pyet's formula, which has `T + 273.3` instead of `T + 237.3` (up to 18 % low in summer). hydrobricks now computes it itself.
- Regridding gridded forcing used one thread per machine core instead of per core available to the process, running out of memory on clusters.
- Regridding gridded forcing ignored errors in its worker threads, silently caching zeros for the failed blocks. The first failure is now raised.
- SPOTPY's ABC and FSCABC minimised the objective, stopped on a rejected parameter set and ignored the seed. hydrobricks now runs its own loop for both (`peps` is ignored).
- Compatibility with NumPy ≥ 2.4 (deprecated `numpy.fix`, called by pandas' `to_julian_date()`) and pandas 3.1 (deprecated `inplace=True` and `dayofyear`).

## 0.9.4 - 2026-10-26

### Added

- Each model writes its own log file (`hydrobricks_<timestamp>.log` in its output folder), with `ModelHydro.open_log()` and `close_log()`. The messages logged while a model is set up, run or updated go to its own file, so several models in one process no longer write into or close each other's logs.
- `model_runs` in the result of `Project.calibrate()`, in the study job records and in `scores.csv`: the parameter sets actually simulated. The `repetitions` budget is counted differently by each SPOTPY algorithm (SCE-UA counts its trial points and its saved points; rejected sets use budget without running the model), so this is what compares their cost.

### Changed

- HBV-96: the field capacity `fc` is capped at 1000 mm by default (it had the generic 3000 mm of the storage capacity). Evapotranspiration is limited by `SM / (LP * FC)`, so an over-large FC switches it off, which calibrations exploit. Widen it with `parameter_ranges` if needed.
- HBV-96: the range of the upper-zone non-linearity `alpha` is now [0, 2] (was [0, 3]). Beyond 2, the upper zone is so stiff that a daily time step overshoots it.
- PET from Tmin and Tmax (e.g. Hargreaves): where the two cross after their spatialization (each with its own gradient), they are swapped instead of giving a NaN PET. A PET still containing NaN now raises an error naming the hydro units affected.
- A change rate that is not a number now raises an error, instead of silently disabling the storage constraints of its brick.
- `calibration.link`: the range of the driving parameter must lie within that of the linked one; an incompatible pair is refused when the project is loaded, instead of failing on the first out-of-range value during the calibration. Links are applied after the range overrides of the `parameters` section.
- NumPy is no longer capped (NumPy 2.4 supported).

### Fixed

- `exponential_euler`: the iteration on the end-of-step content always halved its step, which could keep it from settling on strongly non-linear stores. It is now damped only when it swings back, and runs until the end content settles.
- Capped stores with an overflow: the excess replaced the overflow's rate instead of being added to it. With the explicit solvers, the constraint passes then never settled ("The storage constraints did not stabilize" warnings) and the store could end a time step above its capacity. Results of all solvers can differ slightly.
- Rates within 1e-8 mm/d of zero, which are not transferred, still counted as inflow in the receiving store, which could then end slightly negative (errors of about -1e-8 mm, e.g. on the HBV routing store).
- A NaN PET (from crossed Tmin and Tmax) disabled the storage constraints of the bricks evaporating from it, letting other outflows empty them below zero (e.g. a constant percolation, down to -10 mm).
- Deleting a model closed the log file of the model set up after it, whose messages were then lost.
- The ROPE and DREAM calibration algorithms failed as soon as a parameter set was rejected by a constraint (ROPE on tied scores, DREAM on the missing simulation).
- Hydrological networks and connectivity with NumPy 2.4: pysheds still calls the removed `numpy.in1d`, now restored as an alias of `numpy.isin` when missing.
- `CustomModel` with `with_snow: false` generated the snow parameters, which the model then rejected.


## 0.9.3 - 2026-10-23

### Added

- Multi-subbasin routing (see `design/multi_sub_basin_routing.md`):
  - A river network of subbasins, set with `HydroUnits.set_subbasins()` or the `subbasins` section of a project file, and run upstream first.
  - Channel routing along the reaches (`channel_routing` option): `lag`, `muskingum` and `muskingum_cunge`, with an optional discharge-dependent celerity, and `route_local_runoff`.
  - Subbasin delineation (`Catchment.delineate_subbasins()`) from gauge locations or from polygons, with the reach lengths measured along a river network when one is given. The subbasins must come before the hydro units, which are then created within them.
  - Each subbasin builds its catchment-level components from the land covers it holds (no glacier reservoir in a glacier-free subbasin).
  - Gauges at subbasin outlets: `DischargeObservations(subbasin=...)`, several observations in calibrations and project files, and records in m³/s.
  - Discharge per subbasin and in m³/s (`get_subbasin_discharge`, `get_outlet_discharge(units=...)`), reach records, and network diagnostics (`get_network_graph()`, `print_network()`, `plot_network()`, `Results.get_reach_water_balance()`).
  - The results file gains a `subbasins` dimension (`format_version = 2`); files in the former layout are still read.
- Hydro unit properties from any raster (`Catchment.extract_unit_property_from_raster()`), with an optional class-to-value table for class-coded maps.
- Soil properties from soil maps (`Catchment.extract_soil_properties()`), feeding the PREVAH soil capacity and percolation factor. `hydrobricks.soils` provides the Swiss soil suitability tables and helpers for soil data elsewhere: class tables from an attribute table (e.g. HWSD), depth averaging of layered products (SoilGrids, HiHydroSoil, EU-SoilHydroGrids).
- Eight aspect classes in the discretization (`aspect_classes=8`), and a `flat_slope_threshold` (3° by default) below which cells go to a `FLAT` class.
- `area_of` brick key: a storage representing a land cover's area has its capacity and evapotranspiration scaled by that cover's area fraction.
- The area each recorded hydro-unit value is expressed over (land cover, hydro unit or subbasin), and conversions between them (`basis=...` in `get_recorded_hydro_unit_values` and `Results.get_hydro_units_values`).

### Changed

- The default solver is now `exponential_euler` instead of `crank_nicolson`: more accurate at about three quarters of the cost (see the solvers page of the documentation). Models relying on the default give slightly different results. PREVAH-UniBE and GR4J/GR6J keep their own defaults.
- `exponential_euler` is more accurate for non-linear stores and for stores filling from empty, and no process takes more than its own rate (a constant percolation could exceed it).
- HBV-96 per-class soils and PREVAH-UniBE with `share_soil=False`: `fc_<cover>` is now the capacity of the cover's own soil (mm over the cover area) rather than a share of the unit's soil.
- `sub_basin` spellings renamed `subbasin` in the user-facing API and the results file; the old spellings are still accepted on input for one release.
- PREVAH `et:prevah` with per-cover soils reads the snow-albedo reduction from the cover owning the soil, not the unit-wide mean.
- Extracting a hydro unit property again replaces it instead of adding a duplicate column.

### Fixed

- Flat cells were dropped from every hydro unit when discretizing by aspect, and biased the mean aspect of a unit.
- Per-cover soil stores of HBV-96 and PREVAH-UniBE each evaporated at the unit's full potential rate, instead of over their cover's share.
- Water passed from a land cover or snowpack to a storage was delayed by one time step, whatever the solver.
- `implicit_euler` (and partly `crank_nicolson`) could keep water in a store indefinitely when a process switches off as the store empties.
- Sub-daily runs were rejected when the last forcing date differed from the end of the period by a rounding error.


## 0.9.2 - 2026-10-20

### Breaking changes

- Python 3.11 or later is required.
- The HBV open-water land cover `lake` is renamed `water` (alias `k_water`).

### Added

- PREVAH-UniBE model (`PrevahUniBE`), with the PREVAH glacier module and land-use tables (`hydrobricks.land_covers.PREVAH_LAND_USE_*`). It reproduces the reference Fortran discharge on the Ticino (NSE ~0.985); see `examples/advanced/prevah_ticino*`.
- Sub-daily time steps (`Model.setup(time_step=..., time_step_unit=...)`). Parameters stay per day, so calibrated sets carry over. GR4J/GR6J remain daily-only.
- Monthly, spatial and spatial-monthly parameters (`set_monthly_values`, `set_spatial`, `set_spatial_monthly`).
- `wetland`, `urban` and `rock` land covers in all models, and the `interception_covers` option.
- New processes: `routing:delay`, `outflow:linear_threshold`, `outflow:split`, `melt:degree_day_seasonal`, `refreeze:degree_day_seasonal`, `interception:menzel`; and process gates reading the state of other bricks.
- Vapour-density Hamon PET (`method="Hamon_vapor_density"`).
- Forcing already resolved per unit (`Forcing.load_spatialized_data_from_csv()`).
- Project file: `calibration.options`, `calibration.database`, `spatialized` forcing, `radiation`, `hydro_units.connectivity`, `actions` and per-parameter ranges.
- Parallel study runs (`--workers N`, `Study.run_all(workers=N)`).

### Changed

- About nine times faster simulations; results unchanged to round-off.
- Link-time optimization on by default (`USE_LTO`), and an optional profile-guided build (`USE_PGO`).
- `Catchment.extract_dem` crops the DEM to the catchment, so country-wide DEMs can be used as is.
- Project-file forcing is trimmed to the modelling period, and longer gridded sources are trimmed rather than rejected.
- Project-file calibrations no longer keep every simulated series in memory.
- Lateral processes without `hydro_units.connectivity` are rejected.

### Fixed

- Trimming and sizing of `day_of_year` gridded sources.
- CRS detection of gridded forcing from a CF grid-mapping variable.
- Deprecation warnings from xarray and affine on gridded runs.


## 0.9.1 - 2026-09-03

### Breaking changes

- Project-file YAML keys renamed to match the underlying Python API parameter they map to: `forcing.gridded.<var>.elevation_gradient` → `apply_data_gradient`, `forcing.gridded.<var>.crs` → `data_crs`, `hydro_units.land_cover_areas` → `columns_areas`, `forcing.pet.latitude` → `lat`.

### Added

- Providing wheels for macOS (Apple Silicon, macOS 13.3 or later) on PyPI.
- Adding `GlacierMassBalanceObservations.from_glamos_by_type()` to load the annual, winter and summer mass balances of a GLAMOS file as separate calibration signals, with `name`, `balance_type` and `balance_types` properties to identify them.

### Changed

- Retrieving yaml-cpp through vcpkg instead of building the upstream master branch, so the version is pinned by the manifest.
- Updating the vcpkg dependency baseline.
- Setting the MSVC runtime library explicitly for every build target, so a dependency defaulting to the static runtime can no longer break the link (Windows).
- Ensuring the C++ core compiles with Apple's libc++, which does not provide the C++23 range adaptors used in the solver and logger.
- Reporting an explicit error when a study matrix `include` entry references a dimension value that has no matching variant patch.
- Reporting an explicit error when an auxiliary observation used for calibration contains no data, instead of silently applying the rejection penalty to every run.

### Fixed

- Fixing a double counting of the incoming water in the storage constraints, which let a store be drawn below zero (logged as `Water container <name> has negative content`) and silently created water when the content was clamped back to zero. Bricks computed directly (land covers, snowpacks) book their incoming amounts before the constraints are enforced, and the constraint enforcement was adding those same amounts a second time. Mostly visible on the snowpack liquid store of HBV and PREVAH-UniBE, where the rain is routed to the snowpack and the refreezing takes a content-independent amount: the overdraw appeared when the melting temperature sat inside the rain/snow transition band.
- Fixing the scaling of the simulated glacier mass balance. The ablation term was previously under-counted by one to two orders of magnitude.
- Fixing a crash (segmentation fault) when dumping the outputs of a simulation that records no per–hydro-unit value, for example a project file without a `recordings` section.
- Fixing the release of the raster file handle when upscaling the mean annual potential radiation, which prevented computing the radiation twice into the same output directory on Windows.
- Accepting a DataFrame of hydro units, in addition to a `HydroUnits` object, when extracting the snow cover.


## 0.9.0 - 2026-07-07

### Breaking changes

- The default land cover is now `open` instead of `ground`. `ground` (and `generic`/`generic_land_cover`) are kept as accepted aliases for backward compatibility, but default-run output labels change from `ground:*` to `open:*`.
- The discharge observations class `Observations` is renamed `DischargeObservations`, and the calibration argument `obs` (in `SpotpySetup`) is renamed `discharge`.
- The observation/reference classes moved to a new `hydrobricks.evaluation` subpackage (`DischargeObservations`, `AuxiliaryObservation`, `GlacierMassBalanceObservations`, `evaluate`). They remain importable from the top level (`hb.DischargeObservations`, …); `hydrobricks.observations` is gone.

### Added

- Adding a file-based (yaml) project definition.
- Adding the GR4J model structure and its processes along with the CemaNeige snow model.
- Adding the GR6J model structure and its processes.
- Adding the HBV-96 model structure and its processes.
- Adding custom model structures (based on yaml files).
- Enabling per-hydro-unit model structure variants.
- Automate hydro unit structure assignment from land covers.
- Adding model structure inspection and visualization (a textual `model.summary()` / `model.print_structure()`, and a Graphviz `model.plot_structure()`).
- Introducing parameter transforms for model calibration.
- Adding a Periods class to handle calibration and validation periods.
- Adding dynamic forcing override mechanism (ability to dynamically override forcing values within a simulation timestep).
- Adding a temperature threshold-based snow-rain splitter based on a single temperature threshold (`SplitterSnowRainThreshold`).
- Adding separate snow/rain correction factors.
- Adding rain routing to snowpack liquid water storage (parameter `rain_to_snowpack`).
- Adding open water evaporation process (`et:open_water`). This process evaporates at the full potential rate (PET).
- Adding forest canopy interception with dedicated storage and processes.
- Adding linear, power-law, and exponential actual evapotranspiration.
- Adding Frey & Holzmann (2015) lateral snow redistribution.
- Adding snow sublimation processes.
- Enable calibration with auxiliary observations (e.g., snow coverage or glacier mass balance).
- Enable parallel model calibration with SPOTPY.
- Adding land cover extraction from raster (ESA WorldCover, CORINE) and vector datasets to set hydro unit land-cover fractions.
- Adding catchment discretization by sub-catchments.
- Adding different example scripts.
- Initialize glacier cover from extracted ice thickness rasters.
- Restoring dynamic land cover and glacier state on model reset.
- Adding per-unit total SWE extraction in results.
- Adding in-memory accessors for recorded per–hydro-unit series (no file dump): `model.get_recorded_hydro_unit_values(label)`, `get_recorded_hydro_unit_fractions`, `get_recorded_labels`, `get_recorded_hydro_unit_ids`/`_areas` and `get_recorded_time`.

### Changed

- Generalizing outflow rest process for direct and solver bricks (`ProcessOutflowRest` now correctly determines the remaining water for both direct-computation and solver-driven bricks).
- Refactoring plotting as a class.
- Changing PET method to Oudin in examples.
- Making the parameter aliases case-insensitive.
- Refactoring land covers allowing pre-defined classes (e.g. forest, lake, glacier) and user-defined classes (e.g. urban, wetland).
- Introduce pluggable glacier modules.
- Standardize `open` as default generic land cover (instead of `ground`). `ground` (and `generic`/`generic_land_cover`) are kept as accepted aliases.
- Optimize process rate calculations with reusable buffers.
- Reducing logging verbosity for skipped runs during calibration when parameters are out of range or violate constraints.
- Refactor observation handling for multi-objective calibration.
- When a parameter set is rejected due to constraints, for example, a very bad value is given to the objective function rather than NaNs.

### Fixed

- Water balance is now conserved when a land cover area fraction changes (land-cover change and glacier-evolution actions). The water, snow and canopy content stored on the land that changes hands is transferred between the changed cover and the generic cover that absorbs the area difference, instead of leaving the depth (mm) unchanged over a different area, which silently created or destroyed water.
- Snap near-zero water container content to zero (addresses floating-point precision issues).
- Adding the missing glacier area in examples.


## 0.8.7 - 2026-05-10

### Breaking changes

- The functions model.is_ok() and parameters.is_ok() have been renamed to model.is_valid() and parameters.are_valid() or parameters.is_valid() respectively.

### Added

- Add custom exception classes (C++ and Python).
- Add additional IsValid() functions (C++).
- Add BrickCategory enum (C++).
- Add Has* methods to various classes for better state checking (C++).
- Add TryGet methods to HydroUnit (C++).

### Fixed

- Handle decreasing coordinate axes in TimeSeries2D spatial selection.

### Changed

- Various C++ and Python code refactoring.
- Rename count variables (e.g. GetChangesNb() becomes GetChangesCount() in C++ and get_hydro_unit_nb() becomes get_hydro_unit_count() in Python).
- Externalize results writing from the Logger to a dedicated Results class (C++).
- Provide more information when enums fail to parse (C++).
- Refactor C++ exceptions.
- Improve pointers ownership (C++).
- Refactor Parameters in the C++ core.
- Rename IsOk() to IsValid() in the C++ core.
- Update logging to use the logging module instead of print statements (Python).
- Refactor the Observations class (Python).
- Refactor the trainer class (Python).
- Remove wxWidgets dependency in favor of C++ standard library features.
- Simplify area computation in `compute_area` (Python).
- Improve raster file I/O resource management (Python).
- Centralize object creation with registry pattern (C++).
- Adopt C++23 standard library features (C++).
- Enhance error handling with std::expected (C++).
- Decouple model construction from ModelHydro class (C++).


## 0.8.6 - 2025-12-18

### Added

- Adding computation of ice thickness changes (observation-based delta-h).
- Adding a check that the action has been initialized.
- Checking that the model is initialized before adding actions.
- Adding helpers to the Results class.

### Changed

- Refactoring the parameters definition (no impact for the users).
- Moving examples to the root folder.
- Converting stringly-typed identifiers to enums (no impact for the users).


## 0.8.5 - 2025-08-28

### Added

- Prevents lateral snow slide from causing unrealistic snow accumulation in target areas by limiting redistribution when the target snowpack already exceeds a threshold.


## 0.8.4 - 2025-08-28

### Added

- Adding a snow to ice transformation process for glaciers following the SWAT model approach (Luo et al., 2013).
- Adding a snow to ice transformation action that transforms all snow to ice at a given date (e.g., end of the melt season).

### Fixed

- Fixing an issue when glacier volume is increasing further than the initial volume in the glacier evolution methods.

### Changed

- In the connectivity calculation, the 'force_connectivity' option was changed to False by default due to potential issues in some cases (e.g., exchange back and forth).


## 0.8.3 - 2025-08-14

### Fixed

- Fixing an issue with the gradient-based interpolation for temperature and precipitation when spatializing from gridded data.


## 0.8.2 - 2025-08-12

### Breaking changes

- The extraction of meteorological data from netCDF files (spatialize_from_gridded_data) has changed. The function now computes elevation gradients by default for temperature and precipitation. In order to access to the DEM, the class must be initialized with the catchment object (forcing = hb.Forcing(catchment)) instead of the hydro units object. This gradient-based interpolation can be disabled with apply_data_gradient=False.

### Added

- Adding a gradient-based interpolation for temperature and precipitation when spatializing from gridded data.
- Making the SnowSlide parameters accessible.
- Adding a parameter to the SnowSlide method to control the overall maximum snow depth.

### Fixed

- The actions were not correctly re-initialized when resetting the model. This is now fixed.
- Improving land cover fraction checks in actions.
- Fixing issue related to hydro unit ids when loading from csv file. The hydro units were not retrieved from the file, but assumed increasing, which is wrong when sorted by elevation.
- Fixing hydro unit ids in land cover extraction.
- Fixing index issues related to Pandas iterrows() usage.

### Changed

- Avoid snow redistribution to too small areas.
- Capping the snow redistribution rate to 1000 mm of SWE.


## 0.8.1 - 2025-08-06

### Fixed

- Adding trainer support for failing simulations.
- Fixing precision issue in land cover fraction check.
- Allow for floating-point imprecision in initial glacier extent.


## 0.8.0 - 2025-07-16

### Breaking changes

- The minimum Python version is now 3.10.
- Behaviours were renamed as Actions.
- Changing logging labels for content to type-specific labels ("content" becomes "water_content", "ice" becomes "ice_content", "snow" becomes "snow_content").

### Added

- Adding the delta-h glacier evolution method (Huss et al., 2010) following Seibert et al. (2018) implementation of a look-up table.
- Adding a simple glacier evolution method based on the glacier area and volume changes.
- Adding lateral connections to hydro units in the C++ core.
- Adding the SnowSlide method (Bernhardt & Schulz, 2010) for snow redistribution.
- Adding a snow to ice transformation process (constant rate).
- Adding an option to force the connectivity to neighbors when there is no downstream unit.
- Adding setting an initial state to bricks.
- Allow for sporadic and recursive actions (e.g. glacier area update).
- Adding an option to load the hydro units from the catchment object.

### Fixed

- Fixing an issue with the dlls when installing the module in editable mode.
- Completing documentation of the C++ code.
- Adding type hints to Python function arguments.
- Improving Python code readability.

### Changed

- Updating some example scripts.
- Refactoring the catchment class to extract specific functionalities (no impact for the users).
- Changing raster extraction for a more flexible approach.
- Removing lateral connectivity with weight under 1%.
- Rounding the lateral connectivity weight values.
- Sorting hydro units by elevation to ensure a consistent order for snow redistribution.
- Changing convention for member variables naming in C++.
- Namespacing the global variables.


## 0.7.6 - 2025-01-23

### Added

- A new function to compute the connectivity between hydrological units has been added.
- New reference metrics have been added (bootstrapping approach).

### Fixed

- Fixing issues related to updated dependencies (dask, pyarrow, pysheds).
- Fixing CI issues.


## 0.7.5 - 2024-10-31

### Breaking changes

- The 'isohypse' option has been renamed to 'equal_intervals' in the catchment discretization functions.

### Added

- Adding the option to discretize the catchment by slope intervals.

### Changed

- Using vcpkg for the C++ dependencies instead of conan. This allows building the package for Python >= 3.12.
- The basic requirements are automatically installed when installing the package from PyPI.


## 0.7.4 - 2024-08-13

### Fixed

- Fixing wheels upload to PyPI.


## 0.7.3 - 2024-08-12

### Fixed

- Fixing the package installation from PyPI.
- Fixing issue between pybind11 and numpy 2.


## 0.7.2 - 2024-04-29

### Fixed

- Fixing the computation of the potential radiation for the temperature index melt model.


## 0.7.1 - 2024-04-27

### Added

- Adding a function to compute the units connectivity.
- Adding the cast shadow computation for the potential radiation.


## 0.7.0 - 2024-02-18

### Added

- Adding a new functionality to create a BehaviourLandCoverChange object from shapefiles of glacier extents.
- Adding a function to compute potential clear-sky direct solar radiation as defined by Hock (1999).
- Adding a temperature index melt model based on Hock (1999).
- Adding the possibility to discretize the hydrological units based on the mean annual potential radiation used in Hock (1999).
- Adding an aspect-related degree day factor.
- Adding a reference prediction based on a bootstrapping approach of the observed discharge.
- Adding the option to define a parameter shared by different processes (e.g., snow and ice melt).
- Allow calibrating a single parameter set for multiple catchments.
- Adding a Results class to simplify outputs analysis.
- Adding maps plotting and spatio-temporal animations of the model outputs.
- Handling yearly recurrent forcing with a 'day_of_year' approach.
- Moving the model structure definition from C++ to Python.

### Changed

- Transitioning to a dictionary-based structure definition.
- Moving the parameters generation out of the Socont class.
- Moving the process parameters and forcing definitions to respective classes.
- Changing workflow in load_from_csv.
- Restructuring examples.
- An error is raised if some parameter values are missing.
- The parameter estimation and evaluation functions are restructured to a new trainer.py file.
- Adding the date/time to the log file name.

### Fixed

- Socont quick discharge has been fixed... For real, this time.
- Fixing the SpotpySetup initialization.
- Fixing issue with hydro unit initialization in catchment discretization.
- Fixing a bug that occurred when the study area outline comprised multiple polygons.
- Adapting the FixLandCoverFractionsTotal() function to also work with cases where the hydro unit is fully glaciated at the beginning of the Behaviour time series.


## 0.6.2 - 2023-09-15

### Breaking changes

- The csv files defining the hydro units (e.g., elevation bands) properties have now to include the units of the values (e.g., m for elevation) below the column title.

### Added

- Adding the computation of the slope and aspect from the DEM.
- Transferring slope and aspect values to the hydrological model (e.g., for Socont quick discharge using the unit slope).
- Any hydro unit property can now be extracted from data and provided to the hydrological model (flexible generic approach).
- Adding the computation of the mean latitude and longitude for each hydro unit and allow using it for the PET computation.
- Adding an extraction of the forcing using a faster weighted approach.
- Addition of an example script for the catchment data preparation.
- Allow loading unit ids from raster.
- Adding a hydro unit discretization by elevation and aspect (separately or combined; with an example script).

### Changed

- Refactoring catchment attributes parsing.
- The csv files defining the hydro units (e.g., elevation bands) properties have now to include the units of the values (e.g., m for elevation) below the column title.

### Fixed

- Socont quick discharge has been fixed.


## 0.6.1 - 2023-08-23

### Fixed

- Fixing an issue with the data container shape when using the spatialization from gridded data.


## 0.6.0 - 2023-08-22

### Breaking changes

- Many changes in the Forcing class:
  - load_from_csv() was renamed to load_station_data_from_csv().
  - define_spatialization() was renamed to spatialize_from_station_data() and is only meant for spatialization from station data.
  - correct_station_data() was added and is to be used for applying a correction factor, for example.
  - spatialize_from_gridded_data() was added to load data from gridded netCDF files.
  - compute_pet() was added and uses the pyet package.
  - The operations are not performed immediately, but only applied when apply_operations() is called, which is done automatically before the model run or before saving the forcing data to a netcdf file.
- The Catchment class is now part of the main module.

### Added

- Adding the spatialization from gridded data with spatialize_from_gridded_data().
- Adding PET computation using the pyet library. New function: compute_pet().
- The forcing data can now be loaded from the dumped netCDF file with load_from().

### Changed

- Refactoring of the Forcing and TimeSeries classes to separate 1D and 2D data.
- Enums are used to specify the Forcing variables.
- The Catchment class is now part of the main module.
- The Catchment class can generate a geotiff of the hydro unit ids with save_unit_ids_raster()

### Fixed

- Fixing an issue with the elevation range condition in the elevation bands creation.


## 0.5.0 - 2023-07-06

### Breaking changes

- Removing hyphens for underscores. Any component (including land cover elements) have to use underscores and not hyphens (e.g., glacier_ice instead of glacier-ice, slow_reservoir instead of slow-reservoir)

### Added

- Adding aliases for all parameters.
- Adding examples.
- Adding Socont constraints.

### Changed

- Changing Socont default values.
- Upgrading conan builds.
- Upgrading C++ minimal version.
- Upgrading to Pandas 2.0.

### Fixed

- Code improvements.
- There were issues to build the wheel locally (in editable mode).


## 0.4.11 - 2023-02-17

### Added
- Resetting the behaviour counters when resetting the model.
- Adding land cover fractions to the logger output.

### Fixed
- Fixing issue of behaviour dates not being correctly sorted.
- Fixing issue with dates in land cover behaviours.


## 0.4.10 - 2023-02-17

### Fixed

- Fixing ground area compensation in land cover changes.
- Fixing flux weighting when applying land cover changes.


## 0.4.9 - 2023-02-15

### Added

- Addition of functionalities for behaviours.
- Remove empty changes in land cover changes behaviour.

### Fixed

- Fixing issue with behaviours not triggering.


## 0.4.8 - 2023-01-18

### Fixed

- Fixing precision issue with infinitesimal snow blocking ice melt.
- Fixing issue with precipitation gradient approach with threshold.


## 0.4.7 - 2023-01-18

### Added

- Addition of forcing dumping from SPOTPY.


## 0.4.6 - 2023-01-17

### Added

- Addition of some parameter constraints to Socont.
- Addition of a function to remove a constraint.
- Addition of the constraints listing.

### Fixed

- Fixing dump path creation in SPOTPY.


## 0.4.5 - 2023-01-16

### Changed

- Check parameter constraints in SPOTPY and handle non-conforming cases.


## 0.4.4 - 2023-01-13

### Changed

- Improvement of the parameter constraints handling in SPOTPY.


## 0.4.3 - 2023-01-10

### Changed

- Allow using HydroErr metrics in SPOTPY.


## 0.4.2 - 2023-01-09

### Changed

- Adding an option to dump outputs from SPOTPY.
- Homogenisation of parameter naming in the spatialization of forcings.


## 0.4.1 - 2022-12-23

### Fixed

- Fixing the warmup split when using SPOTPY.


## 0.4.0 - 2022-12-23

### Added

- Addition of a land cover evolution in time.


## 0.3.1 - 2022-12-16

### Added

- Addition of the check of the parameters constraints with SPOTPY.
- Users can now define the prior distribution for SPOTPY to use.

### Changed

- Removing the old Monte Carlo implementation.


## 0.3.0 - 2022-12-07

### Added

- Integration with SPOTPY.

### Changed

- The selection of the parameters to calibrate is now handled by the ParameterSet class.


## 0.2.0 - 2022-12-01

### Added

- Addition of a catchment preprocessing module to build the elevation bands.

### Changed

- Some Python packages are made optional (e.g., netCDF4) and hydrobricks can be used without these.
- The water balance of the Socont model is fully tested.

### Fixed

- Fixed issues with the water balance computation.


## 0.1.4 - 2022-11-28

### Added

- Addition of functions to extract the water balance components.
- Addition of static content change rate (vs dynamic; e.g. for instantaneous fluxes).

### Changed

- The parameter names are now using snake_case.
- The fraction assignment has been moved to the model initialization (so it's not forgotten).

### Fixed

- Fixed issues with fluxes and the water balance.


## 0.1.3 - 2022-11-18

### Added

- Added checks to ensure that each container receiving water has a process attached.
- Creation of specific water containers for snow and ice.

### Changed

- New approach to surface bricks which are now separated into land use and surface components (e.g., snowpack).

### Fixed

- Fixed issue related to processes resolved out of the solver.


## 0.1.2 - 2022-11-12

### Added

- Adding state variables initialization.

### Fixed

- Reinitialize the state of the storages after a model run.


## 0.1.1 - 2022-11-07

### Fixed

- Fixed issue in the function to change the range of the parameter values.


## 0.1.0 - 2022-10-31
First preliminary release.
