"""Tests for the Fizz-to-PlusCal transpiler."""

import os

import pytest

from spectral.checker.parser import FizzParser
from spectral.checker.pluscal import (
    _convert_dict_literals,
    _convert_list_literals,
    _invariant_body_to_tla,
    _py_to_pluscal_domain,
    _py_to_pluscal_expr,
    _split_statements,
    _transpile_statement,
    transpile,
)
from spectral.core.types import NondetChoice

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "../../fixtures/sample_specs")


class TestPyToPluscalExpr:
    def test_booleans(self) -> None:
        assert _py_to_pluscal_expr("True") == "TRUE"
        assert _py_to_pluscal_expr("False") == "FALSE"

    def test_none(self) -> None:
        assert _py_to_pluscal_expr("None") == "NULL"

    def test_empty_dict(self) -> None:
        assert _py_to_pluscal_expr("{}") == "{}"

    def test_empty_list(self) -> None:
        assert _py_to_pluscal_expr("[]") == "<<>>"

    def test_logical_and(self) -> None:
        assert "/\\" in _py_to_pluscal_expr("x > 0 and y > 0")

    def test_logical_or(self) -> None:
        assert r"\/" in _py_to_pluscal_expr("x > 0 or y > 0")

    def test_logical_not(self) -> None:
        assert _py_to_pluscal_expr("not done") == "~ done"

    def test_not_in(self) -> None:
        result = _py_to_pluscal_expr("x not in S")
        assert r"\notin" in result

    def test_in(self) -> None:
        result = _py_to_pluscal_expr("x in S")
        assert r"\in" in result

    def test_equality(self) -> None:
        assert _py_to_pluscal_expr("x == 5") == "x = 5"

    def test_inequality(self) -> None:
        assert _py_to_pluscal_expr("x != 5") == "x /= 5"

    def test_len(self) -> None:
        assert _py_to_pluscal_expr("len(q)") == "Len(q)"

    def test_string_key_subscript(self) -> None:
        assert _py_to_pluscal_expr('x["status"]') == "x.status"

    def test_chained_string_key_subscript(self) -> None:
        assert _py_to_pluscal_expr('clusters[name]["status"]') == "clusters[name].status"

    def test_dict_values(self) -> None:
        assert _py_to_pluscal_expr("d.values()") == "Range(d)"

    def test_dict_keys(self) -> None:
        assert _py_to_pluscal_expr("d.keys()") == "DOMAIN d"

    def test_none_input(self) -> None:
        assert _py_to_pluscal_expr(None) == "TRUE"


class TestConvertDictLiterals:
    def test_simple_dict(self) -> None:
        result = _convert_dict_literals('{"status": "Ready", "replicas": 3}')
        assert result == '[status |-> "Ready", replicas |-> 3]'

    def test_no_dict(self) -> None:
        assert _convert_dict_literals("x + 1") == "x + 1"


class TestConvertListLiterals:
    def test_simple_list(self) -> None:
        assert _convert_list_literals("[1, 2, 3]") == "<<1, 2, 3>>"

    def test_tla_record_not_converted(self) -> None:
        assert _convert_list_literals("[k |-> v]") == "[k |-> v]"

    def test_non_list(self) -> None:
        assert _convert_list_literals("x + 1") == "x + 1"


class TestPyToPluscalDomain:
    def test_list_to_set(self) -> None:
        nd = NondetChoice(variable="x", domain_expr="[1, 2, 3]")
        assert _py_to_pluscal_domain(nd) == "{1, 2, 3}"

    def test_set_stays(self) -> None:
        nd = NondetChoice(variable="x", domain_expr='{"a", "b"}')
        assert _py_to_pluscal_domain(nd) == '{"a", "b"}'

    def test_dict_var_to_domain(self) -> None:
        nd = NondetChoice(variable="k", domain_expr="clusters")
        assert _py_to_pluscal_domain(nd) == "DOMAIN clusters"


class TestTranspileStatement:
    def test_simple_assignment(self) -> None:
        result = _transpile_statement("x = 5")
        assert result == ["x := 5;"]

    def test_augmented_assignment(self) -> None:
        result = _transpile_statement("x += 1")
        assert result == ["x := x + 1;"]

    def test_subscript_assignment(self) -> None:
        result = _transpile_statement("clusters[name] = val")
        assert result == ["clusters := [clusters EXCEPT ![name] = val];"]

    def test_nested_subscript_assignment(self) -> None:
        result = _transpile_statement('clusters[name]["status"] = "Ready"')
        assert result == ['clusters := [clusters EXCEPT ![name].status = "Ready"];']

    def test_del_subscript(self) -> None:
        result = _transpile_statement("del clusters[name]")
        assert result == [r"clusters := [k \in (DOMAIN clusters \ {name}) |-> clusters[k]];"]

    def test_pass(self) -> None:
        assert _transpile_statement("pass") == ["skip;"]

    def test_append(self) -> None:
        result = _transpile_statement("q.append(msg)")
        assert result == ["q := Append(q, msg);"]

    def test_send(self) -> None:
        result = _transpile_statement('send ch -> target <- msg')
        assert result == ["ch := Append(ch, msg);"]

    def test_receive(self) -> None:
        result = _transpile_statement("receive msg from ch:")
        assert len(result) == 3
        assert "await ch /= <<>>;" in result[0]
        assert "Head(ch)" in result[1]
        assert "Tail(ch)" in result[2]


class TestSplitStatements:
    def test_simple(self) -> None:
        body = "x = 1\ny = 2"
        assert _split_statements(body) == ["x = 1", "y = 2"]

    def test_docstring_stripped(self) -> None:
        body = '"""A docstring."""\nx = 1'
        assert _split_statements(body) == ["x = 1"]

    def test_multiline_docstring_stripped(self) -> None:
        body = '"""\nLong\ndocstring\n"""\nx = 1'
        assert _split_statements(body) == ["x = 1"]

    def test_multiline_dict(self) -> None:
        body = 'x = {\n"a": 1,\n"b": 2\n}'
        stmts = _split_statements(body)
        assert len(stmts) == 1
        assert '"a": 1' in stmts[0]


class TestInvariantBodyToTla:
    def test_simple_return(self) -> None:
        result = _invariant_body_to_tla("return x >= 0")
        assert result == "x >= 0"

    def test_all_comprehension(self) -> None:
        result = _invariant_body_to_tla("return all(c.status != \"Bad\" for c in Range(clusters))")
        assert r"\A" in result

    def test_any_comprehension(self) -> None:
        result = _invariant_body_to_tla("return any(x > 0 for x in S)")
        assert r"\E" in result

    def test_chained_comparison(self) -> None:
        result = _invariant_body_to_tla("return 0 <= x <= 10")
        assert "/\\" in result

    def test_all_with_filter(self) -> None:
        body = 'return all(c.replicas > 0 for c in Range(clusters) if c.status == "Ready")'
        result = _invariant_body_to_tla(body)
        assert "=>" in result

    def test_quiescent(self) -> None:
        from spectral.core.types import ChannelDef, FizzSpec, InitBlock
        spec = FizzSpec(
            source="",
            init=InitBlock(body=""),
            state_vars={},
            actions=[],
            invariants=[],
            channels=[ChannelDef(name="ch1"), ChannelDef(name="ch2")],
        )
        body = "if quiescent():\n    return x == y\nreturn True"
        result = _invariant_body_to_tla(body, spec)
        assert "Len(ch1) = 0" in result
        assert "Len(ch2) = 0" in result
        assert "=>" in result


class TestTranspileCounterSpec:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_counter_structure(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        result = transpile(spec)

        assert "---- MODULE counter ----" in result
        assert "EXTENDS Integers, Sequences, TLC, FiniteSets" in result
        assert "variables" in result
        assert "x = 0;" in result
        assert "fair process Main" in result
        assert "either" in result
        assert "end either;" in result
        assert "Increment:" in result
        assert "Decrement:" in result
        assert "Reset:" in result
        assert "====" in result

    def test_counter_invariants(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        result = transpile(spec)

        assert "Bounded ==" in result
        assert "NonNegative ==" in result
        assert "TypeInvariant ==" in result

    def test_counter_guards(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        result = transpile(spec)

        assert "await x < 10;" in result
        assert "await x > 0;" in result


class TestTranspileK8sOperator:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_k8s_structure(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "k8s_operator.fizz"))
        result = transpile(spec)

        assert "CreateCluster:" in result
        assert "ScaleCluster:" in result
        assert "ReconcileLoop:" in result
        assert "DeleteCluster:" in result

    def test_k8s_nondet_choices(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "k8s_operator.fizz"))
        result = transpile(spec)

        assert r"with name \in" in result
        assert r"with replicas \in" in result

    def test_k8s_nested_subscript(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "k8s_operator.fizz"))
        result = transpile(spec)

        assert "![name].status" in result
        assert "![name].replicas" in result

    def test_k8s_dict_record(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "k8s_operator.fizz"))
        result = transpile(spec)

        assert "|-> " in result  # TLA+ record syntax


class TestTranspileDistributed:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_distributed_structure(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz"))
        result = transpile(spec)

        assert "pings = <<>>;" in result
        assert "pongs = <<>>;" in result
        assert "fair process Sender" in result
        assert "fair process Receiver" in result

    def test_distributed_send_receive(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz"))
        result = transpile(spec)

        assert "Append(pings" in result
        assert "Head(pongs)" in result
        assert "Tail(pongs)" in result

    def test_distributed_quiescent_invariant(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz"))
        result = transpile(spec)

        assert "EventuallyConsistent ==" in result
        assert "Len(pings) = 0" in result
        assert "=>" in result
