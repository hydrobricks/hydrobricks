#include "ProcessMeltDegreeDayAspect.h"

#include <algorithm>
#include <cctype>

#include "Brick.h"
#include "HydroUnit.h"
#include "WaterContainer.h"

ProcessMeltDegreeDayAspect::ProcessMeltDegreeDayAspect(WaterContainer* container)
    : ProcessMelt(container),
      _temperature(nullptr),
      _degreeDayFactor(nullptr),
      _degreeDayFactorSecondary(nullptr),
      _meltingTemperature(nullptr) {}

void ProcessMeltDegreeDayAspect::RegisterProcessSettings(SettingsModel* modelSettings) {
    modelSettings->AddProcessParameter("degree_day_factor_n", 3);
    modelSettings->AddProcessParameter("degree_day_factor_s", 3);
    modelSettings->AddProcessParameter("degree_day_factor_ew", 3);
    modelSettings->AddProcessParameter("melting_temperature", 0);
    modelSettings->AddProcessForcing("temperature");
}

bool ProcessMeltDegreeDayAspect::IsValid() const {
    if (!ProcessMelt::IsValid()) {
        return false;
    }
    if (_temperature == nullptr) {
        return false;
    }
    if (_degreeDayFactor == nullptr) {
        return false;
    }

    return _meltingTemperature != nullptr;
}

void ProcessMeltDegreeDayAspect::SetHydroUnitProperties(HydroUnit* unit, Brick*) {
    _aspectClass = unit->GetPropertyString("aspect_class");
}

void ProcessMeltDegreeDayAspect::SetParameters(const ProcessSettings& processSettings) {
    Process::SetParameters(processSettings);
    _meltingTemperature = GetParameterValuePointer(processSettings, "melting_temperature");

    string aspect = _aspectClass;
    std::transform(aspect.begin(), aspect.end(), aspect.begin(), [](unsigned char c) { return std::toupper(c); });

    auto factorEW = [&]() -> const float* {
        if (HasParameter(processSettings, "degree_day_factor_ew")) {
            return GetParameterValuePointer(processSettings, "degree_day_factor_ew");
        }
        if (HasParameter(processSettings, "degree_day_factor_we")) {
            return GetParameterValuePointer(processSettings, "degree_day_factor_we");
        }
        throw InputError("Missing parameter 'degree_day_factor_ew' or 'degree_day_factor_we'");
    };

    _degreeDayFactorSecondary = nullptr;
    if (aspect == "NORTH" || aspect == "N") {
        _degreeDayFactor = GetParameterValuePointer(processSettings, "degree_day_factor_n");
    } else if (aspect == "SOUTH" || aspect == "S") {
        _degreeDayFactor = GetParameterValuePointer(processSettings, "degree_day_factor_s");
    } else if (aspect == "EAST" || aspect == "WEST" || aspect == "E" || aspect == "W") {
        _degreeDayFactor = factorEW();
    } else if (aspect == "FLAT") {
        // Flat terrain has no preferential exposure: use the intermediate (east-west) factor.
        _degreeDayFactor = factorEW();
    } else if (aspect == "NE" || aspect == "NW") {
        // Intercardinal classes (8-class discretization): mean of the two neighbouring factors.
        _degreeDayFactor = GetParameterValuePointer(processSettings, "degree_day_factor_n");
        _degreeDayFactorSecondary = factorEW();
    } else if (aspect == "SE" || aspect == "SW") {
        _degreeDayFactor = GetParameterValuePointer(processSettings, "degree_day_factor_s");
        _degreeDayFactorSecondary = factorEW();
    } else {
        throw InputError("Invalid aspect: " + _aspectClass);
    }
}

void ProcessMeltDegreeDayAspect::AttachForcing(Forcing* forcing) {
    if (forcing->GetType() == VariableType::Temperature) {
        _temperature = forcing;
    } else {
        throw ModelConfigError("Forcing must be of type Temperature");
    }
}

const vecDouble& ProcessMeltDegreeDayAspect::GetRates() {
    if (!_container->ContentAccessible()) {
        return StoreRates({0});
    }

    double melt = 0;
    if (_temperature->GetValue() >= *_meltingTemperature) {
        double factor = *_degreeDayFactor;
        if (_degreeDayFactorSecondary != nullptr) {
            factor = 0.5 * (factor + *_degreeDayFactorSecondary);
        }
        melt = (_temperature->GetValue() - *_meltingTemperature) * factor;
    }

    return StoreRates({melt});
}
