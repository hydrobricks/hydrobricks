#ifndef HYDROBRICKS_WATER_CONTAINER_H
#define HYDROBRICKS_WATER_CONTAINER_H

#include "Includes.h"
#include "ProcessBase.h"

class Brick;
class FluxToBrickInstantaneous;

class WaterContainer {
  public:
    WaterContainer(Brick* brick);

    virtual ~WaterContainer() = default;

    /**
     * Check if the water container is correctly defined.
     *
     * @return true if everything is correctly defined.
     */
    [[nodiscard]] virtual bool IsValid(bool checkProcesses = true) const;

    /**
     * Validate that the water container is correctly defined.
     * Throws an exception if validation fails.
     *
     * @throws ModelConfigError if validation fails.
     */
    virtual void Validate() const;

    /**
     * Subtract the amount of water from the dynamic content change.
     *
     * @param change amount to subtract [mm]
     */
    void SubtractAmountFromDynamicContentChange(double change);

    /**
     * Add the amount of water to the dynamic content change.
     *
     * @param change amount to add [mm]
     */
    void AddAmountToDynamicContentChange(double change);

    /**
     * Add the amount of water to the static content change.
     *
     * @param change amount to add [mm]
     */
    void AddAmountToStaticContentChange(double change);

    /**
     * Apply the constraints to the water container.
     *
     * @param timeStep time step [s]
     */
    virtual void ApplyConstraints(double timeStep);

    /**
     * Set the outgoing rates to zero.
     */
    void SetOutgoingRatesToZero();

    /**
     * Book the amounts of the incoming fluxes into the content changes and flag them as
     * booked, so that ApplyConstraints accounts for them through the content instead of
     * adding them a second time as pending inputs. The flag is cleared by Finalize.
     *
     * @param asStatic true to book the amounts as a static change (the incoming amount is
     * then not part of the dynamic state integrated by the solvers), false for a dynamic one.
     * @return the summed amount of the incoming fluxes [mm]
     */
    double BookIncomingFluxes(bool asStatic = false);

    /**
     * Flag the incoming amounts as no longer booked into the content changes. Needed by the
     * multi-stage solvers: they book the inputs at the intermediate stages and then drop the
     * dynamic changes again (Processor::ResetState) before constraining the combined rates.
     */
    void ResetInputBooking() {
        _inputsBooked = false;
    }

    /**
     * Finalize the water container computation.
     */
    void Finalize();

    /**
     * Reset the water container to its initial state.
     */
    void Reset();

    /**
     * Save the initial state of the water container.
     */
    void SaveAsInitialState();

    /**
     * Get the dynamic content changes.
     *
     * @return dynamic content changes [mm]
     */
    [[nodiscard]] vecDoublePt GetDynamicContentChanges();

    /**
     * Check if the water container has a maximum capacity.
     *
     * @return true if the water container has a maximum capacity, false otherwise
     */
    [[nodiscard]] bool HasMaximumCapacity() const noexcept {
        return _capacity != nullptr;
    }

    /**
     * Get the maximum capacity of the water container, over the hydro unit area. For a
     * container representing a land cover's area, the capacity parameter is expressed
     * over that cover and scaled by its live area fraction.
     *
     * @return maximum capacity [mm]
     */
    [[nodiscard]] double GetMaximumCapacity() const {
        assert(_capacity);
        if (_areaFraction != nullptr) {
            return *_capacity * *_areaFraction;
        }
        return *_capacity;
    }

    /**
     * Get the fraction of the hydro unit this container represents: the live area
     * fraction of its land cover, or 1 for a container spanning the whole unit.
     *
     * @return area fraction [-]
     */
    [[nodiscard]] double GetAreaFraction() const {
        return _areaFraction != nullptr ? *_areaFraction : 1.0;
    }

    /**
     * Make the container represent the area of a land cover rather than the whole
     * hydro unit (e.g. a per-cover soil store): its capacity parameter and the
     * per-area rates of its processes (the evapotranspiration) are then scaled by
     * the cover's area fraction. The fraction is read live, so land cover changes
     * apply without rebuilding.
     *
     * @param areaFraction pointer to the land cover area fraction (non-owning).
     */
    void SetAreaFraction(const double* areaFraction) {
        _areaFraction = areaFraction;
    }

    /**
     * Set the maximum capacity of the water container.
     *
     * @param value maximum capacity [mm]
     */
    void SetMaximumCapacity(const float* value) {
        if (_infiniteStorage) {
            throw ModelConfigError("Trying to set the maximum capacity of an infinite storage.");
        }
        _capacity = value;
    }

    /**
     * Set the water container as an infinite storage.
     */
    void SetAsInfiniteStorage() {
        _infiniteStorage = true;
    }

    /**
     * Allow the water content to go negative (no non-negativity constraint).
     *
     * Required by routing processes that hold a bottomless store whose level can
     * be negative (e.g. the GR6J exponential store). The container content then
     * tracks the full routing storage, including the negative excursion, so the
     * discharge and the water balance stay consistent.
     *
     * @param allow true to allow negative content.
     */
    void SetAllowNegativeContent(bool allow = true) {
        _allowNegativeContent = allow;
    }

    /**
     * Check if the water container may hold negative content.
     *
     * @return true if negative content is allowed.
     */
    [[nodiscard]] bool AllowsNegativeContent() const {
        return _allowNegativeContent;
    }

    /**
     * Get the water content of the current object.
     *
     * @return water content [mm]
     */
    double GetContentWithChanges() const {
        if (_infiniteStorage) {
            return INFINITY;
        }

        return _content + _contentChangeDynamic + _contentChangeStatic;
    }

    /**
     * Get the water content of the current object with dynamic changes.
     *
     * @return water content [mm]
     */
    double GetContentWithDynamicChanges() const {
        if (_infiniteStorage) {
            return INFINITY;
        }

        return _content + _contentChangeDynamic;
    }

    /**
     * Get the water content of the current object without changes.
     *
     * @return water content [mm]
     */
    double GetContentWithoutChanges() const {
        if (_infiniteStorage) {
            return INFINITY;
        }

        return _content;
    }

    /**
     * Get the water content value pointer.
     *
     * @return pointer to the water content value
     */
    double* GetContentPointer() {
        return &_content;
    }

    /**
     * Set the initial state of the water container.
     *
     * @param value initial state [mm]
     */
    void SetInitialState(double value) {
        _initialState = value;
    }

    /**
     * Update the content of the water container.
     *
     * @param value new content [mm]
     */
    void UpdateContent(double value) {
        if (_infiniteStorage) {
            throw ModelConfigError("Trying to set the content of an infinite storage.");
        }

        _content = value;
    }

    /**
     * Get the filling ratio of the water container.
     *
     * @return filling ratio [0-1]
     */
    [[nodiscard]] double GetTargetFillingRatio() const;

    /**
     * Check if the water container is not empty.
     *
     * @return true if the water container is not empty, false otherwise
     */
    bool IsNotEmpty() const {
        double content = GetContentWithChanges();
        return GreaterThan(content, 0, EPSILON_F) && GreaterThan(content, 0, PRECISION);
    }

    /**
     * Check if the water container has an overflow process.
     *
     * @return true if the water container has an overflow process, false otherwise
     */
    bool HasOverflow() const {
        return _overflow != nullptr;
    }

    /**
     * Link the water container to an overflow process.
     *
     * @param overflow pointer to the overflow process
     */
    void LinkOverflow(Process* overflow) {
        _overflow = overflow;
    }

    /**
     * Attach incoming flux (non-owning; caller retains ownership).
     *
     * @param flux incoming flux (non-owning reference, owned by process)
     */
    void AttachFluxIn(Flux* flux) {
        assert(flux);
        _inputs.push_back(flux);
    }

    /**
     * Attach incoming flux and take ownership of it.
     * Used for forcing fluxes that are not owned by any process.
     *
     * @param flux incoming flux (ownership transferred)
     */
    void AttachFluxInOwned(std::unique_ptr<Flux> flux) {
        assert(flux);
        _inputs.push_back(flux.get());
        _ownedInputFluxes.push_back(std::move(flux));
    }

    /**
     * Sums the water amount from the different fluxes.
     *
     * @return sum of the water amount [mm]
     */
    virtual double SumIncomingFluxes() const;

    /**
     * Sums the change rates [mm/d] of the dynamic incoming fluxes (skipping the
     * forcing, static and instantaneous inputs). Valid during the change-rate
     * computation phase once the upstream (earlier-declared) bricks have been
     * processed, so their rates are linked to the fluxes. Mirrors the input handling
     * of ApplyConstraints and is used by inflow-dependent outflow processes (the
     * PREVAH SLOWCOMP overflow).
     *
     * @return the summed incoming change rate [mm/d].
     */
    double SumIncomingChangeRates() const;

    /**
     * Sum the amounts delivered this step by the inputs that carry an amount rather
     * than a rate (forcing, static and instantaneous fluxes), as long as the brick has
     * not booked them into its content yet. The counterpart of SumIncomingChangeRates:
     * together they give all the water reaching the container during the step.
     *
     * @return the summed incoming amount [mm], or 0 once the inputs are booked.
     */
    double SumIncomingAmounts() const;

    /**
     * Check if the water content is accessible.
     *
     * @return true if the content (including pending changes) is greater than zero.
     */
    virtual bool ContentAccessible() const;

    /**
     * Get the parent brick of the water container.
     *
     * @return pointer to the parent brick
     */
    Brick* GetParentBrick() const {
        return _parent;
    }

    /**
     * Check if the water container has any incoming fluxes.
     *
     * @return true if the water container has at least one incoming flux.
     */
    [[nodiscard]] bool HasIncomingFluxes() const {
        return !_inputs.empty();
    }

    /**
     * Check if the water container is an infinite storage.
     *
     * @return true if the water container is an infinite storage.
     */
    [[nodiscard]] bool IsInfiniteStorage() const {
        return _infiniteStorage;
    }

    /**
     * Check if the water container is empty.
     *
     * @return true if the water container is empty.
     */
    [[nodiscard]] bool IsEmpty() const {
        return !IsNotEmpty();
    }

    /**
     * Check if the water container has a parent brick.
     *
     * @return true if the water container has a parent brick.
     */
    [[nodiscard]] bool HasParentBrick() const {
        return _parent != nullptr;
    }

    /**
     * Check if the water container has a non-zero initial state.
     *
     * @return true if the water container has a non-zero initial state.
     */
    [[nodiscard]] bool HasInitialState() const {
        return !NearlyZero(_initialState, EPSILON_F);
    }

  private:
    /**
     * Classify the attached fluxes into the lists used by ApplyConstraints.
     *
     * The model structure (bricks, processes, fluxes) is fixed once the model is built, so
     * the classification is done once on the first constraint application and reused for
     * the whole simulation. ApplyConstraints sits on the innermost solver loop (once per
     * brick, per constraint sweep, per solver stage, per time step), so rebuilding these
     * lists there cost a heap allocation per call for nothing.
     */
    void BuildConstraintCache();

    struct OutgoingLink {
        Flux* flux;
        Process* process;  // non-owning; kept for error reporting
        bool priority;
    };

    bool _constraintCacheBuilt;                                     // the flux classification below is filled in
    std::vector<OutgoingLink> _outgoingFluxes;                      // outgoing fluxes of this container's processes
    std::vector<Flux*> _incomingRateFluxes;                         // incoming fluxes carrying a change rate
    std::vector<Flux*> _incomingAmountFluxes;                       // incoming forcing / static fluxes (amounts)
    std::vector<FluxToBrickInstantaneous*> _incomingInstantFluxes;  // incoming instantaneous fluxes

    double _content;               // [mm]
    double _contentChangeDynamic;  // [mm]
    double _contentChangeStatic;   // [mm]
    double _initialState;          // [mm]
    const float* _capacity;        // non-owning reference
    const double* _areaFraction;   // area fraction of the land cover represented (non-owning)
    bool _infiniteStorage;
    bool _allowNegativeContent;
    bool _inputsBooked;                                    // incoming amounts already in the content changes
    Brick* _parent;                                        // non-owning reference
    Process* _overflow;                                    // non-owning reference
    vector<Flux*> _inputs;                                 // non-owning references
    std::vector<std::unique_ptr<Flux>> _ownedInputFluxes;  // owning: forcing fluxes not owned by processes
};

#endif  // HYDROBRICKS_WATER_CONTAINER_H
