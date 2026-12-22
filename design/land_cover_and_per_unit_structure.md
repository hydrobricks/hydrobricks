# Land covers, per-hydro-unit structure, and HBV cover types

Design of the flexible land covers, of the structure variants that let hydro units of
one model carry different bricks, and of the cover types of HBV (open, forest, water,
glacier).

Status: planned 2026-06-15, implemented June 2026 (phases A, B and C). Revised
2026-12-22 to describe the code as it stands; what changed after the first
implementation is listed in §5.

Companion documents: `solver_analysis.md` (the solver contract),
`multi_sub_basin_routing.md` (subbasins and river network) and `roadmap.md`.

## 1. Context and goals

HBV (and hydrology in general) distinguishes cover types that share a catchment's
subsurface response but behave differently at the surface (interception, open-water
evaporation, snow handling). Before this work, `Vegetation` and `Urban` were near-empty
`LandCover` subclasses without behaviour, and the model structure was defined once and
built in every hydro unit, so a unit without glacier still carried glacier bricks.

Goals:

1. **Special behaviour is a C++ class only when warranted** (`Glacier`). Everything else
   is a generic cover whose behaviour comes from the processes attached to it, with
   parameters that can be general to all covers or specific to one.
2. **Per-hydro-unit structure**: a unit can use a different structure variant without
   duplicating all bricks across all units.
3. **HBV cover types**: open areas, forest (interception), open water (direct
   precipitation, evaporation at PET, no snowpack) and glaciers (Socont-style), with
   per-cover soil and snow routines feeding a shared response.

Two kinds of covers follow from this:

- **Fractional covers** (open, forest, glacier, ...): several can coexist in one unit,
  and their extent can evolve in time (land cover change and glacier evolution actions).
- **Exclusive covers** (`water`): one per unit, with a different subsurface, hence a
  structure variant of their own.

## 2. Phase A — Land-cover taxonomy and parameters

- `GenericLandCover` is the flexible default and `Glacier` the only other land-cover
  class. `Vegetation` and `Urban` were removed rather than kept as aliases.
- The cover types live in `python/src/hydrobricks/land_covers.py`:
  - `open` is the canonical generic cover; `ground`, `generic` and `generic_land_cover`
    are interchangeable aliases;
  - `wetland`, `urban` and `rock` are generic soil covers that keep a distinct identity
    for labelling, extraction and parameters;
  - `forest` is a generic cover with an optional canopy;
  - `water` is the exclusive open-water cover. The name `lake` is **reserved** for a
    future lake or reservoir with its own level-storage-release rules, and is rejected.
- Parameters are set per cover through the brick name, or for all covers at once with the
  meta-type `type:land_cover` (`SettingsModel::SetParameterValue`), which matches generic
  covers and glaciers alike.

## 3. Phase B — Structure variants per hydro unit

`SettingsModel` holds several structures (`AddStructure`, `SelectStructure`), and each
`HydroUnit` and each `Subbasin` has a structure id.

- **Automatic assignment** (`ModelBuilder::MatchStructure`). A unit gets the variant whose
  covers match the covers it carries (non-zero fraction). Without an exact match it gets
  the smallest variant containing all of them, so that no cover is lost, at the cost of a
  few zero-area bricks; failing that, the largest variant.
- **Subbasins** build their catchment-level bricks from the variant matching the covers
  present in any of their units.
- **Declaration in Python.** `Model._define_structure_variants()` returns a list of
  `(names, types, structure)` tuples, the first being the primary one. An optional fourth
  element overrides the model options for that variant only, which is how the water
  variant switches the snow off.
- **Heterogeneous outputs.** Decision: a component missing from a unit is **omitted, not
  zero-filled**. The logger keeps a rectangular (time × unit) array per component, in
  which such a unit holds NaN. The aggregations must therefore treat NaN as absent, for
  the values **and** for the cover fractions (`NaN × 0` is NaN): `NanToZero` in
  `Logger.cpp`, `_area_weighted_nanmean` in `results.py`.
- **Invariant**: a model with a single variant skips the assignment, and all its units
  use structure 1.

The solver ordering rules apply within each variant: fluxes must flow towards bricks
declared later, same-brick fluxes must be instantaneous, and snowpacks come before the
land covers.

Tests: `core/tests/src/ModelMultiStructureTest.cpp`, and
`SubbasinsBuildTheVariantMatchingTheirLandCovers` in `ModelNetworkTest.cpp`.

## 4. Phase C — HBV cover types

### 4.1 Per-cover soil moisture

Each soil-bearing cover splits its water between its own soil store
(`infiltration:hbv` → `<cover>_soil_moisture`) and the shared upper zone (recharge,
`outflow:rest`). The `share_soil` option (default `False`) collapses the stores into a
single `soil_moisture`.

- With one soil cover, or a shared soil, the store keeps the name `soil_moisture` and the
  bare aliases `fc`, `lp`, `beta`. With several stores the aliases take the cover name
  (`fc_forest`), through the `alias_suffix` brick marker honoured in `parameters.py`.
- A per-cover store represents the area of its cover (`area_of` in the structure,
  `SettingsModel::SetCurrentBrickAreaOf`): `fc_<cover>` is in mm over the cover, and the
  capacity and evapotranspiration are scaled by the live area fraction, so they follow
  land cover changes.

### 4.2 Area-weighted capillary flux

`capillary:hbv` returns water from the shared upper zone to every soil store:

    CF_i = cflux × w_i × (1 − SM_i / FC_i)

where `w_i` is the sum of the live area fractions of the covers feeding soil `i`.

- The upper zone spans the whole unit, so **the weight is carried in the rate** and the
  fluxes stay unweighted. The source loses the sum of the rates and each target gains its
  own, which keeps the balance exact.
- `ModelBuilder::FindLandCoversFeeding` finds the covers feeding each target, and the
  process holds pointers to their fractions, so land cover changes are followed.
- With a single soil-bearing cover covering the unit, `w = 1` and the original
  single-target flux is recovered. A target fed by no cover also gets `w = 1`; with
  several targets that would over-count, so `IsValid()` rejects it.
- In Python, several targets are declared with a `targets` list on the process.

### 4.3 Forest canopy interception

Optional (`forest_interception`, default `False`); without it, `forest` behaves like a
generic soil cover. The canopy sits on the rain path only, and snow bypasses it:

    rain_splitter → <cover>_canopy → throughfall → <cover>_snowpack (or the cover)

- **Evaporation is independent of the soil evapotranspiration**: `et:open_water` at the
  potential rate, limited by the available content.
- The canopy is a **surface component** (brick type `interception_storage`), so that it is
  computed in the direct pass and covers the area of its cover. It is generated **before**
  the snowpacks, because it feeds them.
- The capacity (`ic`, or `ic_<cover>` with several canopies) is enforced by the
  throughfall process, not by the container, which has no maximum capacity. The default
  `outflow:threshold` fills then spills; `interception:menzel` provides the PREVAH
  asymptotic filling. The throughfall is computed before the evaporation.
- Storage and ET are weighted by the cover fraction in the logger, matched **by name**
  (`Logger::GetFractionIndexForComponent`: `<cover>:`, `<cover>_snowpack:`,
  `<cover>_canopy:`). A new kind of per-cover surface component has to be added there, or
  its balance will not close when the cover does not fill the unit.

The capacity was first left out of the container because the constraints counted the
inputs twice in the direct pass. That problem has since been fixed (§5), but the
self-limiting processes were kept.

### 4.4 Open water

`water` needs no dedicated C++ brick. A land cover is not integrated by the solver, so
the cover is a pass-through (`outflow:direct`, instantaneous) into a solved
`<cover>_storage`, which evaporates at PET (`et:open_water`) and drains to the outlet
(`outflow:linear`, alias `k_water`). The cover fills its unit, so the full-unit storage
represents it exactly.

Its variant has no snow: all precipitation enters the water directly, with no soil or
response underneath. HBV requires at least one soil-bearing cover besides `water` and
`glacier`.

### 4.5 Glaciers and the module framework

The glacier handling is shared between the models through **pluggable modules**
(`python/src/hydrobricks/modules/`):

- `base.py`: `Module` owns the registry of each category, the `@register("name")`
  decorator, and `get_module()`, which accepts a name or an instance.
- `glacier.py`: `GlacierModule` defines the category interface (`add_bricks`,
  `land_cover_keys`, `parameter_aliases`, and the optional `parameter_defaults`). Two
  formulations are registered:
  - `gsm` (default, except for PREVAH-UniBE), the Glacier Sub-Model of GSM-SOCONT:
    rain + snowmelt and ice melt feed two linear catchment-level reservoirs (`k_snow`,
    `k_ice`) draining to the outlet, bypassing the soil routine;
  - `prevah`, which distinguishes ice from firn and adds translation delays.

A model selects one with the `glacier_module` option. `Model._split_glacier_variants`
produces the glacier-free base and the with-glacier variant. `land_cover_keys` lists what
the base leaves out: with `gsm`, the glacier covers **and** the two reservoirs, so a
subbasin without glacier carries neither; `prevah` keeps its reservoirs in the base, for
a consistent brick order.

`a_ice` and the constraint `a_snow < a_ice` are not part of the modules: `ParameterSet`
derives them from the melt process placed on the glacier cover.

An infinite ice storage (`glacier_infinite_storage`, the default) is a source of water
that the simple balance does not account for. Balance tests need a finite one.

### 4.6 Snow as a module: considered, deferred (2026-06-22)

Snow does not follow the module pattern, because the reasons that applied to glaciers do
not hold:

- it is not duplicated: the generation is centralized in the base structure and shared by
  all models;
- the melt formulation is already pluggable, through `snow_melt_process` and the C++
  process registry.

Only the architecture of the snowpack is fixed. It lives in C++ and is entangled with the
land covers (per-cover snowpacks, canopy redirection, snow-free water variant), so
abstracting it would be far more invasive, with no change in behaviour today.

**Trigger to revisit**: a concrete second snow routine, such as an energy-balance or
multi-layer snowpack, rather than architectural symmetry.

### Tests

`python/tests/test_hbv.py` (sections E to G: covers and soils, water, glacier) and
`python/tests/test_glacier_module.py`.

## 5. Changes since the first implementation

| Change | Commit |
|---|---|
| Canopy interception made optional in HBV, off by default | `4cc301e2` (2026-06-22) |
| Generic cover renamed from `ground` to `open` (`ground` kept as an alias) | `3932d616` (2026-06-24) |
| `wetland` and `urban` added as generic soil covers | `0bf269a0` (2026-07-08) |
| `rock` added; `lake` cover renamed to `water` (`lake` reserved) | `257fa08e` (2026-07-08) |
| `interception:menzel` throughfall added | `c7a90490` (2026-07-09) |
| Inputs no longer counted twice by the constraints in the direct pass: the container records whether they are already booked (`BookIncomingFluxes`) | `9813fb00` (2026-09-09) |
| Subbasins build the variant matching their land covers | `832f062d` (2026-09-23) |
| Per-cover soil capacity and ET scaled by the live cover fraction | `f8ddc939` (2026-10-21) |

## 6. Still open

- A `lake` cover with level-storage-release rules (`roadmap.md`, managed water and lakes).
- An impervious routine for `urban` and `rock`, which are plain soil covers for now.
