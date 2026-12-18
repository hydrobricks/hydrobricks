#include "SettingsModel.h"

#include <algorithm>
#include <set>
#include <sstream>

#include "BrickTypes.h"
#include "ContentTypes.h"
#include "Parameter.h"
#include "ProcessBase.h"

SettingsModel::SettingsModel()
    : _logAll(false),
      _recordFractions(false),
      _selectedStructure(nullptr),
      _selectedBrick(nullptr),
      _selectedProcess(nullptr),
      _selectedSplitter(nullptr) {
    ModelStructure initialStructure;
    initialStructure.id = 1;
    _modelStructures.push_back(initialStructure);
    _selectedStructure = &_modelStructures[0];
}

SettingsModel::~SettingsModel() = default;  // Automatic cleanup via unique_ptr

void SettingsModel::SetSolver(const string& solverName) {
    _solver.name = solverName;
}

void SettingsModel::SetChannelRouting(const string& scheme, bool routeLocalRunoff) {
    _channelRouting.scheme = scheme;
    _channelRouting.routeLocalRunoff = routeLocalRunoff;
    if (_channelRouting.parameters.empty()) {
        // Created once and never reallocated: the reaches keep pointers to these values.
        _channelRouting.parameters.reserve(6);
        _channelRouting.parameters.emplace_back("celerity", 1.0f);
        _channelRouting.parameters.emplace_back("celerity_exponent", 0.0f);
        _channelRouting.parameters.emplace_back("reference_discharge", 1.0f);
        _channelRouting.parameters.emplace_back("x", 0.2f);
        _channelRouting.parameters.emplace_back("width", 10.0f);
        _channelRouting.parameters.emplace_back("manning", 0.035f);
    }
}

void SettingsModel::SetTimer(const string& start, const string& end, int timeStep, const string& timeStepUnit) {
    _timer.start = start;
    _timer.end = end;
    _timer.timeStep = timeStep;
    _timer.timeStepUnit = timeStepUnit;
}

void SettingsModel::SetSpinupDays(int days) {
    if (days < 0) {
        throw InputError("The spin-up duration cannot be negative.");
    }
    _timer.spinupDays = days;
}

void SettingsModel::AddHydroUnitBrick(const string& name, const string& type) {
    assert(_selectedStructure);

    BrickSettings brick;
    brick.name = name;
    brick.type = type;

    _selectedStructure->hydroUnitBricks.push_back(brick);
    _selectedBrick = &_selectedStructure->hydroUnitBricks[_selectedStructure->hydroUnitBricks.size() - 1];

    if (_logAll) {
        AddBrickLogging("water_content");
        if (type == "glacier") {
            AddBrickLogging("ice_content");
        } else if (type == "snowpack") {
            AddBrickLogging("snow_content");
        }
    }
}

void SettingsModel::AddSubbasinBrick(const string& name, const string& type) {
    assert(_selectedStructure);

    BrickSettings brick;
    brick.name = name;
    brick.type = type;

    _selectedStructure->subbasinBricks.push_back(brick);
    _selectedBrick = &_selectedStructure->subbasinBricks[_selectedStructure->subbasinBricks.size() - 1];

    if (_logAll) {
        AddBrickLogging("water_content");
        if (type == "glacier") {
            AddBrickLogging("ice_content");
        } else if (type == "snowpack") {
            AddBrickLogging("snow_content");
        }
    }
}

void SettingsModel::AddLandCoverBrick(const string& name, const string& type) {
    assert(_selectedStructure);

    AddHydroUnitBrick(name, type);
    _selectedStructure->landCoverBricks.push_back(static_cast<int>(_selectedStructure->hydroUnitBricks.size() - 1));

    if (SelectHydroUnitSplitterIfFound("rain_splitter")) {
        AddSplitterOutput(name);
    }
}

void SettingsModel::AddSurfaceComponentBrick(const string& name, const string& type) {
    assert(_selectedStructure);

    AddHydroUnitBrick(name, type);
    _selectedStructure->surfaceComponentBricks.push_back(
        static_cast<int>(_selectedStructure->hydroUnitBricks.size() - 1));
}

void SettingsModel::SetSurfaceComponentParent(const string& name) {
    assert(_selectedBrick);
    _selectedBrick->parent = name;
}

void SettingsModel::AddBrickParameter(const string& name, float value, const string& type) {
    assert(_selectedBrick);

    if (type != "constant") {
        throw NotImplemented(std::format("SettingsModel::AddBrickParameter - Parameter type '{}' not supported", type));
    }

    _selectedBrick->parameters.push_back(Parameter(name, value));
}

void SettingsModel::SetBrickParameterValue(const string& name, float value, const string& type) {
    assert(_selectedBrick);

    if (type != "constant") {
        throw NotImplemented(
            std::format("SettingsModel::SetBrickParameterValue - Parameter type '{}' not supported", type));
    }

    for (auto& parameter : _selectedBrick->parameters) {
        if (parameter.GetName() == name) {
            parameter.SetValue(value);
            return;
        }
    }

    throw ShouldNotHappen(
        std::format("SettingsModel::SetBrickParameterValue - Parameter '{}' not found after type check", name));
}

void SettingsModel::SetCurrentBrickComputedDirectly() {
    assert(_selectedBrick);
    _selectedBrick->computedDirectly = true;
}

void SettingsModel::SetCurrentBrickAreaOf(const string& landCover) {
    assert(_selectedBrick);
    _selectedBrick->areaOf = landCover;
}

bool SettingsModel::BrickHasParameter(const string& name) {
    assert(_selectedBrick);
    for (auto& parameter : _selectedBrick->parameters) {
        if (parameter.GetName() == name) {
            return true;
        }
    }

    return false;
}

void SettingsModel::AddBrickForcing(const string& name) {
    assert(_selectedBrick);

    if (name == "precipitation") {
        _selectedBrick->forcing.push_back(VariableType::Precipitation);
    } else if (name == "temperature") {
        _selectedBrick->forcing.push_back(VariableType::Temperature);
    } else if (name == "solar_radiation" || name == "r_solar") {
        _selectedBrick->forcing.push_back(VariableType::Radiation);
    } else {
        throw InputError(
            std::format("The provided forcing '{}' is not yet supported. Valid forcing types: precipitation, "
                        "temperature, solar_radiation (or r_solar)",
                        name));
    }
}

void SettingsModel::AddBrickProcess(const string& name, const string& type, const string& target, bool log) {
    assert(_selectedBrick);

    LogDebug("Adding brick process to brick: {}, process name: {}, process type: {}, target: {}", _selectedBrick->name,
             name, type, target);

    ProcessSettings processSettings;
    processSettings.name = name;
    processSettings.type = type;
    _selectedBrick->processes.push_back(processSettings);

    _selectedProcess = &_selectedBrick->processes[_selectedBrick->processes.size() - 1];

    if (!target.empty()) {
        // If the target contains ":", separate into target and fluxType
        auto pos = target.find(':');
        if (pos != string::npos) {
            string fluxType = target.substr(pos + 1);
            string targetSub = target.substr(0, pos);
            AddProcessOutput(targetSub, ContentTypeFromString(fluxType));
        } else {
            AddProcessOutput(target);
        }
    }
    if (log || _logAll) {
        // Add output logging except for processes of type "transport:" (multiple fluxes attached)
        if (type.find("transport:") == string::npos) {
            AddProcessLogging("output");
        }
    }

    // Register the related parameters
    if (!Process::RegisterSettings(this, processSettings.type)) {
        throw ModelConfigError(
            std::format("Fail to register the parameters and forcing for the process '{}'.", processSettings.type));
    }
}

void SettingsModel::AddProcessParameter(const string& name, float value, const string& type) {
    assert(_selectedProcess);

    if (type != "constant") {
        throw NotImplemented(
            std::format("SettingsModel::AddProcessParameter - Parameter type '{}' not supported", type));
    }

    // If the parameter already exists, replace its value
    for (auto& parameter : _selectedProcess->parameters) {
        if (parameter.GetName() == name) {
            parameter.SetValue(value);
            return;
        }
    }

    _selectedProcess->parameters.push_back(Parameter(name, value));
}

void SettingsModel::SetProcessParameterValue(const string& name, float value, const string& type) {
    assert(_selectedProcess);

    if (type != "constant") {
        throw NotImplemented(
            std::format("SettingsModel::SetProcessParameterValue - Parameter type '{}' not supported", type));
    }

    for (auto& parameter : _selectedProcess->parameters) {
        if (parameter.GetName() == name) {
            parameter.SetValue(value);
            return;
        }
    }

    throw ShouldNotHappen(
        std::format("SettingsModel::SetProcessParameterValue - Parameter '{}' not found after type check", name));
}

void SettingsModel::AddProcessForcing(const string& name) {
    assert(_selectedProcess);

    if (name == "precipitation") {
        _selectedProcess->forcing.push_back(VariableType::Precipitation);
    } else if (name == "pet") {
        _selectedProcess->forcing.push_back(VariableType::PET);
    } else if (name == "temperature") {
        _selectedProcess->forcing.push_back(VariableType::Temperature);
    } else if (name == "temperature_min") {
        _selectedProcess->forcing.push_back(VariableType::TemperatureMin);
    } else if (name == "temperature_max") {
        _selectedProcess->forcing.push_back(VariableType::TemperatureMax);
    } else if (name == "solar_radiation" || name == "r_solar") {
        _selectedProcess->forcing.push_back(VariableType::Radiation);
    } else {
        throw InputError(
            std::format("The provided forcing '{}' is not yet supported. Valid forcing types: precipitation, pet, "
                        "temperature, temperature_min, temperature_max, solar_radiation (or r_solar)",
                        name));
    }
}

void SettingsModel::AddProcessOutput(const string& target, ContentType fluxType) {
    assert(_selectedProcess);

    OutputSettings outputSettings;
    outputSettings.target = target;
    outputSettings.fluxType = fluxType;
    _selectedProcess->outputs.push_back(outputSettings);
}

void SettingsModel::SetProcessGateBrick(const string& name) {
    assert(_selectedProcess);

    _selectedProcess->gateBricks.push_back(name);
}

void SettingsModel::SetProcessOutputsAsInstantaneous() {
    assert(_selectedProcess);

    for (auto& output : _selectedProcess->outputs) {
        output.isInstantaneous = true;
    }
}

void SettingsModel::SetProcessOutputsAsStatic() {
    assert(_selectedProcess);

    for (auto& output : _selectedProcess->outputs) {
        output.isStatic = true;
    }
}

void SettingsModel::OutputProcessToSameBrick() {
    assert(_selectedBrick);
    assert(_selectedProcess);

    OutputSettings outputSettings;
    outputSettings.target = _selectedBrick->name;
    outputSettings.isInstantaneous = true;
    _selectedProcess->outputs.push_back(outputSettings);
}

void SettingsModel::AddHydroUnitSplitter(const string& name, const string& type) {
    assert(_selectedStructure);

    SplitterSettings splitter;
    splitter.name = name;
    splitter.type = type;

    _selectedStructure->hydroUnitSplitters.push_back(splitter);
    _selectedSplitter = &_selectedStructure->hydroUnitSplitters[_selectedStructure->hydroUnitSplitters.size() - 1];
}

void SettingsModel::AddSubbasinSplitter(const string& name, const string& type) {
    assert(_selectedStructure);

    SplitterSettings splitter;
    splitter.name = name;
    splitter.type = type;

    _selectedStructure->subbasinSplitters.push_back(splitter);
    _selectedSplitter = &_selectedStructure->subbasinSplitters[_selectedStructure->subbasinSplitters.size() - 1];
}

void SettingsModel::AddSplitterParameter(const string& name, float value, const string& type) {
    assert(_selectedSplitter);

    if (type != "constant") {
        throw NotImplemented(
            std::format("SettingsModel::AddSplitterParameter - Parameter type '{}' not supported", type));
    }

    _selectedSplitter->parameters.push_back(Parameter(name, value));
}

void SettingsModel::SetSplitterParameterValue(const string& name, float value, const string& type) {
    assert(_selectedSplitter);

    if (type != "constant") {
        throw NotImplemented(
            std::format("SettingsModel::SetSplitterParameterValue - Parameter type '{}' not supported", type));
    }

    for (auto& parameter : _selectedSplitter->parameters) {
        if (parameter.GetName() == name) {
            parameter.SetValue(value);
            return;
        }
    }

    throw ShouldNotHappen(
        std::format("SettingsModel::SetSplitterParameterValue - Parameter '{}' not found after type check", name));
}

void SettingsModel::AddSplitterForcing(const string& name) {
    assert(_selectedSplitter);

    if (name == "precipitation") {
        _selectedSplitter->forcing.push_back(VariableType::Precipitation);
    } else if (name == "temperature") {
        _selectedSplitter->forcing.push_back(VariableType::Temperature);
    } else if (name == "temperature_min") {
        _selectedSplitter->forcing.push_back(VariableType::TemperatureMin);
    } else if (name == "temperature_max") {
        _selectedSplitter->forcing.push_back(VariableType::TemperatureMax);
    } else if (name == "solar_radiation" || name == "r_solar") {
        _selectedSplitter->forcing.push_back(VariableType::Radiation);
    } else {
        throw InputError(
            std::format("The provided forcing '{}' is not yet supported. Valid forcing types: precipitation, "
                        "temperature, temperature_min, temperature_max, solar_radiation (or r_solar)",
                        name));
    }
}

void SettingsModel::AddSplitterOutput(const string& target, const ContentType fluxType) {
    assert(_selectedSplitter);

    OutputSettings outputSettings;
    outputSettings.target = target;
    outputSettings.fluxType = fluxType;
    _selectedSplitter->outputs.push_back(outputSettings);
}

void SettingsModel::ChangeSplitterOutputTarget(const string& currentTarget, const string& newTarget) {
    assert(_selectedSplitter);

    for (auto& output : _selectedSplitter->outputs) {
        if (output.target == currentTarget) {
            output.target = newTarget;
            return;
        }
    }

    throw ModelConfigError(
        std::format("The splitter {} has no output targeting {}.", _selectedSplitter->name, currentTarget));
}

bool SettingsModel::ChangeSplitterOutputTargetIfFound(const string& currentTarget, const string& newTarget) {
    assert(_selectedSplitter);

    for (auto& output : _selectedSplitter->outputs) {
        if (output.target == currentTarget) {
            output.target = newTarget;
            return true;
        }
    }

    return false;
}

void SettingsModel::GenerateCanopyInterception(const string& coverName, const string& throughfallTarget,
                                               const string& throughfallProcess, const string& interceptionEtProcess) {
    assert(_selectedStructure);

    // Canopy storage as a surface component of the cover: it is therefore computed in the
    // direct (pre-solver) pass before the snowpack it feeds, and the logger weights its
    // storage/ET by the cover fraction (by name). The throughfall (the water above the
    // interception capacity) is released first, then the retained water evaporates at the
    // potential rate. The capacity is enforced by the throughfall process (no maximum capacity
    // on the container), which is robust on the direct computation path. The throughfall
    // process is 'outflow:threshold' (fill-then-spill) by default or 'interception:menzel'
    // (PREVAH asymptotic filling); both carry the same 'capacity' parameter.
    AddSurfaceComponentBrick(coverName + "_canopy", "interception_storage");
    SetSurfaceComponentParent(coverName);
    AddBrickProcess("throughfall", throughfallProcess, throughfallTarget);
    AddBrickProcess("interception_et", interceptionEtProcess);

    // Route the cover's rain through the canopy (upstream of the snowpack).
    SelectHydroUnitSplitter("rain_splitter");
    ChangeSplitterOutputTarget(coverName, coverName + "_canopy");
}

void SettingsModel::AddLoggingToItem(const string& itemName) {
    assert(_selectedStructure);
    if (std::find(_selectedStructure->logItems.begin(), _selectedStructure->logItems.end(), itemName) !=
        _selectedStructure->logItems.end()) {
        return;
    }
    _selectedStructure->logItems.push_back(itemName);
}

void SettingsModel::AddLoggingToItems(std::initializer_list<const string> items) {
    assert(_selectedStructure);
    for (const auto& item : items) {
        if (std::find(_selectedStructure->logItems.begin(), _selectedStructure->logItems.end(), item) !=
            _selectedStructure->logItems.end()) {
            continue;
        }
        _selectedStructure->logItems.push_back(item);
    }
}

void SettingsModel::AddBrickLogging(const string& itemName) {
    assert(_selectedBrick);
    if (std::find(_selectedBrick->logItems.begin(), _selectedBrick->logItems.end(), itemName) !=
        _selectedBrick->logItems.end()) {
        return;
    }
    _selectedBrick->logItems.push_back(itemName);
}

void SettingsModel::AddBrickLogging(std::initializer_list<const string> items) {
    assert(_selectedBrick);
    for (const auto& item : items) {
        if (std::find(_selectedBrick->logItems.begin(), _selectedBrick->logItems.end(), item) !=
            _selectedBrick->logItems.end()) {
            continue;
        }
        _selectedBrick->logItems.push_back(item);
    }
}

void SettingsModel::AddProcessLogging(const string& itemName) {
    assert(_selectedProcess);
    if (std::find(_selectedProcess->logItems.begin(), _selectedProcess->logItems.end(), itemName) !=
        _selectedProcess->logItems.end()) {
        return;
    }
    _selectedProcess->logItems.push_back(itemName);
}

void SettingsModel::AddSplitterLogging(const string& itemName) {
    assert(_selectedSplitter);
    if (std::find(_selectedSplitter->logItems.begin(), _selectedSplitter->logItems.end(), itemName) !=
        _selectedSplitter->logItems.end()) {
        return;
    }
    _selectedSplitter->logItems.push_back(itemName);
}

void SettingsModel::GeneratePrecipitationSplitters(bool withSnow, const string& splitterType) {
    assert(_selectedStructure);

    if (withSnow) {
        // Rain/snow splitter
        AddHydroUnitSplitter("snow_rain_transition", splitterType);
        AddSplitterForcing("precipitation");
        AddSplitterForcing("temperature");
        AddSplitterOutput("rain_splitter");
        AddSplitterOutput("snow_splitter", ContentType::Snow);
        if (splitterType == "snow_rain:threshold") {
            AddSplitterParameter("threshold", 0.0f);
        } else if (splitterType == "snow_rain:cemaneige") {
            AddSplitterForcing("temperature_min");
            AddSplitterForcing("temperature_max");
        } else {
            AddSplitterParameter("transition_start", 0.0f);
            AddSplitterParameter("transition_end", 2.0f);
        }

        // Optional precipitation correction factors (HBV RFCF/SFCF); 1.0 = no correction
        AddSplitterParameter("rain_correction_factor", 1.0f);
        AddSplitterParameter("snow_correction_factor", 1.0f);

        // Splitter to land covers
        AddHydroUnitSplitter("snow_splitter", "multi_fluxes");
        AddHydroUnitSplitter("rain_splitter", "multi_fluxes");
    } else {
        // Rain splitter (connection to forcing)
        AddHydroUnitSplitter("rain", "rain");
        AddSplitterForcing("precipitation");
        AddSplitterOutput("rain_splitter");

        // Optional precipitation correction factor; 1.0 = no correction
        AddSplitterParameter("rain_correction_factor", 1.0f);

        // Splitter to land covers
        AddHydroUnitSplitter("rain_splitter", "multi_fluxes");
    }
}

void SettingsModel::GenerateSnowpacks(const string& snowMeltProcess) {
    assert(_selectedStructure);

    for (int brickSettingsIndex : _selectedStructure->landCoverBricks) {
        const BrickSettings& brickSettings = _selectedStructure->hydroUnitBricks[brickSettingsIndex];
        string brickName = brickSettings.name;  // Store the name before potential reallocation
        SelectHydroUnitSplitter("snow_splitter");
        AddSplitterOutput(brickName + "_snowpack", ContentType::Snow);
        AddSurfaceComponentBrick(brickName + "_snowpack", "snowpack");
        SetSurfaceComponentParent(brickName);

        AddBrickProcess("melt", snowMeltProcess, brickName);
    }
}

void SettingsModel::AddSnowIceTransformation(const string& transformationProcess) {
    assert(_selectedStructure);

    for (int brickSettingsIndex : _selectedStructure->landCoverBricks) {
        const BrickSettings& brickSettings = _selectedStructure->hydroUnitBricks[brickSettingsIndex];
        SelectHydroUnitBrickByName(brickSettings.name + "_snowpack");

        if (brickSettings.type == "glacier") {
            AddBrickProcess("snow_ice_transfo", transformationProcess, brickSettings.name + ":ice");
        }
    }
}

void SettingsModel::AddSnowRedistribution(const string& redistributionProcess, bool skipGlaciers,
                                          bool moveLiquidWater) {
    assert(_selectedStructure);

    for (int brickSettingsIndex : _selectedStructure->landCoverBricks) {
        const BrickSettings& brickSettings = _selectedStructure->hydroUnitBricks[brickSettingsIndex];
        if (skipGlaciers && brickSettings.type == "glacier") {
            continue;  // Skip glaciers for redistribution
        }
        SelectHydroUnitBrickByName(brickSettings.name + "_snowpack");
        AddBrickProcess("snow_redistribution", redistributionProcess, "lateral:snow");
        SetProcessOutputsAsInstantaneous();
        if (moveLiquidWater) {
            // The liquid water held in the snowpack moves with its snow, to the liquid water of the receiving
            // snowpacks. Declared after the snow transport, whose rates of the step it reads.
            AddBrickProcess("snow_redistribution_liquid_water", "transport:snow_liquid_water", "lateral:water");
            SetProcessOutputsAsInstantaneous();
        }
    }
}

void SettingsModel::AddSnowpackRefreezing(const string& refreezingProcess) {
    assert(_selectedStructure);

    for (int brickSettingsIndex : _selectedStructure->landCoverBricks) {
        const BrickSettings& brickSettings = _selectedStructure->hydroUnitBricks[brickSettingsIndex];
        string snowpackName = brickSettings.name + "_snowpack";
        SelectHydroUnitBrickByName(snowpackName);

        // The refreezing process lives on the snowpack water container and sends
        // the refrozen water back to the snow container of the same brick. The
        // output is instantaneous (as the melt) so the transfer is fully booked
        // within the time step (a regular flux would leave the amount in flight
        // until the next step).
        AddBrickProcess("refreeze", refreezingProcess, snowpackName + ":snow");
        SetProcessOutputsAsInstantaneous();
    }
}

void SettingsModel::AddSnowpackSublimation(const string& sublimationProcess) {
    assert(_selectedStructure);

    for (int brickSettingsIndex : _selectedStructure->landCoverBricks) {
        const BrickSettings& brickSettings = _selectedStructure->hydroUnitBricks[brickSettingsIndex];
        SelectHydroUnitBrickByName(brickSettings.name + "_snowpack");

        // The sublimation process lives on the snowpack snow container and removes
        // snow directly to the atmosphere. As an atmosphere-bound process (like ET),
        // it needs no target: the model builder attaches a FluxToAtmosphere to it.
        AddBrickProcess("sublimation", sublimationProcess);

        // PREVAH serves the snow evaporation sequentially BEFORE melt. Snowpacks
        // are direct-pass bricks (no solver): their processes are evaluated and
        // applied in declaration order, so the sublimation must be declared first
        // to get the full potential rate on days the melt demand alone would
        // drain the pack.
        if (sublimationProcess == "sublimation:prevah") {
            auto& processes = _selectedBrick->processes;
            std::rotate(processes.begin(), processes.end() - 1, processes.end());
            _selectedProcess = &processes[0];
        }
    }
}

void SettingsModel::GenerateSnowpacksWithWaterRetention(const string& snowMeltProcess, const string& outflowProcess,
                                                        bool rainToSnowpack) {
    assert(_selectedStructure);

    for (int brickSettingsIndex : _selectedStructure->landCoverBricks) {
        const BrickSettings& brickSettings = _selectedStructure->hydroUnitBricks[brickSettingsIndex];
        string brickName = brickSettings.name;  // Store the name before potential reallocation
        SelectHydroUnitSplitter("snow_splitter");
        AddSplitterOutput(brickName + "_snowpack", ContentType::Snow);
        AddSurfaceComponentBrick(brickName + "_snowpack", "snowpack");
        SetSurfaceComponentParent(brickName);

        AddBrickProcess("melt", snowMeltProcess);
        OutputProcessToSameBrick();

        AddBrickProcess("meltwater", outflowProcess);
        AddProcessOutput(brickName);

        if (rainToSnowpack) {
            // Route the rain to the snowpack liquid water storage instead of the land cover.
            // The outflow process releases the excess over the holding capacity to the land
            // cover (everything, when there is no snow). A cover with a canopy has already
            // redirected its rain to the canopy (whose throughfall reaches the snowpack), so
            // only the covers still feeding the cover directly are redirected here.
            SelectHydroUnitSplitter("rain_splitter");
            ChangeSplitterOutputTargetIfFound(brickName, brickName + "_snowpack");
        }
    }
}

int SettingsModel::AddStructure() {
    int newId = 1;
    for (const auto& modelStructure : _modelStructures) {
        newId = std::max(newId, modelStructure.id + 1);
    }

    ModelStructure structure;
    structure.id = newId;
    _modelStructures.push_back(structure);
    _selectedStructure = &_modelStructures.back();
    _selectedBrick = nullptr;
    _selectedProcess = nullptr;
    _selectedSplitter = nullptr;

    return newId;
}

bool SettingsModel::SelectStructure(int id) {
    for (auto& modelStructure : _modelStructures) {
        if (modelStructure.id == id) {
            _selectedStructure = &modelStructure;
            if (_selectedStructure->hydroUnitBricks.empty()) {
                _selectedBrick = nullptr;
            } else {
                _selectedBrick = &_selectedStructure->hydroUnitBricks[0];
            }
            return true;
        }
    }

    return false;
}

void SettingsModel::SelectHydroUnitBrick(int index) {
    assert(_selectedStructure);

    _selectedBrick = &_selectedStructure->hydroUnitBricks[index];
    _selectedProcess = nullptr;
}

void SettingsModel::SelectSubbasinBrick(int index) {
    assert(_selectedStructure);

    _selectedBrick = &_selectedStructure->subbasinBricks[index];
    _selectedProcess = nullptr;
}

bool SettingsModel::SelectHydroUnitBrickIfFound(const string& name) {
    assert(_selectedStructure);
    for (auto& brick : _selectedStructure->hydroUnitBricks) {
        if (brick.name == name) {
            _selectedBrick = &brick;
            _selectedProcess = nullptr;
            return true;
        }
    }

    return false;
}

bool SettingsModel::SelectSubbasinBrickIfFound(const string& name) {
    assert(_selectedStructure);
    for (auto& brick : _selectedStructure->subbasinBricks) {
        if (brick.name == name) {
            _selectedBrick = &brick;
            _selectedProcess = nullptr;
            return true;
        }
    }

    return false;
}

void SettingsModel::SelectHydroUnitBrick(const string& name) {
    if (!SelectHydroUnitBrickIfFound(name)) {
        throw ModelConfigError(std::format("The hydro unit brick '{}' was not found", name));
    }
    _selectedProcess = nullptr;
}

void SettingsModel::SelectHydroUnitBrickByName(const string& name) {
    SelectHydroUnitBrick(name);
}

void SettingsModel::SelectSubbasinBrick(const string& name) {
    if (!SelectSubbasinBrickIfFound(name)) {
        throw ModelConfigError(std::format("The subbasin brick '{}' was not found", name));
    }
    _selectedProcess = nullptr;
}

void SettingsModel::SelectProcess(int index) {
    assert(_selectedBrick);
    assert(!_selectedBrick->processes.empty());

    _selectedProcess = &_selectedBrick->processes[index];
}

void SettingsModel::SelectProcess(const string& name) {
    assert(_selectedBrick);
    for (auto& process : _selectedBrick->processes) {
        if (process.name == name) {
            _selectedProcess = &process;
            return;
        }
    }

    throw ModelConfigError(std::format("The process '{}' was not found.", name));
}

void SettingsModel::SelectProcessWithParameter(const string& name) {
    assert(_selectedBrick);
    for (auto& process : _selectedBrick->processes) {
        for (auto& parameter : process.parameters) {
            if (parameter.GetName() == name) {
                _selectedProcess = &process;
                return;
            }
        }
    }

    throw ModelConfigError(std::format("The parameter '{}' was not found.", name));
}

void SettingsModel::SelectHydroUnitSplitter(int index) {
    assert(_selectedStructure);

    _selectedSplitter = &_selectedStructure->hydroUnitSplitters[index];
}

void SettingsModel::SelectSubbasinSplitter(int index) {
    assert(_selectedStructure);

    _selectedSplitter = &_selectedStructure->subbasinSplitters[index];
}

bool SettingsModel::SelectHydroUnitSplitterIfFound(const string& name) {
    assert(_selectedStructure);
    for (auto& splitter : _selectedStructure->hydroUnitSplitters) {
        if (splitter.name == name) {
            _selectedSplitter = &splitter;
            return true;
        }
    }

    return false;
}

bool SettingsModel::SelectSubbasinSplitterIfFound(const string& name) {
    assert(_selectedStructure);
    for (auto& splitter : _selectedStructure->subbasinSplitters) {
        if (splitter.name == name) {
            _selectedSplitter = &splitter;
            return true;
        }
    }

    return false;
}

void SettingsModel::SelectHydroUnitSplitter(const string& name) {
    if (!SelectHydroUnitSplitterIfFound(name)) {
        throw ModelConfigError(std::format("The hydro unit splitter '{}' was not found", name));
    }
}

void SettingsModel::SelectSubbasinSplitter(const string& name) {
    if (!SelectSubbasinSplitterIfFound(name)) {
        throw ModelConfigError(std::format("The subbasin splitter '{}' was not found", name));
    }
}

vecStr SettingsModel::GetHydroUnitLogLabels() const {
    assert(_selectedStructure);

    // Union of the hydro-unit log labels across all structure variants, in
    // first-seen order. Labels shared by several structures (e.g. the common
    // subsurface) appear once; a unit that lacks a label simply logs NaN for it.
    vecStr logNames;
    std::set<string> seen;
    auto add = [&logNames, &seen](const string& name) {
        if (seen.insert(name).second) {
            logNames.push_back(name);
        }
    };

    for (auto& modelStructure : _modelStructures) {
        for (auto& brick : modelStructure.hydroUnitBricks) {
            for (const auto& label : brick.logItems) {
                add(brick.name + ":" + label);
            }
            for (auto& process : brick.processes) {
                for (const auto& label : process.logItems) {
                    add(brick.name + ":" + process.name + ":" + label);
                }
            }
        }
        for (auto& splitter : modelStructure.hydroUnitSplitters) {
            for (const auto& label : splitter.logItems) {
                add(splitter.name + ":" + label);
            }
        }
    }

    return logNames;
}

vecStr SettingsModel::GetLandCoverBricksNames() const {
    assert(_selectedStructure);

    // Union of the land-cover brick names across all structure variants
    // (first-seen order), so fraction logging covers every land cover.
    vecStr names;
    std::set<string> seen;
    for (auto& modelStructure : _modelStructures) {
        for (int index : modelStructure.landCoverBricks) {
            const string& name = modelStructure.hydroUnitBricks[index].name;
            if (seen.insert(name).second) {
                names.push_back(name);
            }
        }
    }

    return names;
}

vecStr SettingsModel::GetSelectedStructureLandCoverNames() const {
    assert(_selectedStructure);

    vecStr names;
    for (int index : _selectedStructure->landCoverBricks) {
        names.push_back(_selectedStructure->hydroUnitBricks[index].name);
    }

    return names;
}

vecStr SettingsModel::GetSubbasinLogLabels() const {
    assert(_selectedStructure);

    // Union of the subbasin log labels across structure variants (first-seen
    // order). The subbasin is catchment-level and normally shared, so this is
    // typically a single structure's worth of labels.
    vecStr logNames;
    std::set<string> seen;
    auto add = [&logNames, &seen](const string& name) {
        if (seen.insert(name).second) {
            logNames.push_back(name);
        }
    };

    for (auto& modelStructure : _modelStructures) {
        for (auto& brick : modelStructure.subbasinBricks) {
            for (const auto& label : brick.logItems) {
                add(brick.name + ":" + label);
            }
            for (auto& process : brick.processes) {
                for (const auto& label : process.logItems) {
                    add(brick.name + ":" + process.name + ":" + label);
                }
            }
        }
        for (auto& splitter : modelStructure.subbasinSplitters) {
            for (const auto& label : splitter.logItems) {
                add(splitter.name + ":" + label);
            }
        }
        for (const auto& label : modelStructure.logItems) {
            add(label);
        }
    }

    return logNames;
}

vecStr SettingsModel::GetSubbasinGenericLogLabels() const {
    assert(_selectedStructure);

    vecStr logNames;

    for (const auto& label : _selectedStructure->logItems) {
        logNames.push_back(label);
    }

    return logNames;
}

bool SettingsModel::SetParameterValue(const string& component, const string& name, float value) {
    // Check if the parameter should be set for multiple components
    if (component.find(',') != string::npos) {
        vecStr components;
        {
            std::istringstream _ss(component);
            string _tok;
            while (std::getline(_ss, _tok, ',')) {
                _tok.erase(0, _tok.find_first_not_of(" "));
                _tok.erase(_tok.find_last_not_of(" ") + 1);
                if (!_tok.empty()) components.push_back(_tok);
            }
        }
        for (const auto& componentItem : components) {
            if (!SetParameterValue(componentItem, name, value)) {
                LogError("Fail to set the parameter '{}' for the component '{}'.", name, componentItem);
                return false;
            }
        }
        return true;
    }

    // The channel routing parameters are model-wide (not part of a structure variant).
    if (component == "channel") {
        for (auto& parameter : _channelRouting.parameters) {
            if (parameter.GetName() == name) {
                parameter.SetValue(value);
                return true;
            }
        }
    }

    // Apply to every structure variant that contains the component (a parameter may
    // live in several variants, e.g. the shared subsurface, or in only one, e.g. a
    // glacier brick present only in the glacier variant).
    int previousId = _selectedStructure->id;
    bool foundAny = false;
    for (auto& modelStructure : _modelStructures) {
        _selectedStructure = &modelStructure;
        _selectedBrick = nullptr;
        _selectedProcess = nullptr;
        _selectedSplitter = nullptr;
        if (SetParameterValueInSelectedStructure(component, name, value)) {
            foundAny = true;
        }
    }
    SelectStructure(previousId);

    if (!foundAny) {
        LogError("Cannot find the component '{}'.", component);
    }

    return foundAny;
}

bool SettingsModel::SetParameterValueInSelectedStructure(const string& component, const string& name, float value) {
    // Get target object
    if (SelectHydroUnitBrickIfFound(component) || SelectSubbasinBrickIfFound(component)) {
        if (BrickHasParameter(name)) {
            SetBrickParameterValue(name, value);
        } else {
            SelectProcessWithParameter(name);
            SetProcessParameterValue(name, value);
        }
        return true;
    } else if (SelectHydroUnitSplitterIfFound(component) || SelectSubbasinSplitterIfFound(component)) {
        SetSplitterParameterValue(name, value);
        return true;
    } else if (component.find("type:") != string::npos) {
        string type = component.substr(component.find(':') + 1);

        // 'type:land_cover' is a meta-type matching every land-cover brick (generic
        // land covers and glaciers), so a parameter can be set for all land covers
        // at once regardless of their specific type. Otherwise the exact type string
        // is matched.
        auto typeMatches = [&type](const string& brickType) {
            if (brickType == type) {
                return true;
            }
            if (type == "land_cover") {
                BrickType bt = BrickTypeFromString(brickType);
                return bt == BrickType::GenericLandCover || bt == BrickType::Glacier;
            }
            return false;
        };

        // Set the parameter for all matching bricks - hydro units
        for (auto& brick : _selectedStructure->hydroUnitBricks) {
            if (typeMatches(brick.type)) {
                SelectHydroUnitBrick(brick.name);
                if (BrickHasParameter(name)) {
                    SetBrickParameterValue(name, value);
                } else {
                    SelectProcessWithParameter(name);
                    SetProcessParameterValue(name, value);
                }
            }
        }

        // Set the parameter for all matching bricks - subbasins
        for (auto& brick : _selectedStructure->subbasinBricks) {
            if (typeMatches(brick.type)) {
                SelectHydroUnitBrick(brick.name);
                if (BrickHasParameter(name)) {
                    SetBrickParameterValue(name, value);
                } else {
                    SelectProcessWithParameter(name);
                    SetProcessParameterValue(name, value);
                }
            }
        }

    } else {
        // Not found in this structure variant (the caller tries every variant and
        // logs once if none match).
        return false;
    }

    return true;
}

Parameter* SettingsModel::FindParameterInSelectedStructure(const string& component, const string& name) {
    if (SelectHydroUnitBrickIfFound(component) || SelectSubbasinBrickIfFound(component)) {
        for (auto& parameter : _selectedBrick->parameters) {
            if (parameter.GetName() == name) {
                return &parameter;
            }
        }
        for (auto& process : _selectedBrick->processes) {
            for (auto& parameter : process.parameters) {
                if (parameter.GetName() == name) {
                    return &parameter;
                }
            }
        }
        return nullptr;
    }

    if (SelectHydroUnitSplitterIfFound(component) || SelectSubbasinSplitterIfFound(component)) {
        for (auto& parameter : _selectedSplitter->parameters) {
            if (parameter.GetName() == name) {
                return &parameter;
            }
        }
        return nullptr;
    }

    return nullptr;
}

bool SettingsModel::SetParameterMonthlyValues(const string& component, const string& name, const vecFloat& values) {
    if (values.size() != 12) {
        LogError("Monthly values for parameter '{}' must have 12 entries (got {}).", name, values.size());
        return false;
    }

    // Apply the same monthly values to each component of a comma-separated list.
    if (component.find(',') != string::npos) {
        std::istringstream ss(component);
        string tok;
        while (std::getline(ss, tok, ',')) {
            tok.erase(0, tok.find_first_not_of(" "));
            tok.erase(tok.find_last_not_of(" ") + 1);
            if (tok.empty()) {
                continue;
            }
            if (!SetParameterMonthlyValues(tok, name, values)) {
                LogError("Fail to set the monthly parameter '{}' for the component '{}'.", name, tok);
                return false;
            }
        }
        return true;
    }

    // Annual mean as the scalar baseline (used before the first month update).
    float mean = 0.0f;
    for (float v : values) {
        mean += v;
    }
    mean /= 12.0f;

    ParameterModifier modifier(ParameterModifierType::Monthly);
    if (!modifier.SetMonthlyValues(values)) {
        return false;
    }

    // Apply to every structure variant that contains the component.
    int previousId = _selectedStructure->id;
    bool foundAny = false;
    for (auto& modelStructure : _modelStructures) {
        _selectedStructure = &modelStructure;
        _selectedBrick = nullptr;
        _selectedProcess = nullptr;
        _selectedSplitter = nullptr;
        Parameter* parameter = FindParameterInSelectedStructure(component, name);
        if (parameter != nullptr) {
            parameter->SetValue(mean);
            parameter->SetModifier(modifier);
            foundAny = true;
        }
    }
    SelectStructure(previousId);

    if (!foundAny) {
        LogError("Cannot find the component '{}' for the monthly parameter '{}'.", component, name);
    }

    return foundAny;
}

void SettingsModel::SetParameterSpatialFromProperty(const string& component, const string& name,
                                                    const string& property) {
    // A comma-separated component list binds the same property on several components.
    if (component.find(',') != string::npos) {
        std::istringstream ss(component);
        string tok;
        while (std::getline(ss, tok, ',')) {
            tok.erase(0, tok.find_first_not_of(" "));
            tok.erase(tok.find_last_not_of(" ") + 1);
            if (!tok.empty()) {
                _spatialParameterBindings[{tok, name}] = property;
            }
        }
        return;
    }

    _spatialParameterBindings[{component, name}] = property;
}

void SettingsModel::SetParameterSpatialMonthlyFromProperties(const string& component, const string& name,
                                                             const vecStr& properties) {
    if (properties.size() != 12) {
        throw ModelConfigError(
            std::format("The parameter '{}' needs 12 monthly properties (got {}).", name, properties.size()));
    }

    // A comma-separated component list binds the same properties on several components.
    if (component.find(',') != string::npos) {
        std::istringstream ss(component);
        string tok;
        while (std::getline(ss, tok, ',')) {
            tok.erase(0, tok.find_first_not_of(" "));
            tok.erase(tok.find_last_not_of(" ") + 1);
            if (!tok.empty()) {
                _spatialMonthlyParameterBindings[{tok, name}] = properties;
            }
        }
        return;
    }

    _spatialMonthlyParameterBindings[{component, name}] = properties;
}

vector<Parameter*> SettingsModel::GetParametersWithModifier() {
    vector<Parameter*> result;

    auto collectBricks = [&result](vector<BrickSettings>& bricks) {
        for (auto& brick : bricks) {
            for (auto& parameter : brick.parameters) {
                if (parameter.HasModifier()) {
                    result.push_back(&parameter);
                }
            }
            for (auto& process : brick.processes) {
                for (auto& parameter : process.parameters) {
                    if (parameter.HasModifier()) {
                        result.push_back(&parameter);
                    }
                }
            }
        }
    };

    auto collectSplitters = [&result](vector<SplitterSettings>& splitters) {
        for (auto& splitter : splitters) {
            for (auto& parameter : splitter.parameters) {
                if (parameter.HasModifier()) {
                    result.push_back(&parameter);
                }
            }
        }
    };

    for (auto& modelStructure : _modelStructures) {
        collectBricks(modelStructure.hydroUnitBricks);
        collectBricks(modelStructure.subbasinBricks);
        collectSplitters(modelStructure.hydroUnitSplitters);
        collectSplitters(modelStructure.subbasinSplitters);
    }

    return result;
}

bool SettingsModel::LogAll(const YAML::Node& settings) {
    if (settings["logger"]) {
        string target = settings["logger"].as<string>();
        if (target == "all") {
            return true;
        } else {
            return false;
        }
    }

    return true;
}

bool SettingsModel::IsValid() const {
    // Check that solver is configured
    if (_solver.name.empty()) {
        LogError("SettingsModel: Solver not configured.");
        return false;
    }

    // Check that timer is configured
    if (_timer.start.empty() || _timer.end.empty()) {
        LogError("SettingsModel: Timer start or end date not set.");
        return false;
    }

    if (_timer.timeStep <= 0) {
        LogError("SettingsModel: Time step must be positive.");
        return false;
    }

    // Check that at least one structure exists
    if (_modelStructures.empty()) {
        LogError("SettingsModel: No structures defined.");
        return false;
    }

    return true;
}

void SettingsModel::Validate() const {
    if (!IsValid()) {
        string msg = std::format("SettingsModel validation failed. Solver: '{}', Start: '{}', End: '{}', TimeStep: {}",
                                 _solver.name, _timer.start, _timer.end, _timer.timeStep);
        throw ModelConfigError(msg);
    }
}
