"""Visual flow canvas UI (n8n/Paperclip-style) rendered without a Node build."""

from __future__ import annotations

import json
from typing import Any

CANVAS_CSS = """
/* -- flow canvas ----------------------------------------------------------- */
.canvas-shell { display: flex; flex-direction: column; height: calc(100vh - 152px); min-height: 540px; gap: 10px; }
.canvas-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; justify-content: space-between; }
.canvas-bar h1 { margin: 0; font-family: var(--serif); font-size: 24px; }
.canvas-bar .tools { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.canvas-run-goal { min-width: 240px; max-width: 420px; flex: 1 1 240px; }
.canvas-workspace { display: flex; gap: 10px; flex: 1; min-height: 0; }
.canvas-palette {
  width: 172px; flex: 0 0 172px; background: var(--surface); border: 1px solid var(--line);
  border-radius: var(--radius); padding: 10px; display: flex; flex-direction: column; gap: 8px;
  overflow-y: auto;
}
.canvas-palette h2 { margin: 2px 0 4px; font-size: 12px; text-transform: uppercase;
  letter-spacing: .08em; color: var(--muted); font-family: var(--mono); }
.palette-item {
  display: flex; align-items: center; gap: 8px; padding: 9px 10px; border: 1px solid var(--line);
  border-radius: var(--radius); background: var(--surface-2); cursor: grab; font-size: 13px;
  user-select: none; text-align: left; width: 100%; color: var(--ink);
}
.palette-item:hover { border-color: var(--accent); }
.palette-item:active { cursor: grabbing; }
.palette-swatch { width: 10px; height: 10px; border-radius: 3px; flex: 0 0 auto; }
.canvas-stage {
  position: relative; flex: 1; min-width: 0; min-height: 380px; overflow: hidden;
  background-color: var(--surface-2);
  background-image: radial-gradient(var(--line) 1px, transparent 1px);
  background-size: 20px 20px;
  border: 1px solid var(--line); border-radius: var(--radius);
  touch-action: none;
}
.canvas-stage.drag-over { outline: 2px dashed var(--accent); outline-offset: -4px; }
.canvas-viewport { position: absolute; inset: 0; transform-origin: 0 0; }
.canvas-edges { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; pointer-events: none; }
.canvas-edges path { fill: none; stroke: var(--line-strong); stroke-width: 2; pointer-events: stroke; }
.canvas-edges path.selected { stroke: var(--accent); stroke-width: 3; }
.canvas-edges path.temp { stroke: var(--accent); stroke-dasharray: 5 4; }
.node-card {
  position: absolute; width: 188px; background: var(--surface); border: 1px solid var(--line-strong);
  border-top: 3px solid var(--accent); border-radius: var(--radius); padding: 8px 10px 10px;
  box-shadow: 0 2px 8px rgba(0,0,0,.06); cursor: grab; user-select: none; touch-action: none;
}
.node-card.selected { outline: 2px solid var(--accent); }
.node-card.active { box-shadow: 0 0 0 3px var(--run-soft), 0 2px 8px rgba(0,0,0,.06); }
.node-card[data-type="goal"] { border-top-color: var(--ok); }
.node-card[data-type="api"] { border-top-color: var(--run); }
.node-card[data-type="cli"] { border-top-color: var(--accent); }
.node-card[data-type="browser"] { border-top-color: var(--warn); }
.node-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.node-type { font: 11px var(--mono); color: var(--muted); text-transform: uppercase; letter-spacing: .06em; }
.node-title { font-weight: 600; font-size: 13px; margin: 3px 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.node-role { font: 11px var(--mono); color: var(--accent); }
.node-instance { font: 11px var(--mono); color: var(--muted); margin-top: 4px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.node-actions { display: flex; gap: 5px; margin-top: 7px; }
.node-actions button { font-size: 11px; padding: 2px 7px; }
.port { position: absolute; width: 13px; height: 13px; border-radius: 50%;
  background: var(--surface); border: 2px solid var(--line-strong); top: 50%; transform: translateY(-50%); }
.port.in { left: -8px; }
.port.out { right: -8px; cursor: crosshair; }
.port:hover { border-color: var(--accent); background: var(--accent-soft); }
.canvas-hud { position: absolute; right: 10px; bottom: 10px; display: flex; gap: 5px; z-index: 2; }
.canvas-hud button { font-size: 11px; padding: 3px 8px; }
.canvas-log { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius);
  padding: 8px 10px; max-height: 132px; overflow-y: auto; font: 12px/1.45 var(--mono); }
.canvas-log .log-line { padding: 2px 0; border-bottom: 1px solid var(--line); }
.canvas-log .log-line:last-child { border-bottom: 0; }
.node-dialog { width: min(560px, 96vw); max-height: 90vh; padding: 0; }
.node-dialog::backdrop { background: rgba(0,0,0,.45); }
.node-dialog .dialog-head { display: flex; align-items: center; justify-content: space-between;
  padding: 12px 16px; border-bottom: 1px solid var(--line); }
.node-dialog .dialog-head h2 { margin: 0; font-family: var(--serif); font-size: 19px; }
.node-dialog .dialog-body { padding: 14px 16px; overflow-y: auto; max-height: calc(90vh - 110px); }
.node-dialog .form-grid { grid-template-columns: 1fr 1fr; }
.node-dialog .type-fields { display: none; }
.node-dialog .type-fields.visible { display: block; }
.node-dialog .dialog-footer { display: flex; gap: 8px; justify-content: flex-end;
  padding: 10px 16px; border-top: 1px solid var(--line); }
@media (max-width: 720px) {
  .canvas-shell { height: auto; min-height: 0; }
  .canvas-workspace { flex-direction: column; }
  .canvas-palette { width: 100%; flex: 0 0 auto; flex-direction: row; overflow-x: auto; }
  .canvas-palette h2 { display: none; }
  .palette-item { width: auto; flex: 0 0 auto; min-width: 104px; }
  .canvas-stage { height: 56vh; min-height: 320px; flex: 0 0 auto; }
  .canvas-run-goal { min-width: 100%; }
  .node-dialog .form-grid { grid-template-columns: 1fr; }
}
"""


CANVAS_JS = r"""
(function () {
  "use strict";
  var dataEl = document.getElementById("ao-canvas-data");
  if (!dataEl) { return; }
  var state;
  try { state = JSON.parse(dataEl.textContent); } catch (err) { return; }
  var graph = state.graph || { nodes: [], edges: [] };
  var instances = state.instances || [];
  var stage = document.getElementById("canvas-stage");
  var viewport = document.getElementById("canvas-viewport");
  var edgesLayer = document.getElementById("canvas-edges");
  var nodesLayer = document.getElementById("canvas-nodes");
  var logEl = document.getElementById("canvas-log");
  var saveStatus = document.getElementById("canvas-save-status");
  var dialog = document.getElementById("node-dialog");
  var selected = { type: null, id: null };
  var view = { x: 20, y: 20, zoom: 1 };
  var drag = null;
  var saveTimer = null;
  var eventSource = null;
  var activeNodeId = null;

  function $(sel) { return document.querySelector(sel); }
  function toast(message, tone) { if (window.aoToast) { window.aoToast(message, tone || ""); } }
  function esc(text) {
    return String(text == null ? "" : text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function nodeById(id) {
    for (var i = 0; i < graph.nodes.length; i++) { if (graph.nodes[i].id === id) { return graph.nodes[i]; } }
    return null;
  }
  function applyView() {
    viewport.style.transform = "translate(" + view.x + "px," + view.y + "px) scale(" + view.zoom + ")";
  }
  function center(node) {
    return { x: Number(node.x) + 94, y: Number(node.y) + 44 };
  }
  function edgePath(a, b) {
    var p = center(a), q = center(b);
    var dx = Math.max(50, Math.abs(q.x - p.x) * 0.5);
    var d = "M " + p.x + " " + p.y + " C " + (p.x + dx) + " " + p.y + ", "
      + (q.x - dx) + " " + q.y + ", " + q.x + " " + q.y;
    return d;
  }
  function svgEl(tag, attrs) {
    var el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attrs || {}).forEach(function (k) { el.setAttribute(k, String(attrs[k])); });
    return el;
  }
  function render() {
    edgesLayer.innerHTML = "";
    graph.edges.forEach(function (edge) {
      var a = nodeById(edge.source), b = nodeById(edge.target);
      if (!a || !b) { return; }
      var path = svgEl("path", { d: edgePath(a, b), "data-edge-id": edge.id });
      if (selected.type === "edge" && selected.id === edge.id) { path.setAttribute("class", "selected"); }
      edgesLayer.appendChild(path);
    });
    if (drag && drag.kind === "link") {
      edgesLayer.appendChild(svgEl("path", { d: drag.tempPath, "class": "temp" }));
    }
    nodesLayer.innerHTML = "";
    graph.nodes.forEach(function (node) {
      var card = document.createElement("div");
      card.className = "node-card" + (selected.type === "node" && selected.id === node.id ? " selected" : "")
        + (activeNodeId === node.id ? " active" : "");
      card.dataset.type = node.type;
      card.dataset.nodeId = node.id;
      card.style.left = node.x + "px";
      card.style.top = node.y + "px";
      var head = document.createElement("div");
      head.className = "node-head";
      var type = document.createElement("span");
      type.className = "node-type";
      type.textContent = node.type;
      var role = document.createElement("span");
      role.className = "node-role";
      role.textContent = node.role || "executor";
      head.appendChild(type); head.appendChild(role);
      var title = document.createElement("div");
      title.className = "node-title";
      title.textContent = node.label || node.type;
      var inst = document.createElement("div");
      inst.className = "node-instance";
      inst.textContent = node.instance_id || (node.type === "goal" ? "start" : "not configured");
      var actions = document.createElement("div");
      actions.className = "node-actions";
      var cfg = document.createElement("button");
      cfg.type = "button"; cfg.className = "secondary small"; cfg.textContent = "Configure";
      cfg.addEventListener("click", function (ev) { ev.stopPropagation(); openDialog(node); });
      var del = document.createElement("button");
      del.type = "button"; del.className = "secondary small"; del.textContent = "×";
      del.title = "Remove node";
      del.addEventListener("click", function (ev) { ev.stopPropagation(); removeNode(node.id); });
      actions.appendChild(cfg); actions.appendChild(del);
      var portIn = document.createElement("div");
      portIn.className = "port in";
      var portOut = document.createElement("div");
      portOut.className = "port out";
      portOut.addEventListener("pointerdown", function (ev) {
        ev.stopPropagation(); ev.preventDefault();
        startLink(node, ev);
      });
      card.appendChild(head); card.appendChild(title); card.appendChild(inst);
      card.appendChild(actions); card.appendChild(portIn); card.appendChild(portOut);
      card.addEventListener("pointerdown", function (ev) { startNodeDrag(node, card, ev); });
      nodesLayer.appendChild(card);
    });
    applyView();
  }
  function queueSave() {
    if (saveStatus) { saveStatus.textContent = "saving…"; }
    window.clearTimeout(saveTimer);
    saveTimer = window.setTimeout(function () {
      fetch("/api/canvas", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(graph)
      }).then(function (r) {
        if (!r.ok) { throw new Error("save failed"); }
        if (saveStatus) { saveStatus.textContent = "saved"; }
      }).catch(function () {
        if (saveStatus) { saveStatus.textContent = "save failed"; }
        toast("Could not save canvas", "bad");
      });
    }, 350);
  }
  function worldPoint(ev) {
    var rect = stage.getBoundingClientRect();
    return { x: (ev.clientX - rect.left - view.x) / view.zoom, y: (ev.clientY - rect.top - view.y) / view.zoom };
  }
  function defaultConfig(type) {
    if (type === "api") { return { type: "llm_api", adapter: "openai_compatible" }; }
    if (type === "cli") { return { type: "coding_cli", adapter: "cli_subprocess" }; }
    if (type === "browser") { return { type: "browser_profile", adapter: "browser", manual_auth: true }; }
    return {};
  }
  function addNode(type, x, y) {
    var id = "n" + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
    var defaults = {
      goal: { label: "Goal", role: "planner" },
      api: { label: "API", role: "executor" },
      cli: { label: "CLI", role: "executor" },
      browser: { label: "Browser", role: "verifier" }
    }[type] || { label: type, role: "executor" };
    var node = {
      id: id, type: type, x: Math.round(x), y: Math.round(y),
      label: defaults.label, role: defaults.role,
      instance_id: null, resource_id: null, enabled: true, config: defaultConfig(type)
    };
    graph.nodes.push(node);
    selected = { type: "node", id: id };
    render(); queueSave();
    return node;
  }
  function removeNode(id) {
    graph.nodes = graph.nodes.filter(function (n) { return n.id !== id; });
    graph.edges = graph.edges.filter(function (e) { return e.source !== id && e.target !== id; });
    selected = { type: null, id: null };
    render(); queueSave();
  }
  function startNodeDrag(node, card, ev) {
    if (ev.button !== 0) { return; }
    ev.stopPropagation();
    selected = { type: "node", id: node.id };
    var start = worldPoint(ev);
    drag = { kind: "node", node: node, dx: start.x - Number(node.x), dy: start.y - Number(node.y) };
    render();
    function move(e) {
      var p = worldPoint(e);
      node.x = Math.round(p.x - drag.dx);
      node.y = Math.round(p.y - drag.dy);
      render();
    }
    function up() {
      drag = null;
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      queueSave();
    }
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }
  function startLink(node, ev) {
    var start = center(node);
    drag = { kind: "link", source: node.id, tempPath: "M " + start.x + " " + start.y + " L " + start.x + " " + start.y };
    render();
    function move(e) {
      var p = worldPoint(e);
      drag.tempPath = "M " + start.x + " " + start.y + " L " + p.x + " " + p.y;
      render();
    }
    function up(e) {
      var target = document.elementFromPoint(e.clientX, e.clientY);
      var card = target && target.closest ? target.closest(".node-card") : null;
      if (card && card.dataset.nodeId && card.dataset.nodeId !== node.id) {
        var tid = card.dataset.nodeId;
        var exists = graph.edges.some(function (ed) { return ed.source === node.id && ed.target === tid; });
        if (!exists) {
          graph.edges.push({ id: "e" + Date.now().toString(36), source: node.id, target: tid });
          queueSave();
        }
      }
      drag = null;
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      render();
    }
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }
  stage.addEventListener("pointerdown", function (ev) {
    if (ev.button !== 0 || ev.target.closest(".node-card") || ev.target.closest(".canvas-hud")) { return; }
    if (ev.target.tagName === "path") {
      selected = { type: "edge", id: ev.target.getAttribute("data-edge-id") };
      render();
      return;
    }
    selected = { type: null, id: null };
    drag = { kind: "pan", x: ev.clientX - view.x, y: ev.clientY - view.y };
    render();
    function move(e) {
      view.x = e.clientX - drag.x;
      view.y = e.clientY - drag.y;
      applyView();
    }
    function up() {
      drag = null;
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    }
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  });
  stage.addEventListener("wheel", function (ev) {
    ev.preventDefault();
    var factor = ev.deltaY < 0 ? 1.08 : 0.92;
    view.zoom = Math.max(0.5, Math.min(1.6, view.zoom * factor));
    applyView();
  }, { passive: false });
  document.querySelectorAll("[data-palette]").forEach(function (btn) {
    var type = btn.getAttribute("data-palette");
    btn.setAttribute("draggable", "true");
    btn.addEventListener("dragstart", function (ev) {
      ev.dataTransfer.setData("text/plain", type);
      ev.dataTransfer.effectAllowed = "copy";
    });
    btn.addEventListener("click", function () {
      var p = worldPoint({ clientX: stage.getBoundingClientRect().left + stage.clientWidth * 0.45,
                           clientY: stage.getBoundingClientRect().top + stage.clientHeight * 0.35 });
      var node = addNode(type, p.x, p.y);
      if (type !== "goal") { openDialog(node); }
    });
  });
  stage.addEventListener("dragover", function (ev) { ev.preventDefault(); stage.classList.add("drag-over"); });
  stage.addEventListener("dragleave", function () { stage.classList.remove("drag-over"); });
  stage.addEventListener("drop", function (ev) {
    ev.preventDefault(); stage.classList.remove("drag-over");
    var type = ev.dataTransfer.getData("text/plain");
    if (!["goal", "api", "cli", "browser"].includes(type)) { return; }
    var p = worldPoint(ev);
    var node = addNode(type, p.x - 94, p.y - 44);
    if (type !== "goal") { openDialog(node); }
  });
  docKeys();
  function docKeys() {
    window.addEventListener("keydown", function (ev) {
      var tag = (ev.target && ev.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") { return; }
      if ((ev.key === "Delete" || ev.key === "Backspace") && selected.id) {
        ev.preventDefault();
        if (selected.type === "node") { removeNode(selected.id); }
        else if (selected.type === "edge") {
          graph.edges = graph.edges.filter(function (e) { return e.id !== selected.id; });
          selected = { type: null, id: null };
          render(); queueSave();
        }
      }
    });
  }
  function log(message) {
    if (!logEl) { return; }
    var line = document.createElement("div");
    line.className = "log-line";
    line.textContent = message;
    logEl.insertBefore(line, logEl.firstChild);
    while (logEl.children.length > 40) { logEl.removeChild(logEl.lastChild); }
  }
  function bindInstanceOptions(select, type) {
    var prefix = type === "api" ? "llm_" : type === "cli" ? "coding_" : "browser_";
    var options = ['<option value="">— create new —</option>'];
    instances.forEach(function (inst) {
      if (inst.type && inst.type.indexOf(prefix) === 0) {
        options.push('<option value="' + esc(inst.id) + '">' + esc(inst.id) + '</option>');
      }
    });
    select.innerHTML = options.join("");
  }
  function openDialog(node) {
    var form = document.getElementById("node-form");
    form.reset();
    document.getElementById("node-dialog-title").textContent = "Configure " + node.type + " node";
    form.dataset.nodeId = node.id;
    form.dataset.nodeType = node.type;
    document.getElementById("node-label").value = node.label || "";
    document.getElementById("node-role").value = node.role || "executor";
    document.getElementById("node-domains").value = (node.config && (node.config.domains || []).join(", ")) || "";
    document.getElementById("node-confidentiality").value = (node.config && node.config.confidentiality) || "public";
    document.getElementById("node-enabled").checked = node.enabled !== false;
    var bind = document.getElementById("node-bind");
    bindInstanceOptions(bind, node.type);
    bind.value = node.instance_id || "";
    var cfg = node.config || {};
    var fields = {
      goal: { "node-goal-text": cfg.goal_text || "" },
      api: { "node-api-resource-id": node.resource_id || "", "node-base-url": cfg.base_url || "",
             "node-model": cfg.model || "", "node-secret-env": cfg.secret_env || "",
             "node-api-strength": cfg.strength_tier || 3, "node-cost-tier": cfg.cost_tier || "free_or_byok" },
      cli: { "node-cli-resource-id": node.resource_id || "", "node-cli-command": cfg.process_command || "",
             "node-input-mode": cfg.process_input_mode || "arg", "node-cli-strength": cfg.strength_tier || 3 },
      browser: { "node-browser-resource-id": node.resource_id || "", "node-profile-dir": cfg.profile_dir || "",
                 "node-manual-auth": cfg.manual_auth !== false, "node-headless": cfg.headless === true }
    }[node.type] || {};
    Object.keys(fields).forEach(function (id) {
      var el = document.getElementById(id);
      if (!el) { return; }
      if (el.type === "checkbox") { el.checked = !!fields[id]; } else { el.value = fields[id]; }
    });
    document.querySelectorAll(".type-fields").forEach(function (sec) {
      sec.classList.toggle("visible", sec.getAttribute("data-type-fields") === node.type);
    });
    if (dialog && dialog.showModal) { dialog.showModal(); }
  }
  var closeBtn = document.getElementById("node-dialog-close");
  if (closeBtn) { closeBtn.addEventListener("click", function () { dialog.close(); }); }
  var removeBtn = document.getElementById("node-dialog-remove");
  if (removeBtn) { removeBtn.addEventListener("click", function () {
    var id = document.getElementById("node-form").dataset.nodeId;
    dialog.close(); if (id) { removeNode(id); }
  }); }
  var bindSelect = document.getElementById("node-bind");
  if (bindSelect) { bindSelect.addEventListener("change", function () {
    var inst = instances.filter(function (i) { return i.id === bindSelect.value; })[0];
    if (!inst) { return; }
    var resourceInput = document.getElementById("node-" + (form.dataset.nodeType || "api") + "-resource-id");
    if (resourceInput) { resourceInput.value = inst.resource_id || ""; }
    if (inst.endpoint && inst.endpoint.base_url) { document.getElementById("node-base-url").value = inst.endpoint.base_url; }
    if (inst.endpoint && inst.endpoint.model) { document.getElementById("node-model").value = inst.endpoint.model; }
    if (inst.process && inst.process.command) {
      var cmd = Array.isArray(inst.process.command) ? inst.process.command.join(" ") : inst.process.command;
      document.getElementById("node-cli-command").value = cmd;
    }
  }); }
  var form = document.getElementById("node-form");
  if (form) { form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var id = form.dataset.nodeId, type = form.dataset.nodeType;
    var val = function (id) { return document.getElementById(id).value.trim(); };
    var enabled = document.getElementById("node-enabled").checked;
    var cfg = {
      domains: val("node-domains") ? val("node-domains").split(",").map(function (s) { return s.trim(); }).filter(Boolean) : [],
      confidentiality: val("node-confidentiality") || "public"
    };
    var resourceId = "", instanceId = val("node-bind");
    var formPayload = {};
    if (type === "goal") {
      cfg.goal_text = val("node-goal-text");
    } else if (type === "api") {
      resourceId = val("node-api-resource-id") || (instanceId ? instanceId.split(":")[0] : "");
      if (!resourceId) { toast("Resource ID is required", "bad"); return; }
      formPayload = {
        resource_id: resourceId, instance_id: instanceId || undefined,
        type: "llm_api", adapter: "openai_compatible", domains: val("node-domains"),
        confidentiality: cfg.confidentiality, enabled: enabled ? "1" : "",
        base_url: val("node-base-url"), model: val("node-model"),
        secret_ref: val("node-secret-env"), strength_tier: val("node-api-strength") || "3",
        cost_tier: val("node-cost-tier") || "free_or_byok", concurrency: "1"
      };
      cfg.base_url = formPayload.base_url; cfg.model = formPayload.model;
      cfg.secret_env = formPayload.secret_ref; cfg.strength_tier = Number(formPayload.strength_tier);
      cfg.cost_tier = formPayload.cost_tier;
    } else if (type === "cli") {
      resourceId = val("node-cli-resource-id") || (instanceId ? instanceId.split(":")[0] : "");
      if (!resourceId) { toast("Resource ID is required", "bad"); return; }
      formPayload = {
        resource_id: resourceId, instance_id: instanceId || undefined,
        type: "coding_cli", adapter: "cli_subprocess", domains: val("node-domains") || "coding",
        confidentiality: cfg.confidentiality, enabled: enabled ? "1" : "",
        process_command: val("node-cli-command"),
        process_input_mode: val("node-input-mode") || "arg",
        strength_tier: val("node-cli-strength") || "3", cost_tier: "subscription", concurrency: "1"
      };
      cfg.process_command = formPayload.process_command;
      cfg.process_input_mode = formPayload.process_input_mode;
      cfg.strength_tier = Number(formPayload.strength_tier);
    } else if (type === "browser") {
      resourceId = val("node-browser-resource-id") || (instanceId ? instanceId.split(":")[0] : "");
      if (!resourceId) { toast("Resource ID is required", "bad"); return; }
      formPayload = {
        resource_id: resourceId, instance_id: instanceId || undefined,
        type: "browser_profile", adapter: "browser", domains: val("node-domains"),
        confidentiality: cfg.confidentiality, enabled: enabled ? "1" : "",
        profile_dir: val("node-profile-dir"),
        manual_auth: document.getElementById("node-manual-auth").checked ? "1" : "",
        headless: document.getElementById("node-headless").checked ? "1" : "",
        concurrency: "1"
      };
      cfg.profile_dir = formPayload.profile_dir;
      cfg.manual_auth = document.getElementById("node-manual-auth").checked;
      cfg.headless = document.getElementById("node-headless").checked;
    }
    var payload = { node: {
      id: id, type: type, label: val("node-label"), role: val("node-role") || "executor",
      enabled: enabled, instance_id: instanceId || null, resource_id: resourceId || null, config: cfg,
      x: (nodeById(id) || {}).x || 0, y: (nodeById(id) || {}).y || 0
    }, form: formPayload };
    var submitBtn = form.querySelector('button[type="submit"]');
    if (submitBtn) { submitBtn.disabled = true; }
    fetch("/api/canvas/node-config", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json().then(function (body) { return { ok: r.ok, body: body }; }); })
      .then(function (res) {
        if (!res.ok) { throw new Error(res.body.detail || "configuration rejected"); }
        var updated = nodeById(id);
        if (updated) {
          updated.label = payload.node.label; updated.role = payload.node.role;
          updated.enabled = payload.node.enabled; updated.config = payload.node.config;
          updated.resource_id = res.body.node.resource_id;
          updated.instance_id = res.body.node.instance_id;
        }
        if (res.body.instances) { instances = res.body.instances; }
        if (res.body.graph) { graph = res.body.graph; }
        dialog.close(); render();
        toast("Node configured", "ok");
      }).catch(function (err) { toast(err.message, "bad"); })
      .finally(function () { if (submitBtn) { submitBtn.disabled = false; } });
  }); }

  var zoomIn = document.getElementById("canvas-zoom-in");
  var zoomOut = document.getElementById("canvas-zoom-out");
  var zoomReset = document.getElementById("canvas-zoom-reset");
  if (zoomIn) { zoomIn.addEventListener("click", function () { view.zoom = Math.min(1.6, view.zoom * 1.15); applyView(); }); }
  if (zoomOut) { zoomOut.addEventListener("click", function () { view.zoom = Math.max(0.5, view.zoom / 1.15); applyView(); }); }
  if (zoomReset) { zoomReset.addEventListener("click", function () { view = { x: 20, y: 20, zoom: 1 }; applyView(); }); }

  var runBtn = document.getElementById("canvas-run");
  if (runBtn) { runBtn.addEventListener("click", function () {
    var goal = document.getElementById("canvas-run-goal").value.trim();
    if (!goal) { toast("Enter a goal first", "bad"); return; }
    runBtn.disabled = true;
    log("Submitting goal: " + goal);
    fetch("/canvas/run", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ goal: goal, graph: graph })
    }).then(function (r) { return r.json().then(function (body) { return { ok: r.ok, body: body }; }); })
      .then(function (res) {
        if (!res.ok) { throw new Error((res.body.detail && res.body.detail.message) || "run failed"); }
        log("Execution " + res.body.execution_id + " · instance " + (res.body.instance_id || "auto"));
        toast("Execution started", "ok");
        startEvents(res.body.execution_id);
      }).catch(function (err) { toast(err.message, "bad"); log("Error: " + err.message); })
      .finally(function () { runBtn.disabled = false; });
  }); }

  function startEvents(executionId) {
    if (eventSource) { eventSource.close(); }
    activeNodeId = null;
    eventSource = new EventSource("/executions/" + encodeURIComponent(executionId) + "/events?since_seq=0");
    function handleEvent(ev) {
      try {
        var item = JSON.parse(ev.data);
        log("#" + (item.seq || "?") + " " + (ev.type || item.type || "event")
          + (item.provider_instance_id ? " · " + item.provider_instance_id : ""));
        var match = graph.nodes.filter(function (n) { return n.instance_id && n.instance_id === item.provider_instance_id; })[0];
        activeNodeId = match ? match.id : null;
        render();
      } catch (err) {}
    }
    (state.event_types || []).concat(["message"]).forEach(function (type) {
      eventSource.addEventListener(type, handleEvent);
    });
    eventSource.onerror = function () { eventSource.close(); log("event stream closed"); };
  }
  render();
})();
"""


def canvas_html(
    graph: dict[str, Any], instances: list[dict[str, Any]], event_types: tuple[str, ...] = ()
) -> str:
    """Return the canvas body (including its scoped CSS/JS) for the home page."""
    palette = [
        ("goal", "Goal", "Start here"),
        ("api", "API", "OpenAI-compatible"),
        ("cli", "CLI", "Subprocess"),
        ("browser", "Browser", "Manual auth"),
    ]
    palette_html = "".join(
        '<button class="palette-item" type="button" data-palette="' + kind + '">'
        '<span class="palette-swatch" style="background:var(--'
        + {"goal": "ok", "api": "run", "cli": "accent", "browser": "warn"}[kind]
        + ')"></span><span>' + label + "</span></button>"
        for kind, label, _ in palette
    )
    payload = json.dumps(
        {"graph": graph, "instances": instances, "event_types": list(event_types)},
        ensure_ascii=False,
    ).replace("</", "<\\/")
    return (
        '<div class="canvas-shell">'
        '<div class="canvas-bar"><h1>Flow</h1>'
        '<div class="tools">'
        '<input id="canvas-run-goal" class="canvas-run-goal" type="text" '
        'placeholder="Goal for this flow…" aria-label="Goal">'
        '<button id="canvas-run" type="button">Run flow</button>'
        '<span class="muted small" id="canvas-save-status">saved</span>'
        '<a class="small" href="/executions">Executions</a>'
        '<a class="small" href="/settings">Settings</a>'
        "</div></div>"
        '<div class="canvas-workspace">'
        '<aside class="canvas-palette"><h2>Nodes</h2>' + palette_html + "</aside>"
        '<div class="canvas-stage" id="canvas-stage">'
        '<div class="canvas-viewport" id="canvas-viewport">'
        '<svg class="canvas-edges" id="canvas-edges"></svg>'
        '<div class="canvas-nodes" id="canvas-nodes"></div>'
        "</div>"
        '<div class="canvas-hud">'
        '<button class="secondary" type="button" id="canvas-zoom-out" title="Zoom out">−</button>'
        '<button class="secondary" type="button" id="canvas-zoom-reset" title="Reset view">100%</button>'
        '<button class="secondary" type="button" id="canvas-zoom-in" title="Zoom in">+</button>'
        "</div></div>"
        "</div>"
        '<section class="canvas-log" id="canvas-log" aria-live="polite">'
        '<div class="log-line">Drag nodes onto the canvas, connect ports, and click Configure to define a role.</div>'
        "</section>"
        '<dialog class="node-dialog" id="node-dialog">'
        '<div class="dialog-head"><h2 id="node-dialog-title">Configure node</h2>'
        '<button class="secondary small" type="button" id="node-dialog-close">Close</button></div>'
        '<form id="node-form"><div class="dialog-body">'
        '<div class="field"><label>Bind existing instance (optional)</label>'
        '<select id="node-bind"></select>'
        '<span class="hint">Select a configured resource or fill the fields below to create one.</span></div>'
        '<div class="form-grid">'
        '<div class="field"><label>Label</label><input id="node-label" type="text"></div>'
        '<div class="field"><label>Role</label><select id="node-role">'
        '<option value="planner">planner</option><option value="executor">executor</option>'
        '<option value="verifier">verifier</option><option value="chair">chair</option>'
        '<option value="custom">custom</option></select></div>'
        '<div class="field"><label>Domains (comma separated)</label><input id="node-domains" type="text"></div>'
        '<div class="field"><label>Confidentiality</label><select id="node-confidentiality">'
        '<option value="public">public</option><option value="confidential">confidential</option>'
        "</select></div></div>"
        '<label class="check"><input id="node-enabled" type="checkbox" checked> Enabled</label>'
        '<section class="type-fields" data-type-fields="goal">'
        '<div class="field"><label>Default goal text</label>'
        '<input id="node-goal-text" type="text" placeholder="Optional default goal for this node"></div></section>'
        '<section class="type-fields" data-type-fields="api">'
        '<div class="form-grid">'
        '<div class="field"><label>Resource ID</label><input id="node-api-resource-id" type="text"></div>'
        '<div class="field"><label>Base URL</label><input id="node-base-url" type="text" '
        'placeholder="https://api.groq.com/openai/v1"></div>'
        '<div class="field"><label>Model</label><input id="node-model" type="text"></div>'
        '<div class="field"><label>API key env var</label><input id="node-secret-env" type="text" '
        'placeholder="GROQ_API_KEY" '
        '<span class="hint">Env var name only — the key value is never stored.</span></div>'
        '<div class="field"><label>Strength tier</label><input id="node-api-strength" type="number" min="1" max="5" value="3"></div>'
        '<div class="field"><label>Cost tier</label><input id="node-cost-tier" type="text" value="free_or_byok"></div>'
        "</div></section>"
        '<section class="type-fields" data-type-fields="cli">'
        '<div class="form-grid">'
        '<div class="field"><label>Resource ID</label><input id="node-cli-resource-id" type="text"></div>'
        '<div class="field"><label>Command</label><input id="node-cli-command" type="text" '
        'placeholder="opencode run --format json"></div>'
        '<div class="field"><label>Input mode</label><select id="node-input-mode">'
        '<option value="arg">arg (prompt appended)</option><option value="stdin">stdin</option></select></div>'
        '<div class="field"><label>Strength tier</label><input id="node-cli-strength" type="number" min="1" max="5" value="3"></div>'
        "</div></section>"
        '<section class="type-fields" data-type-fields="browser">'
        '<div class="form-grid">'
        '<div class="field"><label>Resource ID</label><input id="node-browser-resource-id" type="text"></div>'
        '<div class="field"><label>Profile dir</label><input id="node-profile-dir" type="text"></div>'
        "</div>"
        '<label class="check"><input id="node-manual-auth" type="checkbox" checked> Manual auth required</label>'
        '<label class="check"><input id="node-headless" type="checkbox"> Headless (scaffold only)</label>'
        '<span class="hint">Browser adapter is an honest manual-auth/echo scaffold; no automated login or CAPTCHA handling.</span>'
        "</section>"
        "</div>"
        '<div class="dialog-footer">'
        '<button class="secondary" type="button" id="node-dialog-remove">Remove node</button>'
        '<button type="submit">Save node</button>'
        "</div></form></dialog>"
        '<script id="ao-canvas-data" type="application/json">' + payload + "</script>"
        "<style>" + CANVAS_CSS + "</style>"
        "<script>" + CANVAS_JS + "</script>"
        "</div>"
    )
