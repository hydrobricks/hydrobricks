#include <pybind11/eigen.h>
#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <set>

#include "Action.h"
#include "ActionGlacierEvolutionAreaScaling.h"
#include "ActionGlacierEvolutionDeltaH.h"
#include "ActionGlacierSnowToIceTransformation.h"
#include "ActionLandCoverChange.h"
#include "ContentTypes.h"
#include "Includes.h"
#include "ModelHydro.h"
#include "Parameter.h"
#include "ParameterModifier.h"
#include "PotentialRadiation.h"
#include "SettingsBasin.h"
#include "SettingsModel.h"
#include "Subbasin.h"
#include "Utils.h"

namespace py = pybind11;
using namespace pybind11::literals;

namespace {

// Read-only export of the model structure (bricks, processes, fluxes, splitters) as plain
// Python objects, used by the Python StructureGraph (model.get_structure_graph()).

std::string VariableTypeToStr(VariableType type) {
    switch (type) {
        case VariableType::Precipitation:
            return "precipitation";
        case VariableType::Temperature:
            return "temperature";
        case VariableType::TemperatureMin:
            return "temperature_min";
        case VariableType::TemperatureMax:
            return "temperature_max";
        case VariableType::Radiation:
            return "solar_radiation";
        case VariableType::PET:
            return "pet";
        case VariableType::Custom1:
            return "custom_1";
        case VariableType::Custom2:
            return "custom_2";
        case VariableType::Custom3:
            return "custom_3";
    }
    return "unknown";
}

py::list ForcingToList(const vector<VariableType>& forcing) {
    py::list list;
    for (auto type : forcing) {
        list.append(VariableTypeToStr(type));
    }
    return list;
}

py::list OutputsToList(const vector<OutputSettings>& outputs) {
    py::list list;
    for (const auto& output : outputs) {
        py::dict d;
        d["target"] = output.target;
        d["flux_type"] = ContentTypeToString(output.fluxType);
        d["instantaneous"] = output.isInstantaneous;
        d["static"] = output.isStatic;
        list.append(d);
    }
    return list;
}

py::list ProcessesToList(const vector<ProcessSettings>& processes) {
    py::list list;
    for (const auto& process : processes) {
        py::dict d;
        d["name"] = process.name;
        d["kind"] = process.type;
        d["forcing"] = ForcingToList(process.forcing);
        d["outputs"] = OutputsToList(process.outputs);
        list.append(d);
    }
    return list;
}

py::dict BrickToDict(const BrickSettings& brick, const string& attach, bool isLandCover, bool isSurfaceComponent) {
    py::dict d;
    d["name"] = brick.name;
    d["kind"] = brick.type;
    d["parent"] = brick.parent.empty() ? py::none() : py::cast(brick.parent);
    d["attach"] = attach;
    d["computed_directly"] = brick.computedDirectly;
    d["is_land_cover"] = isLandCover;
    d["is_surface_component"] = isSurfaceComponent;
    d["forcing"] = ForcingToList(brick.forcing);
    d["processes"] = ProcessesToList(brick.processes);
    return d;
}

py::list SplittersToList(SettingsModel& settings, bool subbasin) {
    py::list list;
    int count = subbasin ? settings.GetSubbasinSplitterCount() : settings.GetHydroUnitSplitterCount();
    for (int i = 0; i < count; ++i) {
        const SplitterSettings& s = subbasin ? settings.GetSubbasinSplitterSettings(i)
                                             : settings.GetHydroUnitSplitterSettings(i);
        py::dict d;
        d["name"] = s.name;
        d["kind"] = s.type;
        d["attach"] = subbasin ? "subbasin" : "hydro_unit";
        d["forcing"] = ForcingToList(s.forcing);
        d["outputs"] = OutputsToList(s.outputs);
        list.append(d);
    }
    return list;
}

py::list ExportStructure(SettingsModel& settings) {
    py::list structures;
    int structureCount = settings.GetStructureCount();
    for (int id = 1; id <= structureCount; ++id) {
        settings.SelectStructure(id);

        std::set<int> landCoverIdx;
        for (int i : settings.GetLandCoverBricksIndices()) {
            landCoverIdx.insert(i);
        }
        std::set<int> surfaceIdx;
        for (int i : settings.GetSurfaceComponentBricksIndices()) {
            surfaceIdx.insert(i);
        }

        py::list hydroUnitBricks;
        for (int i = 0; i < settings.GetHydroUnitBrickCount(); ++i) {
            hydroUnitBricks.append(BrickToDict(settings.GetHydroUnitBrickSettings(i), "hydro_unit",
                                               landCoverIdx.count(i) > 0, surfaceIdx.count(i) > 0));
        }

        py::list subbasinBricks;
        for (int i = 0; i < settings.GetSubbasinBrickCount(); ++i) {
            subbasinBricks.append(BrickToDict(settings.GetSubbasinBrickSettings(i), "subbasin", false, false));
        }

        py::dict structure;
        structure["id"] = id;
        structure["hydro_unit_bricks"] = hydroUnitBricks;
        structure["subbasin_bricks"] = subbasinBricks;
        structure["hydro_unit_splitters"] = SplittersToList(settings, false);
        structure["subbasin_splitters"] = SplittersToList(settings, true);
        structures.append(structure);
    }

    // Restore the primary structure selection (selection has side effects).
    if (structureCount >= 1) {
        settings.SelectStructure(1);
    }

    return structures;
}

// Potential radiation kernel (see PotentialRadiation.h): numpy arrays in, daily sums out. Grids that are all float32
// (the usual case) are read as such, as the Python implementation does (it computes in float64 from the float32
// values); others are converted to float64.

template <typename T>
using GridArray = py::array_t<T, py::array::c_style | py::array::forcecast>;
using IntArray = py::array_t<int, py::array::c_style | py::array::forcecast>;
using DoubleArray = py::array_t<double, py::array::c_style | py::array::forcecast>;

bool AllFloat32(std::initializer_list<const py::array*> arrays) {
    return std::ranges::all_of(arrays, [](const py::array* a) { return a->dtype().is(py::dtype::of<float>()); });
}

template <typename T>
potential_radiation::TerrainGrids<T> MakeGrids(const std::vector<GridArray<T>>& grids, double pixelSize) {
    const GridArray<T>& dem = grids[0];
    if (dem.ndim() != 2) {
        throw py::value_error("The DEM must be a 2D array.");
    }
    for (const auto& grid : grids) {
        if (grid.ndim() != 2 || grid.shape(0) != dem.shape(0) || grid.shape(1) != dem.shape(1)) {
            throw py::value_error("The terrain grids must have the shape of the DEM.");
        }
    }
    const T* noGrid = nullptr;
    return {grids[0].data(),
            grids[1].data(),
            grids.size() > 2 ? grids[2].data() : noGrid,
            grids.size() > 3 ? grids[3].data() : noGrid,
            grids.size() > 4 ? grids[4].data() : noGrid,
            static_cast<int>(dem.shape(0)),
            static_cast<int>(dem.shape(1)),
            pixelSize};
}

template <typename T>
py::tuple DailyPotentialRadiationSums(const std::vector<py::array>& arrays, double pixelSize,
                                      const vector<potential_radiation::SunPosition>& sun, const IntArray& dayOffsets,
                                      bool withCastShadows) {
    std::vector<GridArray<T>> grids;
    for (const auto& array : arrays) {
        grids.push_back(GridArray<T>::ensure(array));
    }
    const auto terrain = MakeGrids<T>(grids, pixelSize);
    const py::ssize_t nDays = dayOffsets.shape(0) - 1;
    py::array_t<double> sums({nDays, static_cast<py::ssize_t>(terrain.nRows), static_cast<py::ssize_t>(terrain.nCols)});
    double* out = sums.mutable_data();
    double maxExcess;
    {
        // Pure C++ on buffers kept alive here: the GIL is released, so that Python threads can run several calls
        // (blocks of days) in parallel.
        py::gil_scoped_release release;
        maxExcess = potential_radiation::ComputeDailySums<T>(
            terrain, sun, std::span<const int>(dayOffsets.data(), static_cast<size_t>(nDays + 1)), out,
            withCastShadows);
    }
    return py::make_tuple(sums, maxExcess);
}

py::tuple ComputeDailyPotentialRadiationSums(const py::array& dem, const py::array& maskedDem,
                                             const py::array& cosSlope, const py::array& sinSlope,
                                             const py::array& aspectRad, double pixelSize, const DoubleArray& positions,
                                             const IntArray& dayOffsets, bool withCastShadows) {
    if (positions.ndim() != 2 || positions.shape(1) != 7) {
        throw py::value_error("The sun positions must be an array of 7 columns.");
    }
    if (dayOffsets.ndim() != 1 || dayOffsets.shape(0) < 1) {
        throw py::value_error("The day offsets must be a 1D array.");
    }
    const py::ssize_t nPositions = positions.shape(0);
    auto offsets = dayOffsets.unchecked<1>();
    for (py::ssize_t d = 0; d < dayOffsets.shape(0); ++d) {
        if (offsets(d) < 0 || offsets(d) > nPositions || (d > 0 && offsets(d) < offsets(d - 1))) {
            throw py::value_error("The day offsets must increase within the sun positions.");
        }
    }

    // Columns: cos zenith, sin zenith, azimuth [rad], radiation factor, tan zenith, ray angle, octant.
    vector<potential_radiation::SunPosition> sun(static_cast<size_t>(nPositions));
    auto pos = positions.unchecked<2>();
    for (py::ssize_t j = 0; j < nPositions; ++j) {
        const double octant = pos(j, 6);
        if (!(octant >= 0 && octant <= 7) || !(pos(j, 5) > 0)) {
            throw py::value_error("The octant must be within 0 and 7, and the ray angle positive.");
        }
        sun[j] = {pos(j, 0), pos(j, 1), pos(j, 2), pos(j, 3), pos(j, 4), pos(j, 5), static_cast<int>(octant)};
    }

    const std::vector<py::array> arrays = {dem, maskedDem, cosSlope, sinSlope, aspectRad};
    if (AllFloat32({&dem, &maskedDem, &cosSlope, &sinSlope, &aspectRad})) {
        return DailyPotentialRadiationSums<float>(arrays, pixelSize, sun, dayOffsets, withCastShadows);
    }
    return DailyPotentialRadiationSums<double>(arrays, pixelSize, sun, dayOffsets, withCastShadows);
}

template <typename T>
py::array_t<double> CastShadowsOf(const py::array& dem, const py::array& maskedDem, double pixelSize,
                                  const potential_radiation::SunPosition& position) {
    const std::vector<GridArray<T>> grids = {GridArray<T>::ensure(dem), GridArray<T>::ensure(maskedDem)};
    const auto terrain = MakeGrids<T>(grids, pixelSize);
    py::array_t<double> shadows({static_cast<py::ssize_t>(terrain.nRows), static_cast<py::ssize_t>(terrain.nCols)});
    double* out = shadows.mutable_data();
    {
        py::gil_scoped_release release;
        potential_radiation::ComputeCastShadows<T>(terrain, position, out);
    }
    return shadows;
}

py::array_t<double> ComputeCastShadows(const py::array& dem, const py::array& maskedDem, double pixelSize,
                                       double tanZenith, double rayAngle, int octant) {
    if (octant < 0 || octant > 7 || !(rayAngle > 0)) {
        throw py::value_error("The octant must be within 0 and 7, and the ray angle positive.");
    }
    const potential_radiation::SunPosition position{0, 0, 0, 0, tanZenith, rayAngle, octant};
    if (AllFloat32({&dem, &maskedDem})) {
        return CastShadowsOf<float>(dem, maskedDem, pixelSize, position);
    }
    return CastShadowsOf<double>(dem, maskedDem, pixelSize, position);
}

}  // namespace

PYBIND11_MODULE(_hydrobricks, m) {
    m.doc() = "hydrobricks Python interface";

    m.def("init", &InitHydrobricksForPython, "Initializes hydrobricks.");
    m.def("init_log", &InitLog, "Initializes log.", "path"_a);
    m.def("close_log", &CloseLog, "Closes the log.");
    m.def("set_max_log_level", &SetMaxLogLevel, "Set the log level to max (max verbosity).");
    m.def("set_debug_log_level", &SetDebugLogLevel, "Set the log level to debug.");
    m.def("set_message_log_level", &SetMessageLogLevel, "Set the log level to message (standard).");

    m.def("compute_daily_potential_radiation_sums", &ComputeDailyPotentialRadiationSums,
          "Sum the potential radiation of the sun positions of each day (C++ kernel of "
          "PotentialSolarRadiation.calculate_daily_potential_radiation). Returns the sums and the largest excess "
          "of the incidence cosine over 1.",
          "dem"_a, "masked_dem"_a, "cos_slope"_a, "sin_slope"_a, "aspect_rad"_a, "pixel_size"_a, "positions"_a,
          "day_offsets"_a, "with_cast_shadows"_a);
    m.def("compute_cast_shadows", &ComputeCastShadows,
          "Cast shadows of one sun position (1: shadowed, 0: sunlit, NaN outside the catchment).", "dem"_a,
          "masked_dem"_a, "pixel_size"_a, "tan_zenith"_a, "ray_angle"_a, "octant"_a);

    py::class_<SettingsModel>(m, "SettingsModel")
        .def(py::init<>())
        .def("log_all", &SettingsModel::SetLogAll, "Logging all components.", "log_all"_a = true)
        .def("record_fractions", &SettingsModel::SetRecordFractions,
             "Record the land-cover fractions over time (selective recording).", "record"_a = true)
        .def("add_logging_to", &SettingsModel::AddLoggingToItem, "Add logging to the item.", "name"_a)
        .def("add_brick_logging", static_cast<void (SettingsModel::*)(const string&)>(&SettingsModel::AddBrickLogging),
             "Add logging of an item (e.g. a state) to the selected brick.", "name"_a)
        .def("select_process", static_cast<void (SettingsModel::*)(const string&)>(&SettingsModel::SelectProcess),
             "Select a process of the selected brick by name.", "name"_a)
        .def("add_process_logging", &SettingsModel::AddProcessLogging,
             "Add logging of an item (e.g. 'output') to the selected process.", "name"_a)
        .def("add_structure", &SettingsModel::AddStructure,
             "Add a new (empty) model-structure variant and select it. Returns its id.")
        .def("set_solver", &SettingsModel::SetSolver, "Set the solver.", "name"_a)
        .def("set_channel_routing", &SettingsModel::SetChannelRouting,
             "Set the channel routing scheme between the subbasins ('none', 'lag', 'muskingum' or "
             "'muskingum_cunge') and whether the local runoff is routed too.",
             "scheme"_a, "route_local_runoff"_a = false)
        .def("set_timer", &SettingsModel::SetTimer, "Set the modelling time properties.", "start_date"_a, "end_date"_a,
             "time_step"_a, "time_step_unit"_a)
        .def("set_spinup_days", &SettingsModel::SetSpinupDays,
             "Set the spin-up duration: the first days of the modelling period are replayed (unlogged) to "
             "initialize the states before the run restarts at the period start.",
             "days"_a)
        .def("add_land_cover_brick", &SettingsModel::AddLandCoverBrick, "Add a land cover brick.", "name"_a, "kind"_a)
        .def("add_hydro_unit_brick", &SettingsModel::AddHydroUnitBrick, "Add a hydro unit brick.", "name"_a,
             "kind"_a = "storage")
        .def("add_subbasin_brick", &SettingsModel::AddSubbasinBrick, "Add a subbasin brick.", "name"_a,
             "kind"_a = "storage")
        .def("select_hydro_unit_brick", &SettingsModel::SelectHydroUnitBrickByName, "Select a hydro unit brick.",
             "name"_a)
        .def("add_brick_process", &SettingsModel::AddBrickProcess, "Add a process to a brick.", "name"_a, "kind"_a,
             "target"_a = "", "log"_a = false)
        .def(
            "add_process_output",
            [](SettingsModel& settings, const string& target) { settings.AddProcessOutput(target); },
            "Add an output target to the selected process.", "target"_a)
        .def("add_process_parameter", &SettingsModel::AddProcessParameter, "Add a process parameter.", "name"_a,
             "value"_a, "kind"_a = "constant")
        .def("add_process_forcing", &SettingsModel::AddProcessForcing, "Add a process forcing.", "name"_a)
        .def("add_brick_parameter", &SettingsModel::AddBrickParameter, "Add a brick parameter.", "name"_a, "value"_a,
             "kind"_a = "constant")
        .def("set_current_brick_computed_directly", &SettingsModel::SetCurrentBrickComputedDirectly,
             "Mark the selected brick as computed directly (explicitly, without the ODE solver).")
        .def("set_current_brick_area_of", &SettingsModel::SetCurrentBrickAreaOf,
             "Make the selected brick represent the area of a land cover (scales its capacity and ET).", "land_cover"_a)
        .def("set_parameter_value", &SettingsModel::SetParameterValue, "Setting one of the model parameter.",
             "component"_a, "name"_a, "value"_a)
        .def("set_parameter_monthly_values", &SettingsModel::SetParameterMonthlyValues,
             "Setting monthly-varying values (12) for one of the model parameters.", "component"_a, "name"_a,
             "values"_a)
        .def("set_parameter_spatial_from_property", &SettingsModel::SetParameterSpatialFromProperty,
             "Bind a parameter to a per-unit hydro-unit property (spatial parameter).", "component"_a, "name"_a,
             "property"_a)
        .def("set_parameter_spatial_monthly_from_properties", &SettingsModel::SetParameterSpatialMonthlyFromProperties,
             "Bind a parameter to 12 per-unit hydro-unit properties, one per calendar month.", "component"_a, "name"_a,
             "properties"_a)
        .def("generate_precipitation_splitters", &SettingsModel::GeneratePrecipitationSplitters,
             "Generate the precipitation splitters.", "with_snow"_a = true, "splitter_type"_a = "snow_rain:linear")
        .def("generate_snowpacks", &SettingsModel::GenerateSnowpacks, "Generate the snowpack.", "snow_melt_process"_a)
        .def("generate_snowpacks_with_water_retention", &SettingsModel::GenerateSnowpacksWithWaterRetention,
             "Generate the snowpack with liquid water retention.", "snow_melt_process"_a, "outflow_process"_a,
             "rain_to_snowpack"_a = false)
        .def("generate_canopy_interception", &SettingsModel::GenerateCanopyInterception,
             "Generate a canopy interception store on a cover's rain path.", "cover_name"_a, "throughfall_target"_a,
             "throughfall_process"_a = "outflow:threshold", "interception_et_process"_a = "et:open_water")
        .def("add_snowpack_refreezing", &SettingsModel::AddSnowpackRefreezing,
             "Add a refreezing process to the snowpacks (requires water retention).",
             "refreezing_process"_a = "refreeze:degree_day")
        .def("add_snowpack_sublimation", &SettingsModel::AddSnowpackSublimation,
             "Add a sublimation process to the snowpacks (snow to the atmosphere).", "sublimation_process"_a)
        .def("add_snow_ice_transformation", &SettingsModel::AddSnowIceTransformation,
             "Add the snow-ice transformation process.", "transformation_process"_a = "transform:snow_ice_swat")
        .def("add_snow_redistribution", &SettingsModel::AddSnowRedistribution, "Add the snow redistribution process.",
             "redistribution_process"_a = "transport:snow_slide", "skip_glaciers"_a = false,
             "move_liquid_water"_a = false)
        .def("set_process_gate_brick", &SettingsModel::SetProcessGateBrick,
             "Set the gate brick of the selected process (read-only state access; no flux).", "name"_a)
        .def("set_process_outputs_as_instantaneous", &SettingsModel::SetProcessOutputsAsInstantaneous,
             "Set the process outputs as instantaneous.")
        .def("set_process_outputs_as_static", &SettingsModel::SetProcessOutputsAsStatic,
             "Set the process outputs as static.")
        .def(
            "get_structure", [](SettingsModel& settings) { return ExportStructure(settings); },
            "Export the model structure (bricks, processes, fluxes, splitters) as a list of "
            "structure-variant dicts, for inspection/visualization.");

    py::class_<SettingsBasin>(m, "SettingsBasin")
        .def(py::init<>())
        .def("add_hydro_unit", &SettingsBasin::AddHydroUnit, "Add a hydro unit to the spatial structure.", "id"_a,
             "area"_a, "elevation"_a = -9999, "subbasin_id"_a = 1)
        .def("add_subbasin", &SettingsBasin::AddSubbasin,
             "Add a subbasin to the river network (and select it for the following properties).", "id"_a,
             "downstream_id"_a = 0, "name"_a = "")
        .def("add_subbasin_property_double", &SettingsBasin::AddSubbasinPropertyDouble,
             "Set a numeric property of the selected subbasin.", "name"_a, "value"_a, "unit"_a = "")
        .def("add_subbasin_property_str", &SettingsBasin::AddSubbasinPropertyString,
             "Set a string property of the selected subbasin.", "name"_a, "value"_a)
        .def("get_subbasin_count", &SettingsBasin::GetSubbasinCount, "Get the number of declared subbasins.")
        .def("get_hydro_unit_count", &SettingsBasin::GetHydroUnitCount, "Get the number of hydro units.")
        .def(
            "get_hydro_unit_subbasin_ids",
            [](const SettingsBasin& s) {
                vecInt ids;
                for (int i = 0; i < s.GetHydroUnitCount(); ++i) {
                    ids.push_back(s.GetHydroUnitSettings(i).subbasinId);
                }
                return ids;
            },
            "Get the subbasin ID of every hydro unit, in declaration order.")
        .def(
            "get_subbasin_ids",
            [](const SettingsBasin& s) {
                vecInt ids;
                for (const auto& subbasin : s.GetSubbasins()) {
                    ids.push_back(subbasin.id);
                }
                return ids;
            },
            "Get the IDs of the declared subbasins.")
        .def(
            "get_subbasin_downstream_ids",
            [](const SettingsBasin& s) {
                vecInt ids;
                for (const auto& subbasin : s.GetSubbasins()) {
                    ids.push_back(subbasin.downstreamId);
                }
                return ids;
            },
            "Get the downstream IDs of the declared subbasins (0: terminal outlet).")
        .def(
            "get_subbasin_property_double",
            [](const SettingsBasin& s, int index, const string& name) {
                for (const auto& property : s.GetSubbasinSettings(index).propertiesDouble) {
                    if (property.name == name) return property.value;
                }
                throw py::key_error(name);
            },
            "Get a numeric property of a subbasin by index.", "index"_a, "name"_a)
        .def(
            "validate_network",
            [](const SettingsBasin& s) {
                auto r = s.ValidateNetwork();
                if (!r) throw py::value_error(r.error());
            },
            "Check the river network (subbasin tree and hydro unit assignment); raises on error.")
        .def("parse", &SettingsBasin::Parse, "Load the hydro units (and the river network) from a netCDF file.",
             "path"_a)
        .def("add_land_cover", &SettingsBasin::AddLandCover, "Add a land cover element.", "name"_a, "kind"_a,
             "fraction"_a)
        .def("add_hydro_unit_property_str", &SettingsBasin::AddHydroUnitPropertyString, "Set a hydro unit property.",
             "name"_a, "value"_a)
        .def("add_hydro_unit_property_double", &SettingsBasin::AddHydroUnitPropertyDouble, "Set a hydro unit property.",
             "name"_a, "value"_a, "unit"_a)
        .def("add_lateral_connection", &SettingsBasin::AddLateralConnection,
             "Add a lateral connection between two hydro units.", "giver_hydro_unit_id"_a, "receiver_hydro_unit_id"_a,
             "fraction"_a, "type"_a = "")
        .def("get_lateral_connection_count", &SettingsBasin::GetLateralConnectionCount,
             "Get the number of lateral connections.")
        .def("clear", &SettingsBasin::Clear, "Clear the basin settings.");

    py::class_<Subbasin>(m, "Subbasin")
        .def(py::init<>())
        .def(
            "init",
            [](Subbasin& s, SettingsBasin& bs) {
                auto r = s.Initialize(bs);
                if (!r) throw py::value_error(r.error());
            },
            "Initialize the basin.", "spatial_structure"_a);

    py::class_<Parameter>(m, "Parameter")
        .def(py::init<const string&, float>())
        .def_property("name", &Parameter::GetName, &Parameter::SetName)
        .def_property("value", &Parameter::GetValue, &Parameter::SetValue)
        .def("get_name", &Parameter::GetName, "Get the parameter name.")
        .def("set_name", &Parameter::SetName, "Set the parameter name.")
        .def("get_value", &Parameter::GetValue, "Get the parameter value.")
        .def("set_value", &Parameter::SetValue, "Set the parameter value.")
        .def("set_modifier", &Parameter::SetModifier, "Set the parameter modifier.", "modifier"_a)
        .def("has_modifier", &Parameter::HasModifier, "Check if the parameter has a modifier.")
        .def("update_from_modifier", &Parameter::UpdateFromModifier, "Update the parameter value using its modifier.",
             "date"_a)
        .def("__repr__", [](const Parameter& a) { return "<_hydrobricks.Parameter named '" + a.GetName() + "'>"; });

    py::enum_<ParameterModifierType>(m, "ParameterModifierType")
        .value("Yearly", ParameterModifierType::Yearly)
        .value("Monthly", ParameterModifierType::Monthly)
        .value("Dates", ParameterModifierType::Dates);

    py::class_<ParameterModifier>(m, "ParameterModifier")
        .def(py::init<>())
        .def(py::init<ParameterModifierType>(), "type"_a)
        .def("set_type", &ParameterModifier::SetType, "Set the modifier type.", "type"_a)
        .def("get_type", &ParameterModifier::GetType, "Get the modifier type.")
        .def("set_yearly_values", py::overload_cast<int, int, const vecFloat&>(&ParameterModifier::SetYearlyValues),
             "Set the parameter values for a range of years.", "year_start"_a, "year_end"_a, "values"_a)
        .def("set_monthly_values", py::overload_cast<const vecFloat&>(&ParameterModifier::SetMonthlyValues),
             "Set the parameter values for each month (12 values).", "values"_a)
        .def("set_dates_and_values", &ParameterModifier::SetDatesAndValues,
             "Set the parameter values for specific dates.", "dates"_a, "values"_a)
        .def("update_value", &ParameterModifier::UpdateValue, "Update the parameter value based on date.", "date"_a)
        .def("updates_on_year_change", &ParameterModifier::UpdatesOnYearChange)
        .def("updates_on_month_change", &ParameterModifier::UpdatesOnMonthChange)
        .def("updates_on_date_change", &ParameterModifier::UpdatesOnDateChange);

    py::class_<TimeSeries>(m, "TimeSeries")
        .def_static("create", &TimeSeries::Create, "data_name"_a, "time"_a, "ids"_a, "data"_a);

    py::class_<ModelHydro>(m, "ModelHydro")
        .def(py::init<>())
        .def(
            "init_with_basin",
            [](ModelHydro& m, SettingsModel& ms, SettingsBasin& bs) {
                auto r = m.InitializeWithBasin(ms, bs);
                if (!r) throw py::value_error(r.error());
            },
            "Initialize the model and create the subbasin.", "model_settings"_a, "basin_settings"_a)
        .def("open_log", &ModelHydro::OpenLog,
             "Open the model's own log file (hydrobricks_<timestamp>.log) in the given directory.", "directory"_a)
        .def("close_log", &ModelHydro::CloseLog, "Flush and close the model's own log file.")
        .def("add_action", &ModelHydro::AddAction, "Adding a action to the model.", "action"_a)
        .def("get_action_count", &ModelHydro::GetActionCount, "Get the number of actions.")
        .def("get_sporadic_action_item_count", &ModelHydro::GetSporadicActionItemCount,
             "Get the number of action items.")
        .def("add_time_series", &ModelHydro::AddTimeSeries, "Adding a time series to the model.", "time_series"_a)
        .def("create_time_series", &ModelHydro::CreateTimeSeries, "Create a time series and add it to the model.",
             "data_name"_a, "time"_a, "ids"_a, "data"_a)
        .def("clear_time_series", &ModelHydro::ClearTimeSeries,
             "Clear time series. Use only if the time series were created with ModelHydro::ClearTimeSeries.")
        .def("attach_time_series_to_hydro_units", &ModelHydro::AttachTimeSeriesToHydroUnits, "Attach the time series.")
        .def("update_parameters", &ModelHydro::UpdateParameters, "Update the parameters with the provided values.",
             "model_settings"_a)
        .def("forcing_loaded", &ModelHydro::ForcingLoaded, "Check if the forcing data were loaded.")
        .def("is_valid", &ModelHydro::IsValid, "Check if the model is correctly set up.")
        .def(
            "run",
            [](ModelHydro& m) {
                auto r = m.Run();
                if (!r) throw py::value_error(r.error());
            },
            // Run() is pure C++ and touches no Python state, so the GIL can be released for the
            // whole simulation. This lets independent model instances run concurrently from Python
            // threads (e.g. multi-catchment ensembles) and enables in-process parallel calibration.
            py::call_guard<py::gil_scoped_release>(), "Run the model.")
        .def("reset", &ModelHydro::Reset, "Reset the model before another run.")
        .def("save_as_initial_state", &ModelHydro::SaveAsInitialState, "Save the model state as initial conditions.")
        .def("get_outlet_discharge", &ModelHydro::GetOutletDischarge,
             "Get the outlet discharge (mm over the catchment area).")
        .def("get_subbasin_discharge", &ModelHydro::GetSubbasinDischarge,
             "Get the discharge at a subbasin outlet (mm over its drained area).", "subbasin_id"_a)
        .def("get_subbasin_count", &ModelHydro::GetSubbasinCount, "Get the number of subbasins.")
        .def("get_subbasin_ids", &ModelHydro::GetSubbasinIds, "Get the subbasin ids (processing order, outlet last).")
        .def("get_subbasin_downstream_ids", &ModelHydro::GetSubbasinDownstreamIds,
             "Get the downstream subbasin ids (0: catchment outlet).")
        .def("get_subbasin_local_areas", &ModelHydro::GetSubbasinLocalAreas,
             "Get the area of each subbasin's own hydro units [m2].")
        .def("get_subbasin_drained_areas", &ModelHydro::GetSubbasinDrainedAreas,
             "Get the area drained at each subbasin outlet [m2].")
        .def("get_reach_lengths", &ModelHydro::GetReachLengths,
             "Get the length of each subbasin's reach [m], in the order of get_subbasin_ids().")
        .def("get_reach_slopes", &ModelHydro::GetReachSlopes,
             "Get the slope of each subbasin's reach [m/m], in the order of get_subbasin_ids().")
        .def("get_reach_travel_times", &ModelHydro::GetReachTravelTimes,
             "Get the travel time of each subbasin's reach at the reference discharge [days].")
        .def("get_reach_subreach_counts", &ModelHydro::GetReachSubreachCounts,
             "Get the number of sub reaches each subbasin's reach is divided into.")
        .def("get_channel_routing_scheme", &ModelHydro::GetChannelRoutingScheme,
             "Get the name of the channel routing scheme in use.")
        .def("get_total_outlet_discharge", &ModelHydro::GetTotalOutletDischarge, "Get the outlet discharge total.")
        .def("get_total_et", &ModelHydro::GetTotalET, "Get the total amount of water lost by evapotranspiration.")
        .def("get_total_water_storage_changes", &ModelHydro::GetTotalWaterStorageChanges,
             "Get the total change in water storage.")
        .def("get_total_snow_storage_changes", &ModelHydro::GetTotalSnowStorageChanges,
             "Get the total change in snow storage.")
        .def("dump_outputs", &ModelHydro::DumpOutputs, "Dump the model outputs to file.", "path"_a)
        .def("get_hydro_unit_values", &ModelHydro::GetHydroUnitValues,
             "Get the recorded hydro unit series for a component label (time x units).", "label"_a)
        .def("get_hydro_unit_fractions", &ModelHydro::GetHydroUnitFractions,
             "Get the recorded land-cover fraction series for a label (time x units).", "label"_a)
        .def("get_recorded_hydro_unit_labels", &ModelHydro::GetRecordedHydroUnitLabels,
             "Get the labels of the recorded hydro unit components.")
        .def("get_recorded_hydro_unit_fraction_labels", &ModelHydro::GetRecordedHydroUnitFractionLabels,
             "Get the labels of the recorded land-cover fractions.")
        .def("get_hydro_unit_ids", &ModelHydro::GetHydroUnitIds, "Get the hydro unit ids in recorded order.")
        .def("get_hydro_unit_areas", &ModelHydro::GetHydroUnitAreas, "Get the hydro unit areas in recorded order.")
        .def("get_hydro_unit_label_basis", &ModelHydro::GetHydroUnitLabelBasis,
             "Get the area a recorded hydro unit component is expressed over.", "label"_a)
        .def("get_hydro_unit_subbasin_fractions", &ModelHydro::GetHydroUnitSubbasinFractions,
             "Get the share of its subbasin's area covered by each hydro unit, in recorded order.");

    py::class_<Action>(m, "Action").def(py::init<>());

    py::class_<ActionLandCoverChange, Action>(m, "ActionLandCoverChange")
        .def(py::init<>())
        .def("add_change", &ActionLandCoverChange::AddChange, "date"_a, "hydro_unit_id"_a, "land_cover"_a, "area"_a)
        .def("get_change_count", &ActionLandCoverChange::GetChangeCount)
        .def("get_land_cover_count", &ActionLandCoverChange::GetLandCoverCount);

    py::class_<ActionGlacierEvolutionDeltaH, Action>(m, "ActionGlacierEvolutionDeltaH")
        .def(py::init<>())
        .def("add_lookup_tables", &ActionGlacierEvolutionDeltaH::AddLookupTables, "month_num"_a, "land_cover"_a,
             "hu_ids"_a, "areas"_a, "volumes"_a)
        .def("get_land_cover_name", &ActionGlacierEvolutionDeltaH::GetLandCoverName,
             "Get the land cover name (glacier name).")
        .def("get_hydro_unit_ids", &ActionGlacierEvolutionDeltaH::GetHydroUnitIds,
             "Get the hydro unit ids of the glacier.")
        .def("get_lookup_table_area", &ActionGlacierEvolutionDeltaH::GetLookupTableArea, "Get the area lookup table.")
        .def("get_lookup_table_volume", &ActionGlacierEvolutionDeltaH::GetLookupTableVolume,
             "Get the volumes lookup table.");

    py::class_<ActionGlacierEvolutionAreaScaling, Action>(m, "ActionGlacierEvolutionAreaScaling")
        .def(py::init<>())
        .def("add_lookup_tables", &ActionGlacierEvolutionAreaScaling::AddLookupTables, "month_num"_a, "land_cover"_a,
             "hu_ids"_a, "areas"_a, "volumes"_a)
        .def("get_land_cover_name", &ActionGlacierEvolutionAreaScaling::GetLandCoverName,
             "Get the land cover name (glacier name).")
        .def("get_hydro_unit_ids", &ActionGlacierEvolutionAreaScaling::GetHydroUnitIds,
             "Get the hydro unit ids of the glacier.")
        .def("get_lookup_table_area", &ActionGlacierEvolutionAreaScaling::GetLookupTableArea,
             "Get the area lookup table.")
        .def("get_lookup_table_volume", &ActionGlacierEvolutionAreaScaling::GetLookupTableVolume,
             "Get the volumes lookup table.");

    py::class_<ActionGlacierSnowToIceTransformation, Action>(m, "ActionGlacierSnowToIceTransformation")
        .def(py::init<int, int, const std::string&>(), "month"_a, "day"_a, "land_cover"_a)
        .def("init", &ActionGlacierSnowToIceTransformation::Init, "Initialize the action.")
        .def("reset", &ActionGlacierSnowToIceTransformation::Reset, "Reset the action.")
        .def("apply", &ActionGlacierSnowToIceTransformation::Apply, "date"_a, "Apply the action.")
        .def("get_land_cover_name", &ActionGlacierSnowToIceTransformation::GetLandCoverName,
             "Get the land cover name (glacier name).")
        .def("get_month", &ActionGlacierSnowToIceTransformation::GetMonth,
             "Get the month the action is applied (1-12).")
        .def("get_day", &ActionGlacierSnowToIceTransformation::GetDay,
             "Get the day of the month the action is applied (1-31).");

    // LogNull: temporarily suppresses all log output below Error (RAII-style).
    struct LogNull {
        LogNull() {
            LogSetLevel(LogLevel::Error);
        }
        ~LogNull() {
            LogSetLevel(LogLevel::Message);
        }
    };
    py::class_<LogNull>(m, "LogNull").def(py::init<>());
}
