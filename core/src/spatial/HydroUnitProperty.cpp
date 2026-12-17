#include "HydroUnitProperty.h"

#include <utility>

HydroUnitProperty::HydroUnitProperty()
    : _value(NAN_D) {}

HydroUnitProperty::HydroUnitProperty(string name, double value, string unit)
    : _name(std::move(name)),
      _unit(std::move(unit)),
      _value(value) {}

HydroUnitProperty::HydroUnitProperty(string name, string valueString, string unit)
    : _name(std::move(name)),
      _unit(std::move(unit)),
      _value(NAN_D),
      _valueString(std::move(valueString)) {}

namespace {

bool IsDegrees(std::string_view unit) {
    return unit == "degrees" || unit == "degree" || unit == "deg" || unit == "°";
}

}  // namespace

double HydroUnitProperty::GetValue(std::string_view unit) const {
    // An empty requested unit means "native units": return the stored value as-is.
    if (unit.empty() || _unit == unit) {
        return _value;
    }
    if (IsDegrees(_unit)) {
        if (IsDegrees(unit)) {
            return _value;
        }
        if (unit == "radians" || unit == "rad") {
            return _value * constants::pi / 180.0;
        }
        if (unit == "percent" || unit == "%") {
            return 100 * tan(_value * constants::pi / 180.0);
        }
        if (unit == "m/m" || unit == "m_per_m") {
            return tan(_value * constants::pi / 180.0);
        }
    }
    if (_unit == "m2" || _unit == "m^2") {
        if (unit == "ha") {
            return _value / 10000.0;
        }
        if (unit == "km2" || unit == "km^2") {
            return _value / 1000000.0;
        }
    }
    LogError("The unit '{}' is not supported for the property '{}'.", unit, _name);

    return NAN_D;
}

string HydroUnitProperty::GetValueString() const {
    if (_valueString.empty()) {
        LogError("The value (string) for the property '{}' is empty.", _name);
    }

    return _valueString;
}
