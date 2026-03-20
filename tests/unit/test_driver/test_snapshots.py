"""Tests for the snapshot store."""

import json

import pytest

from spectral.core.types import Surface
from spectral.driver.base import ObservedState
from spectral.driver.snapshots import SnapshotStore


@pytest.fixture
def snapshot_dir(tmp_path):
    return tmp_path / "snapshots"


@pytest.fixture
def store(snapshot_dir):
    return SnapshotStore(snapshot_dir)


@pytest.fixture
def sample_state():
    return ObservedState(
        data={
            "kind": "ArgoCD",
            "metadata": {
                "name": "openshift-gitops",
                "namespace": "openshift-gitops",
                "uid": "abc-123",
                "resourceVersion": "12345",
                "creationTimestamp": "2026-03-20T00:00:00Z",
                "generation": 1,
            },
            "spec": {
                "server": {"replicas": 1},
                "repo": {"replicas": 1},
            },
            "status": {
                "phase": "Available",
                "observedGeneration": 1,
            },
        },
        timestamp=1710892800.0,
        surface=Surface.CLI,
    )


class TestSnapshotCapture:
    def test_capture_creates_file(self, store, snapshot_dir, sample_state) -> None:
        store.capture("CreateArgoCD", 0, sample_state)
        path = snapshot_dir / "CreateArgoCD_0.json"
        assert path.exists()
        data = json.loads(path.read_text())
        assert data["action"] == "CreateArgoCD"
        assert data["step"] == 0
        assert data["data"]["kind"] == "ArgoCD"

    def test_capture_creates_dir(self, store, snapshot_dir, sample_state) -> None:
        assert not snapshot_dir.exists()
        store.capture("Test", 0, sample_state)
        assert snapshot_dir.exists()

    def test_has_snapshot(self, store, sample_state) -> None:
        assert not store.has_snapshot("Create", 0)
        store.capture("Create", 0, sample_state)
        assert store.has_snapshot("Create", 0)
        assert not store.has_snapshot("Create", 1)

    def test_list_snapshots(self, store, sample_state) -> None:
        store.capture("Alpha", 0, sample_state)
        store.capture("Beta", 1, sample_state)
        store.capture("Alpha", 2, sample_state)
        result = store.list_snapshots()
        assert ("Alpha", 0) in result
        assert ("Alpha", 2) in result
        assert ("Beta", 1) in result


class TestSnapshotCompare:
    def test_identical_data_no_diff(self, store, sample_state) -> None:
        store.capture("Create", 0, sample_state)
        diff = store.compare("Create", 0, sample_state)
        assert not diff.changed

    def test_changed_spec_detected(self, store, sample_state) -> None:
        store.capture("Create", 0, sample_state)

        modified = ObservedState(
            data={
                **sample_state.data,
                "spec": {
                    "server": {"replicas": 3},  # changed
                    "repo": {"replicas": 1},
                },
            },
            timestamp=sample_state.timestamp,
            surface=Surface.CLI,
        )
        diff = store.compare("Create", 0, modified)
        assert diff.changed
        assert "replicas" in diff.summary

    def test_dynamic_fields_ignored(self, store, sample_state) -> None:
        """Kubernetes metadata fields like uid, resourceVersion should be ignored."""
        store.capture("Create", 0, sample_state)

        # Change only dynamic fields
        modified_data = json.loads(json.dumps(sample_state.data))
        modified_data["metadata"]["uid"] = "xyz-999"
        modified_data["metadata"]["resourceVersion"] = "99999"
        modified_data["metadata"]["creationTimestamp"] = "2026-03-21T00:00:00Z"
        modified_data["metadata"]["generation"] = 5
        modified_data["status"]["observedGeneration"] = 5

        modified = ObservedState(
            data=modified_data,
            timestamp=sample_state.timestamp + 100,
            surface=Surface.CLI,
        )
        diff = store.compare("Create", 0, modified)
        assert not diff.changed

    def test_missing_snapshot(self, store, sample_state) -> None:
        diff = store.compare("NonExistent", 0, sample_state)
        assert diff.changed
        assert "No stored snapshot" in diff.summary

    def test_added_field_detected(self, store, sample_state) -> None:
        store.capture("Create", 0, sample_state)

        modified_data = json.loads(json.dumps(sample_state.data))
        modified_data["spec"]["ha"] = {"enabled": True}

        modified = ObservedState(
            data=modified_data,
            timestamp=sample_state.timestamp,
            surface=Surface.CLI,
        )
        diff = store.compare("Create", 0, modified)
        assert diff.changed

    def test_removed_field_detected(self, store, sample_state) -> None:
        store.capture("Create", 0, sample_state)

        modified_data = json.loads(json.dumps(sample_state.data))
        del modified_data["spec"]["repo"]

        modified = ObservedState(
            data=modified_data,
            timestamp=sample_state.timestamp,
            surface=Surface.CLI,
        )
        diff = store.compare("Create", 0, modified)
        assert diff.changed


class TestSnapshotClear:
    def test_clear(self, store, sample_state) -> None:
        store.capture("A", 0, sample_state)
        store.capture("B", 1, sample_state)
        count = store.clear()
        assert count == 2
        assert store.list_snapshots() == []

    def test_clear_empty(self, store) -> None:
        count = store.clear()
        assert count == 0
