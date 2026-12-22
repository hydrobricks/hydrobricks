#include "PotentialRadiation.h"

#include <atomic>
#include <cstdint>
#include <exception>
#include <limits>
#include <thread>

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
    vector<int> bandStart;     // First ray of the cells of each reference index.
    vector<int> bandEnd;       // Past the last ray of the cells of each reference index.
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

        // The cells of a reference index lie on a band of consecutive rays (the ray id increases with the base): only
        // the bands are filled and scanned. The other values are NaN in the numpy implementation, which changes
        // neither the running maximum (np.fmax ignores NaN) nor any cell (no cell lies on them).
        const size_t nMapped = static_cast<size_t>(_nRefs) * _nRays;
        _ws.mapped.resize(nMapped);
        _ws.shadowed.resize(nMapped);
        _ws.bandStart.resize(_nRefs);
        _ws.bandEnd.resize(_nRefs);
        for (int ref = 0; ref < _nRefs; ++ref) {
            _ws.bandStart[ref] = RayId(0, ref);
            _ws.bandEnd[ref] = RayId(nBases - 1, ref) + 1;
            double* row = _ws.mapped.data() + static_cast<size_t>(ref) * _nRays;
            std::fill(row + _ws.bandStart[ref], row + _ws.bandEnd[ref], nan);
        }

        // Map the tilted DEM. Cells sharing a reference index are visited in the grid (row-major) order, so that the
        // last cell written to a mapped value wins, as in the numpy assignment.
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
        // The maximum starts as NaN: the first value of a ray is its own maximum, and is not shadowed.
        _ws.running.assign(_nRays, nan);
        double* running = _ws.running.data();
        for (int ref = 0; ref < _nRefs; ++ref) {
            const double* values = _ws.mapped.data() + static_cast<size_t>(ref) * _nRays;
            uint8_t* shadowed = _ws.shadowed.data() + static_cast<size_t>(ref) * _nRays;
            for (int ray = _ws.bandStart[ref]; ray < _ws.bandEnd[ref]; ++ray) {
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
 * The cosine and sine of the aspect of each cell, computed once for all the sun positions.
 */
struct AspectTerms {
    vector<double> cosAspect;
    vector<double> sinAspect;

    template <typename T>
    explicit AspectTerms(const TerrainGrids<T>& grids) {
        const size_t nCells = static_cast<size_t>(grids.nRows) * grids.nCols;
        cosAspect.resize(nCells);
        sinAspect.resize(nCells);
        for (size_t i = 0; i < nCells; ++i) {
            const auto aspect = static_cast<double>(grids.aspectRad[i]);
            cosAspect[i] = std::cos(aspect);
            sinAspect[i] = std::sin(aspect);
        }
    }
};

/**
 * Add the potential radiation of one sun position to the sum of its day. The terms follow
 * PotentialSolarRadiation._cos_incidence_from_terms and _calculate_radiation_hock_equation, with
 * cos(azimuth - aspect) expanded as cos(azimuth) cos(aspect) + sin(azimuth) sin(aspect): no cosine per cell, and
 * the values differ from the Python ones by rounding only. With the cast shadows, a cell outside the catchment or
 * shadowed adds nothing (its value is NaN or 0 in the Python implementation), so its incidence is not computed: the
 * check of the cosine covers the cells that add to the sum.
 */
template <typename T, typename Shadows>
double AddSunPosition(const TerrainGrids<T>& grids, const AspectTerms& aspect, const SunPosition& position,
                      const Shadows* shadows, double* daySum) {
    const double cosAzimuth = std::cos(position.azimuthRad);
    const double sinAzimuth = std::sin(position.azimuthRad);
    double maxExcess = -std::numeric_limits<double>::infinity();
    for (int row = 0; row < grids.nRows; ++row) {
        const size_t rowStart = static_cast<size_t>(row) * grids.nCols;
        for (int col = 0; col < grids.nCols; ++col) {
            const size_t i = rowStart + col;
            if (shadows != nullptr && (std::isnan(grids.maskedDem[i]) || shadows->IsShadowed(row, col))) {
                continue;
            }
            const double cosAzimuthToAspect = cosAzimuth * aspect.cosAspect[i] + sinAzimuth * aspect.sinAspect[i];
            const double cosineTerm = position.cosZenith * static_cast<double>(grids.cosSlope[i]) +
                                      position.sinZenith * static_cast<double>(grids.sinSlope[i]) * cosAzimuthToAspect;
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
double AddSunPositionWithShadows(const TerrainGrids<T>& grids, const AspectTerms& aspect, const SunPosition& position,
                                 Workspace& ws, double* daySum) {
    const ShadowMap<Octant> shadows(grids, position, ws);
    return AddSunPosition(grids, aspect, position, &shadows, daySum);
}

template <typename T>
double AddSunPositionWithShadows(const TerrainGrids<T>& grids, const AspectTerms& aspect, const SunPosition& position,
                                 Workspace& ws, double* daySum) {
    switch (position.octant) {
        case 0:
            return AddSunPositionWithShadows<T, 0>(grids, aspect, position, ws, daySum);
        case 1:
            return AddSunPositionWithShadows<T, 1>(grids, aspect, position, ws, daySum);
        case 2:
            return AddSunPositionWithShadows<T, 2>(grids, aspect, position, ws, daySum);
        case 3:
            return AddSunPositionWithShadows<T, 3>(grids, aspect, position, ws, daySum);
        case 4:
            return AddSunPositionWithShadows<T, 4>(grids, aspect, position, ws, daySum);
        case 5:
            return AddSunPositionWithShadows<T, 5>(grids, aspect, position, ws, daySum);
        case 6:
            return AddSunPositionWithShadows<T, 6>(grids, aspect, position, ws, daySum);
        default:
            return AddSunPositionWithShadows<T, 7>(grids, aspect, position, ws, daySum);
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

template <typename T>
void CheckGrids(const TerrainGrids<T>& grids) {
    if (grids.nRows <= 0 || grids.nCols <= 0 || grids.dem == nullptr || grids.maskedDem == nullptr) {
        throw InputError("The terrain grids must not be empty.");
    }
    if (!(grids.pixelSize > 0)) {
        throw InputError("The pixel size must be positive.");
    }
}

void CheckSunPosition(const SunPosition& position) {
    if (position.octant < 0 || position.octant > 7) {
        throw InputError(std::format("The octant must be within 0 and 7 (got {}).", position.octant));
    }
    if (!(position.rayAngle > 0) || !(position.tanZenith > 0)) {
        throw InputError("The ray angle and the tangent of the zenith must be positive.");
    }
}

}  // namespace

template <typename T>
double ComputeDailySums(const TerrainGrids<T>& grids, std::span<const SunPosition> positions,
                        std::span<const int> dayOffsets, double* dailySums, bool withCastShadows, int nThreads) {
    CheckGrids(grids);
    if (grids.cosSlope == nullptr || grids.sinSlope == nullptr || grids.aspectRad == nullptr) {
        throw InputError("The slope and aspect grids are missing.");
    }
    if (dayOffsets.empty()) {
        throw InputError("The day offsets must hold at least one value.");
    }
    for (size_t d = 0; d < dayOffsets.size(); ++d) {
        if (dayOffsets[d] < 0 || static_cast<size_t>(dayOffsets[d]) > positions.size() ||
            (d > 0 && dayOffsets[d] < dayOffsets[d - 1])) {
            throw InputError("The day offsets must increase within the sun positions.");
        }
    }
    if (withCastShadows) {
        for (const auto& position : positions) {
            CheckSunPosition(position);
        }
    }

    const size_t nCells = static_cast<size_t>(grids.nRows) * grids.nCols;
    const int nDays = static_cast<int>(dayOffsets.size()) - 1;
    if (nDays == 0) {
        return -std::numeric_limits<double>::infinity();
    }
    const AspectTerms aspect(grids);

    // The days are independent: the threads take them one after the other. Each day is computed whole by one
    // thread, so the result does not depend on the number of threads.
    std::atomic<int> nextDay{0};
    auto worker = [&]() {
        Workspace ws;
        double maxExcess = -std::numeric_limits<double>::infinity();
        for (int day = nextDay++; day < nDays; day = nextDay++) {
            double* daySum = dailySums + static_cast<size_t>(day) * nCells;
            std::fill(daySum, daySum + nCells, 0.0);
            for (int j = dayOffsets[day]; j < dayOffsets[day + 1]; ++j) {
                const double excess =
                    withCastShadows ? AddSunPositionWithShadows(grids, aspect, positions[j], ws, daySum)
                                    : AddSunPosition<T, ShadowMap<0>>(grids, aspect, positions[j], nullptr, daySum);
                maxExcess = std::max(maxExcess, excess);
            }
        }
        return maxExcess;
    };

    nThreads = std::clamp(nThreads, 1, nDays);
    if (nThreads == 1) {
        return worker();
    }
    vector<double> maxExcess(nThreads);
    vector<std::exception_ptr> errors(nThreads);
    vector<std::thread> threads;
    threads.reserve(nThreads);
    for (int t = 0; t < nThreads; ++t) {
        threads.emplace_back([&, t]() {
            try {
                maxExcess[t] = worker();
            } catch (...) {
                errors[t] = std::current_exception();
                nextDay = nDays;  // Stop the other threads.
            }
        });
    }
    for (auto& thread : threads) {
        thread.join();
    }
    for (const auto& error : errors) {
        if (error) {
            std::rethrow_exception(error);
        }
    }
    return *std::max_element(maxExcess.begin(), maxExcess.end());
}

template <typename T>
void ComputeCastShadows(const TerrainGrids<T>& grids, const SunPosition& position, double* shadows) {
    CheckGrids(grids);
    CheckSunPosition(position);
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
                                        double*, bool, int);
template double ComputeDailySums<double>(const TerrainGrids<double>&, std::span<const SunPosition>,
                                         std::span<const int>, double*, bool, int);
template void ComputeCastShadows<float>(const TerrainGrids<float>&, const SunPosition&, double*);
template void ComputeCastShadows<double>(const TerrainGrids<double>&, const SunPosition&, double*);

}  // namespace potential_radiation
