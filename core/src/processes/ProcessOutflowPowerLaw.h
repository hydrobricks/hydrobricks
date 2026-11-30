#ifndef HYDROBRICKS_PROCESS_OUTFLOW_POWER_LAW_H
#define HYDROBRICKS_PROCESS_OUTFLOW_POWER_LAW_H

#include "Forcing.h"
#include "Includes.h"
#include "ProcessOutflow.h"

/**
 * Non-linear reservoir outflow following the filling of the store.
 *
 *   outflow = k * S * (S / S_max)^(n - 1)    [mm/d]
 *
 * With n = 1 it is the linear reservoir (k * S). With n > 1 the store drains at the
 * linear rate when full and ever more slowly as it dries, the recession of a
 * non-linear reservoir (-dQ/dt ~ Q^b with b = (2n - 1) / n): the low flows are
 * sustained without a second store. Requires a store with a maximum capacity.
 */
class ProcessOutflowPowerLaw : public ProcessOutflow {
  public:
    explicit ProcessOutflowPowerLaw(WaterContainer* container);

    ~ProcessOutflowPowerLaw() override = default;

    /**
     * Register the process parameters in the settings model.
     *
     * @param modelSettings The settings model to register the parameters in.
     */
    static void RegisterProcessSettings(SettingsModel* modelSettings);

    /**
     * @copydoc Process::IsValid()
     */
    [[nodiscard]] bool IsValid() const override;

    /**
     * @copydoc Process::SetParameters()
     */
    void SetParameters(const ProcessSettings& processSettings) override;

  protected:
    const float* _responseFactor;  // [1/d] at full store
    const float* _exponent;        // [-]

    /**
     * @copydoc Process::GetRates()
     */
    const vecDouble& GetRates() override;
};

#endif  // HYDROBRICKS_PROCESS_OUTFLOW_POWER_LAW_H
