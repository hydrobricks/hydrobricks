#include <gtest/gtest.h>

#include <memory>

#include "ModelHydro.h"
#include "SettingsModel.h"
#include "TimeSeriesUniform.h"

/**
 * Model: a store with a capacity drained by a power-law outflow to the outlet,
 * outflow = response_factor * S * (S / capacity)^(outflow_exponent - 1).
 */
class OutflowPowerLaw : public ::testing::Test {
  protected:
    SettingsModel _model;
    std::unique_ptr<TimeSeriesUniform> _tsPrecip;

    void SetUp() override {
        _model.SetSolver("euler_explicit");
        _model.SetTimer("2020-01-01", "2020-01-10", 1, "day");

        _model.AddHydroUnitBrick("storage", "storage");
        _model.AddBrickParameter("capacity", 100.0f);
        _model.AddBrickForcing("precipitation");
        _model.AddBrickLogging("water_content");
        _model.AddBrickProcess("outflow", "outflow:power_law");
        _model.SetProcessParameterValue("response_factor", 0.1f);
        _model.AddProcessLogging("output");
        _model.AddProcessOutput("outlet");

        _model.AddLoggingToItem("outlet");

        auto data = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 10), 1, TimeUnit::Day);
        data->SetValues({0.0, 50.0, 0.0, 0.0, 30.0, 0.0, 0.0, 0.0, 0.0, 0.0});
        _tsPrecip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
        _tsPrecip->SetData(std::move(data));
    }

    void RunAndCheck(const vecDouble& expectedOutputs) {
        SettingsBasin basinSettings;
        basinSettings.AddHydroUnit(1, 100);

        Subbasin subbasin;
        EXPECT_TRUE(subbasin.Initialize(basinSettings));

        ModelHydro model(&subbasin);
        ASSERT_TRUE(model.Initialize(_model, basinSettings));

        ASSERT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(_tsPrecip))));
        ASSERT_TRUE(model.AttachTimeSeriesToHydroUnits());

        EXPECT_TRUE(model.Run());

        vecAxd basinOutputs = model.GetLogger()->GetSubbasinValues();
        for (auto& basinOutput : basinOutputs) {
            ASSERT_EQ(basinOutput.size(), expectedOutputs.size());
            for (int j = 0; j < basinOutput.size(); ++j) {
                EXPECT_NEAR(basinOutput[j], expectedOutputs[j], 0.000001);
            }
        }

        // The water balance closes.
        vecAxxd unitContent = model.GetLogger()->GetHydroUnitValues();
        double storageContent = unitContent[0](9, 0);
        EXPECT_NEAR(80.0 - basinOutputs[0].sum() - storageContent, 0, 0.0000000001);
    }
};

TEST_F(OutflowPowerLaw, LinearReservoirByDefault) {
    // Explicit Euler, daily: out_t = 0.1 S_t; S_{t+1} = S_t + P_t - out_t
    RunAndCheck({0.000000, 0.000000, 5.000000, 4.500000, 4.050000, 6.645000, 5.980500, 5.382450, 4.844205, 4.359784});
}

TEST_F(OutflowPowerLaw, ExponentSlowsTheDrainageOfAPartlyFilledStore) {
    _model.SelectHydroUnitBrickByName("storage");
    _model.SelectProcess("outflow");
    _model.SetProcessParameterValue("outflow_exponent", 2.0f);

    // out_t = 0.1 S_t (S_t / 100)
    RunAndCheck({0.000000, 0.000000, 2.500000, 2.256250, 2.046997, 5.357765, 4.602128, 3.998900, 3.509136, 3.105702});
}

TEST_F(OutflowPowerLaw, StoreWithoutCapacityFailsInitialization) {
    SettingsModel settings;
    settings.SetSolver("euler_explicit");
    settings.SetTimer("2020-01-01", "2020-01-10", 1, "day");
    settings.AddHydroUnitBrick("storage", "storage");
    settings.AddBrickForcing("precipitation");
    settings.AddBrickProcess("outflow", "outflow:power_law");
    settings.AddProcessOutput("outlet");

    SettingsBasin basinSettings;
    basinSettings.AddHydroUnit(1, 100);

    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinSettings));

    ModelHydro model(&subbasin);
    EXPECT_FALSE(model.Initialize(settings, basinSettings));
}
