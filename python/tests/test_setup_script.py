"""Test the CMake arguments of setup.py, without setuptools nor a build."""

import os
import runpy
import subprocess
import sys
import types
from pathlib import Path

import pytest

SETUP_SCRIPT = Path(__file__).resolve().parents[2] / "setup.py"


class _Extension:
    def __init__(self, name, sources):
        self.name = name


class _BuildExt:
    debug = False
    parallel = None
    plat_name = "win-amd64"
    compiler = types.SimpleNamespace(compiler_type="unix")

    def get_ext_fullpath(self, name):
        return os.path.join("out", "hydrobricks", "_hydrobricks.so")


@pytest.fixture
def cmake_configure_args(monkeypatch, tmp_path):
    """The arguments of the CMake configuration command run by setup.py."""
    if not SETUP_SCRIPT.exists():
        pytest.skip("setup.py is not available.")

    setup_args = {}
    setuptools = types.ModuleType("setuptools")
    setuptools.Extension = _Extension
    setuptools.setup = setup_args.update
    command = types.ModuleType("setuptools.command")
    build_ext = types.ModuleType("setuptools.command.build_ext")
    build_ext.build_ext = _BuildExt
    monkeypatch.setitem(sys.modules, "setuptools", setuptools)
    monkeypatch.setitem(sys.modules, "setuptools.command", command)
    monkeypatch.setitem(sys.modules, "setuptools.command.build_ext", build_ext)

    # setup.py changes the environment: set these here to have them restored.
    for name in ("VCPKG_LIBRARY_LINKAGE", "VCPKG_KEEP_ENV_VARS"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("CMAKE_TOOLCHAIN_FILE", "")
    monkeypatch.setenv("VCPKG_ROOT", str(tmp_path))
    for name in ("CMAKE_ARGS", "PYBIND11_PYTHON_ROOT", "PYBIND11_PYTHON_VERSION"):
        monkeypatch.delenv(name, raising=False)

    commands = []
    monkeypatch.setattr(
        subprocess, "check_call", lambda args, **kwargs: commands.append(args)
    )
    monkeypatch.setattr(os, "makedirs", lambda *args, **kwargs: None)

    runpy.run_path(str(SETUP_SCRIPT))
    builder = setup_args["cmdclass"]["build_ext"]()
    builder.build_extension(setup_args["ext_modules"][0])

    configure = [c for c in commands if c[0] == "cmake" and "--build" not in c]
    assert len(configure) == 1
    return configure[0]


def test_build_uses_the_running_python(cmake_configure_args):
    # FindPython reads Python_EXECUTABLE; PYTHON_EXECUTABLE is silently ignored.
    executables = [
        arg.split("=", 1)[1]
        for arg in cmake_configure_args
        if arg.startswith(("-DPython_EXECUTABLE=", "-DPython_EXECUTABLE:"))
    ]
    assert len(executables) == 1
    assert Path(executables[0]) == Path(sys.executable)
