#include "ProcessLateralSnowSlide.h"

#include "Brick.h"
#include "FluxToBrick.h"
#include "HydroUnit.h"
#include "Snowpack.h"
#include "TimeMachine.h"
#include "WaterContainer.h"

ProcessLateralSnowSlide::ProcessLateralSnowSlide(WaterContainer* container)
    : ProcessLateral(container),
      _slopeDeg(0),
      _coeff(nullptr),
      _exp(nullptr),
      _minSlope(nullptr),
      _maxSlope(nullptr),
      _minSnowHoldingDepth(nullptr),
      _maxSnowDepth(nullptr) {}

bool ProcessLateralSnowSlide::IsValid() const {
    return true;
}

void ProcessLateralSnowSlide::RegisterProcessSettings(SettingsModel* modelSettings) {
    // Holding-depth law of CHM's SnowSlide (Marsh et al., 2020), slope clamped to 10 degrees.
    modelSettings->AddProcessParameter("coeff", 3178.4f);
    modelSettings->AddProcessParameter("exp", -1.998f);
    modelSettings->AddProcessParameter("min_slope", 10.0f);
    modelSettings->AddProcessParameter("max_slope", 75.0f);
    // 5 cm SWE (Bernhardt & Schulz, 2010) as a snow depth: 50 mm x 1000 / 250 kg/m3.
    modelSettings->AddProcessParameter("min_snow_holding_depth", 200.0f);
    modelSettings->AddProcessParameter("max_snow_depth", 20000.0f);  // 20 m of snow depth = 5 m of SWE
}

void ProcessLateralSnowSlide::SetHydroUnitProperties(HydroUnit* unit, Brick*) {
    _slopeDeg = static_cast<float>(unit->GetPropertyDouble("slope", "degrees"));
}

void ProcessLateralSnowSlide::SetParameters(const ProcessSettings& processSettings) {
    Process::SetParameters(processSettings);
    _coeff = GetParameterValuePointer(processSettings, "coeff");
    _exp = GetParameterValuePointer(processSettings, "exp");
    _minSlope = GetParameterValuePointer(processSettings, "min_slope");
    _maxSlope = GetParameterValuePointer(processSettings, "max_slope");
    _minSnowHoldingDepth = GetParameterValuePointer(processSettings, "min_snow_holding_depth");
    _maxSnowDepth = GetParameterValuePointer(processSettings, "max_snow_depth");
}

const vecDouble& ProcessLateralSnowSlide::GetRates() {
    // If no fluxes attached (no connection), return empty vector
    if (_outputs.empty()) {
        return StoreRates({});
    }

    // Snow density conversion factor
    const float sweToDepthFactor = constants::waterDensity / constants::snowDensity;

    // Current SWE value
    double swe = _container->GetContentWithChanges();  // [mm] Snow Water Equivalent
    _rateSourceContent = swe;
    double snowDepth = swe * sweToDepthFactor;  // [mm] Snow depth calculated from SWE

    // Snow holding threshold
    float slope = std::max(_slopeDeg, *_minSlope);                      // [degrees]
    double snowHoldingThresholdMeters = *_coeff * pow(slope, *_exp);    // [m]
    double snowHoldingThreshold = snowHoldingThresholdMeters * 1000.0;  // [mm]

    // Set minimum snow holding depth if slope exceeds maximum slope
    if (_slopeDeg > *_maxSlope) {
        snowHoldingThreshold = *_minSnowHoldingDepth;
    }

    // Ensure snow holding threshold is not less than the minimum defined
    snowHoldingThreshold = std::max<double>(snowHoldingThreshold, *_minSnowHoldingDepth);

    // If a maximum snow depth is defined, ensure it does not exceed it
    if (*_maxSnowDepth > 0.0f) {
        snowHoldingThreshold = std::min<double>(snowHoldingThreshold, *_maxSnowDepth);
    }

    // Calculate excess snow to be redistributed
    double excessSwe = 0.0;
    if (snowDepth > snowHoldingThreshold) {
        double excessSnowDepth = snowDepth - snowHoldingThreshold;  // [mm] Excess snow depth beyond threshold
        excessSwe = excessSnowDepth / sweToDepthFactor;             // [mm] Convert excess depth to SWE
    }

    // Iterate through each output and calculate the lateral rate
    _changeRates.assign(_outputs.size(), 0.0);

    if (excessSwe <= 0.0) {
        // No excess snow to redistribute
        return _changeRates;
    }

    // Cap the excess SWE to a maximum of 1000 mm to prevent unrealistic redistribution rates
    if (excessSwe > 1000.0) {
        LogDebug("Snow redistribution: excess SWE ({} mm) is too high, capping to 1000 mm.", excessSwe);
        excessSwe = 1000.0;
    }

    // Sliding is fast compared with any computation step, so the whole excess leaves
    // within the step it appears in. The change rates are per day, so the amount is
    // turned into the rate that empties it over one step; on a daily step the two are
    // the same number, and a shorter step then slides the same excess at once instead
    // of draining it over about a day.
    double timeStepInDays = GetTimeStepInDays();
    double excessRate = excessSwe / timeStepInDays;  // [mm/d]

    for (size_t i = 0; i < _outputs.size(); ++i) {
        // The weight of the process rate is adjusted so that when subtracted, the correct amount of SWE leaves.
        assert(_weights.size() > i);
        Flux* flux = _outputs[i].get();  // Extract raw pointer from unique_ptr
        double targetFraction = GetTargetLandCoverAreaFraction(flux);
        if (NearlyZero(targetFraction, PRECISION)) {
            _changeRates[i] = 0.0;  // No redistribution if target fraction is negligible
            continue;
        }
        _changeRates[i] = excessRate * _weights[i] * targetFraction;  // [mm/d] rate to the target unit

        _changeRates[i] = AvoidUnrealisticAccumulation(_changeRates[i], flux);

        // The weight of the flux is adjusted to account for the area ratio between the source and target land cover.
        // As it can change (e.g., due to land cover changes), we compute it dynamically.
        double fractionAreas = ComputeFractionAreas(flux);
        flux->SetFractionUnitArea(fractionAreas);  // Adjust flux weight by area ratio
    }

    return _changeRates;
}

double ProcessLateralSnowSlide::AvoidUnrealisticAccumulation(double rate, Flux* flux) {
    // Do not redistribute snow if the target snowpack has more than 1.5 times the overall maximum snow depth.
    // This avoids unrealistic accumulation in the target snowpack.
    auto fluxToBrick = dynamic_cast<FluxToBrick*>(flux);
    assert(fluxToBrick);
    Brick* targetBrick = fluxToBrick->GetTargetBrick();
    assert(targetBrick);
    auto targetSnowpack = dynamic_cast<Snowpack*>(targetBrick);
    double targetSwe = targetSnowpack->GetContent(ContentType::Snow);
    const float sweToDepthFactor = constants::waterDensity / constants::snowDensity;
    if (*_maxSnowDepth > 0.0f && targetSwe > 1.5 * (*_maxSnowDepth) / sweToDepthFactor) {
        return 0;
    }
    return rate;
}
