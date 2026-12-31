from enum import Enum



class ReleaseStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"



ALLOWED_TRANSITIONS: dict[ReleaseStatus, set[ReleaseStatus]] = {
    ReleaseStatus.PENDING: {ReleaseStatus.RUNNING},
    ReleaseStatus.RUNNING: {
        ReleaseStatus.SUCCEEDED,
        ReleaseStatus.FAILED,
        ReleaseStatus.ROLLED_BACK,
    },
    ReleaseStatus.FAILED: {ReleaseStatus.RUNNING, ReleaseStatus.ROLLED_BACK},
    ReleaseStatus.SUCCEEDED: {ReleaseStatus.ROLLED_BACK},
    ReleaseStatus.ROLLED_BACK: set(),
}


def can_transition(current: str, target: str) -> bool:
    try:
        return ReleaseStatus(target) in ALLOWED_TRANSITIONS[ReleaseStatus(current)]
    except ValueError:
        return False


def ensure_transition(current: str, target: str) -> None:
    if not can_transition(current, target):
        raise ValueError(f"invalid release transition: {current} -> {target}")
