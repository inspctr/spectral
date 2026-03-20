"""Tests for the subset validator."""

import pytest

from spectral.checker.parser import FizzParser
from spectral.checker.validator import SubsetValidator, validate_spec


class TestSubsetValidatorAllowed:
    """Test that allowed constructs pass validation."""

    def setup_method(self) -> None:
        self.v = SubsetValidator()

    def test_simple_assignment(self) -> None:
        assert self.v.validate("x = 1")

    def test_dict_operations(self) -> None:
        assert self.v.validate('d = {"a": 1, "b": 2}')
        assert self.v.validate('d["key"] = value')
        assert self.v.validate('del d["key"]')

    def test_list_operations(self) -> None:
        assert self.v.validate("xs = [1, 2, 3]")
        assert self.v.validate("xs.append(4)")

    def test_if_else(self) -> None:
        assert self.v.validate("x = 1 if y > 0 else 0")
        assert self.v.validate("if x > 0:\n    y = 1\nelse:\n    y = 0")

    def test_for_loop(self) -> None:
        assert self.v.validate("for x in items:\n    y = x + 1")

    def test_comparisons(self) -> None:
        assert self.v.validate("result = x > 0 and y < 10")
        assert self.v.validate("result = x in [1, 2, 3]")
        assert self.v.validate("result = x not in items")

    def test_allowed_builtins(self) -> None:
        assert self.v.validate("result = all(x > 0 for x in items)")
        assert self.v.validate("result = any(x > 0 for x in items)")
        assert self.v.validate("result = len(items)")
        assert self.v.validate("result = range(10)")
        assert self.v.validate("result = set([1, 2, 3])")
        assert self.v.validate("result = min(1, 2)")
        assert self.v.validate("result = max(1, 2)")
        assert self.v.validate("result = abs(-1)")
        assert self.v.validate("result = sorted(items)")

    def test_allowed_methods(self) -> None:
        assert self.v.validate("result = d.values()")
        assert self.v.validate("result = d.keys()")
        assert self.v.validate("result = d.items()")
        assert self.v.validate("result = d.get('key')")
        assert self.v.validate("d.update({'a': 1})")
        assert self.v.validate("xs.append(1)")
        assert self.v.validate("s.add(1)")

    def test_comprehensions(self) -> None:
        assert self.v.validate("result = [x + 1 for x in items]")
        assert self.v.validate("result = {x: x + 1 for x in items}")
        assert self.v.validate("result = {x for x in items}")

    def test_return_statement(self) -> None:
        assert self.v.validate("return x >= 0")

    def test_augmented_assignment(self) -> None:
        assert self.v.validate("x += 1")
        assert self.v.validate("x -= 1")

    def test_boolean_ops(self) -> None:
        assert self.v.validate("result = x > 0 and y > 0 or z > 0")

    def test_string_literal(self) -> None:
        assert self.v.validate('status = "Ready"')

    def test_set_literal(self) -> None:
        assert self.v.validate('valid = {"A", "B", "C"}')

    def test_nested_dict_access(self) -> None:
        assert self.v.validate('clusters[name]["status"] = "Ready"')


class TestSubsetValidatorRejected:
    """Test that disallowed constructs are rejected."""

    def setup_method(self) -> None:
        self.v = SubsetValidator()

    def test_import(self) -> None:
        result = self.v.validate("import os")
        assert not result
        assert any("import" in e.message for e in result.errors)

    def test_from_import(self) -> None:
        result = self.v.validate("from os import path")
        assert not result

    def test_function_def(self) -> None:
        result = self.v.validate("def foo():\n    return 1")
        assert not result
        assert any("function" in e.message for e in result.errors)

    def test_class_def(self) -> None:
        result = self.v.validate("class Foo:\n    pass")
        assert not result

    def test_async(self) -> None:
        result = self.v.validate("async def foo():\n    await bar()")
        assert not result

    def test_lambda(self) -> None:
        result = self.v.validate("f = lambda x: x + 1")
        assert not result
        assert any("lambda" in e.message for e in result.errors)

    def test_fstring(self) -> None:
        result = self.v.validate('msg = f"value is {x}"')
        assert not result
        assert any("f-string" in e.message for e in result.errors)

    def test_disallowed_function_call(self) -> None:
        result = self.v.validate("result = print('hello')")
        assert not result
        assert any("print" in e.message for e in result.errors)

    def test_exec_call(self) -> None:
        result = self.v.validate("exec('x = 1')")
        assert not result

    def test_eval_call(self) -> None:
        result = self.v.validate("result = eval('1 + 1')")
        assert not result

    def test_try_except(self) -> None:
        result = self.v.validate("try:\n    x = 1\nexcept:\n    pass")
        assert not result

    def test_raise(self) -> None:
        result = self.v.validate("raise ValueError('bad')")
        assert not result

    def test_with(self) -> None:
        result = self.v.validate("with open('f') as f:\n    pass")
        assert not result

    def test_yield(self) -> None:
        result = self.v.validate("def g():\n    yield 1")
        assert not result

    def test_walrus(self) -> None:
        result = self.v.validate("if (n := 10) > 5:\n    x = n")
        assert not result

    def test_assert(self) -> None:
        result = self.v.validate("assert x > 0")
        assert not result

    def test_disallowed_method(self) -> None:
        result = self.v.validate("os.system('ls')")
        assert not result
        assert any("system" in e.message for e in result.errors)

    def test_global(self) -> None:
        result = self.v.validate("global x")
        assert not result


class TestValidateSpec:
    """Test validate_spec on full FizzSpec objects."""

    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_valid_counter_spec(self) -> None:
        source = """\
action Init:
    x = 0

action Increment:
    if x < 10:
        x = x + 1

always assertion Bounded:
    return 0 <= x <= 10
"""
        spec = self.parser.parse(source)
        result = validate_spec(spec)
        assert result.valid

    def test_invalid_spec_with_import(self) -> None:
        source = """\
action Init:
    import os
    x = 0
"""
        spec = self.parser.parse(source)
        result = validate_spec(spec)
        assert not result.valid
        assert any("import" in e.message for e in result.errors)

    def test_invalid_spec_with_fstring_in_body(self) -> None:
        source = """\
action Init:
    x = 0

action Bad:
    if x > 0:
        msg = f"value: {x}"
"""
        spec = self.parser.parse(source)
        result = validate_spec(spec)
        assert not result.valid
