"""Tests for model state tracking."""

from spectral.checker.parser import FizzParser
from spectral.explorer.model import ModelState


class TestModelState:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_initialize(self) -> None:
        source = """\
action Init:
    x = 0
    y = 1
"""
        spec = self.parser.parse(source)
        model = ModelState(spec)
        model.initialize()
        assert model.state == {"x": 0, "y": 1}

    def test_apply_action(self) -> None:
        source = """\
action Init:
    x = 0

action Increment:
    if x < 10:
        x = x + 1
"""
        spec = self.parser.parse(source)
        model = ModelState(spec)
        model.initialize()
        model.apply_action("Increment", {})
        assert model.state["x"] == 1

    def test_apply_action_with_choices(self) -> None:
        source = """\
action Init:
    items = {}

action Create:
    any name in ["a", "b"]:
        if name not in items:
            items[name] = True
"""
        spec = self.parser.parse(source)
        model = ModelState(spec)
        model.initialize()
        model.apply_action("Create", {"name": "a"})
        assert model.state["items"] == {"a": True}

    def test_is_action_enabled_with_guard(self) -> None:
        source = """\
action Init:
    x = 0

action Increment:
    if x < 3:
        x = x + 1
"""
        spec = self.parser.parse(source)
        model = ModelState(spec)
        model.initialize()
        assert model.is_action_enabled("Increment", {})
        model.apply_action("Increment", {})
        model.apply_action("Increment", {})
        model.apply_action("Increment", {})
        # x=3, guard x < 3 is false
        assert not model.is_action_enabled("Increment", {})

    def test_check_invariants_pass(self) -> None:
        source = """\
action Init:
    x = 0

always assertion NonNeg:
    return x >= 0
"""
        spec = self.parser.parse(source)
        model = ModelState(spec)
        model.initialize()
        assert model.check_invariants() is None

    def test_check_invariants_fail(self) -> None:
        source = """\
action Init:
    x = 0

action Break:
    x = -1

always assertion NonNeg:
    return x >= 0
"""
        spec = self.parser.parse(source)
        model = ModelState(spec)
        model.initialize()
        model.apply_action("Break", {})
        assert model.check_invariants() == "NonNeg"

    def test_multiple_actions_sequence(self) -> None:
        source = """\
action Init:
    items = {}

action Create:
    any name in ["a", "b"]:
        if name not in items:
            items[name] = {"status": "pending"}

action Activate:
    any name in items:
        if items[name]["status"] == "pending":
            items[name]["status"] = "active"

action Delete:
    any name in items:
        del items[name]

always assertion ValidStatus:
    valid = {"pending", "active"}
    return all(v["status"] in valid for v in items.values())
"""
        spec = self.parser.parse(source)
        model = ModelState(spec)
        model.initialize()

        model.apply_action("Create", {"name": "a"})
        assert model.state["items"]["a"]["status"] == "pending"
        assert model.check_invariants() is None

        model.apply_action("Activate", {"name": "a"})
        assert model.state["items"]["a"]["status"] == "active"
        assert model.check_invariants() is None

        model.apply_action("Delete", {"name": "a"})
        assert model.state["items"] == {}
        assert model.check_invariants() is None
