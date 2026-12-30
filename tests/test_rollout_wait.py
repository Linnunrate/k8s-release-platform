from types import SimpleNamespace

import pytest

from app.services import k8s
from app.services.k8s import RolloutTimeoutError, wait_for_rollout


def state(**overrides):
    base = {
        "namespace": "staging",
        "name": "ops-demo-staging",
        "image": "nginx:1.27-alpine",
        "replicas": 1,
        "total_replicas": 2,
        "ready_replicas": 1,
        "available_replicas": 1,
        "updated_replicas": 1,
        "generation": 2,
        "observed_generation": 2,
    }
    base.update(overrides)
    return base


def fake_clock(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(k8s.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(
        k8s.time,
        "sleep",
        lambda seconds: clock.__setitem__("now", clock["now"] + seconds),
    )
    return clock


def test_deployment_summary_exposes_total_replicas():
    dep = SimpleNamespace(
        metadata=SimpleNamespace(
            namespace="staging", name="ops-demo-staging", generation=2
        ),
        spec=SimpleNamespace(
            replicas=1,
            template=SimpleNamespace(
                spec=SimpleNamespace(
                    containers=[SimpleNamespace(image="nginx:1.27-alpine")]
                )
            ),
        ),
        status=SimpleNamespace(
            replicas=2,
            ready_replicas=1,
            available_replicas=1,
            updated_replicas=1,
            observed_generation=2,
        ),
    )
    summary = k8s._deployment_summary(dep)
    assert summary["total_replicas"] == 2
    assert summary["replicas"] == 1


def test_wait_for_rollout_waits_for_old_replica_removed(monkeypatch):
    clock = fake_clock(monkeypatch)
    states = [
        state(total_replicas=2),
        state(total_replicas=1),
    ]
    monkeypatch.setattr(k8s, "get_deployment", lambda ns, name: states.pop(0))

    result = wait_for_rollout(
        "staging", "ops-demo-staging", timeout_seconds=5, poll_interval=1
    )

    assert result["total_replicas"] == 1
    assert clock["now"] == 1.0


def test_wait_for_rollout_timeout_when_old_replica_lingers(monkeypatch):
    clock = fake_clock(monkeypatch)
    calls = {"n": 0}

    def get_deployment(ns, name):
        calls["n"] += 1
        return state(total_replicas=2)

    monkeypatch.setattr(k8s, "get_deployment", get_deployment)

    with pytest.raises(RolloutTimeoutError, match="timed out after 3s"):
        wait_for_rollout(
            "staging", "ops-demo-staging", timeout_seconds=3, poll_interval=1
        )

    assert calls["n"] >= 2
    assert clock["now"] >= 3.0


def test_wait_for_rollout_returns_when_stable(monkeypatch):
    clock = fake_clock(monkeypatch)
    monkeypatch.setattr(
        k8s, "get_deployment", lambda ns, name: state(total_replicas=1)
    )

    result = wait_for_rollout(
        "staging", "ops-demo-staging", timeout_seconds=5, poll_interval=1
    )

    assert result["total_replicas"] == 1
    assert clock["now"] == 0.0
