#ifndef HYDROBRICKS_SETTINGS_MODEL_H
#define HYDROBRICKS_SETTINGS_MODEL_H

#include <yaml-cpp/yaml.h>

#include <map>
#include <memory>
#include <utility>

#include "Includes.h"
#include "Parameter.h"

struct SolverSettings {
    string name;
};

/**
 * The channel routing between the subbasins of a river network: the scheme ('none', 'lag' or 'muskingum') and
 * its model-wide parameters (the celerity [m/s] and the Muskingum weighting factor x [-]), settable like any
 * other parameter under the component 'channel' (distinct from the in-catchment 'routing:*' processes of a
 * model structure, e.g. the GR4J unit hydrographs or the HBV transfer).
 */
struct ChannelRoutingSettings {
    string scheme = "none";
    bool routeLocalRunoff = false;
    vector<Parameter> parameters;
};

struct TimerSettings {
    string start;
    string end;
    int timeStep = 1;
    string timeStepUnit;
    int spinupDays = 0;
};

struct OutputSettings {
    string target;
    ContentType fluxType = ContentType::Water;
    bool isInstantaneous = false;
    bool isStatic = false;
};

struct ProcessSettings {
    string name;
    string type;
    vecStr gateBricks;  // bricks whose state modulates the process rate (no flux; e.g.
                        // percolation:prevah). Several are aggregated by the process.
    vecStr logItems;
    vector<Parameter> parameters;
    vector<VariableType> forcing;
    vector<OutputSettings> outputs;
};

struct SplitterSettings {
    string name;
    string type;
    vecStr logItems;
    vector<Parameter> parameters;
    vector<VariableType> forcing;
    vector<OutputSettings> outputs;
};

struct BrickSettings {
    string name;
    string type;
    string parent;
    vecStr logItems;
    vector<Parameter> parameters;
    vector<VariableType> forcing;
    vector<ProcessSettings> processes;
    bool computedDirectly = false;  // if true, the brick is solved explicitly (no ODE solver)
    string areaOf;                  // land cover whose area the brick represents (empty: the whole unit)
};

struct ModelStructure {
    int id;
    vecStr logItems;
    vector<BrickSettings> hydroUnitBricks;
    vector<BrickSettings> subbasinBricks;
    vecInt landCoverBricks;
    vecInt surfaceComponentBricks;
    vector<SplitterSettings> hydroUnitSplitters;
    vector<SplitterSettings> subbasinSplitters;
};

class SettingsModel {
  public:
    explicit SettingsModel();

    virtual ~SettingsModel();

    /**
     * Set the solver name.
     *
     * @param solverName name of the solver.
     */
    void SetSolver(const string& solverName);

    /**
     * Set the channel routing scheme between the subbasins ('none', 'lag', 'muskingum' or 'muskingum_cunge')
     * and create its parameters with their default values (celerity 1 m/s, celerity exponent 0, reference
     * discharge 1 m3/s, x 0.2, width 10 m, Manning roughness 0.035).
     *
     * @param scheme name of the routing scheme.
     * @param routeLocalRunoff whether the subbasin's own runoff is routed through half of its reach, instead
     * of joining at the outlet.
     */
    void SetChannelRouting(const string& scheme, bool routeLocalRunoff = false);

    /**
     * Set the timer settings.
     *
     * @param start start date.
     * @param end end date.
     * @param timeStep time step.
     * @param timeStepUnit time step unit.
     */
    void SetTimer(const string& start, const string& end, int timeStep, const string& timeStepUnit);

    /**
     * Set the spin-up duration.
     *
     * The model pre-runs the first spin-up days of the modelling period (without
     * logging and without triggering actions) to initialize the state variables, then
     * restarts at the period start with the warmed-up states.
     *
     * @param days number of days of the modelling period replayed as spin-up.
     */
    void SetSpinupDays(int days);

    /**
     * Add a hydro unit brick to the model (e.g. storage).
     *
     * @param name name of the hydro unit brick.
     * @param type type of the hydro unit brick.
     */
    void AddHydroUnitBrick(const string& name, const std::string& type = "storage");

    /**
     * Add a subbasin brick to the model (e.g. lumped storage).
     *
     * @param name name of the subbasin brick.
     * @param type type of the subbasin brick.
     */
    void AddSubbasinBrick(const string& name, const std::string& type = "storage");

    /**
     * Add a land cover brick to the model (e.g. glacier).
     *
     * @param name name of the land cover brick.
     * @param type type of the land cover brick.
     */
    void AddLandCoverBrick(const string& name, const string& type);

    /**
     * Add a surface component brick to the model (e.g. snowpack).
     *
     * @param name name of the surface component brick.
     * @param type type of the surface component brick.
     */
    void AddSurfaceComponentBrick(const string& name, const string& type);

    /**
     * Set the parent of the selected surface component brick.
     *
     * @param name name of the parent brick.
     */
    void SetSurfaceComponentParent(const string& name);

    /**
     * Add a parameter to the selected brick.
     *
     * @param name name of the parameter.
     * @param value value of the parameter.
     * @param type type of the parameter.
     */
    void AddBrickParameter(const string& name, float value, const std::string& type = "constant");

    /**
     * Set the value of a parameter of the selected brick.
     *
     * @param name name of the parameter.
     * @param value value of the parameter.
     * @param type type of the parameter.
     */
    void SetBrickParameterValue(const string& name, float value, const std::string& type = "constant");

    /**
     * Mark the selected brick as computed directly (explicitly, without the ODE solver).
     * Used for fully explicit formulations such as the GR4J production store and routing,
     * where processes apply an exact discrete update each time step.
     */
    void SetCurrentBrickComputedDirectly();

    /**
     * Make the selected brick represent the area of a land cover of the same hydro
     * unit instead of the whole unit (e.g. a per-cover soil store): its capacity and
     * its evapotranspiration are then scaled by the live area fraction of that cover.
     *
     * @param landCover name of the land cover.
     */
    void SetCurrentBrickAreaOf(const string& landCover);

    /**
     * Check if the selected brick has a parameter.
     *
     * @param name name of the parameter.
     * @return true if the brick has the parameter, false otherwise.
     */
    bool BrickHasParameter(const string& name);

    /**
     * Add a forcing to the selected brick.
     *
     * @param name name of the forcing.
     */
    void AddBrickForcing(const string& name);

    /**
     * Add a process to the selected brick.
     *
     * @param name name of the process.
     * @param type type of the process.
     * @param target target of the process.
     * @param log true if the process should be logged, false otherwise.
     */
    void AddBrickProcess(const string& name, const string& type, const string& target = "", bool log = false);

    /**
     * Add a parameter to the selected process.
     *
     * @param name name of the parameter.
     * @param value value of the parameter.
     * @param type type of the parameter.
     */
    void AddProcessParameter(const string& name, float value, const std::string& type = "constant");

    /**
     * Set the value of the selected process parameter.
     *
     * @param name name of the parameter.
     * @param value value of the parameter.
     * @param type type of the parameter.
     */
    void SetProcessParameterValue(const string& name, float value, const std::string& type = "constant");

    /**
     * Add a forcing to the selected process.
     *
     * @param name name of the forcing.
     */
    void AddProcessForcing(const string& name);

    /**
     * Add an output to the selected process.
     *
     * @param target target of the output.
     * @param fluxType type of the flux.
     */
    void AddProcessOutput(const string& target, ContentType fluxType = ContentType::Water);

    /**
     * Set the gate brick of the selected process (a brick whose state modulates
     * the process rate without receiving its flux, e.g. the soil moisture store
     * gating the PREVAH percolation).
     *
     * @param name name of the gate brick.
     */
    void SetProcessGateBrick(const string& name);

    /**
     * Set the outputs of the selected process as instantaneous.
     */
    void SetProcessOutputsAsInstantaneous();

    /**
     * Set the outputs of the selected process as static.
     */
    void SetProcessOutputsAsStatic();

    /**
     * Set the outputs of the selected process to the same brick.
     */
    void OutputProcessToSameBrick();

    /**
     * Add a hydro unit splitter to the selected structure.
     *
     * @param name name of the hydro unit splitter.
     * @param type type of the hydro unit splitter.
     */
    void AddHydroUnitSplitter(const string& name, const string& type);

    /**
     * Add a subbasin splitter to the selected structure.
     *
     * @param name name of the subbasin splitter.
     * @param type type of the subbasin splitter.
     */
    void AddSubbasinSplitter(const string& name, const string& type);

    /**
     * Add a parameter to the selected splitter.
     *
     * @param name name of the parameter.
     * @param value value of the parameter.
     * @param type type of the parameter.
     */
    void AddSplitterParameter(const string& name, float value, const std::string& type = "constant");

    /**
     * Set the value of the selected splitter parameter.
     *
     * @param name name of the parameter.
     * @param value value of the parameter.
     * @param type type of the parameter.
     */
    void SetSplitterParameterValue(const string& name, float value, const std::string& type = "constant");

    /**
     * Add a forcing to the selected splitter.
     *
     * @param name name of the forcing.
     */
    void AddSplitterForcing(const string& name);

    /**
     * Add an output to the selected splitter.
     *
     * @param target target of the output.
     * @param fluxType type of the flux.
     */
    void AddSplitterOutput(const string& target, const ContentType fluxType = ContentType::Water);

    /**
     * Change the target of an existing output of the selected splitter.
     *
     * @param currentTarget current target of the output.
     * @param newTarget new target of the output.
     */
    void ChangeSplitterOutputTarget(const string& currentTarget, const string& newTarget);

    /**
     * Change the target of an existing output of the selected splitter if such an output
     * exists (no-op otherwise). Used when some covers may already have been redirected.
     *
     * @param currentTarget current target of the output.
     * @param newTarget new target of the output.
     * @return true if an output was changed.
     */
    bool ChangeSplitterOutputTargetIfFound(const string& currentTarget, const string& newTarget);

    /**
     * Generate a canopy interception store on the rain path of a land cover, upstream of
     * its snowpack: the cover's rain is routed into the canopy (capacity = interception
     * capacity), which evaporates at the potential rate and releases the excess as
     * throughfall to the given target. Must be called before the snowpacks so the canopy
     * (a surface component) is declared/computed before the snowpack it feeds.
     *
     * @param coverName the land cover bearing the canopy.
     * @param throughfallTarget the brick receiving the throughfall (e.g. the snowpack).
     * @param throughfallProcess the throughfall process type ('outflow:threshold' fills
     *   the canopy to capacity before spilling; 'interception:menzel' uses the PREVAH
     *   asymptotic filling).
     * @param interceptionEtProcess the canopy evaporation process type ('et:open_water'
     *   evaporates at the potential rate; 'et:open_water_prevah' additionally applies
     *   the PREVAH snow-albedo reduction of the potential rate).
     */
    void GenerateCanopyInterception(const string& coverName, const string& throughfallTarget,
                                    const string& throughfallProcess = "outflow:threshold",
                                    const string& interceptionEtProcess = "et:open_water");

    /**
     * Add logging to a given item.
     *
     * @param itemName name of the item to log.
     */
    void AddLoggingToItem(const string& itemName);

    /**
     * Add logging to a list of items.
     *
     * @param items list of items to log.
     */
    void AddLoggingToItems(std::initializer_list<const string> items);

    /**
     * Add logging to the selected brick.
     *
     * @param itemName name of the item to log.
     */
    void AddBrickLogging(const string& itemName);

    /**
     * Add logging to a list of items in the selected brick.
     *
     * @param items list of items to log.
     */
    void AddBrickLogging(std::initializer_list<const string> items);

    /**
     * Add logging to the selected process.
     *
     * @param itemName name of the item to log.
     */
    void AddProcessLogging(const string& itemName);

    /**
     * Add logging to the selected splitter.
     *
     * @param itemName name of the item to log.
     */
    void AddSplitterLogging(const string& itemName);

    /**
     * Generate precipitation splitters (rain/snow).
     *
     * @param withSnow true if snow is included, false otherwise.
     * @param splitterType type of the rain/snow splitter (default: "snow_rain:linear").
     */
    void GeneratePrecipitationSplitters(bool withSnow, const string& splitterType = "snow_rain:linear");

    /**
     * Generate snowpacks.
     *
     * @param snowMeltProcess name of the snow melt process.
     */
    void GenerateSnowpacks(const string& snowMeltProcess);

    /**
     * Add a snow-ice transformation process to the model.
     * This is used for glacier bricks to transform snow into ice.
     *
     * @param transformationProcess name of the transformation process.
     */
    void AddSnowIceTransformation(const string& transformationProcess = "transform:snow_ice_swat");

    /**
     * Add a snow redistribution process to the model.
     *
     * @param redistributionProcess name of the redistribution process.
     * @param skipGlaciers if true, do not redistribute snow for snowpacks on glaciers.
     * @param moveLiquidWater if true, the liquid water held in the snowpack moves with its snow (needs a snow water
     * retention process).
     */
    void AddSnowRedistribution(const string& redistributionProcess = "transport:snow_slide", bool skipGlaciers = false,
                               bool moveLiquidWater = false);

    /**
     * Generate snowpacks with water retention.
     *
     * @param snowMeltProcess name of the snow melt process.
     * @param outflowProcess name of the outflow process.
     * @param rainToSnowpack route the rain to the snowpack liquid water storage instead of the land cover
     *                       (as in the original HBV snow routine). The rain is then retained in the snowpack
     *                       (up to the holding capacity) and exposed to refreezing; when there is no snow,
     *                       the outflow process releases it to the land cover within the same time step.
     */
    void GenerateSnowpacksWithWaterRetention(const string& snowMeltProcess, const string& outflowProcess,
                                             bool rainToSnowpack = false);

    /**
     * Add a refreezing process to all snowpacks (water container to snow container).
     * Requires snowpacks generated with water retention.
     *
     * @param refreezingProcess name of the refreezing process.
     */
    void AddSnowpackRefreezing(const string& refreezingProcess = "refreeze:degree_day");

    /**
     * Add a sublimation process to all snowpacks (snow container to the atmosphere).
     *
     * @param sublimationProcess name of the sublimation process.
     */
    void AddSnowpackSublimation(const string& sublimationProcess);

    /**
     * Add a new (empty) model-structure variant and select it. Hydro units can be
     * assigned to it via HydroUnit::SetStructureId(). Subsequent generate/add calls
     * populate the newly selected structure.
     *
     * @return the ID of the newly created structure.
     */
    int AddStructure();

    /**
     * Select a structure by its ID.
     *
     * @param id ID of the structure.
     * @return true if the structure is found, false otherwise.
     */
    bool SelectStructure(int id);

    /**
     * Select a hydro unit brick by its index.
     *
     * @param index index of the hydro unit brick.
     */
    void SelectHydroUnitBrick(int index);

    /**
     * Select a subbasin brick by its index.
     *
     * @param index index of the subbasin brick.
     */
    void SelectSubbasinBrick(int index);

    /**
     * Select a hydro unit brick by its name. Tolerate if the brick is not found.
     *
     * @param name name of the hydro unit brick.
     * @return true if the hydro unit brick is found, false otherwise.
     */
    bool SelectHydroUnitBrickIfFound(const string& name);

    /**
     * Select a subbasin brick by its name. Tolerate if the brick is not found.
     *
     * @param name name of the subbasin brick.
     * @return true if the subbasin brick is found, false otherwise.
     */
    bool SelectSubbasinBrickIfFound(const string& name);

    /**
     * Select a hydro unit brick by its name. Raise an exception if the brick is not found.
     *
     * @param name name of the hydro unit brick.
     */
    void SelectHydroUnitBrick(const string& name);

    /**
     * Select a hydro unit brick by its name. Raise an exception if the brick is not found.
     * Same as SelectHydroUnitBrick, but used in the Python bindings.
     *
     * @param name name of the hydro unit brick.
     */
    void SelectHydroUnitBrickByName(const string& name);

    /**
     * Select a subbasin brick by its name. Raise an exception if the brick is not found.
     *
     * @param name name of the subbasin brick.
     */
    void SelectSubbasinBrick(const string& name);

    /**
     * Select a process by its index.
     *
     * @param index index of the process.
     */
    void SelectProcess(int index);

    /**
     * Select a process by its name.
     *
     * @param name name of the process.
     */
    void SelectProcess(const string& name);

    /**
     * Select a process by one of its parameter name.
     *
     * @param name name of the process.
     */
    void SelectProcessWithParameter(const string& name);

    /**
     * Select a hydro unit splitter by its index.
     *
     * @param index index of the hydro unit splitter.
     */
    void SelectHydroUnitSplitter(int index);

    /**
     * Select a subbasin splitter by its index.
     *
     * @param index index of the subbasin splitter.
     */
    void SelectSubbasinSplitter(int index);

    /**
     * Select a hydro unit splitter by its name. Tolerate if the splitter is not found.
     *
     * @param name name of the hydro unit splitter.
     * @return true if the hydro unit splitter is found, false otherwise.
     */
    bool SelectHydroUnitSplitterIfFound(const string& name);

    /**
     * Select a subbasin splitter by its name. Tolerate if the splitter is not found.
     *
     * @param name name of the subbasin splitter.
     * @return true if the subbasin splitter is found, false otherwise.
     */
    bool SelectSubbasinSplitterIfFound(const string& name);

    /**
     * Select a hydro unit splitter by its name. Raise an exception if the splitter is not found.
     *
     * @param name name of the hydro unit splitter.
     */
    void SelectHydroUnitSplitter(const string& name);

    /**
     * Select a subbasin splitter by its name. Raise an exception if the splitter is not found.
     *
     * @param name name of the subbasin splitter.
     */
    void SelectSubbasinSplitter(const string& name);

    /**
     * Set parameter value for a component.
     *
     * @param component name of the component.
     * @param name name of the parameter.
     * @param value value of the parameter.
     * @return true if the parameter is set, false otherwise.
     */
    bool SetParameterValue(const string& component, const string& name, float value);

    /**
     * Attach monthly-varying values to a parameter (a 12-value modifier applied per
     * calendar month during the run). The scalar value is set to the annual mean as a
     * baseline (used before the first month update and by consumers that ignore the
     * modifier). Applied to every structure variant containing the component.
     *
     * @param component name of the component (brick or splitter); a comma-separated
     *   list sets the same monthly values on several components.
     * @param name name of the parameter.
     * @param values the 12 monthly values (January to December).
     * @return true if the parameter was found and updated, false otherwise.
     */
    bool SetParameterMonthlyValues(const string& component, const string& name, const vecFloat& values);

    /**
     * Collect all parameters (brick, process, splitter) across every structure variant
     * that carry a time modifier, so they can be registered with the ParametersUpdater.
     *
     * @return the parameters holding a modifier (non-owning pointers into the settings).
     */
    vector<Parameter*> GetParametersWithModifier();

    /**
     * Bind a parameter to a per-unit (spatial) hydro-unit property: each hydro unit then
     * uses its own property value for this parameter instead of the shared global value.
     * The binding is (component, name) -> property; setting it again replaces the property.
     *
     * @param component name of the component (brick) owning the parameter.
     * @param name name of the parameter.
     * @param property name of the hydro-unit property holding the per-unit values.
     */
    void SetParameterSpatialFromProperty(const string& component, const string& name, const string& property);

    /**
     * Get the registered spatial parameter bindings.
     *
     * @return the bindings as ((component, name) -> property name).
     */
    const std::map<std::pair<string, string>, string>& GetSpatialParameterBindings() const {
        return _spatialParameterBindings;
    }

    /**
     * Bind a parameter to 12 per-unit (spatial) hydro-unit properties, one per calendar
     * month: each hydro unit then uses its own monthly series for this parameter. The
     * binding is (component, name) -> the 12 property names; setting it again replaces
     * them.
     *
     * @param component name of the component (brick) owning the parameter.
     * @param name name of the parameter.
     * @param properties the 12 hydro-unit property names (January to December).
     */
    void SetParameterSpatialMonthlyFromProperties(const string& component, const string& name,
                                                  const vecStr& properties);

    /**
     * Get the registered spatial monthly parameter bindings.
     *
     * @return the bindings as ((component, name) -> the 12 property names).
     */
    const std::map<std::pair<string, string>, vecStr>& GetSpatialMonthlyParameterBindings() const {
        return _spatialMonthlyParameterBindings;
    }

    /**
     * Get the ID of the selected structure variant.
     *
     * @return the selected structure ID.
     */
    int GetSelectedStructureId() const {
        assert(_selectedStructure);
        return _selectedStructure->id;
    }

    /**
     * Get the number of structures in the model.
     *
     * @return number of structures.
     */
    int GetStructureCount() const {
        return static_cast<int>(_modelStructures.size());
    }

    /**
     * Get the number of hydro unit bricks in the selected structure.
     *
     * @return number of hydro unit bricks.
     */
    int GetHydroUnitBrickCount() const {
        assert(_selectedStructure);
        return static_cast<int>(_selectedStructure->hydroUnitBricks.size());
    }

    /**
     * Get the number of subbasin bricks in the selected structure.
     *
     * @return number of subbasin bricks.
     */
    int GetSubbasinBrickCount() const {
        assert(_selectedStructure);
        return static_cast<int>(_selectedStructure->subbasinBricks.size());
    }

    /**
     * Get the number of surface component bricks in the selected structure.
     *
     * @return number of surface component bricks.
     */
    int GetSurfaceComponentBrickCount() const {
        assert(_selectedStructure);
        return static_cast<int>(_selectedStructure->surfaceComponentBricks.size());
    }

    /**
     * Get the number of processes in the selected brick.
     *
     * @return number of processes.
     */
    int GetProcessCount() const {
        assert(_selectedBrick);
        return static_cast<int>(_selectedBrick->processes.size());
    }

    /**
     * Get the number of hydro unit splitters in the selected structure.
     *
     * @return number of hydro unit splitters.
     */
    int GetHydroUnitSplitterCount() const {
        assert(_selectedStructure);
        return static_cast<int>(_selectedStructure->hydroUnitSplitters.size());
    }

    /**
     * Get the number of subbasin splitters in the selected structure.
     *
     * @return number of subbasin splitters.
     */
    int GetSubbasinSplitterCount() const {
        assert(_selectedStructure);
        return static_cast<int>(_selectedStructure->subbasinSplitters.size());
    }

    /**
     * Get the solver settings.
     *
     * @return solver settings.
     */
    SolverSettings GetSolverSettings() const {
        return _solver;
    }

    /**
     * Get the channel routing settings (the parameters are owned here; the reaches keep pointers to their
     * values).
     *
     * @return channel routing settings.
     */
    const ChannelRoutingSettings& GetChannelRoutingSettings() const {
        return _channelRouting;
    }

    /**
     * Get the timer settings.
     *
     * @return timer settings.
     */
    TimerSettings GetTimerSettings() const {
        return _timer;
    }

    /**
     * Get the hydro unit brick settings by index.
     *
     * @param index index of the hydro unit brick.
     * @return hydro unit brick settings (const reference).
     */
    const BrickSettings& GetHydroUnitBrickSettings(int index) const {
        assert(_selectedStructure);
        return _selectedStructure->hydroUnitBricks[index];
    }

    /**
     * Get the hydro unit brick settings by name.
     *
     * @param name name of the hydro unit brick.
     * @return hydro unit brick settings (const reference).
     */
    const BrickSettings& GetHydroUnitBrickSettings(const string& name) const {
        assert(_selectedStructure);

        for (const auto& brick : _selectedStructure->hydroUnitBricks) {
            if (brick.name == name) {
                return brick;
            }
        }

        throw std::runtime_error("Brick not found.");
    }

    /**
     * Get the surface component brick settings by index.
     *
     * @param index index of the surface component brick.
     * @return surface component brick settings (const reference).
     */
    const BrickSettings& GetSurfaceComponentBrickSettings(int index) const {
        assert(_selectedStructure);
        int brickIndex = _selectedStructure->surfaceComponentBricks[index];
        return _selectedStructure->hydroUnitBricks[brickIndex];
    }

    /**
     * Get the indices of the surface component bricks.
     *
     * @return indices of the surface component bricks.
     */
    vecInt GetSurfaceComponentBricksIndices() const {
        assert(_selectedStructure);
        return _selectedStructure->surfaceComponentBricks;
    }

    /**
     * Get the indices of the land cover bricks.
     *
     * @return indices of the land cover bricks.
     */
    const vecInt& GetLandCoverBricksIndices() const {
        assert(_selectedStructure);
        return _selectedStructure->landCoverBricks;
    }

    /**
     * Get the names of the land cover bricks (union across all structure variants).
     *
     * @return names of the land cover bricks.
     */
    vecStr GetLandCoverBricksNames() const;

    /**
     * Get the land cover brick names of the currently selected structure only.
     *
     * @return land cover brick names of the selected structure.
     */
    vecStr GetSelectedStructureLandCoverNames() const;

    /**
     * Get the subbasin brick settings by index.
     *
     * @param index index of the subbasin brick.
     * @return subbasin brick settings (const reference).
     */
    const BrickSettings& GetSubbasinBrickSettings(int index) const {
        assert(_selectedStructure);
        return _selectedStructure->subbasinBricks[index];
    }

    /**
     * Get the process settings by index.
     *
     * @param index index of the process.
     * @return process settings (const reference).
     */
    const ProcessSettings& GetProcessSettings(int index) const {
        assert(_selectedBrick);
        return _selectedBrick->processes[index];
    }

    /**
     * Get the splitter settings by index.
     *
     * @param index index of the splitter.
     * @return splitter settings (const reference).
     */
    const SplitterSettings& GetHydroUnitSplitterSettings(int index) const {
        assert(_selectedStructure);
        return _selectedStructure->hydroUnitSplitters[index];
    }

    /**
     * Get the subbasin splitter settings by index.
     *
     * @param index index of the subbasin splitter.
     * @return subbasin splitter settings (const reference).
     */
    const SplitterSettings& GetSubbasinSplitterSettings(int index) const {
        assert(_selectedStructure);
        return _selectedStructure->subbasinSplitters[index];
    }

    /**
     * Get the logging labels for the subbasin components
     *
     * @return logging labels for the subbasin components.
     */
    vecStr GetSubbasinLogLabels() const;

    /**
     * Get the generic logging labels for the subbasin components
     *
     * @return generic logging labels for the subbasin components.
     */
    vecStr GetSubbasinGenericLogLabels() const;

    /**
     * Get the logging labels for the hydro unit components
     *
     * @return logging labels for the hydro unit components.
     */
    vecStr GetHydroUnitLogLabels() const;

    /**
     * Flag to log all components.
     *
     * @param logAll true to log all components, false to log only the selected ones.
     */
    void SetLogAll(bool logAll = true) {
        if (logAll) {
            LogDebug("Logging all components.");
            _recordFractions = true;
        } else {
            LogDebug("Minimal logging.");
        }
        _logAll = logAll;
    }

    /**
     * Check if all components are logged.
     *
     * @return true if all components are logged, false otherwise.
     */
    bool LogAll() const {
        return _logAll;
    }

    /**
     * Flag to record the land-cover fractions over time. Enabled automatically by
     * SetLogAll(true); can also be enabled on its own for selective recording (e.g.
     * when an auxiliary observation needs the time-varying land-cover areas without
     * logging every component).
     *
     * @param record true to record the fractions, false otherwise.
     */
    void SetRecordFractions(bool record = true) {
        _recordFractions = record;
    }

    /**
     * Check if the land-cover fractions are recorded.
     *
     * @return true if the fractions are recorded, false otherwise.
     */
    bool RecordsFractions() const {
        return _recordFractions;
    }

    /**
     * Check if the settings model is valid.
     * Verifies that critical settings are configured (solver, timer, structures).
     *
     * @return true if the settings are valid, false otherwise.
     */
    [[nodiscard]] bool IsValid() const;

    /**
     * Validate the settings model.
     * Throws an exception if the settings are invalid.
     *
     * @throws ModelConfigError if validation fails.
     */
    void Validate() const;

  protected:
    /**
     * Try to set a parameter value within the currently selected structure only.
     * Returns true if the component was found (or, for a 'type:' component, handled)
     * in that structure; false otherwise. No logging on miss.
     */
    bool SetParameterValueInSelectedStructure(const string& component, const string& name, float value);

    /**
     * Locate a parameter by component and name within the currently selected structure,
     * searching brick parameters, then the brick's process parameters, then splitter
     * parameters. Returns nullptr if the component or parameter is not found in this
     * structure (no logging on miss; the caller tries every variant).
     */
    Parameter* FindParameterInSelectedStructure(const string& component, const string& name);

    bool _logAll;
    bool _recordFractions;
    vector<ModelStructure> _modelStructures;
    SolverSettings _solver;
    ChannelRoutingSettings _channelRouting;
    TimerSettings _timer;
    ModelStructure* _selectedStructure;   // non-owning reference
    BrickSettings* _selectedBrick;        // non-owning reference
    ProcessSettings* _selectedProcess;    // non-owning reference
    SplitterSettings* _selectedSplitter;  // non-owning reference
    // Spatial parameter bindings: (component, name) -> hydro-unit property name.
    std::map<std::pair<string, string>, string> _spatialParameterBindings;
    std::map<std::pair<string, string>, vecStr> _spatialMonthlyParameterBindings;

    bool LogAll(const YAML::Node& settings);
};

#endif  // HYDROBRICKS_SETTINGS_MODEL_H
