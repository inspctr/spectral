"""Model state tracker — executes .fizz action bodies in parallel with the real system.

Maintains a Python-side model of the system state by executing the .fizz action
bodies via exec(). After each real action, the model state is updated and can be
compared against observed state from the driver.

Supports sub-models: parameterized model templates instantiated per parent entity
(e.g., one ArgoCD instance model per CreateArgoCD). Sub-model state is scoped by
instance key and isolated from other instances.

Also supports distributed process models: per-process state, named channels with
send/receive, dynamic process creation/destruction, partitions, crashes, and
durable state.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from spectral.core.config import FaultConfig
from spectral.core.types import ActionDef, FizzSpec, ProcessDef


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


# =============================================================================
# Distributed Model State
# =============================================================================


class ChannelState:
    """Runtime state for a named channel during exploration.

    Channels are keyed by (src, dst) pairs. Each pair holds a list of messages.
    """

    def __init__(self, ordered: bool = False) -> None:
        self.ordered = ordered
        self.mailboxes: dict[tuple[str, str], list[Any]] = {}

    def send(self, src: str, dst: str, msg: Any) -> None:
        key = (src, dst)
        if key not in self.mailboxes:
            self.mailboxes[key] = []
        self.mailboxes[key].append(copy.deepcopy(msg))

    def can_receive(self, dst: str) -> bool:
        return any(
            len(msgs) > 0
            for (_, d), msgs in self.mailboxes.items()
            if d == dst
        )

    def receive_options(self, dst: str) -> list[tuple[tuple[str, str], int, Any]]:
        """Return all (key, index, message) triples receivable by dst."""
        options = []
        for key, msgs in self.mailboxes.items():
            if key[1] != dst or not msgs:
                continue
            if self.ordered:
                options.append((key, 0, msgs[0]))
            else:
                for i, m in enumerate(msgs):
                    options.append((key, i, m))
        return options

    def pop(self, key: tuple[str, str], index: int) -> Any:
        return self.mailboxes[key].pop(index)

    def all_empty(self) -> bool:
        return all(len(msgs) == 0 for msgs in self.mailboxes.values())

    def deep_copy(self) -> ChannelState:
        cs = ChannelState(ordered=self.ordered)
        cs.mailboxes = {k: copy.deepcopy(v) for k, v in self.mailboxes.items()}
        return cs


class _InstanceAccessor:
    """Provides attribute access to a process instance's state for invariants."""

    def __init__(self, state: dict[str, Any]) -> None:
        self._state = state

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self._state:
            return self._state[name]
        raise AttributeError(f"Process instance has no variable '{name}'")


class _ProcessAccessor:
    """Provides Process(id).var access in invariant evaluation."""

    def __init__(self, states: dict[str, dict[str, Any]]) -> None:
        self._states = states

    def __call__(self, instance_id: str) -> _InstanceAccessor:
        return _InstanceAccessor(self._states.get(instance_id, {}))


class DistributedModelState:
    """Tracks model state for a distributed .fizz spec during exploration.

    Manages per-process state, channels, partitions, crashes, and fault budgets.
    Actions are qualified as "Process.Action" and dispatch to the correct
    process instance.
    """

    def __init__(
        self,
        spec: FizzSpec,
        faults: FaultConfig | None = None,
    ) -> None:
        self.spec = spec
        self._faults = faults or FaultConfig(enabled=[])
        # Per-process instance state: {process_id: {var: value}}
        self._processes: dict[str, dict[str, Any]] = {}
        # Which ProcessDef name each instance belongs to
        self._process_types: dict[str, str] = {}
        # Channel states
        self._channels: dict[str, ChannelState] = {}
        # Fault state
        self._partitions: set[frozenset[str]] = set()
        self._crashed: set[str] = set()
        self._drops_used: int = 0
        # Lookup tables
        self._proc_defs: dict[str, ProcessDef] = {
            p.name: p for p in spec.processes
        }
        self._action_map: dict[str, tuple[ProcessDef, ActionDef]] = {}
        for proc_def in spec.processes:
            for action in proc_def.actions:
                self._action_map[f"{proc_def.name}.{action.name}"] = (proc_def, action)

    @property
    def state(self) -> dict[str, Any]:
        """Flat summary of distributed state for coverage/logging."""
        summary: dict[str, Any] = {}
        for pid, pstate in sorted(self._processes.items()):
            summary[f"process:{pid}"] = copy.deepcopy(pstate)
        for ch_name, ch in sorted(self._channels.items()):
            ch_summary = {}
            for key, msgs in ch.mailboxes.items():
                if msgs:
                    ch_summary[f"{key[0]}->{key[1]}"] = list(msgs)
            if ch_summary:
                summary[f"channel:{ch_name}"] = ch_summary
        if self._partitions:
            summary["partitions"] = [sorted(list(p)) for p in self._partitions]
        if self._crashed:
            summary["crashed"] = sorted(self._crashed)
        return summary

    @property
    def processes(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self._processes)

    @property
    def channels(self) -> dict[str, ChannelState]:
        return self._channels

    @property
    def crashed(self) -> set[str]:
        return set(self._crashed)

    @property
    def partitions(self) -> set[frozenset[str]]:
        return set(self._partitions)

    def initialize(self) -> None:
        """Initialize all singleton processes and channels."""
        for ch_def in self.spec.channels:
            self._channels[ch_def.name] = ChannelState(ordered=ch_def.ordered)

        for proc_def in self.spec.processes:
            if not proc_def.is_parameterized:
                pid = proc_def.name
                proc_state: dict[str, Any] = {}
                for var in proc_def.variables:
                    proc_state[var.name] = eval(
                        var.init_expr, {"__builtins__": __builtins__},
                    )
                self._processes[pid] = proc_state
                self._process_types[pid] = proc_def.name

    def quiescent(self) -> bool:
        if self._crashed:
            return False
        if self._partitions:
            return False
        return all(ch.all_empty() for ch in self._channels.values())

    def is_partitioned(self, a: str, b: str) -> bool:
        return frozenset({a, b}) in self._partitions

    def process_ids_for_type(self, proc_name: str) -> list[str]:
        """Return all live instance IDs of a given process type."""
        return [
            pid for pid, ptype in self._process_types.items()
            if ptype == proc_name
        ]

    def get_process_state(self, proc_id: str) -> dict[str, Any]:
        return dict(self._processes.get(proc_id, {}))

    def action_labels(self) -> list[str]:
        """Return all Process.Action labels."""
        return list(self._action_map.keys())

    def fault_labels(self) -> list[str]:
        """Return currently available fault action labels."""
        labels = []
        faults = self._faults
        proc_ids = list(self._processes.keys())

        if "drop" in faults.enabled and self._drops_used < faults.max_drops:
            for ch_name, ch in self._channels.items():
                for key, msgs in ch.mailboxes.items():
                    if msgs:
                        labels.append(f"Fault.Drop({ch_name},{key[0]}->{key[1]})")

        if "partition" in faults.enabled:
            if len(self._partitions) < faults.max_partitions:
                for i, a in enumerate(proc_ids):
                    for b in proc_ids[i + 1:]:
                        if frozenset({a, b}) not in self._partitions:
                            labels.append(f"Fault.Partition({a},{b})")
            for link in self._partitions:
                a, b = sorted(link)
                labels.append(f"Fault.Heal({a},{b})")

        if "crash" in faults.enabled and len(self._crashed) < faults.max_crashes:
            for pid in proc_ids:
                if pid not in self._crashed:
                    labels.append(f"Fault.Crash({pid})")

        if "restart" in faults.enabled:
            for pid in self._crashed:
                labels.append(f"Fault.Restart({pid})")

        return labels

    def detect_receive(self, body: str) -> tuple[str, str] | None:
        """Detect if an action body contains a receive statement.
        Returns (channel_name, variable_name) or None.
        """
        for line in body.split("\n"):
            m = re.match(r"^\s*receive\s+(\w+)\s+from\s+(\w+)\s*:", line)
            if m:
                return (m.group(2), m.group(1))
        return None

    def is_action_enabled(
        self, action_label: str, choices: dict[str, Any],
    ) -> bool:
        """Check if a process action is enabled for any live instance."""
        if action_label.startswith("Fault."):
            return action_label in self.fault_labels()

        entry = self._action_map.get(action_label)
        if entry is None:
            return False
        proc_def, action = entry

        instance_ids = self._get_instance_ids(proc_def)
        for proc_id in instance_ids:
            if proc_id in self._crashed:
                continue
            proc_state = self._processes.get(proc_id, {})

            # Check receive precondition
            recv_info = self.detect_receive(action.body)
            if recv_info:
                ch_name, _ = recv_info
                if ch_name not in self._channels or not self._channels[ch_name].can_receive(proc_id):
                    continue

            # Check nondet domains non-empty
            env = {**proc_state}
            if proc_def.parameter:
                env[proc_def.parameter] = proc_id
            domains_ok = True
            for nd in action.nondets:
                try:
                    domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, env)
                    if not list(domain):
                        domains_ok = False
                        break
                except Exception:
                    domains_ok = False
                    break
            if not domains_ok:
                continue

            # Check guard
            if action.guard is not None:
                guard_env = {**env, **choices}
                try:
                    if not bool(eval(action.guard, {"__builtins__": __builtins__}, guard_env)):
                        continue
                except Exception:
                    continue

            return True
        return False

    def apply_action(
        self,
        action_label: str,
        choices: dict[str, Any],
        proc_id: str | None = None,
        recv_option: tuple[tuple[str, str], int, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a process action on a specific instance.

        Args:
            action_label: "Process.Action" label.
            choices: Nondet choice values.
            proc_id: Target process instance ID. If None, uses the process name
                     (for singleton processes).
            recv_option: If the action has a receive, the (key, index, message)
                        to pop from the channel.

        Returns:
            Flat state summary after the action.
        """
        if action_label.startswith("Fault."):
            return self._apply_fault(action_label)

        proc_def, action = self._action_map[action_label]

        if proc_id is None:
            proc_id = proc_def.name

        proc_state = self._processes[proc_id]
        env = {**proc_state, **choices}
        if proc_def.parameter:
            env[proc_def.parameter] = proc_id

        # Handle receive
        if recv_option is not None:
            recv_info = self.detect_receive(action.body)
            if recv_info:
                _, recv_var = recv_info
                key, idx, msg = recv_option
                env[recv_var] = copy.deepcopy(msg)
                # Pop from channel
                for ch_name, ch_st in self._channels.items():
                    if key in ch_st.mailboxes and idx < len(ch_st.mailboxes[key]):
                        ch_st.mailboxes[key].pop(idx)
                        break

        # Set up send/create/destroy helpers
        sent_messages: list[tuple[str, str, Any]] = []
        created_processes: list[str] = []
        destroyed_processes: list[str] = []

        def _send(channel_name: str, target: str, msg: Any) -> None:
            sent_messages.append((channel_name, target, msg))

        def create(process_id: str) -> None:
            created_processes.append(process_id)

        def destroy(process_id: str) -> None:
            destroyed_processes.append(process_id)

        body = self._transform_action_body(action.body)

        exec_env: dict[str, Any] = {
            "__builtins__": __builtins__,
            "_send": _send,
            "create": create,
            "destroy": destroy,
        }
        exec_env.update(env)
        exec(body, exec_env)

        # Write back process state vars
        var_names = {v.name for v in proc_def.variables}
        for vname in var_names:
            if vname in exec_env:
                proc_state[vname] = exec_env[vname]

        # Process sent messages (respecting partitions)
        for ch_name, target, msg in sent_messages:
            if ch_name in self._channels:
                if not self.is_partitioned(proc_id, str(target)):
                    self._channels[ch_name].send(proc_id, str(target), msg)

        # Process created/destroyed processes
        for created_id in created_processes:
            for pd in self.spec.processes:
                if pd.is_parameterized:
                    init_vars: dict[str, Any] = {}
                    for var in pd.variables:
                        init_vars[var.name] = eval(
                            var.init_expr, {"__builtins__": __builtins__},
                        )
                    self._processes[created_id] = init_vars
                    self._process_types[created_id] = pd.name
                    break

        for destroyed_id in destroyed_processes:
            self._processes.pop(destroyed_id, None)
            self._process_types.pop(destroyed_id, None)

        return self.state

    def _apply_fault(self, fault_label: str) -> dict[str, Any]:
        """Apply a fault action and return the new state."""
        m = re.match(r"Fault\.Drop\((\w+),(\w+)->(\w+)\)", fault_label)
        if m:
            ch_name, src, dst = m.group(1), m.group(2), m.group(3)
            ch = self._channels.get(ch_name)
            if ch:
                key = (src, dst)
                if key in ch.mailboxes and ch.mailboxes[key]:
                    ch.mailboxes[key].pop(0)
                    self._drops_used += 1
            return self.state

        m = re.match(r"Fault\.Partition\((\w+),(\w+)\)", fault_label)
        if m:
            a, b = m.group(1), m.group(2)
            self._partitions.add(frozenset({a, b}))
            return self.state

        m = re.match(r"Fault\.Heal\((\w+),(\w+)\)", fault_label)
        if m:
            a, b = m.group(1), m.group(2)
            self._partitions.discard(frozenset({a, b}))
            return self.state

        m = re.match(r"Fault\.Crash\((.+)\)", fault_label)
        if m:
            pid = m.group(1)
            self._crashed.add(pid)
            proc_type = self._process_types.get(pid)
            if proc_type:
                proc_def = self._proc_defs.get(proc_type)
                if proc_def:
                    for var in proc_def.variables:
                        if not var.durable:
                            self._processes[pid][var.name] = eval(
                                var.init_expr, {"__builtins__": __builtins__},
                            )
            return self.state

        m = re.match(r"Fault\.Restart\((.+)\)", fault_label)
        if m:
            pid = m.group(1)
            self._crashed.discard(pid)
            return self.state

        return self.state

    def check_invariants(self) -> str | None:
        """Check all invariants (global and per-process)."""
        return self.check_all_invariants()

    def check_all_invariants(self) -> str | None:
        """Check global and per-process invariants."""
        env = self._build_invariant_env()

        # Global invariants
        for inv in self.spec.invariants:
            try:
                if not self._eval_invariant(inv.body, env):
                    return inv.name
            except Exception:
                return inv.name

        # Per-process invariants
        for proc_def in self.spec.processes:
            for inv in proc_def.invariants:
                for pid, ptype in self._process_types.items():
                    if ptype != proc_def.name:
                        continue
                    if pid in self._crashed:
                        continue
                    proc_env = {**env, **self._processes[pid]}
                    if proc_def.parameter:
                        proc_env[proc_def.parameter] = pid
                    try:
                        if not self._eval_invariant(inv.body, proc_env):
                            return f"{proc_def.name}({pid}).{inv.name}"
                    except Exception:
                        return f"{proc_def.name}({pid}).{inv.name}"

        return None

    def _build_invariant_env(self) -> dict[str, Any]:
        """Build evaluation environment for invariant checking."""
        env: dict[str, Any] = {}
        for proc_def in self.spec.processes:
            if not proc_def.is_parameterized:
                pid = proc_def.name
                if pid in self._processes:
                    env[proc_def.name] = _InstanceAccessor(self._processes[pid])
            else:
                proc_states = {
                    pid: pstate
                    for pid, pstate in self._processes.items()
                    if self._process_types.get(pid) == proc_def.name
                }
                env[proc_def.name] = _ProcessAccessor(proc_states)
        env["quiescent"] = self.quiescent
        return env

    def _eval_invariant(self, body: str, env: dict[str, Any]) -> bool:
        indented = "\n".join(f"    {line}" for line in body.split("\n"))
        fn_code = f"def __inv__():\n{indented}\n"
        globs: dict[str, Any] = {"__builtins__": __builtins__, **env}
        exec(fn_code, globs)
        result = globs["__inv__"]()
        if result is None:
            return True
        return bool(result)

    def _get_instance_ids(self, proc_def: ProcessDef) -> list[str]:
        """Get instance IDs for a process definition."""
        if not proc_def.is_parameterized:
            return [proc_def.name] if proc_def.name in self._processes else []
        return [
            pid for pid, ptype in self._process_types.items()
            if ptype == proc_def.name
        ]

    def _transform_action_body(self, body: str) -> str:
        """Transform send/receive/create/destroy syntax to valid Python."""
        lines = body.split("\n")
        result = []
        for line in lines:
            m = re.match(r"^(\s*)send\s+(\w+)\s*->\s*(.+?)\s*<-\s*(.+)$", line)
            if m:
                indent, ch, target, msg = m.groups()
                result.append(f'{indent}_send("{ch}", {target}, {msg})')
                continue

            m = re.match(r"^(\s*)receive\s+\w+\s+from\s+\w+\s*:", line)
            if m:
                result.append(f"{m.group(1)}if True:")
                continue

            m = re.match(r"^(\s*)create\s+\w+\((.+)\)\s*$", line)
            if m:
                result.append(f"{m.group(1)}create({m.group(2)})")
                continue

            m = re.match(r"^(\s*)destroy\s+\w+\((.+)\)\s*$", line)
            if m:
                result.append(f"{m.group(1)}destroy({m.group(2)})")
                continue

            result.append(line)
        return "\n".join(result)
