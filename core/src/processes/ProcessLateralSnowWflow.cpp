#include "ProcessLateralSnowWflow.h"

#include <cmath>
#include <numbers>

#include "Brick.h"
#include "HydroUnit.h"
#include "WaterContainer.h"

ProcessLateralSnowWflow::ProcessLateralSnowWflow(WaterContainer* container)
    : ProcessLateral(container),
      _slopeDeg(0),
      _maxFraction(nullptr),
      _referenceSlope(nullptr),
      _referenceSwe(nullptr) {}

bool ProcessLateralSnowWflow::IsValid() const {
    // Permissive (like snow_slide): hydro units without lateral connections simply do not redistribute.
    return true;
}

void ProcessLateralSnowWflow::RegisterProcessSettings(SettingsModel* modelSettings) {
    // wflow_sbm's constants (lateral_snow_transport!): 0.5, TAN80 = 5.67 and 10 m of SWE.
    modelSettings->AddProcessParameter("max_fraction", 0.5f);
    modelSettings->AddProcessParameter("reference_slope", 80.0f);   // [°]
    modelSettings->AddProcessParameter("reference_swe", 10000.0f);  // [mm]
}

void ProcessLateralSnowWflow::SetHydroUnitProperties(HydroUnit* unit, Brick*) {
    _slopeDeg = static_cast<float>(unit->GetPropertyDouble("slope", "degrees"));
}

void ProcessLateralSnowWflow::SetParameters(const ProcessSettings& processSettings) {
    Process::SetParameters(processSettings);
    _maxFraction = GetParameterValuePointer(processSettings, "max_fraction");
    _referenceSlope = GetParameterValuePointer(processSettings, "reference_slope");
    _referenceSwe = GetParameterValuePointer(processSettings, "reference_swe");
}

double ProcessLateralSnowWflow::TransportFraction(double slopeDeg, double swe, double maxFraction,
                                                  double referenceSlopeDeg, double referenceSwe) {
    if (swe <= 0.0 || slopeDeg <= 0.0 || referenceSwe <= 0.0) {
        return 0.0;
    }
    constexpr double degToRad = std::numbers::pi / 180.0;
    // A slope of 90° or more has no finite tangent: take the cap.
    double slopeFactor = maxFraction;
    if (slopeDeg < 90.0 && referenceSlopeDeg > 0.0 && referenceSlopeDeg < 90.0) {
        slopeFactor = std::tan(slopeDeg * degToRad) / std::tan(referenceSlopeDeg * degToRad);
    }
    double slopeTerm = std::min(maxFraction, slopeFactor);
    double snowTerm = std::min(1.0, swe / referenceSwe);
    return std::max(0.0, slopeTerm * snowTerm);
}

const vecDouble& ProcessLateralSnowWflow::GetRates() {
    // If no fluxes attached (no connection), return empty vector
    if (_outputs.empty()) {
        return StoreRates({});
    }

    _changeRates.assign(_outputs.size(), 0.0);

    double swe = _container->GetContentWithChanges();  // [mm]
    _rateSourceContent = swe;
    double fraction = TransportFraction(_slopeDeg, swe, *_maxFraction, *_referenceSlope, *_referenceSwe);
    if (fraction <= 0.0) {
        return _changeRates;
    }

    // wflow moves the fraction of the snow within the step: as for the other snow transports, the amount
    // is turned into the rate that moves it over one step.
    double rate = fraction * swe / GetTimeStepInDays();  // [mm/d]

    for (size_t i = 0; i < _outputs.size(); ++i) {
        assert(_weights.size() > i);
        Flux* flux = _outputs[i].get();
        double targetFraction = GetTargetLandCoverAreaFraction(flux);
        if (NearlyZero(targetFraction, PRECISION)) {
            continue;  // No transport to a negligible target
        }
        _changeRates[i] = rate * _weights[i] * targetFraction;  // [mm/d] rate to the target unit

        // The area ratio between the source and target land covers can change (land cover changes).
        flux->SetFractionUnitArea(ComputeFractionAreas(flux));
    }

    return _changeRates;
}
