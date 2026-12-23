import math
import os.path
import tempfile
from pathlib import Path

import numpy as np
import pytest

import hydrobricks as hb
from hydrobricks.parameters import ParamSpec, validate_process_param_specs


def test_parameter_creation():
    hb.ParameterSet()


def test_define_parameter():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["a_snow", "sdd"],
        min_val=0,
        max_val=10,
        mandatory=False,
    )
    assert list(parameter_set)[0].component == "snowpack"
    assert list(parameter_set)[0].name == "degree_day_factor"
    assert list(parameter_set)[0].unit == "mm/d"
    assert list(parameter_set)[0].aliases == ["a_snow", "sdd"]
    assert list(parameter_set)[0].min == 0
    assert list(parameter_set)[0].max == 10
    assert not list(parameter_set)[0].mandatory
    assert list(parameter_set)[0].value is None


def test_set_monthly_values():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="forest_canopy",
        name="capacity",
        aliases=["ic"],
        min_val=0,
        max_val=10,
    )
    values = [1, 1, 1, 2, 3, 4, 5, 4, 3, 2, 1, 1]
    parameter_set.set_monthly_values("ic", values)
    # The scalar value is set to the annual mean.
    assert parameter_set.get("ic") == pytest.approx(sum(values) / 12.0)
    # The monthly values are retrievable for the model to push.
    monthly = parameter_set.get_monthly_parameters()
    assert monthly == [("forest_canopy", "capacity", [float(v) for v in values])]


def test_set_monthly_values_wrong_length():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="forest_canopy",
        name="capacity",
        aliases=["ic"],
        min_val=0,
        max_val=10,
    )
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_monthly_values("ic", [1, 2, 3])


def test_set_monthly_values_out_of_range():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="forest_canopy",
        name="capacity",
        aliases=["ic"],
        min_val=0,
        max_val=10,
    )
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_monthly_values("ic", [1] * 11 + [50])


def test_set_spatial():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="soil_moisture",
        name="capacity",
        aliases=["fc"],
        min_val=0,
        max_val=3000,
    )
    parameter_set.set_spatial("fc", "fc")
    assert parameter_set.get_spatial_parameters() == [
        ("soil_moisture", "capacity", "fc")
    ]


def test_set_spatial_unknown_parameter():
    parameter_set = hb.ParameterSet()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_spatial("does_not_exist", "prop")


def _monthly_and_spatial_parameter_set():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="soil_moisture",
        name="capacity",
        aliases=["fc"],
        min_val=0,
        max_val=3000,
    )
    return parameter_set


def test_set_spatial_rejects_a_monthly_parameter():
    # The per-unit value takes precedence over the shared one the monthly update
    # writes, so the combination would silently drop the monthly variation.
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.set_monthly_values("fc", [100] * 12)
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_spatial("fc", "fc")


def test_set_monthly_values_rejects_a_spatial_parameter():
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.set_spatial("fc", "fc")
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_monthly_values("fc", [100] * 12)


def test_set_spatial_monthly():
    parameter_set = _monthly_and_spatial_parameter_set()
    props = [f"fc_{month:02d}" for month in range(1, 13)]
    parameter_set.set_spatial_monthly("fc", props)
    assert parameter_set.get_spatial_monthly_parameters() == [
        ("soil_moisture", "capacity", props)
    ]
    # It is the spatial-and-monthly mechanism, not the plain spatial one.
    assert parameter_set.get_spatial_parameters() == []
    assert parameter_set.get_monthly_parameters() == []


def test_set_spatial_monthly_needs_twelve_properties():
    parameter_set = _monthly_and_spatial_parameter_set()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_spatial_monthly("fc", ["fc_01", "fc_02"])


def test_set_spatial_monthly_replaces_a_spatial_parameter():
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.set_spatial("fc", "fc")
    parameter_set.set_spatial_monthly("fc", [f"fc_{m:02d}" for m in range(1, 13)])
    assert parameter_set.get_spatial_parameters() == []
    assert len(parameter_set.get_spatial_monthly_parameters()) == 1


def test_set_spatial_replaces_a_spatial_monthly_parameter():
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.set_spatial_monthly("fc", [f"fc_{m:02d}" for m in range(1, 13)])
    parameter_set.set_spatial("fc", "fc")
    assert parameter_set.get_spatial_monthly_parameters() == []
    assert len(parameter_set.get_spatial_parameters()) == 1


def test_set_spatial_monthly_rejects_shared_monthly_values():
    # The shared monthly value would never reach a unit carrying its own series.
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.set_monthly_values("fc", [100] * 12)
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_spatial_monthly("fc", [f"fc_{m:02d}" for m in range(1, 13)])


def test_set_monthly_values_rejects_a_spatial_monthly_parameter():
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.set_spatial_monthly("fc", [f"fc_{m:02d}" for m in range(1, 13)])
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_monthly_values("fc", [100] * 12)


def _hydro_units_with(properties):
    """Two hydro units carrying the given per-unit properties."""
    hydro_units = hb.HydroUnits()
    hydro_units.add_property("area", np.array([1e6, 1e6]), "m2", set_first=True)
    for name, values in properties.items():
        hydro_units.add_property(name, np.array(values, dtype=float), "mm")
    return hydro_units


def test_check_spatial_values_accepts_values_in_range():
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.set_spatial("fc", "fc")

    parameter_set.check_spatial_values(_hydro_units_with({"fc": [50.0, 2000.0]}))


def test_check_spatial_values_rejects_a_value_out_of_range():
    # The per-unit values are only known once the parameters meet the hydro units,
    # so this is where the range check of set_values() catches up with them.
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.set_spatial("fc", "fc")

    with pytest.raises(hb.ConfigurationError) as error:
        parameter_set.check_spatial_values(_hydro_units_with({"fc": [50.0, 5000.0]}))

    assert "fc" in str(error.value)
    assert "set_spatial()" in str(error.value)


def test_check_spatial_monthly_values_rejects_a_value_out_of_range():
    parameter_set = _monthly_and_spatial_parameter_set()
    names = [f"fc_{month:02d}" for month in range(1, 13)]
    parameter_set.set_spatial_monthly("fc", names)
    properties = {name: [100.0, 100.0] for name in names}
    properties["fc_07"] = [100.0, -1.0]

    with pytest.raises(hb.ConfigurationError) as error:
        parameter_set.check_spatial_values(_hydro_units_with(properties))

    assert "fc_07" in str(error.value)
    assert "set_spatial_monthly()" in str(error.value)


def test_check_spatial_values_ignores_a_missing_property():
    # Units lacking the property fall back on the scalar value, already checked.
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.set_spatial("fc", "not_there")

    parameter_set.check_spatial_values(_hydro_units_with({"fc": [5000.0, 5000.0]}))


def test_monthly_and_spatial_on_different_parameters():
    # The restriction is per parameter: two different ones can each use a mechanism.
    parameter_set = _monthly_and_spatial_parameter_set()
    parameter_set.define_parameter(
        component="forest_canopy",
        name="capacity",
        aliases=["ic"],
        min_val=0,
        max_val=10,
    )
    parameter_set.set_spatial("fc", "fc")
    parameter_set.set_monthly_values("ic", [1] * 12)

    assert parameter_set.get_spatial_parameters() == [
        ("soil_moisture", "capacity", "fc")
    ]
    assert len(parameter_set.get_monthly_parameters()) == 1


def test_define_parameter_min_max_mismatch():
    parameter_set = hb.ParameterSet()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.define_parameter(
            component="snowpack",
            name="degree_day_factor",
            unit="mm/d",
            aliases=["a_snow", "sdd"],
            min_val=3,
            max_val=2,
        )


def test_define_parameter_with_list():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["a_snow", "sdd"],
        min_val=[0, 1, 2, 3],
        max_val=[10, 11, 12, 13],
    )
    assert list(parameter_set)[0].min == [0, 1, 2, 3]
    assert list(parameter_set)[0].max == [10, 11, 12, 13]


def test_define_parameter_with_list_after_float():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="glacier", name="degree_day_factor", min_val=0, max_val=8
    )
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        min_val=[0, 1, 2, 3],
        max_val=[10, 11, 12, 13],
    )
    assert list(parameter_set)[1].min == [0, 1, 2, 3]
    assert list(parameter_set)[1].max == [10, 11, 12, 13]


def test_define_parameter_min_max_mismatch_types():
    parameter_set = hb.ParameterSet()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.define_parameter(
            component="snowpack",
            name="degree_day_factor",
            unit="mm/d",
            aliases=["a_snow", "sdd"],
            min_val=0,
            max_val=[1, 2],
        )
    with pytest.raises(hb.ConfigurationError):
        parameter_set.define_parameter(
            component="snowpack",
            name="degree_day_factor",
            unit="mm/d",
            aliases=["a_snow", "sdd"],
            min_val=[1, 2],
            max_val=3,
        )


def test_define_parameter_min_max_mismatch_list_size():
    parameter_set = hb.ParameterSet()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.define_parameter(
            component="snowpack",
            name="degree_day_factor",
            unit="mm/d",
            aliases=["a_snow", "sdd"],
            min_val=[0, 0],
            max_val=[1, 2, 3],
        )


def test_define_parameter_min_max_mismatch_in_list():
    parameter_set = hb.ParameterSet()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.define_parameter(
            component="snowpack",
            name="degree_day_factor",
            unit="mm/d",
            aliases=["a_snow", "sdd"],
            min_val=[3, 4],
            max_val=[1, 2],
        )


def test_define_parameter_nb_rows_is_correct():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["x", "y"],
        default=3,
        min_val=0,
        max_val=10,
        mandatory=True,
    )
    parameter_set.define_parameter(
        component="snowpack",
        name="melting_temperature",
        unit="°C",
        aliases=["z"],
        default=0,
        min_val=0,
        max_val=5,
        mandatory=False,
    )
    assert len(list(parameter_set)) == 2
    assert list(parameter_set)[0].aliases == ["x", "y"]
    assert list(parameter_set)[1].aliases == ["z"]


def test_define_parameter_use_default():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        default=3,
        min_val=0,
        max_val=10,
        mandatory=False,
    )
    assert list(parameter_set)[0].value == 3


def test_define_parameter_use_default_with_list():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        default=[3, 4, 5],
        mandatory=False,
    )
    assert list(parameter_set)[0].value == [3, 4, 5]


def test_define_parameter_not_using_default_if_mandatory():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        default=3,
        min_val=0,
        max_val=10,
        mandatory=True,
    )
    assert list(parameter_set)[0].value is None


def test_define_parameter_alias_already_used():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["as", "sd"],
    )
    with pytest.raises(hb.ConfigurationError):
        parameter_set.define_parameter(
            component="glacier",
            name="degree_day_factor",
            unit="mm/d",
            aliases=["as", "gdd"],
        )


def test_set_parameter_value_by_alias():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["as", "sd"],
    )
    parameter_set.define_parameter(
        component="glacier", name="degree_day_factor", unit="mm/d", aliases=["ag", "gd"]
    )
    parameter_set.set_values({"as": 2, "gd": 3})
    assert parameter_set.get("as") == 2
    assert parameter_set.get("ag") == 3


def test_set_parameter_value_as_list():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["as", "sd"],
    )
    parameter_set.define_parameter(
        component="glacier", name="degree_day_factor", unit="mm/d", aliases=["ag", "gd"]
    )
    parameter_set.set_values({"as": [2, 3], "gd": [3, 4]})
    assert parameter_set.get("as") == [2, 3]
    assert parameter_set.get("ag") == [3, 4]


def test_set_parameter_value_by_name():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack", name="degree_day_factor", unit="mm/d", aliases=["as"]
    )
    parameter_set.define_parameter(
        component="glacier", name="degree_day_factor", unit="mm/d", aliases=["ag"]
    )
    parameter_set.set_values(
        {"snowpack:degree_day_factor": 2, "glacier:degree_day_factor": 3}
    )
    assert parameter_set.get("as") == 2
    assert parameter_set.get("ag") == 3


def test_set_parameter_value_not_found():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack", name="degree_day_factor", unit="mm/d", aliases=["as"]
    )
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_values({"xy": 2})


def test_set_parameter_value_too_low():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["as"],
        min_val=2,
        max_val=6,
    )
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_values({"as": 1})


def test_set_parameter_value_too_high():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["as"],
        min_val=2,
        max_val=6,
    )
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_values({"as": 10})


def test_set_parameter_value_with_list_too_low():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["as"],
        min_val=[0, 1],
        max_val=[2, 3],
    )
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_values({"as": [1, 0]})


def test_set_parameter_value_with_list_too_high():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["as"],
        min_val=[0, 1],
        max_val=[2, 3],
    )
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_values({"as": [1, 5]})


@pytest.fixture
def parameter_set():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["a_snow", "sdd"],
        min_val=0,
        max_val=10,
        mandatory=True,
    )
    parameter_set.define_parameter(
        component="snowpack",
        name="melting_temperature",
        unit="°C",
        min_val=0,
        max_val=5,
        default=0,
        mandatory=False,
    )
    parameter_set.define_parameter(
        component="slow_reservoir",
        name="capacity",
        unit="mm",
        aliases=["A"],
        min_val=0,
        max_val=3000,
        mandatory=True,
    )
    parameter_set.set_values({"a_snow": 3, "A": 200})
    return parameter_set


def test_create_json_parameter_file_created(parameter_set: hb.ParameterSet):
    with tempfile.TemporaryDirectory() as tmp_dir:
        parameter_set.save_as(tmp_dir, "parameters", "json")
        assert os.path.isfile(Path(tmp_dir) / "parameters.json")


def test_create_json_parameter_file_content(parameter_set: hb.ParameterSet):
    with tempfile.TemporaryDirectory() as tmp_dir:
        parameter_set.save_as(tmp_dir, "parameters", "json")
        txt = Path(tmp_dir + "/parameters.json").read_text()
        assert '"degree_day_factor": 3' in txt
        assert '"capacity": 200' in txt


def test_create_yaml_parameter_file_created(parameter_set: hb.ParameterSet):
    with tempfile.TemporaryDirectory() as tmp_dir:
        parameter_set.save_as(tmp_dir, "parameters", "yaml")
        assert os.path.isfile(Path(tmp_dir) / "parameters.yaml")


def test_create_yaml_parameter_file_content(parameter_set: hb.ParameterSet):
    with tempfile.TemporaryDirectory() as tmp_dir:
        parameter_set.save_as(tmp_dir, "parameters", "yaml")
        txt = Path(tmp_dir + "/parameters.yaml").read_text()
        assert "degree_day_factor: 3" in txt
        assert "capacity: 200" in txt


def test_set_random_values(parameter_set: hb.ParameterSet):
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack", name="melt_factor", aliases=["dd"], min_val=0, max_val=10
    )
    parameter_set.define_parameter(
        component="snowpack", name="melting_temp", aliases=["mt"], min_val=0, max_val=5
    )
    parameter_set.define_parameter(
        component="reservoir", name="capacity", aliases=["A"], min_val=0, max_val=3000
    )
    parameter_set.set_random_values(["dd", "mt", "A"])
    assert parameter_set.get("dd") >= 0
    assert parameter_set.get("dd") <= 10
    assert parameter_set.get("mt") >= 0
    assert parameter_set.get("mt") <= 5
    assert parameter_set.get("A") >= 0
    assert parameter_set.get("A") <= 3000


def test_set_random_values_with_lists(parameter_set: hb.ParameterSet):
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="melt_factor",
        aliases=["dd"],
        min_val=[0, 1],
        max_val=[2, 3],
    )
    parameter_set.define_parameter(
        component="snowpack",
        name="melting_temp",
        aliases=["mt"],
        min_val=[1, 2],
        max_val=[3, 4],
    )
    parameter_set.define_parameter(
        component="reservoir",
        name="capacity",
        aliases=["A"],
        min_val=[0, 10],
        max_val=[10, 200],
    )
    parameter_set.set_random_values(["dd", "mt", "A"])
    assert parameter_set.get("dd")[0] >= 0
    assert parameter_set.get("dd")[0] <= 2
    assert parameter_set.get("dd")[1] >= 1
    assert parameter_set.get("dd")[1] <= 3
    assert parameter_set.get("mt")[0] >= 1
    assert parameter_set.get("mt")[0] <= 3
    assert parameter_set.get("mt")[1] >= 2
    assert parameter_set.get("mt")[1] <= 4
    assert parameter_set.get("A")[0] >= 0
    assert parameter_set.get("A")[0] <= 10
    assert parameter_set.get("A")[1] >= 10
    assert parameter_set.get("A")[1] <= 200


def test_reset_random_values_with_lists(parameter_set: hb.ParameterSet):
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="melt_factor",
        aliases=["dd"],
        min_val=[0, 1],
        max_val=[2, 3],
    )
    parameter_set.set_random_values(["dd"])
    parameter_set.set_random_values(["dd"])
    assert parameter_set.get("dd")[0] >= 0
    assert parameter_set.get("dd")[0] <= 2
    assert parameter_set.get("dd")[1] >= 1
    assert parameter_set.get("dd")[1] <= 3


def test_get_model_only_parameters(parameter_set: hb.ParameterSet):
    parameter_set.add_data_parameter("lapse", 0.6, min_val=0, max_val=1)
    model_params = parameter_set.get_model_parameters()
    assert len(model_params) == 3


def test_change_parameter_range(parameter_set: hb.ParameterSet):
    parameter_set.change_range("a_snow", 2, 8)
    assert list(parameter_set)[0].min == 2
    assert list(parameter_set)[0].max == 8


@pytest.fixture
def parameter_set_constraints():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="reservoir",
        name="coefficient_1",
        aliases=["k1"],
        min_val=0,
        max_val=1,
    )
    parameter_set.define_parameter(
        component="reservoir",
        name="coefficient_2",
        aliases=["k2"],
        min_val=0,
        max_val=1,
    )
    parameter_set.define_parameter(
        component="reservoir",
        name="coefficient_3",
        aliases=["k3"],
        min_val=0,
        max_val=1,
    )
    parameter_set.define_constraint("k1", "<", "k2")
    parameter_set.define_constraint("k2", "<", "k3")
    return parameter_set


def test_define_constraints_satisfied(parameter_set_constraints: hb.ParameterSet):
    assert len(parameter_set_constraints.constraints) == 2
    parameter_set_constraints.set_values({"k1": 0.2, "k2": 0.3, "k3": 0.4})
    assert parameter_set_constraints.constraints_satisfied()


def test_define_constraints_not_satisfied(parameter_set_constraints: hb.ParameterSet):
    assert len(parameter_set_constraints.constraints) == 2
    parameter_set_constraints.set_values({"k1": 0.2, "k2": 0.1, "k3": 0.4})
    assert not parameter_set_constraints.constraints_satisfied()


def test_define_constraints_removed(parameter_set_constraints: hb.ParameterSet):
    assert len(parameter_set_constraints.constraints) == 2
    parameter_set_constraints.remove_constraint("k1", "<", "k2")
    assert len(parameter_set_constraints.constraints) == 1


@pytest.fixture
def parameter_set_with_transform():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="production_store",
        name="capacity",
        unit="mm",
        aliases=["X1"],
        min_val=1,
        max_val=1000,
        mandatory=True,
    )
    parameter_set.set_transform("X1", math.log, math.exp)
    return parameter_set


def test_set_transform_real_to_transformed_round_trip(parameter_set_with_transform):
    ps = parameter_set_with_transform
    ps.set_values({"X1": 100})
    assert ps.get("X1") == 100
    assert ps.get_transformed("X1") == pytest.approx(math.log(100))


def test_set_transform_transformed_input_back_transformed(parameter_set_with_transform):
    ps = parameter_set_with_transform
    ps.set_values({"X1": math.log(100)}, transformed=True)
    assert ps.get("X1") == pytest.approx(100)
    assert ps.get_transformed("X1") == pytest.approx(math.log(100))


def test_set_transform_transformed_input_out_of_real_range(
    parameter_set_with_transform,
):
    ps = parameter_set_with_transform
    # exp(10) ~ 22026 > max (1000), so the back-transformed real value is out of range.
    with pytest.raises(hb.ConfigurationError):
        ps.set_values({"X1": 10}, transformed=True)


def test_set_values_transformed_without_transform_is_identity():
    ps = hb.ParameterSet()
    ps.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        aliases=["a_snow"],
        min_val=0,
        max_val=10,
    )
    ps.set_values({"a_snow": 3}, transformed=True)
    assert ps.get("a_snow") == 3
    assert ps.get_transformed("a_snow") == 3


def test_get_for_spotpy_uses_transformed_bounds(parameter_set_with_transform):
    pytest.importorskip("spotpy")
    ps = parameter_set_with_transform
    ps.allow_changing = ["X1"]
    spotpy_params = ps.get_for_spotpy()
    assert len(spotpy_params) == 1
    param = spotpy_params[0]
    # spotpy adds a tiny step offset to minbound, so use an absolute tolerance.
    assert param.minbound == pytest.approx(math.log(1), abs=1e-3)
    assert param.maxbound == pytest.approx(math.log(1000), abs=1e-3)


def test_set_transform_on_list_parameter_raises():
    ps = hb.ParameterSet()
    ps.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        aliases=["a_snow"],
        min_val=[0, 1],
        max_val=[2, 3],
    )
    with pytest.raises(hb.ConfigurationError):
        ps.set_transform("a_snow", math.log, math.exp)


def test_range_and_constraints_use_real_values_with_transform():
    ps = hb.ParameterSet()
    ps.define_parameter(
        component="reservoir", name="k1", aliases=["k1"], min_val=1, max_val=1000
    )
    ps.define_parameter(
        component="reservoir", name="k2", aliases=["k2"], min_val=1, max_val=1000
    )
    ps.set_transform("k1", math.log, math.exp)
    ps.define_constraint("k1", "<", "k2")
    ps.set_values({"k1": 10, "k2": 100})
    assert ps.range_satisfied()
    assert ps.constraints_satisfied()
    ps.set_values({"k1": 200, "k2": 100})
    assert not ps.constraints_satisfied()


def test_validate_process_param_specs():
    # Ensure current PROCESS_PARAM_SPECS structure is valid
    validate_process_param_specs()


def test_validate_process_param_specs_duplicate_detection():
    # Ensure duplicate parameter names within same process raise an error
    bad_specs = {
        "test:proc": [ParamSpec(name="dup"), ParamSpec(name="dup")]  # duplicate name
    }
    with pytest.raises(hb.ConfigurationError):
        validate_process_param_specs(bad_specs)


def test_get_for_spotpy_with_and_without_prior():
    # Parameters without a prior become Uniform; a parameter with a set prior keeps
    # that prior object (regression: the NaN check must not call np.isnan on it).
    spotpy = pytest.importorskip("spotpy")
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="degree_day_factor",
        unit="mm/d",
        aliases=["a_snow"],
        min_val=0,
        max_val=10,
    )
    parameter_set.define_parameter(
        component="surface_runoff",
        name="response_factor",
        unit="1/d",
        aliases=["k_quick"],
        min_val=0.05,
        max_val=0.5,
    )
    parameter_set.allow_changing = ["a_snow", "k_quick"]

    # Without any prior: all Uniform.
    spotpy_params = parameter_set.get_for_spotpy()
    assert all(isinstance(p, spotpy.parameter.Uniform) for p in spotpy_params)

    # With a prior on a_snow: that one keeps the supplied prior object.
    parameter_set.set_prior("a_snow", spotpy.parameter.Normal(mean=4, stddev=2))
    spotpy_params = parameter_set.get_for_spotpy()
    assert isinstance(spotpy_params[0], spotpy.parameter.Normal)
    assert isinstance(spotpy_params[1], spotpy.parameter.Uniform)


def _two_parameter_set(dep_range=(0.0, 1.0), drv_range=(0.0, 1.0)):
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="slz1",
        name="response_factor",
        aliases=["k_a"],
        min_val=drv_range[0],
        max_val=drv_range[1],
    )
    parameter_set.define_parameter(
        component="slz3",
        name="response_factor",
        aliases=["k_b"],
        min_val=dep_range[0],
        max_val=dep_range[1],
    )
    return parameter_set


def test_link_parameter_with_factor():
    parameter_set = _two_parameter_set()
    parameter_set.link_parameter("k_b", "k_a", factor=0.25)
    parameter_set.set_values({"k_a": 0.8})
    assert parameter_set.get("k_b") == pytest.approx(0.2)
    assert parameter_set.get_link("k_b") == ("k_a", 0.25)
    assert parameter_set.get_link("slz3:response_factor") == ("k_a", 0.25)
    assert parameter_set.get_link("k_a") is None


def test_link_parameter_factor_checks_scaled_range():
    # k_a in [0, 1] times 2 reaches 2, outside k_b's [0, 1].
    parameter_set = _two_parameter_set()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.link_parameter("k_b", "k_a", factor=2.0)
    # Times 0.5 fits within [0, 0.5].
    parameter_set = _two_parameter_set(dep_range=(0.0, 0.5))
    parameter_set.link_parameter("k_b", "k_a", factor=0.5)


@pytest.mark.parametrize("factor", [0.0, -1.0, float("nan")])
def test_link_parameter_rejects_non_positive_factor(factor):
    parameter_set = _two_parameter_set()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.link_parameter("k_b", "k_a", factor=factor)


def test_linked_parameter_given_value_is_overridden_with_warning(caplog):
    parameter_set = _two_parameter_set()
    parameter_set.link_parameter("k_b", "k_a", factor=0.5)
    with caplog.at_level("WARNING", logger="hydrobricks.parameters"):
        parameter_set.set_values({"k_a": 0.4, "k_b": 0.9})
    assert parameter_set.get("k_b") == pytest.approx(0.2)
    assert "ignored" in caplog.text
    caplog.clear()
    # A value consistent with the link is accepted silently.
    with caplog.at_level("WARNING", logger="hydrobricks.parameters"):
        parameter_set.set_values({"k_a": 0.4, "k_b": 0.2})
    assert caplog.text == ""


def test_unlink_parameter_frees_it():
    parameter_set = _two_parameter_set()
    parameter_set.link_parameter("k_b", "k_a", factor=0.5)
    with pytest.raises(hb.ConfigurationError):
        parameter_set.allow_changing = ["k_b"]
    parameter_set.unlink_parameter("slz3:response_factor")  # by another name
    assert parameter_set.get_link("k_b") is None
    parameter_set.set_values({"k_a": 0.4, "k_b": 0.9})
    assert parameter_set.get("k_b") == pytest.approx(0.9)
    parameter_set.allow_changing = ["k_a", "k_b"]


def test_relinking_replaces_previous_link():
    parameter_set = _two_parameter_set()
    parameter_set.link_parameter("k_b", "k_a", factor=0.5)
    parameter_set.link_parameter("slz3:response_factor", "k_a", factor=0.25)
    parameter_set.set_values({"k_a": 0.8})
    assert parameter_set.get("k_b") == pytest.approx(0.2)


def _ratio_parameter_set(ratio_range=(1.0, 1.5)):
    parameter_set = _two_parameter_set(dep_range=(0.0, 2.0), drv_range=(0.5, 1.2))
    parameter_set.add_auxiliary_parameter("ratio", 1.2, *ratio_range)
    return parameter_set


def test_link_parameter_with_parameter_factor():
    parameter_set = _ratio_parameter_set()
    parameter_set.link_parameter("k_b", "k_a", factor="ratio")
    parameter_set.set_values({"k_a": 0.8, "ratio": 1.25})
    assert parameter_set.get("k_b") == pytest.approx(1.0)
    assert parameter_set.get_link("k_b") == ("k_a", "ratio")
    # The factor is calibrated in the dependent's place.
    parameter_set.allow_changing = ["k_a", "ratio"]
    with pytest.raises(hb.ConfigurationError):
        parameter_set.allow_changing = ["k_b"]


def test_auxiliary_parameter_is_not_a_model_parameter():
    parameter_set = _ratio_parameter_set()
    names = [param.name for param in parameter_set.get_model_parameters()]
    assert "ratio" not in names
    assert not parameter_set.is_for_forcing("ratio")
    assert parameter_set.get_parameter("ratio").is_auxiliary


def test_link_parameter_factor_range_is_checked():
    # k_a up to 1.2 times a ratio up to 2 reaches 2.4, above k_b's 2.
    parameter_set = _ratio_parameter_set(ratio_range=(1.0, 2.0))
    with pytest.raises(hb.ConfigurationError, match="not within"):
        parameter_set.link_parameter("k_b", "k_a", factor="ratio")


@pytest.mark.parametrize("ratio_range", [(0.0, 1.5), (-1.0, 1.0)])
def test_link_parameter_factor_needs_positive_range(ratio_range):
    parameter_set = _ratio_parameter_set(ratio_range=ratio_range)
    with pytest.raises(hb.ConfigurationError, match="strictly positive"):
        parameter_set.link_parameter("k_b", "k_a", factor="ratio")


def test_link_parameter_factor_cannot_be_linked_pair():
    parameter_set = _ratio_parameter_set()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.link_parameter("k_b", "k_a", factor="k_a")


def test_rejecting_link_allows_a_narrower_dependent_range():
    # k_a up to 1.2 times a ratio up to 1.5 reaches 1.8, above k_b's 1.5.
    parameter_set = _ratio_parameter_set()
    parameter_set.change_range("k_b", 0.0, 1.5)
    with pytest.raises(hb.ConfigurationError, match="not within"):
        parameter_set.link_parameter("k_b", "k_a", factor="ratio")
    parameter_set.link_parameter("k_b", "k_a", factor="ratio", out_of_range="reject")
    # Within range: accepted.
    parameter_set.set_values({"k_a": 1.0, "ratio": 1.4})
    assert parameter_set.range_satisfied()
    # Outside: kept for the calibration to reject the set ...
    parameter_set.set_values({"k_a": 1.2, "ratio": 1.4}, check_range=False)
    assert parameter_set.get("k_b") == pytest.approx(1.68)
    assert not parameter_set.range_satisfied()
    # ... and refused when the values are checked.
    with pytest.raises(hb.ConfigurationError):
        parameter_set.set_values({"k_a": 1.2, "ratio": 1.4})


def test_rejecting_link_needs_overlapping_ranges():
    parameter_set = _ratio_parameter_set()
    parameter_set.change_range("k_b", 0.0, 0.4)  # below k_a x ratio >= 0.5
    with pytest.raises(hb.ConfigurationError, match="not within"):
        parameter_set.link_parameter(
            "k_b", "k_a", factor="ratio", out_of_range="reject"
        )


def test_link_out_of_range_option_is_checked():
    parameter_set = _ratio_parameter_set()
    with pytest.raises(hb.ConfigurationError):
        parameter_set.link_parameter("k_b", "k_a", factor="ratio", out_of_range="x")


def test_linked_parameter_with_parameter_factor_warns(caplog):
    parameter_set = _ratio_parameter_set()
    parameter_set.link_parameter("k_b", "k_a", factor="ratio")
    with caplog.at_level("WARNING", logger="hydrobricks.parameters"):
        parameter_set.set_values({"k_a": 0.8, "ratio": 1.0, "k_b": 1.9})
    assert parameter_set.get("k_b") == pytest.approx(0.8)
    assert "'k_a' x 'ratio'" in caplog.text


# --------------------------------------------------------------------------- #
# Sampling scales
# --------------------------------------------------------------------------- #
def _all_param_specs():
    from hydrobricks import parameters as module

    specs = []
    for spec_list in module.PROCESS_PARAM_SPECS.values():
        specs.extend(spec_list)
    for spec_list in module.CHANNEL_ROUTING_PARAM_SPECS.values():
        specs.extend(spec_list)
    specs.extend(module.BRICK_PARAM_SPECS.values())
    return specs


def test_param_specs_follow_the_log_scale_rule():
    """Positive ranges spanning two orders of magnitude are on a log scale."""
    from hydrobricks.parameters import LOG_SCALE_RATIO, SCALES

    for spec in _all_param_specs():
        assert spec.scale in SCALES, spec.name
        low, high = spec.min, spec.max
        if isinstance(low, list) or low is None or high is None:
            assert spec.scale == "linear", spec.name
            continue
        if spec.scale == "log":
            assert low > 0, f"{spec.name}: a log scale needs a positive minimum"
        if low > 0 and high / low >= LOG_SCALE_RATIO:
            assert spec.scale == "log", f"{spec.name} [{low}, {high}] is not log"


def _log_scaled_parameter_set():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="slow_reservoir",
        name="response_factor",
        aliases=["k"],
        min_val=0.0001,
        max_val=1,
        scale="log",
    )
    return parameter_set


def test_define_parameter_on_a_log_scale_samples_in_log_space():
    pytest.importorskip("spotpy")
    parameter_set = _log_scaled_parameter_set()
    assert parameter_set.get_scale("k") == "log"
    parameter_set.allow_changing = ["k"]
    (param,) = parameter_set.get_for_spotpy()
    # spotpy rounds its bounds.
    assert param.minbound == pytest.approx(math.log(0.0001), abs=0.01)
    assert param.maxbound == pytest.approx(0.0, abs=0.01)


def test_define_parameter_log_scale_falls_back_to_linear_from_zero():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="canopy", name="capacity", min_val=0, max_val=10, scale="log"
    )
    assert parameter_set.get_scale("canopy:capacity") == "linear"


def test_change_range_down_to_zero_needs_a_linear_scale():
    parameter_set = _log_scaled_parameter_set()
    with pytest.raises(hb.ConfigurationError, match="log scale"):
        parameter_set.change_range("k", 0, 1)
    parameter_set.set_scale("k", "linear")
    parameter_set.change_range("k", 0, 1)
    assert parameter_set.get_scale("k") == "linear"
    assert parameter_set.get_transform("k") is None


def test_set_scale_checks_the_scale_and_the_range():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack", name="degree_day_factor", min_val=0, max_val=10
    )
    assert parameter_set.get_scale("snowpack:degree_day_factor") == "linear"
    with pytest.raises(hb.ConfigurationError, match="does not fit"):
        parameter_set.set_scale("snowpack:degree_day_factor", "log")
    with pytest.raises(hb.ConfigurationError, match="Unknown parameter scale"):
        parameter_set.set_scale("snowpack:degree_day_factor", "sqrt")
    parameter_set.set_scale("snowpack:degree_day_factor", "asinh")
    assert parameter_set.get_scale("snowpack:degree_day_factor") == "asinh"


def test_models_share_the_scale_of_a_kind_of_parameter():
    """The same kind of parameter is on the same scale in every model."""
    socont = hb.models.Socont(soil_storage_nb=2).generate_parameters()
    hbv = hb.models.HBV96().generate_parameters()
    for name in ("k_slow_1", "k_slow_2", "beta", "A"):
        assert socont.get_scale(name) == "log", name
    for name in ("k_uz", "k_lz", "fc"):
        assert hbv.get_scale(name) == "log", name
    assert socont.get_scale("a_snow") == "linear"
    # The Socont response factors keep the reference formulation, a log of the
    # rate in 1/h.
    socont.set_values({"k_slow_1": 0.24})
    assert socont.get_transformed("k_slow_1") == pytest.approx(math.log(0.01))


def test_get_parameter_by_alias_or_full_name():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack", name="melt_factor", aliases=["dd"], min_val=0, max_val=9
    )
    param = parameter_set.get_parameter("DD")  # case-insensitive
    assert param is parameter_set.get_parameter("snowpack:melt_factor")
    assert isinstance(param, hb.Parameter)
    assert param.full_name == "snowpack:melt_factor"
    assert (param.min, param.max) == (0, 9)
    with pytest.raises(hb.ConfigurationError):
        parameter_set.get_parameter("unknown")


def test_added_alias_is_found():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(component="snowpack", name="melt_factor")
    parameter_set.add_aliases("snowpack:melt_factor", "MF")
    assert parameter_set.has("mf")
    assert parameter_set.get_parameter("mf").aliases == ["MF"]


def test_single_alias_string_is_one_alias():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack", name="melt_factor", aliases="dd"
    )
    assert parameter_set.get_parameter("dd").aliases == ["dd"]
    assert not parameter_set.has("d")


def test_default_list_is_not_shared_with_the_value():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack",
        name="melt_factor",
        aliases=["dd"],
        min_val=[0, 0],
        max_val=[5, 5],
        default=[1, 2],
        mandatory=False,
    )
    parameter_set.set_random_values(["dd"])
    assert parameter_set.get_parameter("dd").default == [1, 2]


def test_set_random_values_returns_the_values():
    parameter_set = hb.ParameterSet()
    parameter_set.define_parameter(
        component="snowpack", name="melt_factor", aliases=["dd"], min_val=0, max_val=10
    )
    assigned = parameter_set.set_random_values(["dd"])
    assert assigned == {"dd": parameter_set.get("dd")}


def test_to_dataframe_is_a_snapshot(parameter_set: hb.ParameterSet):
    table = parameter_set.to_dataframe()
    assert list(table.columns) == list(hb.parameters.PARAMETER_FIELDS)
    assert len(table) == len(list(parameter_set))
    assert table.loc[0, "aliases"] == list(parameter_set)[0].aliases
    # Editing the table leaves the set untouched.
    table.loc[0, "min"] = -100
    table.loc[0, "aliases"].append("other")
    assert list(parameter_set)[0].min != -100
    assert not parameter_set.has("other")
    # The legacy attribute gives the same table.
    assert parameter_set.parameters.equals(parameter_set.to_dataframe())


def test_copy_and_pickle_keep_the_lookup(parameter_set: hb.ParameterSet):
    import copy
    import pickle

    parameter_set.set_values({"a_snow": 3})
    for clone in (
        copy.deepcopy(parameter_set),
        pickle.loads(pickle.dumps(parameter_set)),
    ):
        clone.set_values({"a_snow": 4})
        assert clone.get("a_snow") == 4
        assert parameter_set.get("a_snow") == 3
