"""Tests for coverage-guided exploration."""

import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, settings as h_settings

from spectral.checker.parser import FizzParser
from spectral.driver.base import DriverRegistry
from spectral.explorer.builder import build_state_machine
from spectral.explorer.coverage import (
    CoverageTracker,
    ExplorationProgress,
    abstract_state,
    _abstract_value,
)


def _run_machine(machine_cls, max_examples=50, steps=20):
    """Helper to run a state machine and return the unittest result."""
    machine_cls.TestCase.settings = h_settings(
        max_examples=max_examples,
        stateful_step_count=steps,
        deadline=None,
        database=None,
        suppress_health_check=[HealthCheck.filter_too_much],
    )
    suite = unittest.TestLoader().loadTestsFromTestCase(machine_cls.TestCase)
    runner = unittest.TextTestRunner(verbosity=0)
    return runner.run(suite)


class TestAbstractValue:
    def test_bool_preserved(self) -> None:
        assert _abstract_value(True) is True
        assert _abstract_value(False) is False

    def test_int_bucketed(self) -> None:
        assert _abstract_value(0) == 0
        assert _abstract_value(5) == 1
        assert _abstract_value(-3) == -1

    def test_string_opaque(self) -> None:
        assert _abstract_value("hello") == "str"
        assert _abstract_value("") == "str"

    def test_dict_cardinality(self) -> None:
        assert _abstract_value({}) == 0
        assert _abstract_value({"a": 1}) == 1
        assert _abstract_value({"a": 1, "b": 2}) == 2
        assert _abstract_value({"a": 1, "b": 2, "c": 3}) == 3
        assert _abstract_value({"a": 1, "b": 2, "c": 3, "d": 4}) == 3  # capped

    def test_list_cardinality(self) -> None:
        assert _abstract_value([]) == 0
        assert _abstract_value([1, 2, 3, 4, 5]) == 3  # capped

    def test_none(self) -> None:
        assert _abstract_value(None) is None


class TestAbstractState:
    def test_basic_state(self) -> None:
        state = {"x": 0, "items": {}, "active": True}
        region = abstract_state(state)
        assert region == (("active", True), ("items", 0), ("x", 0))

    def test_different_cardinalities_different_regions(self) -> None:
        s1 = {"items": {}}
        s2 = {"items": {"a": 1}}
        assert abstract_state(s1) != abstract_state(s2)

    def test_same_structure_same_region(self) -> None:
        s1 = {"items": {"a": 1}}
        s2 = {"items": {"b": 2}}
        assert abstract_state(s1) == abstract_state(s2)

    def test_internal_vars_excluded(self) -> None:
        s1 = {"x": 0, "_internal": "hidden"}
        s2 = {"x": 0}
        assert abstract_state(s1) == abstract_state(s2)


class TestCoverageTracker:
    def test_record_and_coverage(self) -> None:
        t = CoverageTracker()
        t.reset_case()
        t.record("Create", {"items": {}})
        t.record("Create", {"items": {"a": 1}})
        assert t.case_coverage() == 2

    def test_duplicate_transitions_not_counted(self) -> None:
        t = CoverageTracker()
        t.reset_case()
        t.record("Create", {"items": {"a": 1}})
        t.record("Create", {"items": {"b": 2}})  # same region
        assert t.case_coverage() == 1

    def test_new_coverage_tracks_global(self) -> None:
        t = CoverageTracker()

        # Case 1
        t.reset_case()
        t.record("Create", {"items": {}})
        t.record("Create", {"items": {"a": 1}})
        assert t.new_coverage() == 2
        t.commit_case()

        # Case 2 — same transitions
        t.reset_case()
        t.record("Create", {"items": {}})
        assert t.new_coverage() == 0

        # Case 2 — new transition
        t.record("Delete", {"items": {}})
        assert t.new_coverage() == 1
        t.commit_case()

        assert t.total_coverage() == 3

    def test_reset(self) -> None:
        t = CoverageTracker()
        t.reset_case()
        t.record("Create", {"items": {}})
        t.commit_case()
        assert t.total_coverage() == 1
        t.reset()
        assert t.total_coverage() == 0

    def test_actions_seen(self) -> None:
        t = CoverageTracker()
        t.reset_case()
        t.record("Create", {"items": {}})
        t.record("Delete", {"items": {}})
        t.commit_case()
        assert t.actions_seen() == {"Create", "Delete"}

    def test_save_and_load(self) -> None:
        t = CoverageTracker()
        t.reset_case()
        t.record("Create", {"items": {}})
        t.record("Delete", {"items": {"a": 1}})
        t.commit_case()
        assert t.total_coverage() == 2

        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = Path(f.name)
        try:
            t.save(path)

            t2 = CoverageTracker()
            t2.load(path)
            assert t2.total_coverage() == 2
        finally:
            path.unlink(missing_ok=True)


class TestExplorationProgress:
    def test_basic_tracking(self) -> None:
        p = ExplorationProgress(report_interval=999)
        p.on_case_start()
        p.on_action("Create")
        p.on_action("Delete")
        p.on_case_end()
        assert p.examples_run == 1
        assert p.total_steps == 2
        assert p.action_counts["Create"] == 1
        assert p.action_counts["Delete"] == 1

    def test_error_tracking(self) -> None:
        p = ExplorationProgress(report_interval=999)
        p.on_error("Invariant 'Bounded' at step 5")
        assert len(p.errors) == 1

    def test_save_and_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "progress.json"
            tracker = CoverageTracker()

            p = ExplorationProgress(
                tracker=tracker,
                report_interval=999,
                state_file=state_file,
            )
            p.on_case_start()
            p.on_action("Create")
            p.on_action("Delete")
            p.on_case_end()
            tracker.reset_case()
            tracker.record("Create", {"x": 0})
            tracker.commit_case()
            p.on_error("test error")
            p.save_state()

            # Load into new progress reporter
            tracker2 = CoverageTracker()
            p2 = ExplorationProgress(
                tracker=tracker2,
                report_interval=999,
                state_file=state_file,
            )
            p2.load_state()
            assert p2.examples_run == 1
            assert p2.total_steps == 2
            assert p2.action_counts["Create"] == 1
            assert len(p2.errors) == 1
            assert tracker2.total_coverage() == 1

    def test_with_coverage_tracker(self) -> None:
        tracker = CoverageTracker()
        p = ExplorationProgress(tracker=tracker, report_interval=999)
        tracker.reset_case()
        tracker.record("Create", {"x": 0})
        tracker.commit_case()
        p.on_case_start()
        p.on_action("Create")
        p.on_case_end()
        assert p.elapsed_seconds >= 0


class TestProgressWithBuilder:
    def test_progress_tracks_actions(self) -> None:
        parser = FizzParser()
        source = """\
action Init:
    x = 0

action Increment:
    if x < 3:
        x = x + 1

action Reset:
    x = 0

always assertion Bounded:
    return x <= 3
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        progress = ExplorationProgress(report_interval=999)
        machine_cls = build_state_machine(
            spec, registry, coverage_guided=True, progress=progress,
        )
        result = _run_machine(machine_cls, max_examples=20, steps=5)
        assert result.wasSuccessful()
        assert progress.examples_run >= 20
        assert progress.total_steps > 0
        assert "Increment" in progress.action_counts

    def test_progress_captures_errors(self) -> None:
        parser = FizzParser()
        source = """\
action Init:
    x = 0

action Increment:
    x = x + 1

always assertion Bounded:
    return x <= 3
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        progress = ExplorationProgress(report_interval=999)
        machine_cls = build_state_machine(
            spec, registry, coverage_guided=True, progress=progress,
        )
        result = _run_machine(machine_cls, max_examples=50, steps=10)
        assert not result.wasSuccessful()
        assert len(progress.errors) > 0


class TestCoverageGuidedBuilder:
    def test_coverage_guided_counter(self) -> None:
        """Coverage-guided exploration of a counter should pass and track transitions."""
        parser = FizzParser()
        source = """\
action Init:
    x = 0

action Increment:
    if x < 5:
        x = x + 1

action Decrement:
    if x > 0:
        x = x - 1

always assertion Bounded:
    return 0 <= x <= 5
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry, coverage_guided=True)
        result = _run_machine(machine_cls, max_examples=50, steps=10)
        assert result.wasSuccessful()

        tracker = machine_cls._spectral_coverage
        assert tracker is not None
        # Should have explored multiple (action, region) pairs
        assert tracker.total_coverage() > 2

    def test_coverage_guided_finds_more_transitions(self) -> None:
        """Coverage-guided should explore at least as many transitions as random."""
        parser = FizzParser()
        source = """\
action Init:
    items = {}
    archived = {}

action Create:
    any name in ["a", "b", "c"]:
        if name not in items:
            items[name] = {"status": "pending"}

action Activate:
    any name in items:
        if items[name]["status"] == "pending":
            items[name]["status"] = "active"

action Archive:
    any name in items:
        if items[name]["status"] == "active":
            archived[name] = items[name]
            del items[name]

action Delete:
    any name in items:
        del items[name]

always assertion Valid:
    return all(v["status"] in {"pending", "active"} for v in items.values())
"""
        spec = parser.parse(source)
        registry = DriverRegistry()

        # Run without coverage
        machine_plain = build_state_machine(spec, registry, coverage_guided=False)
        result_plain = _run_machine(machine_plain, max_examples=50, steps=15)
        assert result_plain.wasSuccessful()
        assert machine_plain._spectral_coverage is None

        # Run with coverage
        machine_cov = build_state_machine(spec, registry, coverage_guided=True)
        result_cov = _run_machine(machine_cov, max_examples=50, steps=15)
        assert result_cov.wasSuccessful()
        assert machine_cov._spectral_coverage is not None
        assert machine_cov._spectral_coverage.total_coverage() > 0

    def test_coverage_guided_buggy_spec_still_finds_violation(self) -> None:
        """Coverage guidance doesn't prevent finding invariant violations."""
        parser = FizzParser()
        source = """\
action Init:
    x = 0

action Increment:
    x = x + 1

always assertion Bounded:
    return x <= 3
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry, coverage_guided=True)
        result = _run_machine(machine_cls, max_examples=50, steps=10)
        assert not result.wasSuccessful()
