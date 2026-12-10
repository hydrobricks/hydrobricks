/**
 * \file
 * This class implements the gravitational snow transport of wflow_sbm.
 * Reference: Wflow.jl, Deltares (https://github.com/Deltares/Wflow.jl), function lateral_snow_transport! in
 * Wflow/src/routing/surface/surface_process.jl (commit eb869a0, 2026-09-03):
 *   snowflux_frac = min(0.5, slope / TAN80) * min(1.0, snow_storage / snow_storage_max)
 * with the slope as a tangent, TAN80 = 5.67 and snow_storage_max = 10 m of SWE.
 */

#ifndef HYDROBRICKS_PROCESS_LATERAL_SNOW_WFLOW_H
#define HYDROBRICKS_PROCESS_LATERAL_SNOW_WFLOW_H

#include "ProcessLateral.h"

/**
 * Gravitational snow transport of wflow_sbm.
 *
 * Each time step, a hydro unit sends the fraction
 *   f = min(max_fraction, tan(slope) / tan(reference_slope)) * min(1, SWE / reference_swe)
 * of its snow (SWE) to its downslope hydro units: steep, snow-rich units lose snow. There is no holding
 * capacity and no snow density. The defaults are wflow's: max_fraction = 0.5, reference_slope = 80 degrees
 * (wflow uses tan 80° = 5.67) and reference_swe = 10 m.
 *
 * Difference from wflow: the snow is distributed over the lateral connections of the hydro unit (by their
 * weights and the target area fractions) instead of going to the single downstream cell of the drainage
 * network. The liquid water held in the snowpack moves with the same fraction, as in wflow, through the
 * companion process transport:snow_liquid_water (ProcessLateralSnowLiquidWater).
 */
class ProcessLateralSnowWflow : public ProcessLateral {
  public:
    explicit ProcessLateralSnowWflow(WaterContainer* container);

    ~ProcessLateralSnowWflow() override = default;

    /**
     * @copydoc Process::IsValid()
     */
    [[nodiscard]] bool IsValid() const override;

    /**
     * Register the process parameters in the settings model.
     *
     * @param modelSettings The settings model to register the parameters in.
     */
    static void RegisterProcessSettings(SettingsModel* modelSettings);

    /**
     * @copydoc Process::SetHydroUnitProperties()
     */
    void SetHydroUnitProperties(HydroUnit* unit, Brick* brick) override;

    /**
     * @copydoc Process::SetParameters()
     */
    void SetParameters(const ProcessSettings& processSettings) override;

    /**
     * @copydoc Process::IsLateralProcess()
     */
    [[nodiscard]] bool IsLateralProcess() const noexcept override {
        return true;
    }

    /**
     * Fraction of the snow that leaves the hydro unit in one time step.
     *
     * @param slopeDeg The slope of the hydro unit [°].
     * @param swe The snow water equivalent [mm].
     * @param maxFraction The maximum fraction [-].
     * @param referenceSlopeDeg The slope at which the fraction reaches 1 before the cap [°].
     * @param referenceSwe The SWE at which the snow factor reaches 1 [mm].
     * @return the fraction [-].
     */
    [[nodiscard]] static double TransportFraction(double slopeDeg, double swe, double maxFraction,
                                                  double referenceSlopeDeg, double referenceSwe);

  protected:
    float _slopeDeg;               // Slope of the hydro unit [°]
    const float* _maxFraction;     // Maximum fraction moved per time step [-]
    const float* _referenceSlope;  // Reference slope [°]
    const float* _referenceSwe;    // Reference SWE [mm]

    /**
     * @copydoc Process::GetRates()
     */
    const vecDouble& GetRates() override;
};

#endif  // HYDROBRICKS_PROCESS_LATERAL_SNOW_WFLOW_H
