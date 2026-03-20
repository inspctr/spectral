"""Tests for the @action_impl decorator."""

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver.decorators import action_impl, get_action_impl_meta, is_action_impl


class TestActionImpl:
    def test_decorator_marks_function(self) -> None:
        @action_impl("CreateCluster", Surface.CLI)
        async def create_cli(driver, name: str) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        assert is_action_impl(create_cli)
        meta = get_action_impl_meta(create_cli)
        assert meta is not None
        assert meta["action_name"] == "CreateCluster"
        assert meta["surface"] == Surface.CLI

    def test_non_decorated_not_marked(self) -> None:
        async def plain_function(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        assert not is_action_impl(plain_function)
        assert get_action_impl_meta(plain_function) is None

    def test_multiple_decorators_same_action(self) -> None:
        @action_impl("Create", Surface.CLI)
        async def create_cli(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        @action_impl("Create", Surface.API)
        async def create_api(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.API)

        meta_cli = get_action_impl_meta(create_cli)
        meta_api = get_action_impl_meta(create_api)
        assert meta_cli["surface"] == Surface.CLI
        assert meta_api["surface"] == Surface.API

    def test_decorated_function_still_callable(self) -> None:
        @action_impl("Test", Surface.CLI)
        def sync_fn() -> str:
            return "hello"

        assert sync_fn() == "hello"
