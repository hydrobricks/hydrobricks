#include <gtest/gtest.h>

#include <memory>
#include <string>

#include "ModelHydro.h"
#include "SettingsModel.h"
#include "TimeSeriesUniform.h"

/**
 * routing:hbv is the HBV triangular unit hydrograph (MAXBAS): the water reaching the
 * routing brick in a step leaves it spread over the next ceil(maxbas) steps, with the
 * weights of a triangle of base maxbas. Upstream of the routing brick nothing changes,
 * so the routed outlet discharge must be the convolution of the direct one with the
 * unit hydrograph ordinates.
 *
 * Exact with the explicit Euler, the exponential Euler (the default) and the analytic
 * solver. Not with Heun / RK4 (as routing:delay): their stages read the routing
 * inflow at predicted states, which the schedule then books as the committed inflow.
 */
class RoutingHBV : public ::testing::TestWithParam<std::string> {
  protected:
    // Rain on a linear reservoir draining to the outlet directly (maxbas = 0) or
    // through the HBV routing. Returns the outlet discharge per (daily) step [mm].
    static axd Run(double maxbas, const std::string& solver, bool twoUnits = false) {
        SettingsModel settings;
        settings.SetSolver(solver);
        settings.SetTimer("2020-01-01", "2020-01-20", 1, "day");

        settings.AddHydroUnitBrick("reservoir", "storage");
        settings.AddBrickForcing("precipitation");
        settings.AddBrickProcess("outflow", "outflow:linear");
        settings.SetProcessParameterValue("response_factor", 0.5f);
        settings.AddProcessOutput(maxbas > 0 ? "routing" : "outlet");

        if (maxbas > 0) {
            settings.AddHydroUnitBrick("routing", "storage");
            settings.AddBrickProcess("routing", "routing:hbv");
            settings.SetProcessParameterValue("maxbas", static_cast<float>(maxbas));
            settings.AddProcessOutput("outlet");
        }
        settings.AddLoggingToItem("outlet");

        auto data = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 20), 1, TimeUnit::Day);
        data->SetValues({0, 20, 0, 0, 10, 30, 0, 0, 0, 5, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0});
        auto precip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
        precip->SetData(std::move(data));

        SettingsBasin basinSettings;
        basinSettings.AddHydroUnit(1, 100);
        if (twoUnits) {
            // The outlet fluxes are then weighted by the unit area fractions (1/4, 3/4).
            basinSettings.AddHydroUnit(2, 300);
        }
        Subbasin subbasin;
        EXPECT_TRUE(subbasin.Initialize(basinSettings));

        ModelHydro model(&subbasin);
        EXPECT_TRUE(model.Initialize(settings, basinSettings));
        EXPECT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(precip))));
        EXPECT_TRUE(model.AttachTimeSeriesToHydroUnits());
        EXPECT_TRUE(model.Run());

        return model.GetLogger()->GetOutletDischarge();
    }
};

TEST_P(RoutingHBV, MaxbasOneChangesNothing) {
    axd direct = Run(0.0, GetParam());
    axd routed = Run(1.0, GetParam());
    ASSERT_EQ(direct.size(), routed.size());
    for (Eigen::Index i = 0; i < direct.size(); ++i) {
        EXPECT_NEAR(routed(i), direct(i), 1e-9) << "step " << i;
    }
}

TEST_P(RoutingHBV, RoutedIsTheConvolutionWithTheTriangle) {
    // Triangle of base 4 days: the ordinates 1/8, 3/8, 3/8, 1/8.
    const double weights[] = {0.125, 0.375, 0.375, 0.125};
    axd direct = Run(0.0, GetParam());
    axd routed = Run(4.0, GetParam());
    ASSERT_EQ(direct.size(), routed.size());
    for (Eigen::Index i = 0; i < direct.size(); ++i) {
        double expected = 0;
        for (int j = 0; j < 4 && j <= i; ++j) {
            expected += weights[j] * direct(i - j);
        }
        EXPECT_NEAR(routed(i), expected, 1e-6) << "step " << i;
    }
}

TEST_P(RoutingHBV, SeveralUnitsRoutedIsTheConvolutionWithTheTriangle) {
    const double weights[] = {0.125, 0.375, 0.375, 0.125};
    axd direct = Run(0.0, GetParam(), true);
    axd routed = Run(4.0, GetParam(), true);
    ASSERT_EQ(direct.size(), routed.size());
    for (Eigen::Index i = 0; i < direct.size(); ++i) {
        double expected = 0;
        for (int j = 0; j < 4 && j <= i; ++j) {
            expected += weights[j] * direct(i - j);
        }
        EXPECT_NEAR(routed(i), expected, 1e-6) << "step " << i;
    }
}

// Two reservoirs feeding the routing (the first also feeding the second), as the quick
// and slow reservoirs of Socont.
static axd RunTwoInputs(double maxbas, const std::string& solver) {
    SettingsModel settings;
    settings.SetSolver(solver);
    settings.SetTimer("2020-01-01", "2020-01-20", 1, "day");

    settings.AddHydroUnitBrick("quick", "storage");
    settings.AddBrickForcing("precipitation");
    settings.AddBrickProcess("outflow", "outflow:linear");
    settings.SetProcessParameterValue("response_factor", 0.5f);
    settings.AddProcessOutput(maxbas > 0 ? "routing" : "outlet");
    settings.AddBrickProcess("percolation", "outflow:linear");
    settings.SetProcessParameterValue("response_factor", 0.2f);
    settings.AddProcessOutput("slow");

    settings.AddHydroUnitBrick("slow", "storage");
    settings.AddBrickProcess("outflow", "outflow:linear");
    settings.SetProcessParameterValue("response_factor", 0.1f);
    settings.AddProcessOutput(maxbas > 0 ? "routing" : "outlet");

    if (maxbas > 0) {
        settings.AddHydroUnitBrick("routing", "storage");
        settings.AddBrickProcess("routing", "routing:hbv");
        settings.SetProcessParameterValue("maxbas", static_cast<float>(maxbas));
        settings.AddProcessOutput("outlet");
    }
    settings.AddLoggingToItem("outlet");

    auto data = std::make_unique<TimeSeriesDataRegular>(GetMJD(2020, 1, 1), GetMJD(2020, 1, 20), 1, TimeUnit::Day);
    data->SetValues({0, 20, 0, 0, 10, 30, 0, 0, 0, 5, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0});
    auto precip = std::make_unique<TimeSeriesUniform>(VariableType::Precipitation);
    precip->SetData(std::move(data));

    SettingsBasin basinSettings;
    basinSettings.AddHydroUnit(1, 100);
    Subbasin subbasin;
    EXPECT_TRUE(subbasin.Initialize(basinSettings));

    ModelHydro model(&subbasin);
    EXPECT_TRUE(model.Initialize(settings, basinSettings));
    EXPECT_TRUE(model.AddTimeSeries(std::unique_ptr<TimeSeries>(std::move(precip))));
    EXPECT_TRUE(model.AttachTimeSeriesToHydroUnits());
    EXPECT_TRUE(model.Run());

    return model.GetLogger()->GetOutletDischarge();
}

TEST_P(RoutingHBV, TwoInputsRoutedIsTheConvolutionWithTheTriangle) {
    const double weights[] = {0.125, 0.375, 0.375, 0.125};
    axd direct = RunTwoInputs(0.0, GetParam());
    axd routed = RunTwoInputs(4.0, GetParam());
    ASSERT_EQ(direct.size(), routed.size());
    for (Eigen::Index i = 0; i < direct.size(); ++i) {
        double expected = 0;
        for (int j = 0; j < 4 && j <= i; ++j) {
            expected += weights[j] * direct(i - j);
        }
        EXPECT_NEAR(routed(i), expected, 1e-6) << "step " << i;
    }
}

INSTANTIATE_TEST_SUITE_P(Solvers, RoutingHBV,
                         ::testing::Values("euler_explicit", "exponential_euler", "analytic_linear"));
