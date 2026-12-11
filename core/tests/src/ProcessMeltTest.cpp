#include <gtest/gtest.h>

#include <memory>

#include "ModelHydro.h"
#include "SettingsModel.h"
#include "TimeSeriesUniform.h"

/**
 * Model: simple snowpack model
 */

class SnowpackModel : public ::testing::Test {
  protected:
    SettingsModel _model;
    std::unique_ptr<TimeSeriesUniform> _tsPrecip;
    std::unique_ptr<TimeSeriesUniform> _tsTemp;

    void SetUp() override {
        _model.SetSolver("heun_explicit");
        _model.SetTimer("2020-01-01", "2020-01-10", 1, "day");

        // Snowpack brick
        _model.AddHydroUnitBrick("snowpack", "snowpack");
        _model.AddBrickLogging({"water_content", "snow_content"});

        // Snow melt process
        _model.AddBrickProcess("melt", "melt:degree_day");
        _model.SetProcessParameterValue("degree_day_factor", 3.0f);
        _model.SetProcessParameterValue("melting_temperature", 2.0f);
        _model.OutputProcessToSameBrick();
        _model.AddProcessLogging("output");

        // Add process to direct meltwater to the outlet
        _model.AddBrickProcess("meltwater", "outflow:direct");
        _model.AddProcessOutput("outlet");
        _model.AddProcessLogging("output");

        // Rain/snow splitter
        _model.AddHydroUnitSplitter("snow_rain", "snow_rain:linear");
        _model.AddSplitterForcing("precipitation");
        _model.AddSplitterForcing("temperature");
        _model.AddSplitterOutput("outlet");                       // rain
        _model.AddSplitterOutput("snowpack", ContentType::Snow);  // snow
        _model.AddSplitterParameter("transition_start", 0.0f);
        _model.AddSplitterParameter("transition_end", 2.0f);

        _model.AddLoggingToItem("outlet");

        auto precip = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                              TimeUnit::Day);
        precip->SetValues({0.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 0.0});
        _tsPrecip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
        _tsPrecip->SetData(std::move(precip));

        auto temperature = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                                   TimeUnit::Day);
        temperature->SetValues({-2.0, -1.0, -1.0, 1.0, 2.0, 3.0, 4.0, 5.0, 8.0, 9.0});
        _tsTemp = std::make_unique<TimeSeriesUniform>(VariableType::Temperature);
        _tsTemp->SetData(std::move(temperature));
    }
    void TearDown() override {
        // RAII via unique_ptr
    }
};

TEST_F(SnowpackModel, DegreeDay) {
    SettingsBasin basinSettings;
    basinSettings.AddHydroUnit(1, 100);

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinSettings));

    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(_model, basinSettings));
    EXPECT_TRUE(model.IsValid());

    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsPrecip))));
    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsTemp))));
    ASSERT_TRUE(model.AttachTimeSeriesToHydroUnits());

    EXPECT_TRUE(model.Run());

    // Check resulting discharge
    Logger* logger = model.GetLogger();
    axd modelOutputs = logger->GetOutletDischarge();
    vecDouble expectedOutputs = {0.0, 0.0, 0.0, 5.0, 10.0, 13.0, 16.0, 19.0, 17.0, 0.0};

    for (int j = 0; j < modelOutputs.size(); ++j) {
        EXPECT_NEAR(modelOutputs[j], expectedOutputs[j], 0.000001);
    }

    // Check melt and swe
    vecAxxd unitContent = model.GetLogger()->GetHydroUnitValues();

    vecDouble expectedWaterRetention = {0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0};
    vecDouble expectedSWE = {0.0, 10.0, 20.0, 25.0, 25.0, 22.0, 16.0, 7.0, 0.0, 0.0};
    vecDouble expectedMelt = {0.0, 0.0, 0.0, 0.0, 0.0, 3.0, 6.0, 9.0, 7.0, 0.0};

    for (int j = 0; j < expectedSWE.size(); ++j) {
        EXPECT_NEAR(unitContent[0](j, 0), expectedWaterRetention[j], 0.000001);
        EXPECT_NEAR(unitContent[1](j, 0), expectedSWE[j], 0.000001);
        EXPECT_NEAR(unitContent[2](j, 0), expectedMelt[j], 0.000001);
    }
}

TEST_F(SnowpackModel, ModelClosesBalance) {
    SettingsBasin basinProp;
    basinProp.AddHydroUnit(1, 1000);

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinProp));

    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(_model, basinProp));
    EXPECT_TRUE(model.IsValid());

    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsPrecip))));
    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsTemp))));
    ASSERT_TRUE(model.AttachTimeSeriesToHydroUnits());

    EXPECT_TRUE(model.Run());

    Logger* logger = model.GetLogger();

    // Water balance components
    double precip = 80;
    double totalGlacierMelt = logger->GetTotalHydroUnits("glacier:melt:output");
    double discharge = logger->GetTotalOutletDischarge();
    double et = logger->GetTotalET();
    double storage = logger->GetTotalWaterStorageChanges();

    // Balance
    double balance = discharge + et + storage - precip - totalGlacierMelt;

    EXPECT_NEAR(balance, 0.0, 0.0000001);
}

class SnowpackModelWithAspect : public ::testing::Test {
  protected:
    SettingsModel _model;
    std::unique_ptr<TimeSeriesUniform> _tsPrecip;
    std::unique_ptr<TimeSeriesUniform> _tsTemp;

    void SetUp() override {
        _model.SetSolver("heun_explicit");
        _model.SetTimer("2020-01-01", "2020-01-10", 1, "day");

        // Snowpack brick
        _model.AddHydroUnitBrick("snowpack", "snowpack");
        _model.AddBrickLogging({"water_content", "snow_content"});

        // Snow melt process
        _model.AddBrickProcess("melt", "melt:degree_day_aspect");
        _model.SetProcessParameterValue("degree_day_factor_n", 2.0f);
        _model.SetProcessParameterValue("degree_day_factor_ew", 3.0f);
        _model.SetProcessParameterValue("degree_day_factor_s", 4.0f);
        _model.SetProcessParameterValue("melting_temperature", 2.0f);
        _model.OutputProcessToSameBrick();
        _model.AddProcessLogging("output");

        // Add process to direct meltwater to the outlet
        _model.AddBrickProcess("meltwater", "outflow:direct");
        _model.AddProcessOutput("outlet");
        _model.AddProcessLogging("output");

        // Rain/snow splitter
        _model.AddHydroUnitSplitter("snow_rain", "snow_rain:linear");
        _model.AddSplitterForcing("precipitation");
        _model.AddSplitterForcing("temperature");
        _model.AddSplitterOutput("outlet");                       // rain
        _model.AddSplitterOutput("snowpack", ContentType::Snow);  // snow
        _model.AddSplitterParameter("transition_start", 0.0f);
        _model.AddSplitterParameter("transition_end", 2.0f);

        _model.AddLoggingToItem("outlet");

        auto precip = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                              TimeUnit::Day);
        precip->SetValues({0.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 0.0});
        _tsPrecip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
        _tsPrecip->SetData(std::move(precip));

        auto temperature = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                                   TimeUnit::Day);
        temperature->SetValues({-2.0, -1.0, -1.0, 1.0, 2.0, 3.0, 4.0, 5.0, 8.0, 9.0});
        _tsTemp = std::make_unique<TimeSeriesUniform>(VariableType::Temperature);
        _tsTemp->SetData(std::move(temperature));
    }
    void TearDown() override {
        // RAII via unique_ptr
    }

    // Run a single hydro unit with the given aspect class and return the outlet discharge.
    axd RunSingleUnit(const string& aspectClass, float factorNorth = 2.0f) {
        SettingsBasin basinSettings;
        basinSettings.AddHydroUnit(1, 100);
        basinSettings.SelectUnit(0);
        basinSettings.AddHydroUnitPropertyString("aspect_class", aspectClass);

        _model.SelectHydroUnitBrick("snowpack");
        _model.SelectProcess("melt");
        _model.SetProcessParameterValue("degree_day_factor_n", factorNorth);

        Subbasin subbasin;
        EXPECT_TRUE(subbasin.Initialize(basinSettings));

        ModelHydro model(&subbasin);
        EXPECT_TRUE(model.Initialize(_model, basinSettings));
        EXPECT_TRUE(model.IsValid());

        auto precipData = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                                  TimeUnit::Day);
        precipData->SetValues({0.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 0.0});
        auto precip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
        precip->SetData(std::move(precipData));

        auto tempData = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                                TimeUnit::Day);
        tempData->SetValues({-2.0, -1.0, -1.0, 1.0, 2.0, 3.0, 4.0, 5.0, 8.0, 9.0});
        auto temp = std::make_unique<TimeSeriesUniform>(VariableType::Temperature);
        temp->SetData(std::move(tempData));

        EXPECT_TRUE(model.AddTimeSeries(std::move(precip)));
        EXPECT_TRUE(model.AddTimeSeries(std::move(temp)));
        EXPECT_TRUE(model.AttachTimeSeriesToHydroUnits());
        EXPECT_TRUE(model.Run());

        return model.GetLogger()->GetOutletDischarge();
    }
};

TEST_F(SnowpackModelWithAspect, DegreeDayAspectFlatUsesEastWestFactor) {
    axd flat = RunSingleUnit("FLAT");
    axd east = RunSingleUnit("E");

    ASSERT_EQ(flat.size(), east.size());
    for (int j = 0; j < flat.size(); ++j) {
        EXPECT_NEAR(flat[j], east[j], 0.000001);
    }
}

TEST_F(SnowpackModelWithAspect, DegreeDayAspectIntercardinalUsesMeanFactor) {
    // NE with n=2 and ew=3 must behave like N with n=2.5.
    axd northEast = RunSingleUnit("NE");
    axd northMean = RunSingleUnit("N", 2.5f);

    ASSERT_EQ(northEast.size(), northMean.size());
    for (int j = 0; j < northEast.size(); ++j) {
        EXPECT_NEAR(northEast[j], northMean[j], 0.000001);
    }
}

TEST_F(SnowpackModelWithAspect, DegreeDayAspectInvalidClassThrows) {
    SettingsBasin basinSettings;
    basinSettings.AddHydroUnit(1, 100);
    basinSettings.SelectUnit(0);
    basinSettings.AddHydroUnitPropertyString("aspect_class", "UP");

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinSettings));

    ModelHydro model(&subbasin);
    EXPECT_FALSE(model.Initialize(_model, basinSettings));
}

TEST_F(SnowpackModelWithAspect, DegreeDayAspect) {
    SettingsBasin basinSettings;
    basinSettings.AddHydroUnit(1, 100);
    basinSettings.AddHydroUnit(1, 100);
    basinSettings.AddHydroUnit(1, 100);
    basinSettings.AddHydroUnit(1, 200);  // Note that it's larger (South facing)

    // Set the aspect of the hydro units
    basinSettings.SelectUnit(0);
    basinSettings.AddHydroUnitPropertyString("aspect_class", "N");
    basinSettings.SelectUnit(1);
    basinSettings.AddHydroUnitPropertyString("aspect_class", "E");
    basinSettings.SelectUnit(2);
    basinSettings.AddHydroUnitPropertyString("aspect_class", "W");
    basinSettings.SelectUnit(3);
    basinSettings.AddHydroUnitPropertyString("aspect_class", "S");

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinSettings));

    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(_model, basinSettings));
    EXPECT_TRUE(model.IsValid());

    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsPrecip))));
    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsTemp))));
    ASSERT_TRUE(model.AttachTimeSeriesToHydroUnits());

    EXPECT_TRUE(model.Run());

    // Check resulting discharge
    Logger* logger = model.GetLogger();
    axd modelOutputs = logger->GetOutletDischarge();
    vecDouble expectedOutputs = {0.0, 0.0, 0.0, 5.0, 10.0, 13.2, 16.4, 19.6, 15.6, 0.2};

    for (int j = 0; j < modelOutputs.size(); ++j) {
        EXPECT_NEAR(modelOutputs[j], expectedOutputs[j], 0.000001);
    }
}

class GlacierModel : public ::testing::Test {
  protected:
    SettingsModel _model;
    std::unique_ptr<TimeSeriesUniform> _tsTemp;

    void SetUp() override {
        _model.SetSolver("heun_explicit");
        _model.SetTimer("2020-01-01", "2020-01-10", 1, "day");

        // Glacier brick
        _model.AddHydroUnitBrick("glacier", "glacier");

        // Glacier melt process
        _model.AddBrickProcess("melt", "melt:degree_day");
        _model.AddBrickParameter("infinite_storage", 1.0);
        _model.SetProcessParameterValue("degree_day_factor", 3.0f);
        _model.SetProcessParameterValue("melting_temperature", 2.0f);
        _model.AddProcessLogging("output");
        _model.AddProcessOutput("outlet");

        _model.AddLoggingToItem("outlet");

        auto temperature = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1,
                                                                   TimeUnit::Day);
        temperature->SetValues({-2.0, -1.0, -1.0, 1.0, 2.0, 3.0, 4.0, 5.0, 8.0, 9.0});
        _tsTemp = std::make_unique<TimeSeriesUniform>(VariableType::Temperature);
        _tsTemp->SetData(std::move(temperature));
    }
    void TearDown() override {
        // RAII via unique_ptr
    }
};

TEST_F(GlacierModel, UnlimitedSupply) {
    SettingsBasin basinSettings;
    basinSettings.AddHydroUnit(1, 100);
    basinSettings.AddLandCover("glacier", "glacier", 1);

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinSettings));

    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(_model, basinSettings));
    EXPECT_TRUE(model.IsValid());

    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsTemp))));
    ASSERT_TRUE(model.AttachTimeSeriesToHydroUnits());

    EXPECT_TRUE(model.Run());

    // Check resulting discharge
    Logger* logger = model.GetLogger();
    axd modelOutputs = logger->GetOutletDischarge();
    vecDouble expectedOutputs = {0.0, 0.0, 0.0, 0.0, 0.0, 3.0, 6.0, 9.0, 18.0, 21.0};

    for (int j = 0; j < modelOutputs.size(); ++j) {
        EXPECT_NEAR(modelOutputs[j], expectedOutputs[j], 0.000001);
    }

    // Check melt and swe
    vecAxxd unitContent = model.GetLogger()->GetHydroUnitValues();

    vecDouble expectedMelt = {0.0, 0.0, 0.0, 0.0, 0.0, 3.0, 6.0, 9.0, 18.0, 21.0};

    for (int j = 0; j < expectedMelt.size(); ++j) {
        EXPECT_NEAR(unitContent[0](j, 0), expectedMelt[j], 0.000001);
    }
}

class GlacierModelWithSnowpack : public ::testing::Test {
  protected:
    SettingsModel _model;
    std::unique_ptr<TimeSeriesUniform> _tsTemp;
    std::unique_ptr<TimeSeriesUniform> _tsPrecip;

    void SetUp() override {
        _model.SetSolver("heun_explicit");
        _model.SetTimer("2020-01-01", "2020-01-08", 1, "day");

        // Precipitation
        _model.GeneratePrecipitationSplitters(true);

        // Glacier brick
        _model.AddLandCoverBrick("glacier", "glacier");

        // Snowpack brick
        _model.GenerateSnowpacks("melt:degree_day");

        // Snow melt process
        _model.SelectHydroUnitBrick("glacier_snowpack");
        _model.SelectProcess("melt");
        _model.SetProcessParameterValue("degree_day_factor", 2.0f);
        _model.AddProcessLogging("output");

        // Glacier melt process
        _model.SelectHydroUnitBrick("glacier");
        _model.AddBrickProcess("melt", "melt:degree_day", "outlet");
        _model.AddBrickParameter("no_melt_when_snow_cover", true);
        _model.AddBrickParameter("infinite_storage", 1.0);
        _model.SetProcessParameterValue("degree_day_factor", 3.0f);
        _model.AddProcessLogging("output");

        // Add process to direct meltwater to the outlet
        _model.AddBrickProcess("meltwater", "outflow:direct", "outlet", true);

        _model.AddLoggingToItem("outlet");

        auto precip = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 8), 1, TimeUnit::Day);
        precip->SetValues({8.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0});
        _tsPrecip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
        _tsPrecip->SetData(std::move(precip));

        auto temperature = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 8), 1,
                                                                   TimeUnit::Day);
        temperature->SetValues({-2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0});
        _tsTemp = std::make_unique<TimeSeriesUniform>(VariableType::Temperature);
        _tsTemp->SetData(std::move(temperature));
    }
    void TearDown() override {
        // RAII via unique_ptr
    }
};

TEST_F(GlacierModelWithSnowpack, NoIceMeltIfSnowCover) {
    SettingsBasin basinProp;
    basinProp.AddHydroUnit(1, 1000);
    basinProp.AddLandCover("glacier", "glacier", 1);

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinProp));

    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(_model, basinProp));
    EXPECT_TRUE(model.IsValid());

    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsPrecip))));
    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsTemp))));
    ASSERT_TRUE(model.AttachTimeSeriesToHydroUnits());

    EXPECT_TRUE(model.Run());

    Logger* logger = model.GetLogger();

    // Check resulting discharge
    vecAxd basinOutputs = logger->GetSubbasinValues();

    vecDouble expectedOutputs = {0.0, 4.0, 10.0, 6.0, 6.0, 6.0, 6.0, 6.0};
    axd modelOutputs = logger->GetOutletDischarge();

    for (int j = 0; j < expectedOutputs.size(); ++j) {
        EXPECT_NEAR(modelOutputs[j], expectedOutputs[j], 0.000001);
    }

    // Check melt and swe
    vecAxxd unitOutput = logger->GetHydroUnitValues();

    vecDouble expectedSnowMelt = {0.0, 4.0, 4.0, 0.0, 0.0, 0.0, 0.0, 0.0};
    vecDouble expectedIceMelt = {0.0, 0.0, 6.0, 6.0, 6.0, 6.0, 6.0, 6.0};

    for (int j = 0; j < expectedIceMelt.size(); ++j) {
        EXPECT_NEAR(unitOutput[0](j, 0), expectedIceMelt[j], 0.000001);
        EXPECT_NEAR(unitOutput[2](j, 0), expectedSnowMelt[j], 0.000001);
    }
}

TEST_F(GlacierModelWithSnowpack, ModelClosesBalance) {
    SettingsBasin basinProp;
    basinProp.AddHydroUnit(1, 1000);
    basinProp.AddLandCover("glacier", "glacier", 1);

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinProp));

    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(_model, basinProp));
    EXPECT_TRUE(model.IsValid());

    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsPrecip))));
    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsTemp))));
    ASSERT_TRUE(model.AttachTimeSeriesToHydroUnits());

    EXPECT_TRUE(model.Run());

    Logger* logger = model.GetLogger();

    // Water balance components
    double precip = 8;
    double totalGlacierMelt = logger->GetTotalHydroUnits("glacier:melt:output");
    double discharge = logger->GetTotalOutletDischarge();
    double et = logger->GetTotalET();
    double storage = logger->GetTotalWaterStorageChanges();

    // Balance
    double balance = discharge + et + storage - precip - totalGlacierMelt;

    EXPECT_NEAR(balance, 0.0, 0.0000001);
}

class MultiGlaciersModelWithTemperatureIndex : public ::testing::Test {
  protected:
    SettingsModel _model;
    std::unique_ptr<TimeSeriesUniform> _tsTemp;
    std::unique_ptr<TimeSeriesUniform> _tsPrecip;
    std::unique_ptr<TimeSeriesUniform> _tsRad;

    void SetUp() override {
        _model.SetSolver("heun_explicit");
        _model.SetTimer("2020-01-01", "2020-01-08", 1, "day");
        _model.SetLogAll(true);

        // Precipitation
        _model.GeneratePrecipitationSplitters(true);

        // Glacier land cover bricks
        _model.AddLandCoverBrick("ground", "ground");
        _model.AddLandCoverBrick("glacier_ice", "glacier");
        _model.AddLandCoverBrick("glacier_debris", "glacier");

        // Snowpack brick
        _model.GenerateSnowpacks("melt:temperature_index");

        // Glacier melt process
        _model.SelectHydroUnitBrick("glacier_ice");
        _model.AddBrickProcess("melt", "melt:temperature_index", "outlet");
        _model.AddProcessLogging("output");
        _model.AddBrickProcess("rainwater", "outflow:rest", "outlet", true);
        _model.AddBrickParameter("no_melt_when_snow_cover", true);
        _model.AddBrickParameter("infinite_storage", 1.0);
        _model.SelectHydroUnitBrick("glacier_debris");
        _model.AddBrickProcess("melt", "melt:temperature_index", "outlet");
        _model.AddProcessLogging("output");
        _model.AddBrickProcess("rainwater", "outflow:rest", "outlet", true);
        _model.AddBrickParameter("no_melt_when_snow_cover", true);
        _model.AddBrickParameter("infinite_storage", 1.0);

        // Route the rest (rain) to the outlet. The glaciers drain via their
        // 'rainwater' (outflow:rest) process, so only the ground needs an outflow here.
        _model.SelectHydroUnitBrick("ground");
        _model.AddBrickProcess("outflow", "outflow:direct", "outlet");

        _model.AddLoggingToItem("outlet");

        // Set melt process parameters
        EXPECT_TRUE(_model.SetParameterValue("type:snowpack", "radiation_coefficient", 0.0006f));
        EXPECT_TRUE(_model.SetParameterValue("type:glacier", "radiation_coefficient", 0.001f));

        auto precip = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 8), 1, TimeUnit::Day);
        precip->SetValues({8.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0});
        _tsPrecip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
        _tsPrecip->SetData(std::move(precip));

        auto temperature = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 8), 1,
                                                                   TimeUnit::Day);
        temperature->SetValues({-2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0});
        _tsTemp = std::make_unique<TimeSeriesUniform>(VariableType::Temperature);
        _tsTemp->SetData(std::move(temperature));

        auto radiation = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 8), 1,
                                                                 TimeUnit::Day);
        radiation->SetValues({100, 110, 120, 130, 140, 150, 160, 170});
        _tsRad = std::make_unique<TimeSeriesUniform>(VariableType::Radiation);
        _tsRad->SetData(std::move(radiation));
    }
    void TearDown() override {
        // RAII via unique_ptr
    }
};

TEST_F(MultiGlaciersModelWithTemperatureIndex, TemperatureIndexMelt) {
    SettingsBasin basinProp;
    basinProp.AddHydroUnit(1, 1000);
    basinProp.AddLandCover("ground", "ground", 0.2);
    basinProp.AddLandCover("glacier_ice", "glacier", 0.6);
    basinProp.AddLandCover("glacier_debris", "glacier", 0.2);
    basinProp.AddHydroUnit(2, 1000);
    basinProp.AddLandCover("ground", "ground", 0.5);
    basinProp.AddLandCover("glacier_ice", "glacier", 0.3);
    basinProp.AddLandCover("glacier_debris", "glacier", 0.2);

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinProp));

    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(_model, basinProp));
    EXPECT_TRUE(model.IsValid());

    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsPrecip))));
    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsTemp))));
    ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsRad))));
    ASSERT_TRUE(model.AttachTimeSeriesToHydroUnits());

    EXPECT_TRUE(model.Run());

    Logger* logger = model.GetLogger();

    // Water balance components
    double precip = 8;
    double totalGlacierIceMelt = logger->GetTotalHydroUnits("glacier_ice:melt:output");
    double totalGlacierDebrisMelt = logger->GetTotalHydroUnits("glacier_debris:melt:output");
    double discharge = logger->GetTotalOutletDischarge();
    double et = logger->GetTotalET();
    double storage = logger->GetTotalWaterStorageChanges();

    // Balance
    double balance = discharge + et + storage - precip - totalGlacierIceMelt - totalGlacierDebrisMelt;

    EXPECT_NEAR(balance, 0.0, 0.0000001);
}
