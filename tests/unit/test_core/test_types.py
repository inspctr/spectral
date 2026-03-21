"""Tests for spectral-core types."""

from spectral.core import (
    ActionDef,
    FizzSpec,
    InitBlock,
    InvariantDef,
    NondetChoice,
    Surface,
    VerificationResult,
)


def test_surface_values() -> None:
    assert Surface.CLI.value == "cli"
    assert Surface.API.value == "api"
    assert Surface.WEB_UI.value == "web_ui"


def test_fizz_spec_construction() -> None:
    spec = FizzSpec(
        source="action Init:\n  x = 0\n",
        init=InitBlock(body="x = 0"),
        actions=[
            ActionDef(
                name="Increment",
                atomic=False,
                nondets=[],
                guard="x < 10",
                body="x = x + 1",
            ),
        ],
        invariants=[
            InvariantDef(name="Bounded", body="return x <= 10"),
        ],
    )
    assert len(spec.actions) == 1
    assert spec.actions[0].name == "Increment"
    assert spec.actions[0].guard == "x < 10"
    assert len(spec.invariants) == 1


def test_nondet_choice() -> None:
    nd = NondetChoice(variable="x", domain_expr='["a", "b", "c"]')
    assert nd.variable == "x"
    assert nd.domain_expr == '["a", "b", "c"]'
    assert not nd.is_unique
    assert nd.unique_prefix is None


def test_nondet_choice_unique() -> None:
    nd = NondetChoice(variable="app_name", domain_expr='unique("app")')
    assert nd.is_unique
    assert nd.unique_prefix == "app"


def test_nondet_choice_unique_no_prefix() -> None:
    nd = NondetChoice(variable="name", domain_expr="unique()")
    assert nd.is_unique
    assert nd.unique_prefix == ""


def test_verification_result_valid() -> None:
    result = VerificationResult(valid=True)
    assert result.valid
    assert result.counterexamples == []
    assert result.unreachable_actions == []


def test_verification_result_with_counterexample() -> None:
    from spectral.core import CounterexampleTrace, TraceStep

    result = VerificationResult(
        valid=False,
        counterexamples=[
            CounterexampleTrace(
                steps=[
                    TraceStep(action="Increment", state_after={"x": 11}),
                ],
                violated_invariant="Bounded",
                final_state={"x": 11},
            ),
        ],
    )
    assert not result.valid
    assert len(result.counterexamples) == 1
    assert result.counterexamples[0].violated_invariant == "Bounded"
