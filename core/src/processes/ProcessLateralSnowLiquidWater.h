#ifndef HYDROBRICKS_PROCESS_LATERAL_SNOW_LIQUID_WATER_H
#define HYDROBRICKS_PROCESS_LATERAL_SNOW_LIQUID_WATER_H

#include "ProcessLateral.h"

/**
 * Lateral transport of the liquid water held in a snowpack, along with its snow.
 *
 * Companion of a snow transport process (transport:snow_slide, transport:snow_redistribution_frey(_dynamic) or
 * transport:snow_wflow) on the same snowpack: it lives on the snowpack liquid water container and moves, to each
 * target, the same fraction of the liquid water as the snow transport moves of the snow. The water goes to the
 * liquid water of the receiving snowpacks. wflow_sbm moves the liquid water this way (Wflow.jl
 * lateral_snow_transport!).
 *
 * It must be declared after the snow transport on the brick, so that it reads the snow rates of the current time
 * step. It has no parameter.
 */
class ProcessLateralSnowLiquidWater : public ProcessLateral {
  public:
    explicit ProcessLateralSnowLiquidWater(WaterContainer* container);

    ~ProcessLateralSnowLiquidWater() override = default;

    /**
     * @copydoc Process::IsValid()
     */
    [[nodiscard]] bool IsValid() const override;

    /**
     * Register the process settings (no parameter).
     *
     * @param modelSettings The settings model.
     */
    static void RegisterProcessSettings(SettingsModel* modelSettings);

    /**
     * @copydoc Process::IsLateralProcess()
     */
    [[nodiscard]] bool IsLateralProcess() const noexcept override {
        return true;
    }

  protected:
    ProcessLateral* _snowTransport;  // The snow transport process of the same snowpack (non-owning)

    /**
     * Find the snow transport process of the same snowpack.
     *
     * @return The process, or nullptr if there is none.
     */
    [[nodiscard]] ProcessLateral* FindSnowTransport() const;

    /**
     * @copydoc Process::GetRates()
     */
    const vecDouble& GetRates() override;
};

#endif  // HYDROBRICKS_PROCESS_LATERAL_SNOW_LIQUID_WATER_H
