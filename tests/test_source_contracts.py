from __future__ import annotations

import ast

import pytest

from tests.support.source_contracts import call_names, function_calling, keyword_values


@pytest.mark.parametrize("name", ["refresh", "renamed_callback"])
def test_callback_contract_is_independent_of_private_name_and_adjacent_functions(name: str) -> None:
    source = f"""
def window():
    def {name}():
        controller.observe_once_with_visual()
    def adjacent():
        controller.environment_snapshot()
"""
    callback = function_calling(source, "controller.observe_once_with_visual")
    assert call_names(callback) == {"controller.observe_once_with_visual"}


def test_nested_callback_calls_are_not_attributed_to_enclosing_function() -> None:
    callback = function_calling(
        """
def outer():
    controller.query_practice_episodes(session_id=session_id)
    def inner():
        controller.start_practice_session()
""",
        "controller.query_practice_episodes",
    )
    assert "controller.start_practice_session" not in call_names(callback)


@pytest.mark.parametrize("source", ["def empty(): pass", "def a(): api.read()\ndef b(): api.read()"])
def test_missing_or_ambiguous_callback_fails_closed(source: str) -> None:
    with pytest.raises(AssertionError):
        function_calling(source, "api.read")


def test_keyword_contract_ignores_intervening_optional_keyword() -> None:
    call = ast.parse("Factory(owner=authority.snapshot, extra=None, clock=clock)", mode="eval").body
    assert isinstance(call, ast.Call)
    assert keyword_values(call) == {"owner": "authority.snapshot", "extra": "None", "clock": "clock"}


def test_unknown_keyword_expansion_fails_closed() -> None:
    call = ast.parse("Factory(**dynamic)", mode="eval").body
    with pytest.raises(AssertionError, match="Unresolved"):
        keyword_values(call)
