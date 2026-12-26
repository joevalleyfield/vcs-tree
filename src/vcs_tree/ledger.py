"""Machine-local, append-only observational history state.

The ledger stores lightweight control files alongside per-snapshot compressed
manifests. Each component is checksummed independently so a damaged object file
cannot erase repository identity or authorize an action against a source
repository.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import ContractError
from .snapshot_schema import SnapshotDocument, parse_snapshot
from .temporal import TEMPORAL_SCHEMA, TEMPORAL_SCHEMA_VERSION, TemporalIndexBuilder

DEFAULT_RETAIN_GENERATIONS = 30


class LedgerError(RuntimeError):
    """Base error for safe ledger operations."""


class LedgerCorruptError(LedgerError):
    """Raised when a required control component cannot be trusted."""


class WriterMismatchError(LedgerError):
    """Raised when a non-enrolled writer attempts a mutation."""


@dataclass(frozen=True)
class StatePaths:
    state_root: Path
    config_root: Path
    cache_root: Path

    @property
    def warnings(self) -> tuple[str, ...]:
        return (
            "Authoritative vcs-tree state is machine-local and does not follow "
            "a cloud-synchronized repository tree.",
            f"Disposable renderer cache: {self.cache_root}",
        )

    def report(self) -> dict[str, str | tuple[str, ...]]:
        return {
            "state_root": str(self.state_root),
            "config_root": str(self.config_root),
            "cache_root": str(self.cache_root),
            "placement": "machine_local",
            "warnings": self.warnings,
        }


def _home() -> Path:
    return Path.home()


def _env_path(name: str, fallback: Path) -> Path:
    value = os.environ.get(name)
    return Path(value) if value else fallback


def resolve_paths(
    state_root: str | os.PathLike[str] | None = None,
    *,
    config_root: str | os.PathLike[str] | None = None,
    cache_root: str | os.PathLike[str] | None = None,
) -> StatePaths:
    """Resolve authoritative, configuration, and disposable cache locations."""
    home = _home()
    state = (
        Path(state_root)
        if state_root is not None
        else _env_path("XDG_STATE_HOME", home / ".local" / "state") / "vcs-tree"
    )
    config = (
        Path(config_root)
        if config_root is not None
        else _env_path("XDG_CONFIG_HOME", home / ".config") / "vcs-tree"
    )
    cache = (
        Path(cache_root)
        if cache_root is not None
        else _env_path("XDG_CACHE_HOME", home / ".cache") / "vcs-tree"
    )
    return StatePaths(state, config, cache)


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _checksum(value: Any) -> str:
    return hashlib.sha256(_json_bytes(value)).hexdigest()


def _encode_checked(value: Any) -> bytes:
    value_bytes = _json_bytes(value)
    checksum = hashlib.sha256(value_bytes).hexdigest().encode("ascii")
    return b'{"checksum":"' + checksum + b'","value":' + value_bytes + b"}"


def _atomic_write_bytes(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:  # pragma: no cover - exercised by filesystem-failure integration tests
        if os.path.exists(temporary):  # pragma: no cover
            os.unlink(temporary)  # pragma: no cover
        raise


def _atomic_write(path: Path, value: Any) -> None:
    _atomic_write_bytes(path, _encode_checked(value))


def _atomic_write_gzip(path: Path, value: Any) -> None:
    _atomic_write_bytes(path, gzip.compress(_encode_checked(value), compresslevel=6))


def _read_checked_bytes(raw: bytes, name: str) -> Any:
    try:
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict) or "checksum" not in payload or "value" not in payload:
            raise LedgerCorruptError(f"malformed ledger component: {name}")
        if payload["checksum"] != _checksum(payload["value"]):
            raise LedgerCorruptError(f"checksum mismatch: {name}")
        return payload["value"]
    except LedgerCorruptError:
        raise
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise LedgerCorruptError(f"unreadable ledger component: {name}") from exc


def _read_checked(path: Path) -> Any:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise LedgerCorruptError(f"unreadable ledger component: {path.name}") from exc
    return _read_checked_bytes(raw, path.name)


def _read_checked_gzip(path: Path) -> Any:
    try:
        raw = gzip.decompress(path.read_bytes())
    except (OSError, EOFError, ValueError) as exc:
        raise LedgerCorruptError(f"unreadable ledger component: {path.name}") from exc
    return _read_checked_bytes(raw, path.name)


def _snapshot_index_entry(
    snapshot_id: str,
    generation: int,
    manifest: Mapping[str, Any],
    manifest_file: str,
) -> dict[str, Any]:
    scan = manifest.get("scan") if isinstance(manifest.get("scan"), Mapping) else {}
    outcome = scan.get("outcome") if isinstance(scan.get("outcome"), Mapping) else {}
    store = (
        manifest.get("history_store") if isinstance(manifest.get("history_store"), Mapping) else {}
    )
    return {
        "snapshot_id": snapshot_id,
        "generation": generation,
        "captured_at": manifest.get("captured_at"),
        "top_path": scan.get("root"),
        "outcome": outcome.get("state"),
        "store_id": store.get("store_id"),
        "manifest_file": manifest_file,
    }


def _collect_manifest_object_refs(manifest: Mapping[str, Any]) -> set[tuple[str, str]]:
    refs: set[tuple[str, str]] = set()

    def add_id(repo_key: str, value: Any) -> None:
        if isinstance(value, Mapping):
            raw = value.get("value")
            if isinstance(raw, str) and raw:
                refs.add((repo_key, raw))
        elif isinstance(value, str) and value:
            refs.add((repo_key, value))

    for repo in manifest.get("repositories", ()):
        if not isinstance(repo, Mapping):
            continue
        repo_key = str(repo.get("repository_key") or "")
        if not repo_key:
            continue
        for item in repo.get("roots", ()):
            add_id(repo_key, item)
        for ws in repo.get("workspaces", ()):
            if not isinstance(ws, Mapping):
                continue
            add_id(repo_key, ws.get("head"))
            current = ws.get("current")
            if isinstance(current, Mapping):
                add_id(repo_key, current.get("object_id"))
            for parent in ws.get("parents", ()):
                add_id(repo_key, parent)
        for collection_name in ("refs", "bookmarks"):
            for item in repo.get(collection_name, ()):
                if not isinstance(item, Mapping):
                    continue
                add_id(repo_key, item.get("object_id"))
                add_id(repo_key, item.get("peeled_object_id"))
                for field in ("targets", "removed_targets", "added_targets"):
                    for target in item.get(field, ()):
                        add_id(repo_key, target)
        graph = repo.get("change_graph")
        if isinstance(graph, Mapping):
            for head in graph.get("visible_heads", ()):
                if isinstance(head, Mapping):
                    add_id(repo_key, head.get("object_id"))
            for change in graph.get("changes", ()):
                if not isinstance(change, Mapping):
                    continue
                for version in change.get("versions", ()):
                    if not isinstance(version, Mapping):
                        continue
                    add_id(repo_key, version.get("object_id"))
                    for parent in version.get("parents", ()):
                        if isinstance(parent, Mapping):
                            add_id(repo_key, parent.get("object_id"))
    return refs


@dataclass(frozen=True)
class LedgerStatus:
    state: str
    store_id: str | None
    writer_id: str | None
    generation: int | None
    degraded_components: tuple[str, ...] = ()


class HistoryLedger:
    """A single-writer local store for observed repository history."""

    _MANIFEST = "manifest.json"
    _REPOSITORIES = "repositories.json"
    _OBJECTS = "objects.json"
    _GENERATIONS = "generations.json"
    _SNAPSHOTS = "snapshots.json"
    _SNAPSHOTS_DIR = "snapshots"
    _ARCHIVE_DIR = "archive"
    _TEMPORAL = "temporal-facts.json"

    def __init__(self, paths: StatePaths, manifest: dict[str, Any], degraded: tuple[str, ...] = ()):
        self.paths = paths
        self.root = paths.state_root
        self._manifest = manifest
        self._degraded = degraded
        self._objects_cache: dict[str, dict[str, Any]] | None = None

    @classmethod
    def create(
        cls,
        state_root: str | os.PathLike[str] | None = None,
        *,
        writer_id: str | None = None,
        config_root: str | os.PathLike[str] | None = None,
        cache_root: str | os.PathLike[str] | None = None,
    ) -> HistoryLedger:
        paths = resolve_paths(state_root, config_root=config_root, cache_root=cache_root)
        paths.state_root.mkdir(parents=True, exist_ok=True)
        manifest = {
            "store_id": f"ledger-{uuid.uuid4().hex}",
            "writer_id": writer_id or f"writer-{uuid.uuid4().hex}",
            "writer_policy": "single_writer",
            "placement": "machine_local",
            "retention": "bounded",
            "retain_generations": DEFAULT_RETAIN_GENERATIONS,
            "generation": 0,
        }
        _atomic_write(paths.state_root / cls._MANIFEST, manifest)
        for name, value in (
            (cls._REPOSITORIES, {}),
            (cls._OBJECTS, {}),
            (cls._GENERATIONS, []),
            (cls._SNAPSHOTS, []),
        ):
            _atomic_write(paths.state_root / name, value)
        return cls(paths, manifest)

    @classmethod
    def open(
        cls,
        state_root: str | os.PathLike[str] | None = None,
        *,
        config_root: str | os.PathLike[str] | None = None,
        cache_root: str | os.PathLike[str] | None = None,
        verify_components: bool = True,
    ) -> HistoryLedger:
        paths = resolve_paths(state_root, config_root=config_root, cache_root=cache_root)
        manifest = _read_checked(paths.state_root / cls._MANIFEST)
        if not isinstance(manifest, dict) or not isinstance(manifest.get("store_id"), str):
            raise LedgerCorruptError("invalid ledger manifest")
        if manifest.get("writer_policy") != "single_writer":
            raise LedgerCorruptError("unsupported writer policy")
        degraded = []
        if verify_components:
            for name in (cls._REPOSITORIES, cls._OBJECTS, cls._GENERATIONS, cls._SNAPSHOTS):
                try:
                    _read_checked(paths.state_root / name)
                except LedgerCorruptError:
                    degraded.append(name)
        return cls(paths, manifest, tuple(degraded))

    @property
    def store_id(self) -> str:
        return self._manifest["store_id"]

    @property
    def writer_id(self) -> str:
        return self._manifest["writer_id"]

    @property
    def generation(self) -> int:
        return int(self._manifest["generation"])

    def status(self) -> LedgerStatus:
        return LedgerStatus(
            "degraded" if self._degraded else "ok",
            self.store_id,
            self.writer_id,
            self.generation,
            self._degraded,
        )

    def _require_writer(self, writer_id: str | None) -> None:
        if writer_id != self.writer_id:
            raise WriterMismatchError("only the enrolled writer may mutate this ledger")

    def _require_healthy(self, component: str | None = None) -> None:
        if component and component in self._degraded:
            raise LedgerCorruptError(f"ledger component is degraded: {component}")
        if "manifest.json" in self._degraded:
            raise LedgerCorruptError("ledger manifest is degraded")

    def _load(self, filename: str) -> Any:
        try:
            return _read_checked(self.root / filename)
        except LedgerCorruptError:
            if filename not in self._degraded:
                self._degraded = (*self._degraded, filename)
            raise

    def repository_key(self, continuity_key: str, *, writer_id: str | None = None) -> str:
        """Return or assign a key local to this ledger."""
        self._require_writer(writer_id)
        self._require_healthy(self._REPOSITORIES)
        if not continuity_key:
            raise ContractError("continuity_key must be non-empty")
        repositories = self._load(self._REPOSITORIES)
        if not isinstance(repositories, dict):
            raise LedgerCorruptError("invalid repository registry")
        if continuity_key in repositories:
            return repositories[continuity_key]
        key = f"repo-{len(repositories) + 1:04d}"
        repositories[continuity_key] = key
        _atomic_write(self.root / self._REPOSITORIES, repositories)
        return key

    def append_objects(
        self, objects: list[dict[str, Any]], *, writer_id: str | None = None
    ) -> tuple[str, ...]:
        """Insert immutable object records, returning newly inserted keys."""
        self._require_writer(writer_id)
        self._require_healthy(self._OBJECTS)
        current = self.read_objects()
        inserted = []
        for record in objects:
            if not isinstance(record, dict):
                raise ContractError("history object must be an object")
            for field in ("repository_key", "kind", "object_id"):
                if not record.get(field):
                    raise ContractError(f"history object missing {field}")
            object_id = record["object_id"]
            if (
                not isinstance(object_id, dict)
                or not object_id.get("algorithm")
                or not object_id.get("value")
            ):
                raise ContractError("history object object_id must be an ID object")
            key = ":".join(
                (
                    record["repository_key"],
                    record["kind"],
                    object_id["algorithm"],
                    object_id["value"],
                )
            )
            if key not in current:
                current[key] = json.loads(json.dumps(record, sort_keys=True))
                inserted.append(key)
        if inserted:
            _atomic_write(self.root / self._OBJECTS, current)
        self._objects_cache = current
        return tuple(inserted)

    def commit_generation(self, *, writer_id: str | None = None) -> int:
        self._require_writer(writer_id)
        self._require_healthy(self._GENERATIONS)
        generations = self._load(self._GENERATIONS)
        if not isinstance(generations, list):
            raise LedgerCorruptError("invalid generation ledger")
        next_generation = self.generation + 1
        generations.append(
            {"generation": next_generation, "object_count": len(self.read_objects())}
        )
        _atomic_write(self.root / self._GENERATIONS, generations)
        self._manifest["generation"] = next_generation
        _atomic_write(self.root / self._MANIFEST, self._manifest)
        return next_generation

    def record_snapshot(
        self,
        snapshot_id: str,
        generation: int,
        *,
        manifest: dict[str, Any] | None = None,
        writer_id: str | None = None,
    ) -> None:
        self._require_writer(writer_id)
        self._require_healthy(self._SNAPSHOTS)
        if not snapshot_id or generation < 0:
            raise ContractError("snapshot_id and generation are required")
        snapshots = self.read_snapshot_index()
        if generation > self.generation:
            raise ContractError("snapshot generation cannot exceed ledger generation")
        if not any(item.get("snapshot_id") == snapshot_id for item in snapshots):
            if manifest is not None:
                canonical = json.loads(json.dumps(manifest, sort_keys=True))
                rel_path = f"{self._SNAPSHOTS_DIR}/{snapshot_id}.json.gz"
                _atomic_write_gzip(self.root / rel_path, canonical)
                entry = _snapshot_index_entry(snapshot_id, generation, canonical, rel_path)
            else:
                entry = {"snapshot_id": snapshot_id, "generation": generation}
            snapshots.append(entry)
            _atomic_write(self.root / self._SNAPSHOTS, snapshots)

    def read_objects(self) -> dict[str, dict[str, Any]]:
        """Read immutable objects; corruption is reported and never repaired."""
        if self._objects_cache is not None:
            return self._objects_cache
        value = self._load(self._OBJECTS)
        if not isinstance(value, dict):
            raise LedgerCorruptError("invalid object ledger")
        self._objects_cache = value
        return value

    def read_snapshot_index(self) -> list[dict[str, Any]]:
        """Read the lightweight retained-snapshot index without loading payloads."""
        value = self._load(self._SNAPSHOTS)
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            raise LedgerCorruptError("invalid snapshot index")
        return value

    def _entry_manifest(self, entry: Mapping[str, Any]) -> dict[str, Any] | None:
        if isinstance(entry.get("manifest"), dict):
            return entry["manifest"]
        manifest_file = entry.get("manifest_file")
        if isinstance(manifest_file, str) and manifest_file:
            value = _read_checked_gzip(self.root / manifest_file)
            if not isinstance(value, dict):
                raise LedgerCorruptError(f"invalid snapshot manifest: {manifest_file}")
            return value
        return None

    def read_snapshot_manifest(self, snapshot_id: str) -> dict[str, Any] | None:
        """Load one retained snapshot manifest by ID without hydrating the full index."""
        for entry in self.read_snapshot_index():
            if entry.get("snapshot_id") == snapshot_id:
                return self._entry_manifest(entry)
        return None

    def read_snapshots(self) -> list[dict[str, Any]]:
        """Read the retained-snapshot index with manifests hydrated."""
        hydrated = []
        for entry in self.read_snapshot_index():
            manifest = self._entry_manifest(entry)
            if manifest is not None and "manifest" not in entry:
                hydrated.append({**entry, "manifest": manifest})
            else:
                hydrated.append(dict(entry))
        return hydrated

    def read_snapshot_envelopes(self) -> list[SnapshotDocument]:
        """Read and validate all retained manifests without rewriting the index."""
        documents = []
        for entry in self.read_snapshots():
            manifest = entry.get("manifest")
            if manifest is None:
                continue
            try:
                documents.append(parse_snapshot(manifest))
            except ContractError as exc:
                raise LedgerCorruptError("invalid retained snapshot manifest") from exc
        return documents

    def migrate_snapshots(self, *, writer_id: str | None = None) -> dict[str, Any]:
        """Split legacy inline snapshot manifests into per-snapshot gzipped files."""
        self._require_writer(writer_id)
        self._require_healthy(self._SNAPSHOTS)
        entries = self.read_snapshot_index()
        inline_count = sum(1 for item in entries if isinstance(item.get("manifest"), dict))
        if not inline_count:
            return {"migrated": 0, "total_snapshots": len(entries), "backup": None}
        backup = self.root / f"{self._SNAPSHOTS}.bak"
        if not backup.exists():
            shutil.copy2(self.root / self._SNAPSHOTS, backup)
        updated: list[dict[str, Any]] = []
        for entry in entries:
            manifest = entry.get("manifest")
            if isinstance(manifest, dict):
                snapshot_id = str(entry["snapshot_id"])
                generation = int(entry.get("generation", 0))
                rel_path = f"{self._SNAPSHOTS_DIR}/{snapshot_id}.json.gz"
                _atomic_write_gzip(self.root / rel_path, manifest)
                updated.append(_snapshot_index_entry(snapshot_id, generation, manifest, rel_path))
            else:
                updated.append(dict(entry))
        _atomic_write(self.root / self._SNAPSHOTS, updated)
        self._manifest["retention"] = "bounded"
        self._manifest.setdefault("retain_generations", DEFAULT_RETAIN_GENERATIONS)
        _atomic_write(self.root / self._MANIFEST, self._manifest)
        return {
            "migrated": inline_count,
            "total_snapshots": len(updated),
            "backup": str(backup),
        }

    def prune(
        self,
        *,
        retain: int = DEFAULT_RETAIN_GENERATIONS,
        writer_id: str | None = None,
    ) -> dict[str, Any]:
        """Roll snapshots beyond the hot window into archive/ and sweep dead objects."""
        self._require_writer(writer_id)
        self._require_healthy(self._SNAPSHOTS)
        self._require_healthy(self._OBJECTS)
        if retain < 1:
            raise ContractError("retain must be at least 1")
        entries = self.read_snapshot_index()
        ordered = sorted(
            entries,
            key=lambda item: (
                int(item.get("generation", -1)),
                str(item.get("captured_at") or ""),
                str(item.get("snapshot_id") or ""),
            ),
        )
        rolled_off = ordered[:-retain] if len(ordered) > retain else []
        kept = ordered[-retain:]
        archive_dir = self.root / self._ARCHIVE_DIR
        if rolled_off:
            archive_dir.mkdir(parents=True, exist_ok=True)
            for entry in rolled_off:
                manifest_file = entry.get("manifest_file")
                if isinstance(manifest_file, str) and manifest_file:
                    source = self.root / manifest_file
                    if source.exists():
                        os.replace(source, archive_dir / source.name)
                elif isinstance(entry.get("manifest"), dict):
                    snapshot_id = str(entry["snapshot_id"])
                    _atomic_write_gzip(archive_dir / f"{snapshot_id}.json.gz", entry["manifest"])
            _atomic_write(self.root / self._SNAPSHOTS, kept)

        # Mark-and-sweep objects.json against objects reachable from kept manifests.
        objects = self.read_objects()
        seeds: set[tuple[str, str]] = set()
        for entry in kept:
            manifest = self._entry_manifest(entry)
            if manifest is not None:
                seeds.update(_collect_manifest_object_refs(manifest))

        by_repo_id: dict[tuple[str, str], list[str]] = {}
        for key, record in objects.items():
            repo_key = str(record.get("repository_key") or "")
            obj_id = record.get("object_id")
            obj_val = obj_id.get("value") if isinstance(obj_id, Mapping) else None
            if repo_key and isinstance(obj_val, str) and obj_val:
                by_repo_id.setdefault((repo_key, obj_val), []).append(key)

        reachable_keys: set[str] = set()
        pending = list(seeds)
        visited_refs: set[tuple[str, str]] = set(seeds)
        while pending:
            ref = pending.pop()
            for key in by_repo_id.get(ref, ()):
                reachable_keys.add(key)
                record = objects[key]
                repo_key = str(record.get("repository_key") or "")
                for parent in record.get("parents", ()):
                    parent_val = parent.get("value") if isinstance(parent, Mapping) else None
                    if isinstance(parent_val, str) and parent_val:
                        parent_ref = (repo_key, parent_val)
                        if parent_ref not in visited_refs:
                            visited_refs.add(parent_ref)
                            pending.append(parent_ref)

        pruned_objects = len(objects) - len(reachable_keys)
        if pruned_objects > 0:
            retained_objects = {key: objects[key] for key in sorted(reachable_keys)}
            _atomic_write(self.root / self._OBJECTS, retained_objects)
            self._objects_cache = retained_objects
        else:
            retained_objects = objects

        self._manifest["retention"] = "bounded"
        self._manifest["retain_generations"] = retain
        _atomic_write(self.root / self._MANIFEST, self._manifest)
        return {
            "retained_snapshots": len(kept),
            "archived_snapshots": len(rolled_off),
            "retained_objects": len(retained_objects),
            "pruned_objects": pruned_objects,
        }

    def rebuild_temporal_index(
        self, *, progress: Callable[[str], None] | None = None
    ) -> dict[str, Any]:
        """Replace the disposable temporal projection from authoritative observations."""
        index = TemporalIndexBuilder().build(
            self.read_snapshots(),
            objects=self.read_objects(),
            store_id=self.store_id,
            progress=progress,
        )
        index["source_generation"] = self.generation
        _atomic_write(self.root / self._TEMPORAL, index)
        return index

    def read_temporal_index(
        self, *, progress: Callable[[str], None] | None = None
    ) -> dict[str, Any]:
        """Read a current derived index, rebuilding missing, corrupt, or stale data."""
        try:
            value = _read_checked(self.root / self._TEMPORAL)
            if (
                not isinstance(value, dict)
                or value.get("schema") != TEMPORAL_SCHEMA
                or value.get("schema_version") != TEMPORAL_SCHEMA_VERSION
                or value.get("store_id") != self.store_id
                or value.get("source_generation") != self.generation
            ):
                raise LedgerCorruptError("invalid temporal fact index")
            return value
        except LedgerCorruptError:
            return self.rebuild_temporal_index(progress=progress)


__all__ = [
    "DEFAULT_RETAIN_GENERATIONS",
    "HistoryLedger",
    "LedgerCorruptError",
    "LedgerError",
    "LedgerStatus",
    "StatePaths",
    "WriterMismatchError",
    "resolve_paths",
]
