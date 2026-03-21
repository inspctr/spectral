"""Tests for the FizzBee-dialect parser."""

import os

import pytest

from spectral.checker.parser import FizzParser, FizzParseError

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "../../fixtures/sample_specs")


class TestFizzParserSimple:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_parser_exists(self) -> None:
        assert self.parser is not None

    def test_parse_minimal_spec(self) -> None:
        source = "action Init:\n    x = 0\n"
        spec = self.parser.parse(source)
        assert spec.source == source
        assert spec.init.body == "x = 0"
        assert len(spec.actions) == 1
        assert spec.actions[0].name == "Init"

    def test_parse_simple_spec(self) -> None:
        source = """\
action Init:
    x = 0

action Increment:
    if x < 10:
        x = x + 1

always assertion Bounded:
    return x <= 10
"""
        spec = self.parser.parse(source)
        # Init + Increment
        assert len(spec.actions) == 2
        assert spec.actions[0].name == "Init"
        assert spec.actions[1].name == "Increment"
        assert len(spec.invariants) == 1
        assert spec.invariants[0].name == "Bounded"

    def test_parse_atomic_action(self) -> None:
        source = """\
action Init:
    x = 0

atomic action Reset:
    x = 0
"""
        spec = self.parser.parse(source)
        reset = next(a for a in spec.actions if a.name == "Reset")
        assert reset.atomic is True

    def test_non_atomic_action(self) -> None:
        source = """\
action Init:
    x = 0

action Step:
    x = x + 1
"""
        spec = self.parser.parse(source)
        step = next(a for a in spec.actions if a.name == "Step")
        assert step.atomic is False

    def test_parse_any_binding(self) -> None:
        source = """\
action Init:
    x = 0

action Choose:
    any val in [1, 2, 3]:
        x = val
"""
        spec = self.parser.parse(source)
        choose = next(a for a in spec.actions if a.name == "Choose")
        assert len(choose.nondets) == 1
        assert choose.nondets[0].variable == "val"
        assert choose.nondets[0].domain_expr == "[1, 2, 3]"
        assert choose.body == "x = val"

    def test_parse_nested_any(self) -> None:
        source = """\
action Init:
    x = 0
    y = 0

action ChooseTwo:
    any a in [1, 2]:
        any b in [10, 20]:
            x = a
            y = b
"""
        spec = self.parser.parse(source)
        choose = next(a for a in spec.actions if a.name == "ChooseTwo")
        assert len(choose.nondets) == 2
        assert choose.nondets[0].variable == "a"
        assert choose.nondets[1].variable == "b"
        assert "x = a" in choose.body
        assert "y = b" in choose.body

    def test_parse_guard_extraction(self) -> None:
        source = """\
action Init:
    x = 0

action Increment:
    if x < 10:
        x = x + 1
"""
        spec = self.parser.parse(source)
        inc = next(a for a in spec.actions if a.name == "Increment")
        assert inc.guard == "x < 10"
        assert inc.body == "x = x + 1"

    def test_parse_any_with_guard(self) -> None:
        source = """\
action Init:
    items = {}

action Update:
    any key in items:
        if items[key] > 0:
            items[key] = items[key] - 1
"""
        spec = self.parser.parse(source)
        update = next(a for a in spec.actions if a.name == "Update")
        assert len(update.nondets) == 1
        assert update.nondets[0].variable == "key"
        assert update.guard == "items[key] > 0"
        assert update.body == "items[key] = items[key] - 1"

    def test_no_guard_for_multi_statement(self) -> None:
        """An if that doesn't wrap everything shouldn't be extracted as a guard."""
        source = """\
action Init:
    x = 0

action Complex:
    x = x + 1
    if x > 5:
        x = 0
"""
        spec = self.parser.parse(source)
        action = next(a for a in spec.actions if a.name == "Complex")
        assert action.guard is None
        assert "x = x + 1" in action.body

    def test_fair_action(self) -> None:
        source = """\
action Init:
    x = 0

fair action Tick:
    x = x + 1
"""
        spec = self.parser.parse(source)
        tick = next(a for a in spec.actions if a.name == "Tick")
        assert tick.fair is True
        assert tick.atomic is False


class TestFizzParserStateVars:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_preamble_state_vars(self) -> None:
        source = """\
x = 0
y = "hello"

action Init:
    x = 0
    y = "hello"
"""
        spec = self.parser.parse(source)
        assert spec.state_vars == {"x": "0", "y": '"hello"'}

    def test_dict_state_var(self) -> None:
        source = """\
items = {}

action Init:
    items = {}
"""
        spec = self.parser.parse(source)
        assert spec.state_vars == {"items": "{}"}

    def test_list_state_var(self) -> None:
        source = """\
events = []

action Init:
    events = []
"""
        spec = self.parser.parse(source)
        assert spec.state_vars == {"events": "[]"}

    def test_no_preamble(self) -> None:
        source = """\
action Init:
    x = 0
"""
        spec = self.parser.parse(source)
        assert spec.state_vars == {}


class TestFizzParserInvariants:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_simple_invariant(self) -> None:
        source = """\
action Init:
    x = 0

always assertion Positive:
    return x >= 0
"""
        spec = self.parser.parse(source)
        assert len(spec.invariants) == 1
        assert spec.invariants[0].name == "Positive"
        assert spec.invariants[0].body == "return x >= 0"

    def test_multiline_invariant_body(self) -> None:
        source = """\
action Init:
    items = {}

always assertion AllValid:
    valid = {"A", "B", "C"}
    return all(v in valid for v in items.values())
"""
        spec = self.parser.parse(source)
        inv = spec.invariants[0]
        assert "valid = " in inv.body
        assert "return all(" in inv.body

    def test_invariant_with_docstring(self) -> None:
        source = '''\
action Init:
    x = 0

always assertion Bounded:
    """X must stay bounded."""
    return x <= 10
'''
        spec = self.parser.parse(source)
        inv = spec.invariants[0]
        assert "return x <= 10" in inv.body


class TestFizzParserFixtures:
    """Test parsing the sample .fizz fixture files."""

    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_parse_counter(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))

        assert spec.state_vars == {"x": "0"}
        assert spec.init.body == "x = 0"

        action_names = [a.name for a in spec.actions]
        assert "Init" in action_names
        assert "Increment" in action_names
        assert "Decrement" in action_names
        assert "Reset" in action_names

        inc = next(a for a in spec.actions if a.name == "Increment")
        assert inc.guard == "x < 10"
        assert inc.body == "x = x + 1"
        assert inc.atomic is False

        dec = next(a for a in spec.actions if a.name == "Decrement")
        assert dec.guard == "x > 0"
        assert dec.body == "x = x - 1"

        reset = next(a for a in spec.actions if a.name == "Reset")
        assert reset.atomic is True

        assert len(spec.invariants) == 2
        inv_names = [i.name for i in spec.invariants]
        assert "Bounded" in inv_names
        assert "NonNegative" in inv_names

    def test_parse_k8s_operator(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "k8s_operator.fizz"))

        assert spec.state_vars == {"clusters": "{}", "events": "[]"}

        action_names = [a.name for a in spec.actions]
        assert "Init" in action_names
        assert "CreateCluster" in action_names
        assert "ScaleCluster" in action_names
        assert "ReconcileLoop" in action_names
        assert "DeleteCluster" in action_names

        # CreateCluster has 3 nested `any` bindings
        create = next(a for a in spec.actions if a.name == "CreateCluster")
        assert len(create.nondets) == 3
        assert create.nondets[0].variable == "name"
        assert create.nondets[1].variable == "replicas"
        assert create.nondets[2].variable == "version"
        assert create.guard == "name not in clusters"
        assert "clusters[name]" in create.body

        # ScaleCluster is atomic with 2 `any` bindings
        scale = next(a for a in spec.actions if a.name == "ScaleCluster")
        assert scale.atomic is True
        assert len(scale.nondets) == 2
        assert scale.nondets[0].variable == "name"
        assert scale.nondets[1].variable == "new_replicas"
        assert scale.guard is not None
        assert "Ready" in scale.guard

        # ReconcileLoop has 1 `any` and a guard
        reconcile = next(a for a in spec.actions if a.name == "ReconcileLoop")
        assert len(reconcile.nondets) == 1
        assert reconcile.guard is not None
        assert "Provisioning" in reconcile.guard or "Scaling" in reconcile.guard

        # DeleteCluster has `any` but no guard
        delete = next(a for a in spec.actions if a.name == "DeleteCluster")
        assert len(delete.nondets) == 1
        assert delete.guard is None
        assert "del clusters[name]" in delete.body

        # Invariants
        assert len(spec.invariants) == 2
        inv_names = [i.name for i in spec.invariants]
        assert "NoOrphanedResources" in inv_names
        assert "ValidStatuses" in inv_names


class TestFizzParserRoles:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_parse_role(self) -> None:
        source = """\
action Init:
    x = 0

role Admin:
    action Reset:
        x = 0
"""
        spec = self.parser.parse(source)
        assert len(spec.roles) == 1
        assert spec.roles[0].name == "Admin"


class TestFizzParserEdgeCases:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_empty_source(self) -> None:
        spec = self.parser.parse("")
        assert spec.init.body == ""
        assert spec.actions == []
        assert spec.invariants == []

    def test_comments_only(self) -> None:
        source = "# just a comment\n# another comment\n"
        spec = self.parser.parse(source)
        assert spec.actions == []

    def test_action_without_body_lines(self) -> None:
        """Action header followed immediately by another action."""
        source = """\
action Init:
    x = 0

action Empty:

action Next:
    x = 1
"""
        spec = self.parser.parse(source)
        action_names = [a.name for a in spec.actions]
        assert "Init" in action_names
        assert "Next" in action_names

    def test_preserves_source(self) -> None:
        source = "action Init:\n    x = 0\n"
        spec = self.parser.parse(source)
        assert spec.source == source


class TestFizzParserObservables:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_observable_block(self) -> None:
        source = """\
x = 0
y = 0

observable:
    x
    y

action Init:
    x = 0
    y = 0
"""
        spec = self.parser.parse(source)
        assert spec.observables == {"x", "y"}

    def test_observable_comma_separated(self) -> None:
        source = """\
x = 0
y = 0

observable:
    x, y

action Init:
    x = 0
    y = 0
"""
        spec = self.parser.parse(source)
        assert spec.observables == {"x", "y"}

    def test_observable_with_comments(self) -> None:
        source = """\
x = 0

observable:
    # configuration vars
    x

action Init:
    x = 0
"""
        spec = self.parser.parse(source)
        assert spec.observables == {"x"}

    def test_no_observable_block(self) -> None:
        source = """\
action Init:
    x = 0
"""
        spec = self.parser.parse(source)
        assert spec.observables == set()

    def test_observe_clause_in_action(self) -> None:
        source = """\
x = 0

observable:
    x

action Init:
    x = 0

action SetX:
    any val in [1, 2, 3]:
        x = val
        observe x within 30s
"""
        spec = self.parser.parse(source)
        set_x = next(a for a in spec.actions if a.name == "SetX")
        assert len(set_x.observe) == 1
        assert set_x.observe[0].variables == ["x"]
        assert set_x.observe[0].timeout_seconds == 30.0
        # observe line should not be in the body
        assert "observe" not in set_x.body

    def test_observe_multiple_vars(self) -> None:
        source = """\
x = 0
y = 0

observable:
    x
    y

action Init:
    x = 0
    y = 0

action SetBoth:
    x = 1
    y = 2
    observe x, y within 60s
"""
        spec = self.parser.parse(source)
        action = next(a for a in spec.actions if a.name == "SetBoth")
        assert len(action.observe) == 1
        assert action.observe[0].variables == ["x", "y"]
        assert action.observe[0].timeout_seconds == 60.0

    def test_observe_minutes_unit(self) -> None:
        source = """\
x = 0

observable:
    x

action Init:
    x = 0

action SlowAction:
    x = 1
    observe x within 2m
"""
        spec = self.parser.parse(source)
        action = next(a for a in spec.actions if a.name == "SlowAction")
        assert action.observe[0].timeout_seconds == 120.0

    def test_multiple_observe_clauses(self) -> None:
        source = """\
x = 0
y = 0

observable:
    x
    y

action Init:
    x = 0
    y = 0

action MixedTiming:
    x = 1
    y = 2
    observe x within 10s
    observe y within 60s
"""
        spec = self.parser.parse(source)
        action = next(a for a in spec.actions if a.name == "MixedTiming")
        assert len(action.observe) == 2
        assert action.observe[0].variables == ["x"]
        assert action.observe[0].timeout_seconds == 10.0
        assert action.observe[1].variables == ["y"]
        assert action.observe[1].timeout_seconds == 60.0

    def test_action_without_observe_has_empty_list(self) -> None:
        source = """\
x = 0

observable:
    x

action Init:
    x = 0

action NoObserve:
    x = x + 1
"""
        spec = self.parser.parse(source)
        action = next(a for a in spec.actions if a.name == "NoObserve")
        assert action.observe == []
