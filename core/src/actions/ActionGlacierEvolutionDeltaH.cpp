#include "ActionGlacierEvolutionDeltaH.h"

#include "GlobVars.h"
#include "HydroUnit.h"
#include "ModelHydro.h"

ActionGlacierEvolutionDeltaH::ActionGlacierEvolutionDeltaH() = default;

void ActionGlacierEvolutionDeltaH::AddLookupTables(int month, const string& landCoverName, const axi& hydroUnitIds,
                                                   const axxd& areas, const axxd& volumes) {
    AddRecursiveDate(month, 1);
    _landCoverName = landCoverName;
    _hydroUnitIds = hydroUnitIds;
    _tableArea = areas;
    _tableVolume = volumes;

    double initialVolume = _tableVolume.row(0).sum();
    _initialGlacierWE = initialVolume * constants::iceDensity;  // Convert to mm w.e.
}

bool ActionGlacierEvolutionDeltaH::Init() {
    if (_manager->GetSubbasin() == nullptr) {
        LogError("The model is likely not initialized (setup()) as the subbasin is not defined.");
        return false;
    }
    if (!_manager->GetSubbasin()->HasHydroUnits()) {
        LogError("The model is likely not initialized (setup()) as no hydro unit is defined in the subbasin.");
        return false;
    }

    for (int i = 0; i < _hydroUnitIds.size(); i++) {
        int id = _hydroUnitIds[i];
        HydroUnit* unit = _manager->GetHydroUnitById(id);
        if (unit == nullptr) {
            LogError("The hydro unit {} was not found", id);
            return false;
        }

        // Check that the glacier area corresponds to the lookup table initial area.
        double areaRef = _tableArea(0, i);
        double areaInModel = unit->GetLandCover(_landCoverName)->GetAreaFraction() * unit->GetArea();
        if (NearlyZero(areaInModel, PRECISION)) {
            // If the glacier area is zero, initialize the fraction.
            double fraction = areaRef / unit->GetArea();
            fraction = CheckLandCoverAreaFraction(_landCoverName, id, fraction, unit->GetArea(), areaRef);
            assert(fraction >= 0 && fraction <= 1);
            if (!unit->ChangeLandCoverAreaFraction(_landCoverName, fraction)) {
                return false;
            }
        } else if (!NearlyEqual(areaInModel, areaRef, std::max(PRECISION, 1e-6 * unit->GetArea()))) {
            // Relative tolerance: absorbs a rounded fraction, still catches a missing pixel.
            LogError(
                "The glacier area fraction in hydro unit {} does not match the lookup table "
                "initial area ({} vs {}).",
                id, areaInModel, areaRef);
            return false;
        }

        // Initialize the glacier container.
        LandCover* brick = unit->TryGetLandCover(_landCoverName);
        if (brick == nullptr) {
            LogError("The land cover {} was not found in hydro unit {}", _landCoverName, id);
            return false;
        }
        double iceWE = _tableVolume(0, i) * constants::iceDensity / areaRef;
        brick->UpdateContent(iceWE, ContentType::Ice);
        brick->SetInitialState(iceWE, ContentType::Ice);
    }

    return true;
}

void ActionGlacierEvolutionDeltaH::Reset() {
    // The glacier extent and ice volume are restored from the model's saved initial
    // state (Glacier::Reset); only the lookup-table cursor needs resetting so the next
    // run re-applies the evolution from the initial (full-glacier) row.
    _lastRow = 0;
}

bool ActionGlacierEvolutionDeltaH::Apply(double) {
    // Compute the total glacier (_landCoverName) water equivalent (w.e.).
    double glacierWE = 0.0;
    for (int i = 0; i < _hydroUnitIds.size(); ++i) {
        int id = _hydroUnitIds[i];
        HydroUnit* unit = _manager->GetHydroUnitById(id);
        LandCover* brick = unit->TryGetLandCover(_landCoverName);
        if (brick == nullptr || NearlyZero(brick->GetAreaFraction(), PRECISION)) {
            continue;
        }
        double area = brick->GetAreaFraction() * unit->GetArea();
        double brickGlacierWE = brick->GetContent(ContentType::Ice);

        glacierWE += area * brickGlacierWE;
    }

    // Get the percentage of glacier retreat.
    double glacierRetreatPc = (_initialGlacierWE - glacierWE) / _initialGlacierWE;
    glacierRetreatPc = std::max(0.0, glacierRetreatPc);

    // Get the percentage of glacier retreat for each row of the table.
    int nRows = static_cast<int>(_tableArea.rows());
    double rowPcIncrement = 1.0 / (nRows - 1);

    // Get corresponding row in the lookup table.
    int row = static_cast<int>(glacierRetreatPc / rowPcIncrement);

    // Update the glacier area for each hydro unit if the row has changed.
    if (row != _lastRow) {
        for (int i = 0; i < _hydroUnitIds.size(); ++i) {
            int id = _hydroUnitIds[i];
            HydroUnit* unit = _manager->GetHydroUnitById(id);
            double fraction = _tableArea(row, i) / unit->GetArea();
            fraction = CheckLandCoverAreaFraction(_landCoverName, id, fraction, unit->GetArea(), _tableArea(row, i));
            assert(fraction >= 0 && fraction <= 1);
            if (!unit->ChangeLandCoverAreaFraction(_landCoverName, fraction)) {
                return false;
            }
        }
        _lastRow = row;
    }

    // Update the glacier water equivalent for each hydro unit to spread the glacier ice accordingly.
    double rowVolumeSum = _tableVolume.row(row).sum();
    for (int i = 0; i < static_cast<int>(_hydroUnitIds.size()); ++i) {
        int id = _hydroUnitIds[i];
        HydroUnit* unit = _manager->GetHydroUnitById(id);
        LandCover* brick = unit->GetLandCover(_landCoverName);
        double areaGlacier = _tableArea(row, i);
        if (NearlyZero(areaGlacier, PRECISION)) {
            brick->UpdateContent(0, ContentType::Ice);
            assert(NearlyZero(_tableVolume(row, i), PRECISION));
        } else {
            double volumeRatio = _tableVolume(row, i) / rowVolumeSum;
            double iceWE = glacierWE * volumeRatio / areaGlacier;
            brick->UpdateContent(iceWE, ContentType::Ice);
        }
    }

    return true;
}
