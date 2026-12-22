#include <gtest/gtest.h>

#include <limits>

#include "PotentialRadiation.h"

using namespace potential_radiation;

namespace {

constexpr double nanValue = std::numeric_limits<double>::quiet_NaN();
constexpr double toRad = constants::pi / 180.0;

/**
 * A 5 x 5 terrain: flat, at 0 m, except a 100 m high western column.
 */
struct WallTerrain {
    static constexpr int n = 5;
    vector<float> dem = vector<float>(n * n, 0.0f);
    vector<float> maskedDem;
    vector<float> cosSlope = vector<float>(n * n, 1.0f);
    vector<float> sinSlope = vector<float>(n * n, 0.0f);
    vector<float> aspectRad = vector<float>(n * n, 0.0f);

    WallTerrain() {
        for (int row = 0; row < n; ++row) {
            dem[row * n] = 100.0f;
        }
        maskedDem = dem;
    }

    [[nodiscard]] TerrainGrids<float> Grids() const {
        return {dem.data(), maskedDem.data(), cosSlope.data(), sinSlope.data(), aspectRad.data(), n, n, 10.0};
    }
};

/**
 * A sun position from its zenith and azimuth (from south, positive westwards) [°], as the Python layer builds it.
 * The octant and ray angle are those of a western sun (45° <= azimuth < 90°: WSW).
 */
SunPosition WesternSun(double zenith, double azimuth, double radiationFactor) {
    return {std::cos(zenith * toRad),
            std::sin(zenith * toRad),
            azimuth * toRad,
            radiationFactor,
            std::tan(zenith * toRad),
            std::tan(azimuth * toRad),
            5};
}

}  // namespace

TEST(PotentialRadiation, FlatTerrainReceivesTheFactorTimesTheZenithCosine) {
    WallTerrain terrain;
    const vector<SunPosition> positions = {WesternSun(60, 80, 1000), WesternSun(60, 80, 1000)};
    const vector<int> dayOffsets = {0, 2, 2};  // Two positions on the first day, none on the second.
    vector<double> sums(2 * WallTerrain::n * WallTerrain::n, -1);

    const double maxExcess = ComputeDailySums(terrain.Grids(), positions, dayOffsets, sums.data(), false);

    for (int i = 0; i < WallTerrain::n * WallTerrain::n; ++i) {
        EXPECT_NEAR(sums[i], 2 * 1000 * 0.5, 1e-9) << i;
        EXPECT_EQ(sums[WallTerrain::n * WallTerrain::n + i], 0.0) << i;
    }
    EXPECT_LT(maxExcess, 1e-12);
}

TEST(PotentialRadiation, WallShadowsTheCellsEastOfIt) {
    WallTerrain terrain;
    const SunPosition sun = WesternSun(80, 80, 1000);
    vector<double> shadows(WallTerrain::n * WallTerrain::n, -1);

    ComputeCastShadows(terrain.Grids(), sun, shadows.data());

    for (int row = 0; row < WallTerrain::n; ++row) {
        EXPECT_EQ(shadows[row * WallTerrain::n], 0.0) << row;
        for (int col = 1; col < WallTerrain::n; ++col) {
            EXPECT_EQ(shadows[row * WallTerrain::n + col], 1.0) << row << ", " << col;
        }
    }
}

TEST(PotentialRadiation, ShadowedCellsAndCellsOutsideTheCatchmentReceiveNothing) {
    WallTerrain terrain;
    terrain.maskedDem[0] = static_cast<float>(nanValue);  // The north-western cell is outside the catchment.
    const vector<SunPosition> positions = {WesternSun(80, 80, 1000)};
    const vector<int> dayOffsets = {0, 1};
    vector<double> sums(WallTerrain::n * WallTerrain::n, -1);
    vector<double> shadows(WallTerrain::n * WallTerrain::n, -1);

    ComputeDailySums(terrain.Grids(), positions, dayOffsets, sums.data(), true);
    ComputeCastShadows(terrain.Grids(), positions[0], shadows.data());

    EXPECT_TRUE(std::isnan(shadows[0]));
    EXPECT_EQ(sums[0], 0.0);
    for (int row = 1; row < WallTerrain::n; ++row) {
        EXPECT_NEAR(sums[row * WallTerrain::n], 1000 * std::cos(80 * toRad), 1e-9) << row;
    }
    for (int row = 0; row < WallTerrain::n; ++row) {
        for (int col = 1; col < WallTerrain::n; ++col) {
            EXPECT_EQ(sums[row * WallTerrain::n + col], 0.0) << row << ", " << col;
        }
    }
}

TEST(PotentialRadiation, SurfacesFacingAwayFromTheSunReceiveExactlyNothing) {
    WallTerrain terrain;
    // A 60° slope facing east (aspect -90° from south), under a low western sun.
    terrain.cosSlope.assign(terrain.cosSlope.size(), static_cast<float>(std::cos(60 * toRad)));
    terrain.sinSlope.assign(terrain.sinSlope.size(), static_cast<float>(std::sin(60 * toRad)));
    terrain.aspectRad.assign(terrain.aspectRad.size(), static_cast<float>(-90 * toRad));
    const vector<SunPosition> positions = {WesternSun(80, 80, 1000)};
    const vector<int> dayOffsets = {0, 1};
    vector<double> sums(WallTerrain::n * WallTerrain::n, -1);

    ComputeDailySums(terrain.Grids(), positions, dayOffsets, sums.data(), false);

    for (double sum : sums) {
        EXPECT_EQ(sum, 0.0);
    }
}

TEST(PotentialRadiation, MissingTerrainValuesCountAsZero) {
    WallTerrain terrain;
    terrain.cosSlope[7] = static_cast<float>(nanValue);
    const vector<SunPosition> positions = {WesternSun(60, 80, 1000)};
    const vector<int> dayOffsets = {0, 1};
    vector<double> sums(WallTerrain::n * WallTerrain::n, -1);

    ComputeDailySums(terrain.Grids(), positions, dayOffsets, sums.data(), false);

    EXPECT_EQ(sums[7], 0.0);
    EXPECT_NEAR(sums[8], 1000 * 0.5, 1e-9);
}

TEST(PotentialRadiation, DoubleGridsGiveTheSameSums) {
    WallTerrain terrain;
    const vector<double> dem(terrain.dem.begin(), terrain.dem.end());
    const vector<double> cosSlope(terrain.cosSlope.begin(), terrain.cosSlope.end());
    const vector<double> sinSlope(terrain.sinSlope.begin(), terrain.sinSlope.end());
    const vector<double> aspectRad(terrain.aspectRad.begin(), terrain.aspectRad.end());
    const TerrainGrids<double> grids{dem.data(),       dem.data(),     cosSlope.data(), sinSlope.data(),
                                     aspectRad.data(), WallTerrain::n, WallTerrain::n,  10.0};
    const vector<SunPosition> positions = {WesternSun(80, 80, 1000), WesternSun(50, 60, 900)};
    const vector<int> dayOffsets = {0, 2};
    vector<double> sumsFloat(WallTerrain::n * WallTerrain::n);
    vector<double> sumsDouble(WallTerrain::n * WallTerrain::n);

    ComputeDailySums(terrain.Grids(), positions, dayOffsets, sumsFloat.data(), true);
    ComputeDailySums(grids, positions, dayOffsets, sumsDouble.data(), true);

    EXPECT_EQ(sumsFloat, sumsDouble);
}

TEST(PotentialRadiation, SumsDoNotDependOnTheNumberOfThreads) {
    WallTerrain terrain;
    terrain.aspectRad.assign(terrain.aspectRad.size(), static_cast<float>(30 * toRad));
    terrain.sinSlope.assign(terrain.sinSlope.size(), static_cast<float>(std::sin(20 * toRad)));
    terrain.cosSlope.assign(terrain.cosSlope.size(), static_cast<float>(std::cos(20 * toRad)));
    vector<SunPosition> positions;
    vector<int> dayOffsets = {0};
    for (int day = 0; day < 7; ++day) {
        for (int step = 0; step <= day; ++step) {
            positions.push_back(WesternSun(40 + 5 * step, 50 + 5 * day, 900 + day));
        }
        dayOffsets.push_back(static_cast<int>(positions.size()));
    }
    const size_t nValues = 7 * WallTerrain::n * WallTerrain::n;
    vector<double> oneThread(nValues);
    vector<double> fourThreads(nValues);

    ComputeDailySums(terrain.Grids(), positions, dayOffsets, oneThread.data(), true, 1);
    ComputeDailySums(terrain.Grids(), positions, dayOffsets, fourThreads.data(), true, 4);

    EXPECT_EQ(oneThread, fourThreads);
}

TEST(PotentialRadiation, InvalidInputsAreRejected) {
    WallTerrain terrain;
    vector<double> sums(WallTerrain::n * WallTerrain::n);
    vector<SunPosition> positions = {WesternSun(60, 80, 1000)};

    const vector<int> decreasing = {0, 1, 0};
    EXPECT_THROW(ComputeDailySums(terrain.Grids(), positions, decreasing, sums.data(), false), InputError);
    const vector<int> beyondPositions = {0, 2};
    EXPECT_THROW(ComputeDailySums(terrain.Grids(), positions, beyondPositions, sums.data(), false), InputError);

    positions[0].octant = 8;
    const vector<int> dayOffsets = {0, 1};
    EXPECT_THROW(ComputeDailySums(terrain.Grids(), positions, dayOffsets, sums.data(), true), InputError);
    EXPECT_THROW(ComputeCastShadows(terrain.Grids(), positions[0], sums.data()), InputError);
}
