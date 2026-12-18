#include "PotentialRadiation.h"

#include <cstdint>
#include <limits>

namespace potential_radiation {

namespace {

constexpr double nan = std::numeric_limits<double>::quiet_NaN();

/**
 * Whether the reference index (along the solar rays) of the octant is the row (else the column).
 */
constexpr bool RefIsRow(int octant) {
    return octant == 0 || octant == 3 || octant == 4 || octant == 7;
}

/**
 * The reference index (along the solar rays) and the base ray index of a cell, for the octant of the azimuth. These
 * are the index grids of the Python cast shadows (xv: row, yv: column, reversed with [::-1]).
 */
template <int Octant>
inline void RayIndices(int row, int col, int nRows, int nCols, int& ref, int& base) {
    const int rowRev = nRows - 1 - row;
    const int colRev = nCols - 1 - col;
    if constexpr (Octant == 0) {  // NNE: ref = xv, base = yv[:, ::-1]
        ref = row;
        base = colRev;
    } else if constexpr (Octant == 1) {  // ENE: ref = yv[:, ::-1], base = xv
        ref = colRev;
        base = row;
    } else if constexpr (Octant == 2) {  // ESE: ref = yv[:, ::-1], base = xv[::-1, :]
        ref = colRev;
        base = rowRev;
    } else if constexpr (Octant == 3) {  // SSE: ref = xv[::-1, :], base = yv[:, ::-1]
        ref = rowRev;
        base = colRev;
    } else if constexpr (Octant == 4) {  // SSW: ref = xv[::-1, :], base = yv
        ref = rowRev;
        base = col;
    } else if constexpr (Octant == 5) {  // WSW: ref = yv, base = xv[::-1, :]
        ref = col;
        base = rowRev;
    } else if constexpr (Octant == 6) {  // WNW: ref = yv, base = xv
        ref = col;
        base = row;
    } else {  // NNW: ref = xv, base = yv
        ref = row;
        base = col;
    }
}

/**
 * Buffers of one call, reused from one sun position to the next.
 */
struct Workspace {
    vector<double> refShift;   // ref / angle, for each reference index.
    vector<double> baseShift;  // base / angle, for each base index.
    vector<double> mapped;     // Tilted DEM, reference index (rows) x ray (columns).
    vector<double> running;    // Running maximum of each ray.
    vector<uint8_t> shadowed;  // Whether each mapped value is below the running maximum of its ray.
};

/**
 * The shadow geometry of one sun position: the rays of the cells, and which of them are shadowed.
 *
 * The steps follow PotentialSolarRadiation._cast_shadows, with the same floating-point operations: a cell is on the
 * ray trunc(base - ref / angle - min) + 1, its tilted elevation is dem + (base / angle + ref) * pixel / tan(zenith),
 * and it is shadowed when the running maximum (NaN ignored, as np.fmax) of the tilted elevations up its ray is above
 * its own. The extremes of the ray positions are those of the corner cells (the rounding is monotonic), so they are
 * not searched for.
 */
template <int Octant>
class ShadowMap {
  public:
    template <typename T>
    ShadowMap(const TerrainGrids<T>& grids, const SunPosition& position, Workspace& ws)
        : _nRows(grids.nRows),
          _nCols(grids.nCols),
          _ws(ws) {
        constexpr bool refIsRow = RefIsRow(Octant);
        const double angle = position.rayAngle;
        _nRefs = refIsRow ? _nRows : _nCols;
        const int nBases = refIsRow ? _nCols : _nRows;

        // ref / angle for each reference index, and the smallest ray position: base 0 at the largest ref.
        _ws.refShift.resize(_nRefs);
        for (int ref = 0; ref < _nRefs; ++ref) {
            _ws.refShift[ref] = static_cast<double>(ref) / angle;
        }
        _ws.baseShift.resize(nBases);
        for (int base = 0; base < nBases; ++base) {
            _ws.baseShift[base] = static_cast<double>(base) / angle;
        }
        _minOffset = 0.0 - _ws.refShift[_nRefs - 1];
        // The largest ray id is that of the largest base at ref 0 (ids start at 1; id 0 stays unused).
        _nRays = RayId(nBases - 1, 0) + 1;

        // Map the tilted DEM. Cells sharing a reference index are visited in the grid (row-major) order, so that the
        // last cell written to a mapped value wins, as in the numpy assignment.
        const size_t nMapped = static_cast<size_t>(_nRefs) * _nRays;
        _ws.mapped.assign(nMapped, nan);
        auto mapCell = [&](int row, int col) {
            int ref, base;
            RayIndices<Octant>(row, col, _nRows, _nCols, ref, base);
            double tilt = _ws.baseShift[base];
            tilt += static_cast<double>(ref);
            tilt *= grids.pixelSize;
            tilt /= position.tanZenith;
            const size_t cell = static_cast<size_t>(row) * _nCols + col;
            _ws.mapped[MappedIndex(ref, base)] = static_cast<double>(grids.dem[cell]) + tilt;
        };
        if constexpr (refIsRow) {
            for (int row = 0; row < _nRows; ++row) {
                for (int col = 0; col < _nCols; ++col) {
                    mapCell(row, col);
                }
            }
        } else {
            for (int col = 0; col < _nCols; ++col) {
                for (int row = 0; row < _nRows; ++row) {
                    mapCell(row, col);
                }
            }
        }

        // Running maximum along the rays, all the rays at once (one reference index after the other).
        _ws.shadowed.resize(nMapped);
        _ws.running.assign(_ws.mapped.begin(), _ws.mapped.begin() + _nRays);
        std::fill(_ws.shadowed.begin(), _ws.shadowed.begin() + _nRays, uint8_t{0});
        double* running = _ws.running.data();
        for (int ref = 1; ref < _nRefs; ++ref) {
            const double* values = _ws.mapped.data() + static_cast<size_t>(ref) * _nRays;
            uint8_t* shadowed = _ws.shadowed.data() + static_cast<size_t>(ref) * _nRays;
            for (int ray = 0; ray < _nRays; ++ray) {
                // np.fmax: the other value when one is NaN (written out, as std::fmax is not inlined everywhere).
                const double value = values[ray];
                const double previous = running[ray];
                const double maximum = (value > previous || previous != previous) ? value : previous;
                running[ray] = maximum;
                shadowed[ray] = maximum > value ? 1 : 0;
            }
        }
    }

    /**
     * Whether the cell is shadowed.
     */
    [[nodiscard]] bool IsShadowed(int row, int col) const {
        int ref, base;
        RayIndices<Octant>(row, col, _nRows, _nCols, ref, base);
        return _ws.shadowed[MappedIndex(ref, base)] != 0;
    }

  private:
    int _nRows;
    int _nCols;
    int _nRefs = 0;
    int _nRays = 0;
    double _minOffset = 0;
    Workspace& _ws;

    [[nodiscard]] int RayId(int base, int ref) const {
        const double offset = static_cast<double>(base) - _ws.refShift[ref];
        return static_cast<int>(offset - _minOffset) + 1;
    }

    [[nodiscard]] size_t MappedIndex(int ref, int base) const {
        return static_cast<size_t>(ref) * _nRays + RayId(base, ref);
    }
};

/**
 * Add the potential radiation of one sun position to the sum of its day. The operations follow
 * PotentialSolarRadiation._cos_incidence_from_terms and _calculate_radiation_hock_equation. With the cast shadows, a
 * cell outside the catchment or shadowed adds nothing (its value is NaN or 0 in the Python implementation), so its
 * incidence is not computed: the check of the cosine covers the cells that add to the sum.
 */
template <typename T, typename Shadows>
double AddSunPosition(const TerrainGrids<T>& grids, const SunPosition& position, const Shadows* shadows,
                      double* daySum) {
    double maxExcess = -std::numeric_limits<double>::infinity();
    for (int row = 0; row < grids.nRows; ++row) {
        const size_t rowStart = static_cast<size_t>(row) * grids.nCols;
        for (int col = 0; col < grids.nCols; ++col) {
            const size_t i = rowStart + col;
            if (shadows != nullptr && (std::isnan(grids.maskedDem[i]) || shadows->IsShadowed(row, col))) {
                continue;
            }
            const double cosineTerm = position.cosZenith * static_cast<double>(grids.cosSlope[i]) +
                                      position.sinZenith * static_cast<double>(grids.sinSlope[i]) *
                                          std::cos(position.azimuthRad - static_cast<double>(grids.aspectRad[i]));
            if (std::isnan(cosineTerm)) {
                continue;  // Counts as 0 in the sum.
            }
            maxExcess = std::max(maxExcess, std::abs(cosineTerm) - 1);

            // The incidence angle is capped at 90°: the cosine is between 0 and 1.
            const double cosIncidence = std::min(std::max(cosineTerm, 0.0), 1.0);
            const double radiation = position.radiationFactor * cosIncidence;
            if (!std::isnan(radiation)) {
                daySum[i] += radiation;
            }
        }
    }
    return maxExcess;
}

template <typename T, int Octant>
double AddSunPositionWithShadows(const TerrainGrids<T>& grids, const SunPosition& position, Workspace& ws,
                                 double* daySum) {
    const ShadowMap<Octant> shadows(grids, position, ws);
    return AddSunPosition(grids, position, &shadows, daySum);
}

template <typename T>
double AddSunPositionWithShadows(const TerrainGrids<T>& grids, const SunPosition& position, Workspace& ws,
                                 double* daySum) {
    switch (position.octant) {
        case 0:
            return AddSunPositionWithShadows<T, 0>(grids, position, ws, daySum);
        case 1:
            return AddSunPositionWithShadows<T, 1>(grids, position, ws, daySum);
        case 2:
            return AddSunPositionWithShadows<T, 2>(grids, position, ws, daySum);
        case 3:
            return AddSunPositionWithShadows<T, 3>(grids, position, ws, daySum);
        case 4:
            return AddSunPositionWithShadows<T, 4>(grids, position, ws, daySum);
        case 5:
            return AddSunPositionWithShadows<T, 5>(grids, position, ws, daySum);
        case 6:
            return AddSunPositionWithShadows<T, 6>(grids, position, ws, daySum);
        default:
            return AddSunPositionWithShadows<T, 7>(grids, position, ws, daySum);
    }
}

template <typename T, int Octant>
void CastShadows(const TerrainGrids<T>& grids, const SunPosition& position, double* out) {
    Workspace ws;
    const ShadowMap<Octant> shadows(grids, position, ws);
    for (int row = 0; row < grids.nRows; ++row) {
        for (int col = 0; col < grids.nCols; ++col) {
            const size_t i = static_cast<size_t>(row) * grids.nCols + col;
            out[i] = std::isnan(grids.maskedDem[i]) ? nan : (shadows.IsShadowed(row, col) ? 1.0 : 0.0);
        }
    }
}

}  // namespace

template <typename T>
double ComputeDailySums(const TerrainGrids<T>& grids, std::span<const SunPosition> positions,
                        std::span<const int> dayOffsets, double* dailySums, bool withCastShadows) {
    const size_t nCells = static_cast<size_t>(grids.nRows) * grids.nCols;
    const int nDays = static_cast<int>(dayOffsets.size()) - 1;
    double maxExcess = -std::numeric_limits<double>::infinity();

    // The days run one after the other: the caller runs several calls in parallel threads (the core does not use
    // std::thread, as its Process.h shadows the <process.h> that <thread> includes on Windows).
    Workspace ws;
    for (int day = 0; day < nDays; ++day) {
        double* daySum = dailySums + static_cast<size_t>(day) * nCells;
        std::fill(daySum, daySum + nCells, 0.0);
        for (int j = dayOffsets[day]; j < dayOffsets[day + 1]; ++j) {
            const double excess = withCastShadows
                                      ? AddSunPositionWithShadows(grids, positions[j], ws, daySum)
                                      : AddSunPosition<T, ShadowMap<0>>(grids, positions[j], nullptr, daySum);
            maxExcess = std::max(maxExcess, excess);
        }
    }
    return maxExcess;
}

template <typename T>
void ComputeCastShadows(const TerrainGrids<T>& grids, const SunPosition& position, double* shadows) {
    switch (position.octant) {
        case 0:
            return CastShadows<T, 0>(grids, position, shadows);
        case 1:
            return CastShadows<T, 1>(grids, position, shadows);
        case 2:
            return CastShadows<T, 2>(grids, position, shadows);
        case 3:
            return CastShadows<T, 3>(grids, position, shadows);
        case 4:
            return CastShadows<T, 4>(grids, position, shadows);
        case 5:
            return CastShadows<T, 5>(grids, position, shadows);
        case 6:
            return CastShadows<T, 6>(grids, position, shadows);
        default:
            return CastShadows<T, 7>(grids, position, shadows);
    }
}

template double ComputeDailySums<float>(const TerrainGrids<float>&, std::span<const SunPosition>, std::span<const int>,
                                        double*, bool);
template double ComputeDailySums<double>(const TerrainGrids<double>&, std::span<const SunPosition>,
                                         std::span<const int>, double*, bool);
template void ComputeCastShadows<float>(const TerrainGrids<float>&, const SunPosition&, double*);
template void ComputeCastShadows<double>(const TerrainGrids<double>&, const SunPosition&, double*);

}  // namespace potential_radiation
