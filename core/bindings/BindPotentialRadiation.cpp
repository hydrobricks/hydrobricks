#include "BindPotentialRadiation.h"

#include <pybind11/numpy.h>

#include "PotentialRadiation.h"

namespace py = pybind11;
using namespace pybind11::literals;

namespace {

// Numpy glue only: the kernel checks its inputs (InputError). Grids that are all float32 (the usual case) are read as
// such, as the Python implementation does (it computes in float64 from the float32 values); others are converted to
// float64.

template <typename T>
using GridArray = py::array_t<T, py::array::c_style | py::array::forcecast>;
using IntArray = py::array_t<int, py::array::c_style | py::array::forcecast>;
using DoubleArray = py::array_t<double, py::array::c_style | py::array::forcecast>;

bool AllFloat32(const vector<py::array>& arrays) {
    return std::ranges::all_of(arrays, [](const py::array& a) { return a.dtype().is(py::dtype::of<float>()); });
}

/**
 * The grids as arrays of T, all of the shape of the first one (the DEM).
 */
template <typename T>
vector<GridArray<T>> GridsAs(const vector<py::array>& arrays) {
    vector<GridArray<T>> grids;
    for (const auto& array : arrays) {
        grids.push_back(GridArray<T>::ensure(array));
        const auto& grid = grids.back();
        if (!grid || grid.ndim() != 2 || grid.shape(0) != grids[0].shape(0) || grid.shape(1) != grids[0].shape(1)) {
            throw py::value_error("The terrain grids must be 2D arrays of the shape of the DEM.");
        }
    }
    return grids;
}

template <typename T>
potential_radiation::TerrainGrids<T> TerrainOf(const vector<GridArray<T>>& grids, double pixelSize) {
    auto data = [&](size_t i) { return i < grids.size() ? grids[i].data() : nullptr; };
    return {data(0),
            data(1),
            data(2),
            data(3),
            data(4),
            static_cast<int>(grids[0].shape(0)),
            static_cast<int>(grids[0].shape(1)),
            pixelSize};
}

template <typename T>
py::array_t<double> DailySums(const vector<py::array>& arrays, double pixelSize,
                              const vector<potential_radiation::SunPosition>& positions, const IntArray& dayOffsets,
                              bool withCastShadows, int nThreads, double& maxExcess) {
    const auto grids = GridsAs<T>(arrays);
    const auto terrain = TerrainOf(grids, pixelSize);
    const py::ssize_t nDays = std::max<py::ssize_t>(dayOffsets.shape(0) - 1, 0);
    py::array_t<double> sums({nDays, grids[0].shape(0), grids[0].shape(1)});
    double* out = sums.mutable_data();
    const std::span<const int> offsets(dayOffsets.data(), static_cast<size_t>(dayOffsets.shape(0)));
    {
        // Pure C++ on buffers kept alive here.
        py::gil_scoped_release release;
        maxExcess = potential_radiation::ComputeDailySums(terrain, positions, offsets, out, withCastShadows, nThreads);
    }
    return sums;
}

py::tuple ComputeDailyPotentialRadiationSums(const py::array& dem, const py::array& maskedDem,
                                             const py::array& cosSlope, const py::array& sinSlope,
                                             const py::array& aspectRad, double pixelSize, const DoubleArray& positions,
                                             const IntArray& dayOffsets, bool withCastShadows, int nThreads) {
    if (positions.ndim() != 2 || positions.shape(1) != 7) {
        throw py::value_error("The sun positions must be an array of 7 columns.");
    }
    if (dayOffsets.ndim() != 1) {
        throw py::value_error("The day offsets must be a 1D array.");
    }

    // Columns: cos zenith, sin zenith, azimuth [rad], radiation factor, tan zenith, ray angle, octant.
    vector<potential_radiation::SunPosition> sun(static_cast<size_t>(positions.shape(0)));
    auto pos = positions.unchecked<2>();
    for (py::ssize_t j = 0; j < positions.shape(0); ++j) {
        const double octant = pos(j, 6);  // Out of range (or NaN): -1, which the kernel rejects.
        sun[j] = {pos(j, 0),
                  pos(j, 1),
                  pos(j, 2),
                  pos(j, 3),
                  pos(j, 4),
                  pos(j, 5),
                  octant >= 0 && octant <= 7 ? static_cast<int>(octant) : -1};
    }

    const vector<py::array> arrays = {dem, maskedDem, cosSlope, sinSlope, aspectRad};
    double maxExcess;
    py::array_t<double> sums =
        AllFloat32(arrays)
            ? DailySums<float>(arrays, pixelSize, sun, dayOffsets, withCastShadows, nThreads, maxExcess)
            : DailySums<double>(arrays, pixelSize, sun, dayOffsets, withCastShadows, nThreads, maxExcess);
    return py::make_tuple(sums, maxExcess);
}

template <typename T>
py::array_t<double> CastShadows(const vector<py::array>& arrays, double pixelSize,
                                const potential_radiation::SunPosition& position) {
    const auto grids = GridsAs<T>(arrays);
    const auto terrain = TerrainOf(grids, pixelSize);
    py::array_t<double> shadows({grids[0].shape(0), grids[0].shape(1)});
    double* out = shadows.mutable_data();
    {
        py::gil_scoped_release release;
        potential_radiation::ComputeCastShadows(terrain, position, out);
    }
    return shadows;
}

py::array_t<double> ComputeCastShadows(const py::array& dem, const py::array& maskedDem, double pixelSize,
                                       double tanZenith, double rayAngle, int octant) {
    const potential_radiation::SunPosition position{0, 0, 0, 0, tanZenith, rayAngle, octant};
    const vector<py::array> arrays = {dem, maskedDem};
    return AllFloat32(arrays) ? CastShadows<float>(arrays, pixelSize, position)
                              : CastShadows<double>(arrays, pixelSize, position);
}

}  // namespace

void BindPotentialRadiation(py::module_& m) {
    m.def("compute_daily_potential_radiation_sums", &ComputeDailyPotentialRadiationSums,
          "Sum the potential radiation of the sun positions of each day (C++ kernel of "
          "PotentialSolarRadiation.calculate_daily_potential_radiation). Returns the sums and the largest excess "
          "of the incidence cosine over 1.",
          "dem"_a, "masked_dem"_a, "cos_slope"_a, "sin_slope"_a, "aspect_rad"_a, "pixel_size"_a, "positions"_a,
          "day_offsets"_a, "with_cast_shadows"_a, "n_threads"_a = 1);
    m.def("compute_cast_shadows", &ComputeCastShadows,
          "Cast shadows of one sun position (1: shadowed, 0: sunlit, NaN outside the catchment).", "dem"_a,
          "masked_dem"_a, "pixel_size"_a, "tan_zenith"_a, "ray_angle"_a, "octant"_a);
}
