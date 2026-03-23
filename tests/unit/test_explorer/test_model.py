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


# =============================================================================
# Nested sub-model specs
# =============================================================================

GRANDCHILD_SPEC = """\
action Init:
    tags = {}

action AddTag:
    any tag in ["alpha", "beta"]:
        if tag not in tags:
            tags[tag] = True

action RemoveTag:
    any tag in tags:
        del tags[tag]

always assertion TagsAreDict:
    return isinstance(tags, dict)
"""

MIDDLE_SPEC = """\
action Init:
    widgets = {}

action CreateWidget:
    any widget_id in ["w1", "w2"]:
        if widget_id not in widgets:
            widgets[widget_id] = {"status": "ready"}

action DeleteWidget:
    any widget_id in widgets:
        del widgets[widget_id]

always assertion WidgetStatusValid:
    return all(v["status"] in {"ready", "done"} for v in widgets.values())
"""


class TestNestedSubModels:
    """Tests for arbitrary-depth sub-model nesting."""

    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_instance_has_child_managers(self) -> None:
        """SubModelInstance can own child SubModelManagers."""
        middle_spec = self.parser.parse(MIDDLE_SPEC)
        grandchild_spec = self.parser.parse(GRANDCHILD_SPEC)

        # Create a grandchild template
        gc_template = SubModelManager(
            name="tag_store", spec=grandchild_spec,
            instance_var="widget_id",
        )
        gc_template.created_by = "CreateWidget"
        gc_template.destroyed_by = "DeleteWidget"

        # Create middle manager with child template
        mid_mgr = SubModelManager(
            name="middle", spec=middle_spec,
            instance_var="mid_id",
            child_templates=[gc_template],
        )
        mid_mgr.created_by = "CreateChild"
        mid_mgr.destroyed_by = "DeleteChild"

        # Create an instance — it should get child managers
        instance = mid_mgr.create_instance("m1", {"mid_id": "m1"})
        assert "tag_store" in instance.sub_models

    def test_nested_lifecycle(self) -> None:
        """Child actions can create/destroy grandchild instances."""
        middle_spec = self.parser.parse(MIDDLE_SPEC)
        grandchild_spec = self.parser.parse(GRANDCHILD_SPEC)

        gc_template = SubModelManager(
            name="tag_store", spec=grandchild_spec,
            instance_var="widget_id",
        )
        gc_template.created_by = "CreateWidget"
        gc_template.destroyed_by = "DeleteWidget"

        mid_mgr = SubModelManager(
            name="middle", spec=middle_spec,
            instance_var="mid_id",
            child_templates=[gc_template],
        )
        mid_mgr.created_by = "CreateChild"
        mid_mgr.destroyed_by = "DeleteChild"

        # Create middle instance
        instance = mid_mgr.create_instance("m1", {"mid_id": "m1"})

        # Execute CreateWidget on the middle instance
        instance.apply_action("CreateWidget", {"widget_id": "w1"})
        instance.notify_sub_models("CreateWidget", {"widget_id": "w1"})

        # Grandchild should now exist
        gc_mgr = instance.get_sub_model("tag_store")
        assert gc_mgr.has_instance("w1")
        assert gc_mgr.get_instance("w1").state["tags"] == {}

        # Execute action on grandchild
        gc_instance = gc_mgr.get_instance("w1")
        gc_instance.apply_action("AddTag", {"tag": "alpha"})
        assert gc_instance.state["tags"] == {"alpha": True}

        # Delete widget destroys grandchild
        instance.apply_action("DeleteWidget", {"widget_id": "w1"})
        instance.notify_sub_models("DeleteWidget", {"widget_id": "w1"})
        assert not gc_mgr.has_instance("w1")

    def test_nested_invariant_check(self) -> None:
        """Invariant violations in grandchildren bubble up with qualified names."""
        middle_spec = self.parser.parse(MIDDLE_SPEC)
        grandchild_spec = self.parser.parse(GRANDCHILD_SPEC)

        gc_template = SubModelManager(
            name="tag_store", spec=grandchild_spec,
            instance_var="widget_id",
        )
        gc_template.created_by = "CreateWidget"
        gc_template.destroyed_by = "DeleteWidget"

        mid_mgr = SubModelManager(
            name="middle", spec=middle_spec,
            instance_var="child_id",
            child_templates=[gc_template],
        )
        mid_mgr.created_by = "CreateChild"
        mid_mgr.destroyed_by = "DeleteChild"

        # Wire into parent model
        parent_spec = self.parser.parse(PARENT_SPEC)
        model = ModelState(parent_spec)
        model.initialize()
        model.add_sub_model(mid_mgr)

        # Create middle → widget → grandchild
        model.apply_action("CreateChild", {"child_id": "m1"})
        model.notify_sub_models("CreateChild", {"child_id": "m1"})
        mid_instance = mid_mgr.get_instance("m1")
        mid_instance.apply_action("CreateWidget", {"widget_id": "w1"})
        mid_instance.notify_sub_models("CreateWidget", {"widget_id": "w1"})

        # All good
        assert model.check_all_invariants() is None

        # Corrupt grandchild
        gc_mgr = mid_instance.get_sub_model("tag_store")
        gc_mgr.get_instance("w1")._state["tags"] = "not a dict"
        violation = model.check_all_invariants()
        assert violation == "middle[m1].tag_store[w1].TagsAreDict"

    def test_clone_preserves_child_templates(self) -> None:
        """Cloning a manager preserves child templates."""
        middle_spec = self.parser.parse(MIDDLE_SPEC)
        grandchild_spec = self.parser.parse(GRANDCHILD_SPEC)

        gc_template = SubModelManager(
            name="tag_store", spec=grandchild_spec,
            instance_var="widget_id",
        )
        gc_template.created_by = "CreateWidget"
        gc_template.destroyed_by = "DeleteWidget"

        mgr = SubModelManager(
            name="middle", spec=middle_spec,
            instance_var="mid_id",
            child_templates=[gc_template],
        )
        mgr.created_by = "CreateChild"
        mgr.destroyed_by = "DeleteChild"

        cloned = mgr.clone()
        assert len(cloned._child_templates) == 1
        assert cloned._child_templates[0].name == "tag_store"
        assert cloned.name == "middle"
        assert cloned.created_by == "CreateChild"
        # Clone has no instances
        assert cloned.instance_keys() == []

    def test_multiple_instances_have_isolated_children(self) -> None:
        """Each sub-model instance gets independent child managers."""
        middle_spec = self.parser.parse(MIDDLE_SPEC)
        grandchild_spec = self.parser.parse(GRANDCHILD_SPEC)

        gc_template = SubModelManager(
            name="tag_store", spec=grandchild_spec,
            instance_var="widget_id",
        )
        gc_template.created_by = "CreateWidget"
        gc_template.destroyed_by = "DeleteWidget"

        mid_mgr = SubModelManager(
            name="middle", spec=middle_spec,
            instance_var="mid_id",
            child_templates=[gc_template],
        )

        # Create two instances
        inst1 = mid_mgr.create_instance("m1", {"mid_id": "m1"})
        inst2 = mid_mgr.create_instance("m2", {"mid_id": "m2"})

        # Create widget in inst1 only
        inst1.apply_action("CreateWidget", {"widget_id": "w1"})
        inst1.notify_sub_models("CreateWidget", {"widget_id": "w1"})

        # inst1 has grandchild, inst2 does not
        assert inst1.get_sub_model("tag_store").has_instance("w1")
        assert not inst2.get_sub_model("tag_store").has_instance("w1")


class TestDestroyedByList:
    """Tests for destroyed_by as a list of action names."""

    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_destroyed_by_list(self) -> None:
        parent_spec = self.parser.parse(PARENT_SPEC)
        child_spec = self.parser.parse(CHILD_SPEC)

        model = ModelState(parent_spec)
        model.initialize()

        mgr = SubModelManager(
            name="child", spec=child_spec,
            instance_var="child_id",
        )
        mgr.created_by = "CreateChild"
        mgr.destroyed_by = ["DeleteChild", "CreateChild"]  # list form
        model.add_sub_model(mgr)

        # Create
        model.apply_action("CreateChild", {"child_id": "c1"})
        model.notify_sub_models("CreateChild", {"child_id": "c1"})
        assert mgr.has_instance("c1")

        # Destroy via second action in the list
        model.apply_action("DeleteChild", {"child_id": "c1"})
        model.notify_sub_models("DeleteChild", {"child_id": "c1"})
        assert not mgr.has_instance("c1")

    def test_destroyed_by_string_still_works(self) -> None:
        parent_spec = self.parser.parse(PARENT_SPEC)
        child_spec = self.parser.parse(CHILD_SPEC)

        model = ModelState(parent_spec)
        model.initialize()

        mgr = SubModelManager(
            name="child", spec=child_spec,
            instance_var="child_id",
        )
        mgr.created_by = "CreateChild"
        mgr.destroyed_by = "DeleteChild"  # string form (backward compat)
        model.add_sub_model(mgr)

        model.apply_action("CreateChild", {"child_id": "c1"})
        model.notify_sub_models("CreateChild", {"child_id": "c1"})
        assert mgr.has_instance("c1")

        model.apply_action("DeleteChild", {"child_id": "c1"})
        model.notify_sub_models("DeleteChild", {"child_id": "c1"})
        assert not mgr.has_instance("c1")
