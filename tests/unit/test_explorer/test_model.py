"""Tests for model state tracking."""

from spectral.checker.parser import FizzParser
from spectral.explorer.model import ModelState, SubModelInstance, SubModelManager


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


CHILD_SPEC = """\
action Init:
    count = 0
    items = {}

action Add:
    any name in ["x", "y"]:
        if name not in items:
            items[name] = True
            count = count + 1

action Remove:
    any name in items:
        del items[name]
        count = count - 1

always assertion CountMatchesItems:
    return count == len(items)
"""

PARENT_SPEC = """\
action Init:
    children = {}

action CreateChild:
    any child_id in ["c1", "c2"]:
        if child_id not in children:
            children[child_id] = {"status": "ready"}

action DeleteChild:
    any child_id in children:
        del children[child_id]
"""


class TestSubModelInstance:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_initialize_with_params(self) -> None:
        spec = self.parser.parse(CHILD_SPEC)
        instance = SubModelInstance(spec, "c1", {"instance_name": "c1", "namespace": "ns1"})
        instance.initialize()
        assert instance.state["count"] == 0
        assert instance.state["items"] == {}
        # Params are injected but don't appear in state (they're in env during exec)
        assert instance.params["instance_name"] == "c1"

    def test_apply_action(self) -> None:
        spec = self.parser.parse(CHILD_SPEC)
        instance = SubModelInstance(spec, "c1", {})
        instance.initialize()
        instance.apply_action("Add", {"name": "x"})
        assert instance.state["count"] == 1
        assert "x" in instance.state["items"]

    def test_check_invariants_pass(self) -> None:
        spec = self.parser.parse(CHILD_SPEC)
        instance = SubModelInstance(spec, "c1", {})
        instance.initialize()
        instance.apply_action("Add", {"name": "x"})
        assert instance.check_invariants() is None

    def test_check_invariants_fail(self) -> None:
        spec = self.parser.parse(CHILD_SPEC)
        instance = SubModelInstance(spec, "c1", {})
        instance.initialize()
        # Manually corrupt state
        instance._state["count"] = 5
        assert instance.check_invariants() == "CountMatchesItems"


class TestSubModelManager:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_create_and_destroy_instance(self) -> None:
        child_spec = self.parser.parse(CHILD_SPEC)
        mgr = SubModelManager(
            name="child",
            spec=child_spec,
            instance_var="child_id",
            param_mapping={"namespace": "ns"},
        )

        assert mgr.instance_keys() == []
        mgr.create_instance("c1", {"child_id": "c1", "ns": "ns1"})
        assert mgr.has_instance("c1")
        assert mgr.get_instance("c1").params["namespace"] == "ns1"
        assert mgr.get_instance("c1").params["child_id"] == "c1"

        mgr.destroy_instance("c1")
        assert not mgr.has_instance("c1")

    def test_ready_when(self) -> None:
        child_spec = self.parser.parse(CHILD_SPEC)
        mgr = SubModelManager(
            name="child",
            spec=child_spec,
            instance_var="child_id",
            ready_when="children[child_id]['status'] == 'ready'",
        )

        mgr.create_instance("c1", {"child_id": "c1"})
        parent_state = {"children": {"c1": {"status": "pending"}}}
        assert not mgr.is_ready("c1", parent_state)

        parent_state["children"]["c1"]["status"] = "ready"
        assert mgr.is_ready("c1", parent_state)

    def test_ready_when_none_always_ready(self) -> None:
        child_spec = self.parser.parse(CHILD_SPEC)
        mgr = SubModelManager(
            name="child",
            spec=child_spec,
            instance_var="child_id",
        )

        mgr.create_instance("c1", {"child_id": "c1"})
        assert mgr.is_ready("c1", {})

    def test_check_all_invariants(self) -> None:
        child_spec = self.parser.parse(CHILD_SPEC)
        mgr = SubModelManager(
            name="child",
            spec=child_spec,
            instance_var="child_id",
        )

        mgr.create_instance("c1", {"child_id": "c1"})
        mgr.create_instance("c2", {"child_id": "c2"})
        mgr.get_instance("c1").apply_action("Add", {"name": "x"})

        # All good
        assert mgr.check_all_invariants() is None

        # Corrupt c2
        mgr.get_instance("c2")._state["count"] = 99
        result = mgr.check_all_invariants()
        assert result is not None
        assert result[0] == "c2"
        assert result[1] == "CountMatchesItems"


class TestModelStateWithSubModels:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_notify_creates_instance(self) -> None:
        parent_spec = self.parser.parse(PARENT_SPEC)
        child_spec = self.parser.parse(CHILD_SPEC)

        model = ModelState(parent_spec)
        model.initialize()

        mgr = SubModelManager(
            name="child", spec=child_spec,
            instance_var="child_id",
            param_mapping={"namespace": "ns"},
        )
        mgr.created_by = "CreateChild"
        mgr.destroyed_by = "DeleteChild"
        model.add_sub_model(mgr)

        # Create a child via parent action
        model.apply_action("CreateChild", {"child_id": "c1", "ns": "ns1"})
        model.notify_sub_models("CreateChild", {"child_id": "c1", "ns": "ns1"})

        assert mgr.has_instance("c1")
        assert mgr.get_instance("c1").state["count"] == 0

    def test_notify_destroys_instance(self) -> None:
        parent_spec = self.parser.parse(PARENT_SPEC)
        child_spec = self.parser.parse(CHILD_SPEC)

        model = ModelState(parent_spec)
        model.initialize()

        mgr = SubModelManager(
            name="child", spec=child_spec,
            instance_var="child_id",
        )
        mgr.created_by = "CreateChild"
        mgr.destroyed_by = "DeleteChild"
        model.add_sub_model(mgr)

        # Create then destroy
        model.apply_action("CreateChild", {"child_id": "c1"})
        model.notify_sub_models("CreateChild", {"child_id": "c1"})
        assert mgr.has_instance("c1")

        model.apply_action("DeleteChild", {"child_id": "c1"})
        model.notify_sub_models("DeleteChild", {"child_id": "c1"})
        assert not mgr.has_instance("c1")

    def test_check_all_invariants_includes_sub_models(self) -> None:
        parent_spec = self.parser.parse(PARENT_SPEC)
        child_spec = self.parser.parse(CHILD_SPEC)

        model = ModelState(parent_spec)
        model.initialize()

        mgr = SubModelManager(
            name="child", spec=child_spec,
            instance_var="child_id",
        )
        mgr.created_by = "CreateChild"
        mgr.destroyed_by = "DeleteChild"
        model.add_sub_model(mgr)

        model.apply_action("CreateChild", {"child_id": "c1"})
        model.notify_sub_models("CreateChild", {"child_id": "c1"})

        # All good
        assert model.check_all_invariants() is None

        # Corrupt sub-model
        mgr.get_instance("c1")._state["count"] = 99
        violation = model.check_all_invariants()
        assert violation == "child[c1].CountMatchesItems"
