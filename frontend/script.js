/* ResQFlow 2.0 — Dynamic, XSS-safe frontend driving all Flask APIs & Leaflet overlays. */
(async function () {
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  let user = null;
  let isRegister = false;
  let mapData = null;
  let disasters = [];
  let mainMap = null, mainLayers = [];
  let algoMap = null, algoLayers = [];

  async function api(url, opts) {
    const res = await fetch(url, Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {}));
    const data = await res.json().catch(() => ({}));
    if (!res.ok && !("success" in data) && !("error" in data)) throw new Error(`HTTP ${res.status}`);
    return { ok: res.ok, status: res.status, data };
  }

  function msg(id, text, ok) {
    const el = $(id);
    if (!el) return;
    el.textContent = text || "";
    el.className = "msg " + (ok ? "ok" : "err");
  }

  function showApp(u) {
    user = u;
    $("auth-view").classList.add("hidden");
    $("app-view").classList.remove("hidden");
    $("hdr-user").classList.remove("hidden");
    $("hdr-name").textContent = `${u.username} (${u.role})`;
    $("tab-report").classList.toggle("hidden", !["user", "admin"].includes(u.role));
    $("tab-volunteer").classList.toggle("hidden", !["volunteer", "admin"].includes(u.role));
    $("tab-admin").classList.toggle("hidden", u.role !== "admin");
    refreshAll();
    switchPanel("disasters");
  }

  function switchPanel(name) {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.getAttribute("data-panel") === name));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "panel-" + name));
    if (name === "map") { ensureMainMap(); renderMainMap(); setTimeout(() => mainMap.invalidateSize(), 120); }
    if (name === "algo") { ensureAlgoMap(); setTimeout(() => algoMap.invalidateSize(), 120); }
    if (name === "volunteer") loadVolunteerHub();
  }

  document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", () => switchPanel(b.getAttribute("data-panel"))));

  // ---- Auth ----
  $("auth-toggle-btn").addEventListener("click", () => {
    isRegister = !isRegister;
    $("auth-title").textContent = isRegister ? "Create Citizen Account" : "Sign in to ResQFlow";
    $("auth-submit").textContent = isRegister ? "Create Account" : "Sign In";
    $("auth-toggle-btn").textContent = isRegister ? "Already have an account? Sign in" : "New citizen? Create an account";
    msg("auth-msg", "", true);
  });

  $("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const url = isRegister ? "/api/register" : "/api/login";
    const { ok, data } = await api(url, {
      method: "POST",
      body: JSON.stringify({ username: $("auth-user").value.trim(), password: $("auth-pass").value }),
    });
    if (ok && data.success) showApp({ username: data.username, role: data.role });
    else msg("auth-msg", data.message || data.error || "Authentication failed.", false);
  });

  $("logout-btn").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" });
    location.reload();
  });

  // ---- Load & Populate Everything Dynamically ----
  async function refreshAll() {
    const [mRes, dRes] = await Promise.all([api("/api/map-data"), api("/api/disasters")]);
    if (mRes.ok) mapData = mRes.data;
    if (dRes.ok) disasters = dRes.data;
    renderKPIs();
    populateSelects();
    renderDisasters();
    renderRoster();
    if (mainMap) renderMainMap();
  }

  function renderKPIs() {
    if (!mapData) return;
    const active = disasters.filter((d) => d.status !== "Resolved");
    const emg = active.filter((d) => d.is_emergency).length;
    const avail = mapData.volunteers.filter((v) => v.is_available).length;
    const crit = (mapData.graph.critical_roads || []).length;
    $("kpi-strip").innerHTML = [
      ["Active Incidents", active.length],
      ["Critical Emergencies", emg],
      ["Available Responders", `${avail} / ${mapData.volunteers.length}`],
      ["Blocked Roads", mapData.blocked_roads.length],
      ["Critical Bridges (Tarjan)", crit],
    ].map(([l, v]) => `<div class="kpi-box"><small>${esc(l)}</small><strong>${esc(v)}</strong></div>`).join("");
  }

  function populateSelects() {
    if (!mapData) return;
    const locOpts = mapData.locations.map((l) => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
    const typeOpts = mapData.disaster_types.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("");
    ["cmp-from", "cmp-to", "r-loc"].forEach((id) => {
      const el = $(id), prev = el.value;
      el.innerHTML = locOpts;
      if (prev && mapData.locations.includes(prev)) el.value = prev;
    });
    if ($("cmp-to").options.length > 5 && !$("cmp-to").dataset.init) {
      $("cmp-to").selectedIndex = 5;
      $("cmp-to").dataset.init = "1";
    }
    $("r-type").innerHTML = typeOpts;

    const activeDis = disasters.filter((d) => d.status !== "Resolved");
    const disOpts = activeDis.length
      ? activeDis.map((d) => `<option value="${d.id}">#${d.id} ${esc(d.type)} @ ${esc(d.location)} (Sev ${d.severity})</option>`).join("")
      : '<option value="">No active incidents</option>';
    ["ks-dis", "a-dis", "a-res-dis"].forEach((id) => { const el = $(id), prev = el.value; el.innerHTML = disOpts; if (prev) el.value = prev; });

    const availVol = mapData.volunteers.filter((v) => v.is_available);
    $("a-vol").innerHTML = availVol.length
      ? availVol.map((v) => `<option value="${esc(v.id)}">${esc(v.id)} — ${esc(v.group)} @ ${esc(v.location)}</option>`).join("")
      : '<option value="">No available responders</option>';

    $("a-road").innerHTML = mapData.graph.edges.map((e) => `<option value="${esc(e.from)}||${esc(e.to)}">${esc(e.from)} ↔ ${esc(e.to)} (${e.weight} km)${e.blocked ? " [BLOCKED]" : ""}</option>`).join("");
  }

  function renderDisasters() {
    const box = $("disaster-list");
    if (!disasters.length) { box.innerHTML = '<div class="card muted">No incidents reported yet.</div>'; return; }
    box.innerHTML = disasters.map((d) => {
      const canDel = user && (user.role === "admin" || (d.reported_by === user.username && d.status === "Pending"));
      const cls = d.status === "Resolved" ? "resolved" : (d.is_emergency ? "emg" : "");
      const stCls = d.status === "Resolved" ? "b-ok" : (d.status === "InProgress" ? "b-norm" : "b-warn");
      return `<div class="d-card ${cls}">
        <div class="row-between">
          <div>
            <strong>#${d.id} — ${esc(d.type)} @ ${esc(d.location)}</strong>
            <span class="badge ${d.is_emergency ? "b-emg" : "b-norm"}" style="margin-left:6px;">${d.is_emergency ? "CRITICAL" : "Standard"}</span>
            <span class="badge ${stCls}" style="margin-left:4px;">${esc(d.status)}</span>
            <span class="badge b-norm" style="margin-left:4px;">Severity ${d.severity}/10</span>
            <div class="small muted" style="margin-top:2px;">Reported by ${esc(d.reported_by)} · ${esc(d.timestamp)}</div>
          </div>
          ${canDel ? `<button type="button" class="btn btn-danger btn-sm" data-del-id="${d.id}">Delete</button>` : ""}
        </div>
        <p class="small" style="margin:8px 0 0;">${esc(d.description || "No description provided.")}</p>
        <div class="d-meta">
          <span>Supplies: <strong>${esc(d.supplies_needed || "None")}</strong></span>
          <span>Responders: <strong>${d.assigned_count} / ${d.volunteers_needed}</strong>${d.assigned_volunteers.length ? " (" + esc(d.assigned_volunteers.join(", ")) + ")" : ""}</span>
        </div>
        ${(d.updates || []).length ? `<div class="mt-12">${d.updates.map((u) => `<div class="small" style="padding:4px 8px;border-left:2px solid var(--primary);margin-top:4px;background:var(--subtle);"><strong>[${esc(u.priority)}]</strong> ${esc(u.description)} <span class="muted">— ${esc(u.volunteer_id)}, ${esc(u.timestamp)}</span></div>`).join("")}</div>` : ""}
      </div>`;
    }).join("");

    box.querySelectorAll("[data-del-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = Number(btn.getAttribute("data-del-id"));
        const { ok, data } = await api("/api/delete-disaster", { method: "POST", body: JSON.stringify({ disaster_id: id }) });
        if (!ok) alert(data.error || "Delete failed");
        refreshAll();
      });
    });
  }

  function renderRoster() {
    if (!mapData) return;
    $("vol-roster").innerHTML = mapData.volunteers.map((v) => `
      <div class="vol-card ${v.is_available ? "" : "busy"}">
        <strong>${esc(v.id)}</strong> · ${esc(v.group)}
        <div class="small muted">${esc(v.location)}</div>
        <div class="small" style="margin-top:4px;">${v.is_available ? '<span class="badge b-ok">Available</span>' : `<span class="badge b-warn">Assigned #${v.assigned_to}</span>`}</div>
      </div>`).join("");
  }

  // ---- Maps ----
  function makeLightMap(elId) {
    const center = (mapData && mapData.center) ? [mapData.center.lat, mapData.center.lon] : [30.3254, 78.0439];
    const m = L.map(elId).setView(center, 12);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: "© OpenStreetMap contributors", maxZoom: 18 }).addTo(m);
    return m;
  }

  function ensureMainMap() { if (!mainMap) mainMap = makeLightMap("main-map"); }
  function ensureAlgoMap() { if (!algoMap) algoMap = makeLightMap("algo-map"); }

  async function renderMainMap() {
    if (!mainMap || !mapData) return;
    mainLayers.forEach((l) => mainMap.removeLayer(l));
    mainLayers = [];
    const coord = Object.fromEntries(mapData.graph.nodes.map((n) => [n.id, [n.lat, n.lon]]));
    const critSet = new Set((mapData.graph.critical_roads || []).map((b) => [b.from, b.to].sort().join("||")));
    const showBridges = $("chk-bridges").checked;

    mapData.graph.edges.forEach((e) => {
      const k = [e.from, e.to].sort().join("||");
      const isCrit = showBridges && critSet.has(k) && !e.blocked;
      const line = L.polyline([coord[e.from], coord[e.to]], {
        color: e.blocked ? "#dc2626" : (isCrit ? "#d97706" : "#94a3b8"),
        weight: e.blocked ? 3 : (isCrit ? 5 : 2.5),
        dashArray: e.blocked ? "6,6" : null,
        opacity: 0.85,
      }).addTo(mainMap);
      line.bindTooltip(`${e.from} ↔ ${e.to}: ${e.weight} km${e.blocked ? " [BLOCKED]" : (isCrit ? " [CRITICAL BRIDGE]" : "")}`);
      if (user && user.role === "admin") {
        line.on("click", async () => {
          const ep = e.blocked ? "/api/unblock-road" : "/api/block-road";
          await api(ep, { method: "POST", body: JSON.stringify({ from: e.from, to: e.to }) });
          refreshAll();
        });
      }
      mainLayers.push(line);
    });

    if ($("chk-mst").checked) {
      const { ok, data } = await api("/api/mst");
      if (ok && data.edges) {
        data.edges.forEach((e) => {
          mainLayers.push(L.polyline([coord[e.from], coord[e.to]], { color: "#059669", weight: 5, opacity: 0.8 }).addTo(mainMap));
        });
      }
    }

    mapData.graph.nodes.forEach((n) => {
      mainLayers.push(L.circleMarker([n.lat, n.lon], { radius: 5, color: "#334155", fillColor: "#ffffff", fillOpacity: 1, weight: 2 })
        .bindTooltip(n.id, { permanent: true, direction: "top", offset: [0, -6], className: "node-label" }).addTo(mainMap));
    });

    mapData.disasters.forEach((d) => {
      mainLayers.push(L.circleMarker([d.lat, d.lon], { radius: 10, color: "#991b1b", fillColor: "#dc2626", fillOpacity: 0.9, weight: 2 })
        .bindPopup(`<strong>#${d.id} ${esc(d.type)}</strong><br>${esc(d.location)} · Sev ${d.severity}/10`).addTo(mainMap));
    });

    mapData.volunteers.forEach((v, idx) => {
      const j = (idx % 5 - 2) * 0.0012;
      mainLayers.push(L.circleMarker([v.lat + j, v.lon - j], { radius: 5.5, color: "#fff", fillColor: v.is_available ? "#2563eb" : "#d97706", fillOpacity: 0.9, weight: 1.5 })
        .bindPopup(`<strong>${esc(v.id)}</strong> (${esc(v.group)})<br>${v.is_available ? "Available" : "Assigned #" + v.assigned_to}`).addTo(mainMap));
    });
  }

  function plotAlgoLines(edges, color, dash) {
    ensureAlgoMap();
    algoLayers.forEach((l) => algoMap.removeLayer(l));
    algoLayers = [];
    if (!mapData) return;
    const coord = Object.fromEntries(mapData.graph.nodes.map((n) => [n.id, [n.lat, n.lon]]));
    mapData.graph.edges.forEach((e) => {
      algoLayers.push(L.polyline([coord[e.from], coord[e.to]], { color: e.blocked ? "#dc2626" : "#cbd5e1", weight: 2, dashArray: e.blocked ? "5,5" : null }).addTo(algoMap));
    });
    const drawn = [];
    edges.forEach(([u, v]) => {
      const ln = L.polyline([coord[u], coord[v]], { color, weight: 5, dashArray: dash || null }).addTo(algoMap);
      algoLayers.push(ln); drawn.push(coord[u], coord[v]);
    });
    mapData.graph.nodes.forEach((n) => {
      algoLayers.push(L.circleMarker([n.lat, n.lon], { radius: 4, color: "#334155", fillColor: "#fff", fillOpacity: 1, weight: 1.5 })
        .bindTooltip(n.id, { direction: "top" }).addTo(algoMap));
    });
    if (drawn.length) algoMap.fitBounds(drawn, { padding: [30, 30] });
  }

  // ---- DAA Buttons ----
  $("btn-compare-route").addEventListener("click", async () => {
    const { ok, data } = await api("/api/compare-routing", { method: "POST", body: JSON.stringify({ from: $("cmp-from").value, to: $("cmp-to").value }) });
    if (!ok || data.error) { $("cmp-out").innerHTML = `<div class="callout callout-warn">${esc(data.error || "Failed")}</div>`; return; }
    const dj = data.dijkstra, as = data.astar;
    $("cmp-out").innerHTML = `<div class="callout callout-ok mb-12">Optimal cost matched: <strong>${dj.distance_km} km</strong> (ETA ~${dj.eta_minutes} min) · A* explored <strong>${data.astar_nodes_saved} fewer node(s)</strong> (${data.astar_reduction_pct}% reduction)</div>
      <table><thead><tr><th>Algo</th><th>Nodes Explored</th><th>Distance</th><th>Path</th></tr></thead><tbody>
      <tr><td><strong>Dijkstra</strong></td><td>${dj.nodes_explored}</td><td>${dj.distance_km} km</td><td>${esc(dj.path.join(" → "))}</td></tr>
      <tr><td><strong>A*</strong></td><td>${as.nodes_explored}</td><td>${as.distance_km} km</td><td>${esc(as.path.join(" → "))}</td></tr></tbody></table>`;
    const pairs = []; for (let i = 0; i < as.path.length - 1; i++) pairs.push([as.path[i], as.path[i + 1]]);
    plotAlgoLines(pairs, "#2563eb");
  });

  $("btn-run-ks").addEventListener("click", async () => {
    const did = Number($("ks-dis").value);
    if (!did) return;
    const budget = $("ks-budget").value ? Number($("ks-budget").value) : null;
    const { ok, data } = await api("/api/optimize", { method: "POST", body: JSON.stringify({ disaster_id: did, budget }) });
    if (!ok || data.error) { $("ks-out").innerHTML = `<div class="callout callout-warn">${esc(data.error || "Failed")}</div>`; return; }
    const k = data.knapsack;
    $("ks-out").innerHTML = `<div class="callout mb-12">Budget <strong>${k.budget}</strong> · 0/1 DP Value: <strong>${k.total_value}</strong> (cost ${k.total_cost}) vs Greedy Value: <strong>${k.greedy.total_value}</strong> · Advantage: <strong>+${k.dp_advantage}</strong> · DP cells: ${k.dp_cells}</div>
      <div class="small"><strong>DP Selected:</strong> ${k.selected.map((v) => `${esc(v.id)} (${esc(v.group)}, val ${v.value}, cost ${v.cost}${v.skill_match ? " ★" : ""})`).join(", ") || "None"}</div>
      ${data.supplies ? `<div class="small muted mt-12"><strong>Supplies Knapsack:</strong> ${esc(data.supplies.selected_supplies.join(", "))} (${data.supplies.total_weight}/${data.supplies.capacity} wt)</div>` : ""}`;
  });

  $("btn-run-mst").addEventListener("click", async () => {
    const { data } = await api("/api/mst");
    $("mst-out").innerHTML = `<div class="callout callout-ok mb-12">MST: <strong>${data.mst_total_km} km</strong> vs Full Network <strong>${data.full_network_km} km</strong> (saves <strong>${data.distance_saved_km} km</strong>) · Spans all sectors: <strong>${data.spans_entire_city ? "Yes" : "No (" + data.components + " components)"}</strong></div>
      <div class="small">${data.edges.map((e) => `${esc(e.from)} ↔ ${esc(e.to)} (${e.weight} km)`).join("<br>")}</div>`;
    plotAlgoLines(data.edges.map((e) => [e.from, e.to]), "#059669");
  });

  $("btn-run-uf").addEventListener("click", async () => {
    const { data } = await api("/api/connectivity");
    $("uf-out").innerHTML = `<div class="callout ${data.fully_connected ? "callout-ok" : "callout-warn"} mb-12">${data.fully_connected ? "Network fully connected (1 component)" : `DISCONNECTED: ${data.total_components} components!`} · Active: ${data.edges_active} · Blocked: ${data.edges_blocked}</div>
      <div class="small"><strong>Tarjan Critical Bridges (${data.critical_roads.length}):</strong> ${data.critical_roads.length ? data.critical_roads.map((b) => `${esc(b.from)} ↔ ${esc(b.to)}`).join(", ") : "None (redundant paths exist)"}</div>
      <div class="small muted mt-12">${data.components.map((c, i) => `Component ${i + 1} (${c.size}): ${esc(c.members.join(", "))}`).join("<br>")}</div>`;
    if (data.critical_roads.length) plotAlgoLines(data.critical_roads.map((b) => [b.from, b.to]), "#d97706", "6,5");
  });

  // ---- Forms & Ops ----
  $("report-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const { ok, data } = await api("/api/report", {
      method: "POST",
      body: JSON.stringify({
        type: $("r-type").value, location: $("r-loc").value,
        severity: Number($("r-sev").value), volunteers_needed: Number($("r-vol").value),
        supplies_needed: $("r-sup").value, description: $("r-desc").value, is_emergency: $("r-emg").checked,
      }),
    });
    msg("report-msg", data.message || data.error, ok && data.success);
    if (ok && data.success) { $("report-form").reset(); refreshAll(); }
  });

  $("btn-smart-assign").addEventListener("click", async () => {
    const did = Number($("a-dis").value); if (!did) return;
    const { ok, data } = await api("/api/auto-assign", { method: "POST", body: JSON.stringify({ disaster_id: did, deployment_message: $("a-msg").value }) });
    msg("a-assign-msg", data.message || data.error, ok && data.success);
    refreshAll();
  });

  $("btn-manual-assign").addEventListener("click", async () => {
    const did = Number($("a-dis").value), vid = $("a-vol").value;
    if (!did || !vid) return;
    const { ok, data } = await api("/api/assign", { method: "POST", body: JSON.stringify({ disaster_id: did, volunteer_id: vid, deployment_message: $("a-msg").value }) });
    msg("a-assign-msg", data.message || data.error, ok && data.success);
    refreshAll();
  });

  $("btn-resolve").addEventListener("click", async () => {
    const did = Number($("a-res-dis").value); if (!did) return;
    const { ok, data } = await api("/api/resolve", { method: "POST", body: JSON.stringify({ disaster_id: did }) });
    msg("a-ops-msg", data.message || data.error, ok && data.success);
    refreshAll();
  });

  $("btn-block-road").addEventListener("click", async () => {
    const [a, b] = $("a-road").value.split("||");
    const { ok, data } = await api("/api/block-road", { method: "POST", body: JSON.stringify({ from: a, to: b }) });
    msg("a-ops-msg", data.message || data.error, ok && data.success);
    refreshAll();
  });

  $("btn-unblock-road").addEventListener("click", async () => {
    const [a, b] = $("a-road").value.split("||");
    const { ok, data } = await api("/api/unblock-road", { method: "POST", body: JSON.stringify({ from: a, to: b }) });
    msg("a-ops-msg", data.message || data.error, ok && data.success);
    refreshAll();
  });

  async function loadVolunteerHub() {
    const { ok, data } = await api("/api/volunteer-mission");
    const box = $("vol-mission-box");
    if (!ok || !data.disaster_details) {
      box.innerHTML = `<div class="card muted">Standby — no active assignment for <strong>${esc(user.username)}</strong>.</div>`;
      return;
    }
    const d = data.disaster_details;
    box.innerHTML = `<div class="card">
      <h3>Active Mission: #${d.id} ${esc(d.type)} @ ${esc(d.location)}</h3>
      <p class="small"><strong>Instructions:</strong> ${esc(data.admin_message || "Proceed immediately.")}</p>
      <p class="small muted">Team: ${esc([user.username, ...(data.team_members || [])].join(", "))}</p>
      <div class="fg"><label>Send Field Update</label><select id="v-prio"><option>Normal</option><option>Crisis</option><option>Casualty</option></select></div>
      <div class="fg"><textarea id="v-upd-txt" rows="2" placeholder="Status update..."></textarea></div>
      <button type="button" class="btn btn-primary btn-sm" id="v-send-upd">Send Update</button>
      <p class="msg" id="v-upd-msg"></p>
    </div>`;
    $("v-send-upd").addEventListener("click", async () => {
      const r = await api("/api/volunteer-update", { method: "POST", body: JSON.stringify({ disaster_id: d.id, priority: $("v-prio").value, description: $("v-upd-txt").value }) });
      msg("v-upd-msg", r.ok ? "Update sent." : (r.data.error || "Failed"), r.ok);
      if (r.ok) { $("v-upd-txt").value = ""; refreshAll(); }
    });
  }

  $("refresh-disasters-btn").addEventListener("click", refreshAll);
  $("refresh-map-btn").addEventListener("click", refreshAll);
  $("chk-mst").addEventListener("change", renderMainMap);
  $("chk-bridges").addEventListener("change", renderMainMap);

  // Check existing session
  const me = await api("/api/me");
  if (me.ok && me.data.authenticated) showApp({ username: me.data.username, role: me.data.role });
})();
