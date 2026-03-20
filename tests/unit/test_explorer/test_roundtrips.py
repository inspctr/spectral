"""Tests for roundtrip extraction."""

import os

from spectral.checker.parser import FizzParser
from spectral.checker.roundtrips import find_roundtrips

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "../../fixtures/sample_specs")


class TestRoundtripsCounter:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_finds_init_roundtrips(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        rts = find_roundtrips(spec, bound=4, init_only=True)
        assert len(rts) > 0
        # Reset alone returns to init
        assert any(r.action_names == ["Reset"] for r in rts)
        # Increment → Decrement returns to init
        assert any(r.action_names == ["Increment", "Decrement"] for r in rts)

    def test_all_init_roundtrips_return_to_init(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        rts = find_roundtrips(spec, bound=4, init_only=True)
        for rt in rts:
            assert rt.returns_to_init

    def test_finds_non_init_cycles(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        rts = find_roundtrips(spec, bound=4, init_only=False)
        non_init = [r for r in rts if not r.returns_to_init]
        assert len(non_init) > 0

    def test_sorted_shortest_first(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        rts = find_roundtrips(spec, bound=4, init_only=True)
        lengths = [len(r.steps) for r in rts]
        assert lengths == sorted(lengths)


class TestRoundtripsGitOps:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_finds_roundtrips(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "gitops_operator.fizz"))
        rts = find_roundtrips(spec, bound=4, init_only=False, max_roundtrips=10)
        assert len(rts) > 0

    def test_crud_cycle_exists(self) -> None:
        """CreateArgoCD → DeleteArgoCD should form a cycle."""
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "gitops_operator.fizz"))
        rts = find_roundtrips(spec, bound=4, init_only=False, max_roundtrips=50)
        crud = [r for r in rts if "CreateArgoCD" in r.action_names and "DeleteArgoCD" in r.action_names]
        assert len(crud) > 0

    def test_roundtrip_steps_have_choices(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "gitops_operator.fizz"))
        rts = find_roundtrips(spec, bound=4, init_only=False, max_roundtrips=10)
        # At least some roundtrips should have nondet choices
        has_choices = [r for r in rts if any(s.nondet_choices for s in r.steps)]
        assert len(has_choices) > 0


class TestRoundtripsSimple:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_max_roundtrips_respected(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        rts = find_roundtrips(spec, bound=6, max_roundtrips=3)
        assert len(rts) <= 3

    def test_empty_spec_no_roundtrips(self) -> None:
        spec = self.parser.parse("action Init:\n    x = 0\n")
        rts = find_roundtrips(spec, bound=3)
        assert rts == []
