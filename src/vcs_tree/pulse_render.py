"""Human and machine renderers for the recurring movement pulse."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any


def render_json(document: Mapping[str, Any]) -> str:
    return json.dumps(document, indent=2, sort_keys=True)


def render_summary(document: Mapping[str, Any]) -> str:
    target = document.get("target_snapshot", {})
    scope = document.get("scope", {}).get("root", ".")
    outcome = document.get("outcome", {}).get("state", "unknown")
    comparison = document.get("comparison", {})
    if comparison.get("state") == "baseline_created":
        lines = [
            f"pulse {scope}: baseline generation {target.get('generation')} captured ({outcome})"
        ]
        lines.append("no comparable prior snapshot; no movement comparison was made")
    else:
        lines = [
            f"pulse {scope}: generation {comparison.get('source_generation')} -> "
            f"{target.get('generation')} ({outcome})"
        ]
        repositories = document.get("repositories", ())
        for repository in repositories:
            events = [
                event
                for event in repository.get("events", ())
                if event.get("event") != "comparison_incomplete"
            ]
            if not events:
                continue
            lines.append(f"{repository.get('path')} [{repository.get('mode') or 'unknown'}]")
            groups = repository.get("movement_groups", ())
            if groups:
                for group in groups:
                    label = group.get("change_id") or group.get("group_key")
                    descriptions = group.get("descriptions", ())
                    summary = descriptions[0].get("summary") if descriptions else None
                    suffix = f": {summary}" if summary else ""
                    lines.append(f"  {label}{suffix}")
                    event_labels = []
                    for event in group.get("events", ()):
                        details = event.get("details", {})
                        state = details.get("state") if isinstance(details, Mapping) else None
                        event_labels.append(
                            f"{event.get('event')} ({state})" if state else str(event.get("event"))
                        )
                    if event_labels:
                        lines.append(f"    events: {', '.join(event_labels)}")
                    versions = group.get("new_versions", ())
                    if versions:
                        lines.append(f"    versions: {', '.join(versions)}")
                    for task_event in group.get("task_path_events", ()):
                        task_path = task_event.get("new_path") or task_event.get("old_path")
                        lines.append(f"    task path: {task_event.get('event')} {task_path}")
            else:
                for event in events:
                    details = event.get("details", {})
                    suffix = (
                        f" ({details['state']})"
                        if isinstance(details, Mapping) and details.get("state")
                        else ""
                    )
                    lines.append(f"  {event.get('event')}{suffix}")
                for task_event in repository.get("task_path_events", ()):
                    task_path = task_event.get("new_path") or task_event.get("old_path")
                    lines.append(f"  task path: {task_event.get('event')} {task_path}")
        summary = document.get("summary", {})
        noops = summary.get("no_op_repositories", 0)
        if noops:
            lines.append(f"{noops} repositories with no observed movement")
    summary = document.get("summary", {})
    lines.append(
        f"warnings: {summary.get('new_warnings', 0)} new, "
        f"{summary.get('persistent_warnings', 0)} persistent, "
        f"{summary.get('recovered_warnings', 0)} recovered"
    )
    lines.extend(_render_warning_lines(document))
    if summary.get("informational_boundaries", 0):
        lines.append(f"boundaries: {summary['informational_boundaries']} shallow")
    return "\n".join(lines)


def _render_warning_lines(document: Mapping[str, Any], *, limit: int = 20) -> list[str]:
    repo_paths = {
        repo.get("repository_key"): repo.get("path")
        for repo in document.get("repositories", ())
        if isinstance(repo, Mapping) and repo.get("repository_key") and repo.get("path")
    }
    actionable = [
        item
        for item in document.get("warnings", ())
        if isinstance(item, Mapping) and item.get("category") != "informational"
    ]
    lines: list[str] = []
    for item in actionable[:limit]:
        lifecycle = item.get("lifecycle", "warning")
        repo_key = item.get("repository_key")
        target = repo_paths.get(repo_key) or repo_key or item.get("warning_key", "unknown")
        component = item.get("component")
        kind = item.get("kind")
        stage = item.get("stage")
        if component and kind:
            label = f"{component}/{kind}"
            if stage and stage not in {component, kind, "-"}:
                label = f"{label} ({stage})"
        else:
            label = str(item.get("warning_key", "warning"))
        detail = ""
        object_ids = item.get("object_ids")
        message = item.get("message")
        if object_ids:
            ids = ", ".join(str(value) for value in object_ids[:3])
            suffix = f" (+{len(object_ids) - 3} more)" if len(object_ids) > 3 else ""
            detail = f" — object_ids: {ids}{suffix}"
        elif message:
            first_line = str(message).splitlines()[0]
            if len(first_line) > 120:
                first_line = first_line[:117] + "..."
            detail = f" — {first_line}"
        lines.append(f"  [{lifecycle}] {target}: {label}{detail}")
    remaining = len(actionable) - limit
    if remaining > 0:
        lines.append(f"  ... and {remaining} more warning(s)")
    return lines


def render_audit(document: Mapping[str, Any]) -> str:
    lines = [render_summary(document), "", "audit:"]
    for repository in document.get("repositories", ()):
        lines.append(json.dumps(repository, sort_keys=True))
    if document.get("warnings"):
        lines.append("warnings:")
        lines.extend(json.dumps(item, sort_keys=True) for item in document["warnings"])
    return "\n".join(lines)


def render(document: Mapping[str, Any], format_name: str) -> str:
    if format_name == "json":
        return render_json(document)
    if format_name == "audit":
        return render_audit(document)
    return render_summary(document)


__all__ = ["render", "render_audit", "render_json", "render_summary"]
