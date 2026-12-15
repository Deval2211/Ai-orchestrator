"""FastAPI + SSE dashboard for the v2 orchestrator.

One Python process, no Node build (v2 §9, ruling 5B). Templates are inline
f-strings, htmx drives the small form actions and a vanilla ``EventSource``
streams durable execution events. Every service call maps ``OrchestratorError``
subclasses onto HTTP status codes (404 not found, 409 conflict, 400 otherwise).
"""

from __future__ import annotations

import asyncio
import html
import json
import time
from typing import Annotated, Any, AsyncIterator, Callable
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from .errors import ConflictError, NotFoundError, OrchestratorError

__all__ = ["create_app", "run"]

#: States after which no further events are written (mirrors ``execution.py``).
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled", "needs_review"})

SSE_POLL_SECONDS = 0.5
SSE_HEARTBEAT_SECONDS = 15.0
SSE_BATCH_LIMIT = 200

#: Event types the browser listens for; new types observed in a record are added
#: dynamically when the detail page is rendered.
KNOWN_EVENT_TYPES = (
    "execution.started",
    "execution.completed",
    "execution.needs_review",
    "execution.failed",
    "execution.cancelled",
    "attempt.started",
    "attempt.failed",
    "message.completed",
    "artifact.created",
    "verification.completed",
)

ROLE_ROTATION = ("architect", "verifier", "chair")

HTMX_CDN = "https://unpkg.com/htmx.org@2.0.4"

CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body {
  margin: 0;
  font: 15px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  background: #f5f6fa; color: #15171f;
}
a { color: #3348c9; }
header {
  display: flex; flex-wrap: wrap; gap: 1.5rem; align-items: center;
  padding: 0.85rem 1.5rem; background: #101322; color: #eef1ff;
}
header .brand { font-weight: 700; color: #fff; text-decoration: none; letter-spacing: .01em; }
header nav { display: flex; flex-wrap: wrap; gap: 1rem; }
header nav a {
  color: #bcc4e6; text-decoration: none; font-size: .92rem;
  padding: .15rem 0; border-bottom: 2px solid transparent;
}
header nav a:hover, header nav a.active { color: #fff; border-bottom-color: #7b8cff; }
main { max-width: 1180px; margin: 1.5rem auto 3rem; padding: 0 1.25rem; display: grid; gap: 1.25rem; }
h1 { font-size: 1.45rem; margin: 0; }
h2 { font-size: 1.05rem; margin: 0 0 .75rem; }
h3 { font-size: .95rem; margin: 1rem 0 .35rem; color: #3c4152; text-transform: capitalize; }
.panel {
  background: #fff; border: 1px solid #e2e5ee; border-radius: 10px;
  padding: 1.1rem 1.25rem; box-shadow: 0 1px 2px rgba(16, 19, 34, .04);
}
.grid { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); }
.card { background: #fff; border: 1px solid #e2e5ee; border-radius: 10px; padding: 1rem 1.1rem; }
.card .label { font-size: .8rem; text-transform: uppercase; letter-spacing: .06em; color: #6a7186; }
.card .value { font-size: 1.9rem; font-weight: 700; margin-top: .2rem; }
.muted { color: #6a7186; }
.small { font-size: .85rem; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: .9rem; }
th, td { text-align: left; padding: .45rem .55rem; border-bottom: 1px solid #eceef5; vertical-align: top; }
th { font-size: .76rem; text-transform: uppercase; letter-spacing: .05em; color: #6a7186; }
tbody tr:hover { background: #fafbff; }
code, pre { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .84rem; }
pre.json, pre.proposal {
  background: #f7f8fc; border: 1px solid #e6e9f2; border-radius: 8px;
  padding: .6rem .7rem; margin: .2rem 0; overflow-x: auto; white-space: pre-wrap;
}
pre.proposal { white-space: pre-wrap; }
.badge {
  display: inline-block; padding: .1rem .5rem; border-radius: 999px;
  font-size: .74rem; font-weight: 600; border: 1px solid transparent;
}
.badge.ok { background: #e5f6ec; color: #1c7c46; border-color: #bfe6cd; }
.badge.bad { background: #fdeaea; color: #a42323; border-color: #f5c9c9; }
.badge.warn { background: #fff4e0; color: #8a5a00; border-color: #f2dcae; }
.badge.run { background: #e8ecff; color: #2a3aa8; border-color: #c8d2fb; }
.badge.muted { background: #f0f1f6; color: #555c70; border-color: #dfe2ec; }
form.inline { display: inline-flex; gap: .5rem; align-items: center; flex-wrap: wrap; margin: 0; }
label { font-size: .85rem; color: #3c4152; }
input[type="text"], textarea, select {
  font: inherit; padding: .45rem .55rem; border: 1px solid #d4d9e6; border-radius: 7px;
  background: #fff; min-width: 16rem;
}
textarea { min-height: 4.2rem; width: 100%; }
button {
  font: inherit; padding: .45rem .9rem; border-radius: 7px; cursor: pointer;
  border: 1px solid #3348c9; background: #3348c9; color: #fff; font-weight: 600;
}
button.secondary { background: #fff; color: #3348c9; }
button.danger { background: #b52d2d; border-color: #b52d2d; }
button:disabled { opacity: .5; cursor: not-allowed; }
ol.events { list-style: none; margin: .5rem 0 0; padding: 0; display: grid; gap: .5rem; max-height: 26rem; overflow-y: auto; }
ol.events li { border: 1px solid #e6e9f2; border-radius: 8px; padding: .5rem .6rem; background: #fcfcff; }
.event-head { display: flex; gap: .6rem; align-items: center; margin-bottom: .2rem; }
.stack { display: grid; gap: .75rem; }
.row { display: flex; flex-wrap: wrap; gap: .75rem; align-items: center; }
.pill-list { display: flex; flex-wrap: wrap; gap: .4rem; padding: 0; margin: .2rem 0; list-style: none; }
.pill-list li { background: #f0f2fa; border: 1px solid #e0e4f2; border-radius: 999px; padding: .05rem .55rem; font-size: .8rem; }
.banner { border-left: 4px solid #3348c9; background: #eef1ff; padding: .6rem .8rem; border-radius: 6px; }
footer { text-align: center; color: #7a8095; font-size: .8rem; padding-bottom: 2rem; }
dl.kv { display: grid; grid-template-columns: max-content 1fr; gap: .3rem 1rem; margin: 0; font-size: .9rem; }
dl.kv dt { color: #6a7186; }
dl.kv dd { margin: 0; }
"""

SSE_SCRIPT = """
<script>
(function () {
  var executionId = __EXECUTION_ID__;
  var since = __SINCE__;
  var types = __EVENT_TYPES__;
  var seen = Object.create(null);
  var status = document.getElementById("sse-status");
  var list = document.getElementById("sse-events");
  if (!status || !list) { return; }

  function append(frame) {
    var payload;
    try { payload = JSON.parse(frame.data); }
    catch (err) { payload = { raw: frame.data }; }
    var seq = payload && payload.seq != null ? String(payload.seq) : (frame.lastEventId || "");
    if (seq && seen[seq]) { return; }
    if (seq) { seen[seq] = true; }

    var item = document.createElement("li");
    var head = document.createElement("div");
    head.className = "event-head";

    var badge = document.createElement("span");
    badge.className = "badge run";
    badge.textContent = (payload && payload.type) || frame.type || "message";
    head.appendChild(badge);

    var meta = document.createElement("span");
    meta.className = "muted small";
    meta.textContent = (seq ? "#" + seq + " \\u00b7 " : "") + ((payload && payload.ts) || "");
    head.appendChild(meta);

    item.appendChild(head);

    var body = document.createElement("pre");
    body.className = "json";
    body.textContent = JSON.stringify(
      payload && payload.payload != null ? payload.payload : payload, null, 2
    );
    item.appendChild(body);
    list.appendChild(item);
  }

  var source = new EventSource(
    "/executions/" + encodeURIComponent(executionId) + "/events?since_seq=" + since
  );
  types.forEach(function (type) { source.addEventListener(type, append); });
  source.onmessage = append;
  source.onopen = function () { status.textContent = "streaming new events\\u2026"; };
  source.onerror = function () {
    status.textContent = "stream closed \\u2014 reload to reconnect";
    source.close();
  };
})();
</script>
"""


# -- small rendering helpers ---------------------------------------------------


def _esc(value: Any) -> str:
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def _json_text(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


def _json_block(value: Any) -> str:
    return f'<pre class="json">{_esc(_json_text(value))}</pre>'


def _link(path: str, label: Any) -> str:
    return f'<a href="{_esc(path)}">{_esc(label)}</a>'


def _badge(state: Any) -> str:
    text = _esc(state) if state not in (None, "") else "unknown"
    tone = {
        "succeeded": "ok",
        "completed": "ok",
        "passed": "ok",
        "healthy": "ok",
        "available": "ok",
        "failed": "bad",
        "needs_review": "warn",
        "degraded": "warn",
        "authentication_required": "warn",
        "running": "run",
        "pending": "muted",
        "queued": "muted",
        "cancelled": "muted",
    }.get(str(state), "muted")
    return f'<span class="badge {tone}">{text}</span>'


def _table(headers: list[str], rows: list[str], *, empty: str = "Nothing recorded yet.") -> str:
    if not rows:
        return f'<p class="muted">{_esc(empty)}</p>'
    head = "".join(f"<th>{_esc(header)}</th>" for header in headers)
    body = "".join(rows)
    return (
        '<div class="table-wrap"><table><thead><tr>'
        f"{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def _row(*cells: str) -> str:
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def _kv(pairs: list[tuple[str, Any]]) -> str:
    items = "".join(f"<dt>{_esc(key)}</dt><dd>{value}</dd>" for key, value in pairs)
    return f'<dl class="kv">{items}</dl>'


def _layout(title: str, body: str, *, active: str = "") -> str:
    nav_items = [
        ("/", "Home"),
        ("/executions", "Executions"),
        ("/resources", "Resources"),
        ("/discussions", "Discussions"),
        ("/healthz", "Healthz"),
    ]
    def nav_link(href: str, label: str) -> str:
        css_class = ' class="active"' if href == active else ""
        return f'<a href="{href}"{css_class}>{label}</a>'

    nav = "".join(nav_link(href, label) for href, label in nav_items)
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_esc(title)} · AI Orchestrator</title>"
        f'<script src="{HTMX_CDN}" defer></script>'
        f"<style>{CSS}</style></head><body>"
        f'<header><a class="brand" href="/">AI Orchestrator</a><nav>{nav}</nav></header>'
        f"<main>{body}</main>"
        '<footer>v2 dashboard · durable records from SQLite · events over SSE</footer>'
        "</body></html>"
    )


def _page(title: str, body: str, *, active: str = "") -> HTMLResponse:
    return HTMLResponse(_layout(title, body, active=active))


# -- service access ------------------------------------------------------------


def _status_for(exc: OrchestratorError) -> int:
    if isinstance(exc, NotFoundError):
        return 404
    if isinstance(exc, ConflictError):
        return 409
    return 400


def _http_error(exc: OrchestratorError) -> HTTPException:
    return HTTPException(
        status_code=_status_for(exc),
        detail={
            "error_class": exc.error_class,
            "message": str(exc),
            "detail": exc.detail,
        },
    )


def _call(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call a service method, mapping orchestrator errors onto HTTP status codes."""
    try:
        return func(*args, **kwargs)
    except OrchestratorError as exc:
        raise _http_error(exc) from exc


def _optional(service: Any, name: str) -> Callable[..., Any] | None:
    method = getattr(service, name, None)
    return method if callable(method) else None


def _list_discussions(service: Any, limit: int = 50) -> list[dict[str, Any]] | None:
    lister = _optional(service, "list_discussions")
    if lister is None:
        return None
    result = _call(lister, limit)
    return [dict(item) for item in (result or [])]


def _fetch_events(
    service: Any, execution_id: str, since_seq: int, limit: int = SSE_BATCH_LIMIT
) -> list[dict[str, Any]]:
    """Read events after ``since_seq``.

    Prefers ``Service.get_events`` (implemented concurrently); falls back to the
    ``events`` list inside the durable execution record so the stream still works.
    """
    getter = _optional(service, "get_events")
    if getter is not None:
        events = getter(execution_id, since_seq, limit)
        return [dict(event) for event in (events or [])]

    record = service.get_execution(execution_id, event_limit=max(limit, since_seq + limit))
    events = (record or {}).get("events") or []
    return [
        dict(event)
        for event in events
        if int(event.get("seq") or 0) > since_seq
    ][:limit]


def _execution_state(service: Any, execution_id: str) -> str | None:
    try:
        record = service.get_execution(execution_id, event_limit=1)
    except OrchestratorError:
        return None
    return ((record or {}).get("execution") or {}).get("state")


# -- pages ---------------------------------------------------------------------


def _home_page(service: Any) -> HTMLResponse:
    executions = _call(service.list_executions, 50)
    resources = _call(service.list_resources)
    discussions = _list_discussions(service, 50)

    instance_count = sum(len(resource.get("instances") or []) for resource in resources)
    discussion_count = "—" if discussions is None else str(len(discussions))

    cards = (
        '<div class="grid">'
        f'<div class="card"><div class="label">Executions</div><div class="value">{len(executions)}</div>'
        f'<div class="muted small">{_link("/executions", "view all")}</div></div>'
        f'<div class="card"><div class="label">Discussions</div><div class="value">{discussion_count}</div>'
        f'<div class="muted small">{_link("/discussions", "view all")}</div></div>'
        f'<div class="card"><div class="label">Resources</div><div class="value">{len(resources)}</div>'
        f'<div class="muted small">{instance_count} instance(s) · {_link("/resources", "view all")}</div></div>'
        "</div>"
    )

    execution_rows = [
        _row(
            _link(f"/executions/{quote(str(item.get('id')), safe='')}", item.get("id")),
            _badge(item.get("state")),
            _link(f"/plans/{quote(str(item.get('plan_id')), safe='')}", item.get("plan_id"))
            if item.get("plan_id")
            else "",
            _esc(item.get("provider_instance_id")),
            _esc(item.get("created_at")),
        )
        for item in executions[:10]
    ]

    if discussions is None:
        discussion_block = (
            '<p class="muted">Discussion API is not available in this build yet.</p>'
        )
    else:
        discussion_rows = [
            _row(
                _link(
                    f"/discussions/{quote(str(item.get('id')), safe='')}", item.get("id")
                ),
                _esc(item.get("topic")),
                _esc(item.get("phase")),
                _badge(item.get("status")),
                _esc(item.get("created_at")),
            )
            for item in discussions[:10]
        ]
        discussion_block = _table(
            ["ID", "Topic", "Phase", "Status", "Created"], discussion_rows
        )

    body = (
        f'<div class="row" style="justify-content: space-between"><h1>Dashboard</h1>'
        '<span class="muted small">durable state, no node build</span></div>'
        f"{cards}"
        '<section class="panel"><h2>Recent executions</h2>'
        + _table(
            ["ID", "State", "Plan", "Instance", "Created"],
            execution_rows,
            empty="No executions yet. Plan and execute a task through the Service or MCP.",
        )
        + "</section>"
        '<section class="panel"><h2>Recent discussions</h2>'
        + discussion_block
        + "</section>"
    )
    return _page("Dashboard", body, active="/")


def _executions_page(service: Any) -> HTMLResponse:
    executions = _call(service.list_executions, 100)
    rows = [
        _row(
            _link(f"/executions/{quote(str(item.get('id')), safe='')}", item.get("id")),
            _badge(item.get("state")),
            _link(f"/plans/{quote(str(item.get('plan_id')), safe='')}", item.get("plan_id"))
            if item.get("plan_id")
            else "",
            _esc(item.get("provider_instance_id")),
            _esc(item.get("created_at")),
        )
        for item in executions
    ]
    body = (
        "<h1>Executions</h1>"
        '<section class="panel">'
        '<div class="row" style="justify-content: space-between">'
        f'<h2>{len(executions)} recent</h2>'
        '<a class="small" href="/executions">refresh</a></div>'
        + _table(["ID", "State", "Plan", "Instance", "Created"], rows)
        + "</section>"
    )
    return _page("Executions", body, active="/executions")


def _event_panel(execution_id: str, since_seq: int, event_types: list[str]) -> str:
    types = sorted({*KNOWN_EVENT_TYPES, *event_types})
    script = (
        SSE_SCRIPT.replace("__EXECUTION_ID__", json.dumps(execution_id))
        .replace("__SINCE__", str(int(since_seq)))
        .replace("__EVENT_TYPES__", json.dumps(types))
    )
    return (
        '<section class="panel"><h2>Live events</h2>'
        '<p class="muted small" id="sse-status">connecting…</p>'
        '<p class="muted small">Streams new events from '
        f"<code>/executions/{_esc(execution_id)}/events?since_seq={int(since_seq)}</code></p>"
        '<ol class="events" id="sse-events"></ol>'
        f"{script}</section>"
    )


def _execution_detail_page(service: Any, execution_id: str) -> HTMLResponse:
    record = _call(service.get_execution, execution_id)
    execution = record.get("execution") or {}
    plan = record.get("plan") or {}
    state = execution.get("state")

    header = (
        '<div class="row" style="justify-content: space-between">'
        f"<h1>Execution {_esc(execution_id)}</h1>"
        f"<div class='row'>{_badge(state)}"
        f'<a class="small" href="/executions">all executions</a></div></div>'
    )

    summary = _kv(
        [
            ("State", _badge(state)),
            ("Plan", _link(f"/plans/{quote(str(plan.get('id') or execution.get('plan_id')), safe='')}", plan.get("id") or execution.get("plan_id"))),
            ("Instance", _esc(execution.get("provider_instance_id"))),
            ("Workspace", _esc(execution.get("workspace"))),
            ("Created", _esc(execution.get("created_at"))),
            ("Updated", _esc(execution.get("updated_at"))),
        ]
    )

    chosen = plan.get("chosen") or {}
    plan_block = (
        '<section class="panel"><h2>Plan</h2>'
        + _kv(
            [
                ("Goal", _esc(plan.get("goal"))),
                ("Chosen instance", _esc(chosen.get("provider_instance_id"))),
                ("Adapter / type", _esc(chosen.get("adapter")) + " / " + _esc(chosen.get("type"))),
                ("Model", _esc(chosen.get("model"))),
                ("Reason", _esc(chosen.get("reason"))),
                ("Approval required", _esc(bool(plan.get("approval_required")))),
            ]
        )
        + "</section>"
    )

    attempts = record.get("attempts") or []
    attempt_rows = [
        _row(
            _esc(item.get("attempt_number")),
            _badge(item.get("state")),
            _esc(item.get("started_at")),
            _esc(item.get("finished_at")),
            _esc(item.get("provider_native_id")),
            _json_block(item.get("usage")) if item.get("usage") else "",
            _json_block(item.get("error")) if item.get("error") else "",
        )
        for item in attempts
    ]
    attempts_block = (
        '<section class="panel"><h2>Attempts</h2>'
        + _table(
            ["#", "State", "Started", "Finished", "Native ID", "Usage", "Error"],
            attempt_rows,
            empty="No attempts recorded.",
        )
        + "</section>"
    )

    verification = record.get("verification") or []
    verification_rows = [
        _row(
            _esc(item.get("check")),
            _badge(item.get("status")),
            _json_block(item.get("evidence")) if item.get("evidence") else "",
            _esc(item.get("created_at")),
        )
        for item in verification
    ]
    verification_block = (
        '<section class="panel"><h2>Verification checks</h2>'
        + _table(
            ["Check", "Status", "Evidence", "Recorded"],
            verification_rows,
            empty="No verification checks recorded.",
        )
        + "</section>"
    )

    artifacts = record.get("artifacts") or []
    artifact_rows = [
        _row(
            _esc(item.get("kind")),
            f'<code>{_esc(item.get("path"))}</code>',
            _esc(item.get("bytes")),
            f'<code>{_esc(str(item.get("sha256") or "")[:16])}</code>',
            _esc(item.get("created_at")),
        )
        for item in artifacts
    ]
    artifact_block = (
        '<section class="panel"><h2>Artifacts</h2>'
        + _table(
            ["Kind", "Path", "Bytes", "SHA-256", "Created"],
            artifact_rows,
            empty="No artifacts recorded.",
        )
        + "</section>"
    )

    events = record.get("events") or []
    event_rows = [
        _row(
            _esc(item.get("seq")),
            _esc(item.get("ts")),
            _badge(item.get("type")),
            _esc(item.get("provider_instance_id")),
            _json_block(item.get("payload")),
        )
        for item in events
    ]
    event_block = (
        '<section class="panel"><h2>Events</h2>'
        + _table(
            ["Seq", "Timestamp", "Type", "Instance", "Payload"],
            event_rows,
            empty="No events recorded.",
        )
        + "</section>"
    )

    result = execution.get("result")
    error = execution.get("error")
    result_block = ""
    if result or error:
        result_block = (
            '<section class="panel"><h2>Result</h2>'
            + (_json_block(result) if result else "")
            + (_json_block(error) if error else "")
            + "</section>"
        )

    cancel_block = ""
    if state not in TERMINAL_STATES:
        cancel_block = (
            '<section class="panel"><h2>Cancel</h2>'
            '<p class="muted small">Cancellation is durable: the record keeps the state '
            "and every event.</p>"
            f'<form class="inline" method="post" action="/executions/{_esc(execution_id)}/cancel" '
            f'hx-post="/executions/{_esc(execution_id)}/cancel" hx-target="body">'
            '<button class="danger" type="submit">Cancel execution</button></form>'
            "</section>"
        )

    last_seq = max((int(item.get("seq") or 0) for item in events), default=0)
    observed_types = [str(item.get("type")) for item in events if item.get("type")]
    sse = _event_panel(execution_id, last_seq, observed_types)

    body = header + f'<section class="panel">{summary}</section>' + plan_block + attempts_block
    body += verification_block + artifact_block + result_block + event_block + sse + cancel_block
    return _page(f"Execution {execution_id}", body, active="/executions")


def _resources_page(service: Any, *, checked: bool = False) -> HTMLResponse:
    resources = _call(service.list_resources)
    rows: list[str] = []
    for resource in resources:
        instances = resource.get("instances") or []
        if not instances:
            rows.append(
                _row(
                    _esc(resource.get("id")),
                    _esc(resource.get("type")),
                    _esc(resource.get("adapter")),
                    _badge("enabled" if resource.get("enabled") else "disabled"),
                    '<span class="muted">—</span>',
                    "",
                    "",
                    "",
                    "",
                )
            )
            continue
        for instance in instances:
            state = instance.get("state") or {}
            rows.append(
                _row(
                    _esc(resource.get("id")),
                    _esc(resource.get("type")),
                    _esc(resource.get("adapter")),
                    _badge("enabled" if resource.get("enabled") else "disabled"),
                    _esc(instance.get("id")),
                    _badge(state.get("status")),
                    _esc(state.get("cooldown_until")),
                    _esc(state.get("last_error_class")),
                    _esc(state.get("consecutive_failures")),
                )
            )

    banner = (
        '<p class="banner">Health check completed for all enabled instances. '
        "Observed state is refreshed below.</p>"
        if checked
        else ""
    )
    body = (
        '<div class="row" style="justify-content: space-between"><h1>Resources</h1>'
        '<form class="inline" method="post" action="/resources/health" '
        'hx-post="/resources/health" hx-target="body">'
        '<button class="secondary" type="submit">Run health check</button></form></div>'
        f"{banner}"
        '<section class="panel"><h2>Declared resources and observed state</h2>'
        + _table(
            [
                "Resource",
                "Type",
                "Adapter",
                "Resource state",
                "Instance",
                "Status",
                "Cooldown until",
                "Last error",
                "Failures",
            ],
            rows,
            empty="No resources are declared in the config yet.",
        )
        + "</section>"
    )
    return _page("Resources", body, active="/resources")


def _discussions_page(service: Any) -> HTMLResponse:
    discussions = _list_discussions(service, 50)
    if discussions is None:
        body = (
            "<h1>Discussions</h1>"
            '<section class="panel"><p class="muted">'
            "The discussion table is not available in this build yet. "
            "The dashboard renders it automatically once the Service exposes "
            "<code>create_discussion</code>, <code>run_discussion</code>, "
            "<code>get_discussion</code> and <code>list_discussions</code>."
            "</p></section>"
        )
        return _page("Discussions", body, active="/discussions")

    form = (
        '<section class="panel"><h2>New discussion</h2>'
        '<form class="stack" method="post" action="/discussions">'
        '<label for="topic">Topic</label>'
        '<textarea id="topic" name="topic" required '
        'placeholder="What should the table deliberate?"></textarea>'
        '<div class="row"><label for="phase">Phase (optional)</label>'
        '<input type="text" id="phase" name="phase" placeholder="step-4">'
        '<button type="submit">Create with fake seats</button></div>'
        '<p class="muted small">Seats are built from enabled fake instances (or the first '
        "two instances) with the roles architect, verifier and chair.</p>"
        "</form></section>"
    )

    rows = [
        _row(
            _link(f"/discussions/{quote(str(item.get('id')), safe='')}", item.get("id")),
            _esc(item.get("topic")),
            _esc(item.get("phase")),
            _badge(item.get("status")),
            _esc(item.get("created_at")),
        )
        for item in discussions
    ]
    body = (
        "<h1>Discussions</h1>"
        + form
        + '<section class="panel"><h2>Recent tables</h2>'
        + _table(["ID", "Topic", "Phase", "Status", "Created"], rows)
        + "</section>"
    )
    return _page("Discussions", body, active="/discussions")


def _format_value(value: Any) -> str:
    if value is None:
        return '<p class="muted">none</p>'
    if isinstance(value, bool | int | float):
        return f"<p>{_esc(value)}</p>"
    if isinstance(value, str):
        return f'<p style="white-space: pre-wrap">{_esc(value)}</p>'
    if isinstance(value, list):
        if not value:
            return '<p class="muted">none</p>'
        return "<ul>" + "".join(f"<li>{_format_value(item)}</li>" for item in value) + "</ul>"
    if isinstance(value, dict):
        return _json_block(value)
    return f"<p>{_esc(value)}</p>"


def _format_proposal(proposal: Any) -> str:
    if proposal in (None, "", {}, []):
        return '<p class="muted">No proposal recorded yet.</p>'
    if isinstance(proposal, str):
        return f'<pre class="proposal">{_esc(proposal)}</pre>'
    if isinstance(proposal, dict):
        sections = []
        for key, value in proposal.items():
            heading = str(key).replace("_", " ")
            sections.append(f"<h3>{_esc(heading)}</h3>{_format_value(value)}")
        return "".join(sections)
    return _format_value(proposal)


def _discussion_detail_page(service: Any, discussion_id: str) -> HTMLResponse:
    getter = _optional(service, "get_discussion")
    if getter is None:
        raise HTTPException(status_code=404, detail="discussion table is not available")
    discussion = _call(getter, discussion_id)
    status = discussion.get("status")

    header = (
        '<div class="row" style="justify-content: space-between">'
        f"<h1>{_esc(discussion.get('topic') or 'Discussion')}</h1>"
        f'<div class="row">{_badge(status)}'
        f'<a class="small" href="/discussions">all discussions</a></div></div>'
    )
    meta = _kv(
        [
            ("ID", _esc(discussion.get("id"))),
            ("Phase", _esc(discussion.get("phase"))),
            ("Status", _badge(status)),
            ("Chair agent spec", _esc(discussion.get("chair_agent_spec_id"))),
            ("Created", _esc(discussion.get("created_at"))),
            ("Updated", _esc(discussion.get("updated_at"))),
        ]
    )

    error = discussion.get("error")
    error_block = (
        f'<p class="banner">{_esc(error)}</p>' if error else ""
    )

    run_block = ""
    runner = _optional(service, "run_discussion")
    run_action = f"/discussions/{_esc(discussion_id)}/run"
    if runner is None:
        run_block = '<span class="muted small">run is not available</span>'
    elif status in {"completed", "failed"}:
        run_block = (
            f'<form class="inline" method="post" action="{run_action}" '
            f'hx-post="{run_action}" hx-target="body">'
            '<button class="secondary" type="submit">Re-run discussion</button></form>'
        )
    else:
        run_block = (
            f'<form class="inline" method="post" action="{run_action}" '
            f'hx-post="{run_action}" hx-target="body">'
            '<button type="submit">Run discussion</button></form>'
        )

    seats = discussion.get("seats") or []
    seat_rows = [
        _row(
            _esc(seat.get("role")),
            _esc(seat.get("provider_instance_id")),
            _esc(bool(seat.get("required"))),
            _badge(seat.get("status")),
            _json_block(seat.get("response")) if seat.get("response") else "",
            _esc(seat.get("error")),
        )
        for seat in seats
    ]
    seats_block = (
        '<section class="panel"><h2>Seats</h2>'
        + _table(
            ["Role", "Instance", "Required", "Status", "Response", "Error"],
            seat_rows,
            empty="No seats were recorded.",
        )
        + "</section>"
    )

    messages = discussion.get("messages") or []
    message_rows = [
        _row(
            _esc(message.get("role")),
            _esc(message.get("seat_id")),
            f'<div style="white-space: pre-wrap">{_esc(message.get("content"))}</div>',
            _json_block(message.get("evidence")) if message.get("evidence") else "",
            _esc(message.get("created_at")),
        )
        for message in messages
    ]
    messages_block = (
        '<section class="panel"><h2>Messages</h2>'
        + _table(
            ["Role", "Seat", "Content", "Evidence", "Created"],
            message_rows,
            empty="No messages recorded yet.",
        )
        + "</section>"
    )

    proposal_block = (
        '<section class="panel"><h2>Proposal</h2>'
        + _format_proposal(discussion.get("proposal"))
        + "</section>"
    )

    body = (
        header
        + f'<section class="panel">{meta}{error_block}<div class="row">{run_block}</div></section>'
        + seats_block
        + messages_block
        + proposal_block
    )
    return _page("Discussion", body, active="/discussions")


def _plan_page(plan: dict[str, Any]) -> HTMLResponse:
    chosen = plan.get("chosen") or {}
    plan_id = plan.get("id")
    header = (
        '<div class="row" style="justify-content: space-between">'
        f"<h1>Plan {_esc(plan_id)}</h1>"
        '<a class="small" href="/executions">executions</a></div>'
    )
    summary = _kv(
        [
            ("Goal", _esc(plan.get("goal"))),
            ("Chosen instance", _esc(chosen.get("provider_instance_id"))),
            ("Adapter / type", _esc(chosen.get("adapter")) + " / " + _esc(chosen.get("type"))),
            ("Model", _esc(chosen.get("model"))),
            ("Reason", _esc(chosen.get("reason"))),
            ("Approval required", _esc(bool(plan.get("approval_required")))),
            ("Idempotency key", _esc(plan.get("idempotency_key"))),
            ("Created", _esc(plan.get("created_at"))),
        ]
    )

    ranked = plan.get("ranked_candidates") or []
    ranked_rows = [
        _row(
            _esc(item.get("provider_instance_id")),
            _esc(item.get("resource_id")),
            _esc(item.get("adapter")),
            _esc(item.get("strength_tier")),
            _esc(item.get("cost_tier")),
        )
        for item in ranked
    ]
    ranked_block = (
        '<section class="panel"><h2>Ranked candidates</h2>'
        + _table(
            ["Instance", "Resource", "Adapter", "Strength", "Cost"],
            ranked_rows,
            empty="No ranked candidates recorded.",
        )
        + "</section>"
    )

    requirements = plan.get("requirements") or {}
    requirements_block = (
        '<section class="panel"><h2>Requirements</h2>' + _json_block(requirements) + "</section>"
    )

    candidates = plan.get("candidates") or []
    candidate_rows = [
        _row(
            _esc(item.get("provider_instance_id")),
            _esc(item.get("resource_id")),
            _badge("eligible" if item.get("eligible") else "ineligible"),
            _esc(", ".join(item.get("reasons") or [])),
        )
        for item in candidates
    ]
    candidates_block = (
        '<section class="panel"><h2>Evaluated candidates</h2>'
        + _table(
            ["Instance", "Resource", "Verdict", "Reasons"],
            candidate_rows,
            empty="No candidates were evaluated.",
        )
        + "</section>"
    )

    body = header + f'<section class="panel">{summary}</section>'
    body += requirements_block + ranked_block + candidates_block
    return _page(f"Plan {plan_id}", body, active="/executions")


# -- seat planning -------------------------------------------------------------


def _enabled_instance_ids(service: Any) -> tuple[list[str], list[str]]:
    """Enabled fake instance ids and enabled non-fake instance ids, in config order."""
    resources = _call(service.list_resources)
    fake_ids: list[str] = []
    other_ids: list[str] = []
    for resource in resources:
        if not resource.get("enabled", True):
            continue
        bucket = fake_ids if resource.get("adapter") == "fake" else other_ids
        for instance in resource.get("instances") or []:
            if not instance.get("enabled", True):
                continue
            instance_id = instance.get("id")
            if instance_id:
                bucket.append(str(instance_id))
    return fake_ids, other_ids


def _seat_plan(service: Any) -> list[dict[str, Any]]:
    fake_ids, other_ids = _enabled_instance_ids(service)
    instance_ids = fake_ids or other_ids[:2]
    seats: list[dict[str, Any]] = []
    for index, instance_id in enumerate(instance_ids):
        seats.append(
            {
                "role": ROLE_ROTATION[index % len(ROLE_ROTATION)],
                "provider_instance_id": instance_id,
                "required": True,
                "agent_spec_id": None,
            }
        )
    return seats


# -- app -----------------------------------------------------------------------


def create_app(service: Any) -> FastAPI:
    """Build the dashboard app for ``service``.

    Optional service methods (``get_events``, ``cancel_execution`` and the
    discussion table) are feature-detected so the app still runs while those
    parts are implemented concurrently.
    """
    app = FastAPI(
        title="AI Orchestrator dashboard",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
    )

    @app.exception_handler(OrchestratorError)
    async def _orchestrator_error(request: Request, exc: OrchestratorError) -> JSONResponse:
        return JSONResponse(
            status_code=_status_for(exc),
            content={"ok": False, "error": exc.to_dict()},
        )

    # -- dashboard -------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def home() -> HTMLResponse:
        return _home_page(service)

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    # -- executions ------------------------------------------------------------

    @app.get("/executions", response_class=HTMLResponse)
    def executions() -> HTMLResponse:
        return _executions_page(service)

    @app.get("/executions/{execution_id}", response_class=HTMLResponse)
    def execution_detail(execution_id: str) -> HTMLResponse:
        return _execution_detail_page(service, execution_id)

    @app.get("/executions/{execution_id}/events")
    async def execution_events(execution_id: str, since_seq: int = 0) -> StreamingResponse:
        # Validate up front so an unknown execution is a real 404, not an empty stream.
        _call(service.get_execution, execution_id, event_limit=1)
        cursor = max(0, int(since_seq))

        async def stream() -> AsyncIterator[str]:
            nonlocal cursor
            last_heartbeat = time.monotonic()
            while True:
                # NOTE: never call ``request.is_disconnected()`` here — in an ASGI
                # server it blocks until the response completes. Client disconnects
                # cancel this task, which closes the generator.
                try:
                    batch = _fetch_events(service, execution_id, cursor, SSE_BATCH_LIMIT)
                except OrchestratorError:
                    return
                for event in batch:
                    seq = int(event.get("seq") or cursor)
                    cursor = max(cursor, seq)
                    payload = json.dumps(event, ensure_ascii=False, default=str)
                    event_type = str(event.get("type") or "message")
                    yield f"id: {seq}\nevent: {event_type}\ndata: {payload}\n\n"
                if not batch:
                    state = _execution_state(service, execution_id)
                    if state is None or state in TERMINAL_STATES:
                        return
                now = time.monotonic()
                if now - last_heartbeat >= SSE_HEARTBEAT_SECONDS:
                    last_heartbeat = now
                    yield ": heartbeat\n\n"
                await asyncio.sleep(SSE_POLL_SECONDS)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/executions/{execution_id}/cancel")
    def execution_cancel(execution_id: str) -> RedirectResponse:
        canceller = _optional(service, "cancel_execution")
        if canceller is None:
            raise HTTPException(
                status_code=501, detail="cancel_execution is not available in this build"
            )
        _call(canceller, execution_id)
        return RedirectResponse(f"/executions/{quote(execution_id, safe='')}", status_code=303)

    # -- resources -------------------------------------------------------------

    @app.get("/resources", response_class=HTMLResponse)
    def resources(checked: int = 0) -> HTMLResponse:
        return _resources_page(service, checked=bool(checked))

    @app.post("/resources/health")
    def resources_health() -> RedirectResponse:
        _call(service.health_check)
        return RedirectResponse("/resources?checked=1", status_code=303)

    # -- discussions -----------------------------------------------------------

    @app.get("/discussions", response_class=HTMLResponse)
    def discussions() -> HTMLResponse:
        return _discussions_page(service)

    @app.post("/discussions")
    def discussion_create(
        topic: Annotated[str, Form()], phase: Annotated[str, Form()] = ""
    ) -> RedirectResponse:
        creator = _optional(service, "create_discussion")
        if creator is None:
            raise HTTPException(
                status_code=501, detail="the discussion table is not available in this build"
            )
        clean_topic = topic.strip()
        if not clean_topic:
            raise HTTPException(status_code=400, detail="topic must be a non-empty string")
        seats = _seat_plan(service)
        if not seats:
            raise HTTPException(
                status_code=400, detail="no enabled provider instance is available for seats"
            )
        discussion = _call(creator, clean_topic, seats, phase=phase.strip() or None)
        discussion_id = str(discussion.get("id"))
        return RedirectResponse(
            f"/discussions/{quote(discussion_id, safe='')}", status_code=303
        )

    @app.post("/discussions/{discussion_id}/run")
    def discussion_run(discussion_id: str) -> RedirectResponse:
        runner = _optional(service, "run_discussion")
        if runner is None:
            raise HTTPException(
                status_code=501, detail="the discussion table is not available in this build"
            )
        _call(runner, discussion_id)
        return RedirectResponse(
            f"/discussions/{quote(discussion_id, safe='')}", status_code=303
        )

    @app.get("/discussions/{discussion_id}", response_class=HTMLResponse)
    def discussion_detail(discussion_id: str) -> HTMLResponse:
        return _discussion_detail_page(service, discussion_id)

    # -- plans -----------------------------------------------------------------

    @app.get("/plans/{plan_id}", response_class=HTMLResponse)
    def plan_detail(plan_id: str) -> HTMLResponse:
        getter = _optional(service, "get_plan")
        if getter is None:
            raise HTTPException(
                status_code=404, detail="plan view is not available in this build"
            )
        plan = _call(getter, plan_id)
        return _plan_page(dict(plan))

    return app


def run(service: Any, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Serve the dashboard on a loopback port (loopback by default, per v2 §8)."""
    import uvicorn

    uvicorn.run(create_app(service), host=host, port=port, log_level="info")
