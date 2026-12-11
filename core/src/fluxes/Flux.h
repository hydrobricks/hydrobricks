#ifndef HYDROBRICKS_FLUX_H
#define HYDROBRICKS_FLUX_H

#include "../base/ContentTypes.h"
#include "Includes.h"

class Modifier;

class Flux {
  public:
    explicit Flux();

    virtual ~Flux() = default;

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
     * Reset the flux to its initial state.
     */
    virtual void Reset();

    /**
     * Get the amount of water outgoing the flux.
     *
     * @return the amount of water outgoing the flux
     */
    virtual double GetAmount() = 0;

    /**
     * Set the water amount of the flux.
     *
     * @param amount the water amount of the flux.
     */
    virtual void UpdateFlux(double amount);

    /**
     * Link the flux to a change rate value pointer.
     *
     * @param rate the change rate value pointer.
     */
    void LinkChangeRate(double* rate) {
        _changeRate = rate;
    }

    /**
     * Get the change rate value pointer.
     *
     * @return the change rate value pointer.
     */
    double* GetChangeRatePointer() {
        return _changeRate;
    }

    /**
     * Get a pointer to the water amount of the flux.
     *
     * @return a pointer to the water amount of the flux.
     */
    double* GetAmountPointer() {
        return &_amount;
    }

    /**
     * Get the water amount that left the source container, before the weighting by
     * the unit area and land cover fractions (the inverse of UpdateFlux). The amount
     * of a flux to the outlet is weighted by the unit area fraction; a process that
     * books what its container delivered must use this one.
     *
     * @return the unweighted water amount of the flux (the weighted one if the
     * fraction is nil, nothing being recoverable then).
     */
    [[nodiscard]] double GetUnweightedAmount() const {
        if (_fractionTotal < 1.0 && _fractionTotal > 0.0) {
            return _amount / _fractionTotal;
        }
        return _amount;
    }

    /**
     * Check if the flux is a forcing.
     *
     * @return true if the flux is a forcing.
     */
    virtual bool IsForcing() const {
        return false;
    }

    /**
     * Check if the flux is instantaneous.
     *
     * @return true if the flux is instantaneous.
     */
    virtual bool IsInstantaneous() const {
        return false;
    }

    /**
     * Set the flux as static.
     */
    void SetAsStatic() {
        _static = true;
    }

    /**
     * Check if the flux is static.
     *
     * @return true if the flux is static.
     */
    [[nodiscard]] bool IsStatic() const {
        return _static;
    }

    /**
     * Check if the flux needs weighting.
     *
     * @return true if the flux needs weighting.
     */
    [[nodiscard]] bool NeedsWeighting() const {
        return _needsWeighting;
    }

    /**
     * Set the flux as needing weighting.
     *
     * @param value true if the flux needs weighting.
     */
    void NeedsWeighting(bool value) {
        _needsWeighting = value;
    }

    /**
     * Set the fraction of the unit area.
     *
     * @param value the fraction of the unit area.
     */
    void SetFractionUnitArea(double value) {
        _fractionUnitArea = value;
        UpdateFractionTotal();
    }

    /**
     * Get the fraction of the unit area.
     *
     * @return the fraction of the unit area.
     */
    [[nodiscard]] double GetFractionUnitArea() const {
        return _fractionUnitArea;
    }

    /**
     * Set the fraction of the land cover.
     *
     * @param value the fraction of the land cover.
     */
    void SetFractionLandCover(double value) {
        _fractionLandCover = value;
        UpdateFractionTotal();
    }

    /**
     * Update the fraction total.
     */
    void UpdateFractionTotal() {
        _fractionTotal = _fractionUnitArea * _fractionLandCover;
    }

    /**
     * Get the flux type.
     *
     * @return the flux type.
     */
    ContentType GetType() const {
        return _type;
    }

    /**
     * Set the flux type.
     *
     * @param type the flux type.
     */
    void SetType(const ContentType type) {
        _type = type;
    }

    /**
     * Check if the flux has a change rate linked.
     *
     * @return true if the flux has a change rate pointer.
     */
    [[nodiscard]] bool HasChangeRate() const {
        return _changeRate != nullptr;
    }

    /**
     * Check if the flux has a modifier.
     *
     * @return true if the flux has a modifier.
     */
    [[nodiscard]] bool HasModifier() const {
        return _modifier != nullptr;
    }

  protected:
    double _amount{};
    double* _changeRate{};  // non-owning reference
    bool _static{};
    bool _needsWeighting{};
    double _fractionUnitArea{1.0};
    double _fractionLandCover{1.0};
    double _fractionTotal{1.0};
    Modifier* _modifier{};
    ContentType _type{ContentType::Water};
};

#endif  // HYDROBRICKS_FLUX_H
