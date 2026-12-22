#ifndef HYDROBRICKS_PROCESS_MELT_H
#define HYDROBRICKS_PROCESS_MELT_H

#include "Forcing.h"
#include "Includes.h"
#include "ProcessBase.h"

class ProcessMelt : public Process {
  public:
    explicit ProcessMelt(WaterContainer* container);

    ~ProcessMelt() override = default;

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
};

#endif  // HYDROBRICKS_PROCESS_MELT_H
