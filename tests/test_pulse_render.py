from vcs_tree.pulse_render import render, render_audit, render_json, render_summary


def document(baseline=False):
    return {
        "scope": {"root": "/workspace"},
        "outcome": {"state": "partial"},
        "comparison": {
            "state": "baseline_created" if baseline else "selected",
            "source_generation": 1,
        },
        "target_snapshot": {"generation": 2},
        "repositories": [
            {
                "path": "project",
                "mode": "colocated",
                "events": [
                    {"event": "change_versions_changed", "details": {"state": "rewritten"}},
                    {"event": "comparison_incomplete", "details": {}},
                ],
                "task_path_events": [{"event": "task_path_added", "new_path": "tasks/closed/x.md"}],
            },
            {"path": "quiet", "mode": "git", "events": [], "task_path_events": []},
        ],
        "warnings": [{"warning_key": "k", "lifecycle": "new"}],
        "summary": {
            "no_op_repositories": 1,
            "new_warnings": 1,
            "persistent_warnings": 2,
            "recovered_warnings": 3,
        },
    }


def test_summary_is_signal_first_and_baseline_is_explicit():
    summary = render_summary(document())
    assert "change_versions_changed (rewritten)" in summary
    assert "comparison_incomplete" not in summary
    assert "task path: task_path_added" in summary
    assert "1 repositories with no observed movement" in summary
    assert "baseline generation" in render_summary(document(True))


def test_audit_and_json_are_deterministic_and_dispatchable():
    value = document()
    assert render_json(value) == render(value, "json")
    assert '"change_versions_changed"' in render_audit(value)
    assert render(value, "audit").startswith("pulse ")
    assert render(value, "summary") == render_summary(value)


def test_renderers_cover_empty_detail_noop_and_warning_paths():
    value = document()
    value["repositories"][0]["events"].append({"event": "opaque", "details": "raw"})
    value["summary"]["no_op_repositories"] = 0
    value["warnings"] = []
    assert "opaque" in render_summary(value)
    assert "warnings:" in render_audit(value)


def test_summary_renders_compact_movement_groups():
    value = document()
    value["repositories"][0]["movement_groups"] = [
        {
            "group_key": "change:C1",
            "change_id": "C1",
            "descriptions": [{"summary": "rewrite"}],
            "events": [
                {"event": "change_versions_changed", "details": {"state": "rewritten"}},
                {"event": "visible_head_added", "details": {}},
            ],
            "new_versions": ["v2"],
            "task_path_events": [{"event": "task_path_modified", "new_path": "tasks/open/x.md"}],
        },
        {"group_key": "event:opaque", "events": [], "new_versions": []},
    ]
    summary = render_summary(value)
    assert "C1: rewrite" in summary
    assert "versions: v2" in summary
    assert "task path: task_path_modified tasks/open/x.md" in summary


def test_summary_renders_informational_shallow_boundaries():
    value = document()
    value["summary"]["informational_boundaries"] = 3
    summary = render_summary(value)
    assert "boundaries: 3 shallow" in summary


def test_summary_renders_warning_details_and_bounds_overflow():
    from vcs_tree.pulse_render import _render_warning_lines

    long_msg = "x" * 140
    value = document()
    value["repositories"][0]["repository_key"] = "repo-1"
    value["warnings"] = [
        {
            "warning_key": "repo-1|history|boundary|shallow|ancestry",
            "repository_key": "repo-1",
            "component": "history",
            "kind": "boundary",
            "stage": "shallow",
            "category": "informational",
            "lifecycle": "persistent",
        },
        {
            "warning_key": "repo-1|working_copy|command_error|jj.working_copy_refresh|default",
            "repository_key": "repo-1",
            "component": "working_copy",
            "kind": "command_error",
            "stage": "jj.working_copy_refresh",
            "lifecycle": "persistent",
            "message": f"{long_msg}\nsecond line",
        },
        {
            "warning_key": "@scan|enrichment|missing_object|ledger|description",
            "repository_key": "@scan",
            "component": "enrichment",
            "kind": "missing_object",
            "stage": "enrichment",
            "lifecycle": "new",
            "object_ids": ["id1", "id2", "id3", "id4"],
        },
        {
            "warning_key": "repo-2|identity|error|identity|-",
            "repository_key": "repo-2",
            "component": "identity",
            "kind": "error",
            "stage": "identity",
            "lifecycle": "new",
            "message": "short err",
        },
    ]
    summary = render_summary(value)
    assert "shallow" not in summary
    assert "[persistent] project: working_copy/command_error (jj.working_copy_refresh)" in summary
    assert "..." in summary
    assert "[new] @scan: enrichment/missing_object — object_ids: id1, id2, id3 (+1 more)" in summary
    assert "[new] repo-2: identity/error — short err" in summary

    bounded = _render_warning_lines(value, limit=2)
    assert len(bounded) == 3
    assert bounded[-1] == "  ... and 1 more warning(s)"
