#include "ProcessLateralSnowLiquidWater.h"

#include "Brick.h"
#include "WaterContainer.h"

ProcessLateralSnowLiquidWater::ProcessLateralSnowLiquidWater(WaterContainer* container)
    : ProcessLateral(container),
      _snowTransport(nullptr) {}

bool ProcessLateralSnowLiquidWater::IsValid() const {
    if (FindSnowTransport() == nullptr) {
        LogError("The transport:snow_liquid_water process requires a snow transport process on the same snowpack.");
        return false;
    }
    return true;
}

void ProcessLateralSnowLiquidWater::RegisterProcessSettings(SettingsModel*) {
    // No parameter: the fraction comes from the snow transport.
}

ProcessLateral* ProcessLateralSnowLiquidWater::FindSnowTransport() const {
    Brick* brick = _container->GetParentBrick();
    if (brick == nullptr) {
        return nullptr;
    }
    for (int i = 0; i < brick->GetProcessCount(); ++i) {
        auto lateral = dynamic_cast<ProcessLateral*>(brick->GetProcess(i));
        // The snow transport lives on the snow container, this process on the liquid water container.
        if (lateral != nullptr && lateral != this && lateral->GetWaterContainer() != _container) {
            return lateral;
        }
    }

    return nullptr;
}

const vecDouble& ProcessLateralSnowLiquidWater::GetRates() {
    // If no fluxes attached (no connection), return empty vector
    if (_outputs.empty()) {
        return StoreRates({});
    }

    _changeRates.assign(_outputs.size(), 0.0);

    if (_snowTransport == nullptr) {
        _snowTransport = FindSnowTransport();
        if (_snowTransport == nullptr) {
            return _changeRates;
        }
    }

    // Both processes are wired to the same receiving snowpacks, in the same order.
    const vecDouble& snowRates = _snowTransport->GetLastChangeRates();
    double swe = _snowTransport->GetRateSourceContent();  // [mm]
    double water = _container->GetContentWithChanges();   // [mm]
    _rateSourceContent = water;
    if (snowRates.size() != _outputs.size() || swe <= 0.0 || water <= 0.0) {
        return _changeRates;
    }

    for (size_t i = 0; i < _outputs.size(); ++i) {
        if (snowRates[i] <= 0.0) {
            continue;
        }
        // The same fraction of the liquid water as of the snow, per day.
        _changeRates[i] = snowRates[i] / swe * water;  // [mm/d]

        // The area ratio between the source and target land covers can change (land cover changes).
        Flux* flux = _outputs[i].get();
        flux->SetFractionUnitArea(ComputeFractionAreas(flux));
    }

    return _changeRates;
}
