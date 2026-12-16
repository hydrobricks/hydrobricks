#include <gtest/gtest.h>

#include "HydroUnitProperty.h"

TEST(HydroUnitProperty, NativeUnitWhenNoneRequested) {
    HydroUnitProperty property("slope", 30.0, "deg");
    EXPECT_DOUBLE_EQ(property.GetValue(), 30.0);
    EXPECT_DOUBLE_EQ(property.GetValue("deg"), 30.0);
}

TEST(HydroUnitProperty, DegreeSpellingsAreEquivalent) {
    for (const string stored : {"deg", "degree", "degrees", "°"}) {
        HydroUnitProperty property("slope", 30.0, stored);
        for (const string requested : {"deg", "degree", "degrees", "°"}) {
            EXPECT_DOUBLE_EQ(property.GetValue(requested), 30.0) << stored << " -> " << requested;
        }
    }
}

TEST(HydroUnitProperty, DegreesConvertWhateverTheStoredSpelling) {
    // Every spelling of the stored unit must convert, not only 'deg' and 'degrees'.
    for (const string stored : {"deg", "degree", "degrees", "°"}) {
        HydroUnitProperty property("slope", 45.0, stored);
        EXPECT_NEAR(property.GetValue("radians"), constants::pi / 4.0, 1e-12) << stored;
        EXPECT_NEAR(property.GetValue("rad"), constants::pi / 4.0, 1e-12) << stored;
        EXPECT_NEAR(property.GetValue("m/m"), 1.0, 1e-12) << stored;
        EXPECT_NEAR(property.GetValue("percent"), 100.0, 1e-10) << stored;
    }
}

TEST(HydroUnitProperty, AreaConverts) {
    HydroUnitProperty property("area", 2.0e6, "m2");
    EXPECT_DOUBLE_EQ(property.GetValue("km2"), 2.0);
    EXPECT_DOUBLE_EQ(property.GetValue("ha"), 200.0);
}
