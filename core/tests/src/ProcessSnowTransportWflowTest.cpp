#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <memory>
#include <numbers>

#include "ModelHydro.h"
#include "ProcessLateralSnowWflow.h"
#include "SettingsModel.h"
#include "TimeSeriesUniform.h"

/**
 * Model for the gravitational snow transport of wflow_sbm (Wflow.jl lateral_snow_transport!).
 *
 * The structure is identical to the SnowSlide and Frey test models.
 */
class SnowTransportWflowModel : public ::testing::Test {
  protected:
    SettingsModel _model;
    std::unique_ptr<TimeSeriesUniform> _tsPrecip;
    std::unique_ptr<TimeSeriesUniform> _tsTemp;

    void SetUp() override {
        auto precip = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                              TimeUnit::Day);
        precip->SetValues({0.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 0.0});
        _tsPrecip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
        _tsPrecip->SetData(std::move(precip));

        auto temperature = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                                   TimeUnit::Day);
        temperature->SetValues({-10.0, -10.0, -10.0, -10.0, -10.0, -10.0, -10.0, -10.0, -10.0, -10.0});
        _tsTemp = std::make_unique<TimeSeriesUniform>(VariableType::Temperature);
        _tsTemp->SetData(std::move(temperature));
    }

    // Build the model structure with the wflow snow transport.
    void BuildModel(const string& redistributionProcess = "transport:snow_wflow") {
        _model.SetSolver("heun_explicit");
        _model.SetTimer("2020-01-01", "2020-01-10", 1, "day");
        _model.SetLogAll(true);

        // Precipitation
        _model.GeneratePrecipitationSplitters(true);

        // Land covers
        _model.AddLandCoverBrick("ground", "ground");
        _model.AddLandCoverBrick("glacier", "glacier");

        // Snowpacks and redistribution
        _model.GenerateSnowpacks("melt:degree_day");
        _model.AddSnowRedistribution(redistributionProcess);
        _model.SelectHydroUnitBrick("glacier_snowpack");
        _model.SelectProcess("melt");
        _model.SetProcessParameterValue("degree_day_factor", 3.0f);
        _model.SelectHydroUnitBrick("ground_snowpack");
        _model.SelectProcess("melt");
        _model.SetProcessParameterValue("degree_day_factor", 3.0f);

        // Direct the meltwater to the outlet
        _model.SelectHydroUnitBrick("ground_snowpack");
        _model.AddBrickProcess("meltwater", "outflow:direct");
        _model.AddProcessOutput("outlet");
        _model.SelectHydroUnitBrick("glacier_snowpack");
        _model.AddBrickProcess("meltwater", "outflow:direct");
        _model.AddProcessOutput("outlet");

        // Direct the land cover water to the outlet
        _model.SelectHydroUnitBrick("ground");
        _model.AddBrickProcess("outflow", "outflow:direct");
        _model.AddProcessOutput("outlet");
        _model.SelectHydroUnitBrick("glacier");
        _model.AddBrickProcess("outflow", "outflow:direct");
        _model.AddProcessOutput("outlet");
    }

    // A linear chain of 5 hydro units with decreasing slope and equal areas / cover fractions.
    static SettingsBasin BuildBasin() {
        SettingsBasin basinSettings;
        basinSettings.AddHydroUnit(1, 100, 2400);
        basinSettings.AddHydroUnitPropertyDouble("slope", 80, "degree");
        basinSettings.AddLandCover("ground", "", 0.5);
        basinSettings.AddLandCover("glacier", "", 0.5);
        basinSettings.AddHydroUnit(2, 100, 2300);
        basinSettings.AddHydroUnitPropertyDouble("slope", 60, "degree");
        basinSettings.AddLandCover("ground", "", 0.5);
        basinSettings.AddLandCover("glacier", "", 0.5);
        basinSettings.AddHydroUnit(3, 100, 2200);
        basinSettings.AddHydroUnitPropertyDouble("slope", 40, "degree");
        basinSettings.AddLandCover("ground", "", 0.5);
        basinSettings.AddLandCover("glacier", "", 0.5);
        basinSettings.AddHydroUnit(4, 100, 2100);
        basinSettings.AddHydroUnitPropertyDouble("slope", 20, "degree");
        basinSettings.AddLandCover("ground", "", 0.5);
        basinSettings.AddLandCover("glacier", "", 0.5);
        basinSettings.AddHydroUnit(5, 100, 2000);
        basinSettings.AddHydroUnitPropertyDouble("slope", 0, "degree");
        basinSettings.AddLandCover("ground", "", 0.5);
        basinSettings.AddLandCover("glacier", "", 0.5);

        basinSettings.AddLateralConnection(1, 2, 1.0);
        basinSettings.AddLateralConnection(2, 3, 1.0);
        basinSettings.AddLateralConnection(3, 4, 1.0);
        basinSettings.AddLateralConnection(4, 5, 1.0);

        return basinSettings;
    }
};

TEST(ProcessLateralSnowWflow, TransportFraction) {
    // wflow: min(0.5, tan(slope) / tan(80°)) * min(1, SWE / 10 m).
    EXPECT_NEAR(ProcessLateralSnowWflow::TransportFraction(80.0, 10000.0, 0.5, 80.0, 10000.0), 0.5, 1e-9);
    EXPECT_NEAR(ProcessLateralSnowWflow::TransportFraction(89.0, 20000.0, 0.5, 80.0, 10000.0), 0.5, 1e-9);
    double expected = (1.0 / std::tan(80.0 * std::numbers::pi / 180.0)) * 0.1;  // tan(45°) = 1, SWE 1 m
    EXPECT_NEAR(ProcessLateralSnowWflow::TransportFraction(45.0, 1000.0, 0.5, 80.0, 10000.0), expected, 1e-9);
    EXPECT_NEAR(expected, 0.1 / 5.67, 1e-4);  // wflow's TAN80 = 5.67
    EXPECT_DOUBLE_EQ(ProcessLateralSnowWflow::TransportFraction(0.0, 1000.0, 0.5, 80.0, 10000.0), 0.0);
    EXPECT_DOUBLE_EQ(ProcessLateralSnowWflow::TransportFraction(45.0, 0.0, 0.5, 80.0, 10000.0), 0.0);
    EXPECT_NEAR(ProcessLateralSnowWflow::TransportFraction(90.0, 10000.0, 0.5, 80.0, 10000.0), 0.5, 1e-9);
}

TEST_F(SnowTransportWflowModel, ConservesMassAndMovesSnowDownslope) {
    BuildModel();

    SettingsBasin basinSettings = BuildBasin();

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinSettings));

    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(_model, basinSettings, false));

    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsPrecip))));
    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsTemp))));
    ASSERT_TRUE(model.AttachTimeSeriesToHydroUnits());

    EXPECT_TRUE(model.Run());

    Logger* logger = model.GetLogger();
    vecAxxd unitContent = logger->GetHydroUnitValues();

    // Snow must move downslope: the steep summit ends up with less snow than the flat outlet.
    double summitSwe = unitContent[6](9, 0);
    double valleySwe = unitContent[6](9, 4);
    EXPECT_LT(summitSwe, valleySwe);

    // Mass conservation: total snow storage change equals the snow input.
    double totSwe = logger->GetTotalSnowStorageChanges();
    double totSnowInput = 8 * 100.0;
    EXPECT_NEAR(totSnowInput, totSwe, 0.01);
}

namespace {

// The five-unit chain of the fixture, with a single (ground) land cover.
SettingsBasin BuildGroundChain() {
    SettingsBasin basinSettings;
    const double slopes[] = {80, 60, 40, 20, 0};
    for (int i = 0; i < 5; ++i) {
        basinSettings.AddHydroUnit(i + 1, 100, 2400 - 100 * i);
        basinSettings.AddHydroUnitPropertyDouble("slope", slopes[i], "degree");
        basinSettings.AddLandCover("ground", "", 1.0);
    }
    for (int i = 1; i < 5; ++i) {
        basinSettings.AddLateralConnection(i, i + 1, 1.0);
    }
    return basinSettings;
}

struct LiquidWaterRun {
    double balance;
    double summitLiquid;
    double valleyLiquid;
};

/**
 * Runs the five-unit chain with snow water retention (melt and rain held in the snowpack), the wflow snow
 * transport, and optionally the transport of the liquid water held in the snowpack.
 */
LiquidWaterRun RunWithWaterRetention(SettingsBasin basinSettings, bool moveLiquidWater) {
    SettingsModel settings;
    settings.SetSolver("heun_explicit");
    settings.SetTimer("2020-01-01", "2020-01-10", 1, "day");
    settings.SetLogAll(true);
    settings.GeneratePrecipitationSplitters(true);
    settings.AddLandCoverBrick("ground", "ground");
    settings.GenerateSnowpacksWithWaterRetention("melt:degree_day", "outflow:snow_holding", true);
    settings.SelectHydroUnitBrick("ground_snowpack");
    settings.SelectProcess("melt");
    settings.SetProcessParameterValue("degree_day_factor", 3.0f);
    settings.AddSnowRedistribution("transport:snow_wflow", false, moveLiquidWater);
    settings.SelectHydroUnitBrick("ground");
    settings.AddBrickProcess("outflow", "outflow:direct");
    settings.AddProcessOutput("outlet");
    settings.AddLoggingToItem("outlet");

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinSettings));
    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(settings, basinSettings, false));

    // Heavy snowfall, then mild days melting part of it into the snowpack liquid water.
    auto precip = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1, TimeUnit::Day);
    precip->SetValues({500.0, 500.0, 500.0, 500.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0});
    auto tsPrecip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
    tsPrecip->SetData(std::move(precip));
    auto temperature = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                               TimeUnit::Day);
    temperature->SetValues({-10.0, -10.0, -10.0, -10.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0});
    auto tsTemp = std::make_unique<TimeSeriesUniform>(VariableType::Temperature);
    tsTemp->SetData(std::move(temperature));
    EXPECT_TRUE(model.AddTimeSeries(std::move(tsPrecip)));
    EXPECT_TRUE(model.AddTimeSeries(std::move(tsTemp)));
    EXPECT_TRUE(model.AttachTimeSeriesToHydroUnits());

    EXPECT_TRUE(model.Run());

    Logger* logger = model.GetLogger();
    double precipTotal = (4 * 500.0 + 10.0);  // Uniform over the equal-area units [mm]
    LiquidWaterRun result{};
    result.balance = logger->GetTotalOutletDischarge() + logger->GetTotalSnowStorageChanges() +
                     logger->GetTotalWaterStorageChanges() - precipTotal;

    const vecStr& labels = logger->GetHydroUnitLabels();
    auto it = std::find(labels.begin(), labels.end(), "ground_snowpack:water_content");
    EXPECT_NE(it, labels.end());
    auto index = static_cast<size_t>(std::distance(labels.begin(), it));
    const vecAxxd& values = logger->GetHydroUnitValues();
    result.summitLiquid = values[index](5, 0);
    result.valleyLiquid = values[index](5, 4);
    return result;
}

}  // namespace

TEST(SnowTransportWflow, LiquidWaterMovesWithTheSnow) {
    SettingsBasin basinSettings = BuildGroundChain();

    LiquidWaterRun snowOnly = RunWithWaterRetention(basinSettings, false);
    LiquidWaterRun withWater = RunWithWaterRetention(basinSettings, true);

    // Both conserve mass.
    EXPECT_NEAR(snowOnly.balance, 0.0, 1e-6);
    EXPECT_NEAR(withWater.balance, 0.0, 1e-6);

    // The steep summit sends liquid water downslope with its snow: it keeps less, and the valley gets more.
    EXPECT_GT(snowOnly.summitLiquid, 0.0);
    EXPECT_LT(withWater.summitLiquid, snowOnly.summitLiquid);
    EXPECT_GT(withWater.valleyLiquid, snowOnly.valleyLiquid);
}
