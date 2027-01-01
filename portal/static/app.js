/* VoIP Operations Portal — SPA logic (no dependencies) */
(() => {
  "use strict";

  // ---------------------------------------------------------------- helpers
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const TOKEN_KEY = "voipPortalToken";

  const esc = (value) => String(value === null || value === undefined ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");

  const pad = (n) => String(n).padStart(2, "0");
  const fmtClock = (date = new Date()) =>
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  const fmtDate = (ts) => {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ` +
      `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  };
  const ago = (ts) => {
    if (!ts) return "—";
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return `${s.toFixed(0)}s ago`;
    if (s < 3600) return `${(s / 60).toFixed(0)}m ago`;
    if (s < 86400) return `${(s / 3600).toFixed(1)}h ago`;
    return `${(s / 86400).toFixed(1)}d ago`;
  };
  const fmtNum = (n) => (n === null || n === undefined || Number.isNaN(Number(n)))
    ? "—" : Number(n).toLocaleString();
  const fmtMs = (n) => (n === null || n === undefined) ? "—" : `${Number(n).toFixed(1)} ms`;
  const human = (sec) => {
    if (sec === null || sec === undefined) return "—";
    const s = Math.max(0, Number(sec));
    if (s < 60) return `${s.toFixed(0)}s`;
    if (s < 3600) return `${Math.floor(s / 60)}m ${Math.floor(s % 60)}s`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
    return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
  };
  const toBool = (v) => v === true || v === "true" || v === "on" || v === 1 || v === "1";
  const codeClass = (code) => {
    const n = Number(code);
    if (n >= 200 && n < 300) return "good";
    if (n >= 300 && n < 500) return "warn";
    return n >= 500 ? "bad" : "";
  };

  let toastTimer = null;
  function toast(message, kind = "") {
    const node = $("#toast");
    node.textContent = message;
    node.className = `toast show ${kind || ""}`.trim();
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { node.className = "toast"; }, 4200);
  }

  function showBanner(message, kind = "") {
    const banner = $("#banner");
    banner.innerHTML = message;
    banner.className = `banner ${kind || ""}`.trim();
  }
  function hideBanner() { $("#banner").className = "banner hidden"; }

  // ---------------------------------------------------------------- API
  const API = {
    token: localStorage.getItem(TOKEN_KEY) || "",
    async call(path, opts = {}) {
      const headers = {};
      if (API.token) headers["X-Portal-Token"] = API.token;
      let body;
      if (opts.raw !== undefined) {
        body = opts.raw;
        headers["Content-Type"] = "application/octet-stream";
      } else if (opts.body !== undefined) {
        body = JSON.stringify(opts.body);
        headers["Content-Type"] = "application/json";
      }
      const response = await fetch(path, { method: opts.method || "GET", headers, body });
      const text = await response.text();
      let data = {};
      if (text) {
        try { data = JSON.parse(text); } catch { data = { raw: text }; }
      }
      if (!response.ok) {
        if (response.status === 401) {
          showBanner("API token required. Set it in <b>Audit &amp; Settings → Portal → API token</b>.", "warn");
        }
        throw new Error(data.error || `HTTP ${response.status}`);
      }
      return data;
    },
  };

  // ---------------------------------------------------------------- navigation
  const VIEW_META = {
    overview: ["Overview", "Self-hosted SIP operations, testing and diagnostics."],
    flows: ["SIP Flows", "Execute real SIP transactions from the portal and inspect every message."],
    load: ["Load Test", "Concurrent SIP load with live CPS, response codes and latency percentiles."],
    security: ["Security", "Bounded, authorized checks with evidence and remediation guidance."],
    pcap: ["PCAP Analysis", "Parse PCAP/PCAPNG captures and reconstruct SIP calls, RTP and issues."],
    capture: ["Live Capture", "Collect SIP/RTP in real time over HEP v3 or a plain UDP mirror."],
    freeswitch: ["FreeSWITCH", "Inspect a switch over Event Socket with a safe command allow-list."],
    kamailio: ["Kamailio", "Query and debug a Kamailio node through kamcmd."],
    ha: ["HA Failover", "Probe availability, fail a mock pair and generate keepalived config."],
    admin: ["Audit & Settings", "Target scope, safety limits, tokens, jobs and the audit trail."],
  };

  let currentView = "overview";
  function showView(name) {
    if (!VIEW_META[name]) return;
    currentView = name;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${name}`));
    $("#viewTitle").textContent = VIEW_META[name][0];
    $("#viewSub").textContent = VIEW_META[name][1];
    window.scrollTo({ top: 0, behavior: "smooth" });
    if (name === "admin") { loadJobs(); loadAudit(); }
    if (name === "load" && loadPoints.length) drawLoadChart();
    if (name === "capture") { refreshCapture(); }
    if (name === "ha") { refreshHa(); }
  }

  // ---------------------------------------------------------------- job engine
  const timers = new Map();
  const activeByPanel = new Map();

  function setStatus(selector, status) {
    const node = $(selector);
    if (!node) return;
    const label = String(status || "idle");
    node.textContent = label;
    const cls = { queued: "running", running: "running", succeeded: "ok",
      failed: "bad", cancelled: "warn" }[label] || "";
    node.className = `status-chip ${cls}`.trim();
  }

  function setProgress(selector, pct) {
    const bar = $(selector);
    if (bar) bar.style.width = `${Math.max(0, Math.min(100, Number(pct) || 0))}%`;
  }

  function appendEvents(node, events, opts = {}) {
    if (!node || !events || !events.length) return;
    const stick = node.scrollTop + node.clientHeight >= node.scrollHeight - 30;
    for (const ev of events) {
      if (opts.skipMetric && ev.level === "metric") continue;
      const line = document.createElement("div");
      line.className = `line ${ev.level || "info"}`;
      const ts = document.createElement("span");
      ts.className = "ts";
      ts.textContent = fmtClock(new Date((ev.t || Date.now() / 1000) * 1000));
      const lvl = document.createElement("span");
      lvl.className = "lvl";
      lvl.textContent = ev.level || "info";
      const msg = document.createElement("span");
      msg.className = "msg";
      msg.textContent = ev.message || "";
      line.append(ts, lvl, msg);
      node.appendChild(line);
    }
    while (node.childElementCount > 1400) node.removeChild(node.firstElementChild);
    if (stick) node.scrollTop = node.scrollHeight;
  }

  function clearNode(selector) {
    const node = $(selector);
    if (node) node.innerHTML = "";
  }

  async function startJob(path, body, opts = {}) {
    const panel = opts.panel || path;
    if (opts.status) setStatus(opts.status, "queued");
    if (opts.progress) setProgress(opts.progress, 0);
    if (opts.log) {
      clearNode(opts.log);
      appendEvents($(opts.log), [{ t: Date.now() / 1000, level: "debug", message: "Submitting…" }]);
    }
    if (opts.result) clearNode(opts.result);
    try {
      const res = await API.call(path, opts.raw !== undefined
        ? { method: "POST", raw: opts.raw }
        : { method: "POST", body });
      if (!res.job_id) {
        if (opts.direct) opts.direct(res, opts);
        return res;
      }
      if (opts.status) setStatus(opts.status, "queued");
      if (opts.onStart) opts.onStart(res);
      watchJob(res.job_id, { ...opts, panel });
      return res;
    } catch (err) {
      if (opts.status) setStatus(opts.status, "failed");
      if (opts.log) appendEvents($(opts.log), [{ t: Date.now() / 1000, level: "error", message: err.message }]);
      toast(err.message, "err");
      return null;
    }
  }

  function watchJob(jobId, opts = {}) {
    const panel = opts.panel || jobId;
    activeByPanel.set(panel, jobId);
    let since = 0;
    let failures = 0;

    const tick = async () => {
      try {
        const job = await API.call(`/api/jobs/${encodeURIComponent(jobId)}?since=${since}`);
        failures = 0;
        since = job.seq || since;
        const events = job.events || [];
        if (opts.log) appendEvents($(opts.log), events, opts);
        if (opts.onEvent) events.forEach((ev) => { try { opts.onEvent(ev, job); } catch (_) {} });
        if (opts.progress && job.progress !== undefined) setProgress(opts.progress, job.progress);
        if (opts.status) setStatus(opts.status, job.status);
        if (["succeeded", "failed", "cancelled"].includes(job.status)) {
          clearInterval(timers.get(jobId));
          timers.delete(jobId);
          if (activeByPanel.get(panel) === jobId) activeByPanel.delete(panel);
          document.dispatchEvent(new CustomEvent("job-finished", { detail: { jobId } }));
          if (job.error) {
            toast(job.error, "err");
          } else if (job.status === "succeeded") {
            toast(opts.successMessage || "Job completed", "ok");
          }
          if (opts.render && opts.result) {
            try { opts.render($(opts.result), job.result, job); }
            catch (err) { $(opts.result).innerHTML = `<pre class="json">${esc(String(err))}</pre>`; }
          }
          if (opts.onDone) { try { opts.onDone(job); } catch (_) {} }
        }
      } catch (err) {
        failures += 1;
        if (failures >= 4) {
          clearInterval(timers.get(jobId));
          timers.delete(jobId);
          if (opts.status) setStatus(opts.status, "failed");
          if (opts.log) appendEvents($(opts.log), [{ t: Date.now() / 1000, level: "error", message: err.message }]);
        }
      }
    };

    tick();
    timers.set(jobId, setInterval(tick, 800));
  }

  async function cancelPanel(panel) {
    const jobId = activeByPanel.get(panel);
    if (!jobId) { toast("Nothing running in this panel"); return; }
    try {
      await API.call(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST", body: {} });
      toast("Cancellation requested");
    } catch (err) { toast(err.message, "err"); }
  }

  function renderJson(node, data) {
    if (!node) return;
    node.innerHTML = `<pre class="json">${esc(JSON.stringify(data, null, 2))}</pre>`;
  }

  // ---------------------------------------------------------------- overview
  let portalState = null;
  let settingsFilled = false;

  function renderOverview(state) {
    portalState = state;
    const lab = state.lab || {};
    const jobs = state.job_stats || {};
    const caps = state.capabilities || {};

    $("#ovUptime").textContent = human(state.uptime_sec);
    $("#ovHost").textContent = `${state.host}:${state.port}`;
    $("#ovLab").textContent = lab.running ? "Running" : "Stopped";
    $("#ovLab").style.color = lab.running ? "var(--ok)" : "var(--muted)";
    $("#ovLabPort").textContent = lab.running
      ? `${lab.udp_port} udp · ${lab.tcp_port} tcp · rtp ${lab.rtp_port}`
      : "Start it to run demo flows";
    $("#ovRunning").textContent = jobs.running || 0;
    $("#ovJobStats").textContent = `${jobs.jobs || 0} jobs · ${jobs.succeeded || 0} ok · ${jobs.failed || 0} failed`;
    $("#ovToken").textContent = state.token_required ? "Token on" : "Local only";
    $("#ovToken").style.color = state.token_required ? "var(--ok)" : "var(--warn)";

    $("#labAddr").textContent = lab.running ? `:${lab.udp_port} / :${lab.tcp_port}` : "not running";
    $("#labRealm").textContent = lab.realm || "—";
    $("#labAuth").textContent = lab.auth_required ? "digest required" : "open";
    $("#labUsers").textContent = (lab.users || []).join(", ") || "—";
    const stats = lab.stats || {};
    $("#labRegs").textContent = fmtNum(stats.registrations || 0);
    $("#labDialogs").textContent = fmtNum(lab.active_calls || 0);

    const pill = $("#labPill");
    pill.className = `pill ${lab.running ? "up" : "down"}`;
    pill.querySelector("span").textContent = lab.running ? `Lab :${lab.udp_port}` : "Lab stopped";
    $("#buildInfo").textContent = `v${state.version} · ${caps.platform ? caps.platform.split(" ")[0] : "portal"}`;

    const tools = caps.tools || {};
    const toolNames = Object.keys(tools);
    $("#capTools").innerHTML = toolNames.map((name) =>
      `<span class="tool-chip ${tools[name] ? "found" : ""}" title="${esc(tools[name] || "not found")}">${esc(name)}</span>`
    ).join("");

    const flags = [
      ["FreeSWITCH ESL", !!(caps.freeswitch && caps.freeswitch.esl_reachable)],
      ["kamcmd", !!(caps.kamailio && caps.kamailio.kamcmd)],
      ["HEP capture", !!(caps.capture && caps.capture.hep)],
      ["PCAP native", !!(caps.pcap && caps.pcap.native)],
      ["tshark", !!(caps.pcap && caps.pcap.tshark)],
      ["Docker", !!caps.container],
      ["SIP lab", !!(caps.lab && caps.lab.sip)],
    ];
    $("#capFlags").innerHTML = flags.map(([label, ok]) =>
      `<span class="flag ${ok ? "ok" : "no"}"><i class="dot" style="background:${ok ? "var(--ok)" : "var(--muted-2)"}"></i>${esc(label)}</span>`
    ).join("");

    renderRecentJobs(state.jobs || []);
    renderAdminMeta(state);
    renderMockState((state.ha || {}).mocks || {});
    renderSnippets(caps);
    if (!settingsFilled) { fillSettings(state.settings || {}); settingsFilled = true; }
  }

  function renderRecentJobs(jobs) {
    const body = $("#recentJobs");
    if (!jobs.length) {
      body.innerHTML = `<tr><td colspan="6" class="empty">No jobs yet. Run a flow or analyse the sample capture.</td></tr>`;
      return;
    }
    body.innerHTML = jobs.slice(0, 8).map((job) => {
      const badge = { succeeded: "ok", failed: "bad", cancelled: "warn", running: "info" }[job.status] || "";
      return `<tr>
        <td><b>${esc(job.title)}</b><div class="muted small mono">${esc(job.id)}</div></td>
        <td><span class="badge">${esc(job.kind)}</span></td>
        <td><span class="badge ${badge}">${esc(job.status)}</span></td>
        <td><div class="progress" style="width:110px;margin:0"><div class="bar" style="width:${Number(job.progress) || 0}%"></div></div></td>
        <td class="muted small">${esc(ago(job.created_at))}</td>
        <td class="right">${["running", "queued"].includes(job.status)
          ? `<button class="btn small ghost" data-job-cancel="${esc(job.id)}">Cancel</button>` : ""}</td>
      </tr>`;
    }).join("");
  }

  function renderAdminMeta(state) {
    const caps = state.capabilities || {};
    $("#admVersion").textContent = `v${state.version}`;
    $("#admHost").textContent = `${state.host}:${state.port}`;
    $("#admPython").textContent = caps.python || "—";
    $("#admPlatform").textContent = caps.platform || "—";
    const jobs = state.job_stats || {};
    $("#admJobs").textContent = `${jobs.running || 0} running · ${jobs.jobs || 0} total`;
    $("#admToken").textContent = state.token_required ? "yes" : "no";
    $("#admToken").style.color = state.token_required ? "var(--ok)" : "var(--warn)";
  }

  function fillSettings(settings) {
    const scope = settings.scope || {};
    const safety = settings.safety || {};
    const logs = ((settings.adapters || {}).logs || {});
    $("#setLocalhost").checked = scope.allow_localhost !== false;
    $("#setHosts").value = (scope.hosts || []).join(", ");
    $("#setNetworks").value = (scope.networks || []).join(", ");
    $("#setMaxPps").value = safety.max_pps ?? 500;
    $("#setMaxConc").value = safety.max_concurrency ?? 250;
    $("#setMaxDuration").value = safety.max_load_duration ?? 3600;
    $("#setMaxUpload").value = safety.max_upload_mb ?? 256;
    $("#setLogPaths").value = (logs.paths || []).join(", ");
    const adapters = settings.adapters || {};
    const fs = adapters.freeswitch || {};
    const kam = adapters.kamailio || {};
    if (fs.host) $("#fsHost").value = fs.host;
    if (fs.port) $("#fsPort").value = fs.port;
    if (kam.kamcmd) $("#kamPath").value = kam.kamcmd;
    if (kam.server) $("#kamServer").value = kam.server;
    $("#clientToken").value = API.token;
  }

  async function loadState(manual = false) {
    try {
      const state = await API.call("/api/state");
      hideBanner();
      renderOverview(state);
      if (manual) toast("Portal state refreshed", "ok");
    } catch (err) {
      if (currentView === "overview") showBanner(`Cannot reach the portal API: ${esc(err.message)}`);
    }
  }

  function renderSnippets(caps) {
    const box = $("#capSnippets");
    if (!box || box.dataset.filled) return;
    const snippets = (((portalState || {}).ha || {}).snippets) || (caps || {}).snippets;
    if (!snippets) return;
    const labels = { kamailio: "Kamailio (siptrace)", freeswitch: "FreeSWITCH / heplify", mirror: "Plain UDP mirror" };
    const port = ((portalState || {}).capture || {}).port || 9060;
    box.innerHTML = Object.entries(snippets).map(([key, text]) =>
      `<details ${key === "kamailio" ? "open" : ""}><summary>${esc(labels[key] || key)}</summary>` +
      `<pre>${esc(String(text).replace(/PORTAL_HOST/g, location.hostname || "127.0.0.1").replace(/\b9060\b/g, String(port)))}</pre></details>`
    ).join("");
    box.dataset.filled = "1";
  }

  // ---------------------------------------------------------------- flows
  function flowSpec() {
    const flow = $("#flow").value;
    const spec = {
      flow,
      target: {
        host: $("#flowHost").value.trim(),
        port: Number($("#flowPort").value),
        transport: $("#flowTransport").value,
        tls_verify: $("#flowTls").checked,
      },
      from: $("#flowFrom").value.trim(),
      to: $("#flowTo").value.trim(),
      auth: {
        username: $("#flowUser").value,
        password: $("#flowPass").value,
        domain: $("#flowDomain").value.trim(),
      },
      expires: Number($("#flowExpires").value),
      duration: Number($("#flowDuration").value),
      call_duration: Number($("#flowDuration").value),
      rtp: $("#flowRtp").checked,
      event: $("#flowEvent").value.trim(),
      body: $("#flowBody").value,
    };
    if (flow === "raw") spec.raw = $("#flowRaw").value;
    return spec;
  }

  function renderFlowResult(node, result) {
    if (!node) return;
    if (!result) { node.innerHTML = ""; return; }
    const summary = result.summary || {};
    const ok = !!result.ok;
    const steps = result.steps || [];
    const finalBadge = result.final_status
      ? `<span class="badge ${ok ? "ok" : "bad"}">${esc(result.final_status)} ${esc(result.final_reason || "")}</span>`
      : `<span class="badge bad">no response</span>`;
    const cards = [
      ["Result", ok ? "success" : "failed"],
      ["Final", result.final_status || "—"],
      ["Flow", result.flow || "—"],
      ["Elapsed", fmtMs(summary.elapsed_ms)],
      ["Call-ID", result.call_id || "—"],
      ["Target", result.target || "—"],
    ];
    let html = `<div class="result-summary">${cards.map(([k, v]) =>
      `<div class="rs"><span>${esc(k)}</span><b>${esc(String(v))}</b></div>`).join("")}</div>`;
    html += `<div class="btn-row" style="margin-top:10px">${finalBadge}`;
    if (summary.remote_sdp) html += `<span class="badge info">SDP received</span>`;
    if (summary.rtp) {
      const rtp = summary.rtp;
      html += `<span class="badge info">RTP ${rtp.sent_total ?? rtp.sent ?? 0}↑ / ${rtp.received_total ?? rtp.received ?? 0}↓</span>`;
      if (rtp.loss_pct !== null && rtp.loss_pct !== undefined) {
        html += `<span class="badge ${rtp.loss_pct > 5 ? "bad" : "ok"}">loss ${rtp.loss_pct}%</span>`;
      }
    }
    html += `</div>`;
    if (steps.length) {
      html += `<h4>Transaction ladder (${steps.length})</h4><div class="ladder-table">`;
      for (const step of steps) {
        const msg = step.message || {};
        const tx = step.dir === "tx";
        const label = msg.kind === "request"
          ? `→ ${msg.method}` : msg.kind === "response"
            ? `← ${msg.status} ${msg.reason || ""}` : (step.note || step.dir || "event");
        const detail = msg.start_line || step.raw || step.note || "";
        html += `<div class="ladder-row ${tx ? "tx" : "rx"}">
          <span class="dir">${tx ? "TX" : "RX"}</span>
          <span class="mono">${esc(msg.cseq || "")}</span>
          <span class="mono" title="${esc(detail)}">${esc(label)}</span>
        </div>`;
      }
      html += `</div>`;
    }
    html += `<details style="margin-top:12px"><summary class="muted small">Full result JSON</summary>` +
      `<pre class="json">${esc(JSON.stringify(result, null, 2))}</pre></details>`;
    node.innerHTML = html;
  }

  function syncFlowFields() {
    const flow = $("#flow").value;
    $("#flowRawWrap").classList.toggle("hidden", flow !== "raw");
    const needsAuth = ["register", "invite", "cancel", "subscribe", "publish", "refer", "info", "update"].includes(flow);
    $("#flowUser").disabled = !needsAuth;
    $("#flowPass").disabled = !needsAuth;
    $("#flowDomain").disabled = !needsAuth;
    $("#flowTlsLine").classList.toggle("hidden", $("#flowTransport").value !== "tls");
  }

  // ---------------------------------------------------------------- load test
  let loadPoints = [];

  function updateLoadMetrics(snap) {
    if (!snap || typeof snap !== "object") return;
    const set = (sel, value, suffix = "") => {
      const node = $(sel);
      if (node) node.textContent = value === null || value === undefined ? "—" : `${value}${suffix}`;
    };
    set("#lmAttempted", snap.attempted ?? 0);
    set("#lmCompleted", snap.completed ?? 0);
    set("#lmSucceeded", snap.succeeded ?? 0);
    set("#lmFailed", snap.failed ?? 0);
    set("#lmActive", snap.active ?? 0);
    set("#lmCps", snap.cps_achieved ?? 0);
    const lat = snap.latency_ms || {};
    set("#lmP50", lat.p50, " ms");
    set("#lmP90", lat.p90, " ms");
    set("#lmP95", lat.p95, " ms");
    set("#lmP99", lat.p99, " ms");
    const codes = snap.response_codes || {};
    const box = $("#lmCodes");
    const entries = Object.entries(codes);
    box.innerHTML = entries.length
      ? entries.map(([code, count]) =>
        `<span class="code-chip ${codeClass(code)}">${esc(code)} × ${esc(count)}</span>`).join("")
      : `<span class="muted small">No responses yet.</span>`;
    if (snap.elapsed_sec !== undefined) {
      const point = {
        t: Number(snap.elapsed_sec) || 0,
        cps: Number(snap.cps_achieved) || 0,
        failed: Number(snap.failed) || 0,
        active: Number(snap.active) || 0,
        p95: Number(lat.p95) || 0,
      };
      const last = loadPoints[loadPoints.length - 1];
      if (last && Math.abs(last.t - point.t) < 0.05) loadPoints[loadPoints.length - 1] = point;
      else loadPoints.push(point);
      if (loadPoints.length > 2000) loadPoints = loadPoints.slice(-1500);
      drawLoadChart();
    }
  }

  function drawLoadChart() {
    const canvas = $("#loadChart");
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(240, canvas.clientWidth || 600);
    const height = 150;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const padL = 34, padR = 10, padT = 12, padB = 20;
    const plotW = width - padL - padR, plotH = height - padT - padB;
    ctx.strokeStyle = "#16232f";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
      const y = padT + (plotH / 4) * i;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(width - padR, y); ctx.stroke();
    }
    ctx.fillStyle = "#5c7186";
    ctx.font = "10px monospace";
    ctx.textAlign = "right";
    if (loadPoints.length < 2) {
      ctx.textAlign = "center";
      ctx.fillText("waiting for samples…", width / 2, height / 2);
      return;
    }
    const maxY = Math.max(1, ...loadPoints.map((p) => Math.max(p.cps || 0, p.active || 0)));
    const xFor = (i) => padL + (plotW * i) / (loadPoints.length - 1);
    const yFor = (v) => padT + plotH - (plotH * Math.min(v, maxY)) / maxY;
    ctx.textAlign = "right";
    for (let i = 0; i <= 4; i++) {
      const value = (maxY * (4 - i)) / 4;
      ctx.fillText(value >= 100 ? value.toFixed(0) : value.toFixed(1), padL - 5, padT + (plotH / 4) * i + 3);
    }
    const line = (key, color, fill) => {
      ctx.beginPath();
      loadPoints.forEach((p, i) => {
        const x = xFor(i), y = yFor(p[key] || 0);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.stroke();
      if (fill) {
        ctx.lineTo(xFor(loadPoints.length - 1), padT + plotH);
        ctx.lineTo(xFor(0), padT + plotH);
        ctx.closePath();
        ctx.fillStyle = fill;
        ctx.fill();
      }
    };
    line("active", "rgba(74,168,255,0.75)", null);
    line("cps", "#35d3c3", "rgba(53,211,195,0.10)");
    ctx.textAlign = "left";
    ctx.fillStyle = "#35d3c3"; ctx.fillText("CPS", padL + 2, padT + 10);
    ctx.fillStyle = "#4aa8ff"; ctx.fillText("active", padL + 34, padT + 10);
    ctx.fillStyle = "#5c7186";
    ctx.textAlign = "right";
    ctx.fillText(`${loadPoints.length} samples`, width - padR, height - 4);
  }

  function renderLoadResult(node, result) {
    if (!node || !result) return;
    const m = result.metrics || {};
    const lat = m.latency_ms || {};
    updateLoadMetrics(m);
    if (Array.isArray(result.timeline) && result.timeline.length) {
      loadPoints = result.timeline.map((p) => ({
        t: Number(p.t) || 0, cps: Number(p.cps) || 0, failed: Number(p.failed) || 0,
        active: Number(p.active) || 0, p95: Number(p.p95) || 0,
      }));
      drawLoadChart();
    }
    const cfg = result.config || {};
    const cards = [
      ["Scenario", result.scenario || "—"],
      ["Target", result.target || "—"],
      ["CPS achieved", m.cps_achieved ?? "—"],
      ["Success", m.success_pct === null || m.success_pct === undefined ? "—" : `${m.success_pct}%`],
      ["p95", fmtMs(lat.p95)],
      ["Projected pps", cfg.projected_pps ?? "—"],
    ];
    let html = `<div class="result-summary">${cards.map(([k, v]) =>
      `<div class="rs"><span>${esc(k)}</span><b>${esc(String(v))}</b></div>`).join("")}</div>`;
    const errors = m.errors || {};
    const errorEntries = Object.entries(errors);
    if (errorEntries.length) {
      html += `<h4>Errors</h4>` + errorEntries.map(([msg, count]) =>
        `<div class="finding high"><div class="f-head"><span class="sev high">error</span>` +
        `<span class="f-title">${esc(count)} ×</span></div><p class="mono">${esc(msg)}</p></div>`).join("");
    }
    html += `<details style="margin-top:10px"><summary class="muted small">Full result JSON</summary>` +
      `<pre class="json">${esc(JSON.stringify(result, null, 2))}</pre></details>`;
    node.innerHTML = html;
  }

  // ---------------------------------------------------------------- security
  function renderSecurityResult(node, result) {
    if (!node || !result) return;
    const counts = result.counts || {};
    const order = ["critical", "high", "medium", "low", "info"];
    const summary = order.map((sev) =>
      `<div class="rs"><span>${esc(sev)}</span><b style="color:${sev === "critical" ? "#ff8d8d" : sev === "high" ? "#ffab7d" : sev === "medium" ? "var(--warn)" : sev === "low" ? "#8ec8ff" : "var(--muted)"}">${counts[sev] || 0}</b></div>`
    ).join("");
    let html = `<div class="result-summary">
      <div class="rs"><span>Risk</span><b>${esc((result.risk || "—").toUpperCase())}</b></div>
      ${summary}
      <div class="rs"><span>Elapsed</span><b>${esc(fmtMs(result.elapsed_ms))}</b></div>
    </div>`;
    const findings = result.findings || [];
    if (!findings.length) {
      html += `<p class="hint">No findings were produced.</p>`;
    }
    html += findings.map((f) => {
      const sev = f.severity || "info";
      const evidence = f.evidence === null || f.evidence === undefined ? "" :
        `<details><summary>Evidence</summary><pre>${esc(JSON.stringify(f.evidence, null, 2))}</pre></details>`;
      return `<div class="finding ${esc(sev)}">
        <div class="f-head"><span class="sev ${esc(sev)}">${esc(sev)}</span>
          <span class="f-title">${esc(f.title || f.check)}</span>
          <span class="badge">${esc(f.check)}</span></div>
        <p>${esc(f.detail || "")}</p>
        ${f.remediation ? `<div class="fix">↳ ${esc(f.remediation)}</div>` : ""}
        ${evidence}
      </div>`;
    }).join("");
    html += `<details style="margin-top:10px"><summary class="muted small">Scan transcript (${(result.transcript || []).length})</summary>` +
      `<pre class="json">${esc(JSON.stringify(result.transcript || [], null, 2))}</pre></details>`;
    node.innerHTML = html;
  }

  // ---------------------------------------------------------------- pcap
  function renderPcapResult(node, result) {
    if (!node || !result) return;
    if (result.ok === false) {
      node.innerHTML = `<div class="panel"><div class="banner">Analysis failed: ${esc(result.error || "unknown error")}</div></div>`;
      return;
    }
    const meta = result.meta || {};
    const sip = result.sip || {};
    const rtp = result.rtp || {};
    const stats = sip.stats || {};
    const cards = [
      ["Packets", fmtNum(meta.packets)],
      ["SIP messages", fmtNum(meta.sip_messages)],
      ["Calls", fmtNum(stats.total)],
      ["Answered", fmtNum(stats.answered)],
      ["RTP packets", fmtNum(meta.rtp_packets)],
      ["RTP streams", fmtNum(rtp.total_streams)],
      ["Capture span", `${meta.duration_sec ?? 0} s`],
      ["Analysis", fmtMs(result.elapsed_ms)],
    ];
    let html = `<div class="panel"><div class="panel-head"><h3>${esc((result.file || {}).name || meta.path || "capture")}</h3>
      <span class="muted small">${esc(fmtNum(Math.round((meta.size || 0) / 1024)))} KiB</span></div>
      <div class="result-summary">${cards.map(([k, v]) =>
        `<div class="rs"><span>${esc(k)}</span><b>${esc(String(v))}</b></div>`).join("")}</div>`;

    const issues = result.issues || [];
    if (issues.length) {
      html += `<h4>Findings</h4>`;
      html += issues.map((issue) => {
        const sev = issue.severity || "info";
        const ev = issue.evidence === null || issue.evidence === undefined ? "" :
          `<details><summary>Evidence</summary><pre>${esc(JSON.stringify(issue.evidence, null, 2))}</pre></details>`;
        return `<div class="issue"><div class="i-head"><span class="sev ${esc(sev)}">${esc(sev)}</span>` +
          `<span class="i-title">${esc(issue.title)}</span></div><p>${esc(issue.detail || "")}</p>${ev}</div>`;
      }).join("");
    } else {
      html += `<h4>Findings</h4><p class="hint">No obvious problems detected in this capture.</p>`;
    }

    const calls = sip.calls || [];
    html += `<h4>SIP calls (${calls.length})</h4>`;
    if (!calls.length) {
      html += `<p class="hint">No INVITE dialogs found. Methods seen: ${esc(Object.keys(sip.methods || {}).join(", ") || "none")}.</p>`;
    } else {
      html += `<div class="table-wrap"><table class="table"><thead><tr>
        <th>State</th><th>From → To</th><th>Final</th><th>PDD</th><th>Setup</th><th>Talk</th>
        <th>Msgs</th><th>Flags</th><th>Ladder</th></tr></thead><tbody>`;
      for (const call of calls) {
        const badge = { answered: "ok", failed: "bad", cancelled: "warn", "no-answer": "info" }[call.state] || "";
        const flags = (call.flags || []).map((f) => `<span class="badge warn">${esc(f)}</span>`).join(" ");
        const first = (call.messages || [])[0] || { src: "" };
        const ladder = (call.messages || []).map((msg) => {
          const outgoing = msg.src === first.src;
          const label = msg.method ? `→ ${msg.method}` : `← ${msg.status} ${msg.reason || ""}`;
          return `<div class="ladder-row ${msg.method ? "tx" : "rx"} ${msg.retransmission ? "retrans" : ""}">
            <span class="dir">${esc(fmtClock(new Date((msg.ts || 0) * 1000)))}</span>
            <span class="mono">${esc(msg.cseq || "")}</span>
            <span class="mono">${esc(outgoing ? "→" : "←")} ${esc(label)} · ${esc(msg.src)}:${esc(msg.sport)} → ${esc(msg.dst)}:${esc(msg.dport)}${msg.retransmission ? " · retrans" : ""}</span>
          </div>`;
        }).join("");
        html += `<tr>
          <td><span class="badge ${badge}">${esc(call.state)}</span></td>
          <td class="mono">${esc(call.from || "—")}<br><span class="muted">${esc(call.to || "—")}</span></td>
          <td>${call.final_status ? `<span class="badge ${codeClass(call.final_status)}">${esc(call.final_status)}</span>` : "—"}</td>
          <td>${esc(call.pdd_ms ?? "—")}</td><td>${esc(call.setup_ms ?? "—")}</td><td>${esc(call.duration_ms ?? "—")}</td>
          <td>${esc(call.messages_total ?? 0)}</td><td>${flags || '<span class="muted">—</span>'}</td>
          <td><details class="ladder"><summary>${(call.messages || []).length} msgs</summary><div class="ladder-table">${ladder}</div></details></td>
        </tr>`;
      }
      html += `</tbody></table></div>`;
    }

    const streams = rtp.streams || [];
    html += `<h4>RTP streams (${streams.length} shown of ${rtp.total_streams || 0})</h4>`;
    if (!streams.length) {
      html += `<p class="hint">No RTP identified. If media is encrypted with SRTP, payloads are not decodable without keys.</p>`;
    } else {
      html += `<div class="table-wrap"><table class="table"><thead><tr>
        <th>Stream</th><th>SSRC</th><th>Codec</th><th>Packets</th><th>Loss</th><th>Jitter</th>
        <th>Bitrate</th><th>MOS</th><th>Duration</th></tr></thead><tbody>`;
      for (const s of streams) {
        html += `<tr>
          <td class="mono">${esc(s.src)}:${esc(s.sport)} → ${esc(s.dst)}:${esc(s.dport)}</td>
          <td class="mono">${esc(s.ssrc)}</td>
          <td>${esc(s.codec)} <span class="muted">(PT ${esc(s.payload_type)}, ${esc(s.clock_rate)} Hz)</span></td>
          <td>${esc(s.packets)}</td>
          <td><span class="badge ${s.loss_pct > 5 ? "bad" : s.loss_pct > 1 ? "warn" : "ok"}">${esc(s.loss_pct)}%</span></td>
          <td>${esc(s.jitter_ms)} ms</td>
          <td>${esc(s.bitrate_kbps)} kbps</td>
          <td>${esc(s.mos_estimate)}</td>
          <td>${esc(s.duration_sec)} s</td>
        </tr>`;
      }
      html += `</tbody></table></div>`;
    }
    if (rtp.aggregate) {
      html += `<p class="hint">Aggregate RTP loss ${esc(rtp.aggregate.loss_pct)}% · avg jitter ${esc(rtp.aggregate.avg_jitter_ms)} ms · one-way streams ${esc(rtp.one_way_streams || 0)}</p>`;
    }
    html += `<details style="margin-top:12px"><summary class="muted small">Top talkers &amp; raw metadata</summary>` +
      `<pre class="json">${esc(JSON.stringify({ meta, methods: sip.methods, response_codes: sip.response_codes }, null, 2))}</pre></details>`;
    html += `</div>`;
    node.innerHTML = html;
  }

  // ---------------------------------------------------------------- capture
  let capSince = 0;
  let capTimer = null;
  let capRows = 0;

  async function refreshCapture() {
    try {
      const data = await API.call(`/api/capture?since=${capSince}`);
      capSince = Math.max(capSince, (Number(data.next_id) || 1) - 1);
      setCaptureState(data);
      appendCaptureMessages(data.messages || []);
      if (data.running) startCapturePolling();
    } catch (err) {
      $("#capFeedState").textContent = `error: ${err.message}`;
    }
  }

  function setCaptureState(data) {
    const counts = data.counts || {};
    $("#ccSip").textContent = fmtNum(counts.sip || 0);
    $("#ccRtp").textContent = fmtNum(counts.rtp || 0);
    $("#ccDatagrams").textContent = fmtNum(counts.datagrams || 0);
    $("#ccErrors").textContent = fmtNum((counts.errors || 0) + (counts.bad_hep || 0) + (counts.parse_errors || 0));
    const status = $("#capStatus");
    status.textContent = data.running ? "running" : "stopped";
    status.className = `status-chip ${data.running ? "running" : ""}`;
    $("#capFeedState").textContent = data.running
      ? `${data.mode} · :${data.port} · ${data.buffered} buffered`
      : "idle";
    if (data.mode) $("#capMode").value = data.mode;
    if (data.port) $("#capPort").value = data.port;
  }

  function appendCaptureMessages(messages) {
    const body = $("#capTable");
    if (!messages.length) return;
    if (capRows === 0) body.innerHTML = "";
    const fragment = document.createDocumentFragment();
    for (const msg of messages.slice(-500)) {
      const tr = document.createElement("tr");
      const flow = msg.kind === "sip"
        ? `${msg.src}:${msg.sport} → ${msg.dst || "?"}:${msg.dport}`
        : `${msg.src}:${msg.sport} → ${msg.dst || "?"}:${msg.dport}`;
      const kind = msg.kind === "rtp"
        ? `<span class="badge info">RTP</span>`
        : `<span class="badge ok">SIP</span>`;
      const method = msg.kind === "rtp"
        ? `PT ${msg.rtp ? msg.rtp.pt : "?"} · ${msg.rtp ? msg.rtp.size : 0} B`
        : (msg.method || (msg.status ? `${msg.status} ${msg.reason || ""}` : "—"));
      const summary = msg.kind === "rtp"
        ? `SSRC ${msg.rtp ? msg.rtp.ssrc : "—"} seq ${msg.rtp ? msg.rtp.seq : "—"}`
        : ((msg.summary || {}).start_line || "");
      tr.innerHTML = `<td class="mono small">${esc(fmtClock(new Date((msg.ts || 0) * 1000)))}</td>
        <td class="mono small">${esc(flow)}</td><td>${kind}</td>
        <td>${esc(method)}</td><td class="mono small">${esc(msg.call_id || "—")}</td>
        <td class="mono small">${esc(summary)}</td>`;
      fragment.appendChild(tr);
      capRows += 1;
    }
    body.appendChild(fragment);
    while (body.childElementCount > 800) body.removeChild(body.firstElementChild);
    const wrap = body.closest(".table-wrap");
    if (wrap) wrap.scrollTop = wrap.scrollHeight;
  }

  function startCapturePolling() {
    if (capTimer) return;
    $("#capFeedState").textContent = "listening…";
    capTimer = setInterval(refreshCapture, 1200);
  }
  function stopCapturePolling() {
    if (capTimer) { clearInterval(capTimer); capTimer = null; }
    $("#capFeedState").textContent = "idle";
  }

  // ---------------------------------------------------------------- HA
  function renderMockState(mock) {
    const box = $("#haMockState");
    if (!box) return;
    const targets = mock.targets || [];
    const running = !!mock.running;
    $("#haStatus").textContent = running ? `running :${mock.base_port ?? ""}` : "stopped";
    $("#haStatus").className = `status-chip ${running ? "running" : ""}`;
    if (!targets.length) {
      box.innerHTML = `<p class="hint">Start the mock pair to get two controllable SIP responders.</p>`;
      return;
    }
    box.innerHTML = targets.map((target) => `
      <div class="ha-target ${target.up ? "" : "down"}">
        <div class="t-head"><span class="t-name">${esc(target.name || target.id)}</span>
          <span class="badge ${target.up ? "ok" : "bad"}">${target.up ? "UP" : "DOWN"}</span></div>
        <div class="t-meta">${esc(target.host || "127.0.0.1")}:${esc(target.port)} · ${esc(fmtNum(target.requests || 0))} requests</div>
        <div class="t-actions">
          <button class="btn small ghost" data-ha-toggle="${esc(target.id)}" data-up="1">Set up</button>
          <button class="btn small ghost" data-ha-toggle="${esc(target.id)}" data-up="0">Set down</button>
        </div>
      </div>`).join("");
  }

  async function refreshHa() {
    try {
      const data = await API.call("/api/ha");
      renderMockState(data);
    } catch (_) { /* ignore */ }
  }

  function haTargets() {
    const mock = ((portalState || {}).ha || {}).mocks || {};
    return (mock.targets || []).map((target) => ({
      id: target.id,
      name: target.name || target.id,
      host: target.host || "127.0.0.1",
      port: target.port,
      protocol: "sip",
      transport: "udp",
      expect: [200, 401, 403, 404],
    }));
  }

  function renderHaResult(node, result) {
    if (!node || !result) return;
    const targets = result.targets || [];
    const cards = [
      ["Healthy", result.healthy ? "yes" : "no"],
      ["Duration", `${result.duration_sec ?? "—"} s`],
      ["Interval", `${result.interval_ms ?? "—"} ms`],
      ["Threshold", result.threshold ?? "—"],
      ["Mismatches", (result.mismatches || []).length],
      ["Scenario", result.scenario_mode ? "yes" : "no"],
    ];
    let html = `<div class="panel"><div class="panel-head"><h3>HA monitor result</h3></div>
      <div class="result-summary">${cards.map(([k, v]) =>
        `<div class="rs"><span>${esc(k)}</span><b>${esc(String(v))}</b></div>`).join("")}</div>`;
    html += `<div class="ha-targets">` + targets.map((target) => `
      <div class="ha-target ${target.current === "up" ? "" : "down"}">
        <div class="t-head"><span class="t-name">${esc(target.name)}</span>
          <span class="badge ${target.current === "up" ? "ok" : "bad"}">${esc(target.current)}</span></div>
        <div class="t-meta">${esc(target.endpoint)} · ${esc(target.protocol)} · avail ${esc(target.availability_pct ?? "—")}%</div>
        <div class="result-summary" style="margin-top:8px">
          <div class="rs"><span>avg</span><b>${esc(fmtMs(target.avg_ms))}</b></div>
          <div class="rs"><span>p95</span><b>${esc(fmtMs(target.p95_ms))}</b></div>
          <div class="rs"><span>outage</span><b>${esc(target.outage_sec ?? 0)} s</b></div>
          <div class="rs"><span>detect</span><b>${esc(target.detection_ms ? `${target.detection_ms} ms` : "—")}</b></div>
          <div class="rs"><span>recover</span><b>${esc(target.recovery_ms ? `${target.recovery_ms} ms` : "—")}</b></div>
          <div class="rs"><span>probes</span><b>${esc(target.probes ?? 0)}</b></div>
        </div>
      </div>`).join("") + `</div>`;
    const events = result.scenario_events || [];
    if (events.length) {
      html += `<h4>Scenario timeline</h4><div class="transition-list">` + events.map((event) =>
        `<div class="transition"><span class="t">${esc(event.t)}s</span><span>${esc(event.description || event.action)}</span></div>`
      ).join("") + `</div>`;
    }
    const transitions = targets.flatMap((target) =>
      (target.transitions || []).map((tr) => ({ ...tr, name: target.name })));
    if (transitions.length) {
      html += `<h4>State transitions</h4><div class="transition-list">` + transitions.map((tr) =>
        `<div class="transition"><span class="t">${esc(tr.t)}s</span>` +
        `<span>${esc(tr.name)}: ${esc(tr.from)} → ${esc(tr.to)}` +
        `${tr.detection_ms ? ` · detected in ${esc(tr.detection_ms)} ms` : ""}` +
        `${tr.recovery_ms ? ` · recovered in ${esc(tr.recovery_ms)} ms` : ""}` +
        `</span></div>`).join("") + `</div>`;
    }
    if (result.mismatches && result.mismatches.length) {
      html += `<div class="banner warn" style="margin-top:12px">Observed state did not match the injected scenario for: ${esc(result.mismatches.join(", "))}</div>`;
    }
    html += `</div>`;
    node.innerHTML = html;
  }

  function renderKeepalived(result) {
    const box = $("#kaOutput");
    if (!box) return;
    box.innerHTML = `<details open><summary>keepalived.conf</summary><pre>${esc(result.config || "")}</pre></details>` +
      `<details><summary>check_sip.sh</summary><pre>${esc(result.check_script || "")}</pre></details>` +
      `<details><summary>notify.sh</summary><pre>${esc(result.notify_script || "")}</pre></details>` +
      `<details><summary>Notes</summary><pre>${esc((result.notes || []).join("\n"))}</pre></details>`;
  }

  // ---------------------------------------------------------------- adapters
  function fsBody() {
    return {
      host: $("#fsHost").value.trim(),
      port: Number($("#fsPort").value),
      password: $("#fsPassword").value,
      custom_allow: splitList($("#fsAllow").value),
    };
  }
  function kamBody() {
    return {
      kamcmd: $("#kamPath").value.trim() || "kamcmd",
      server: $("#kamServer").value.trim(),
      custom_allow: splitList($("#kamAllow").value),
    };
  }
  function splitList(value) {
    return String(value || "").split(/[,\n]/).map((s) => s.trim()).filter(Boolean);
  }

  async function testFreeSwitch() {
    $("#fsStatus").textContent = "testing…";
    $("#fsStatus").className = "status-chip running";
    try {
      const result = await API.call("/api/adapters/freeswitch/test", { method: "POST", body: fsBody() });
      $("#fsStatus").textContent = result.ok ? "connected" : "unreachable";
      $("#fsStatus").className = `status-chip ${result.ok ? "ok" : "bad"}`;
      $("#fsOutput").textContent = result.ok
        ? `FreeSWITCH ${result.version || ""}\n\n${result.status || ""}`
        : `Connection failed:\n${result.error || "unknown error"}`;
      logAdapter("#fsLog", result.ok ? "success" : "error",
        result.ok ? `ESL connected in ${result.duration_ms} ms` : result.error);
      toast(result.ok ? "FreeSWITCH ESL connected" : "FreeSWITCH ESL unreachable", result.ok ? "ok" : "err");
    } catch (err) {
      $("#fsStatus").textContent = "error";
      $("#fsStatus").className = "status-chip bad";
      logAdapter("#fsLog", "error", err.message);
      toast(err.message, "err");
    }
  }

  async function execFreeSwitch() {
    const command = $("#fsCmd").value.trim();
    if (!command) { toast("Enter a command", "err"); return; }
    try {
      const result = await API.call("/api/adapters/freeswitch/exec", { method: "POST", body: { ...fsBody(), command } });
      $("#fsOutput").textContent = result.blocked
        ? `BLOCKED\n${result.error}\n\nCommand was not executed.`
        : (result.ok ? result.output : `Error: ${result.error || "command failed"}`);
      logAdapter("#fsLog", result.ok ? "info" : (result.blocked ? "warn" : "error"),
        `${command} → ${result.ok ? `${result.duration_ms} ms` : (result.error || "failed")}`);
    } catch (err) { toast(err.message, "err"); }
  }

  async function testKamailio() {
    $("#kamStatus").textContent = "testing…";
    $("#kamStatus").className = "status-chip running";
    try {
      const result = await API.call("/api/adapters/kamailio/test", { method: "POST", body: kamBody() });
      $("#kamStatus").textContent = result.ok ? "connected" : "unreachable";
      $("#kamStatus").className = `status-chip ${result.ok ? "ok" : "bad"}`;
      $("#kamOutput").textContent = result.ok
        ? `${result.version || ""}\n\n${result.uptime || ""}\n\nbinary: ${result.binary || "—"}`
        : `Connection failed:\n${result.error || "unknown error"}`;
      logAdapter("#kamLog", result.ok ? "success" : "error",
        result.ok ? `kamcmd reachable (${result.binary || "kamcmd"})` : result.error);
      toast(result.ok ? "Kamailio reachable" : "Kamailio unreachable", result.ok ? "ok" : "err");
    } catch (err) {
      $("#kamStatus").textContent = "error";
      $("#kamStatus").className = "status-chip bad";
      logAdapter("#kamLog", "error", err.message);
      toast(err.message, "err");
    }
  }

  async function execKamailio() {
    const command = $("#kamCmd").value.trim();
    if (!command) { toast("Enter a command", "err"); return; }
    try {
      const result = await API.call("/api/adapters/kamailio/exec", { method: "POST", body: { ...kamBody(), command } });
      $("#kamOutput").textContent = result.blocked
        ? `BLOCKED\n${result.error}\n\nCommand was not executed.`
        : (result.ok ? (result.output || "(no output)") : `Error: ${result.error || "command failed"}\n\n${result.output || ""}`);
      logAdapter("#kamLog", result.ok ? "info" : (result.blocked ? "warn" : "error"),
        `${command} → ${result.ok ? `ok in ${result.duration_ms} ms` : (result.error || "failed")}`);
    } catch (err) { toast(err.message, "err"); }
  }

  function logAdapter(selector, level, message) {
    appendEvents($(selector), [{ t: Date.now() / 1000, level, message }]);
  }

  // ---------------------------------------------------------------- admin
  async function loadJobs() {
    try {
      const data = await API.call("/api/jobs?limit=100");
      const jobs = data.jobs || [];
      const body = $("#jobsTable");
      if (!jobs.length) {
        body.innerHTML = `<tr><td colspan="6" class="empty">No jobs.</td></tr>`;
        return;
      }
      body.innerHTML = jobs.map((job) => {
        const badge = { succeeded: "ok", failed: "bad", cancelled: "warn", running: "info" }[job.status] || "";
        const actions = ["running", "queued"].includes(job.status)
          ? `<button class="btn small ghost" data-job-cancel="${esc(job.id)}">Cancel</button>`
          : `<button class="btn small ghost" data-job-delete="${esc(job.id)}">Delete</button>`;
        return `<tr>
          <td><b>${esc(job.title)}</b><div class="muted small mono">${esc(job.id)}</div></td>
          <td><span class="badge">${esc(job.kind)}</span></td>
          <td><span class="badge ${badge}">${esc(job.status)}</span>${job.error ? `<div class="small" style="color:var(--bad)">${esc(job.error)}</div>` : ""}</td>
          <td><div class="progress" style="width:110px;margin:0"><div class="bar" style="width:${Number(job.progress) || 0}%"></div></div></td>
          <td class="muted small">${esc(fmtDate(job.created_at))}</td>
          <td class="right">${actions}</td>
        </tr>`;
      }).join("");
    } catch (err) { toast(err.message, "err"); }
  }

  async function loadAudit() {
    try {
      const data = await API.call("/api/audit?limit=200");
      const entries = data.audit || [];
      const body = $("#auditTable");
      if (!entries.length) {
        body.innerHTML = `<tr><td colspan="5" class="empty">No audit entries.</td></tr>`;
        return;
      }
      const outcomeBadge = (outcome) => {
        const cls = outcome === "ok" || outcome === "succeeded" ? "ok"
          : outcome === "blocked" ? "warn" : outcome === "failed" ? "bad" : "";
        return `<span class="badge ${cls}">${esc(outcome || "—")}</span>`;
      };
      body.innerHTML = entries.map((entry) => `<tr>
        <td class="mono small">${esc(fmtDate(entry.ts))}</td>
        <td><b>${esc(entry.action)}</b></td>
        <td class="mono small">${esc(entry.target || "—")}</td>
        <td>${outcomeBadge(entry.outcome)}</td>
        <td><details><summary class="muted small">detail</summary><pre class="json">${esc(JSON.stringify(entry.detail || {}, null, 2))}</pre></details></td>
      </tr>`).join("");
    } catch (err) { toast(err.message, "err"); }
  }

  async function saveSettings() {
    const body = {
      scope: {
        allow_localhost: $("#setLocalhost").checked,
        hosts: splitList($("#setHosts").value),
        networks: splitList($("#setNetworks").value),
      },
      safety: {
        max_pps: Number($("#setMaxPps").value),
        max_concurrency: Number($("#setMaxConc").value),
        max_load_duration: Number($("#setMaxDuration").value),
        max_upload_mb: Number($("#setMaxUpload").value),
      },
      adapters: {
        logs: { paths: splitList($("#setLogPaths").value) },
        freeswitch: { host: $("#fsHost").value.trim(), port: Number($("#fsPort").value) },
        kamailio: { kamcmd: $("#kamPath").value.trim(), server: $("#kamServer").value.trim() },
      },
    };
    const token = $("#setToken").value;
    if (token) body.token = token;
    try {
      const result = await API.call("/api/settings", { method: "POST", body });
      if (token) {
        API.token = token;
        localStorage.setItem(TOKEN_KEY, token);
        $("#clientToken").value = token;
      }
      toast("Settings saved", "ok");
      $("#setToken").value = "";
      portalState = null;
      settingsFilled = false;
      await loadState();
      if (result.settings) fillSettings(result.settings);
      settingsFilled = true;
    } catch (err) { toast(err.message, "err"); }
  }

  // ---------------------------------------------------------------- actions
  async function startLab() {
    try {
      const result = await API.call("/api/lab/start", { method: "POST", body: {} });
      toast(`SIP lab listening on :${result.lab.udp_port}`, "ok");
      await loadState();
    } catch (err) { toast(err.message, "err"); }
  }

  async function stopLab() {
    try {
      await API.call("/api/lab/stop", { method: "POST", body: {} });
      toast("SIP lab stopped");
      await loadState();
    } catch (err) { toast(err.message, "err"); }
  }

  async function bootstrapLab() {
    toast("Starting lab and generating a demo capture…");
    try {
      await API.call("/api/lab/start", { method: "POST", body: {} });
      showView("pcap");
      await startJob("/api/pcap/sample", {}, {
        panel: "pcap", log: "#pcapLog", progress: "#pcapProgress",
        status: "#pcapStatus", result: "#pcapResult", render: renderPcapResult,
        successMessage: "Sample capture analysed",
      });
      await loadState();
    } catch (err) { toast(err.message, "err"); }
  }

  async function startHaMocks() {
    try {
      const data = await API.call("/api/ha/mock/start", {
        method: "POST", body: { base_port: Number($("#haBasePort").value) },
      });
      renderMockState(data);
      toast(`Mock pair listening on :${data.base_port} and :${data.base_port + 1}`, "ok");
      await loadState();
    } catch (err) { toast(err.message, "err"); }
  }

  async function stopHaMocks() {
    try {
      const data = await API.call("/api/ha/mock/stop", { method: "POST", body: {} });
      renderMockState(data);
      await loadState();
    } catch (err) { toast(err.message, "err"); }
  }

  async function toggleHa(targetId, up) {
    try {
      const data = await API.call("/api/ha/mock/toggle", {
        method: "POST", body: { id: targetId, up },
      });
      renderMockState(data);
      toast(`${targetId} set ${up ? "UP" : "DOWN"}`, up ? "ok" : "err");
    } catch (err) { toast(err.message, "err"); }
  }

  function haSpec() {
    const targets = haTargets();
    if (!targets.length) throw new Error("Start the HA mock pair first");
    return {
      targets,
      interval_ms: Number($("#haInterval").value),
      threshold: Number($("#haThreshold").value),
      duration: Number($("#haDuration").value),
    };
  }

  async function runHaMonitor() {
    let spec;
    try { spec = haSpec(); } catch (err) { toast(err.message, "err"); return; }
    clearNode("#haResult");
    await startJob("/api/ha/monitor", spec, {
      panel: "ha", log: "#haLog", progress: "#haProgress", status: "#haStatus",
      result: "#haResult", render: renderHaResult, skipMetric: true,
      successMessage: "HA monitor finished",
    });
  }

  async function runHaScenario() {
    let spec;
    try { spec = haSpec(); } catch (err) { toast(err.message, "err"); return; }
    spec.duration = Math.max(Number($("#haDuration").value), 18);
    clearNode("#haResult");
    await startJob("/api/ha/scenario", spec, {
      panel: "ha", log: "#haLog", progress: "#haProgress", status: "#haStatus",
      result: "#haResult", render: renderHaResult, skipMetric: true,
      successMessage: "Failover scenario finished",
    });
  }

  async function generateKeepalived() {
    try {
      const result = await API.call("/api/ha/config", {
        method: "POST",
        body: {
          vip: $("#kaVip").value.trim(),
          interface: $("#kaIface").value.trim(),
          priority: Number($("#kaPriority").value),
          peer: $("#kaPeer").value.trim(),
          router_id: Number($("#kaRouterId").value),
          check_port: Number($("#kaPort").value),
        },
      });
      renderKeepalived(result);
      toast("keepalived configuration generated", "ok");
    } catch (err) { toast(err.message, "err"); }
  }

  async function cancelJobById(jobId) {
    try {
      await API.call(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST", body: {} });
      toast("Cancellation requested");
    } catch (err) { toast(err.message, "err"); }
  }

  async function deleteJobById(jobId) {
    try {
      await API.call(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
      toast("Job removed");
      loadJobs();
    } catch (err) { toast(err.message, "err"); }
  }

  // ---------------------------------------------------------------- bindings
  function bind() {
    $$(".nav-item").forEach((button) => {
      button.addEventListener("click", () => showView(button.dataset.view));
    });

    document.addEventListener("click", (event) => {
      const goto = event.target.closest("[data-goto]");
      if (goto) { showView(goto.dataset.goto); return; }
      const action = event.target.closest("[data-action]");
      if (action) {
        const name = action.dataset.action;
        if (name === "bootstrap-lab") bootstrapLab();
        if (name === "flow-lab") {
          $("#flowHost").value = "127.0.0.1"; $("#flowPort").value = 5060;
          $("#flowTransport").value = "udp"; $("#flowFrom").value = "sip:alice@voip.lab";
          $("#flowTo").value = "sip:ivr@voip.lab"; $("#flowUser").value = "alice";
          $("#flowPass").value = "secret"; $("#flowDomain").value = "voip.lab";
          syncFlowFields(); toast("Flow form pointed at the built-in lab");
        }
        if (name === "flow-cancel") cancelPanel("flow");
        if (name === "load-lab") {
          $("#loadHost").value = "127.0.0.1"; $("#loadPort").value = 5060;
          $("#loadTransport").value = "udp"; $("#loadUser").value = "alice";
          $("#loadPass").value = "secret"; $("#loadDomain").value = "voip.lab";
          toast("Load target pointed at the built-in lab");
        }
        if (name === "load-cancel") cancelPanel("load");
        if (name === "sec-cancel") cancelPanel("sec");
        if (name === "pcap-sample") {
          clearNode("#pcapResult");
          startJob("/api/pcap/sample", {}, {
            panel: "pcap", log: "#pcapLog", progress: "#pcapProgress",
            status: "#pcapStatus", result: "#pcapResult", render: renderPcapResult,
            successMessage: "Sample capture analysed",
          });
        }
        if (name === "cap-reset") {
          API.call("/api/capture/reset", { method: "POST", body: {} }).then((data) => {
            capSince = Math.max(0, (Number(data.next_id) || 1) - 1);
            capRows = 0; $("#capTable").innerHTML = "";
            setCaptureState(data); toast("Capture buffer cleared");
          }).catch((err) => toast(err.message, "err"));
        }
        if (name === "fs-quick") { $("#fsCmd").value = action.dataset.cmd; execFreeSwitch(); }
        if (name === "kam-quick") { $("#kamCmd").value = action.dataset.cmd; execKamailio(); }
        if (name === "ha-cancel") cancelPanel("ha");
        if (name === "jobs-refresh") loadJobs();
        if (name === "audit-refresh") loadAudit();
      }
      const haToggle = event.target.closest("[data-ha-toggle]");
      if (haToggle) { toggleHa(haToggle.dataset.haToggle, haToggle.dataset.up === "1"); }
      const cancel = event.target.closest("[data-job-cancel]");
      if (cancel) cancelJobById(cancel.dataset.jobCancel);
      const del = event.target.closest("[data-job-delete]");
      if (del) deleteJobById(del.dataset.jobDelete);
    });

    document.addEventListener("job-finished", () => {
      loadState();
      if (currentView === "admin") loadJobs();
    });

    $("#refreshBtn").addEventListener("click", () => loadState(true));
    $("#labStartBtn").addEventListener("click", startLab);
    $("#labStopBtn").addEventListener("click", stopLab);

    // Flows
    $("#flow").addEventListener("change", syncFlowFields);
    $("#flowTransport").addEventListener("change", syncFlowFields);
    $("#flowForm").addEventListener("submit", (event) => {
      event.preventDefault();
      const spec = flowSpec();
      if (!spec.target.host) { toast("Target host is required", "err"); return; }
      startJob("/api/flows", spec, {
        panel: "flow", log: "#flowLog", progress: "#flowProgress", status: "#flowStatus",
        result: "#flowResult", render: renderFlowResult,
        successMessage: "Flow executed",
      });
    });

    // Load
    $("#loadForm").addEventListener("submit", (event) => {
      event.preventDefault();
      loadPoints = [];
      updateLoadMetrics({ attempted: 0, completed: 0, succeeded: 0, failed: 0, active: 0,
        cps_achieved: 0, latency_ms: {}, response_codes: {} });
      const spec = {
        scenario: $("#loadScenario").value,
        target: {
          host: $("#loadHost").value.trim(),
          port: Number($("#loadPort").value),
          transport: $("#loadTransport").value,
        },
        rate: Number($("#loadRate").value),
        duration: Number($("#loadDuration").value),
        concurrency: Number($("#loadConcurrency").value),
        ramp: Number($("#loadRamp").value),
        auth: {
          username: $("#loadUser").value,
          password: $("#loadPass").value,
          domain: $("#loadDomain").value.trim(),
        },
        unique_users: $("#loadUnique").checked,
        username_prefix: $("#loadPrefix").value.trim() || "load",
        call_duration: Number($("#loadCallDuration").value),
        rtp: $("#loadRtp").checked,
        acknowledge: $("#loadAck").checked,
      };
      startJob("/api/loadtest", spec, {
        panel: "load", log: "#loadLog", progress: "#loadProgress", status: "#loadStatus",
        result: "#loadResult", render: renderLoadResult, skipMetric: true,
        successMessage: "Load test finished",
        onEvent: (ev) => {
          if (ev.level === "metric" && ev.data) updateLoadMetrics(ev.data);
        },
      });
    });

    // Security
    $("#secForm").addEventListener("submit", (event) => {
      event.preventDefault();
      const checks = $$(".sec-check:checked").map((box) => box.value);
      if (!checks.length) { toast("Select at least one check", "err"); return; }
      const spec = {
        target: {
          host: $("#secHost").value.trim(),
          port: Number($("#secPort").value),
          transport: $("#secTransport").value,
        },
        tls_port: Number($("#secTlsPort").value),
        auth: { username: $("#secUser").value.trim() },
        checks,
        confirm: $("#secConfirm").checked,
        wordlist: splitList($("#secWordlist").value),
        flood_rate: Number($("#secFloodRate").value),
        flood_duration: Number($("#secFloodDuration").value),
        flood_concurrency: Number($("#secFloodConcurrency").value),
      };
      startJob("/api/security/scan", spec, {
        panel: "sec", log: "#secLog", progress: "#secProgress", status: "#secStatus",
        result: "#secResult", render: renderSecurityResult,
        successMessage: "Security assessment finished",
      });
    });

    // PCAP
    $("#pcapFile").addEventListener("change", () => {
      const file = $("#pcapFile").files[0];
      const drop = $("#pcapDrop");
      if (file) {
        drop.classList.add("has-file");
        drop.querySelector("b").textContent = `${file.name} · ${(file.size / 1024).toFixed(0)} KiB`;
        $("#pcapAnalyzeBtn").disabled = false;
      } else {
        drop.classList.remove("has-file");
        drop.querySelector("b").textContent = "Choose a PCAP / PCAPNG file";
        $("#pcapAnalyzeBtn").disabled = true;
      }
    });
    $("#pcapDrop").addEventListener("dragover", (event) => {
      event.preventDefault(); $("#pcapDrop").classList.add("drag");
    });
    $("#pcapDrop").addEventListener("dragleave", () => $("#pcapDrop").classList.remove("drag"));
    $("#pcapDrop").addEventListener("drop", (event) => {
      event.preventDefault();
      $("#pcapDrop").classList.remove("drag");
      if (event.dataTransfer.files.length) {
        $("#pcapFile").files = event.dataTransfer.files;
        $("#pcapFile").dispatchEvent(new Event("change"));
      }
    });
    $("#pcapAnalyzeBtn").addEventListener("click", () => {
      const file = $("#pcapFile").files[0];
      if (!file) return;
      clearNode("#pcapResult");
      startJob(`/api/pcap/analyze?name=${encodeURIComponent(file.name)}`, undefined, {
        panel: "pcap", log: "#pcapLog", progress: "#pcapProgress",
        status: "#pcapStatus", result: "#pcapResult", render: renderPcapResult,
        raw: file, successMessage: "Capture analysed",
      });
    });

    // Capture
    $("#capMode").addEventListener("change", () => {
      $("#capPort").value = $("#capMode").value === "hep" ? 9060 : 9062;
    });
    $("#capStart").addEventListener("click", async () => {
      try {
        const data = await API.call("/api/capture/start", {
          method: "POST",
          body: { mode: $("#capMode").value, port: Number($("#capPort").value) },
        });
        capSince = Math.max(0, (Number(data.next_id) || 1) - 1);
        capRows = 0; $("#capTable").innerHTML = "";
        setCaptureState(data);
        startCapturePolling();
        toast(`Capture listening on :${data.port} (${data.mode})`, "ok");
        await loadState();
      } catch (err) { toast(err.message, "err"); }
    });
    $("#capStop").addEventListener("click", async () => {
      try {
        const data = await API.call("/api/capture/stop", { method: "POST", body: {} });
        stopCapturePolling();
        setCaptureState(data);
        toast("Capture stopped");
      } catch (err) { toast(err.message, "err"); }
    });

    // FreeSWITCH / Kamailio
    $("#fsTestBtn").addEventListener("click", testFreeSwitch);
    $("#fsExecBtn").addEventListener("click", execFreeSwitch);
    $("#fsCmd").addEventListener("keydown", (event) => { if (event.key === "Enter") execFreeSwitch(); });
    $("#kamTestBtn").addEventListener("click", testKamailio);
    $("#kamExecBtn").addEventListener("click", execKamailio);
    $("#kamCmd").addEventListener("keydown", (event) => { if (event.key === "Enter") execKamailio(); });

    // HA
    $("#haStart").addEventListener("click", startHaMocks);
    $("#haStop").addEventListener("click", stopHaMocks);
    $("#haMonitorBtn").addEventListener("click", runHaMonitor);
    $("#haScenarioBtn").addEventListener("click", runHaScenario);
    $("#kaGenerate").addEventListener("click", generateKeepalived);

    // Settings / admin
    $("#settingsSave").addEventListener("click", saveSettings);
    $("#clientTokenSave").addEventListener("click", () => {
      API.token = $("#clientToken").value.trim();
      if (API.token) localStorage.setItem(TOKEN_KEY, API.token);
      else localStorage.removeItem(TOKEN_KEY);
      toast(API.token ? "API token stored for this browser" : "API token cleared", "ok");
      loadState(true);
    });

    window.addEventListener("resize", () => { if (loadPoints.length) drawLoadChart(); });
    setInterval(() => { $("#clock").textContent = fmtClock(); }, 1000);
  }

  // ---------------------------------------------------------------- boot
  async function boot() {
    bind();
    syncFlowFields();
    setInterval(loadState, 6000);
    await loadState();
    if (currentView === "capture") refreshCapture();
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
