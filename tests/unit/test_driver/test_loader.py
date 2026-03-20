"""Tests for the stubs module loader."""

from pathlib import Path

import pytest

from spectral.core.types import Surface
from spectral.driver.base import DriverRegistry
from spectral.driver.loader import load_stubs_module, register_stubs


@pytest.fixture
def sample_stubs_file(tmp_path) -> Path:
    stubs = tmp_path / "test_stubs.py"
    stubs.write_text('''\
from spectral.driver.decorators import action_impl
from spectral.core.types import Surface
from spectral.core.results import ActionResult


@action_impl("CreateThing", Surface.CLI)
async def create_thing_cli(driver, name: str = "default"):
    return ActionResult(success=True, surface=Surface.CLI, response_data={"name": name})


@action_impl("DeleteThing", Surface.CLI)
async def delete_thing_cli(driver, name: str = "default"):
    return ActionResult(success=True, surface=Surface.CLI)


@action_impl("CreateThing", Surface.API)
async def create_thing_api(driver, name: str = "default"):
    return ActionResult(success=True, surface=Surface.API, response_data={"name": name})


# This is not decorated — should be ignored
async def helper_function():
    pass
''')
    return stubs


@pytest.fixture
def empty_stubs_file(tmp_path) -> Path:
    stubs = tmp_path / "empty_stubs.py"
    stubs.write_text("# no action_impl decorators here\nx = 42\n")
    return stubs


class TestLoadStubsModule:
    def test_load_valid_file(self, sample_stubs_file) -> None:
        module = load_stubs_module(sample_stubs_file)
        assert hasattr(module, "create_thing_cli")
        assert hasattr(module, "delete_thing_cli")
        assert hasattr(module, "create_thing_api")

    def test_load_nonexistent_raises(self, tmp_path) -> None:
        with pytest.raises(Exception):
            load_stubs_module(tmp_path / "does_not_exist.py")


class TestRegisterStubs:
    def test_registers_decorated_functions(self, sample_stubs_file) -> None:
        module = load_stubs_module(sample_stubs_file)
        registry = DriverRegistry()
        registered = register_stubs(module, registry)

        assert len(registered) == 3
        action_names = [a for a, _ in registered]
        assert "CreateThing" in action_names
        assert "DeleteThing" in action_names

    def test_ignores_non_decorated(self, sample_stubs_file) -> None:
        module = load_stubs_module(sample_stubs_file)
        registry = DriverRegistry()
        registered = register_stubs(module, registry)

        # helper_function should not be registered
        registered_names = [a for a, _ in registered]
        assert "helper_function" not in registered_names

    def test_empty_stubs(self, empty_stubs_file) -> None:
        module = load_stubs_module(empty_stubs_file)
        registry = DriverRegistry()
        registered = register_stubs(module, registry)
        assert registered == []

    def test_surfaces_for_after_register(self, sample_stubs_file) -> None:
        module = load_stubs_module(sample_stubs_file)
        registry = DriverRegistry()
        register_stubs(module, registry)

        surfaces = registry.surfaces_for("CreateThing")
        assert Surface.CLI in surfaces
        assert Surface.API in surfaces

        surfaces = registry.surfaces_for("DeleteThing")
        assert surfaces == [Surface.CLI]
