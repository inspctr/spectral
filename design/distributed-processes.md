# Distributed Process Model for Spectral

## Design Document — Phase 6: Distributed Systems Testing

**Date:** March 2026
**Status:** Proposal
**Depends on:** Phases 1–3 (complete), Phase 4 (modeler, independent)

---

## 1. Motivation

Spectral's current model assumes a single system with hierarchical composition
(parent → child sub-models). This works well for testing one ArgoCD instance
on one cluster, but cannot express the failure modes of distributed systems:

- **Network partitions**: hub sends sync to agent, agent is partitioned, hub
  retries, agent comes back with stale state
- **Message loss and reordering**: status reports arrive out of order, causing
  the hub to make decisions on outdated information
- **Node crashes**: an agent restarts and loses in-memory state while the hub
  still considers it healthy
- **Split-brain**: two agents process the same ApplicationSet at different
  speeds, reaching inconsistent states

These bugs hide in the distributed nature of the system, not in any single
component. ArgoCD's principal-agent architecture (hub cluster + managed
clusters) is the immediate target, but the design must be general enough for
any distributed system.

### Position in the ecosystem

Spectral is not trying to replace TLA+ or Jepsen. Each tool has a niche:

| Tool | Strength | Weakness |
|------|----------|----------|
| **TLA+/PlusCal** | Exhaustive verification, liveness properties | No live system testing, requires interpretation |
| **Jepsen** | Real fault injection at scale, linearizability checking | Heavy setup, no model-level reasoning, no shrinking |
| **Spectral** | Long random walks + shrinking → minimal reproducers, live system testing, low barrier to entry | Probabilistic (not exhaustive), safety properties only |

Spectral's value proposition: **find the bug, shrink it to 5 steps, hand it to
a developer who has never heard of model checking.** When Spectral can't find
more bugs or you need formal guarantees, export to PlusCal or port to Jepsen.

Design constraints from this positioning:

1. **Fizz primitives must map cleanly to PlusCal** — every `process`, `channel`,
   `send`, `receive` has a direct PlusCal translation, enabling `spectral export
   pluscal` in a future phase.
2. **The tool should detect when you've hit its ceiling** — coverage plateau
   with small state spaces → suggest TLA+; timing-dependent bugs → suggest
   Jepsen.
3. **Reproducers must be human-readable** — step-by-step narratives with diffs,
   not formal traces requiring interpretation.

---

## 2. Core Concepts

### 2.1 Actor Model with Dynamic Membership

The distributed extension models systems as **actors** (processes) communicating
via **named channels**. There is no shared state — even etcd is modeled as
message passing. This is the most principled choice: it forces the model to
capture the actual failure modes (stale reads, lost writes) rather than assuming
atomic shared state that doesn't exist in production.

Key design decisions:

- **Dynamic processes**: Processes are created and destroyed by actions, like
  sub-models today. This supports systems where agents are provisioned
  dynamically (e.g., operator-managed agent deployment).
- **Named channels with implicit routing**: You declare a channel type; the
  framework creates per-pair routes when processes are instantiated.
- **Pure message passing**: All inter-process communication goes through
  channels. No shared state, even for processes on the same cluster.

### 2.2 Relationship to Sub-Models

| Feature | Sub-models (current) | Processes (new) |
|---------|---------------------|-----------------|
| Hierarchy | Parent → child | Peer-to-peer |
| Communication | Parent injects params | Named channels |
| State visibility | Parent reads child state | No shared state |
| Instantiation | `created_by` / `destroyed_by` | `create` / `crash` + `restart` |
| Use case | Composed single-system | Distributed multi-system |

Both coexist. A distributed spec might have processes, and each process might
internally use sub-models for composition. For example, a hub process could
have ArgoCD instance sub-models, while communicating with agent processes via
channels.

---

## 3. Fizz Language Extensions

### 3.1 Process Declaration

A `process` block scopes state variables and actions to an actor. Processes
can be singleton or parameterized (dynamic membership).

```fizz
# Singleton process — exactly one instance
process Hub:
    var apps: dict = {}
    var agent_status: dict = {}

    action SyncApp:
        any app in apps where apps[app]['dirty']:
            any agent in agent_status where agent_status[agent] == "Connected":
                send sync_requests -> agent <- {"app": app, "spec": apps[app], "seq": apps[app]['seq']}
                apps[app]['dirty'] = False

# Parameterized process — dynamic instances
process Agent(agent_id):
    var local_apps: dict = {}
    var connected: bool = True

    action ReceiveSync:
        receive msg from sync_requests:
            if msg['app'] not in local_apps or local_apps[msg['app']]['seq'] < msg['seq']:
                local_apps[msg['app']] = msg['spec']
                local_apps[msg['app']]['status'] = "Progressing"
```

**PlusCal mapping:**
```
process Hub = "hub"
variables apps = <<>>, agent_status = <<>>;

process Agent \in AgentIds
variables local_apps = <<>>, connected = TRUE;
```

**Scoping rules:**
- Variables declared inside `process` are instance-scoped
- Actions declared inside `process` can only read/write that process's variables
- Global variables (declared outside any process) are not allowed — all state
  is process-scoped
- Channels are the only shared state

### 3.2 Channel Declaration

A `channel` declares a named message queue between processes. Channels have
no fixed source or destination — routing is implicit based on the `send`
context.

```fizz
channel sync_requests     # hub → agents: app sync specs
channel status_reports    # agents → hub: health/sync status
channel watch_events      # etcd-style: resource change notifications
```

**Semantics:**
- Channels are **unordered** by default (set-like: any message can be received
  next). This models real networks where delivery order is not guaranteed.
- Optional `ordered` modifier for FIFO channels:
  ```fizz
  channel sync_requests: ordered    # FIFO delivery
  ```
- The framework creates per-pair routes when processes are instantiated. For
  a hub and two agents, `sync_requests` becomes:
  ```
  sync_requests[hub → agent-east]
  sync_requests[hub → agent-west]
  ```

**PlusCal mapping:**
```
\* Unordered: modeled as a set of messages
variable sync_requests = {};

\* Ordered: modeled as a sequence
variable sync_requests = <<>>;
```

### 3.3 Send and Receive Primitives

```fizz
# Send a message on a channel to a specific target process
send sync_requests -> agent_id <- {"app": app, "spec": apps[app]}

# Receive a message from a channel (receives from own mailbox)
receive msg from status_reports:
    # msg is bound to the received message
    apps[msg['app']]['status'] = msg['status']
```

**Send semantics:**
- `send channel -> target <- message` appends the message to the channel's
  queue for the target process instance
- The target is an explicit process instance identifier
- If the link is partitioned, the message is held (not dropped — partitions
  block delivery, drops are a separate fault)

**Receive semantics:**
- `receive` acts as a guard — the action is only enabled when the channel
  has messages for this process
- For unordered channels, any message can be received (nondeterministic choice)
- For ordered channels, only the oldest message can be received
- The received message is bound to the variable name and available in the
  action body

**PlusCal mapping:**
```
\* Send (unordered) — per-target mailbox
sync_requests[target] := sync_requests[target] \union {msg};

\* Receive (unordered) — from own mailbox
await sync_requests[self] /= {};
with m \in sync_requests[self] do
    sync_requests[self] := sync_requests[self] \ {m};
    \* use m
end with;

\* Send (ordered) — per-target mailbox
sync_requests[target] := Append(sync_requests[target], msg);

\* Receive (ordered) — from own mailbox
await Len(sync_requests[self]) > 0;
msg := Head(sync_requests[self]);
sync_requests[self] := Tail(sync_requests[self]);
```

### 3.4 Dynamic Process Creation

Parameterized processes are instantiated via `create` in action bodies:

```fizz
process Hub:
    var agent_status: dict = {}

    action RegisterAgent:
        any name in unique("agent"):
            if name not in agent_status:
                agent_status[name] = "Connected"
                create Agent(name)

    action DecommissionAgent:
        any name in agent_status where agent_status[name] == "Connected":
            agent_status[name] = "Decommissioned"
            destroy Agent(name)
```

**Semantics:**
- `create Process(id)` instantiates a new process with fresh initial state
  and sets up channel routing for it
- `destroy Process(id)` removes the process and drains its pending messages
- These map to existing sub-model lifecycle patterns (`created_by` /
  `destroyed_by`) but with peer-to-peer semantics instead of parent-child

**PlusCal mapping:**
Dynamic process creation doesn't have a direct PlusCal equivalent (PlusCal
processes are fixed at init). The transpiler would pre-allocate a pool of
processes and use an `alive` flag, similar to how `unique()` is handled with
finite pools in BFS.

### 3.5 Quiescence Predicate

For invariants that should hold "after the system settles," fizz provides
a built-in `quiescent()` predicate:

```fizz
invariant EventualConsistency:
    if quiescent():
        for agent in Hub.agent_status:
            for app in Hub.apps:
                if app in Agent(agent).local_apps:
                    return Agent(agent).local_apps[app]['seq'] == Hub.apps[app]['seq']
    return True
```

**Definition:**
```
quiescent() ≡ all channels empty
              AND no partitions active
              AND no crashed processes
```

**Usage in exploration:**
- The framework forces a quiescence check at the end of each example: deliver
  all remaining messages (in some order), heal all partitions, restart all
  crashed processes, then verify quiescence invariants.
- This tests the **convergence** property: after all faults are resolved and
  messages delivered, does the system reach a consistent state?

**PlusCal mapping:**
```
Quiescent == /\ \A ch \in Channels: ch = {} \/ ch = <<>>
             /\ \A link \in Links: link = "healthy"
             /\ \A p \in Processes: p.alive = TRUE
```

### 3.6 Cross-Process References in Invariants

Invariants can reference state across processes using `Process(id).var` syntax:

```fizz
invariant NoStaleOverwrite:
    for agent_id in Hub.agent_status:
        for app in Agent(agent_id).local_apps:
            if app in Hub.apps:
                return Agent(agent_id).local_apps[app]['seq'] <= Hub.apps[app]['seq']
    return True
```

This is allowed **only** in invariants, not in actions. Actions can only
interact through channels.

---

## 4. Fault Model

Faults are auto-generated by the framework from channel and process
declarations. The user does not write fault actions — they are configured
in `spectral.toml`:

```toml
[faults]
enabled = ["drop", "reorder", "duplicate", "partition", "crash", "restart"]
max_drops = 3        # per example
max_partitions = 2   # concurrent
max_crashes = 2      # concurrent
```

### 4.1 Generated Fault Actions

| Fault | Precondition | Effect | PlusCal |
|-------|-------------|--------|---------|
| `Drop(channel, src→dst)` | Channel has messages | Remove one message | `ch[dst] := ch[dst] \ {msg}` |
| `Reorder(channel, src→dst)` | Ordered channel has 2+ messages | Swap two adjacent messages | Permutation |
| `Duplicate(channel, src→dst)` | Channel has messages | Copy one message | `ch[dst] := ch[dst] \union {msg}` |
| `Partition(proc_a, proc_b)` | Link is healthy | Block all channels between them | Guard on send/receive |
| `Heal(proc_a, proc_b)` | Link is partitioned | Restore channels | Clear partition flag |
| `Crash(proc)` | Process is alive | Reset non-durable vars to initial values, preserve durable vars, disable process | Reset + alive flag |
| `Restart(proc)` | Process is crashed | Re-enable process (durable state preserved, non-durable at initial) | Set alive flag |

### 4.2 Fault Budget

Without constraints, Hypothesis will over-explore faults (they're always
enabled and have dramatic effects on coverage). The fault budget limits how
many faults per example:

- `max_drops`: total message drops across all channels in one example
- `max_partitions`: concurrent active partitions (heals release the budget)
- `max_crashes`: concurrent crashed processes (restarts release the budget)

Coverage guidance naturally balances faults vs normal actions — after the first
few examples explore "partition everything," later examples get more coverage
from mixing faults with normal operations.

### 4.3 Fault-Free Baseline

The framework always runs some examples with faults disabled to establish
that the happy path works. This prevents false positives from impossible
fault combinations.

---

## 5. Configuration

### 5.1 spectral.toml Extensions

```toml
[project]
spec = "hub_agent.fizz"
description = "ArgoCD Principal-Agent distributed model"

# Process-to-infrastructure binding
[processes.hub]
kubeconfig = "~/.kube/hub.yaml"
namespace = "argocd"
context = "hub-admin"

[processes.hub.surfaces.cli]
stubs = "hub_stubs.py"
binary = "oc"

# Parameterized process — template for dynamic instances
[processes.agent]
kubeconfig_template = "~/.kube/agent-{id}.yaml"
namespace = "argocd"

[processes.agent.surfaces.cli]
stubs = "agent_stubs.py"
binary = "oc"

# Fault configuration
[faults]
enabled = ["drop", "reorder", "partition", "crash", "restart"]
max_drops = 3
max_partitions = 2
max_crashes = 2
```

### 5.2 Multi-Cluster Driver

Stubs receive a `cluster` context that identifies which process (and therefore
which kubeconfig) they're operating against:

```python
@action_impl("SyncApp", Surface.CLI)
async def sync_app_cli(
    driver: KubectlDriver,    # configured for hub cluster
    app: str,
    namespace: str,
) -> ActionResult:
    return await driver.run("-n", namespace, "apply", "-f", app_manifest(app))

@action_impl("ReceiveSync", Surface.CLI)
async def receive_sync_cli(
    driver: KubectlDriver,    # configured for agent cluster
    app_name: str,
    namespace: str,
) -> ActionResult:
    # Poll until resource appears on agent cluster
    return await driver.run(
        "-n", namespace, "get", "application", app_name, "-o", "json",
    )
```

The framework selects the correct driver instance based on which process's
action is being executed. Each process gets its own `KubectlDriver` with
its own kubeconfig.

---

## 6. Exploration Strategy

### 6.1 Interleaving via Hypothesis

Distributed exploration uses the same `RuleBasedStateMachine` as today.
Processes are flattened into rules, just like sub-models:

```
Hub__SyncApp              — rule for Hub's SyncApp action
Hub__RegisterAgent        — rule for Hub's RegisterAgent action
Agent_east__ReceiveSync   — rule for Agent("east")'s ReceiveSync
Agent_east__Reconcile     — rule for Agent("east")'s Reconcile
Fault__Drop_sync_requests — auto-generated fault rule
Fault__Partition_hub_east — auto-generated fault rule
```

Hypothesis picks which rule fires at each step — this naturally explores
all interleavings. No special concurrency framework needed.

**Why interleaving is sufficient:**
Any concurrent execution of N processes is equivalent to some interleaving of
their atomic actions. This is the foundation of all model checkers (TLA+, SPIN,
Stateright). True physical concurrency doesn't find additional bugs — it just
makes them harder to reproduce.

**Why interleaving is preferable:**
- Hypothesis shrinking works on interleaved sequences → minimal reproducers
- Deterministic replay → reproducible failures
- No thread synchronization issues in the test harness itself
- Coverage guidance works unchanged

### 6.2 Live Testing: Sequential Execution with Concurrent Observation

During live testing against real clusters, actions execute sequentially (one
stub call at a time), but observation checkpoints can query all clusters in
parallel for efficiency:

```
Step 1: Hub__SyncApp("frontend", agent="east")
        → oc apply on hub cluster (sequential)
Step 2: Fault__Partition(hub, east)
        → apply NetworkPolicy on hub cluster (sequential)
Step 3: Hub__SyncApp("frontend", spec_v2)
        → oc apply on hub cluster (sequential)
Step 4: Fault__Heal(hub, east)
        → delete NetworkPolicy (sequential)
Step 5: Agent_east__ReceiveSync()
        → poll agent-east cluster (sequential)
--- Observation checkpoint ---
        → query hub AND agent-east in parallel
        → compare against model state
```

### 6.3 End-of-Example Quiescence Drain

At the end of each example, the framework:

1. Heals all partitions
2. Restarts all crashed processes
3. Delivers all remaining in-flight messages (in some order)
4. Checks quiescence invariants
5. Tears down dynamic processes (cleanup)

This ensures convergence properties are checked even when the random walk
didn't naturally reach quiescence.

---

## 7. Reproducer Output

Spectral's primary output is a human-readable failure narrative. For
distributed failures, this includes the message flow and fault timeline:

```
FAILURE: EventualConsistency violated after 5 steps

  1. Hub.RegisterAgent(name="east")
     → created Agent("east"), channel routes established

  2. Hub.SyncApp(app="frontend", agent="east")
     → sent sync message: {app: "frontend", spec: {image: "v2"}, seq: 1}

  3. FAULT: Partition(hub, east)
     → network link severed, 1 message in flight

  4. Hub.SyncApp(app="frontend", agent="east")
     → sent sync message: {app: "frontend", spec: {image: "v3"}, seq: 2}
     → message queued behind partition

  5. FAULT: Heal(hub, east)
     → network restored, 2 messages now deliverable

  6. Agent("east").ReceiveSync()
     → received message from step 2: {image: "v2", seq: 1}
     → agent-east now has v2 (seq=1)
     ✗ hub has v3 (seq=2), message from step 4 still pending

  QUIESCENCE DRAIN:
  7. Agent("east").ReceiveSync()
     → received message from step 4: {image: "v3", seq: 2}
     → agent-east updated to v3 (seq=2)
     ✓ converged

  Invariant EventualConsistency: PASSED after drain

  ---

  (If the agent had applied v2 OVER v3 due to missing sequence check,
   the invariant would fail here, revealing the bug.)
```

A developer reads this and knows exactly what happened, what to fix, and
how to reproduce it. No TLA+ knowledge required.

---

## 8. Escalation Guidance

Spectral should tell you when you've reached its limits and suggest
more powerful tools.

### 8.1 "Consider TLA+ for this"

- **Coverage plateau with small state space**: No new transitions for N
  examples, but BFS shows the state space is tractable (< 100k states).
  Message: *"Coverage saturated at 47/312 transitions. State space is 8,429
  states — small enough for exhaustive TLC verification. Run `spectral export
  pluscal` to generate a TLA+ spec."*

- **Liveness properties**: If the user writes an invariant that resembles a
  liveness property (e.g., "eventually all agents converge"), Spectral cannot
  verify this — it only checks safety (invariants that must hold in every
  reachable state). Message: *"This looks like a liveness property ('eventually
  X'). Spectral checks safety only. Export to PlusCal and verify with TLC
  using fairness constraints."*

- **Quiescence-only invariants never failing**: If quiescence invariants pass
  in every example but the state space has unexplored regions, exhaustive
  checking would provide stronger guarantees.

### 8.2 "Consider Jepsen for this"

- **Timing-dependent behavior**: If the model has actions where the bug
  depends on wall-clock timing (not just ordering), Hypothesis interleaving
  won't catch it. Signal: model needs `sleep`/`timeout` semantics or the live
  system exhibits failures that the model can't reproduce.

- **Scale testing**: Model works with 2 agents, but you need to verify at 50.
  Spectral's live testing is sequential; Jepsen's concurrent client model is
  better for high-concurrency scenarios.

- **Reproducer as bridge**: A shrunk Spectral reproducer can seed a Jepsen test
  case: *"Shrunk to 7 steps. To verify this at scale with real fault injection,
  here's a Jepsen test skeleton for this scenario."*

---

## 9. Validator Extensions

The fizz validator must accept the new constructs while maintaining the
transpilable subset constraint.

### 9.1 New Allowed Constructs

| Construct | AST Node | Validation |
|-----------|----------|------------|
| `process Name:` | Class-like block | Must contain only `var`, `durable var`, and `action` |
| `process Name(param):` | Parameterized | Single identifier parameter |
| `process Name(param): symmetric` | With modifier | Framework validates no symmetry-breaking references |
| `channel name` | Declaration | Top-level only, before processes |
| `channel name: ordered` | With modifier | Only `ordered` modifier allowed |
| `send ch -> target <- expr` | Statement | `ch` must be a declared channel, `target` must be a process instance, `expr` must be valid fizz expression |
| `receive var from ch:` | Block statement | `ch` must be a declared channel, opens indented body |
| `create Process(expr)` | Statement | Only inside actions, `Process` must be parameterized |
| `destroy Process(expr)` | Statement | Only inside actions, `Process` must be parameterized |
| `durable var name: type = init` | Declaration | Only inside `process` blocks |
| `quiescent()` | Call expression | Only inside invariants |
| `Process(id).var` | Attribute access | Only inside invariants |

### 9.2 Forbidden in Distributed Context

- Global variables (outside any process) when processes are declared — all
  state must be process-scoped
- `send`/`receive` outside of process actions
- Cross-process variable access in actions (only allowed in invariants)
- Nested process declarations

---

## 10. Implementation Plan

### Phase 6a: Language + Checker (no live testing)

1. **Parser**: Recognize `process`, `channel`, `send`, `receive`, `create`,
   `destroy` blocks in fizz source
2. **Validator**: Accept new constructs, enforce scoping rules
3. **Simulator**: Model channels as list/set state, processes as scoped
   state dicts, auto-generate fault actions, BFS explores interleavings
4. **Quiescence**: Implement drain-and-check at terminal states in BFS

Deliverable: `spectral-check check distributed_spec.fizz` works with BFS,
finds bugs in the model without any live system.

### Phase 6b: Explorer + Builder

5. **Builder**: Flatten processes into Hypothesis rules (like sub-models).
   Dynamic process creation via `create` maps to existing sub-model lifecycle.
   Auto-generate fault rules from channel declarations + `[faults]` config.
6. **Model state**: Peer process instances with channel state. No shared
   variables. `quiescent()` evaluation.
7. **Coverage**: Extend state abstraction to include channel occupancy
   (empty / has-messages) and partition state (any-partitioned / all-healthy)

Deliverable: `spectral-explore explore distributed_project/ --model-only`
works with Hypothesis, explores interleavings and faults.

### Phase 6c: Multi-Cluster Driver

8. **Driver**: Per-process `KubectlDriver` instances with separate kubeconfigs.
   Process context passed to stubs automatically.
9. **Channel stubs**: `send` maps to applying resources on source cluster.
   `receive` maps to polling target cluster. Partitions map to NetworkPolicies
   or model-only faults.
10. **Parallel observation**: Observation checkpoints query all clusters
    concurrently.

Deliverable: `spectral-explore explore distributed_project/ --surface cli`
runs against real multi-cluster setup.

### Phase 6d: Escalation + Export

11. **Coverage plateau detection**: Track coverage growth rate, suggest TLA+
    when saturated with tractable state space.
12. **Liveness detection**: AST analysis of invariants to identify temporal
    properties that Spectral cannot verify.
13. **PlusCal export**: Transpile fizz (including processes and channels) to
    PlusCal for TLC verification.
14. **Jepsen skeleton export**: Generate Jepsen test outlines from shrunk
    reproducers.

---

## 11. Example: ArgoCD Principal-Agent

A complete example showing how the distributed model would look for ArgoCD's
hub-agent architecture:

```fizz
# argocd_principal_agent.fizz

channel sync_requests       # hub → agent: sync application
channel status_reports      # agent → hub: application status
channel cluster_heartbeats  # agent → hub: liveness signal

process Hub:
    var apps: dict = {}
    var agent_status: dict = {}
    var app_assignments: dict = {}    # app → agent mapping

    action CreateApp:
        any app_name in unique("app"):
            any agent in agent_status where agent_status[agent] == "Connected":
                if app_name not in apps:
                    apps[app_name] = {"spec": {"image": "v1"}, "seq": 0, "dirty": True}
                    app_assignments[app_name] = agent

    action UpdateApp:
        any app in apps:
            any new_image in ["v1", "v2", "v3"]:
                apps[app]['spec']['image'] = new_image
                apps[app]['seq'] = apps[app]['seq'] + 1
                apps[app]['dirty'] = True

    action SyncApp:
        any app in apps where apps[app]['dirty']:
            agent = app_assignments[app]
            if agent_status[agent] == "Connected":
                send sync_requests -> agent <- {
                    "app": app,
                    "spec": apps[app]['spec'],
                    "seq": apps[app]['seq']
                }
                apps[app]['dirty'] = False

    action ProcessStatusReport:
        receive msg from status_reports:
            if msg['app'] in apps:
                apps[msg['app']]['last_status'] = msg['status']
                apps[msg['app']]['reported_seq'] = msg['seq']

    action RegisterAgent:
        any name in unique("agent"):
            if name not in agent_status:
                agent_status[name] = "Connected"
                create Agent(name)

    action ProcessHeartbeat:
        receive hb from cluster_heartbeats:
            if hb['agent'] in agent_status:
                agent_status[hb['agent']] = "Connected"

    action MarkAgentLost:
        any agent in agent_status where agent_status[agent] == "Connected":
            # No heartbeat received (modeled as nondeterministic timeout)
            agent_status[agent] = "Lost"

process Agent(agent_id): symmetric
    durable var local_apps: dict = {}    # persisted in etcd — survives crash
    var reconciling: set = set()         # in-memory — lost on crash
    var cache: dict = {}                 # in-memory — lost on crash

    action ReceiveSync:
        receive msg from sync_requests:
            if msg['app'] not in local_apps or local_apps[msg['app']]['seq'] < msg['seq']:
                local_apps[msg['app']] = {
                    "spec": msg['spec'],
                    "seq": msg['seq'],
                    "status": "Progressing"
                }
                reconciling = reconciling | {msg['app']}

    action Reconcile:
        any app in reconciling:
            local_apps[app]['status'] = "Synced"
            reconciling = reconciling - {app}
            send status_reports -> "hub" <- {
                "app": app,
                "status": "Synced",
                "seq": local_apps[app]['seq'],
                "agent": agent_id
            }

    action SendHeartbeat:
        send cluster_heartbeats -> "hub" <- {"agent": agent_id}

# Safety invariants
invariant SequenceMonotonicity:
    # Agents never go backwards in sequence numbers
    # (This catches the stale-message-applied-over-newer bug)
    return True  # checked per receive — seq check in ReceiveSync

invariant NoAppOnLostAgent:
    # If hub marks agent as Lost, it should not send new syncs to it
    for app in Hub.app_assignments:
        agent = Hub.app_assignments[app]
        if Hub.agent_status[agent] == "Lost":
            return not Hub.apps[app]['dirty']
    return True

# Quiescence invariants
invariant EventualConsistency:
    if quiescent():
        for app in Hub.apps:
            agent_id = Hub.app_assignments[app]
            if app in Agent(agent_id).local_apps:
                return Agent(agent_id).local_apps[app]['seq'] == Hub.apps[app]['seq']
    return True
```

```toml
# spectral.toml
[project]
spec = "argocd_principal_agent.fizz"
description = "ArgoCD principal-agent distributed parity tests"

[processes.hub]
kubeconfig = "~/.kube/hub.yaml"
namespace = "argocd"

[processes.hub.surfaces.cli]
stubs = "hub_stubs.py"
binary = "oc"

[processes.agent]
kubeconfig_template = "~/.kube/agent-{id}.yaml"
namespace = "argocd"

[processes.agent.surfaces.cli]
stubs = "agent_stubs.py"
binary = "oc"

[faults]
enabled = ["drop", "reorder", "partition", "crash", "restart"]
max_drops = 3
max_partitions = 1
max_crashes = 1
```

---

## 12. Resolved Design Decisions

### 12.1 Explicit Channel Targeting

`send` uses explicit target syntax to avoid ambiguity when multiple processes
of the same type exist:

```fizz
send sync_requests -> agent_id <- {"app": app, "spec": apps[app]}
```

The syntax reads as: "send on channel `sync_requests`, targeting process
instance `agent_id`, the message `{...}`."

**PlusCal mapping:**
```
sync_requests[agent_id] := Append(sync_requests[agent_id], msg);
```

Updated example:
```fizz
action SyncApp:
    any app in apps where apps[app]['dirty']:
        agent = app_assignments[app]
        if agent_status[agent] == "Connected":
            send sync_requests -> agent <- {
                "app": app,
                "spec": apps[app]['spec'],
                "seq": apps[app]['seq']
            }
            apps[app]['dirty'] = False
```

For `receive`, the target is implicit — a process receives from its own
mailbox:
```fizz
# Inside Agent(agent_id) — receives from sync_requests[* → agent_id]
action ReceiveSync:
    receive msg from sync_requests:
        ...
```

### 12.2 Durable State Annotations

Processes can mark variables as `durable` to indicate they survive crashes.
Non-durable variables are reset to initial values on crash; durable variables
are preserved. This models the difference between in-memory state (lost) and
persisted state (etcd, disk).

```fizz
process Agent(agent_id):
    var reconciling: set = set()           # lost on crash
    var in_memory_cache: dict = {}         # lost on crash
    durable var etcd_apps: dict = {}       # survives crash
    durable var on_disk_config: dict = {}  # survives crash
```

**Crash fault behavior:**
- `Crash(agent_id)`: resets all non-durable vars to initial values, preserves
  durable vars, marks process as crashed (actions disabled until restart)
- `Restart(agent_id)`: re-enables process, state is whatever survived

**PlusCal mapping:**
```
\* Crash resets only non-durable variables
macro CrashAgent(id) begin
    reconciling[id] := {};
    in_memory_cache[id] := <<>>;
    \* etcd_apps[id] and on_disk_config[id] unchanged
    alive[id] := FALSE;
end macro;
```

**Validator rule:** `durable` modifier is only allowed inside `process` blocks.

### 12.3 Symmetric Process Optimization

Symmetric process annotation enables state space reduction in BFS by treating
interchangeable process instances as equivalent. Declared explicitly and
validated by the framework.

```fizz
process Agent(agent_id): symmetric
    var local_apps: dict = {}
    ...
```

**How it works:**
- BFS canonicalizes states by sorting symmetric process instances, treating
  permutations as the same state. For N symmetric instances, this reduces the
  state space by up to N!.
- Hypothesis exploration benefits less (random walks, not exhaustive), but
  avoids generating redundant examples that are just permutations of agents.

**Validation:** The framework checks that the spec does not break symmetry:
- No agent-specific references in guards or action bodies (e.g.,
  `if agent_id == "east"` would break symmetry)
- No asymmetric channel usage
- Invariants may reference specific instances only through universal
  quantification (`for agent in ...`)

If validation fails, the framework emits a warning:
*"Process Agent is marked symmetric but references specific instance IDs
in action SyncApp. Symmetry reduction disabled — results may include
redundant permutations."*

**Drawbacks and mitigations:**
- **Risk of false symmetry**: If the framework fails to detect a subtle
  symmetry break, it could skip states where bugs hide. Mitigation: explicit
  annotation (user opts in) + framework validation (catches common mistakes).
  If in doubt, omit `symmetric` and accept the larger state space.
- **Not applicable to heterogeneous processes**: If agents have different
  configurations or roles, they are not symmetric. The annotation is per
  process type, not per instance.

### 12.4 Per-Process Observers

Each process has its own observer stub, registered per process type. The
framework calls the correct observer based on which process is being observed.

```python
@observe_impl("Hub", Surface.CLI)
async def observe_hub_cli(driver: KubectlDriver, namespace: str) -> dict:
    """Observe hub state from the hub cluster."""
    result = await driver.run("-n", namespace, "get", "applications", "-o", "json")
    ...

@observe_impl("Agent", Surface.CLI)
async def observe_agent_cli(
    driver: KubectlDriver, agent_id: str, namespace: str,
) -> dict:
    """Observe agent state from the agent's cluster."""
    result = await driver.run("-n", namespace, "get", "applications", "-o", "json")
    ...
```

At observation checkpoints, the framework calls each process's observer
independently (in parallel for efficiency) and compares results against
the per-process model state.

For quiescence invariants that compare state across processes, all observers
run first, then cross-process invariants are checked against the collected
observations.

### 12.5 No Timed Channels

Spectral's distributed model is **untimed** — there are no clocks, timeouts,
or duration-dependent semantics. This keeps the model simple and the PlusCal
mapping clean.

Timing-dependent bugs (heartbeat expiry races, sync timeouts, lease renewal
windows) are explicitly out of scope. The escalation system will detect when
timing matters and recommend Jepsen:

*"Model action MarkAgentLost depends on timeout behavior that Spectral cannot
verify. For timing-dependent fault injection at scale, consider Jepsen."*

**What Spectral can still catch without timing:**
- Message ordering bugs (stale messages applied over newer ones)
- Partition recovery bugs (incorrect state after network heals)
- Crash recovery bugs (durable vs volatile state confusion)
- Split-brain bugs (concurrent operations on partitioned processes)
- Missing sequence numbers or version vectors

These are the majority of distributed bugs, and they don't require a clock
to reproduce.
