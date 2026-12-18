#ifndef HYDROBRICKS_PROCESS_BASE_H
#define HYDROBRICKS_PROCESS_BASE_H

#include <memory>

#include "Flux.h"
#include "Forcing.h"
#include "Includes.h"
#include "SettingsModel.h"

class Brick;
class HydroUnit;
class TimeMachine;
class WaterContainer;

class Process {
  public:
    explicit Process(WaterContainer* container);

    virtual ~Process() = default;

    /**
     * Factory method to create a process.
     *
     * @param processSettings settings of the process.
     * @param brick the related brick.
     * @return the created process.
     */
    static std::unique_ptr<Process> Factory(const ProcessSettings& processSettings, Brick* brick);

    /**
     * Register the parameters and the needed forcing for the process.
     *
     * @param modelSettings settings of the model.
     * @param processType type of process.
     * @return true if everything is correctly defined.
     */
    [[nodiscard]] static bool RegisterSettings(SettingsModel* modelSettings, const string& processType);

    /**
     * Reset all the fluxes connected to the process.
     */
    virtual void Reset();

    /**
     * Check that everything is correctly defined.
     *
     * @return true if everything is correctly defined.
     */
    [[nodiscard]] virtual bool IsValid() const = 0;

    /**
     * Validate that everything is correctly defined.
     * Throws an exception if validation fails.
     *
     * @throws ModelConfigError if validation fails.
     */
    virtual void Validate() const;

    /**
     * Check if the process has a parameter with the provided name.
     *
     * @param processSettings settings of the process containing the parameters.
     * @param name name of the parameter to check.
     * @return true if the process has a parameter with the provided name.
     */
    [[nodiscard]] static bool HasParameter(const ProcessSettings& processSettings, std::string_view name);

    /**
     * Get the value pointer of a parameter. If the process's hydro unit carries a
     * per-unit (spatial) override for this parameter (keyed by the parent brick), the
     * override pointer is returned instead of the shared settings value.
     *
     * @param processSettings settings of the process containing the parameters.
     * @param name name of the parameter to get.
     * @return pointer to the value of the parameter.
     */
    const float* GetParameterValuePointer(const ProcessSettings& processSettings, std::string_view name);

    /**
     * Set the parent context (hydro unit and owning brick) of the process. Called by the
     * model builder before SetParameters so per-unit (spatial) parameter overrides can be
     * resolved. Non-virtual so subclass SetHydroUnitProperties overrides cannot bypass it.
     *
     * @param unit the related hydro unit (may be null for subbasin processes).
     * @param brick the brick owning this process.
     */
    void SetParentContext(HydroUnit* unit, Brick* brick);

    /**
     * Set the properties of the hydro unit.
     *
     * @param unit the related hydro unit.
     * @param brick the related brick.
     */
    virtual void SetHydroUnitProperties(HydroUnit* unit, Brick* brick);

    /**
     * Assign the parameters to the process.
     *
     * @param processSettings settings of the process containing the parameters.
     */
    virtual void SetParameters(const ProcessSettings& processSettings);

    /**
     * Attach forcing to the process.
     *
     * @param forcing forcing to attach.
     */
    virtual void AttachForcing(Forcing*) {
        throw ShouldNotHappen("Process::AttachForcing - Should not be called (virtual)");
    }

    /**
     * Attach outgoing flux.
     *
     * @param flux outgoing flux (ownership transferred)
     */
    void AttachFluxOut(std::unique_ptr<Flux> flux) {
        assert(flux);
        _outputs.push_back(std::move(flux));
    }

    /**
     * Get the number of outgoing fluxes.
     *
     * @return number of outgoing fluxes.
     */
    int GetOutputFluxCount() const {
        return static_cast<int>(_outputs.size());
    }

    /**
     * Get an outgoing flux by its index.
     *
     * @param index index of the flux.
     * @return pointer to the flux.
     */
    Flux* GetOutputFlux(size_t index) const {
        assert(_outputs.size() > index);
        assert(_outputs[index]);
        return _outputs[index].get();
    }

    /**
     * Check if the process sends water to the atmosphere.
     *
     * @return true if the process sends water to the atmosphere.
     */
    [[nodiscard]] virtual bool ToAtmosphere() const {
        return false;
    }

    /**
     * Check whether the process is a discrete daily formulation, which a shorter time
     * step would not refine but simply misread. The GR4J and GR6J routines are such
     * cases: they work on the water volume of a step and advance their unit hydrograph
     * by one slot per step, so their parameters mean days only. A model holding one of
     * these is rejected at initialization unless the time step is a day.
     *
     * @return true if the process only makes sense on a daily time step.
     */
    [[nodiscard]] virtual bool RequiresDailyTimeStep() const {
        return false;
    }

    /**
     * Check if the process needs to link the target brick.
     *
     * @return true if the process needs to link the target brick.
     */
    [[nodiscard]] virtual bool NeedsTargetBrickLinking() const {
        return false;
    }

    /**
     * Check if the process needs to link a gate brick (a brick whose state
     * modulates the process rate without receiving its flux, e.g. the soil
     * moisture store gating the PREVAH percolation).
     *
     * @return true if the process needs to link a gate brick.
     */
    [[nodiscard]] virtual bool NeedsGateBrickLinking() const {
        return false;
    }

    /**
     * Check if the process takes its demand from the water container with priority when the
     * container cannot satisfy all outgoing rates. Non-priority processes then share the
     * remaining water proportionally. Mirrors sequential (operator-split) reference models
     * such as PREVAH, where snow evaporation is served at the full potential rate before melt.
     *
     * @return true if the process has priority on the container constraints.
     */
    [[nodiscard]] virtual bool HasConstraintPriority() const {
        return false;
    }

    /**
     * Get the number of connections to the process.
     *
     * @return number of connections to the process.
     */
    [[nodiscard]] virtual int GetConnectionCount() const = 0;

    /**
     * Get the change rates of the process.
     *
     * The returned reference points to a reusable per-process buffer that is
     * overwritten on the next call; consume it before calling again.
     *
     * @return vector of change rates.
     */
    [[nodiscard]] virtual const vecDouble& GetChangeRates();

    /**
     * Store the water corresponding to the change rates in the outgoing fluxes.
     *
     * @param rate change rates.
     * @param index index of the flux.
     */
    virtual void StoreInOutgoingFlux(double* rate, int index);

    /**
     * Apply the change rates to the process.
     *
     * @param connectionIndex index of the connection.
     * @param rate change rates.
     * @param timeStepInDays time step in days.
     */
    void ApplyChange(int connectionIndex, double rate, double timeStepInDays);

    /**
     * Finalize the process.
     */
    virtual void Finalize() {
        // Nothing to do here.
    }

    /**
     * Get pointers to the state variables.
     *
     * @return vector of pointers to the state variables.
     */
    virtual vecDoublePt GetStateVariables() {
        return vecDoublePt{};
    }

    /**
     * Get the value pointer for a given element.
     *
     * @param name name of the element to get.
     * @return pointer to the value of the given element.
     */
    [[nodiscard]] virtual double* GetValuePointer(std::string_view name);

    /**
     * Get the name of the process.
     *
     * @return name of the process.
     */
    const string& GetName() const {
        return _name;
    }

    /**
     * Set the name of the process.
     *
     * @param name name of the process.
     */
    void SetName(const string& name) {
        _name = name;
    }

    /**
     * Set the time machine (non-owning reference).
     * Required by processes that depend on the current simulation date.
     *
     * @param timeMachine pointer to the time machine.
     */
    void SetTimeMachine(TimeMachine* timeMachine) {
        _timeMachine = timeMachine;
    }

    /**
     * Get the water container associated with the process.
     *
     * @return pointer to the water container.
     */
    WaterContainer* GetWaterContainer() const {
        return _container;
    }

    /**
     * Set the target brick for the process.
     *
     * @param brick target brick.
     */
    virtual void SetTargetBrick(Brick*) {
        throw ShouldNotHappen("Process::SetTargetBrick - Should not be called (virtual)");
    }

    /**
     * Add a gate brick to the process (read-only state access; no flux). Called once
     * per gate brick; a process reading several aggregates their states.
     *
     * @param brick gate brick.
     */
    virtual void AddGateBrick(Brick*) {
        throw ShouldNotHappen("Process::AddGateBrick - Should not be called (virtual)");
    }

    /**
     * Check if the process links several target bricks (instead of a single one).
     *
     * @return true if the process links several target bricks.
     */
    [[nodiscard]] virtual bool LinksMultipleTargets() const {
        return false;
    }

    /**
     * Add a target brick together with the bricks whose area fractions weight the
     * flux toward it (used by processes that fan out to several targets).
     *
     * @param target the target brick.
     * @param weightSources the bricks (land covers) whose area fractions weight the flux.
     */
    virtual void AddTargetBrickWithWeights(Brick*, const std::vector<Brick*>&) {
        throw ShouldNotHappen("Process::AddTargetBrickWithWeights - Should not be called (virtual)");
    }

    /**
     * Check if the process is a lateral process.
     *
     * @return true if the process is a lateral process.
     */
    [[nodiscard]] virtual bool IsLateralProcess() const noexcept {
        return false;
    }

    /**
     * Check if the process rate is affine in the container content
     * (rate = k × S − offset). Processes reporting a linear response can be
     * integrated exactly by the analytic solver.
     *
     * @return true if the process rate is linear in the content.
     */
    [[nodiscard]] virtual bool HasLinearResponse() const {
        return false;
    }

    /**
     * Get the linear response coefficient k of the process (rate = k × S − offset).
     * Only valid when HasLinearResponse() returns true.
     *
     * @return the linear response coefficient [1/d].
     */
    [[nodiscard]] virtual double GetLinearResponseRate() const {
        throw ShouldNotHappen("Process::GetLinearResponseRate - Should not be called (virtual)");
    }

    /**
     * Get the constant term of the affine response (rate = k × S − offset), for the
     * reservoirs that drain the content above a threshold θ (offset = k × θ). It is
     * zero for a plain linear reservoir. Only valid when HasLinearResponse() returns
     * true.
     *
     * @return the offset of the linear response [mm/d].
     */
    [[nodiscard]] virtual double GetLinearResponseOffset() const {
        return 0;
    }

    /**
     * Check if the process has any output fluxes.
     *
     * @return true if the process has at least one output flux.
     */
    [[nodiscard]] bool HasOutputFluxes() const noexcept {
        return !_outputs.empty();
    }

    /**
     * Check if the process has a water container.
     *
     * @return true if the process has a water container.
     */
    [[nodiscard]] bool HasWaterContainer() const noexcept {
        return _container != nullptr;
    }

  protected:
    /**
     * Read a forcing as the daily rate the processes work with.
     *
     * A cumulative forcing (precipitation, PET) is given as the amount that falls or is
     * demanded during one time step, so it is divided by the step length; the two
     * coincide at a daily step, which is why this only matters for sub-daily runs. A
     * non-cumulative one (temperature, radiation) is returned untouched: dividing it
     * would be meaningless, and the forcing's own type decides here so that a caller
     * cannot get it wrong.
     *
     * @param forcing the forcing to read.
     * @return the value as a rate [unit/d] for a cumulative forcing, the value itself
     * otherwise.
     */
    [[nodiscard]] double GetForcingRate(Forcing* forcing) const;

    /**
     * Get the current time step in days.
     *
     * Falls back on the daily step when no timer is attached (a process built outside a
     * model, as in the unit tests) or when the timer is not initialized yet (it is set up
     * after the structure is built).
     *
     * @return the time step length [d].
     */
    [[nodiscard]] double GetTimeStepInDays() const;

    /**
     * Get the day of the year (1-366) of the current simulation date.
     *
     * Requires a timer: a process that must also run without one (unit tests) checks
     * _timeMachine itself and applies its own fallback.
     *
     * @return current day of the year.
     */
    [[nodiscard]] int GetCurrentDayOfYear() const;

    string _name;
    WaterContainer* _container;                   // non-owning reference
    TimeMachine* _timeMachine{nullptr};           // non-owning reference
    HydroUnit* _hydroUnit{nullptr};               // non-owning back-reference (for per-unit overrides)
    string _parentBrickName;                      // name of the brick owning this process
    std::vector<std::unique_ptr<Flux>> _outputs;  // owning
    vecDouble _changeRates;                       // reusable buffer for the change rates (avoids per-call allocation)

    /**
     * Store change rates in the reusable buffer and return a reference to it.
     *
     * Reuses the buffer's capacity (no heap allocation after the first call),
     * which matters because this is on the per-timestep solver hot path.
     *
     * @param rates the change rates to store.
     * @return reference to the reusable buffer holding the rates.
     */
    const vecDouble& StoreRates(std::initializer_list<double> rates) {
        _changeRates.assign(rates);
        return _changeRates;
    }

    /**
     * Get the sum of change rates from other processes.
     *
     * @return sum of change rates from other processes.
     */
    [[nodiscard]] double GetSumChangeRatesOtherProcesses() const;

    /**
     * Get the rates of the process.
     *
     * Implementations must store their result via StoreRates() (or directly in
     * the _changeRates buffer) and return the reference, to avoid allocating on
     * the hot path.
     *
     * @return reference to the reusable buffer holding the rates.
     */
    [[nodiscard]] virtual const vecDouble& GetRates() = 0;
};

#endif  // HYDROBRICKS_PROCESS_BASE_H
