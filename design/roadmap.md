# Roadmap

Where hydrobricks stands against comparable frameworks, what is missing, ranked, and
the order in which it is worth closing.

Origin: a gap review of 2026-09-18 at v0.9.1, just after the PREVAH-UniBE merge, kept
as a Claude Doc ("Hydrobricks gap review and roadmap") and updated there until
2026-09-23. This file is that review moved into the repository and refreshed on
2026-12-10 at v0.9.6, with every claim about hydrobricks re-checked against the `dev`
branch. The peer-framework column was not re-checked: it is from the public
documentation of each framework as read on 2026-09-18, and is approximate.

Companion documents: `multi_sub_basin_routing.md` (the river network, implemented) and
`solver_analysis.md` (the solver contract, open item 4).

---

## 1. Where hydrobricks stands

Complete for headwater catchments and unusually strong on snow and glaciers.
Inventory of `dev` on 2026-12-10 (v0.9.6):

| Area | Count / content |
| --- | --- |
| Process types | 54 (melt, ET, infiltration, percolation, outflow, in-catchment routing, sublimation, refreeze, snow transport, snow-to-ice, capillary rise) |
| Brick kinds | 5: storage, generic land cover, glacier, snowpack, interception storage (synonyms accepted) |
| Splitters | 5: rain, multi-flux, and three snow/rain partitions (threshold, linear, CemaNeige) |
| Solvers | 7: explicit Euler, Heun, RK4, Crank-Nicolson, implicit Euler, exponential Euler, analytic linear |
| Model structures | 6: Socont, GR4J, GR6J, HBV, HBV-96, PREVAH-UniBE, plus custom YAML structures |
| River network | subbasin tree, channel routing (`none`, `lag`, `muskingum`, `muskingum_cunge`), gauges per subbasin, DEM and shapefile delineation |
| Dynamic actions | glacier delta-h, glacier area scaling, snow-to-ice transformation, land cover change |
| Observation types | discharge (per gauge), MODIS snow cover, glacier mass balance |
| Time steps | day, hour, minute (no variable step) |
| Tests | 874 Python, 484 C++ |
| Wheels | Linux x86_64, Windows x86_64, macOS Apple Silicon |

Strengths most peer frameworks lack: glacier evolution driven by modelled mass loss
(delta-h and area scaling) with snow-to-ice conversion and flux-based mass-balance
calibration; snow redistribution across hydro units (SnowSlide, Frey and Holzmann) from
a DEM-derived connectivity table; per-hydro-unit structure variants, so a unit without a
glacier carries no zero-area brick; multi-signal calibration through SPOTPY with periods
and an in-core spin-up; YAML project and study files with a CLI (`init`, `validate`,
`run`, `study`) covering the canonical workflows without Python; and a full
preprocessing chain (DEM extraction, discretization by elevation, aspect, slope and
radiation, potential radiation with cast shadows, connectivity, glacier lookup tables,
and gridded forcing extraction with hash-keyed caching). The land-cover refactor planned
in June 2026 is complete: generic covers, per-unit structures, forest canopy
interception and the pluggable module framework (glacier modules) are all merged.

## 2. Closed since the review

- **River network and channel routing**, the top-ranked gap, delivered in five PRs plus
  follow-ups: a tree of subbasins, reaches with four routing schemes, Muskingum-Cunge
  with parameters from the channel geometry rather than calibration, interior gauges in
  m³/s, per-subbasin structure variants, delineation from gauge points, reach lengths
  from a river shapefile, and network diagnostics. Single-subbasin runs stayed
  bit-identical: the Sitter at St. Gallen split in two reproduces the lumped run to
  1e-10, the delineated Appenzell gauge covers over 95 % of its official outline, and
  the Muskingum-Cunge celerity follows the Manning exponent of 0.4 while ignoring the
  calibrated celerity. See `multi_sub_basin_routing.md` for the scheme table and the
  per-PR acceptance criteria.
- **Generic storage and routing primitives**, most of old item 7: a non-linear reservoir
  outflow (`outflow:power_law`), a triangular unit hydrograph (`routing:hbv`), a
  translation delay (`routing:delay`), and Muskingum for channels. HBV-96 and GR6J
  joined the model list.

Also delivered in the same window, outside the review's scope: `hb.Periods` with
in-core spin-up, the YAML project loader, the study matrix, discharge transforms with a
unified calibration objective sign, the caching module, parallel SPOTPY calibration,
and the `land_covers` module.

## 3. What is missing, ranked

The first two are structural and block whole classes of use; the rest are breadth.

| # | Gap | Status on 2026-12-10 |
| --- | --- | --- |
| 1 | **State persistence and restart.** No hot start, no operational forecasting, no ensembles from a common state, no data assimilation. Raven and wflow ship state files. | Open. `SaveAsInitialState()` keeps state in memory only; nothing writes or reads it. The reach state (schedule, storage) is now part of what must persist. |
| 2 | **Managed water and lakes.** No regulated reservoirs (level-storage-release rules, operating curves), no abstractions, diversions, irrigation or return flows. Alpine hydropower hits this quickly. | Open. There is no lake cover either: `lake` is explicitly reserved in `land_covers.py` for a future cover with level-storage-release rules, and open water exists only as an ET process. The reaches are the natural place to attach regulated structures. |
| 3 | **Lateral exchange other than snow** (issue #226). No subsurface or groundwater exchange between hydro units, no deep percolation to a shared aquifer, no hook for an external groundwater model. CMF and wflow have this. | Open. Both `ProcessLateral` subclasses move snow (`lateral:snow`). |
| 4 | **Solver rigor.** The rule that fluxes must flow toward later-declared bricks is a symptom of the single-pass constraint projection and a trap for custom YAML structures. A fixpoint sweep would remove it; adaptive sub-stepping is absent. | Open, analysed in `solver_analysis.md`. |
| 5 | **Evaluation and diagnostics** (issue #413, high priority). Missing: SWE stations, remote-sensing ET, soil moisture, groundwater levels; hydrological signatures (flow-duration slopes, baseflow index, recession constants); benchmark baselines (issue #437, hydrobm); a sensitivity-analysis workflow (Sobol, Morris, FAST), which SPOTPY could provide. | Open. `evaluation/` covers discharge, snow cover and glacier mass balance; metrics are HydroErr point metrics plus non-parametric KGE, now with transforms and benchmark-relative skill. |
| 6 | **Forcing spatialization.** No multi-station interpolation (IDW, Thiessen, elevation-detrended regression, kriging). PET only in Python via pyet, so PET parameters cannot be calibrated in-engine and hourly PET stays external. | Partly open. Station forcing uses one reference elevation with gradients; gridded input is regridded from NetCDF. |
| 7 | **Process and structure breadth.** Against MARRMoT (47 structures) and Raven: no TOPMODEL topographic index, no emulations such as HYMOD, SAC-SMA, VIC (issue #469), GR2M/GR5J, IHACRES. Physics: no energy-balance snow, no fractional snow cover (issue #379), no snow albedo aging, no frozen soil, no debris-cover melt module. Kinematic and diffusive wave routing remain open. | Partly closed: the generic non-linear reservoir and unit hydrograph now exist (§2). |
| 8 | **Regionalization and ungauged basins.** No parameter transfer functions (as in mHM), no regionalization from catchment attributes, no multi-basin joint calibration beyond the two-catchment example. Relevant if HydroMIP grows. | Open. No code. |
| 9 | **Scalability and interoperability.** Output written whole at the end (issue #422). No BMI or other standard coupling interface, no `py.typed` marker. | Open. The core is single-threaded (no OpenMP in the CMake files); parallelism exists only at the calibration level through processes. Subbasins on independent branches are the natural unit for in-core parallelism. |
| 10 | **Quality infrastructure.** No cross-implementation benchmark suite (GR4J against airGR, HBV against HBV-light) beyond the PREVAH Fortran comparison. | Open. `python-tests-linux.yml` is the only Python test job; core tests run on Linux and macOS; Windows and macOS Python are exercised only through wheel builds. The docs also lag on caching and the CLI wizard. |

Small cleanup for whichever item touches it: `core/src/spatial/Connector.{h,cpp}` is
never constructed outside `SubbasinTest.cpp`. `RiverNetwork` and `Reach` superseded it.

## 4. Framework comparison

Hydrobricks leads on glacier and snow dynamics and on configuration ergonomics, and
trails on operations and coupling. Peer columns as of September 2026, approximate.

| Capability | hydrobricks | Raven | MARRMoT / SuperflexPy | wflow / mHM | CMF |
| --- | --- | --- | --- | --- | --- |
| Modular process graph | yes | yes | yes | partial | yes |
| Multi-subbasin river network | yes | yes | no | yes | yes |
| Channel routing | yes: lag, Muskingum, Muskingum-Cunge | yes | no | yes | yes |
| Gauges at interior subbasins | yes | yes | no | yes | yes |
| Regulated reservoirs, diversions | no | yes | no | yes | partial |
| Lateral subsurface exchange | no | partial | no | yes | yes |
| Glacier evolution (delta-h, area scaling) | yes | partial | no | no | no |
| Snow redistribution between units | yes | no | no | partial | no |
| Energy-balance snow | no | yes | no | yes | yes |
| State save / restart | no | yes | no | yes | yes |
| Data assimilation / ensembles | no | yes | no | partial | no |
| Multi-signal calibration built in | yes | partial | no | partial | no |
| Parameter regionalization | no | no | no | yes (mHM) | no |
| Number of ready structures | 6 | 10+ | 47 (MARRMoT) | 3 | n/a |
| YAML project files and CLI | yes | yes | no | yes | no |
| BMI or coupling interface | no | yes | no | yes | yes |
| In-core parallelism | no | yes | no | yes | partial |
| Sub-daily time step | yes | yes | yes | yes | yes |

## 5. Tiers

Ordered so each unlocks the next. Tier 1 is the recommended scope for the next release
cycle.

**Tier 1, foundations.** State I/O: dump and load all container, process and reach
states to NetCDF, plus an initial-state argument on `Model.run`, then hot-start
examples (gap 1). Solver: fixpoint constraint sweep, deletion of the flux-ordering
rule, and meanwhile a structure validator that warns on backward fluxes (gap 4).
Observation types, signatures and a documented sensitivity workflow (gap 5).

**Tier 2, breadth.** Regulated reservoir with release rules, abstractions and
diversions (gap 2). Lateral subsurface exchange and a groundwater coupling hook
(gap 3). TOPMODEL index, then HYMOD, SAC-SMA and VIC as emulated structures (gap 7).
Multi-station spatialization and in-core PET, at least Hamon, Oudin and Hargreaves
(gap 6). The remaining channel-routing processes (§6).

**Tier 3, operational and interoperability.** Ensemble runs and a first
data-assimilation scheme (EnKF over states) on top of state I/O. OpenMP over sibling
subbasins and chunked NetCDF writing (gap 9). BMI adapter, `py.typed`, Windows and
macOS Python CI, cross-model benchmark tests (gaps 9, 10).

**Tier 4, physics upgrades.** Fractional snow cover, continuous snow redistribution,
an energy-balance snow option, a debris-cover glacier module, parameter regionalization
(gap 8).

State I/O in Tier 1 is what makes ensembles and data assimilation in Tier 3 possible;
the network, now done, is what gives reservoirs in Tier 2 a place to sit.

Tier 1 originally also held the river network and multi-station forcing. The network is
done; forcing interpolation moved to Tier 2 because the gridded path covers most real
use.

## 6. Channel-routing follow-ups

Deferred from the routing PRs, in rough order of value:

| Item | Size | Note |
| --- | --- | --- |
| Transmission losses along a reach | Medium | Channel infiltration and evaporation; matters for semi-arid basins. |
| Kinematic and diffusive wave schemes | Medium | Fills the gap between Muskingum-Cunge and a full dynamic wave. |
| Reservoirs on reaches | Large | Shares the design with gap 2. |
| Diversions and bifurcations | Large | Breaks the tree assumption: the network becomes a DAG, which touches the topological order and the drained areas. |
| Parallel evaluation of independent branches | Medium | Tier 3; see gap 9. |

Two open questions on Muskingum-Cunge, raised by the analytical validation in
`core/tests/src/ReachValidationTest.cpp`. The measurements behind them are tabulated in
`multi_sub_basin_routing.md` §7:

- **Whether to keep the sub-reach division as it stands.** The Ponce and Theurer
  criterion splits a reach into sub-reaches routed in series. Measured against the exact
  diffusion-wave impulse response, a single element already reproduced the variance to
  within 1-12 % across two geometries and two decades of time step, while the divided
  reach was up to 9 times too diffusive at coarse steps and under-diffusive at fine ones
  (Cunge's X goes negative and is clamped at 0). Flooring the division at
  `Δx ≥ q/(S₀·c)`, so X never needs clamping, is the candidate fix; it needs
  re-measuring in both regimes before being kept or reverted.
- **A possible bug.** With a 30 % pulse, a 1800 s step and 30 sub-reaches, the centroid
  lag came out at half the expected `L/c` and the variance ratio at 52. The suspicion is
  the sub-step count changing mid-wave and dropping the routing memory. Not
  investigated.

## 7. Out of scope, and the issue map

Water quality, sediments and nutrients (HYPE and SWAT territory) and a desktop GUI
(issue #193) are better declared out of scope in the documentation than left open.

Issues as mapped on 2026-09-18; their current state was not re-checked.

| Issue | Title | Tier |
| --- | --- | --- |
| [#469](https://github.com/hydrobricks/hydrobricks/issues/469) | Assess the addition of the VIC structure | 2 |
| [#437](https://github.com/hydrobricks/hydrobricks/issues/437) | Integrate hydrobm benchmarks | 2 |
| [#422](https://github.com/hydrobricks/hydrobricks/issues/422) | Improve scalability by writing chunks to NetCDF | 3 |
| [#413](https://github.com/hydrobricks/hydrobricks/issues/413) | Better illustrate calibration/evaluation splits (high priority) | 2, docs |
| [#379](https://github.com/hydrobricks/hydrobricks/issues/379) | Add a fractional snow cover approach | 4 |
| [#372](https://github.com/hydrobricks/hydrobricks/issues/372), [#371](https://github.com/hydrobricks/hydrobricks/issues/371) | Connectivity: per-HRU vs full-domain flow accumulation; flow-direction algorithm | 1 (network preprocessing) |
| [#369](https://github.com/hydrobricks/hydrobricks/issues/369) | Add continuous snow redistribution | 4 |
| [#226](https://github.com/hydrobricks/hydrobricks/issues/226) | Integrate with conceptual groundwater models | 2 |
| [#193](https://github.com/hydrobricks/hydrobricks/issues/193) | Create GUI | out of scope |

## 8. Maintaining this document

Re-check items against the tree before acting on the ranking: the 2026-09 review went
stale in three months, mostly at the top. Each row names where to look, so a refresh is
a grep, not a survey.
