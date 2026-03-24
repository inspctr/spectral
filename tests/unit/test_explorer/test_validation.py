"""Tests for stub validation and roundtrip filtering."""

from spectral.checker.parser import FizzParser
from spectral.checker.roundtrips import find_roundtrips
from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver.base import DriverRegistry
from spectral.explorer.validation import (
    classify_roundtrip,
    filter_roundtrips,
    validate_stubs_against_spec,
)


def _parse(source: str):
    return FizzParser().parse(source)


COUNTER_SPEC = """\
action Init:
    x = 0

action Increment:
    any amount in [1, 2, 3]:
        if x + amount <= 10:
            x = x + amount

action Decrement:
    any amount in [1, 2]:
        if x - amount >= 0:
            x = x - amount

action Reset:
    x = 0

always assertion Bounded:
    return 0 <= x <= 10
"""


class TestValidateStubsAgainstSpec:
    def test_matching_params_pass(self):
        spec = _parse(COUNTER_SPEC)
        registry = DriverRegistry()

        async def increment_stub(driver, amount: int) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        async def decrement_stub(driver, amount: int) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Increment", Surface.CLI, increment_stub)
        registry.register("Decrement", Surface.CLI, decrement_stub)

        report = validate_stubs_against_spec(spec, registry)
        assert report.ok
        assert report.mismatches == []

    def test_missing_param_in_stub(self):
        spec = _parse(COUNTER_SPEC)
        registry = DriverRegistry()

        async def increment_stub(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Increment", Surface.CLI, increment_stub)

        report = validate_stubs_against_spec(spec, registry)
        assert not report.ok
        assert len(report.mismatches) == 1
        assert "missing from stub" in report.mismatches[0].error
        assert "amount" in report.mismatches[0].error

    def test_extra_param_in_stub(self):
        spec = _parse(COUNTER_SPEC)
        registry = DriverRegistry()

        async def increment_stub(driver, amount: int, extra: str) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Increment", Surface.CLI, increment_stub)

        report = validate_stubs_against_spec(spec, registry)
        assert not report.ok
        assert "extra in stub" in report.mismatches[0].error

    def test_wrong_param_name(self):
        spec = _parse(COUNTER_SPEC)
        registry = DriverRegistry()

        async def increment_stub(driver, count: int) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Increment", Surface.CLI, increment_stub)

        report = validate_stubs_against_spec(spec, registry)
        assert not report.ok
        assert "missing from stub" in report.mismatches[0].error
        assert "extra in stub" in report.mismatches[0].error

    def test_no_nondets_no_params_ok(self):
        spec = _parse(COUNTER_SPEC)
        registry = DriverRegistry()

        async def reset_stub(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Reset", Surface.CLI, reset_stub)

        report = validate_stubs_against_spec(spec, registry)
        assert report.ok

    def test_no_nondets_but_params_fails(self):
        spec = _parse(COUNTER_SPEC)
        registry = DriverRegistry()

        async def reset_stub(driver, value: int) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Reset", Surface.CLI, reset_stub)

        report = validate_stubs_against_spec(spec, registry)
        assert not report.ok
        assert "no `any` bindings" in report.mismatches[0].error

    def test_unknown_action_warns(self):
        spec = _parse(COUNTER_SPEC)
        registry = DriverRegistry()

        async def unknown_stub(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("DoSomething", Surface.CLI, unknown_stub)

        report = validate_stubs_against_spec(spec, registry)
        assert report.ok  # warnings don't fail
        assert any("DoSomething" in w for w in report.warnings)
        # Also warns about unstubbed actions with nondets (Increment, Decrement)
        assert any("no stub" in w for w in report.warnings)

    def test_multiple_nondets(self):
        source = """\
action Init:
    items = {}

action Create:
    any name in ["a", "b"]:
        any color in ["red", "blue"]:
            items[name] = color

always assertion Ok:
    return True
"""
        spec = _parse(source)
        registry = DriverRegistry()

        async def create_stub(driver, name: str, color: str) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Create", Surface.CLI, create_stub)

        report = validate_stubs_against_spec(spec, registry)
        assert report.ok


class TestClassifyRoundtrip:
    def _make_registry_with_actions(self, *action_names):
        registry = DriverRegistry()
        for name in action_names:
            async def stub(driver):
                return ActionResult(success=True, surface=Surface.CLI)
            registry.register(name, Surface.CLI, stub)
        return registry

    def test_full_roundtrip(self):
        spec = _parse(COUNTER_SPEC)
        rts = find_roundtrips(spec, bound=4, max_roundtrips=50)

        registry = self._make_registry_with_actions(
            "Increment", "Decrement", "Reset",
        )

        # Find a roundtrip where all actions have stubs
        full_rts = [rt for rt in rts if classify_roundtrip(rt, registry) == "full"]
        assert len(full_rts) > 0

    def test_partial_roundtrip(self):
        spec = _parse(COUNTER_SPEC)
        rts = find_roundtrips(spec, bound=4, max_roundtrips=50)

        # Only register Increment — roundtrips with Increment + others are partial
        registry = self._make_registry_with_actions("Increment")

        partial_rts = [rt for rt in rts if classify_roundtrip(rt, registry) == "partial"]
        assert len(partial_rts) > 0

    def test_model_only_roundtrip(self):
        spec = _parse(COUNTER_SPEC)
        rts = find_roundtrips(spec, bound=4, max_roundtrips=50)

        # Empty registry — all roundtrips are model-only
        registry = DriverRegistry()

        for rt in rts:
            assert classify_roundtrip(rt, registry) == "model_only"


class TestFilterRoundtrips:
    def test_filter_all(self):
        spec = _parse(COUNTER_SPEC)
        rts = find_roundtrips(spec, bound=4, max_roundtrips=50)
        registry = DriverRegistry()

        filtered = filter_roundtrips(rts, registry, mode="all")
        assert len(filtered) == len(rts)

    def test_filter_executable(self):
        spec = _parse(COUNTER_SPEC)
        rts = find_roundtrips(spec, bound=4, max_roundtrips=50)

        registry = DriverRegistry()
        async def stub(driver, amount: int):
            return ActionResult(success=True, surface=Surface.CLI)
        registry.register("Increment", Surface.CLI, stub)

        filtered = filter_roundtrips(rts, registry, mode="executable")
        # Should only include roundtrips with at least one Increment
        assert len(filtered) > 0
        assert len(filtered) < len(rts)
        for rt in filtered:
            assert any(
                registry.surfaces_for(s.action) for s in rt.steps
            )

    def test_filter_full(self):
        spec = _parse(COUNTER_SPEC)
        rts = find_roundtrips(spec, bound=4, max_roundtrips=50)

        registry = DriverRegistry()
        async def inc_stub(driver, amount: int):
            return ActionResult(success=True, surface=Surface.CLI)
        async def dec_stub(driver, amount: int):
            return ActionResult(success=True, surface=Surface.CLI)
        async def reset_stub(driver):
            return ActionResult(success=True, surface=Surface.CLI)
        registry.register("Increment", Surface.CLI, inc_stub)
        registry.register("Decrement", Surface.CLI, dec_stub)
        registry.register("Reset", Surface.CLI, reset_stub)

        filtered = filter_roundtrips(rts, registry, mode="full")
        assert len(filtered) > 0
        for rt in filtered:
            assert all(
                registry.surfaces_for(s.action) for s in rt.steps
            )

    def test_filter_full_empty_when_no_stubs(self):
        spec = _parse(COUNTER_SPEC)
        rts = find_roundtrips(spec, bound=4, max_roundtrips=50)

        registry = DriverRegistry()
        filtered = filter_roundtrips(rts, registry, mode="full")
        assert len(filtered) == 0
