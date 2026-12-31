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
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Any, AsyncIterator, Callable
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from ..config import (
    KNOWN_ADAPTERS,
    KNOWN_RANKING_SOURCES,
    KNOWN_RESOURCE_TYPES,
    OrchestratorConfig,
    ProviderInstanceConfig,
    ResourceConfig,
    config_to_toml,
    save_config_file,
    save_config_text,
)
from ..errors import ConfigError, ConflictError, NotFoundError, OrchestratorError
from ..privacy.redact import find_secret_patterns
from ..store.canvas import load_canvas_graph, ordered_chain, save_canvas_graph
from ..util import new_id
from .canvas_ui import canvas_html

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

CSS = """
:root {
  color-scheme: light;
  --canvas: #f4f3ee;
  --surface: #ffffff;
  --surface-2: #faf9f5;
  --ink: #191b1f;
  --ink-2: #3d414b;
  --muted: #6b7080;
  --line: #dedbd2;
  --line-strong: #c8c4b8;
  --accent: #b3341a;
  --accent-ink: #ffffff;
  --accent-soft: #fbeee9;
  --ok: #1d6b3f;
  --ok-soft: #e7f3ec;
  --warn: #8a5a00;
  --warn-soft: #fbf2df;
  --bad: #9c1f1f;
  --bad-soft: #f9e8e8;
  --run: #24438f;
  --run-soft: #e9edf9;
  --mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
  --sans: ui-sans-serif, system-ui, "Segoe UI", Helvetica, Arial, sans-serif;
  --serif: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif;
  --radius-sm: 3px;
  --radius: 6px;
  --radius-lg: 10px;
}
[data-theme="dark"] {
  color-scheme: dark;
  --canvas: #121316;
  --surface: #191b1f;
  --surface-2: #1e2026;
  --ink: #eceadf;
  --ink-2: #c9c6bb;
  --muted: #8f8c82;
  --line: #2c2e34;
  --line-strong: #3b3e46;
  --accent: #e0603d;
  --accent-ink: #17181b;
  --accent-soft: #2a1c16;
  --ok: #6cc79a;
  --ok-soft: #14241c;
  --warn: #d9a441;
  --warn-soft: #261f12;
  --bad: #e28080;
  --bad-soft: #291617;
  --run: #93a9e8;
  --run-soft: #171d2b;
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  font: 15px/1.55 var(--sans);
  background: var(--canvas);
  color: var(--ink);
  -webkit-font-smoothing: antialiased;
}
a { color: var(--accent); text-decoration-thickness: 1px; text-underline-offset: 2px; }
header {
  position: sticky; top: 0; z-index: 20;
  display: flex; flex-wrap: wrap; gap: .75rem 1.5rem; align-items: center; justify-content: space-between;
  padding: .65rem 1.5rem; background: var(--surface); border-bottom: 1px solid var(--line);
}
header .brand {
  display: inline-flex; align-items: baseline; gap: .5rem;
  font-family: var(--serif); font-size: 1.15rem; font-weight: 700;
  color: var(--ink); text-decoration: none; letter-spacing: .01em;
}
header .brand .brand-mark {
  font-family: var(--mono); font-size: .62rem; font-weight: 600; color: var(--accent);
  border: 1px solid var(--accent); border-radius: var(--radius-sm);
  padding: .02rem .3rem; letter-spacing: .08em; text-transform: uppercase;
}
header nav { display: flex; flex-wrap: wrap; gap: .1rem; }
header nav a {
  color: var(--ink-2); text-decoration: none;
  font-family: var(--mono); font-size: .72rem; text-transform: uppercase; letter-spacing: .06em;
  padding: .35rem .55rem; border-radius: var(--radius-sm); border-bottom: 2px solid transparent;
}
header nav a:hover { background: var(--surface-2); color: var(--ink); }
header nav a.active { color: var(--ink); border-bottom-color: var(--accent); }
.header-tools { display: flex; align-items: center; gap: .4rem; }
.icon-button {
  font-family: var(--mono); font-size: .72rem; border: 1px solid var(--line-strong);
  background: var(--surface); color: var(--ink-2); border-radius: var(--radius-sm);
  padding: .32rem .5rem; cursor: pointer; display: inline-flex; align-items: center; gap: .35rem;
}
.icon-button:hover { border-color: var(--ink-2); color: var(--ink); }
kbd {
  font-family: var(--mono); font-size: .66rem; border: 1px solid var(--line-strong);
  border-bottom-width: 2px; border-radius: var(--radius-sm); padding: .02rem .3rem;
  background: var(--surface-2); color: var(--ink-2);
}
main { max-width: 1220px; margin: 1.75rem auto 4rem; padding: 0 1.5rem; display: grid; gap: 1.25rem; }
main > * { min-width: 0; }
.panel, .card { min-width: 0; }
h1 { font-family: var(--serif); font-size: 1.9rem; font-weight: 600; margin: 0; letter-spacing: -.01em; }
h2 { font-family: var(--serif); font-size: 1.15rem; font-weight: 600; margin: 0 0 .75rem; }
h3 {
  font-family: var(--mono); font-size: .7rem; text-transform: uppercase; letter-spacing: .07em;
  color: var(--muted); margin: 1rem 0 .4rem; font-weight: 600;
}
.panel {
  background: var(--surface); border: 1px solid var(--line);
  border-radius: var(--radius); padding: 1.1rem 1.25rem;
}
.stats { display: flex; flex-wrap: wrap; background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); }
.stat { flex: 1 1 150px; padding: .8rem 1.1rem; border-right: 1px solid var(--line); }
.stat:last-child { border-right: 0; }
.stat .label { font-family: var(--mono); font-size: .66rem; text-transform: uppercase; letter-spacing: .07em; color: var(--muted); }
.stat .value { font-family: var(--serif); font-size: 1.7rem; font-weight: 600; line-height: 1.2; }
.stat .meta { font-size: .78rem; color: var(--muted); }
.grid { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }
.card { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 1rem; }
.muted { color: var(--muted); }
.small { font-size: .82rem; }
.mono { font-family: var(--mono); font-size: .82rem; }
.toolbar { display: flex; flex-wrap: wrap; gap: .6rem; align-items: center; justify-content: space-between; margin-bottom: .7rem; }
.toolbar .tools { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }
.filter input { min-width: 14rem; }
.table-wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); }
table { width: 100%; border-collapse: collapse; font-size: .88rem; }
th, td { text-align: left; padding: .5rem .65rem; border-bottom: 1px solid var(--line); vertical-align: top; }
th {
  font-family: var(--mono); font-size: .66rem; text-transform: uppercase; letter-spacing: .07em;
  color: var(--muted); background: var(--surface-2); white-space: nowrap; font-weight: 600;
}
tbody tr:last-child td { border-bottom: 0; }
tbody tr:hover { background: var(--surface-2); }
td .id, .id { font-family: var(--mono); font-size: .8rem; }
code, pre { font-family: var(--mono); font-size: .82rem; }
pre.json, pre.proposal {
  background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--radius-sm);
  padding: .55rem .65rem; margin: .2rem 0; overflow-x: auto; white-space: pre-wrap; word-break: break-word;
}
.badge {
  display: inline-block; padding: .08rem .45rem; border-radius: var(--radius-sm);
  font-family: var(--mono); font-size: .64rem; font-weight: 600; text-transform: uppercase;
  letter-spacing: .05em; border: 1px solid transparent;
  background: var(--surface-2); color: var(--ink-2); border-color: var(--line-strong);
}
.badge.ok { background: var(--ok-soft); color: var(--ok); border-color: transparent; }
.badge.bad { background: var(--bad-soft); color: var(--bad); border-color: transparent; }
.badge.warn { background: var(--warn-soft); color: var(--warn); border-color: transparent; }
.badge.run { background: var(--run-soft); color: var(--run); border-color: transparent; }
.badge.muted { background: var(--surface-2); color: var(--muted); border-color: var(--line); }
form.inline { display: inline-flex; gap: .5rem; align-items: center; flex-wrap: wrap; margin: 0; }
label { font-size: .85rem; color: var(--ink-2); }
input[type="text"], input[type="number"], input[type="url"], input[type="search"], textarea, select {
  font: inherit; font-size: .9rem; padding: .45rem .55rem;
  border: 1px solid var(--line-strong); border-radius: var(--radius-sm);
  background: var(--surface); color: var(--ink); min-width: 10rem;
}
input[type="checkbox"] { width: 1rem; height: 1rem; accent-color: var(--accent); }
input:focus-visible, textarea:focus-visible, select:focus-visible, button:focus-visible, a:focus-visible, summary:focus-visible {
  outline: 2px solid var(--accent); outline-offset: 2px;
}
textarea { min-height: 4.2rem; width: 100%; }
textarea.code { font-family: var(--mono); font-size: .8rem; }
button, .button {
  font: inherit; font-family: var(--sans); font-size: .86rem; font-weight: 600;
  padding: .45rem .85rem; border-radius: var(--radius);
  border: 1px solid var(--accent); background: var(--accent); color: var(--accent-ink);
  cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; gap: .4rem;
}
button:hover { filter: brightness(1.06); }
button.secondary { background: var(--surface); color: var(--ink); border-color: var(--line-strong); }
button.secondary:hover { border-color: var(--ink-2); }
button.danger { background: transparent; color: var(--bad); border-color: var(--bad); }
button.small { padding: .22rem .55rem; font-size: .76rem; }
button:disabled { opacity: .55; cursor: not-allowed; }
.form-grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }
.field { display: grid; gap: .25rem; align-content: start; }
.field label {
  font-family: var(--mono); font-size: .68rem; text-transform: uppercase;
  letter-spacing: .06em; color: var(--muted); font-weight: 600;
}
.field .hint { font-size: .76rem; color: var(--muted); }
.check { display: inline-flex; align-items: center; gap: .4rem; font-size: .85rem; }
.stack { display: grid; gap: .75rem; }
.row { display: flex; flex-wrap: wrap; gap: .75rem; align-items: center; }
.banner { border-left: 3px solid var(--accent); background: var(--accent-soft); padding: .6rem .8rem; border-radius: var(--radius-sm); }
.error-banner { border-left: 3px solid var(--bad); background: var(--bad-soft); color: var(--bad); padding: .6rem .8rem; border-radius: var(--radius-sm); }
.success-banner { border-left: 3px solid var(--ok); background: var(--ok-soft); color: var(--ok); padding: .6rem .8rem; border-radius: var(--radius-sm); }
.pill-list { display: flex; flex-wrap: wrap; gap: .4rem; padding: 0; margin: .2rem 0; list-style: none; }
.pill-list li {
  background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--radius-sm);
  padding: .05rem .45rem; font-family: var(--mono); font-size: .72rem;
}
.anchor-list { display: flex; flex-wrap: wrap; gap: .35rem; }
.anchor-list a {
  font-family: var(--mono); font-size: .72rem; text-decoration: none;
  border: 1px solid var(--line); border-radius: var(--radius-sm); padding: .15rem .45rem;
  background: var(--surface); color: var(--ink-2);
}
.anchor-list a:hover { border-color: var(--accent); color: var(--accent); }
.resource-card {
  border: 1px solid var(--line); border-radius: var(--radius);
  padding: 0; background: var(--surface); scroll-margin-top: 5rem;
}
.resource-card > summary {
  cursor: pointer; padding: .8rem 1rem; font-weight: 600;
  display: flex; gap: .5rem; align-items: baseline; flex-wrap: wrap;
}
.resource-card > summary .muted { font-weight: 400; }
.resource-card .resource-body {
  border-top: 1px solid var(--line); padding: 1rem; display: grid; gap: .9rem;
}
.subpanel { border-top: 1px dashed var(--line); padding-top: .85rem; display: grid; gap: .7rem; }
details.panel > summary { cursor: pointer; font-weight: 700; }
details.advanced { margin-top: 0; }
dl.kv { display: grid; grid-template-columns: max-content 1fr; gap: .3rem 1rem; margin: 0; font-size: .9rem; }
dl.kv dt {
  font-family: var(--mono); font-size: .66rem; text-transform: uppercase;
  letter-spacing: .05em; color: var(--muted); padding-top: .2rem;
}
dl.kv dd { margin: 0; min-width: 0; }
ol.events {
  list-style: none; margin: .5rem 0 0; padding: 0; display: grid; gap: .4rem;
  max-height: 28rem; overflow-y: auto; font-family: var(--mono);
}
ol.events li {
  border: 1px solid var(--line); border-left: 3px solid var(--line-strong);
  border-radius: var(--radius-sm); padding: .45rem .6rem;
  background: var(--surface-2); font-size: .78rem;
}
ol.events li[data-tone="ok"] { border-left-color: var(--ok); }
ol.events li[data-tone="bad"] { border-left-color: var(--bad); }
ol.events li[data-tone="warn"] { border-left-color: var(--warn); }
.event-head { display: flex; gap: .6rem; align-items: center; margin-bottom: .15rem; flex-wrap: wrap; }
.events-empty { color: var(--muted); font-family: var(--sans); font-size: .82rem; padding: .4rem 0; }
[data-live-status]::before {
  content: ""; display: inline-block; width: .45rem; height: .45rem; margin-right: .35rem;
  border-radius: 50%; background: var(--ok);
}
[data-live-status][data-tone="warn"]::before { background: var(--warn); }
[data-live-status][data-tone="muted"]::before { background: var(--muted); }
dialog {
  border: 1px solid var(--line-strong); border-radius: var(--radius-lg);
  background: var(--surface); color: var(--ink); padding: 0;
  width: min(760px, calc(100vw - 2rem)); max-height: calc(100vh - 3rem); overflow: auto;
}
dialog::backdrop { background: rgb(12 12 14 / .5); }
.dialog-head {
  display: flex; align-items: center; justify-content: space-between; gap: 1rem;
  padding: .85rem 1.25rem; border-bottom: 1px solid var(--line);
  position: sticky; top: 0; background: var(--surface); z-index: 1;
}
.dialog-head h2 { margin: 0; }
.dialog-body { padding: 1.1rem 1.25rem 1.25rem; }
dialog.palette { width: min(560px, calc(100vw - 2rem)); margin-top: 12vh; }
.palette input { width: 100%; border: 0; border-bottom: 1px solid var(--line); border-radius: 0; padding: .85rem 1rem; font-size: 1rem; }
.palette input:focus-visible { outline: none; }
.palette ul { list-style: none; margin: 0; padding: .4rem; max-height: 20rem; overflow-y: auto; }
.palette li a, .palette li button {
  display: flex; width: 100%; justify-content: space-between; gap: 1rem;
  padding: .5rem .7rem; border-radius: var(--radius-sm); color: var(--ink);
  text-decoration: none; font-size: .9rem; background: none; border: 0; text-align: left;
}
.palette li a:hover, .palette li [aria-selected="true"] a { background: var(--surface-2); }
.toasts { position: fixed; right: 1rem; bottom: 1rem; z-index: 100; display: grid; gap: .5rem; max-width: 22rem; }
.toast {
  background: var(--surface); border: 1px solid var(--line-strong);
  border-left: 3px solid var(--accent); border-radius: var(--radius);
  padding: .55rem .75rem; font-size: .85rem; animation: toast-in .18s ease-out;
}
.toast[data-tone="ok"] { border-left-color: var(--ok); }
.toast[data-tone="bad"] { border-left-color: var(--bad); }
@keyframes toast-in { from { transform: translateY(4px); opacity: 0; } to { transform: none; opacity: 1; } }
footer {
  text-align: center; color: var(--muted); font-family: var(--mono);
  font-size: .68rem; letter-spacing: .05em; padding-bottom: 2rem; text-transform: uppercase;
}
@media (max-width: 640px) {
  header { position: static; padding: .6rem .9rem; gap: .35rem; }
  header .brand { min-height: 44px; align-items: center; }
  header .brand .brand-mark { display: none; }
  header nav { order: 3; width: 100%; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; }
  header nav::-webkit-scrollbar { display: none; }
  header nav a { min-height: 44px; display: inline-flex; align-items: center; white-space: nowrap; }
  .header-tools { margin-left: auto; }
  .icon-button { min-height: 44px; }
  .check { min-height: 44px; }
  main p a, td a, .toolbar a, .stat .meta a, .row > a { display: inline-flex; align-items: center; min-height: 44px; padding: .4rem 0; margin: -.4rem 0; }
  main { padding: 0 .9rem; margin-top: 1.1rem; }
  h1 { font-size: 1.5rem; }
  button, .button, .button.small { min-height: 44px; }
  input[type="text"], input[type="number"], input[type="url"], input[type="search"], select { min-width: 0; width: 100%; }
  .filter input { min-width: 0; }
  .stat { border-right: 0; border-bottom: 1px solid var(--line); }
  .stat:last-child { border-bottom: 0; }
  th, td { padding: .4rem .45rem; }
  .table-wrap { max-width: 100%; }
}
@media (prefers-reduced-motion: reduce) {
  * { animation: none !important; transition: none !important; }
  html { scroll-behavior: auto; }
}
"""

APP_JS = """
(function () {
  "use strict";
  var doc = document;
  function $(sel, root) { return (root || doc).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || doc).querySelectorAll(sel)); }

  // -- theme ---------------------------------------------------------------
  var THEME_KEY = "ao-theme";
  function currentTheme() { return doc.documentElement.dataset.theme === "dark" ? "dark" : "light"; }
  function setTheme(theme) {
    doc.documentElement.dataset.theme = theme;
    try { localStorage.setItem(THEME_KEY, theme); } catch (err) {}
    $$("[data-theme-toggle]").forEach(function (btn) {
      btn.textContent = theme === "dark" ? "Light mode" : "Dark mode";
      btn.setAttribute("aria-pressed", theme === "dark" ? "true" : "false");
    });
  }
  setTheme(currentTheme());
  $$("[data-theme-toggle]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      setTheme(currentTheme() === "dark" ? "light" : "dark");
    });
  });

  // -- toasts --------------------------------------------------------------
  var toastHost = $(".toasts");
  function toast(message, tone) {
    if (!toastHost) { return; }
    var el = doc.createElement("div");
    el.className = "toast";
    if (tone) { el.dataset.tone = tone; }
    el.setAttribute("role", "status");
    el.textContent = message;
    toastHost.appendChild(el);
    window.setTimeout(function () { el.remove(); }, 4200);
  }
  window.aoToast = toast;
  var params = new URLSearchParams(window.location.search);
  if (params.get("saved") === "1") { toast("Configuration saved and reloaded.", "ok"); }
  $$("[data-toast]").forEach(function (el) {
    toast(el.dataset.toast, el.dataset.toastTone || "");
  });

  // -- copy buttons --------------------------------------------------------
  $$("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var text = btn.getAttribute("data-copy") || "";
      function done() { toast("Copied: " + (text.length > 60 ? text.slice(0, 60) + "…" : text), "ok"); }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () { toast("Copy failed", "bad"); });
      } else {
        var area = doc.createElement("textarea");
        area.value = text;
        doc.body.appendChild(area);
        area.select();
        try { doc.execCommand("copy"); done(); } catch (err) { toast("Copy failed", "bad"); }
        area.remove();
      }
    });
  });

  // -- dialogs -------------------------------------------------------------
  $$("[data-dialog-open]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var dialog = $(btn.getAttribute("data-dialog-open"));
      if (dialog && dialog.showModal) { dialog.showModal(); }
    });
  });
  $$("[data-dialog-close]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var dialog = btn.closest("dialog");
      if (dialog) { dialog.close(); }
    });
  });
  if (params.get("run") === "1") {
    var runDialog = $("#run-task-dialog");
    if (runDialog && runDialog.showModal) { runDialog.showModal(); }
  }

  // -- pending form state --------------------------------------------------
  $$("form").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var submitter = event.submitter;
      if (!submitter || submitter.disabled) { return; }
      if (submitter.name) {
        var hidden = doc.createElement("input");
        hidden.type = "hidden";
        hidden.name = submitter.name;
        hidden.value = submitter.value;
        form.appendChild(hidden);
      }
      submitter.dataset.label = submitter.textContent;
      submitter.textContent = "Working…";
      submitter.disabled = true;
      window.setTimeout(function () {
        submitter.disabled = false;
        if (submitter.dataset.label) { submitter.textContent = submitter.dataset.label; }
      }, 15000);
    });
  });

  // -- table filters -------------------------------------------------------
  $$("[data-filter-for]").forEach(function (input) {
    var table = doc.getElementById(input.getAttribute("data-filter-for"));
    if (!table) { return; }
    var counter = doc.getElementById(input.getAttribute("data-filter-count") || "");
    function apply() {
      var needle = input.value.trim().toLowerCase();
      var rows = $$("tbody tr", table);
      var shown = 0;
      rows.forEach(function (row) {
        var hit = !needle || row.textContent.toLowerCase().indexOf(needle) !== -1;
        row.hidden = !hit;
        if (hit) { shown += 1; }
      });
      if (counter) { counter.textContent = needle ? shown + " of " + rows.length : ""; }
    }
    input.addEventListener("input", apply);
    input.addEventListener("keydown", function (event) {
      if (event.key === "Escape") { input.value = ""; apply(); }
    });
  });

  // -- relative timestamps -------------------------------------------------
  function relative(iso) {
    var then = Date.parse(iso);
    if (isNaN(then)) { return ""; }
    var seconds = Math.round((Date.now() - then) / 1000);
    if (seconds < 5) { return "just now"; }
    if (seconds < 60) { return seconds + "s ago"; }
    var minutes = Math.round(seconds / 60);
    if (minutes < 60) { return minutes + "m ago"; }
    var hours = Math.round(minutes / 60);
    if (hours < 48) { return hours + "h ago"; }
    return Math.round(hours / 24) + "d ago";
  }
  function refreshTimes() {
    $$("time[data-ts]").forEach(function (el) {
      var rel = relative(el.getAttribute("datetime"));
      if (rel) { el.textContent = rel; }
    });
  }
  refreshTimes();
  window.setInterval(refreshTimes, 30000);

  // -- live execution tables -----------------------------------------------
  $$("[data-live-executions]").forEach(function (table) {
    var limit = table.getAttribute("data-live-executions") || "100";
    var tbody = $("tbody", table);
    if (!tbody) { return; }
    var scope = table.closest(".panel") || doc;
    var status = $("[data-live-status]", scope);
    var pause = $("[data-live-pause]", scope);
    var paused = false;
    function note(text, tone) {
      if (!status) { return; }
      status.textContent = text;
      if (tone) { status.dataset.tone = tone; } else { status.removeAttribute("data-tone"); }
    }
    function refresh() {
      if (paused || doc.hidden) { return; }
      fetch("/partials/executions?limit=" + encodeURIComponent(limit), { headers: { Accept: "text/html" } })
        .then(function (response) {
          if (!response.ok) { note("refresh failed (" + response.status + ")", "warn"); return null; }
          return response.text();
        })
        .then(function (markup) {
          if (markup === null || markup === tbody.innerHTML) { return; }
          tbody.innerHTML = markup;
          note("updated " + relative(new Date().toISOString()), "ok");
          refreshTimes();
        })
        .catch(function () { note("offline", "warn"); });
    }
    if (pause) {
      pause.addEventListener("click", function () {
        paused = !paused;
        pause.textContent = paused ? "Resume" : "Pause";
        note(paused ? "paused" : "resumed", paused ? "muted" : "ok");
        if (!paused) { refresh(); }
      });
    }
    refresh();
    window.setInterval(refresh, 5000);
  });

  // -- command palette -----------------------------------------------------
  var palette = $("#command-palette");
  if (palette) {
    var input = $("#palette-input", palette);
    var items = $$("[data-palette-item]", palette);
    var selected = 0;
    function visibleItems() {
      return items.filter(function (item) { return !item.hidden; });
    }
    function select(index) {
      var list = visibleItems();
      if (!list.length) { return; }
      selected = Math.max(0, Math.min(index, list.length - 1));
      list.forEach(function (item, i) {
        item.setAttribute("aria-selected", i === selected ? "true" : "false");
      });
    }
    function filterItems() {
      var needle = input.value.trim().toLowerCase();
      items.forEach(function (item) {
        item.hidden = !!needle && item.textContent.toLowerCase().indexOf(needle) === -1;
      });
      selected = 0;
      select(0);
    }
    function openPalette() {
      palette.showModal();
      input.value = "";
      filterItems();
      input.focus();
    }
    function activate() {
      var item = visibleItems()[selected];
      if (!item) { return; }
      var link = $("a", item);
      if (link) { window.location.href = link.href; return; }
      item.click();
      palette.close();
    }
    input.addEventListener("input", filterItems);
    input.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown") { event.preventDefault(); select(selected + 1); }
      else if (event.key === "ArrowUp") { event.preventDefault(); select(selected - 1); }
      else if (event.key === "Enter") { event.preventDefault(); activate(); }
    });
    $$("[data-palette-open]").forEach(function (btn) { btn.addEventListener("click", openPalette); });
    doc.addEventListener("keydown", function (event) {
      var active = doc.activeElement;
      var typing = active && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName);
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        openPalette();
      } else if (event.key === "/" && !typing) {
        var firstFilter = $("[data-filter-for]");
        if (firstFilter) { event.preventDefault(); firstFilter.focus(); }
      }
    });
    palette.addEventListener("click", function (event) {
      if (event.target === palette) { palette.close(); }
    });
  }

  // -- live event stream on execution detail --------------------------------
  var eventsList = doc.getElementById("sse-events");
  if (eventsList) {
    var executionId = eventsList.getAttribute("data-execution-id");
    var types = JSON.parse(eventsList.getAttribute("data-event-types") || "[]");
    var since = parseInt(eventsList.getAttribute("data-since") || "0", 10);
    var terminal = eventsList.getAttribute("data-terminal") === "1";
    var status = doc.getElementById("sse-status");
    var pauseBtn = doc.getElementById("sse-pause");
    var autoscroll = doc.getElementById("sse-autoscroll");
    var filterSelect = doc.getElementById("sse-filter");
    var source = null;
    var paused = false;
    var seen = Object.create(null);

    function setStatus(text, tone) {
      if (!status) { return; }
      status.textContent = text;
      if (tone) { status.dataset.tone = tone; } else { status.removeAttribute("data-tone"); }
    }
    function applyFilter() {
      var wanted = filterSelect ? filterSelect.value : "";
      $$("li", eventsList).forEach(function (li) {
        li.hidden = !!wanted && li.getAttribute("data-type") !== wanted;
      });
    }
    function append(frame) {
      var payload;
      try { payload = JSON.parse(frame.data); } catch (err) { payload = { raw: frame.data }; }
      var seq = payload && payload.seq != null ? String(payload.seq) : (frame.lastEventId || "");
      if (seq && seen[seq]) { return; }
      if (seq) { seen[seq] = true; since = Math.max(since, parseInt(seq, 10) || 0); }
      var type = (payload && payload.type) || frame.type || "message";
      var item = doc.createElement("li");
      var tone = /failed|cancelled|needs_review/.test(type) ? "bad"
        : /started|running/.test(type) ? "warn"
        : /completed|succeeded/.test(type) ? "ok" : "";
      item.setAttribute("data-type", type);
      if (tone) { item.dataset.tone = tone; }

      var head = doc.createElement("div");
      head.className = "event-head";
      var badge = doc.createElement("span");
      badge.className = "badge";
      badge.textContent = type;
      head.appendChild(badge);
      var meta = doc.createElement("span");
      meta.className = "muted";
      meta.textContent = (seq ? "#" + seq : "") + (payload && payload.ts ? " · " + payload.ts : "");
      head.appendChild(meta);
      item.appendChild(head);

      var body = doc.createElement("pre");
      body.className = "json";
      body.textContent = JSON.stringify(payload && payload.payload != null ? payload.payload : payload, null, 2);
      item.appendChild(body);
      eventsList.appendChild(item);

      if (filterSelect) {
        var exists = Array.prototype.some.call(filterSelect.options, function (opt) { return opt.value === type; });
        if (!exists) {
          var opt = doc.createElement("option");
          opt.value = type;
          opt.textContent = type;
          filterSelect.appendChild(opt);
        }
      }
      applyFilter();
      if (!autoscroll || autoscroll.checked) { eventsList.scrollTop = eventsList.scrollHeight; }
    }
    function connect() {
      if (source || terminal || paused) { return; }
      setStatus("connecting…");
      source = new EventSource("/executions/" + encodeURIComponent(executionId) + "/events?since_seq=" + since);
      types.forEach(function (type) { source.addEventListener(type, append); });
      source.onmessage = append;
      source.onopen = function () { setStatus("live", "ok"); };
      source.onerror = function () {
        if (terminal) {
          setStatus("stream ended", "muted");
          source.close();
          source = null;
        } else {
          setStatus("reconnecting…", "warn");
        }
      };
    }
    if (pauseBtn) {
      pauseBtn.addEventListener("click", function () {
        paused = !paused;
        pauseBtn.textContent = paused ? "Resume" : "Pause";
        if (paused) {
          if (source) { source.close(); source = null; }
          setStatus("paused", "warn");
        } else {
          setStatus("connecting…");
          connect();
        }
      });
    }
    if (filterSelect) { filterSelect.addEventListener("change", applyFilter); }
    if (terminal) { setStatus("stream ended (execution is finished)", "muted"); }
    connect();
  }
})();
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


def _table(
    headers: list[str],
    rows: list[str],
    *,
    empty: str = "Nothing recorded yet.",
    table_id: str = "",
    table_attrs: str = "",
) -> str:
    if not rows:
        return f'<p class="muted">{_esc(empty)}</p>'
    head = "".join(f"<th>{_esc(header)}</th>" for header in headers)
    body = "".join(rows)
    identity = f' id="{_esc(table_id)}"' if table_id else ""
    return (
        f'<div class="table-wrap"><table{identity}{table_attrs}><thead><tr>'
        f"{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def _row(*cells: str) -> str:
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def _kv(pairs: list[tuple[str, Any]]) -> str:
    items = "".join(f"<dt>{_esc(key)}</dt><dd>{value}</dd>" for key, value in pairs)
    return f'<dl class="kv">{items}</dl>'


def _time(value: Any) -> str:
    if not value:
        return ""
    text = str(value)
    return (
        f'<time datetime="{_esc(text)}" data-ts title="{_esc(text)}">{_esc(text)}</time>'
    )


def _copy_button(value: Any, label: str = "copy") -> str:
    text = "" if value is None else str(value)
    if not text:
        return ""
    return (
        f'<button class="secondary small" type="button" data-copy="{_esc(text)}" '
        f'title="Copy {_esc(text)}">{_esc(label)}</button>'
    )


def _filter_input(table_id: str, placeholder: str = "Filter…") -> str:
    return (
        f'<label class="filter"><input type="search" data-filter-for="{_esc(table_id)}" '
        f'data-filter-count="{_esc(table_id)}-count" placeholder="{_esc(placeholder)}" '
        f'aria-label="{_esc(placeholder)}"></label>'
        f'<span class="muted small" id="{_esc(table_id)}-count"></span>'
    )


def _execution_rows(executions: list[dict[str, Any]]) -> str:
    return "".join(
        _row(
            _link(f"/executions/{quote(str(item.get('id')), safe='')}", item.get("id")),
            _badge(item.get("state")),
            _link(f"/plans/{quote(str(item.get('plan_id')), safe='')}", item.get("plan_id"))
            if item.get("plan_id")
            else "",
            _esc(item.get("provider_instance_id")),
            _time(item.get("created_at")),
        )
        for item in executions
    )


def _command_palette() -> str:
    entries = [
        ("Home", "/", "Dashboard overview and task runner"),
        ("Executions", "/executions", "Durable execution records"),
        ("Resources", "/resources", "Providers, accounts and observed health"),
        ("Discussions", "/discussions", "Parallel seat deliberation"),
        ("Agents", "/agents", "AgentSpec versions"),
        ("Approvals", "/approvals", "Approval records"),
        ("Settings", "/settings", "Configuration editor"),
        ("Run a task", "/?run=1", "Open the task dialog"),
    ]
    items = "".join(
        f'<li data-palette-item><a href="{href}"><span>{_esc(label)}</span>'
        f'<span class="muted small">{_esc(hint)}</span></a></li>'
        for label, href, hint in entries
    )
    return (
        '<dialog id="command-palette" class="palette" aria-label="Command palette">'
        '<input id="palette-input" type="search" placeholder="Jump to a page or action…" '
        'autocomplete="off" aria-label="Filter commands">'
        f'<ul id="palette-list">{items}</ul></dialog>'
    )


def _layout(title: str, body: str, *, active: str = "") -> str:
    nav_items = [
        ("/", "Home"),
        ("/executions", "Executions"),
        ("/resources", "Resources"),
        ("/discussions", "Discussions"),
        ("/agents", "Agents"),
        ("/approvals", "Approvals"),
        ("/settings", "Settings"),
    ]
    def nav_link(href: str, label: str) -> str:
        css_class = ' class="active"' if href == active else ""
        return f'<a href="{href}"{css_class}>{label}</a>'

    nav = "".join(nav_link(href, label) for href, label in nav_items)
    header_tools = (
        '<div class="header-tools">'
        '<button class="icon-button" type="button" data-palette-open>Jump <kbd>Ctrl K</kbd></button>'
        '<button class="icon-button" type="button" data-theme-toggle aria-pressed="false">Dark mode</button>'
        "</div>"
    )
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_esc(title)} · AI Orchestrator</title>"
        '<script>try{var t=localStorage.getItem("ao-theme");if(t)document.documentElement.dataset.theme=t;}catch(e){}</script>'
        f"<style>{CSS}</style></head><body>"
        f'<header><a class="brand" href="/">AI Orchestrator <span class="brand-mark">local</span></a>'
        f"<nav>{nav}</nav>{header_tools}</header>"
        f"<main>{body}</main>"
        "<footer>local control plane · sqlite wal · sse event stream</footer>"
        f"{_command_palette()}"
        '<div class="toasts" aria-live="polite"></div>'
        f"<script>{APP_JS}</script>"
        "</body></html>"
    )


def _page(title: str, body: str, *, active: str = "") -> HTMLResponse:
    return HTMLResponse(_layout(title, body, active=active), headers={"Cache-Control": "no-store"})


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


# -- form helpers --------------------------------------------------------------


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "on", "yes"}


def _split_csv(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in str(raw).replace("\n", ",").split(",") if part.strip()]


def _parse_int(name: str, raw: Any, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{name} must be at most {maximum}")
    return value


def _parse_float(name: str, raw: Any) -> float:
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be a number") from exc


def _parse_json_list(name: str, raw: str | None) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{name} must be a JSON list") from exc
    if not isinstance(parsed, list):
        raise ConfigError(f"{name} must be a JSON list")
    return [str(item) for item in parsed]


def _options(values: list[tuple[str, str]], selected: str | None = None) -> str:
    out = []
    for value, label in values:
        sel = " selected" if str(value) == str(selected or "") else ""
        out.append(f'<option value="{_esc(value)}"{sel}>{_esc(label)}</option>')
    return "".join(out)


def _error_banner(error: str) -> str:
    return f'<p class="error-banner">{_esc(error)}</p>' if error else ""


def _success_banner(message: str) -> str:
    return f'<p class="success-banner">{_esc(message)}</p>' if message else ""


def _all_enabled_instances(service: Any) -> list[str]:
    resources = _call(service.list_resources)
    ids: list[str] = []
    for resource in resources:
        if not resource.get("enabled", True):
            continue
        for instance in resource.get("instances") or []:
            if instance.get("enabled", True) and instance.get("id"):
                ids.append(str(instance["id"]))
    return ids


def _agent_specs(service: Any) -> list[dict[str, Any]]:
    lister = _optional(service, "list_agent_specs")
    if lister is None:
        return []
    try:
        return [dict(item) for item in (_call(lister) or [])]
    except OrchestratorError:
        return []


def _task_form(service: Any) -> str:
    instances = _all_enabled_instances(service)
    specs = _agent_specs(service)
    instance_options = [("", "auto (smallest capable)")] + [(item, item) for item in instances]
    spec_options = [("", "none")] + [
        (str(spec.get("id")), f"{spec.get('name')} ({spec.get('role')})") for spec in specs
    ]
    return (
        '<form class="stack" method="post" action="/tasks">'
        '<div class="field"><label for="goal">Goal</label>'
        '<textarea id="goal" name="goal" required '
        'placeholder="e.g. Summarize this README in three bullets"></textarea></div>'
        '<div class="form-grid">'
        '<div class="field"><label for="domains">Domains (optional)</label>'
        '<input type="text" id="domains" name="domains" placeholder="general, code">'
        '<span class="hint">Comma separated; inferred from the goal when empty.</span></div>'
        '<div class="field"><label for="confidentiality">Confidentiality</label>'
        '<select id="confidentiality" name="confidentiality">'
        + _options([("public", "public"), ("confidential", "confidential")], "public")
        + "</select></div>"
        '<div class="field"><label for="preferred_instance">Preferred instance</label>'
        f'<select id="preferred_instance" name="preferred_instance">{_options(instance_options)}</select></div>'
        '<div class="field"><label for="agent_spec_id">Agent spec</label>'
        f'<select id="agent_spec_id" name="agent_spec_id">{_options(spec_options)}</select></div>'
        "</div>"
        '<div class="row"><button type="submit" name="action" value="run">Plan &amp; run</button>'
        '<button class="secondary" type="submit" name="action" value="plan">Plan only</button>'
        '<a class="small" href="/settings">configure resources</a></div>'
        "</form>"
    )


# -- pages ---------------------------------------------------------------------


def _canvas_instances(service: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for resource in _call(service.list_resources):
        if not resource.get("enabled", True):
            continue
        for instance in resource.get("instances") or []:
            if instance.get("enabled", True) and instance.get("id"):
                result.append(
                    {
                        "id": str(instance["id"]),
                        "resource_id": str(resource.get("id") or ""),
                        "type": str(resource.get("type") or ""),
                        "adapter": str(resource.get("adapter") or ""),
                        "endpoint": dict(instance.get("endpoint") or {}),
                        "process": dict(instance.get("process") or {}),
                    }
                )
    return result


def _canvas_page(service: Any, *, error: str = "", status_code: int = 200) -> HTMLResponse:
    graph = load_canvas_graph(service.config.db_path)
    body = (
        (_error_banner(error) if error else "")
        + canvas_html(graph, _canvas_instances(service), KNOWN_EVENT_TYPES)
    )
    return HTMLResponse(
        _layout("Flow", body, active="/"), status_code=status_code
    )


def _canvas_chain_requirements(graph: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    chain = [node for node in ordered_chain(graph) if node.get("enabled", True)]
    domains: list[str] = []
    confidentiality = "public"
    preferred: str | None = None
    for node in chain:
        cfg = node.get("config") or {}
        for domain in cfg.get("domains") or []:
            if domain not in domains:
                domains.append(str(domain))
        if str(cfg.get("confidentiality") or "") == "confidential":
            confidentiality = "confidential"
        if node.get("instance_id") and preferred is None:
            preferred = str(node["instance_id"])
    requirements: dict[str, Any] = {}
    if domains:
        requirements["domains"] = domains
    if confidentiality != "public":
        requirements["confidentiality"] = confidentiality
    if preferred:
        requirements["preferred_instance"] = preferred
    return requirements, preferred


def _canvas_node_config(service: Any, payload: dict[str, Any]) -> dict[str, Any]:
    node = payload.get("node")
    form = payload.get("form")
    if not isinstance(node, dict) or not isinstance(form, dict):
        raise ConfigError("node and form objects are required")
    node_type = str(node.get("type") or "")
    if node_type not in {"goal", "api", "cli", "browser"}:
        raise ConfigError(f"unsupported node type {node_type!r}")
    graph = load_canvas_graph(service.config.db_path)
    node_id = str(node.get("id") or "").strip()
    existing = next((item for item in graph["nodes"] if item["id"] == node_id), None)
    if existing is None:
        # Node created in the browser; accept it through the same validator.
        saved = save_canvas_graph(service.config.db_path, {**graph, "nodes": [*graph["nodes"], node]})
        existing = next(item for item in saved["nodes"] if item["id"] == node_id)
        graph = saved
    instance_id = str(form.get("instance_id") or "").strip()
    resource_id = str(form.get("resource_id") or "").strip()
    if node_type != "goal" and not instance_id:
        if not resource_id:
            raise ConfigError("resource ID is required to configure a node")
        cfg = service.config
        existing_instance_id = str(form.get("instance_id") or "") or f"{resource_id}:default"
        if cfg.instance(existing_instance_id) is not None:
            raise ConflictError(f"provider instance {existing_instance_id!r} already exists")
        form = {**form, "instance_id": existing_instance_id}
        updated = _persist_config(service, _add_resource_from_form(cfg, form))
        instance = updated.instance(existing_instance_id)
        instance_id = existing_instance_id
        resource_id = instance.resource_id if instance else resource_id
    merged = {
        **existing,
        "label": str(node.get("label") or existing["label"])[:80],
        "role": str(node.get("role") or existing["role"])[:40],
        "enabled": bool(node.get("enabled", True)),
        "instance_id": instance_id or None,
        "resource_id": resource_id or None,
        "config": node.get("config") if isinstance(node.get("config"), dict) else existing["config"],
    }
    graph["nodes"] = [merged if item["id"] == node_id else item for item in graph["nodes"]]
    graph = save_canvas_graph(service.config.db_path, graph)
    return {"graph": graph, "node": merged, "instances": _canvas_instances(service)}



def _executions_page(service: Any) -> HTMLResponse:
    executions = _call(service.list_executions, 100)
    body = (
        '<div class="row" style="justify-content: space-between"><h1>Executions</h1>'
        '<a class="small" href="/executions">refresh</a></div>'
        '<section class="panel">'
        '<div class="toolbar">'
        f'<div class="tools">{_filter_input("executions-table", "Filter executions…")}</div>'
        '<div class="tools"><span class="muted small" data-live-status>live</span>'
        '<button class="secondary small" type="button" data-live-pause>Pause</button></div>'
        "</div>"
        + _table(
            ["ID", "State", "Plan", "Instance", "Created"],
            _execution_rows(executions),
            table_id="executions-table",
            table_attrs=' data-live-executions="100"',
        )
        + "</section>"
    )
    return _page("Executions", body, active="/executions")


def _event_panel(
    execution_id: str, since_seq: int, event_types: list[str], *, terminal: bool = False
) -> str:
    types = sorted({*KNOWN_EVENT_TYPES, *event_types})
    type_options = "".join(
        f'<option value="{_esc(item)}">{_esc(item)}</option>' for item in types
    )
    return (
        '<section class="panel"><div class="toolbar">'
        '<h2 style="margin:0">Live events</h2>'
        '<div class="tools">'
        '<span class="muted small" id="sse-status">connecting…</span>'
        f'<select id="sse-filter" aria-label="Filter event types">'
        f'<option value="">All event types</option>{type_options}</select>'
        '<label class="check"><input type="checkbox" id="sse-autoscroll" checked> Auto-scroll</label>'
        '<button class="secondary small" type="button" id="sse-pause">Pause</button>'
        "</div></div>"
        '<p class="muted small">Streams new events from '
        f"<code>/executions/{_esc(execution_id)}/events?since_seq={int(since_seq)}</code></p>"
        f'<ol class="events" id="sse-events" data-execution-id="{_esc(execution_id)}" '
        f'data-event-types="{_esc(json.dumps(types))}" data-since="{int(since_seq)}" '
        f'data-terminal="{1 if terminal else 0}"></ol>'
        "</section>"
    )


def _execution_detail_page(service: Any, execution_id: str) -> HTMLResponse:
    record = _call(service.get_execution, execution_id)
    execution = record.get("execution") or {}
    plan = record.get("plan") or {}
    state = execution.get("state")

    header = (
        '<div class="row" style="justify-content: space-between">'
        f'<h1>Execution <span class="id">{_esc(execution_id)}</span></h1>'
        f"<div class='row'>{_badge(state)}{_copy_button(execution_id)}"
        f'<a class="small" href="/executions">all executions</a></div></div>'
    )

    summary = _kv(
        [
            ("State", _badge(state)),
            ("Plan", _link(f"/plans/{quote(str(plan.get('id') or execution.get('plan_id')), safe='')}", plan.get("id") or execution.get("plan_id"))),
            ("Instance", _esc(execution.get("provider_instance_id")) + " " + _copy_button(execution.get("provider_instance_id"))),
            ("Workspace", _esc(execution.get("workspace")) + " " + _copy_button(execution.get("workspace"))),
            ("Created", _time(execution.get("created_at"))),
            ("Updated", _time(execution.get("updated_at"))),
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
            _time(item.get("started_at")),
            _time(item.get("finished_at")),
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
            _time(item.get("created_at")),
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
            f'<code>{_esc(item.get("path"))}</code> {_copy_button(item.get("path"))}',
            _esc(item.get("bytes")),
            f'<code>{_esc(str(item.get("sha256") or "")[:16])}</code>',
            _time(item.get("created_at")),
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
            _time(item.get("ts")),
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
            'onsubmit="return confirm(\'Cancel this execution?\')">'
            '<button class="danger" type="submit">Cancel execution</button></form>'
            "</section>"
        )

    last_seq = max((int(item.get("seq") or 0) for item in events), default=0)
    observed_types = [str(item.get("type")) for item in events if item.get("type")]
    sse = _event_panel(
        execution_id, last_seq, observed_types, terminal=state in TERMINAL_STATES
    )

    body = header + f'<section class="panel">{summary}</section>' + plan_block + attempts_block
    body += verification_block + artifact_block + result_block + event_block + sse + cancel_block
    return _page(f"Execution {execution_id}", body, active="/executions")


def _resources_page(service: Any, *, checked: bool = False) -> HTMLResponse:
    resources = _call(service.list_resources)
    rows: list[str] = []
    for resource in resources:
        instances = resource.get("instances") or []
        resource_link = _link(
            f"/settings#resource-{quote(str(resource.get('id')), safe='')}",
            resource.get("id"),
        )
        if not instances:
            rows.append(
                _row(
                    resource_link,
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
                    resource_link,
                    _esc(resource.get("type")),
                    _esc(resource.get("adapter")),
                    _badge("enabled" if resource.get("enabled") else "disabled"),
                    _esc(instance.get("id")),
                    _badge(state.get("status")),
                    _time(state.get("cooldown_until")),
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
        '<div class="row">'
        f'{_link("/settings", "Add or edit providers")}'
        '<form class="inline" method="post" action="/resources/health">'
        '<button class="secondary" type="submit">Run health check</button></form></div></div>'
        f"{banner}"
        '<section class="panel">'
        '<div class="toolbar"><h2 style="margin:0">Declared resources and observed state</h2>'
        f'<div class="tools">{_filter_input("resources-table", "Filter resources…")}</div></div>'
        '<p class="muted small">Declared configuration lives in '
        f'<code>{_esc(service.config.source_path or "memory")}</code> and is editable from Settings.</p>'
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
            table_id="resources-table",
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
            f'<form class="inline" method="post" action="{run_action}">'
            '<button class="secondary" type="submit">Re-run discussion</button></form>'
        )
    else:
        run_block = (
            f'<form class="inline" method="post" action="{run_action}">'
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


def _plan_page(
    plan: dict[str, Any],
    service: Any | None = None,
    *,
    error: str = "",
    status_code: int = 200,
) -> HTMLResponse:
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
    body += _error_banner(error)
    action_path = f"/plans/{quote(str(plan_id), safe='')}"
    approved_approval = None
    if service is not None:
        lister = _optional(service, "list_approvals")
        if lister is not None:
            try:
                for approval in _call(lister, "plan", plan_id) or []:
                    if approval.get("decision") == "approved":
                        approved_approval = approval
                        break
            except OrchestratorError:
                approved_approval = None
    if plan.get("approval_required"):
        if approved_approval:
            actions = (
                '<section class="panel"><h2>Approval &amp; execution</h2>'
                f'<p>{_badge("approved")} Approval <code>{_esc(approved_approval.get("id"))}</code> '
                f'by {_esc(approved_approval.get("actor"))}</p>'
                f'<form method="post" action="{_esc(action_path)}/execute">'
                f'<input type="hidden" name="approval_id" value="{_esc(approved_approval.get("id"))}">'
                '<button type="submit">Execute approved plan</button></form></section>'
            )
        else:
            actions = (
                '<section class="panel"><h2>Approval required</h2>'
                '<p class="muted small">This plan needs a durable approval before execution.</p>'
                f'<form class="stack" method="post" action="{_esc(action_path)}/approve">'
                '<div class="form-grid">'
                + _field("Actor", _text_input("actor", "operator"))
                + _field("Reasons", _text_input("reasons", "reviewed the plan"))
                + "</div>"
                '<div class="row"><button type="submit">Approve plan</button></div>'
                "</form></section>"
            )
    else:
        actions = (
            '<section class="panel"><h2>Execute</h2>'
            f'<form method="post" action="{_esc(action_path)}/execute">'
            '<button type="submit">Execute plan</button></form></section>'
        )
    body += actions + requirements_block + ranked_block + candidates_block
    return HTMLResponse(
        _layout(f"Plan {plan_id}", body, active="/executions"), status_code=status_code
    )


# -- settings / configuration --------------------------------------------------


def _config_path(service: Any) -> Path:
    source = getattr(getattr(service, "config", None), "source_path", None)
    if source is None:
        raise ConfigError("the running service has no config file to save to")
    return Path(source)


def _persist_config(service: Any, config: OrchestratorConfig) -> OrchestratorConfig:
    loaded = save_config_file(config, _config_path(service))
    reloader = _optional(service, "reload_config")
    if reloader is not None:
        reloader(loaded)
    return loaded


def _apply_config_text(service: Any, text: str) -> OrchestratorConfig:
    loaded = save_config_text(text, _config_path(service))
    reloader = _optional(service, "reload_config")
    if reloader is not None:
        reloader(loaded)
    return loaded


def _checkbox(name: str, label: str, checked: bool) -> str:
    mark = " checked" if checked else ""
    return (
        f'<label class="check"><input type="checkbox" name="{_esc(name)}" '
        f'value="1"{mark}> {_esc(label)}</label>'
    )


def _field(label: str, control: str, hint: str = "") -> str:
    hint_html = f'<span class="hint">{_esc(hint)}</span>' if hint else ""
    return f'<div class="field"><label>{_esc(label)}</label>{control}{hint_html}</div>'


def _text_input(name: str, value: Any, *, placeholder: str = "", type_: str = "text") -> str:
    return (
        f'<input type="{type_}" name="{_esc(name)}" value="{_esc(value)}" '
        f'placeholder="{_esc(placeholder)}">'
    )


def _select_input(name: str, options: list[tuple[str, str]], selected: Any) -> str:
    return f'<select name="{_esc(name)}">{_options(options, str(selected or ""))}</select>'


def _resource_settings_card(resource: ResourceConfig, instances: list[ProviderInstanceConfig]) -> str:
    caps = resource.capabilities or {}
    privacy = resource.privacy or {}
    selection = resource.selection or {}
    features = caps.get("features") or {}
    enabled_features = [str(key) for key, value in features.items() if value]
    type_options = [(item, item) for item in sorted(KNOWN_RESOURCE_TYPES)]
    adapter_options = [(item, item) for item in sorted(KNOWN_ADAPTERS)]
    cost_options = [
        ("free", "free"),
        ("free_or_byok", "free_or_byok"),
        ("included", "included"),
        ("byok", "byok"),
        ("paid", "paid"),
        ("unknown", "unknown"),
    ]
    privacy_options = [
        ("suitable", "suitable (confidential ok)"),
        ("review_required", "review_required"),
        ("public", "public"),
        ("unknown", "unknown"),
    ]
    action = f"/settings/resources/{quote(resource.id, safe='')}"
    form = (
        f'<form class="stack" method="post" action="{_esc(action)}">'
        '<div class="form-grid">'
        + _field("Resource ID", f'<input type="text" value="{_esc(resource.id)}" disabled>')
        + _field("Type", _select_input("type", type_options, resource.type))
        + _field("Adapter", _select_input("adapter", adapter_options, resource.adapter))
        + _field("Domains", _text_input("domains", ", ".join(caps.get("domains") or []), placeholder="general, code"))
        + _field("Enabled features", _text_input("features", ", ".join(enabled_features), placeholder="streaming"))
        + _field("Strength tier", _text_input("strength_tier", selection.get("strength_tier", 3), type_="number"))
        + _field("Cost tier", _select_input("cost_tier", cost_options, selection.get("cost_tier", "unknown")))
        + _field("Confidentiality", _select_input("confidentiality", privacy_options, privacy.get("confidentiality", "unknown")))
        + _field("Training policy", _text_input("training", privacy.get("training", ""), placeholder="provider_dependent"))
        + _field("Retention policy", _text_input("retention", privacy.get("retention", ""), placeholder="unknown"))
        + "</div>"
        '<div class="row">'
        + _checkbox("enabled", "Resource enabled", bool(resource.enabled))
        + '<button type="submit">Save resource</button>'
        "</div></form>"
        f'<form method="post" action="{_esc(action)}/delete" '
        'onsubmit="return confirm(\'Delete this resource and its instances?\')">'
        '<button class="danger small" type="submit">Delete resource</button></form>'
    )

    instance_forms = []
    for instance in instances:
        instance_forms.append(_instance_settings_form(resource, instance))
    instances_block = (
        '<div class="subpanel"><h3>Provider instances / accounts</h3>'
        + ("".join(instance_forms) if instance_forms else '<p class="muted small">No instances declared for this resource.</p>')
        + "</div>"
    )
    return (
        f'<details class="resource-card" open id="resource-{quote(resource.id, safe="")}">'
        f'<summary>{_esc(resource.id)} '
        f'<span class="muted small">({_esc(resource.type)} · {_esc(resource.adapter)})</span></summary>'
        f'<div class="resource-body">{form}{instances_block}</div></details>'
    )


def _instance_settings_form(
    resource: ResourceConfig, instance: ProviderInstanceConfig
) -> str:
    auth = instance.auth or {}
    endpoint = instance.endpoint or {}
    limits = instance.limits or {}
    process = instance.process or {}
    action = f"/settings/instances/{quote(instance.id, safe='')}"
    secret_refs = ", ".join(str(ref) for ref in (auth.get("secret_refs") or []))
    method_options = [
        ("none", "none"),
        ("api_key_env", "api_key_env"),
        ("api_key_file", "api_key_file"),
    ]
    input_mode_options = [("auto", "auto"), ("stdin", "stdin"), ("arg", "arg")]
    fields = [
        _field("Instance ID", f'<input type="text" value="{_esc(instance.id)}" disabled>'),
        _field("Auth method", _select_input("auth_method", method_options, auth.get("method", "none"))),
        _field("Secret refs", _text_input("secret_refs", secret_refs, placeholder="env:OPENAI_API_KEY"), "References only, never raw keys."),
        _field("Base URL", _text_input("base_url", endpoint.get("base_url", ""), placeholder="https://api.openai.com/v1")),
        _field("Model", _text_input("model", endpoint.get("model", ""), placeholder="gpt-4o-mini")),
        _field("Temperature", _text_input("temperature", endpoint.get("temperature", ""), placeholder="0", type_="number")),
        _field("Max tokens", _text_input("max_tokens", endpoint.get("max_tokens", ""), placeholder="512", type_="number")),
        _field("Concurrency", _text_input("concurrency", limits.get("concurrency", 1), type_="number")),
    ]
    if resource.adapter == "cli_subprocess":
        fields.extend(
            [
                _field("Command", _text_input("process_command", process.get("command", ""), placeholder="opencode")),
                _field("Args (JSON list)", _text_input("process_args", json.dumps(process.get("args") or []), placeholder='["run", "--auto"]')),
                _field("Input mode", _select_input("process_input_mode", input_mode_options, process.get("input_mode", "auto"))),
                _field("Timeout seconds", _text_input("process_timeout_seconds", process.get("timeout_seconds", ""), placeholder="600")),
            ]
        )
    elif resource.adapter == "browser":
        fields.extend(
            [
                _field("Profile directory", _text_input("profile_dir", process.get("profile_dir", ""), placeholder="~/.local/share/ai-orchestrator/profiles/work")),
                _checkbox("manual_auth", "Manual login / CAPTCHA", bool(process.get("manual_auth", False))),
                _checkbox("headless", "Headless", bool(process.get("headless", True))),
            ]
        )
    return (
        f'<form class="subpanel" method="post" action="{_esc(action)}">'
        f'<div class="row"><strong>{_esc(instance.id)}</strong>'
        + _checkbox("enabled", "Enabled", bool(instance.enabled))
        + "</div>"
        '<div class="form-grid">' + "".join(fields) + "</div>"
        '<div class="row"><button class="small" type="submit">Save instance</button></div>'
        "</form>"
        f'<form method="post" action="{_esc(action)}/delete" '
        'onsubmit="return confirm(\'Delete this provider instance?\')">'
        '<button class="danger small" type="submit">Delete instance</button></form>'
    )


def _add_resource_form() -> str:
    type_options = [(item, item) for item in sorted(KNOWN_RESOURCE_TYPES)]
    adapter_options = [(item, item) for item in sorted(KNOWN_ADAPTERS)]
    cost_options = [
        ("free_or_byok", "free_or_byok"),
        ("free", "free"),
        ("byok", "byok"),
        ("included", "included"),
        ("paid", "paid"),
        ("unknown", "unknown"),
    ]
    privacy_options = [
        ("review_required", "review_required"),
        ("suitable", "suitable (confidential ok)"),
        ("public", "public"),
        ("unknown", "unknown"),
    ]
    return (
        '<details class="panel"><summary style="cursor:pointer;font-weight:700">Add a resource / provider</summary>'
        '<form class="stack" method="post" action="/settings/resources/add" style="margin-top:1rem">'
        '<div class="form-grid">'
        + _field("Resource ID", _text_input("resource_id", "", placeholder="groq-main"))
        + _field("Type", _select_input("type", type_options, "llm_api"))
        + _field("Adapter", _select_input("adapter", adapter_options, "openai_compatible"))
        + _field("Domains", _text_input("domains", "general, code"))
        + _field("Enabled features", _text_input("features", "streaming"))
        + _field("Strength tier", _text_input("strength_tier", "3", type_="number"))
        + _field("Cost tier", _select_input("cost_tier", cost_options, "free_or_byok"))
        + _field("Confidentiality", _select_input("confidentiality", privacy_options, "review_required"))
        + _field("Instance ID", _text_input("instance_id", "", placeholder="groq-main:default"))
        + _field("Secret reference", _text_input("secret_ref", "", placeholder="env:GROQ_API_KEY"), "Use env:NAME or file:PATH; a bare name becomes env:NAME.")
        + _field("Base URL", _text_input("base_url", "", placeholder="https://api.groq.com/openai/v1"))
        + _field("Model", _text_input("model", "", placeholder="openai/gpt-oss-20b"))
        + _field("Temperature", _text_input("temperature", "0", type_="number"))
        + _field("Max tokens", _text_input("max_tokens", "", placeholder="512", type_="number"))
        + _field("Concurrency", _text_input("concurrency", "1", type_="number"))
        + _field("CLI command", _text_input("process_command", "", placeholder="opencode"))
        + _field("CLI args (JSON list)", _text_input("process_args", "", placeholder='["run", "--auto"]'))
        + _field("CLI input mode", _select_input("process_input_mode", [("auto", "auto"), ("stdin", "stdin"), ("arg", "arg")], "auto"))
        + "</div>"
        '<div class="row">' + _checkbox("enabled", "Resource and instance enabled", True)
        + '<button type="submit">Add provider</button></div>'
        "</form></details>"
    )


def _settings_page(
    service: Any,
    *,
    message: str = "",
    error: str = "",
    raw_text: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    config: OrchestratorConfig = service.config
    source = config.source_path or "(no config file)"
    global_form = (
        '<section class="panel"><h2>Global configuration</h2>'
        f'<p class="muted small">Config file: <code>{_esc(source)}</code> '
        f'{_copy_button(source, "copy path")} '
        "Saved changes are validated and hot-reloaded for new plans.</p>"
        '<form class="stack" method="post" action="/settings">'
        "<h3>Storage &amp; limits</h3>"
        '<div class="form-grid">'
        + _field("Database path", _text_input("db_path", config.db_path))
        + _field("Artifact directory", _text_input("artifact_dir", config.artifact_dir))
        + _field("Adapter timeout (seconds)", _text_input("adapter_timeout_seconds", config.adapter_timeout_seconds, type_="number"))
        + _field("Max event bytes", _text_input("max_event_bytes", config.max_event_bytes, type_="number"))
        + _field("Max artifact bytes", _text_input("max_artifact_bytes", config.max_artifact_bytes, type_="number"))
        + _field("Max attempts", _text_input("max_attempts", config.limits.max_attempts, type_="number"))
        + _field("Hard ceiling", _text_input("hard_ceiling", config.limits.hard_ceiling, type_="number"))
        + _field("Slot reclaim (seconds)", _text_input("slot_reclaim_seconds", config.limits.slot_reclaim_seconds, type_="number"))
        + "</div>"
        "<h3>Failure policy &amp; routing</h3>"
        '<div class="form-grid">'
        + _field("Cooldown seconds", _text_input("cooldown_seconds", ", ".join(str(v) for v in config.failure_policy.cooldown_seconds), placeholder="60, 300, 1800"))
        + _field("Jitter max", _text_input("jitter_max", config.failure_policy.jitter_max, type_="number"))
        + _field("Ranking source", _select_input("ranking_source", [(item, item) for item in sorted(KNOWN_RANKING_SOURCES)], config.routing.ranking_source))
        + "</div>"
        '<div class="row">'
        + _checkbox("quota_disables_account", "Quota exhaustion disables account", config.failure_policy.quota_disables_account)
        + "</div>"
        "<h3>Features</h3>"
        '<div class="row">'
        + _checkbox("feature_system_one_ranker", "System One ranker (Julia)", config.features.system_one_ranker)
        + _checkbox("feature_discussion_table", "Discussion table", config.features.discussion_table)
        + _checkbox("feature_web_dashboard", "Web dashboard", config.features.web_dashboard)
        + _checkbox("feature_browser_resources", "Browser resources", config.features.browser_resources)
        + _checkbox("feature_tunnel", "Tunnel", config.features.tunnel)
        + "</div>"
        "<h3>Web &amp; tunnel</h3>"
        '<div class="form-grid">'
        + _field("Web host", _text_input("web_host", config.web.host))
        + _field("Web port", _text_input("web_port", config.web.port, type_="number"))
        + _field("Agent port", _text_input("tunnel_agent_port", config.tunnel.agent_port, type_="number"))
        + _field("Tunnel restart delay", _text_input("tunnel_restart_delay", config.tunnel.restart_delay, type_="number"))
        + _field("Tunnel max delay", _text_input("tunnel_max_delay", config.tunnel.max_delay, type_="number"))
        + "</div>"
        '<div class="row">' + _checkbox("tunnel_enabled", "Tunnel enabled", config.tunnel.enabled) + "</div>"
        + _field("Tunnel command (one argument per line)", f'<textarea name="tunnel_command" rows="3">{_esc(chr(10).join(config.tunnel.command))}</textarea>')
        + '<div class="row"><button type="submit">Save settings</button></div>'
        "</form></section>"
    )

    by_resource: dict[str, list[ProviderInstanceConfig]] = {}
    for instance in config.provider_instances:
        by_resource.setdefault(instance.resource_id, []).append(instance)
    resource_cards = "".join(
        _resource_settings_card(resource, by_resource.get(resource.id, []))
        for resource in config.resources
    ) or '<p class="muted">No resources declared yet. Add one below.</p>'

    raw_value = raw_text if raw_text is not None else config_to_toml(config)
    advanced = (
        '<details class="panel advanced"><summary>Advanced: edit raw TOML</summary>'
        '<p class="muted small">Full configuration editor. Invalid TOML or unsafe raw secrets are rejected on save.</p>'
        '<form class="stack" method="post" action="/settings/raw">'
        f'<textarea name="toml_text" rows="24" spellcheck="false">{_esc(raw_value)}</textarea>'
        '<div class="row"><button type="submit">Save TOML</button></div>'
        "</form></details>"
    )

    anchors = "".join(
        f'<a href="#resource-{quote(resource.id, safe="")}">{_esc(resource.id)}</a>'
        for resource in config.resources
    )
    anchor_nav = f'<div class="anchor-list">{anchors}</div>' if anchors else ""

    body = (
        '<div class="row" style="justify-content: space-between"><h1>Settings</h1>'
        '<span class="muted small">validated configuration · hot-reload for new plans</span></div>'
        + _success_banner(message)
        + _error_banner(error)
        + global_form
        + '<section class="panel"><div class="toolbar">'
        '<h2 style="margin:0">Resources &amp; accounts</h2>'
        f'{anchor_nav}</div>'
        + resource_cards
        + "</section>"
        + _add_resource_form()
        + advanced
    )
    return HTMLResponse(
        _layout("Settings", body, active="/settings"), status_code=status_code
    )


def _resources_from_form(
    config: OrchestratorConfig, resource_id: str
) -> tuple[ResourceConfig, int]:
    for index, resource in enumerate(config.resources):
        if resource.id == resource_id:
            return resource, index
    raise NotFoundError(f"resource {resource_id!r} not found")


def _instances_from_form(
    config: OrchestratorConfig, instance_id: str
) -> tuple[ProviderInstanceConfig, int]:
    for index, instance in enumerate(config.provider_instances):
        if instance.id == instance_id:
            return instance, index
    raise NotFoundError(f"provider instance {instance_id!r} not found")


def _update_resource_form(config: OrchestratorConfig, resource_id: str, form: dict[str, Any]) -> OrchestratorConfig:
    resource, index = _resources_from_form(config, resource_id)
    resource_type = str(form.get("type") or resource.type).strip()
    adapter = str(form.get("adapter") or resource.adapter).strip()
    if resource_type not in KNOWN_RESOURCE_TYPES:
        raise ConfigError(f"unknown resource type {resource_type!r}")
    if adapter not in KNOWN_ADAPTERS:
        raise ConfigError(f"unknown adapter {adapter!r}")
    caps = dict(resource.capabilities)
    caps["domains"] = _split_csv(form.get("domains"))
    caps["features"] = {name: True for name in _split_csv(form.get("features"))}
    privacy = dict(resource.privacy)
    privacy["confidentiality"] = str(form.get("confidentiality") or "unknown")
    training = str(form.get("training") or "").strip()
    retention = str(form.get("retention") or "").strip()
    if training:
        privacy["training"] = training
    else:
        privacy.pop("training", None)
    if retention:
        privacy["retention"] = retention
    else:
        privacy.pop("retention", None)
    selection = dict(resource.selection)
    selection["strength_tier"] = _parse_int("strength_tier", form.get("strength_tier", 3), minimum=1)
    selection["cost_tier"] = str(form.get("cost_tier") or "unknown")
    updated = replace(
        resource,
        type=resource_type,
        adapter=adapter,
        enabled=_truthy(form.get("enabled")),
        capabilities=caps,
        privacy=privacy,
        selection=selection,
    )
    resources = list(config.resources)
    resources[index] = updated
    return replace(config, resources=tuple(resources))


def _update_instance_form(config: OrchestratorConfig, instance_id: str, form: dict[str, Any]) -> OrchestratorConfig:
    instance, index = _instances_from_form(config, instance_id)
    resource = config.resource(instance.resource_id)
    adapter = resource.adapter if resource else ""
    auth = dict(instance.auth)
    auth["method"] = str(form.get("auth_method") or "none").strip() or "none"
    auth["secret_refs"] = _normalize_secret_refs(form.get("secret_refs"))
    endpoint = dict(instance.endpoint)
    base_url = str(form.get("base_url") or "").strip()
    if base_url:
        endpoint["base_url"] = base_url
    else:
        endpoint.pop("base_url", None)
    model = str(form.get("model") or "").strip()
    if model:
        endpoint["model"] = model
    else:
        endpoint.pop("model", None)
    temperature = str(form.get("temperature") or "").strip()
    if temperature:
        endpoint["temperature"] = _parse_float("temperature", temperature)
    else:
        endpoint.pop("temperature", None)
    max_tokens = str(form.get("max_tokens") or "").strip()
    if max_tokens:
        endpoint["max_tokens"] = _parse_int("max_tokens", max_tokens, minimum=1)
    else:
        endpoint.pop("max_tokens", None)
    limits = dict(instance.limits)
    limits["concurrency"] = _parse_int("concurrency", form.get("concurrency", 1), minimum=1)
    process = dict(instance.process)
    if adapter == "cli_subprocess":
        process["command"] = str(form.get("process_command") or "").strip()
        process["args"] = _parse_json_list("process.args", form.get("process_args"))
        process["input_mode"] = str(form.get("process_input_mode") or "auto")
        timeout = str(form.get("process_timeout_seconds") or "").strip()
        if timeout:
            process["timeout_seconds"] = _parse_float("process.timeout_seconds", timeout)
    elif adapter == "browser":
        process["profile_dir"] = str(form.get("profile_dir") or "").strip()
        process["headless"] = _truthy(form.get("headless"))
        process["manual_auth"] = _truthy(form.get("manual_auth"))
    updated = replace(
        instance,
        enabled=_truthy(form.get("enabled")),
        auth=auth,
        endpoint=endpoint,
        limits=limits,
        process=process,
    )
    instances = list(config.provider_instances)
    instances[index] = updated
    return replace(config, provider_instances=tuple(instances))


def _normalize_secret_refs(raw: str | None) -> list[str]:
    refs: list[str] = []
    for item in _split_csv(raw):
        if item.startswith(("env:", "file:")):
            refs.append(item)
        else:
            patterns = find_secret_patterns(item)
            if patterns:
                raise ConfigError(
                    "secret reference looks like a raw credential; "
                    "use env:NAME or file:PATH instead"
                )
            refs.append(f"env:{item}")
    return refs


def _add_resource_from_form(config: OrchestratorConfig, form: dict[str, Any]) -> OrchestratorConfig:
    resource_id = str(form.get("resource_id") or "").strip()
    if not resource_id:
        raise ConfigError("resource ID is required")
    if config.resource(resource_id) is not None:
        raise ConflictError(f"resource {resource_id!r} already exists")
    resource_type = str(form.get("type") or "llm_api").strip()
    adapter = str(form.get("adapter") or "openai_compatible").strip()
    if resource_type not in KNOWN_RESOURCE_TYPES:
        raise ConfigError(f"unknown resource type {resource_type!r}")
    if adapter not in KNOWN_ADAPTERS:
        raise ConfigError(f"unknown adapter {adapter!r}")
    instance_id = str(form.get("instance_id") or "").strip() or f"{resource_id}:default"
    if config.instance(instance_id) is not None:
        raise ConflictError(f"provider instance {instance_id!r} already exists")

    caps = {
        "domains": _split_csv(form.get("domains")) or ["general"],
        "features": {name: True for name in _split_csv(form.get("features"))},
    }
    privacy = {"confidentiality": str(form.get("confidentiality") or "review_required")}
    selection = {
        "strength_tier": _parse_int("strength_tier", form.get("strength_tier", 3), minimum=1),
        "cost_tier": str(form.get("cost_tier") or "free_or_byok"),
    }
    resource = ResourceConfig(
        id=resource_id,
        type=resource_type,
        adapter=adapter,
        enabled=_truthy(form.get("enabled")),
        capabilities=caps,
        privacy=privacy,
        selection=selection,
    )
    secret_refs = _normalize_secret_refs(form.get("secret_ref"))
    auth = {
        "method": "api_key_env" if secret_refs else "none",
        "secret_refs": secret_refs,
    }
    endpoint: dict[str, Any] = {}
    base_url = str(form.get("base_url") or "").strip()
    if base_url:
        endpoint["base_url"] = base_url
    model = str(form.get("model") or "").strip()
    if model:
        endpoint["model"] = model
    temperature = str(form.get("temperature") or "").strip()
    if temperature:
        endpoint["temperature"] = _parse_float("temperature", temperature)
    max_tokens = str(form.get("max_tokens") or "").strip()
    if max_tokens:
        endpoint["max_tokens"] = _parse_int("max_tokens", max_tokens, minimum=1)
    process: dict[str, Any] = {}
    if adapter == "cli_subprocess":
        process["command"] = str(form.get("process_command") or "").strip()
        process["args"] = _parse_json_list("process.args", form.get("process_args"))
        process["input_mode"] = str(form.get("process_input_mode") or "auto")
    instance = ProviderInstanceConfig(
        id=instance_id,
        resource_id=resource_id,
        enabled=_truthy(form.get("enabled")),
        auth=auth,
        process=process,
        limits={"concurrency": _parse_int("concurrency", form.get("concurrency", 1), minimum=1)},
        endpoint=endpoint,
    )
    return replace(
        config,
        resources=(*config.resources, resource),
        provider_instances=(*config.provider_instances, instance),
    )


def _global_config_from_form(config: OrchestratorConfig, form: dict[str, Any]) -> OrchestratorConfig:
    db_path = str(form.get("db_path") or "").strip()
    artifact_dir = str(form.get("artifact_dir") or "").strip()
    if not db_path or not artifact_dir:
        raise ConfigError("db_path and artifact_dir are required")
    cooldown_values = [
        _parse_float("cooldown_seconds", item) for item in _split_csv(form.get("cooldown_seconds"))
    ]
    if not cooldown_values:
        raise ConfigError("cooldown_seconds must contain at least one value")
    ranking_source = str(form.get("ranking_source") or "deterministic").strip().lower()
    if ranking_source not in KNOWN_RANKING_SOURCES:
        raise ConfigError(
            f"ranking_source {ranking_source!r} is unsupported; expected {sorted(KNOWN_RANKING_SOURCES)}"
        )
    tunnel_command = tuple(
        line.strip()
        for line in str(form.get("tunnel_command") or "").splitlines()
        if line.strip()
    )
    return replace(
        config,
        db_path=Path(os.path.expandvars(os.path.expanduser(db_path))),
        artifact_dir=Path(os.path.expandvars(os.path.expanduser(artifact_dir))),
        adapter_timeout_seconds=_parse_float("adapter_timeout_seconds", form.get("adapter_timeout_seconds", 60)),
        max_event_bytes=_parse_int("max_event_bytes", form.get("max_event_bytes", 65_536), minimum=1),
        max_artifact_bytes=_parse_int("max_artifact_bytes", form.get("max_artifact_bytes", 1_048_576), minimum=1),
        limits=replace(
            config.limits,
            max_attempts=_parse_int("max_attempts", form.get("max_attempts", 3), minimum=1),
            hard_ceiling=_parse_int("hard_ceiling", form.get("hard_ceiling", 5), minimum=1),
            slot_reclaim_seconds=_parse_float("slot_reclaim_seconds", form.get("slot_reclaim_seconds", 900)),
        ),
        failure_policy=replace(
            config.failure_policy,
            cooldown_seconds=tuple(cooldown_values),
            jitter_max=_parse_float("jitter_max", form.get("jitter_max", 0.2)),
            quota_disables_account=_truthy(form.get("quota_disables_account")),
        ),
        routing=replace(config.routing, ranking_source=ranking_source),
        features=replace(
            config.features,
            system_one_ranker=_truthy(form.get("feature_system_one_ranker")),
            discussion_table=_truthy(form.get("feature_discussion_table")),
            web_dashboard=_truthy(form.get("feature_web_dashboard")),
            browser_resources=_truthy(form.get("feature_browser_resources")),
            tunnel=_truthy(form.get("feature_tunnel")),
        ),
        web=replace(
            config.web,
            host=str(form.get("web_host") or "127.0.0.1").strip(),
            port=_parse_int("web_port", form.get("web_port", 8765), minimum=1, maximum=65_535),
        ),
        tunnel=replace(
            config.tunnel,
            enabled=_truthy(form.get("tunnel_enabled")),
            command=tunnel_command,
            restart_delay=_parse_float("tunnel_restart_delay", form.get("tunnel_restart_delay", 1.0)),
            max_delay=_parse_float("tunnel_max_delay", form.get("tunnel_max_delay", 30.0)),
            agent_port=_parse_int("tunnel_agent_port", form.get("tunnel_agent_port", 8766), minimum=1, maximum=65_535),
        ),
    )


# -- agents and approvals ------------------------------------------------------


def _agents_page(service: Any, *, error: str = "", status_code: int = 200) -> HTMLResponse:
    lister = _optional(service, "list_agent_specs")
    if lister is None:
        return _page("Agents", "<h1>Agents</h1><p class='muted'>Agent specs are not available in this build.</p>", active="/agents")
    specs = _call(lister, True)
    rows = []
    for spec in specs:
        disable = ""
        if spec.get("enabled", True):
            disable = (
                f'<form class="inline" method="post" action="/agents/{quote(str(spec.get("name")), safe="")}/disable">'
                '<button class="secondary small" type="submit">Disable</button></form>'
            )
        rows.append(
            _row(
                _esc(spec.get("name")),
                _esc(spec.get("version")),
                _esc(spec.get("role")),
                _esc(spec.get("privacy_class")),
                _badge("enabled" if spec.get("enabled", True) else "disabled"),
                _esc(spec.get("instructions")),
                disable,
            )
        )
    instances = _all_enabled_instances(service)
    selector_options = [("auto", "auto (smallest capable)")] + [(item, item) for item in instances]
    form = (
        '<section class="panel"><h2>Create or update agent</h2>'
        '<p class="muted small">Creating an agent with an existing name writes a new version and moves the head. '
        "History is preserved.</p>"
        '<form class="stack" method="post" action="/agents">'
        '<div class="form-grid">'
        + _field("Name", _text_input("name", "", placeholder="reviewer"))
        + _field("Role", _text_input("role", "", placeholder="code review"))
        + _field("Privacy class", _select_input("privacy_class", [("public", "public"), ("confidential", "confidential")], "public"))
        + _field("Resource selector", _select_input("resource_selector", selector_options, "auto"))
        + _field("Tools (comma separated)", _text_input("tools", "", placeholder="read, test"))
        + "</div>"
        + _field("Instructions", '<textarea name="instructions" placeholder="What should this agent do?"></textarea>')
        + '<div class="row"><button type="submit">Save agent</button></div>'
        "</form></section>"
    )
    body = (
        "<h1>Agents</h1>"
        + _error_banner(error)
        + form
        + '<section class="panel"><h2>Agent specs</h2>'
        + _table(["Name", "Version", "Role", "Privacy", "State", "Instructions", ""], rows, empty="No agents yet. Create one above.")
        + "</section>"
    )
    return HTMLResponse(_layout("Agents", body, active="/agents"), status_code=status_code)


def _approvals_page(service: Any, *, error: str = "", status_code: int = 200) -> HTMLResponse:
    lister = _optional(service, "list_approvals")
    if lister is None:
        return _page("Approvals", "<h1>Approvals</h1><p class='muted'>Approvals are not available in this build.</p>", active="/approvals")
    approvals = _call(lister)
    rows = [
        _row(
            _esc(item.get("id")),
            _esc(item.get("scope_type")),
            _esc(item.get("scope_id")),
            _esc(item.get("actor")),
            _badge(item.get("decision")),
            _esc(item.get("expires_at")),
            _esc(item.get("created_at")),
        )
        for item in approvals
    ]
    form = (
        '<section class="panel"><h2>Record an approval decision</h2>'
        '<form class="stack" method="post" action="/approvals">'
        '<div class="form-grid">'
        + _field("Scope type", _select_input("scope_type", [("plan", "plan"), ("part", "part"), ("phase", "phase"), ("execution", "execution")], "plan"))
        + _field("Scope ID", _text_input("scope_id", "", placeholder="plan-..."))
        + _field("Actor", _text_input("actor", "operator"))
        + _field("Decision", _select_input("decision", [("approved", "approved"), ("rejected", "rejected")], "approved"))
        + _field("Expires at (optional)", _text_input("expires_at", "", placeholder="2026-12-31T00:00:00Z"))
        + "</div>"
        + _field("Reasons (comma separated)", _text_input("reasons", "", placeholder="reviewed the plan"))
        + '<div class="row"><button type="submit">Record approval</button></div>'
        "</form></section>"
    )
    body = (
        "<h1>Approvals</h1>"
        + _error_banner(error)
        + form
        + '<section class="panel"><h2>Approval records</h2>'
        + _table(["ID", "Scope", "Scope ID", "Actor", "Decision", "Expires", "Created"], rows, empty="No approvals recorded yet.")
        + "</section>"
    )
    return HTMLResponse(_layout("Approvals", body, active="/approvals"), status_code=status_code)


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
        return _canvas_page(service)

    @app.post("/tasks")
    async def task_create(request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        goal = form.get("goal", "").strip()
        if not goal:
            return _home_page(service, error="Goal is required.", status_code=400)
        requirements: dict[str, Any] = {}
        domains = _split_csv(form.get("domains"))
        if domains:
            requirements["domains"] = domains
        confidentiality = form.get("confidentiality", "public").strip() or "public"
        if confidentiality != "public":
            requirements["confidentiality"] = confidentiality
        preferred = form.get("preferred_instance", "").strip()
        if preferred:
            requirements["preferred_instance"] = preferred
        agent_spec_id = form.get("agent_spec_id", "").strip() or None
        try:
            plan = service.plan_task(
                goal,
                requirements=requirements or None,
                agent_spec_id=agent_spec_id,
            )
            if form.get("action", "run") == "plan":
                return RedirectResponse(
                    f"/plans/{quote(str(plan['id']), safe='')}", status_code=303
                )
            execution = service.execute_task(plan["id"], idempotency_key=new_id("web"))
            return RedirectResponse(
                f"/executions/{quote(str(execution['execution']['id']), safe='')}",
                status_code=303,
            )
        except OrchestratorError as exc:
            return _home_page(service, error=str(exc), status_code=400)

    # -- flow canvas ---------------------------------------------------------

    @app.get("/api/canvas")
    def canvas_get() -> dict[str, Any]:
        return {
            "graph": load_canvas_graph(service.config.db_path),
            "instances": _canvas_instances(service),
        }

    @app.post("/api/canvas")
    async def canvas_save(request: Request) -> dict[str, Any]:
        try:
            raw = await request.json()
        except ValueError as exc:
            raise _http_error(ConfigError(f"invalid canvas JSON: {exc}")) from exc
        return {"ok": True, "graph": save_canvas_graph(service.config.db_path, raw)}

    @app.post("/api/canvas/node-config")
    async def canvas_node_config(request: Request) -> dict[str, Any]:
        try:
            raw = await request.json()
        except ValueError as exc:
            raise _http_error(ConfigError(f"invalid node config JSON: {exc}")) from exc
        if not isinstance(raw, dict):
            raise _http_error(ConfigError("node config payload must be an object"))
        try:
            return {"ok": True, **_canvas_node_config(service, raw)}
        except OrchestratorError as exc:
            raise _http_error(exc) from exc

    @app.post("/canvas/run")
    async def canvas_run(request: Request) -> dict[str, Any]:
        try:
            raw = await request.json()
        except ValueError as exc:
            raise _http_error(ConfigError(f"invalid run JSON: {exc}")) from exc
        goal = str((raw or {}).get("goal") or "").strip()
        if not goal:
            raise _http_error(ConfigError("goal is required"))
        try:
            submitted = (raw or {}).get("graph")
            graph = save_canvas_graph(service.config.db_path, submitted) if submitted is not None else load_canvas_graph(service.config.db_path)
            requirements, preferred = _canvas_chain_requirements(graph)
            plan = _call(service.plan_task, goal, requirements=requirements or None)
            executed = _call(service.execute_task, plan["id"], idempotency_key=new_id("canvas"))
            execution = executed.get("execution") or {}
            return {
                "ok": True,
                "plan_id": plan["id"],
                "execution_id": execution.get("id"),
                "instance_id": execution.get("provider_instance_id") or preferred,
            }
        except OrchestratorError as exc:
            raise _http_error(exc) from exc

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    # -- settings / configuration ---------------------------------------------

    @app.get("/settings", response_class=HTMLResponse)
    def settings(saved: int = 0) -> HTMLResponse:
        return _settings_page(service, message="Configuration saved and reloaded." if saved else "")

    @app.post("/settings")
    async def settings_save(request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        try:
            updated = _global_config_from_form(service.config, form)
            _persist_config(service, updated)
        except (OrchestratorError, ValueError) as exc:
            return _settings_page(service, error=str(exc), status_code=400)
        return RedirectResponse("/settings?saved=1", status_code=303)

    @app.post("/settings/raw")
    async def settings_save_raw(request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        raw_text = form.get("toml_text", "")
        try:
            _apply_config_text(service, raw_text)
        except (OrchestratorError, ValueError) as exc:
            return _settings_page(service, error=str(exc), raw_text=raw_text, status_code=400)
        return RedirectResponse("/settings?saved=1", status_code=303)

    @app.post("/settings/resources/add")
    async def settings_resource_add(request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        try:
            updated = _add_resource_from_form(service.config, form)
            _persist_config(service, updated)
        except (OrchestratorError, ValueError) as exc:
            return _settings_page(service, error=str(exc), status_code=400)
        return RedirectResponse("/settings?saved=1", status_code=303)

    @app.post("/settings/resources/{resource_id}")
    async def settings_resource_update(resource_id: str, request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        try:
            updated = _update_resource_form(service.config, resource_id, form)
            _persist_config(service, updated)
        except (OrchestratorError, ValueError) as exc:
            return _settings_page(service, error=str(exc), status_code=400)
        return RedirectResponse("/settings?saved=1", status_code=303)

    @app.post("/settings/resources/{resource_id}/delete")
    def settings_resource_delete(resource_id: str) -> Any:
        try:
            _resources_from_form(service.config, resource_id)
            resources = tuple(r for r in service.config.resources if r.id != resource_id)
            instances = tuple(
                i for i in service.config.provider_instances if i.resource_id != resource_id
            )
            updated = replace(
                service.config, resources=resources, provider_instances=instances
            )
            _persist_config(service, updated)
        except (OrchestratorError, ValueError) as exc:
            return _settings_page(service, error=str(exc), status_code=400)
        return RedirectResponse("/settings?saved=1", status_code=303)

    @app.post("/settings/instances/{instance_id}")
    async def settings_instance_update(instance_id: str, request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        try:
            updated = _update_instance_form(service.config, instance_id, form)
            _persist_config(service, updated)
        except (OrchestratorError, ValueError) as exc:
            return _settings_page(service, error=str(exc), status_code=400)
        return RedirectResponse("/settings?saved=1", status_code=303)

    @app.post("/settings/instances/{instance_id}/delete")
    def settings_instance_delete(instance_id: str) -> Any:
        try:
            _instances_from_form(service.config, instance_id)
            instances = tuple(
                i for i in service.config.provider_instances if i.id != instance_id
            )
            updated = replace(service.config, provider_instances=instances)
            _persist_config(service, updated)
        except (OrchestratorError, ValueError) as exc:
            return _settings_page(service, error=str(exc), status_code=400)
        return RedirectResponse("/settings?saved=1", status_code=303)

    # -- agents / approvals ----------------------------------------------------

    @app.get("/agents", response_class=HTMLResponse)
    def agents() -> HTMLResponse:
        return _agents_page(service)

    @app.post("/agents")
    async def agent_save(request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        name = form.get("name", "").strip()
        role = form.get("role", "").strip()
        if not name or not role:
            return _agents_page(service, error="Agent name and role are required.", status_code=400)
        selector_raw = form.get("resource_selector", "").strip()
        selector = (
            {"mode": "explicit", "provider_instance_id": selector_raw}
            if selector_raw and selector_raw != "auto"
            else {"mode": "auto"}
        )
        try:
            creator = _optional(service, "create_agent_spec")
            if creator is None:
                raise ConfigError("agent specs are not available in this build")
            _call(
                creator,
                name=name,
                role=role,
                instructions=form.get("instructions", ""),
                resource_selector=selector,
                tools=_split_csv(form.get("tools")),
                privacy_class=form.get("privacy_class", "public"),
            )
        except (OrchestratorError, ValueError) as exc:
            return _agents_page(service, error=str(exc), status_code=400)
        return RedirectResponse("/agents", status_code=303)

    @app.post("/agents/{name}/disable")
    def agent_disable(name: str) -> RedirectResponse:
        disabler = _optional(service, "disable_agent_spec")
        if disabler is None:
            raise HTTPException(status_code=501, detail="agent specs are not available in this build")
        _call(disabler, name)
        return RedirectResponse("/agents", status_code=303)

    @app.get("/approvals", response_class=HTMLResponse)
    def approvals() -> HTMLResponse:
        return _approvals_page(service)

    @app.post("/approvals")
    async def approval_create(request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        try:
            creator = _optional(service, "create_approval")
            if creator is None:
                raise ConfigError("approvals are not available in this build")
            _call(
                creator,
                scope_type=form.get("scope_type", "plan"),
                scope_id=form.get("scope_id", "").strip(),
                actor=form.get("actor", "operator").strip(),
                decision=form.get("decision", "approved"),
                reasons=_split_csv(form.get("reasons")) or None,
                expires_at=form.get("expires_at", "").strip() or None,
            )
        except (OrchestratorError, ValueError) as exc:
            return _approvals_page(service, error=str(exc), status_code=400)
        return RedirectResponse("/approvals", status_code=303)

    # -- executions ------------------------------------------------------------

    @app.get("/executions", response_class=HTMLResponse)
    def executions() -> HTMLResponse:
        return _executions_page(service)

    @app.get("/partials/executions", response_class=HTMLResponse)
    def executions_partial(limit: int = 100) -> HTMLResponse:
        rows = _call(service.list_executions, max(1, min(limit, 100)))
        return HTMLResponse(_execution_rows(rows))

    @app.get("/api/executions")
    def executions_api(limit: int = 20) -> dict[str, Any]:
        return {"ok": True, "executions": _call(service.list_executions, max(1, min(limit, 100)))}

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
        return _plan_page(dict(plan), service)

    @app.post("/plans/{plan_id}/approve")
    async def plan_approve(plan_id: str, request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        getter = _optional(service, "get_plan")
        if getter is None:
            raise HTTPException(status_code=404, detail="plan view is not available in this build")
        try:
            plan = _call(getter, plan_id)
            creator = _optional(service, "create_approval")
            if creator is None:
                raise ConfigError("approvals are not available in this build")
            _call(
                creator,
                scope_type="plan",
                scope_id=plan_id,
                actor=form.get("actor", "operator").strip() or "operator",
                decision="approved",
                reasons=_split_csv(form.get("reasons")) or None,
            )
        except (OrchestratorError, ValueError) as exc:
            plan = _call(getter, plan_id)
            return _plan_page(dict(plan), service, error=str(exc), status_code=400)
        return RedirectResponse(f"/plans/{quote(plan_id, safe='')}", status_code=303)

    @app.post("/plans/{plan_id}/execute")
    async def plan_execute(plan_id: str, request: Request) -> Any:
        form = {key: str(value) for key, value in (await request.form()).items()}
        getter = _optional(service, "get_plan")
        if getter is None:
            raise HTTPException(status_code=404, detail="plan view is not available in this build")
        try:
            plan = _call(getter, plan_id)
            approval_evidence = None
            if plan.get("approval_required"):
                approval_id = form.get("approval_id", "").strip()
                if not approval_id:
                    lister = _optional(service, "list_approvals")
                    if lister is not None:
                        for approval in _call(lister, "plan", plan_id) or []:
                            if approval.get("decision") == "approved":
                                approval_id = str(approval.get("id"))
                                break
                if approval_id:
                    approval_evidence = {"approval_id": approval_id}
            execution = _call(
                service.execute_task,
                plan_id,
                new_id("web"),
                approval_evidence=approval_evidence,
            )
            execution_id = execution["execution"]["id"]
            return RedirectResponse(
                f"/executions/{quote(str(execution_id), safe='')}", status_code=303
            )
        except (OrchestratorError, ValueError) as exc:
            plan = _call(getter, plan_id)
            return _plan_page(dict(plan), service, error=str(exc), status_code=400)

    return app


def run(service: Any, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Serve the dashboard on a loopback port (loopback by default, per v2 §8)."""
    import uvicorn

    uvicorn.run(create_app(service), host=host, port=port, log_level="info")
