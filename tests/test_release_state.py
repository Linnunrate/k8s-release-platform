import pytest

from app.services.release_state import can_transition, ensure_transition


@pytest.mark.parametrize(
    "current,target",
    [
        ("pending", "running"),
        ("running", "succeeded"),
        ("running", "failed"),
        ("running", "rolled_back"),
        ("failed", "running"),
        ("succeeded", "rolled_back"),
    ],
)
def test_valid_transitions(current, target):
    ensure_transition(current, target)
    assert can_transition(current, target)


@pytest.mark.parametrize(
    "current,target",
    [
        ("pending", "succeeded"),
        ("succeeded", "running"),
        ("rolled_back", "running"),
        ("running", "pending"),
    ],
)
def test_invalid_transitions(current, target):
    assert not can_transition(current, target)
    with pytest.raises(ValueError):
        ensure_transition(current, target)
