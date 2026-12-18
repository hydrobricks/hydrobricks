#ifndef HYDROBRICKS_PROCESS_INFILTRATION_H
#define HYDROBRICKS_PROCESS_INFILTRATION_H

#include "Forcing.h"
#include "Includes.h"
#include "ProcessBase.h"

class ProcessInfiltration : public Process {
  public:
    explicit ProcessInfiltration(WaterContainer* container);

    ~ProcessInfiltration() override = default;

    /**
     * @copydoc Process::IsValid()
     */
    [[nodiscard]] bool IsValid() const override;

    /**
     * @copydoc Process::NeedsTargetBrickLinking()
     */
    [[nodiscard]] bool NeedsTargetBrickLinking() const override {
        return true;
    }

    /**
     * @copydoc Process::GetConnectionCount()
     */
    [[nodiscard]] int GetConnectionCount() const override;

    /**
     * @copydoc Process::GetValuePointer()
     */
    double* GetValuePointer(std::string_view name) override;

    /**
     * @copydoc Process::SetTargetBrick()
     */
    void SetTargetBrick(Brick* targetBrick) override {
        _targetBrick = targetBrick;
    }

  protected:
    Brick* _targetBrick;  // non-owning reference

    /**
     * Get the water content of the target brick.
     *
     * @return The water content of the target brick.
     */
    [[nodiscard]] double GetTargetStock() const;

    /**
     * Get the maximum capacity of the target brick.
     *
     * @return The maximum capacity of the target brick.
     */
    [[nodiscard]] double GetTargetCapacity() const;

    /**
     * Get the filling ratio of the target brick.
     *
     * @return The filling ratio of the target brick.
     */
    [[nodiscard]] double GetTargetFillingRatio() const;
};

#endif  // HYDROBRICKS_PROCESS_INFILTRATION_H
