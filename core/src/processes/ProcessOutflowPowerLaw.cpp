#include "ProcessOutflowPowerLaw.h"

#include <cmath>

#include "Brick.h"
#include "WaterContainer.h"

ProcessOutflowPowerLaw::ProcessOutflowPowerLaw(WaterContainer* container)
    : ProcessOutflow(container),
      _responseFactor(nullptr),
      _exponent(nullptr) {}

void ProcessOutflowPowerLaw::RegisterProcessSettings(SettingsModel* modelSettings) {
    modelSettings->AddProcessParameter("response_factor", 0.2f);
    modelSettings->AddProcessParameter("outflow_exponent", 1.0f);
}

bool ProcessOutflowPowerLaw::IsValid() const {
    if (!ProcessOutflow::IsValid()) {
        return false;
    }
    if (!_container->HasMaximumCapacity()) {
        LogError("Power-law outflow process: the store needs a maximum capacity.");
        return false;
    }
    if (_responseFactor == nullptr || _exponent == nullptr) {
        LogError("Power-law outflow process: missing the 'response_factor' or 'outflow_exponent' parameter.");
        return false;
    }

    return true;
}

void ProcessOutflowPowerLaw::SetParameters(const ProcessSettings& processSettings) {
    Process::SetParameters(processSettings);
    _responseFactor = GetParameterValuePointer(processSettings, "response_factor");
    _exponent = GetParameterValuePointer(processSettings, "outflow_exponent");
}

const vecDouble& ProcessOutflowPowerLaw::GetRates() {
    double content = std::max(0.0, _container->GetContentWithChanges());
    double ratio = _container->GetTargetFillingRatio();
    return StoreRates({*_responseFactor * content * pow(ratio, static_cast<double>(*_exponent) - 1.0)});
}
