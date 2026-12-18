import gc
import weakref

import numpy as np
import pytest

import hydrobricks.models as models
from hydrobricks._hydrobricks import (
    ActionLandCoverChange,
    LogNull,
    ModelHydro,
    Parameter,
    ParameterModifier,
    ParameterModifierType,
    SettingsModel,
    TimeSeries,
    init,
    set_debug_log_level,
)

no_log = LogNull()


def test_initialization():
    assert init()


def test_parameter_creation():
    param = Parameter("my param", 0)
    assert param.name == "my param"
    assert param.value == 0


def test_parameter_rename_with_property():
    param = Parameter("my param", 0)
    param.name = "new name"
    assert param.name == "new name"


def test_parameter_rename_with_function():
    param = Parameter("my param", 0)
    param.set_name("new name")
    assert param.get_name() == "new name"


def test_parameter_change_value_with_property():
    param = Parameter("my param", 0)
    param.value = 2
    assert param.value == 2


def test_parameter_change_value_with_function():
    param = Parameter("my param", 0)
    param.set_value(2)
    assert param.get_value() == 2


def test_parameter_variable_yearly_value_assignment():
    param = Parameter("param yearly variable", 0)
    param_modifier = ParameterModifier(ParameterModifierType.Yearly)
    assert param_modifier.set_yearly_values(
        year_start=2020, year_end=2025, values=[1.0, 1.1, 1.2, 1.3, 1.4, 1.5]
    )
    param.set_modifier(param_modifier)
    assert param.has_modifier()


def test_parameter_variable_yearly_value_assignment_fails_if_wrong_size():
    param_modifier = ParameterModifier(ParameterModifierType.Yearly)
    assert not param_modifier.set_yearly_values(
        year_start=2020, year_end=2025, values=[1.0, 1.1, 1.2, 1.3, 1.4]
    )


def test_build_socont_model_structure():
    try:
        models.Socont(
            land_cover_types=["ground", "glacier", "glacier"],
            land_cover_names=["ground", "glacier_ice", "glacier_debris"],
            soil_storage_nb=2,
            surface_runoff="linear_storage",
        )
    except Exception as exc:
        AssertionError(f"Raised an exception {exc}")


def test_model_keeps_its_actions_alive():
    model = ModelHydro()
    action = ActionLandCoverChange()
    ref = weakref.ref(action)
    assert model.add_action(action)

    del action
    gc.collect()
    assert ref() is not None
    assert model.get_action_count() == 1
    assert model.get_sporadic_action_item_count() == 0

    del model
    gc.collect()
    assert ref() is None


def test_add_action_rejects_none():
    with pytest.raises(TypeError):
        ModelHydro().add_action(None)


def _create_time_series():
    return TimeSeries.create(
        "precipitation",
        np.arange(40000.0, 40010.0),
        np.array([1, 2]),
        np.ones((10, 2)),
    )


def test_add_time_series_transfers_ownership():
    model = ModelHydro()
    time_series = _create_time_series()
    # The model has no modelling period here, so whether it accepts the series does not
    # matter: the call must reach the model, which takes the ownership either way.
    assert isinstance(model.add_time_series(time_series), bool)
    with pytest.raises(ValueError):
        model.add_time_series(time_series)


def test_add_time_series_rejects_none():
    with pytest.raises(TypeError):
        ModelHydro().add_time_series(None)


@pytest.fixture
def debug_log_level():
    # The guard restores the level of the other tests afterwards.
    with LogNull():
        set_debug_log_level()
        yield


def _logs_debug(capfd):
    capfd.readouterr()
    SettingsModel().log_all()  # Logs a debug message.
    return "[Debug]" in capfd.readouterr().err


def test_log_null_context_restores_previous_level(debug_log_level, capfd):
    assert _logs_debug(capfd)
    with LogNull():
        assert not _logs_debug(capfd)
        with LogNull():
            assert not _logs_debug(capfd)
        assert not _logs_debug(capfd)
    assert _logs_debug(capfd)


def test_log_null_context_restores_level_on_exception(debug_log_level, capfd):
    with pytest.raises(RuntimeError, match="from the block"):
        with LogNull():
            raise RuntimeError("from the block")
    assert _logs_debug(capfd)


def test_log_null_restores_previous_level_when_deleted(debug_log_level, capfd):
    guard = LogNull()
    assert not _logs_debug(capfd)
    del guard
    gc.collect()
    assert _logs_debug(capfd)
