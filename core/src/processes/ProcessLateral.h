#ifndef HYDROBRICKS_PROCESS_LATERAL_H
#define HYDROBRICKS_PROCESS_LATERAL_H

#include "Forcing.h"
#include "Includes.h"
#include "ProcessBase.h"

class ProcessLateral : public Process {
  public:
    explicit ProcessLateral(WaterContainer* container);

    ~ProcessLateral() override = default;

    /**
     * @copydoc Process::IsValid()
     */
    [[nodiscard]] bool IsValid() const override;

    /**
     * @copydoc Process::GetConnectionCount()
     */
    [[nodiscard]] int GetConnectionCount() const override;

    /**
     * @copydoc Process::GetValuePointer()
     */
    double* GetValuePointer(std::string_view name) override;

    /**
     * Attach outgoing flux.
     *
     * @param flux outgoing flux (ownership transferred)
     * @param weight weight of the flux
     */
    void AttachFluxOutWithWeight(std::unique_ptr<Flux> flux, double weight = 1.0);

    /**
     * Get the area fraction of the origin land cover.
     *
     * @return The area fraction of the origin land cover.
     */
    [[nodiscard]] double GetOriginLandCoverAreaFraction() const;

    /**
     * Get the area fraction of the target land cover.
     *
     * @return The area fraction of the target land cover.
     */
    [[nodiscard]] double GetTargetLandCoverAreaFraction(Flux* flux);

    /**
     * Compute the fraction of areas for the lateral process.
     *
     * @param flux pointer to the flux.
     * @return The computed fraction of areas.
     */
    double ComputeFractionAreas(Flux* flux);

    /**
     * Check if the process is a lateral process.
     *
     * @return true if the process is a lateral process.
     */
    [[nodiscard]] bool IsLateralProcess() const noexcept override {
        return true;
    }

    /**
     * Get the content of the source container the last change rates were computed from.
     *
     * @return The content [mm] (0 before the first computation).
     */
    [[nodiscard]] double GetRateSourceContent() const noexcept {
        return _rateSourceContent;
    }

    /**
     * Get the change rates of the last computation (one per output).
     *
     * @return The change rates [mm/d].
     */
    [[nodiscard]] const vecDouble& GetLastChangeRates() const noexcept {
        return _changeRates;
    }

  protected:
    vecDouble _weights;
    double _rateSourceContent = 0.0;  // Source content the last rates were computed from [mm]
};

#endif  // HYDROBRICKS_PROCESS_LATERAL_H
