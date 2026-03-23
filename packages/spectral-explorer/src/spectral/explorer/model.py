"""Model state tracker — executes .fizz action bodies in parallel with the real system.

Maintains a Python-side model of the system state by executing the .fizz action
bodies via exec(). After each real action, the model state is updated and can be
compared against observed state from the driver.

Supports sub-models: parameterized model templates instantiated per parent entity
(e.g., one ArgoCD instance model per CreateArgoCD). Sub-model state is scoped by
instance key and isolated from other instances.
"""

from __future__ import annotations

import copy
from typing import Any

from spectral.core.types import ActionDef, FizzSpec


class SubModelInstance:
    """State for a single sub-model instance.

    Each instance has its own state dict, initialized from the sub-model's
    Init block with read-only params injected.
    """

    def __init__(
        self,
        spec: FizzSpec,
        instance_key: str,
        params: dict[str, Any],
    ) -> None:
        self.spec = spec
        self.instance_key = instance_key
        self.params = dict(params)  # read-only params from parent
        self._state: dict[str, Any] = {}
        self._action_map: dict[str, ActionDef] = {
            a.name: a for a in spec.actions
        }
        self._sub_models: dict[str, SubModelManager] = {}

    @property
    def state(self) -> dict[str, Any]:
        return copy.deepcopy(self._state)

    def initialize(self) -> None:
        """Execute the sub-model Init block with params injected."""
        env: dict[str, Any] = dict(self.params)
        exec(self.spec.init.body, {"__builtins__": __builtins__}, env)
        self._state = env

    def apply_action(self, action_name: str, choices: dict[str, Any]) -> dict[str, Any]:
        """Execute an action body against this instance's state."""
        action = self._action_map[action_name]
        env = {**copy.deepcopy(self._state), **self.params, **choices}
        exec(action.body, {"__builtins__": __builtins__}, env)

        choice_names = {nd.variable for nd in action.nondets}
        param_names = set(self.params.keys())
        for key in list(self._state.keys()):
            if key in env:
                self._state[key] = env[key]
        for key, val in env.items():
            if key not in choice_names and key not in param_names and key not in self._state:
                self._state[key] = val

        return self.state

    def is_action_enabled(self, action_name: str, choices: dict[str, Any]) -> bool:
        """Check if an action's guard is satisfied in this instance's state."""
        action = self._action_map.get(action_name)
        if action is None:
            return False

        for nd in action.nondets:
            try:
                domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, {**self._state, **self.params})
                if not list(domain):
                    return False
            except Exception:
                return False

        if action.guard is None:
            return True
        env = {**self._state, **self.params, **choices}
        try:
            return bool(eval(action.guard, {"__builtins__": __builtins__}, env))
        except Exception:
            return False

    def add_sub_model(self, manager: SubModelManager) -> None:
        """Register a child sub-model manager."""
        self._sub_models[manager.name] = manager

    def get_sub_model(self, name: str) -> SubModelManager:
        return self._sub_models[name]

    @property
    def sub_models(self) -> dict[str, SubModelManager]:
        return dict(self._sub_models)

    def notify_sub_models(
        self,
        action_name: str,
        choices: dict[str, Any],
    ) -> None:
        """Create/destroy child sub-model instances based on lifecycle actions."""
        for sm in self._sub_models.values():
            instance_key = choices.get(sm.instance_var)
            if instance_key is None:
                continue
            if action_name == sm.created_by and not sm.has_instance(instance_key):
                sm.create_instance(instance_key, choices)
            elif sm._matches_destroyed_by(action_name) and sm.has_instance(instance_key):
                sm.destroy_instance(instance_key)

    def check_invariants(self) -> str | None:
        """Check this instance's own invariants (not children)."""
        for inv in self.spec.invariants:
            try:
                indented = "\n".join(f"    {line}" for line in inv.body.split("\n"))
                fn_code = f"def __inv__():\n{indented}\n"
                globs: dict[str, Any] = {"__builtins__": __builtins__, **self._state, **self.params}
                exec(fn_code, globs)
                result = globs["__inv__"]()
                if result is not None and not bool(result):
                    return inv.name
            except Exception:
                return inv.name
        return None

    def check_all_invariants(self) -> str | None:
        """Check own invariants and all child sub-model invariants.

        Returns qualified name on first violation (e.g. "child[key].InvName"), or None.
        """
        violation = self.check_invariants()
        if violation is not None:
            return violation
        for sm_name, sm in self._sub_models.items():
            result = sm.check_all_invariants()
            if result is not None:
                instance_key, inv_name = result
                return f"{sm_name}[{instance_key}].{inv_name}"
        return None


class SubModelManager:
    """Manages multiple instances of a sub-model template.

    Handles instance creation/destruction tied to parent actions,
    ready_when gating, and per-instance state isolation.
    """

    def __init__(
        self,
        name: str,
        spec: FizzSpec,
        instance_var: str,
        ready_when: str | None = None,
        param_mapping: dict[str, str] | None = None,
        child_templates: list[SubModelManager] | None = None,
    ) -> None:
        self.name = name
        self.spec = spec
        self.instance_var = instance_var
        self.ready_when = ready_when
        self.param_mapping = param_mapping or {}
        self._instances: dict[str, SubModelInstance] = {}
        self._child_templates: list[SubModelManager] = child_templates or []

    @property
    def instances(self) -> dict[str, SubModelInstance]:
        return dict(self._instances)

    def instance_keys(self) -> list[str]:
        return list(self._instances.keys())

    def has_instance(self, key: str) -> bool:
        return key in self._instances

    def get_instance(self, key: str) -> SubModelInstance:
        return self._instances[key]

    def _matches_destroyed_by(self, action_name: str) -> bool:
        """Check if action_name matches destroyed_by (str or list)."""
        destroyed = getattr(self, "destroyed_by", "")
        if isinstance(destroyed, list):
            return action_name in destroyed
        return action_name == destroyed

    def clone(self) -> SubModelManager:
        """Create a fresh manager with same config but no instances.

        Used to stamp out child managers for each sub-model instance.
        """
        mgr = SubModelManager(
            name=self.name,
            spec=self.spec,
            instance_var=self.instance_var,
            ready_when=self.ready_when,
            param_mapping=self.param_mapping,
            child_templates=[t.clone() for t in self._child_templates],
        )
        mgr.created_by = getattr(self, "created_by", "")
        mgr.destroyed_by = getattr(self, "destroyed_by", "")
        return mgr

    def create_instance(self, key: str, parent_choices: dict[str, Any]) -> SubModelInstance:
        """Create and initialize a new sub-model instance.

        Args:
            key: Instance identifier (e.g., "team-a-argocd").
            parent_choices: Nondet choices from the parent's created_by action.
                           Used to resolve param_mapping.
        """
        # Resolve params from parent choices via mapping
        params: dict[str, Any] = {self.instance_var: key}
        for param_name, parent_var in self.param_mapping.items():
            if parent_var in parent_choices:
                params[param_name] = parent_choices[parent_var]

        instance = SubModelInstance(self.spec, key, params)
        instance.initialize()

        # Set up child sub-model managers from templates
        for template in self._child_templates:
            instance.add_sub_model(template.clone())

        self._instances[key] = instance
        return instance

    def destroy_instance(self, key: str) -> None:
        """Remove a sub-model instance."""
        self._instances.pop(key, None)

    def is_ready(self, key: str, parent_state: dict[str, Any]) -> bool:
        """Check if an instance satisfies the ready_when condition."""
        if not self.has_instance(key):
            return False
        if self.ready_when is None:
            return True
        env = {**parent_state, self.instance_var: key}
        try:
            return bool(eval(self.ready_when, {"__builtins__": __builtins__}, env))
        except Exception:
            return False

    def check_all_invariants(self) -> tuple[str, str] | None:
        """Check invariants across all instances, including nested children.

        Returns (instance_key, violation_name) on first violation, or None.
        The violation_name may include nested paths like "child[key].InvName".
        """
        for key, instance in self._instances.items():
            violation = instance.check_all_invariants()
            if violation is not None:
                return key, violation
        return None


class ModelState:
    """Tracks the model-side state of a .fizz spec during exploration.

    The model state is updated by exec()ing action bodies with the current
    state and nondeterministic choices. Invariants are checked against this
    state after each action.

    Optionally manages sub-model instances via SubModelManagers.
    """

    def __init__(self, spec: FizzSpec) -> None:
        self.spec = spec
        self._state: dict[str, Any] = {}
        self._action_map: dict[str, ActionDef] = {
            a.name: a for a in spec.actions
        }
        self._sub_models: dict[str, SubModelManager] = {}

    @property
    def state(self) -> dict[str, Any]:
        """Current model state (read-only copy)."""
        return copy.deepcopy(self._state)

    def add_sub_model(self, manager: SubModelManager) -> None:
        """Register a sub-model manager."""
        self._sub_models[manager.name] = manager

    def get_sub_model(self, name: str) -> SubModelManager:
        return self._sub_models[name]

    @property
    def sub_models(self) -> dict[str, SubModelManager]:
        return dict(self._sub_models)

    def initialize(self) -> None:
        """Execute the Init block to set up initial state."""
        env: dict[str, Any] = {}
        exec(self.spec.init.body, {"__builtins__": __builtins__}, env)
        self._state = env

    def is_action_enabled(self, action_name: str, choices: dict[str, Any]) -> bool:
        """Check if an action's guard is satisfied in the current state."""
        action = self._action_map.get(action_name)
        if action is None:
            return False

        # Check that nondet domains are non-empty
        for nd in action.nondets:
            domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, dict(self._state))
            try:
                domain_list = list(domain)
            except TypeError:
                domain_list = [domain]
            if not domain_list:
                return False

        if action.guard is None:
            return True
        env = {**self._state, **choices}
        try:
            return bool(eval(action.guard, {"__builtins__": __builtins__}, env))
        except Exception:
            return False

    def apply_action(self, action_name: str, choices: dict[str, Any]) -> dict[str, Any]:
        """Execute an action body and update the model state.

        Returns the new model state.
        """
        action = self._action_map[action_name]
        env = {**copy.deepcopy(self._state), **choices}
        exec(action.body, {"__builtins__": __builtins__}, env)

        # Update state, excluding nondet choice variables
        choice_names = {nd.variable for nd in action.nondets}
        for key in list(self._state.keys()):
            if key in env:
                self._state[key] = env[key]
        for key, val in env.items():
            if key not in choice_names and key not in self._state:
                self._state[key] = val

        return self.state

    def notify_sub_models(
        self,
        action_name: str,
        choices: dict[str, Any],
    ) -> None:
        """Notify sub-model managers of parent actions.

        Creates/destroys sub-model instances based on created_by/destroyed_by.
        """
        for sm in self._sub_models.values():
            instance_key = choices.get(sm.instance_var)
            if instance_key is None:
                continue

            if action_name == sm.created_by and not sm.has_instance(instance_key):
                sm.create_instance(instance_key, choices)
            elif sm._matches_destroyed_by(action_name) and sm.has_instance(instance_key):
                sm.destroy_instance(instance_key)

    def check_invariants(self) -> str | None:
        """Check all invariants against current state.

        Returns the name of the first violated invariant, or None.
        """
        for inv in self.spec.invariants:
            try:
                indented = "\n".join(f"    {line}" for line in inv.body.split("\n"))
                fn_code = f"def __inv__():\n{indented}\n"
                globs: dict[str, Any] = {"__builtins__": __builtins__, **self._state}
                exec(fn_code, globs)
                result = globs["__inv__"]()
                if result is not None and not bool(result):
                    return inv.name
            except Exception:
                return inv.name
        return None

    def check_all_invariants(self) -> str | None:
        """Check parent invariants and all sub-model invariants.

        Returns description of first violation, or None.
        """
        # Parent invariants
        violation = self.check_invariants()
        if violation is not None:
            return violation

        # Sub-model invariants
        for sm_name, sm in self._sub_models.items():
            result = sm.check_all_invariants()
            if result is not None:
                instance_key, inv_name = result
                return f"{sm_name}[{instance_key}].{inv_name}"

        return None
