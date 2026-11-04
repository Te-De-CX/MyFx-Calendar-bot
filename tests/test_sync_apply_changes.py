"""Unit tests for the /changes field-diff parser.

Run: pytest tests/test_sync_apply_changes.py -v
"""

from app.services.sync import _stringify_actual


def test_stringify_actual_numeric():
    assert _stringify_actual(3.7) == "3.7"
    assert _stringify_actual(0) == "0"
    assert _stringify_actual(303000) == "303000"


def test_stringify_actual_string():
    assert _stringify_actual("3.7%") == "3.7%"
    assert _stringify_actual(" 303000 ") == "303000"


def test_stringify_actual_null():
    assert _stringify_actual(None) is None


def test_stringify_actual_empty():
    assert _stringify_actual("") is None
    assert _stringify_actual("   ") is None
    assert _stringify_actual("null") is None
    assert _stringify_actual("None") is None


def test_stringify_actual_boolean():
    assert _stringify_actual(True) == "True"
    assert _stringify_actual(False) == "False"