"""Read-only orchestration for recurring movement pulses."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .delta import HistoryDeltaCalculator
from .enrichment import EnrichmentResult, PulseEnricher
from .ledger import HistoryLedger
from .models import (
    CollectionOutcome,
    CollectionState,
    ContractError,
    PulseEnvelope,
    SnapshotEnvelope,
)
from .pulse_semantics import classify_task_paths, classify_warning_lifecycles
from .snapshot import SnapshotCollector


class PulseSelectionError(ContractError):
    """Raised when an explicit or automatic pulse source is not comparable."""

    def __init__(self, reason: str, message: str | None = None):
        self.reason = reason
        super().__init__(message or reason)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _root(manifest: Mapping[str, Any] | SnapshotEnvelope) -> str:
    scan = manifest.scan if isinstance(manifest, SnapshotEnvelope) else manifest.get("scan", {})
    value = scan.get("root")
    return str(Path(value).resolve()) if isinstance(value, str) else ""


def _entry_manifest(entry: Mapping[str, Any]) -> SnapshotEnvelope:
    manifest = entry.get("manifest")
    try:
        return SnapshotEnvelope.from_dict(manifest)
    except ContractError as exc:
        raise PulseSelectionError("unsupported_schema", str(exc)) from exc


class PulseOrchestrator:
    """Capture one target and compare it with one pre-capture source."""

    def __init__(
        self,
        ledger: HistoryLedger,
        *,
        collector_factory: Callable[[HistoryLedger], SnapshotCollector] = SnapshotCollector,
        delta_factory: Callable[[HistoryLedger], HistoryDeltaCalculator] = HistoryDeltaCalculator,
        enricher_factory: Callable[[HistoryLedger], PulseEnricher] = PulseEnricher,
        clock: Callable[[], str] = _now,
        pulse_id_factory: Callable[[str], str] | None = None,
    ):
        self.ledger = ledger
        self.collector_factory = collector_factory
        self.delta_factory = delta_factory
        self.enricher_factory = enricher_factory
        self.clock = clock
        self.pulse_id_factory = pulse_id_factory or (lambda snapshot_id: f"pulse-{snapshot_id}")

    def run(self, path: str | Path, *, from_snapshot: str | None = None) -> PulseEnvelope:
        scope = str(Path(path).resolve())
        entries = self._index_entries()
        source, selection = self._select(entries, scope, from_snapshot)
        target_result = self.collector_factory(self.ledger).collect(scope)
        target = target_result.envelope
        if source is None:
            return self._baseline(target)
        if source.history_store.generation >= target.history_store.generation:
            raise PulseSelectionError("source_not_earlier")
        delta = self.delta_factory(self.ledger).calculate(source, target)
        try:
            enrichment = self.enricher_factory(self.ledger).enrich(delta)
        except AttributeError:
            enrichment = EnrichmentResult(
                tuple(delta.repository_deltas), CollectionOutcome(CollectionState.COMPLETE)
            )
        return self._selected(source, target, delta, enrichment, selection)

    def _index_entries(self) -> list[Mapping[str, Any]]:
        if hasattr(self.ledger, "read_snapshot_index"):
            return self.ledger.read_snapshot_index()
        return self.ledger.read_snapshots()

    def _load_manifest(self, entry: Mapping[str, Any]) -> SnapshotEnvelope:
        if isinstance(entry.get("manifest"), Mapping):
            return _entry_manifest(entry)
        snapshot_id = entry.get("snapshot_id")
        if (
            isinstance(snapshot_id, str)
            and snapshot_id
            and hasattr(self.ledger, "read_snapshot_manifest")
        ):
            manifest = self.ledger.read_snapshot_manifest(snapshot_id)
            if isinstance(manifest, Mapping):
                return _entry_manifest({"manifest": manifest})
        raise PulseSelectionError("snapshot_not_found", "snapshot has no retained manifest")

    def _is_candidate_entry(self, entry: Mapping[str, Any], scope: str) -> bool:
        if isinstance(entry.get("manifest"), Mapping):
            try:
                manifest = _entry_manifest(entry)
            except PulseSelectionError:
                return False
            return (
                manifest.history_store.store_id == self.ledger.store_id and _root(manifest) == scope
            )
        if not entry.get("manifest_file"):
            return False
        store_id = entry.get("store_id")
        top_path = entry.get("top_path")
        if store_id != self.ledger.store_id or not isinstance(top_path, str):
            return False
        return str(Path(top_path).resolve()) == scope

    def _select(
        self,
        entries: list[Mapping[str, Any]],
        scope: str,
        requested: str | None,
    ) -> tuple[SnapshotEnvelope | None, str]:
        if requested is not None:
            entry = next((item for item in entries if item.get("snapshot_id") == requested), None)
            if entry is None:
                raise PulseSelectionError("snapshot_not_found")
            manifest = self._load_manifest(entry)
            if manifest.history_store.store_id != self.ledger.store_id:
                raise PulseSelectionError("store_mismatch")
            if _root(manifest) != scope:
                raise PulseSelectionError("scope_mismatch")
            if manifest.history_store.generation > self.ledger.generation:
                raise PulseSelectionError("source_not_earlier")
            return manifest, "explicit"
        candidates = [entry for entry in entries if self._is_candidate_entry(entry, scope)]
        if not candidates:
            return None, "none"
        chosen = max(
            candidates,
            key=lambda item: (
                int(item.get("generation", -1)),
                str(
                    item.get("captured_at")
                    or (
                        item["manifest"].get("captured_at")
                        if isinstance(item.get("manifest"), Mapping)
                        else ""
                    )
                    or ""
                ),
                str(item.get("snapshot_id") or ""),
            ),
        )
        return self._load_manifest(chosen), "automatic"

    def _baseline(self, target: SnapshotEnvelope) -> PulseEnvelope:
        outcome = _scan_outcome(target)
        return PulseEnvelope(
            self.pulse_id_factory(target.snapshot_id),
            self.clock(),
            {"root": target.scan.get("root")},
            _target_info(target),
            {"state": "baseline_created", "selection": "none"},
            outcome,
            {"state": "baseline", "repository_count": len(target.repositories)},
            tuple(_pulse_repository(item, ()) for item in target.repositories),
            (),
            _summary(len(target.repositories), 0, 0, 0),
        )

    def _selected(
        self,
        source: SnapshotEnvelope,
        target: SnapshotEnvelope,
        delta: Any,
        enrichment: Any,
        selection: str,
    ) -> PulseEnvelope:
        source_warnings = _snapshot_warnings(source)
        target_warnings = _snapshot_warnings(target)
        comparison_warnings = _delta_warnings(delta)
        enrichment_warnings = tuple(
            {**warning, "repository_key": "@scan", "component": "enrichment"}
            for warning in enrichment.warnings
        )
        lifecycle = classify_warning_lifecycles(
            source_warnings,
            target_warnings,
            (*comparison_warnings, *enrichment_warnings),
        )
        enriched_by_key = {
            str(item.get("repository_key")): item for item in enrichment.repositories
        }
        repositories = tuple(
            sorted(
                (
                    _pulse_repository(
                        enriched_by_key.get(str(item.get("repository_key")), item),
                        item.get("events", ()),
                        lifecycle,
                    )
                    for item in delta.repository_deltas
                ),
                key=lambda item: (str(item.get("path", "")), str(item.get("repository_key", ""))),
            )
        )
        movement_count = sum(
            any(event.get("event") != "comparison_incomplete" for event in item["events"])
            for item in repositories
        )
        outcome = _combine_outcomes(target, delta.outcome, enrichment.outcome)
        movement_state = (
            "observed"
            if movement_count
            else ("unknown" if outcome.state is CollectionState.PARTIAL else "empty")
        )
        return PulseEnvelope(
            self.pulse_id_factory(target.snapshot_id),
            self.clock(),
            {"root": target.scan.get("root")},
            _target_info(target),
            {
                "state": "selected",
                "selection": selection,
                "source_snapshot_id": source.snapshot_id,
                "source_generation": source.history_store.generation,
            },
            outcome,
            {"state": movement_state, "repository_count": movement_count},
            repositories,
            lifecycle,
            _summary(
                len(repositories),
                movement_count,
                sum(
                    not any(
                        event.get("event") != "comparison_incomplete" for event in item["events"]
                    )
                    for item in repositories
                ),
                sum(len(item["task_path_events"]) for item in repositories),
                lifecycle,
            ),
        )


def _target_info(target: SnapshotEnvelope) -> dict[str, Any]:
    return {
        "snapshot_id": target.snapshot_id,
        "generation": target.history_store.generation,
        "captured_at": target.captured_at,
    }


def _scan_outcome(target: SnapshotEnvelope) -> CollectionOutcome:
    raw = target.scan.get("outcome", {"state": "complete", "errors": []})
    return CollectionOutcome.from_dict(raw)


def _combine_outcomes(
    target: SnapshotEnvelope, delta: CollectionOutcome, enrichment: CollectionOutcome | None = None
) -> CollectionOutcome:
    scan = _scan_outcome(target)
    outcomes = (scan, delta, enrichment) if enrichment is not None else (scan, delta)
    if any(item.state is CollectionState.ERROR for item in outcomes):
        return CollectionOutcome(
            CollectionState.ERROR, tuple(error for item in outcomes for error in item.errors)
        )
    if any(item.state is CollectionState.PARTIAL for item in outcomes):
        return CollectionOutcome(
            CollectionState.PARTIAL, tuple(error for item in outcomes for error in item.errors)
        )
    return CollectionOutcome(CollectionState.COMPLETE)


def _pulse_repository(
    repository: Mapping[str, Any],
    events: Iterable[Mapping[str, Any]],
    warnings: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    path = repository.get("path")
    if path is None:
        locations = repository.get("locations", ())
        if locations and isinstance(locations[0], Mapping):
            path = locations[0].get("relative_path", locations[0].get("path"))
    path_evidence = list(repository.get("path_evidence", ()))
    task_events = list(classify_task_paths(path_evidence))
    warning_items = [
        item
        for item in warnings
        if item.get("repository_key") in {None, repository.get("repository_key")}
    ]
    event_items = list(events)
    return {
        "repository_key": repository.get("repository_key"),
        "path": path,
        "mode": repository.get("mode"),
        "workspace_family": repository.get("workspace_family"),
        "events": event_items,
        "descriptions": list(repository.get("descriptions", ())),
        "path_evidence": path_evidence,
        "task_path_events": task_events,
        "warning_keys": sorted(item["warning_key"] for item in warning_items),
        "movement_groups": _movement_groups(
            repository, event_items, list(repository.get("descriptions", ())), path_evidence
        ),
    }


def _movement_groups(
    repository: Mapping[str, Any],
    events: list[Mapping[str, Any]],
    descriptions: list[Mapping[str, Any]],
    path_evidence: list[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Build a compact, deterministic view without replacing native evidence."""

    def value_id(value: Any) -> str:
        return str(value.get("value", "")) if isinstance(value, Mapping) else str(value or "")

    description_by_id = {
        value_id(item.get("object_id")): item
        for item in descriptions
        if isinstance(item, Mapping) and value_id(item.get("object_id"))
    }
    paths_by_id: dict[str, list[Mapping[str, Any]]] = {}
    for group in path_evidence:
        object_id = group.get("object_id") if isinstance(group, Mapping) else None
        object_id = object_id.get("value", "") if isinstance(object_id, Mapping) else object_id
        if object_id:
            paths_by_id.setdefault(str(object_id), []).append(group)

    groups: dict[str, dict[str, Any]] = {}
    for event in events:
        if not isinstance(event, Mapping) or event.get("event") == "comparison_incomplete":
            continue
        details = event.get("details", {})
        if not isinstance(details, Mapping):
            details = {}
        change_id = details.get("change_id")
        object_ids = list(details.get("new_visible_commits", ())) + list(
            details.get("old_visible_commits", ())
        )
        object_ids.extend(
            value
            for value in (
                details.get("object_id"),
                details.get("old_object_id"),
                details.get("new_object_id"),
            )
            if value
        )
        object_ids = sorted(
            {
                str(value.get("value", "")) if isinstance(value, Mapping) else str(value)
                for value in object_ids
                if value
            }
        )
        key = (
            f"change:{change_id}"
            if change_id
            else f"event:{event.get('event_key', event.get('event', 'unknown'))}"
        )
        group = groups.setdefault(
            key,
            {
                "group_key": key,
                "change_id": change_id,
                "events": [],
                "event_keys": [],
                "old_versions": [],
                "new_versions": [],
                "descriptions": [],
                "path_evidence": [],
                "task_path_events": [],
                "publication_hints": [],
                "uncertainty": [],
                "completeness": "complete",
            },
        )
        group["events"].append(dict(event))
        group["event_keys"].append(event.get("event_key", event.get("event")))
        for field, target in (
            ("old_visible_commits", "old_versions"),
            ("new_visible_commits", "new_versions"),
        ):
            group[target].extend(
                str(value.get("value", "")) if isinstance(value, Mapping) else str(value)
                for value in details.get(field, ())
                if value
            )
        for object_id in object_ids:
            if (
                object_id in description_by_id
                and description_by_id[object_id] not in group["descriptions"]
            ):
                group["descriptions"].append(description_by_id[object_id])
            for evidence in paths_by_id.get(object_id, ()):
                if evidence not in group["path_evidence"]:
                    group["path_evidence"].append(evidence)
        if event.get("certainty") == "indeterminate":
            group["uncertainty"].append(event.get("event"))
            group["completeness"] = "partial"
        if event.get("event", "").startswith(("ref_", "bookmark_", "tag_")):
            group["publication_hints"].append(dict(details))

    for group in groups.values():
        group["old_versions"] = sorted(set(group["old_versions"]))
        group["new_versions"] = sorted(set(group["new_versions"]))
        group["event_keys"] = sorted(set(group["event_keys"]))
        group["uncertainty"] = sorted(set(group["uncertainty"]))
        group["events"] = sorted(
            group["events"], key=lambda item: str(item.get("event_key", item.get("event", "")))
        )
        group["descriptions"] = sorted(
            group["descriptions"], key=lambda item: value_id(item.get("object_id"))
        )
        group["path_evidence"] = sorted(
            group["path_evidence"],
            key=lambda item: (str(item.get("object_id", "")), str(item.get("parent_id", ""))),
        )
        group["task_path_events"] = list(classify_task_paths(group["path_evidence"]))
        if not group["descriptions"] or any(
            not item.get("paths") for item in group["path_evidence"]
        ):
            # Missing enrichment is represented by the repository outcome/warnings;
            # this marker only says what this group itself contains.
            group["completeness"] = "partial" if group["uncertainty"] else "complete"
    return sorted(groups.values(), key=lambda item: str(item["group_key"]))


def _is_informational(item: Mapping[str, Any]) -> bool:
    return item.get("category") == "informational"


def _summary(
    observed: int,
    movement: int,
    no_ops: int,
    task_events: int,
    warnings: Iterable[Mapping[str, Any]] = (),
) -> dict[str, int]:
    warning_items = tuple(warnings)
    return {
        "observed_repositories": observed,
        "movement_repositories": movement,
        "no_op_repositories": no_ops,
        "task_path_events": task_events,
        "new_warnings": sum(
            item.get("lifecycle") == "new" and not _is_informational(item) for item in warning_items
        ),
        "persistent_warnings": sum(
            item.get("lifecycle") == "persistent" and not _is_informational(item)
            for item in warning_items
        ),
        "recovered_warnings": sum(
            item.get("lifecycle") == "recovered" and not _is_informational(item)
            for item in warning_items
        ),
        "informational_boundaries": sum(
            _is_informational(item) and bool(item.get("target_present")) for item in warning_items
        ),
    }


def _snapshot_warnings(snapshot: SnapshotEnvelope) -> tuple[dict[str, Any], ...]:
    warnings = []
    for error in snapshot.scan.get("outcome", {}).get("errors", ()):
        warnings.append(
            {
                "repository_key": "@scan",
                "component": error.get("stage", "scan"),
                "kind": error.get("kind", "scan_error"),
                "stage": error.get("stage", "scan"),
                "affected_event_class": error.get("message") or "-",
                "message": error.get("message"),
            }
        )
    for repository in snapshot.repositories:
        key = repository.get("repository_key")
        for component, outcome in repository.get("collection", {}).items():
            if outcome.get("state") in {"complete", "not_requested"}:
                continue
            for error in outcome.get("errors", ()):
                warnings.append(
                    {
                        "repository_key": key,
                        "component": component,
                        "kind": error.get("kind", "collection_error"),
                        "stage": error.get("stage", component),
                        "affected_event_class": component,
                        "message": error.get("message"),
                    }
                )
        for workspace in repository.get("workspaces", ()):
            working_copy = workspace.get("working_copy")
            refresh = working_copy.get("refresh") if isinstance(working_copy, Mapping) else None
            if not isinstance(refresh, Mapping) or refresh.get("state") != "failed":
                continue
            workspace_key = workspace.get("workspace_key") or "workspace"
            refresh_errors = refresh.get("errors") or (
                {
                    "kind": "refresh_error",
                    "stage": "working_copy.refresh",
                    "message": "working copy refresh failed",
                },
            )
            for error in refresh_errors:
                warnings.append(
                    {
                        "repository_key": key,
                        "component": "working_copy",
                        "kind": error.get("kind", "refresh_error"),
                        "stage": error.get("stage", "working_copy.refresh"),
                        "affected_event_class": str(workspace_key),
                        "message": error.get("message"),
                    }
                )
        boundary = repository.get("history_boundary", {}).get("state", "complete")
        if boundary != "complete":
            warnings.append(
                {
                    "repository_key": key,
                    "component": "history",
                    "kind": "boundary",
                    "stage": boundary,
                    "affected_event_class": "ancestry",
                    "category": "informational" if boundary == "shallow" else "warning",
                }
            )
    return tuple(warnings)


def _delta_warnings(delta: Any) -> tuple[dict[str, Any], ...]:
    warnings = []
    for repository in delta.repository_deltas:
        key = repository.get("repository_key")
        for event in repository.get("events", ()):
            if event.get("event") == "comparison_incomplete":
                details = event.get("details", {})
                warnings.append(
                    {
                        "repository_key": key,
                        "component": details.get("component", "delta"),
                        "kind": "comparison_incomplete",
                        "stage": "delta",
                        "affected_event_class": ",".join(
                            sorted(details.get("suppressed_events", ()))
                        )
                        or "-",
                        "from_state": details.get("from_state"),
                        "to_state": details.get("to_state"),
                    }
                )
    return tuple(warnings)


__all__ = ["PulseOrchestrator", "PulseSelectionError"]
