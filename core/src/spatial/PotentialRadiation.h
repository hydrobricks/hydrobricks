#ifndef HYDROBRICKS_POTENTIAL_RADIATION_H
#define HYDROBRICKS_POTENTIAL_RADIATION_H

#include "Includes.h"

/**
 * Kernel of the daily potential clear-sky direct solar radiation (Hock, 1999), with cast shadows.
 *
 * The Python layer (PotentialSolarRadiation.calculate_daily_potential_radiation) prepares the terrain grids and the
 * scalar terms of every sun position; this kernel does the per-cell work, which the Python layer can also do itself
 * (its fallback). Both follow the same operations in double precision, in the same order: their results are the
 * same, up to the rounding of the cosine function.
 */
namespace potential_radiation {

/**
 * The scalar terms of one sun position, computed by the Python layer.
 */
struct SunPosition {
    double cosZenith;        // Cosine of the solar zenith.
    double sinZenith;        // Sine of the solar zenith.
    double azimuthRad;       // Solar azimuth (from south) [rad].
    double radiationFactor;  // Clear-sky direct radiation on a surface normal to the sun rays [W/m2].
    double tanZenith;        // Tangent of the solar zenith.
    double rayAngle;         // Tangent of the angle of the solar rays to the grid, in their octant (>= 0).
    int octant;              // Octant of the azimuth (0: NNE to 7: NNW), as in the Python cast shadows.
};

/**
 * The terrain grids, row-major, all of nRows x nCols cells. T is float or double: the values are used in double
 * precision either way.
 */
template <typename T>
struct TerrainGrids {
    const T* dem;        // DEM over the whole extent (the surrounding topography casts shadows too).
    const T* maskedDem;  // DEM with NaN outside the catchment.
    const T* cosSlope;   // Cosine of the slope.
    const T* sinSlope;   // Sine of the slope.
    const T* aspectRad;  // Aspect from south [rad].
    int nRows;
    int nCols;
    double pixelSize;
};

/**
 * Sum, for each day, the potential radiation of its sun positions (a missing value counts as 0).
 *
 * The days are computed one after the other: callers run several calls (blocks of days) in parallel threads.
 *
 * @param grids The terrain grids.
 * @param positions The sun positions of all the days (only those with the sun above the horizon).
 * @param dayOffsets The index of the first position of each day in positions, and their total count at the end
 * (nDays + 1 values).
 * @param dailySums Output: nDays x nRows x nCols sums, row-major.
 * @param withCastShadows Whether to account for the shadows cast by the surrounding topography.
 * @return The largest excess of the cosine of the incidence angle over 1 (before clipping), as a check of the
 * trigonometric terms (-inf if no value was computed).
 */
template <typename T>
double ComputeDailySums(const TerrainGrids<T>& grids, std::span<const SunPosition> positions,
                        std::span<const int> dayOffsets, double* dailySums, bool withCastShadows);

/**
 * The cast shadows of one sun position (1: shadowed, 0: sunlit, NaN outside the catchment).
 *
 * @param grids The terrain grids (the slope and aspect are not used).
 * @param position The sun position.
 * @param shadows Output: nRows x nCols values.
 */
template <typename T>
void ComputeCastShadows(const TerrainGrids<T>& grids, const SunPosition& position, double* shadows);

}  // namespace potential_radiation

#endif  // HYDROBRICKS_POTENTIAL_RADIATION_H
