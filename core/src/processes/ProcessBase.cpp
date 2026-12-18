#include "ProcessBase.h"

#include <functional>
#include <unordered_map>
#include <vector>

#include "Brick.h"
#include "Glacier.h"
#include "HydroUnit.h"
#include "ProcessCapillaryHBV.h"
#include "ProcessETExponential.h"
#include "ProcessETGR4J.h"
#include "ProcessETHBV.h"
#include "ProcessETLinear.h"
#include "ProcessETOpenWater.h"
#include "ProcessETOpenWaterPrevah.h"
#include "ProcessETPowerLaw.h"
#include "ProcessETPrevah.h"
#include "ProcessETSocont.h"
#include "ProcessETWetSurfacePrevah.h"
#include "ProcessInfiltrationGR4J.h"
#include "ProcessInfiltrationHBV.h"
#include "ProcessInfiltrationSocont.h"
#include "ProcessInterceptionGR4J.h"
#include "ProcessInterceptionMenzel.h"
#include "ProcessLateralSnowLiquidWater.h"
#include "ProcessLateralSnowRedistributionFrey.h"
#include "ProcessLateralSnowSlide.h"
#include "ProcessLateralSnowWflow.h"
#include "ProcessMeltCemaNeige.h"
#include "ProcessMeltDegreeDay.h"
#include "ProcessMeltDegreeDayAspect.h"
#include "ProcessMeltDegreeDaySeasonal.h"
#include "ProcessMeltTemperatureIndex.h"
#include "ProcessOutflowDirect.h"
#include "ProcessOutflowLinear.h"
#include "ProcessOutflowLinearThreshold.h"
#include "ProcessOutflowOverflow.h"
#include "ProcessOutflowPowerLaw.h"
#include "ProcessOutflowRest.h"
#include "ProcessOutflowSlowcomp.h"
#include "ProcessOutflowSnowHolding.h"
#include "ProcessOutflowSnowHoldingPrevah.h"
#include "ProcessOutflowSplit.h"
#include "ProcessOutflowThreshold.h"
#include "ProcessPercolationConstant.h"
#include "ProcessPercolationGR4J.h"
#include "ProcessPercolationPowerLaw.h"
#include "ProcessPercolationPrevah.h"
#include "ProcessProductionGR4J.h"
#include "ProcessRefreezeDegreeDay.h"
#include "ProcessRefreezeSeasonal.h"
#include "ProcessRoutingDelay.h"
#include "ProcessRoutingGR4J.h"
#include "ProcessRoutingGR6J.h"
#include "ProcessRoutingHBV.h"
#include "ProcessRunoffHBV.h"
#include "ProcessRunoffSocont.h"
#include "ProcessSublimationConstant.h"
#include "ProcessSublimationPET.h"
#include "ProcessSublimationPrevah.h"
#include "ProcessTransformSnowToIceConstant.h"
#include "ProcessTransformSnowToIceSwat.h"
#include "Snowpack.h"
#include "TimeMachine.h"
#include "WaterContainer.h"

Process::Process(WaterContainer* container)
    : _container(container) {}

namespace {

struct ProcessEntry {
    std::function<std::unique_ptr<Process>(Brick*)> create;
    std::function<void(SettingsModel*)> registerFn;
};

// Maps deprecated/short aliases to their canonical process type name.
const std::unordered_map<string, string>& GetProcessAliases() {
    static const std::unordered_map<string, string> aliases = {
        {"outflow:percolation", "percolation:constant"},
        {"overflow", "outflow:overflow"},
        {"transform:snow_ice_constant", "transformation:snow_ice_constant"},
        {"transform:snow_ice_swat", "transformation:snow_ice_swat"},
    };
    return aliases;
}

const string& ResolveAlias(const string& type) {
    const auto& aliases = GetProcessAliases();
    auto it = aliases.find(type);
    return it != aliases.end() ? it->second : type;
}

// clang-format off
const std::unordered_map<string, ProcessEntry>& GetProcessRegistry() {
    static const std::unordered_map<string, ProcessEntry> registry = {

        {"outflow:linear", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowLinear>(b->GetWaterContainer());
            },
            &ProcessOutflowLinear::RegisterProcessSettings
        }},

        {"outflow:power_law", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowPowerLaw>(b->GetWaterContainer());
            },
            &ProcessOutflowPowerLaw::RegisterProcessSettings
        }},

        {"percolation:constant", {
            [](Brick* b) {
                return std::make_unique<ProcessPercolationConstant>(b->GetWaterContainer());
            },
            &ProcessPercolationConstant::RegisterProcessSettings
        }},

        {"percolation:power_law", {
            [](Brick* b) {
                return std::make_unique<ProcessPercolationPowerLaw>(b->GetWaterContainer());
            },
            &ProcessPercolationPowerLaw::RegisterProcessSettings
        }},

        {"percolation:gr4j", {
            [](Brick* b) {
                return std::make_unique<ProcessPercolationGR4J>(b->GetWaterContainer());
            },
            &ProcessPercolationGR4J::RegisterProcessSettings
        }},

        {"percolation:prevah", {
            [](Brick* b) {
                return std::make_unique<ProcessPercolationPrevah>(b->GetWaterContainer());
            },
            &ProcessPercolationPrevah::RegisterProcessSettings
        }},

        {"outflow:direct", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowDirect>(b->GetWaterContainer());
            },
            &ProcessOutflowDirect::RegisterProcessSettings
        }},

        {"outflow:rest", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowRest>(b->GetWaterContainer());
            },
            &ProcessOutflowRest::RegisterProcessSettings
        }},

        {"outflow:slowcomp", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowSlowcomp>(b->GetWaterContainer());
            },
            &ProcessOutflowSlowcomp::RegisterProcessSettings
        }},

        {"outflow:overflow", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowOverflow>(b->GetWaterContainer());
            },
            &ProcessOutflowOverflow::RegisterProcessSettings
        }},

        {"runoff:socont", {
            [](Brick* b) {
                return std::make_unique<ProcessRunoffSocont>(b->GetWaterContainer());
            },
            &ProcessRunoffSocont::RegisterProcessSettings
        }},

        {"infiltration:socont", {
            [](Brick* b) {
                return std::make_unique<ProcessInfiltrationSocont>(b->GetWaterContainer());
            },
            &ProcessInfiltrationSocont::RegisterProcessSettings
        }},

        {"infiltration:gr4j", {
            [](Brick* b) {
                return std::make_unique<ProcessInfiltrationGR4J>(b->GetWaterContainer());
            },
            &ProcessInfiltrationGR4J::RegisterProcessSettings
        }},

        {"infiltration:hbv", {
            [](Brick* b) {
                return std::make_unique<ProcessInfiltrationHBV>(b->GetWaterContainer());
            },
            &ProcessInfiltrationHBV::RegisterProcessSettings
        }},

        {"runoff:hbv", {
            [](Brick* b) {
                return std::make_unique<ProcessRunoffHBV>(b->GetWaterContainer());
            },
            &ProcessRunoffHBV::RegisterProcessSettings
        }},

        {"capillary:hbv", {
            [](Brick* b) {
                return std::make_unique<ProcessCapillaryHBV>(b->GetWaterContainer());
            },
            &ProcessCapillaryHBV::RegisterProcessSettings
        }},

        {"routing:hbv", {
            [](Brick* b) {
                return std::make_unique<ProcessRoutingHBV>(b->GetWaterContainer());
            },
            &ProcessRoutingHBV::RegisterProcessSettings
        }},

        {"routing:delay", {
            [](Brick* b) {
                return std::make_unique<ProcessRoutingDelay>(b->GetWaterContainer());
            },
            &ProcessRoutingDelay::RegisterProcessSettings
        }},

        {"outflow:snow_holding", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowSnowHolding>(b->GetWaterContainer());
            },
            &ProcessOutflowSnowHolding::RegisterProcessSettings
        }},

        {"outflow:snow_holding_prevah", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowSnowHoldingPrevah>(b->GetWaterContainer());
            },
            &ProcessOutflowSnowHoldingPrevah::RegisterProcessSettings
        }},

        {"outflow:threshold", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowThreshold>(b->GetWaterContainer());
            },
            &ProcessOutflowThreshold::RegisterProcessSettings
        }},

        {"outflow:linear_threshold", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowLinearThreshold>(b->GetWaterContainer());
            },
            &ProcessOutflowLinearThreshold::RegisterProcessSettings
        }},

        {"outflow:split", {
            [](Brick* b) {
                return std::make_unique<ProcessOutflowSplit>(b->GetWaterContainer());
            },
            &ProcessOutflowSplit::RegisterProcessSettings
        }},

        {"refreeze:degree_day", {
            [](Brick* b) {
                return std::make_unique<ProcessRefreezeDegreeDay>(b->GetWaterContainer());
            },
            &ProcessRefreezeDegreeDay::RegisterProcessSettings
        }},

        {"refreeze:degree_day_seasonal", {
            [](Brick* b) {
                return std::make_unique<ProcessRefreezeSeasonal>(b->GetWaterContainer());
            },
            &ProcessRefreezeSeasonal::RegisterProcessSettings
        }},

        {"production:gr4j", {
            [](Brick* b) {
                return std::make_unique<ProcessProductionGR4J>(b->GetWaterContainer());
            },
            &ProcessProductionGR4J::RegisterProcessSettings
        }},

        {"et:socont", {
            [](Brick* b) {
                return std::make_unique<ProcessETSocont>(b->GetWaterContainer());
            },
            &ProcessETSocont::RegisterProcessSettings
        }},

        {"et:gr4j", {
            [](Brick* b) {
                return std::make_unique<ProcessETGR4J>(b->GetWaterContainer());
            },
            &ProcessETGR4J::RegisterProcessSettings
        }},

        {"et:hbv", {
            [](Brick* b) {
                return std::make_unique<ProcessETHBV>(b->GetWaterContainer());
            },
            &ProcessETHBV::RegisterProcessSettings
        }},

        {"et:prevah", {
            [](Brick* b) {
                return std::make_unique<ProcessETPrevah>(b->GetWaterContainer());
            },
            &ProcessETPrevah::RegisterProcessSettings
        }},

        {"et:open_water", {
            [](Brick* b) {
                return std::make_unique<ProcessETOpenWater>(b->GetWaterContainer());
            },
            &ProcessETOpenWater::RegisterProcessSettings
        }},

        {"et:open_water_prevah", {
            [](Brick* b) {
                return std::make_unique<ProcessETOpenWaterPrevah>(b->GetWaterContainer());
            },
            &ProcessETOpenWaterPrevah::RegisterProcessSettings
        }},

        {"et:wet_surface_prevah", {
            [](Brick* b) {
                return std::make_unique<ProcessETWetSurfacePrevah>(b->GetWaterContainer());
            },
            &ProcessETOpenWaterPrevah::RegisterProcessSettings
        }},

        {"et:linear", {
            [](Brick* b) {
                return std::make_unique<ProcessETLinear>(b->GetWaterContainer());
            },
            &ProcessETLinear::RegisterProcessSettings
        }},

        {"et:power_law", {
            [](Brick* b) {
                return std::make_unique<ProcessETPowerLaw>(b->GetWaterContainer());
            },
            &ProcessETPowerLaw::RegisterProcessSettings
        }},

        {"et:exponential", {
            [](Brick* b) {
                return std::make_unique<ProcessETExponential>(b->GetWaterContainer());
            },
            &ProcessETExponential::RegisterProcessSettings
        }},

        {"melt:degree_day", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessMeltDegreeDay>(dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                if (b->GetCategory() == BrickCategory::Glacier) {
                    return std::make_unique<ProcessMeltDegreeDay>(dynamic_cast<Glacier*>(b)->GetIceContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply melting processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessMeltDegreeDay::RegisterProcessSettings
        }},

        {"melt:degree_day_aspect", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessMeltDegreeDayAspect>(dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                if (b->GetCategory() == BrickCategory::Glacier) {
                    return std::make_unique<ProcessMeltDegreeDayAspect>(dynamic_cast<Glacier*>(b)->GetIceContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply melting processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessMeltDegreeDayAspect::RegisterProcessSettings
        }},

        {"melt:degree_day_seasonal", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessMeltDegreeDaySeasonal>(
                        dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                if (b->GetCategory() == BrickCategory::Glacier) {
                    return std::make_unique<ProcessMeltDegreeDaySeasonal>(
                        dynamic_cast<Glacier*>(b)->GetIceContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply melting processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessMeltDegreeDaySeasonal::RegisterProcessSettings
        }},

        {"melt:temperature_index", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessMeltTemperatureIndex>(dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                if (b->GetCategory() == BrickCategory::Glacier) {
                    return std::make_unique<ProcessMeltTemperatureIndex>(dynamic_cast<Glacier*>(b)->GetIceContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply melting processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessMeltTemperatureIndex::RegisterProcessSettings
        }},

        {"melt:cemaneige", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessMeltCemaNeige>(dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply melt:cemaneige to unsupported brick: {}", b->GetName()));
            },
            &ProcessMeltCemaNeige::RegisterProcessSettings
        }},

        {"sublimation:constant", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessSublimationConstant>(
                        dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply sublimation processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessSublimationConstant::RegisterProcessSettings
        }},

        {"sublimation:pet", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessSublimationPET>(dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply sublimation processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessSublimationPET::RegisterProcessSettings
        }},

        {"sublimation:prevah", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessSublimationPrevah>(dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply sublimation processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessSublimationPrevah::RegisterProcessSettings
        }},

        {"transformation:snow_ice_constant", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessTransformSnowToIceConstant>(
                        dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                throw ModelConfigError(std::format(
                    "Trying to apply transformation processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessTransformSnowToIceConstant::RegisterProcessSettings
        }},

        {"transformation:snow_ice_swat", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessTransformSnowToIceSwat>(
                        dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                throw ModelConfigError(std::format(
                    "Trying to apply transformation processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessTransformSnowToIceSwat::RegisterProcessSettings
        }},

        {"transport:snow_slide", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessLateralSnowSlide>(dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply transport processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessLateralSnowSlide::RegisterProcessSettings
        }},

        {"transport:snow_wflow", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessLateralSnowWflow>(dynamic_cast<Snowpack*>(b)->GetSnowContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply transport processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessLateralSnowWflow::RegisterProcessSettings
        }},

        {"transport:snow_liquid_water", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessLateralSnowLiquidWater>(b->GetWaterContainer());
                }
                throw ModelConfigError(
                    std::format("Trying to apply transport processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessLateralSnowLiquidWater::RegisterProcessSettings
        }},

        {"transport:snow_redistribution_frey", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessLateralSnowRedistributionFrey>(
                        dynamic_cast<Snowpack*>(b)->GetSnowContainer(), false);
                }
                throw ModelConfigError(
                    std::format("Trying to apply transport processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessLateralSnowRedistributionFrey::RegisterProcessSettings
        }},

        {"transport:snow_redistribution_frey_dynamic", {
            [](Brick* b) -> std::unique_ptr<Process> {
                if (b->GetCategory() == BrickCategory::Snowpack) {
                    return std::make_unique<ProcessLateralSnowRedistributionFrey>(
                        dynamic_cast<Snowpack*>(b)->GetSnowContainer(), true);
                }
                throw ModelConfigError(
                    std::format("Trying to apply transport processes to unsupported brick: {}", b->GetName()));
            },
            &ProcessLateralSnowRedistributionFrey::RegisterProcessSettingsDynamic
        }},

        {"interception:gr4j", {
            [](Brick* b) {
                return std::make_unique<ProcessInterceptionGR4J>(b->GetWaterContainer());
            },
            &ProcessInterceptionGR4J::RegisterProcessSettings
        }},

        {"interception:menzel", {
            [](Brick* b) {
                return std::make_unique<ProcessInterceptionMenzel>(b->GetWaterContainer());
            },
            &ProcessInterceptionMenzel::RegisterProcessSettings
        }},

        {"routing:gr4j", {
            [](Brick* b) {
                return std::make_unique<ProcessRoutingGR4J>(b->GetWaterContainer());
            },
            &ProcessRoutingGR4J::RegisterProcessSettings
        }},

        {"routing:gr6j", {
            [](Brick* b) {
                return std::make_unique<ProcessRoutingGR6J>(b->GetWaterContainer());
            },
            &ProcessRoutingGR6J::RegisterProcessSettings
        }},

    };
    return registry;
}
// clang-format on

string GetValidProcessTypes() {
    const auto& registry = GetProcessRegistry();
    string suggestions = "Valid process types: ";
    bool first = true;
    for (const auto& [key, entry] : registry) {
        if (!first) suggestions += ", ";
        suggestions += key;
        first = false;
    }
    return suggestions;
}

}  // namespace

std::unique_ptr<Process> Process::Factory(const ProcessSettings& processSettings, Brick* brick) {
    const auto& registry = GetProcessRegistry();
    auto it = registry.find(ResolveAlias(processSettings.type));
    if (it != registry.end()) {
        return it->second.create(brick);
    }
    throw ModelConfigError(
        std::format("Process type '{}' not recognized (Factory). {}", processSettings.type, GetValidProcessTypes()));
}

bool Process::RegisterSettings(SettingsModel* modelSettings, const string& processType) {
    const auto& registry = GetProcessRegistry();
    auto it = registry.find(ResolveAlias(processType));
    if (it != registry.end()) {
        it->second.registerFn(modelSettings);
        return true;
    }
    throw ModelConfigError(
        std::format("Process type '{}' not recognized (RegisterSettings). {}", processType, GetValidProcessTypes()));
}

void Process::Reset() {
    for (const auto& flux : _outputs) {
        flux->Reset();
    }
}

void Process::SetParentContext(HydroUnit* unit, Brick* brick) {
    _hydroUnit = unit;
    if (brick != nullptr) {
        _parentBrickName = brick->GetName();
    }
}

void Process::SetHydroUnitProperties(HydroUnit*, Brick*) {
    // Nothing to do...
}

void Process::SetParameters(const ProcessSettings&) {
    // Nothing to do...
}

bool Process::HasParameter(const ProcessSettings& processSettings, std::string_view name) {
    for (const auto& parameter : processSettings.parameters) {
        if (parameter.GetName() == name) {
            return true;
        }
    }

    return false;
}

const float* Process::GetParameterValuePointer(const ProcessSettings& processSettings, std::string_view name) {
    // Per-unit (spatial) override: when the process's hydro unit carries a per-unit value
    // for this parameter (keyed by the owning brick), read it instead of the shared value.
    if (_hydroUnit != nullptr && !_parentBrickName.empty()) {
        string key = std::format("{}:{}", _parentBrickName, name);
        if (_hydroUnit->HasParameterOverride(key)) {
            return _hydroUnit->GetParameterOverridePointer(key);
        }
    }

    for (auto& parameter : processSettings.parameters) {
        if (parameter.GetName() == name) {
            assert(parameter.GetValuePointer());
            return parameter.GetValuePointer();
        }
    }

    throw ModelConfigError(std::format("The parameter '{}' could not be found.", name));
}

const vecDouble& Process::GetChangeRates() {
    if (LessThanOrEqual(_container->GetContentWithChanges(), 0, PRECISION)) {
        _changeRates.assign(GetConnectionCount(), 0.0);
        return _changeRates;
    }

    return GetRates();
}

void Process::StoreInOutgoingFlux(double* rate, int index) {
    assert(_outputs.size() > index);
    assert(rate);
    _outputs[index]->LinkChangeRate(rate);
}

void Process::ApplyChange(int connectionIndex, double rate, double timeStepInDays) {
    assert(_outputs.size() > connectionIndex);
    assert(rate >= 0);
    if (rate < 0) {
        LogError("Negative rate ({}) in process {}, connection {}.", rate, GetName(), connectionIndex);
        rate = 0;
    }
    if (GreaterThan(rate, 0, PRECISION)) {
        _outputs[connectionIndex]->UpdateFlux(rate * timeStepInDays);
        _container->SubtractAmountFromDynamicContentChange(rate * timeStepInDays);
    } else {
        _outputs[connectionIndex]->UpdateFlux(0);
    }
}

double* Process::GetValuePointer(std::string_view) {
    return nullptr;
}

double Process::GetSumChangeRatesOtherProcesses() const {
    double sumOtherProcesses = 0;

    for (int i = 0; i < _container->GetParentBrick()->GetProcessCount(); ++i) {
        auto process = _container->GetParentBrick()->GetProcess(i);
        assert(process);
        if (process == this) {
            continue;
        }
        for (int j = 0; j < process->GetOutputFluxCount(); ++j) {
            Flux* flux = process->GetOutputFlux(j);
            assert(flux);
            sumOtherProcesses += *flux->GetAmountPointer();
        }
    }

    return sumOtherProcesses;
}

void Process::Validate() const {
    if (!IsValid()) {
        throw ModelConfigError("Process validation failed. Check that all required properties are correctly defined.");
    }
}

double Process::GetForcingRate(Forcing* forcing) const {
    assert(forcing);
    double value = forcing->GetValue();

    // Only an amount accumulated over the step can be turned into a rate.
    if (!forcing->IsCumulative()) {
        return value;
    }

    // Without a usable timer, the daily step is assumed, where the amount and the rate are
    // the same number.
    return value / GetTimeStepInDays();
}

double Process::GetTimeStepInDays() const {
    if (_timeMachine == nullptr) {
        return 1.0;
    }
    double timeStepInDays = *_timeMachine->GetTimeStepPointer();

    return timeStepInDays > 0 ? timeStepInDays : 1.0;
}

int Process::GetCurrentDayOfYear() const {
    assert(_timeMachine);

    return _timeMachine->GetCurrentDayOfYear();
}
