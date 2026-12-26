import hashlib
import json

import pytest

import vcs_tree.ledger as ledger_module
from vcs_tree.ledger import (
    HistoryLedger,
    LedgerCorruptError,
    LedgerError,
    WriterMismatchError,
    resolve_paths,
)
from vcs_tree.models import (
    V2_REPOSITORY_COMPONENTS,
    ContractError,
    HistoryStore,
    SnapshotEnvelope,
    SnapshotEnvelopeV2,
)


def record(value="a"):
    return {
        "repository_key": "repo-0001",
        "kind": "commit",
        "object_id": {"algorithm": "sha1", "value": value},
        "summary": "observed",
    }


def test_resolve_paths_separates_state_config_and_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    paths = resolve_paths()
    assert paths.state_root == tmp_path / "state" / "vcs-tree"
    assert paths.config_root == tmp_path / "config" / "vcs-tree"
    assert paths.cache_root == tmp_path / "cache" / "vcs-tree"
    assert paths.state_root != paths.cache_root
    assert paths.report()["placement"] == "machine_local"
    assert len(paths.warnings) == 2
    explicit = resolve_paths(tmp_path / "s", config_root=tmp_path / "c", cache_root=tmp_path / "x")
    assert explicit.state_root == tmp_path / "s"


def test_create_open_and_stable_repository_identity(tmp_path):
    ledger = HistoryLedger.create(
        tmp_path / "state", writer_id="writer-a", cache_root=tmp_path / "cache"
    )
    assert ledger.status().state == "ok"
    assert ledger.store_id.startswith("ledger-")
    key = ledger.repository_key("git:/workspace/project", writer_id="writer-a")
    assert key == "repo-0001"
    assert ledger.repository_key("git:/workspace/project", writer_id="writer-a") == key
    assert ledger.repository_key("git:/workspace/other", writer_id="writer-a") == "repo-0002"
    reopened = HistoryLedger.open(tmp_path / "state")
    assert reopened.writer_id == "writer-a"
    assert reopened.repository_key("git:/workspace/project", writer_id="writer-a") == key


def test_objects_are_immutable_deduplicated_and_retained(tmp_path):
    ledger = HistoryLedger.create(tmp_path / "state", writer_id="writer-a")
    first = ledger.append_objects([record(), record()], writer_id="writer-a")
    assert len(first) == 1
    assert ledger.append_objects([record()], writer_id="writer-a") == ()
    assert ledger.read_objects()[first[0]]["summary"] == "observed"
    second = ledger.append_objects([record("b")], writer_id="writer-a")
    assert len(second) == 1
    assert ledger.commit_generation(writer_id="writer-a") == 1
    assert ledger.commit_generation(writer_id="writer-a") == 2
    ledger.record_snapshot("snapshot-a", 2, writer_id="writer-a")
    ledger.record_snapshot("snapshot-a", 2, writer_id="writer-a")
    reopened = HistoryLedger.open(tmp_path / "state")
    assert reopened.generation == 2
    assert len(reopened.read_objects()) == 2
    assert reopened.read_snapshots()[0]["snapshot_id"] == "snapshot-a"


def test_mutations_require_enrolled_writer(tmp_path):
    ledger = HistoryLedger.create(tmp_path / "state", writer_id="writer-a")
    with pytest.raises(WriterMismatchError):
        ledger.repository_key("x", writer_id="writer-b")
    with pytest.raises(WriterMismatchError):
        ledger.append_objects([record()], writer_id="writer-b")
    with pytest.raises(WriterMismatchError):
        ledger.commit_generation(writer_id="writer-b")
    with pytest.raises(WriterMismatchError):
        ledger.record_snapshot("x", 0, writer_id="writer-b")
    with pytest.raises(WriterMismatchError):
        ledger.repository_key("x")


def test_input_validation_and_generation_snapshot_rules(tmp_path):
    ledger = HistoryLedger.create(tmp_path / "state", writer_id="writer-a")
    with pytest.raises(ContractError):
        ledger.repository_key("", writer_id="writer-a")
    with pytest.raises(ContractError):
        ledger.append_objects([{}], writer_id="writer-a")
    with pytest.raises(ContractError):
        ledger.append_objects([record() | {"object_id": {}}], writer_id="writer-a")
    with pytest.raises(ContractError):
        ledger.append_objects(
            [record() | {"object_id": {"algorithm": "sha1"}}], writer_id="writer-a"
        )
    with pytest.raises(ContractError):
        ledger.append_objects(["not an object"], writer_id="writer-a")
    with pytest.raises(ContractError):
        ledger.record_snapshot("", 0, writer_id="writer-a")
    with pytest.raises(ContractError):
        ledger.record_snapshot("snapshot", -1, writer_id="writer-a")
    with pytest.raises(ContractError):
        ledger.record_snapshot("snapshot", 1, writer_id="writer-a")


def test_corrupt_object_component_isolated_from_repository_registry(tmp_path):
    root = tmp_path / "state"
    ledger = HistoryLedger.create(root, writer_id="writer-a")
    ledger.repository_key("repo", writer_id="writer-a")
    (root / "objects.json").write_text("broken", encoding="utf-8")
    reopened = HistoryLedger.open(root)
    assert reopened.status().state == "degraded"
    assert "objects.json" in reopened.status().degraded_components
    assert reopened.repository_key("repo", writer_id="writer-a") == "repo-0001"
    with pytest.raises(LedgerCorruptError):
        reopened.read_objects()
    with pytest.raises(LedgerCorruptError):
        reopened.append_objects([record()], writer_id="writer-a")


def test_corrupt_registry_is_not_repaired_or_used(tmp_path):
    root = tmp_path / "state"
    HistoryLedger.create(root, writer_id="writer-a")
    (root / "repositories.json").write_text(json.dumps({"value": {}}), encoding="utf-8")
    reopened = HistoryLedger.open(root)
    assert reopened.status().state == "degraded"
    with pytest.raises(LedgerCorruptError):
        reopened.repository_key("new", writer_id="writer-a")
    assert reopened.read_objects() == {}


def test_missing_or_invalid_control_state_fails_closed(tmp_path):
    with pytest.raises(LedgerCorruptError):
        HistoryLedger.open(tmp_path / "missing")
    root = tmp_path / "state"
    HistoryLedger.create(root, writer_id="writer-a")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["value"]["writer_policy"] = "multi_writer"
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(LedgerCorruptError):
        HistoryLedger.open(root)


def test_ledger_error_is_runtime_error():
    assert issubclass(LedgerCorruptError, LedgerError)


def checked(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return {"checksum": hashlib.sha256(encoded.encode()).hexdigest(), "value": value}


def test_corrupt_shapes_are_rejected_per_component(tmp_path):
    root = tmp_path / "state"
    HistoryLedger.create(root, writer_id="writer-a")
    (root / "repositories.json").write_text(json.dumps(checked([])), encoding="utf-8")
    (root / "objects.json").write_text(json.dumps(checked([])), encoding="utf-8")
    (root / "generations.json").write_text(json.dumps(checked({})), encoding="utf-8")
    (root / "snapshots.json").write_text(json.dumps(checked({})), encoding="utf-8")
    reopened = HistoryLedger.open(root)
    with pytest.raises(LedgerCorruptError):
        reopened.repository_key("repo", writer_id="writer-a")
    with pytest.raises(LedgerCorruptError):
        reopened.append_objects([record()], writer_id="writer-a")
    with pytest.raises(LedgerCorruptError):
        reopened.commit_generation(writer_id="writer-a")
    with pytest.raises(LedgerCorruptError):
        reopened.record_snapshot("snapshot", 0, writer_id="writer-a")
    with pytest.raises(LedgerCorruptError):
        reopened.read_objects()
    with pytest.raises(LedgerCorruptError):
        reopened.read_snapshots()


def test_open_rejects_invalid_manifest_shapes(tmp_path):
    root = tmp_path / "state"
    HistoryLedger.create(root, writer_id="writer-a")
    manifest = checked([])
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(LedgerCorruptError):
        HistoryLedger.open(root)
    HistoryLedger.create(root, writer_id="writer-a")
    manifest = checked({"store_id": "s", "writer_policy": "multi_writer"})
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(LedgerCorruptError):
        HistoryLedger.open(root)


def test_corrupt_component_is_marked_when_read_after_open(tmp_path):
    root = tmp_path / "state"
    ledger = HistoryLedger.create(root, writer_id="writer-a")
    (root / "objects.json").write_text("broken", encoding="utf-8")
    with pytest.raises(LedgerCorruptError):
        ledger.read_objects()
    assert "objects.json" in ledger.status().degraded_components
    ledger._degraded = ("manifest.json",)
    with pytest.raises(LedgerCorruptError):
        ledger.repository_key("repo", writer_id="writer-a")


def test_atomic_write_removes_temporary_file_on_replace_failure(monkeypatch, tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    destination = root / "value.json"

    def fail_replace(temporary, _destination):
        ledger_module.os.unlink(temporary)
        raise OSError("simulated replace failure")

    monkeypatch.setattr(ledger_module.os, "replace", fail_replace)
    with pytest.raises(OSError):
        ledger_module._atomic_write(destination, {"value": 1})
    assert not list(root.glob(".*"))


def test_mixed_snapshot_manifests_read_without_rewriting_v1(tmp_path):
    ledger = HistoryLedger.create(tmp_path / "state", writer_id="writer-a")
    store = HistoryStore(ledger.store_id, 0, writer_id="writer-a")
    v1 = SnapshotEnvelope("v1", "2026-08-04T12:00:00Z", {}, store, {}, ())
    timestamp = "2026-08-04T12:01:00Z"
    complete = {"state": "complete", "attempted_at": timestamp, "errors": []}
    repository = {
        "repository_key": "repo-1",
        "mode": "git",
        "collection": {name: complete for name in V2_REPOSITORY_COMPONENTS},
        "workspaces": [],
    }
    v2 = SnapshotEnvelopeV2("v2", timestamp, {}, store, {}, (repository,))
    original_v1 = v1.to_dict()
    ledger.record_snapshot("bare", 0, writer_id="writer-a")
    ledger.record_snapshot("v1", 0, manifest=original_v1, writer_id="writer-a")
    ledger.record_snapshot("v2", 0, manifest=v2.to_dict(), writer_id="writer-a")
    documents = HistoryLedger.open(tmp_path / "state").read_snapshot_envelopes()
    assert [document.schema_version for document in documents] == [1, 2]
    assert ledger.read_snapshots()[1]["manifest"] == original_v1


def test_invalid_retained_snapshot_manifest_is_corrupt(tmp_path):
    ledger = HistoryLedger.create(tmp_path / "state", writer_id="writer-a")
    ledger.record_snapshot("invalid", 0, manifest={"schema": "wrong"}, writer_id="writer-a")
    with pytest.raises(LedgerCorruptError):
        ledger.read_snapshot_envelopes()


def test_temporal_index_rebuilds_missing_corrupt_and_stale_derived_state(tmp_path):
    root = tmp_path / "state"
    ledger = HistoryLedger.create(root, writer_id="writer-a")
    ledger.append_objects([record("abc")], writer_id="writer-a")
    generation = ledger.commit_generation(writer_id="writer-a")
    store = HistoryStore(ledger.store_id, generation, writer_id="writer-a")
    v1 = SnapshotEnvelope("v1", "2026-08-04T12:00:00Z", {}, store, {"root": "/scope"}, ())
    ledger.record_snapshot("v1", generation, manifest=v1.to_dict(), writer_id="writer-a")

    generation = ledger.commit_generation(writer_id="writer-a")
    store = HistoryStore(ledger.store_id, generation, writer_id="writer-a")
    attempted = "2026-08-04T12:01:00Z"
    complete = {"state": "complete", "attempted_at": attempted, "errors": []}
    repository = {
        "repository_key": "repo-1",
        "mode": "git",
        "locations": [{"path": "/scope/repo"}],
        "collection": {name: complete for name in V2_REPOSITORY_COMPONENTS},
        "workspaces": [],
        "refs": [],
        "roots": [],
    }
    v2 = SnapshotEnvelopeV2(
        "v2",
        attempted,
        {},
        store,
        {"root": "/scope", "outcome": {"state": "complete", "errors": []}},
        (repository,),
    )
    ledger.record_snapshot("v2", generation, manifest=v2.to_dict(), writer_id="writer-a")
    object_bytes = (root / "objects.json").read_bytes()

    first = ledger.read_temporal_index()
    canonical = (root / ledger._TEMPORAL).read_bytes()
    assert [item["schema_version"] for item in first["source_snapshots"]] == [1, 2]
    assert ledger.read_temporal_index() == first
    assert ledger.rebuild_temporal_index() == first
    assert (root / ledger._TEMPORAL).read_bytes() == canonical

    (root / ledger._TEMPORAL).write_text("broken", encoding="utf-8")
    assert ledger.read_temporal_index() == first
    (root / ledger._TEMPORAL).unlink()
    assert ledger.read_temporal_index() == first

    stale = json.loads(json.dumps(first))
    stale["source_generation"] = -1
    ledger_module._atomic_write(root / ledger._TEMPORAL, stale)
    assert ledger.read_temporal_index() == first
    assert (root / "objects.json").read_bytes() == object_bytes


@pytest.mark.parametrize(
    "change",
    [
        {"schema": "wrong"},
        {"schema_version": 99},
        {"store_id": "wrong"},
        {"source_generation": -1},
    ],
)
def test_invalid_temporal_index_metadata_rebuilds(change, tmp_path):
    ledger = HistoryLedger.create(tmp_path / "state", writer_id="writer-a")
    expected = ledger.rebuild_temporal_index()
    invalid = {**expected, **change}
    ledger_module._atomic_write(ledger.root / ledger._TEMPORAL, invalid)
    assert ledger.read_temporal_index() == expected


def test_split_snapshot_storage_lazy_open_and_corrupt_gzip(tmp_path):
    root = tmp_path / "state"
    ledger = HistoryLedger.create(root, writer_id="writer-a")
    gen = ledger.commit_generation(writer_id="writer-a")
    store = HistoryStore(ledger.store_id, gen, writer_id="writer-a")
    env = SnapshotEnvelope("s1", "2026-12-26T00:00:00Z", {}, store, {"root": "/w"}, ())
    ledger.record_snapshot("s1", gen, manifest=env.to_dict(), writer_id="writer-a")

    # Corrupt objects.json should NOT break lazy open or read_snapshot_index.
    (root / "objects.json").write_text("broken", encoding="utf-8")
    lazy = HistoryLedger.open(root, verify_components=False)
    assert lazy.read_snapshot_index()[0]["manifest_file"] == "snapshots/s1.json.gz"
    assert lazy.read_snapshot_manifest("s1")["snapshot_id"] == "s1"
    assert lazy.read_snapshot_manifest("missing") is None

    # Corrupt gzip manifest raises LedgerCorruptError.
    (root / "snapshots" / "s1.json.gz").write_bytes(b"not-gzip")
    with pytest.raises(LedgerCorruptError):
        lazy.read_snapshot_manifest("s1")

    # Non-dict manifest payload raises LedgerCorruptError.
    ledger_module._atomic_write_gzip(root / "snapshots" / "s1.json.gz", ["bad"])
    with pytest.raises(LedgerCorruptError):
        lazy.read_snapshot_manifest("s1")


def test_migrate_and_prune_archive_and_sweep_objects(tmp_path):
    root = tmp_path / "state"
    ledger = HistoryLedger.create(root, writer_id="writer-a")
    # Write objects: a -> parent p1 -> grandparent p0 (kept via s2), orphan z (pruned).
    ledger.append_objects(
        [
            {
                "repository_key": "repo-0001",
                "kind": "commit",
                "object_id": {"algorithm": "sha1", "value": "p0"},
                "parents": ["not-a-mapping"],
            },
            {
                "repository_key": "repo-0001",
                "kind": "commit",
                "object_id": {"algorithm": "sha1", "value": "p1"},
                "parents": [{"algorithm": "sha1", "value": "p0"}],
            },
            {
                "repository_key": "repo-0001",
                "kind": "commit",
                "object_id": {"algorithm": "sha1", "value": "a"},
                "parents": [{"algorithm": "sha1", "value": "p1"}],
            },
            {
                "repository_key": "repo-0001",
                "kind": "commit",
                "object_id": {"algorithm": "sha1", "value": "z"},
                "parents": [],
            },
        ],
        writer_id="writer-a",
    )
    # Also inject one malformed object entry without object_id.value to verify defensive skipping.
    objs = ledger.read_objects()
    objs["bad:key"] = {"repository_key": "repo-0001", "kind": "commit", "object_id": {}}
    ledger_module._atomic_write(root / "objects.json", objs)
    ledger._objects_cache = None

    g1 = ledger.commit_generation(writer_id="writer-a")
    g2 = ledger.commit_generation(writer_id="writer-a")
    g3 = ledger.commit_generation(writer_id="writer-a")

    def make_manifest(sid, gen, obj_val):
        return {
            "schema": "vcs-tree.history-snapshot",
            "schema_version": 1,
            "snapshot_id": sid,
            "captured_at": f"2026-12-26T0{gen}:00:00Z",
            "history_store": {"store_id": ledger.store_id, "generation": gen},
            "scan": {"root": "/w", "outcome": {"state": "complete", "errors": []}},
            "repositories": [
                {
                    "repository_key": "repo-0001",
                    "roots": [{"algorithm": "sha1", "value": obj_val}],
                    "workspaces": [
                        {
                            "head": obj_val,
                            "current": {"object_id": {"value": obj_val}},
                            "parents": [{"value": "p1"}],
                        }
                    ],
                    "refs": [
                        {
                            "object_id": {"value": obj_val},
                            "peeled_object_id": None,
                            "targets": [{"value": obj_val}],
                            "removed_targets": [],
                            "added_targets": [],
                        }
                    ],
                    "bookmarks": [],
                    "change_graph": {
                        "visible_heads": [{"object_id": {"value": obj_val}}],
                        "changes": [
                            {
                                "change_id": "c1",
                                "versions": [
                                    {
                                        "object_id": {"value": obj_val},
                                        "parents": [{"object_id": {"value": "p1"}}],
                                    }
                                ],
                            }
                        ],
                    },
                }
            ],
        }

    # Simulate legacy inline snapshots.json with 1 inline entry + 1 bare entry.
    legacy_entries = [
        {"snapshot_id": "s1", "generation": g1, "manifest": make_manifest("s1", g1, "z")},
        {"snapshot_id": "bare", "generation": 0},
    ]
    ledger_module._atomic_write(root / "snapshots.json", legacy_entries)
    assert ledger.read_snapshot_manifest("s1")["snapshot_id"] == "s1"
    migrated = ledger.migrate_snapshots(writer_id="writer-a")
    assert migrated["migrated"] == 1
    assert (root / "snapshots.json.bak").is_file()
    assert (root / "snapshots" / "s1.json.gz").is_file()
    # Second migrate is a no-op; migrate when .bak already exists reuses existing .bak.
    assert ledger.migrate_snapshots(writer_id="writer-a")["migrated"] == 0
    idx = ledger.read_snapshot_index()
    idx.append({"snapshot_id": "s2", "generation": g2, "manifest": make_manifest("s2", g2, "a")})
    ledger_module._atomic_write(root / "snapshots.json", idx)
    assert ledger.migrate_snapshots(writer_id="writer-a")["migrated"] == 1

    # Add an older inline entry, a missing-file entry, and a bare kept entry for prune coverage.
    idx = ledger.read_snapshot_index()
    idx.extend(
        [
            {"snapshot_id": "s0", "generation": 0, "manifest": make_manifest("s0", 0, "z")},
            {
                "snapshot_id": "s-missing",
                "generation": 0,
                "manifest_file": "snapshots/missing.json.gz",
            },
            {"snapshot_id": "s3-bare", "generation": g3},
        ]
    )
    ledger_module._atomic_write(root / "snapshots.json", idx)

    with pytest.raises(ContractError):
        ledger.prune(retain=0, writer_id="writer-a")

    pruned = ledger.prune(retain=2, writer_id="writer-a")
    assert pruned["retained_snapshots"] == 2
    assert pruned["archived_snapshots"] == 4
    assert pruned["pruned_objects"] == 2  # z + bad:key
    assert pruned["retained_objects"] == 3  # a, p1, p0
    assert (root / "archive" / "s0.json.gz").is_file()
    assert (root / "archive" / "s1.json.gz").is_file()
    # Second prune with nothing to roll off or sweep is a clean no-op.
    second = ledger.prune(retain=2, writer_id="writer-a")
    assert second["archived_snapshots"] == 0
    assert second["pruned_objects"] == 0


def test_collect_manifest_object_refs_skips_non_mapping_entries():
    refs = ledger_module._collect_manifest_object_refs(
        {
            "repositories": [
                "bad",
                {"repository_key": ""},
                {
                    "repository_key": "r1",
                    "roots": [{"value": ""}],
                    "workspaces": ["bad", {"current": "bad", "parents": []}],
                    "refs": ["bad"],
                    "change_graph": None,
                },
                {
                    "repository_key": "r2",
                    "change_graph": {
                        "visible_heads": ["bad"],
                        "changes": ["bad", {"versions": ["bad", {"parents": ["bad"]}]}],
                    },
                },
            ]
        }
    )
    assert refs == set()
