"""Tests for strategy translation."""

from hypothesis import given, settings

from spectral.core.types import NondetChoice
from spectral.explorer.strategies import (
    nondet_to_strategy,
    nondets_to_strategies,
    _reset_unique_counters,
    _next_unique,
    is_static_domain,
)


class TestNondetToStrategy:
    def test_list_domain(self) -> None:
        nd = NondetChoice(variable="name", domain_expr='["a", "b", "c"]')
        st = nondet_to_strategy(nd)
        # Draw from the strategy to verify it works
        values = set()

        @given(val=st)
        @settings(max_examples=50)
        def check(val: str) -> None:
            values.add(val)

        check()
        assert values == {"a", "b", "c"}

    def test_int_list_domain(self) -> None:
        nd = NondetChoice(variable="replicas", domain_expr="[1, 3, 5]")
        st = nondet_to_strategy(nd)
        values = set()

        @given(val=st)
        @settings(max_examples=50)
        def check(val: int) -> None:
            values.add(val)

        check()
        assert values == {1, 3, 5}

    def test_range_domain(self) -> None:
        nd = NondetChoice(variable="count", domain_expr="range(1, 5)")
        st = nondet_to_strategy(nd)
        values = set()

        @given(val=st)
        @settings(max_examples=100)
        def check(val: int) -> None:
            values.add(val)
            assert 1 <= val <= 4

        check()
        assert values == {1, 2, 3, 4}

    def test_bool_domain(self) -> None:
        nd = NondetChoice(variable="enabled", domain_expr="[True, False]")
        st = nondet_to_strategy(nd)
        values = set()

        @given(val=st)
        @settings(max_examples=20)
        def check(val: bool) -> None:
            values.add(val)

        check()
        assert values == {True, False}

    def test_nondets_to_strategies_multiple(self) -> None:
        nondets = [
            NondetChoice(variable="name", domain_expr='["a", "b"]'),
            NondetChoice(variable="count", domain_expr="[1, 2, 3]"),
        ]
        static, dynamic = nondets_to_strategies(nondets)
        assert "name" in static
        assert "count" in static
        assert dynamic == []

    def test_dynamic_domain_deferred(self) -> None:
        nondets = [
            NondetChoice(variable="name", domain_expr='["a", "b"]'),
            NondetChoice(variable="item", domain_expr="items"),
        ]
        static, dynamic = nondets_to_strategies(nondets)
        assert "name" in static
        assert len(dynamic) == 1
        assert dynamic[0].variable == "item"


class TestUniqueStrategy:
    def test_unique_is_static(self) -> None:
        nd = NondetChoice(variable="app_name", domain_expr='unique("app")')
        assert is_static_domain(nd)

    def test_unique_counter_produces_distinct_names(self) -> None:
        _reset_unique_counters()
        names = [_next_unique("app") for _ in range(5)]
        assert names == ["app-0", "app-1", "app-2", "app-3", "app-4"]
        assert len(set(names)) == 5

    def test_unique_counter_no_prefix(self) -> None:
        _reset_unique_counters()
        names = [_next_unique("") for _ in range(3)]
        assert names == ["u0", "u1", "u2"]

    def test_unique_counter_reset(self) -> None:
        _reset_unique_counters()
        assert _next_unique("x") == "x-0"
        assert _next_unique("x") == "x-1"
        _reset_unique_counters()
        assert _next_unique("x") == "x-0"

    def test_unique_strategy_generates_prefixed_names(self) -> None:
        _reset_unique_counters()
        nd = NondetChoice(variable="app_name", domain_expr='unique("app")')
        st = nondet_to_strategy(nd)
        values = set()

        @given(val=st)
        @settings(max_examples=10)
        def check(val: str) -> None:
            assert val.startswith("app-")
            values.add(val)

        check()
        assert len(values) > 0

    def test_unique_in_nondets_to_strategies(self) -> None:
        nondets = [
            NondetChoice(variable="app_name", domain_expr='unique("app")'),
            NondetChoice(variable="item", domain_expr="items"),
        ]
        static, dynamic = nondets_to_strategies(nondets)
        assert "app_name" in static
        assert len(dynamic) == 1
        assert dynamic[0].variable == "item"
