/* ResQFlow 3.0 — Strict Role-Scoped Frontend (Citizen, Responder, Admin/EOC) — Zero XSS, Zero Photo Uploads */
(async function () {
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  let user = null;
  let loginRole = "user";
  let isRegister = false;
  let portalMeta = null;
  let mapData = null;
  let adminDisasters = [];
  let mainMap = null, mainLayers = [];
  let algoMap = null, algoLayers = [];
  let volMap = null, volLayers = [];

  const ROLE_CONFIG = {
    user: {
      label: "Citizen",
      btn: "Sign In as Citizen",
      hint: "Demo citizen accounts: <code>user1</code>–<code>user5</code> / <code>1234</code>. Or register your own account below.",
      allowRegister: true,
      defaultPanel: "c-report",
      tabs: [
        { id: "c-report", label: "Report Emergency" },
        { id: "c-reports", label: "My Reports" },
        { id: "c-shelters", label: "Safe Shelters" },
        { id: "c-alerts", label: "Safety Advisories" },
      ],
    },
    volunteer: {
      label: "Responder",
      btn: "Sign In as Responder",
      hint: "Demo responder accounts: <code>v101</code>–<code>v120</code> / <code>1234</code>. Shows only your assigned mission &amp; route.",
      allowRegister: false,
      defaultPanel: "v-mission",
      tabs: [
        { id: "v-mission", label: "Active Mission" },
        { id: "v-shelters", label: "Referral Shelters" },
        { id: "v-alerts", label: "Advisories & Closures" },
      ],
    },
    admin: {
      label: "Admin / EOC",
      btn: "Sign In as Commander",
      hint: "Demo EOC Commander account: <code>admin</code> / <code>admin123</code> (8 characters). Full dispatch &amp; governance access.",
      allowRegister: false,
      defaultPanel: "a-overview",
      tabs: [
        { id: "a-overview", label: "Command Overview" },
        { id: "a-dispatch", label: "Triage & Dispatch" },
        { id: "a-map", label: "Live GIS Map" },
        { id: "a-ops", label: "Alerts & Shelters" },
        { id: "a-algo", label: "Network & DAA Lab" },
        { id: "a-system", label: "Audit & System Design" },
      ],
    },
  };

  async function api(url, opts) {
    const res = await fetch(url, Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {}));
    const data = await res.json().catch(() => ({}));
    if (!res.ok && !("success" in data) && !("error" in data) && !("message" in data)) {
      throw new Error(`HTTP ${res.status}`);
    }
    return { ok: res.ok, status: res.status, data };
  }

  function msg(id, text, ok) {
    const el = $(id);
    if (!el) return;
    el.textContent = text || "";
    el.className = "msg " + (ok ? "ok" : "err");
  }

  // ---- Auth Portal ----
  function updateAuthUI() {
    const cfg = ROLE_CONFIG[loginRole];
    document.querySelectorAll(".role-tab").forEach((b) => b.classList.toggle("active", b.getAttribute("data-login-role") === loginRole));
    $("role-hint").innerHTML = isRegister
      ? "Create a citizen account (password minimum 6 characters) to submit reports and track rescue status."
      : cfg.hint;
    $("auth-title").textContent = isRegister ? "Citizen Registration" : `Sign in as ${cfg.label}`;
    $("auth-submit").textContent = isRegister ? "Create Citizen Account" : cfg.btn;
    $("auth-switch-wrap").classList.toggle("hidden", !cfg.allowRegister);
    $("reg-name-group").classList.toggle("hidden", !isRegister);
    $("reg-phone-group").classList.toggle("hidden", !isRegister);
    $("auth-toggle-btn").textContent = isRegister ? "Already registered? Sign in" : "New citizen? Register an account";
  }

  document.querySelectorAll(".role-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      loginRole = btn.getAttribute("data-login-role");
      isRegister = false;
      msg("auth-msg", "", true);
      updateAuthUI();
    });
  });

  $("pw-toggle-btn").addEventListener("click", () => {
    const inp = $("auth-pass");
    const show = inp.type === "password";
    inp.type = show ? "text" : "password";
    $("pw-toggle-btn").textContent = show ? "Hide" : "Show";
  });

  $("auth-toggle-btn").addEventListener("click", () => {
    if (loginRole !== "user") return;
    isRegister = !isRegister;
    msg("auth-msg", "", true);
    updateAuthUI();
  });

  $("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = { username: $("auth-user").value.trim(), password: $("auth-pass").value };
    if (isRegister) {
      payload.full_name = $("auth-fullname").value.trim();
      payload.phone = $("auth-phone").value.trim();
    } else {
      payload.expected_role = loginRole;
    }
    const { ok, data } = await api(isRegister ? "/api/register" : "/api/login", { method: "POST", body: JSON.stringify(payload) });
    if (ok && data.success) {
      showApp({ username: data.username, role: data.role, full_name: data.full_name });
    } else {
      msg("auth-msg", data.message || data.error || "Sign in failed.", false);
    }
  });

  $("logout-btn").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" });
    location.reload();
  });

  // ---- Workspace Bootstrap & Strict Role Navigation ----
  function showApp(u) {
    user = u;
    const cfg = ROLE_CONFIG[u.role] || ROLE_CONFIG.user;
    $("auth-view").classList.add("hidden");
    $("app-view").classList.remove("hidden");
    $("hdr-user").classList.remove("hidden");
    $("hdr-role").textContent = cfg.label;
    $("hdr-name").textContent = u.full_name && u.full_name !== u.username ? `${u.full_name} (${u.username})` : u.username;

    const nav = $("main-nav");
    nav.innerHTML = cfg.tabs.map((t, i) => `<button type="button" class="tab-btn${i === 0 ? " active" : ""}" data-panel="${t.id}">${esc(t.label)}</button>`).join("");
    nav.querySelectorAll(".tab-btn").forEach((btn) => btn.addEventListener("click", () => switchPanel(btn.getAttribute("data-panel"))));

    switchPanel(cfg.defaultPanel);
    if (u.role === "user") loadCitizenAll();
    else if (u.role === "volunteer") loadVolunteerAll();
    else loadAdminAll();
  }

  function switchPanel(panelId) {
    document.querySelectorAll("#main-nav .tab-btn").forEach((b) => b.classList.toggle("active", b.getAttribute("data-panel") === panelId));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "panel-" + panelId));
    if (panelId === "a-map") { ensureMainMap(); renderMainMap(); setTimeout(() => mainMap.invalidateSize(), 120); }
    if (panelId === "a-algo") { ensureAlgoMap(); setTimeout(() => algoMap.invalidateSize(), 120); }
    if (panelId === "a-system") { loadSystemDesign(); loadAuditLogs(); }
    if (panelId === "v-mission") { loadVolunteerMission(); }
    if (panelId === "c-reports") { loadCitizenReports(); }
  }

  function renderAlertBanner(alerts) {
    const el = $("alert-banner");
    const urgent = (alerts || []).filter((a) => a.severity === "Critical" || a.severity === "Warning").slice(0, 1);
    if (!urgent.length || (user && user.role === "admin")) { el.classList.add("hidden"); el.innerHTML = ""; return; }
    const a = urgent[0];
    el.className = "callout mb-12 " + (a.severity === "Critical" ? "callout-danger" : "callout-warn");
    el.innerHTML = `<strong>${esc(a.severity.toUpperCase())} ADVISORY (${esc(a.target_location)}):</strong> ${esc(a.title)} — ${esc(a.message)}`;
  }

  function renderTimelinePills(currentStatus, timeline) {
    const stages = ["Pending", "Verified", "InProgress", "OnScene", "Resolved"];
    const idx = stages.indexOf(currentStatus);
    const labelMap = { Pending: "Reported", Verified: "Verified", InProgress: "Dispatched", OnScene: "On Scene", Resolved: "Resolved" };
    return `<div class="timeline-row">${stages.map((s, i) => `<span class="tl-step${i <= idx ? " done" : ""}">${labelMap[s]}</span>`).join("")}</div>`;
  }

  function renderSheltersGrid(containerId, list) {
    const box = $(containerId);
    if (!list || !list.length) { box.innerHTML = '<div class="card muted">No shelter records available.</div>'; return; }
    box.innerHTML = list.map((s) => {
      const cls = s.status === "Closed" ? "closed" : (s.status === "Full" ? "full" : "");
      const stCls = s.status === "Open" ? "b-ok" : (s.status === "Full" ? "b-warn" : "b-emg");
      const distTxt = s.distance_km != null ? `${s.distance_km} km · ~${s.eta_minutes} min` : (s.route_path && s.route_path.length ? "At sector" : "—");
      return `<div class="shelter-card ${cls}">
        <div class="row-between">
          <strong>${esc(s.name)}</strong>
          <span class="badge ${stCls}">${esc(s.status)}</span>
        </div>
        <div class="small muted mt-12">${esc(s.kind)} · Sector: <strong>${esc(s.location)}</strong></div>
        <div class="d-meta">
          <span>Available: <strong>${s.available_beds} / ${s.capacity}</strong> beds</span>
          <span>Route: <strong>${esc(distTxt)}</strong></span>
        </div>
        ${s.route_path && s.route_path.length > 1 ? `<div class="small muted" style="margin-top:6px;">Path: ${esc(s.route_path.join(" → "))}</div>` : ""}
        <div class="small muted" style="margin-top:4px;">Helpline: <strong>${esc(s.contact_phone || "1077")}</strong></div>
      </div>`;
    }).join("");
  }

  function renderAlertsList(containerId, alerts) {
    const el = $(containerId);
    if (!alerts || !alerts.length) { el.innerHTML = '<p class="muted small">No active public advisories.</p>'; return; }
    el.innerHTML = alerts.map((a) => {
      const cls = a.severity === "Critical" ? "b-emg" : (a.severity === "Warning" ? "b-warn" : "b-norm");
      return `<div class="d-card ${a.severity === "Critical" ? "emg" : ""}">
        <div class="row-between"><strong>${esc(a.title)}</strong><span class="badge ${cls}">${esc(a.severity)}</span></div>
        <p class="small" style="margin:6px 0 4px;">${esc(a.message)}</p>
        <div class="small muted">Area: ${esc(a.target_location)} · Issued ${esc(a.created_at)}</div>
      </div>`;
    }).join("");
  }

  function renderRoadClosures(containerId, roads) {
    const el = $(containerId);
    if (!roads || !roads.length) { el.innerHTML = '<div class="callout callout-ok small">All major Dehradun road corridors are currently open.</div>'; return; }
    el.innerHTML = roads.map((r) => `<div class="d-card emg">
      <strong>${esc(r.from)} ↔ ${esc(r.to)}</strong> <span class="badge b-emg" style="margin-left:6px;">CLOSED</span>
      <div class="small muted" style="margin-top:4px;">Reason: ${esc(r.reason || "Safety closure")} · Since ${esc(r.blocked_at || "")}</div>
    </div>`).join("");
  }

  // ---- CITIZEN PORTAL ----
  async function loadCitizenAll() {
    const mRes = await api("/api/portal-meta");
    if (mRes.ok) {
      portalMeta = mRes.data;
      const locOpts = portalMeta.locations.map((l) => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
      $("cr-type").innerHTML = portalMeta.disaster_types.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("");
      $("cr-loc").innerHTML = locOpts;
      $("c-shelter-origin").innerHTML = locOpts;
      renderAlertBanner(portalMeta.alerts);
      renderAlertsList("c-alert-list", portalMeta.alerts);
      renderRoadClosures("c-road-list", portalMeta.blocked_roads);
    }
    await Promise.all([loadCitizenReports(), loadCitizenShelters()]);
  }

  async function loadCitizenReports() {
    const { ok, data } = await api("/api/disasters");
    const box = $("c-report-list");
    if (!ok || !data.length) { box.innerHTML = '<div class="card muted">You have not submitted any emergency reports yet.</div>'; return; }
    box.innerHTML = data.map((d) => {
      const cls = d.status === "Resolved" ? "resolved" : (d.is_emergency ? "emg" : "");
      const stCls = d.status === "Resolved" ? "b-ok" : (d.status === "Pending" ? "b-warn" : "b-norm");
      return `<div class="d-card ${cls}">
        <div class="row-between">
          <div>
            <strong>${esc(d.tracking_code)} — ${esc(d.type)} @ ${esc(d.location)}</strong>
            <span class="badge ${stCls}" style="margin-left:6px;">${esc(d.status)}</span>
            ${d.is_emergency ? '<span class="badge b-emg" style="margin-left:4px;">PRIORITY</span>' : ""}
            <div class="small muted" style="margin-top:2px;">Submitted ${esc(d.timestamp)} · Target SLA: ${d.sla_minutes} min</div>
          </div>
          ${d.status === "Pending" ? `<button type="button" class="btn btn-danger btn-xs" data-c-del="${d.id}">Cancel Report</button>` : ""}
        </div>
        ${renderTimelinePills(d.status, d.timeline)}
        <p class="small" style="margin:8px 0 0;">${esc(d.description)}</p>
        ${d.closure_notes ? `<div class="callout callout-ok small mt-12"><strong>Closure Note:</strong> ${esc(d.closure_notes)}</div>` : ""}
        ${(d.updates || []).length ? `<div class="mt-12">${d.updates.map((u) => `<div class="small" style="padding:4px 8px;border-left:2px solid var(--primary);margin-top:4px;background:var(--subtle);"><strong>[${esc(u.priority)}]</strong> ${esc(u.description)} <span class="muted">· ${esc(u.timestamp)}</span></div>`).join("")}</div>` : ""}
      </div>`;
    }).join("");
    box.querySelectorAll("[data-c-del]").forEach((btn) => btn.addEventListener("click", async () => {
      const { ok: dok, data: dd } = await api("/api/delete-disaster", { method: "POST", body: JSON.stringify({ disaster_id: Number(btn.getAttribute("data-c-del")) }) });
      if (!dok) alert(dd.error || "Could not cancel report.");
      loadCitizenReports();
    }));
  }

  async function loadCitizenShelters() {
    const origin = $("c-shelter-origin").value || "";
    const { ok, data } = await api("/api/shelters" + (origin ? `?origin=${encodeURIComponent(origin)}` : ""));
    if (ok) renderSheltersGrid("c-shelter-list", data);
  }

  $("c-report-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const { ok, data } = await api("/api/report", {
      method: "POST",
      body: JSON.stringify({
        type: $("cr-type").value,
        location: $("cr-loc").value,
        severity: Number($("cr-sev").value),
        people_affected: Number($("cr-people").value),
        supplies_needed: $("cr-sup").value,
        description: $("cr-desc").value,
        is_emergency: $("cr-emg").checked,
      }),
    });
    msg("cr-msg", data.message || data.error, ok && data.success);
    if (ok && data.success) { $("c-report-form").reset(); loadCitizenReports(); }
  });
  $("c-refresh-reports").addEventListener("click", loadCitizenReports);
  $("c-find-shelters").addEventListener("click", loadCitizenShelters);

  // ---- RESPONDER CONSOLE ----
  async function loadVolunteerAll() {
    const mRes = await api("/api/portal-meta");
    if (mRes.ok) {
      portalMeta = mRes.data;
      $("v-shelter-origin").innerHTML = portalMeta.locations.map((l) => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
      renderAlertBanner(portalMeta.alerts);
      renderAlertsList("v-alert-list", portalMeta.alerts);
      renderRoadClosures("v-road-list", portalMeta.blocked_roads);
    }
    await Promise.all([loadVolunteerMission(), loadVolunteerShelters()]);
  }

  async function loadVolunteerShelters() {
    const origin = $("v-shelter-origin").value || "";
    const { ok, data } = await api("/api/shelters" + (origin ? `?origin=${encodeURIComponent(origin)}` : ""));
    if (ok) renderSheltersGrid("v-shelter-list", data);
  }
  $("v-find-shelters").addEventListener("click", loadVolunteerShelters);

  async function loadVolunteerMission() {
    const { ok, data } = await api("/api/volunteer-mission");
    const box = $("v-mission-content");
    if (!ok) { box.innerHTML = `<div class="card muted">${esc(data.error || "Could not load mission.")}</div>`; return; }

    const locOpts = (data.available_locations || []).map((l) => `<option value="${esc(l)}"${l === data.location ? " selected" : ""}>${esc(l)}</option>`).join("");
    if (!data.disaster_details) {
      box.innerHTML = `<div class="card">
        <p class="eyebrow">Responder Console</p>
        <h2>${esc(data.id)} · ${esc(data.group)} — Standby</h2>
        <p class="muted">No active incident assigned. Update your current sector below so EOC dispatches accurately.</p>
        <div class="row-gap mt-12">
          <select id="v-checkin-loc" style="width:200px;">${locOpts}</select>
          <button type="button" class="btn btn-primary btn-sm" id="v-checkin-btn">Update Current Sector</button>
        </div>
        <p class="msg" id="v-checkin-msg"></p>
      </div>`;
      $("v-checkin-btn").addEventListener("click", async () => {
        const r = await api("/api/volunteer-location", { method: "POST", body: JSON.stringify({ location: $("v-checkin-loc").value }) });
        msg("v-checkin-msg", r.data.message || r.data.error, r.ok);
        if (r.ok) loadVolunteerMission();
      });
      return;
    }

    const d = data.disaster_details;
    const rt = data.recommended_route || {};
    const shs = data.nearest_shelters || [];
    box.innerHTML = `<div class="two-col-asym">
      <div class="card">
        <div class="row-between">
          <div>
            <p class="eyebrow">Active Mission Assignment</p>
            <h2>${esc(d.tracking_code)} — ${esc(d.type)} @ ${esc(d.location)}</h2>
          </div>
          <span class="badge ${d.is_emergency ? "b-emg" : "b-norm"}">${d.is_emergency ? "CRITICAL" : "Severity " + d.severity}</span>
        </div>
        <p class="small mt-12"><strong>EOC Instructions:</strong> ${esc(data.admin_message || "Proceed safely to incident site.")}</p>
        <p class="small muted">Team: <strong>${esc([data.id, ...(data.team_members || [])].join(", "))}</strong> · People affected: <strong>${d.people_affected}</strong> · Stage: <span class="badge b-teal">${esc(data.mission_stage)}</span></p>
        <div class="row-gap mt-12 mb-12">
          <button type="button" class="btn btn-soft btn-sm" data-v-stage="EnRoute">En Route</button>
          <button type="button" class="btn btn-primary btn-sm" data-v-stage="OnScene">On Scene</button>
          <button type="button" class="btn btn-success btn-sm" data-v-stage="Stabilized">Stabilized</button>
        </div>
        <div class="callout ${rt.error ? "callout-warn" : "callout-ok"} small mb-12">
          ${rt.error ? esc(rt.error) : `<strong>Safe Route (${esc(data.location)} → ${esc(d.location)}):</strong> ${esc((rt.path || []).join(" → "))} · <strong>${rt.distance_km} km</strong> (~${rt.eta_minutes} min)`}
        </div>
        <div id="vol-map" class="map-box-sm mb-12"></div>
        <div class="row-gap">
          <select id="v-checkin-loc" style="width:190px;">${locOpts}</select>
          <button type="button" class="btn btn-secondary btn-sm" id="v-checkin-btn">Update My Sector</button>
        </div>
        <p class="msg" id="v-stage-msg"></p>
      </div>
      <div>
        <div class="card mb-12">
          <h3>Submit Field SitRep</h3>
          <div class="fg"><label>Priority</label><select id="v-prio"><option>Normal</option><option>Crisis</option><option>Casualty</option></select></div>
          <div class="fg"><label>Update Notes</label><textarea id="v-upd-txt" rows="3" placeholder="Scene status, casualties, resources needed..."></textarea></div>
          <button type="button" class="btn btn-primary btn-sm btn-block" id="v-send-upd">Send SitRep to EOC</button>
          <p class="msg" id="v-upd-msg"></p>
        </div>
        <div class="card">
          <h3>Nearest Open Hospitals &amp; Shelters</h3>
          ${shs.map((s) => `<div class="d-card" style="padding:10px;margin-bottom:8px;">
            <strong>${esc(s.name)}</strong> <span class="badge b-teal">${esc(s.kind)}</span>
            <div class="small muted">${esc(s.location)} · ${s.distance_km != null ? s.distance_km + " km" : "—"} · ${s.available_beds} beds open · Tel ${esc(s.contact_phone)}</div>
          </div>`).join("") || '<p class="small muted">No open shelters found.</p>'}
        </div>
      </div>
    </div>`;

    box.querySelectorAll("[data-v-stage]").forEach((btn) => btn.addEventListener("click", async () => {
      const r = await api("/api/volunteer-stage", { method: "POST", body: JSON.stringify({ stage: btn.getAttribute("data-v-stage") }) });
      msg("v-stage-msg", r.data.message || r.data.error, r.ok);
      if (r.ok) setTimeout(loadVolunteerMission, 300);
    }));
    $("v-checkin-btn").addEventListener("click", async () => {
      const r = await api("/api/volunteer-location", { method: "POST", body: JSON.stringify({ location: $("v-checkin-loc").value }) });
      msg("v-stage-msg", r.data.message || r.data.error, r.ok);
      if (r.ok) setTimeout(loadVolunteerMission, 300);
    });
    $("v-send-upd").addEventListener("click", async () => {
      const r = await api("/api/volunteer-update", { method: "POST", body: JSON.stringify({ disaster_id: d.id, priority: $("v-prio").value, description: $("v-upd-txt").value }) });
      msg("v-upd-msg", r.data.message || r.data.error, r.ok);
      if (r.ok) $("v-upd-txt").value = "";
    });

    if (rt.coordinates && rt.coordinates.length) {
      setTimeout(() => {
        if (volMap) { volMap.remove(); volMap = null; }
        const c0 = rt.coordinates[0];
        volMap = L.map("vol-map").setView([c0.lat, c0.lon], 12);
        L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: "© OpenStreetMap contributors", maxZoom: 18 }).addTo(volMap);
        const pts = rt.coordinates.map((p) => [p.lat, p.lon]);
        L.polyline(pts, { color: "#1d4ed8", weight: 5 }).addTo(volMap);
        rt.coordinates.forEach((p, idx) => {
          L.circleMarker([p.lat, p.lon], { radius: idx === pts.length - 1 ? 8 : 5, color: idx === pts.length - 1 ? "#dc2626" : "#1d4ed8", fillColor: "#fff", fillOpacity: 1, weight: 2 })
            .bindTooltip(p.name, { permanent: true, direction: "top", offset: [0, -6], className: "node-label" }).addTo(volMap);
        });
        volMap.fitBounds(pts, { padding: [35, 35] });
      }, 60);
    }
  }

  // ---- ADMIN / EOC COMMAND CENTER ----
  async function loadAdminAll() {
    const [mRes, dRes, oRes, alRes, shRes] = await Promise.all([
      api("/api/map-data"), api("/api/disasters"), api("/api/admin/overview"),
      api("/api/alerts?all=1"), api("/api/shelters"),
    ]);
    if (mRes.ok) mapData = mRes.data;
    if (dRes.ok) adminDisasters = dRes.data;
    if (oRes.ok) renderAdminOverview(oRes.data);
    populateAdminSelects();
    renderAdminDisasters();
    renderAdminRoster();
    if (alRes.ok) renderAdminAlerts(alRes.data);
    if (shRes.ok) renderAdminShelterMgr(shRes.data);
    if (mainMap) renderMainMap();
  }

  function renderBars(elId, obj, barCls) {
    const entries = Object.entries(obj || {});
    if (!entries.length) { $(elId).innerHTML = '<p class="small muted">No records yet.</p>'; return; }
    const maxV = Math.max(...entries.map((e) => Number(e[1])), 1);
    $(elId).innerHTML = entries.map(([k, v]) => `
      <div class="bar-row">
        <div class="bar-head"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>
        <div class="bar-track"><div class="bar-fill ${barCls || ""}" style="width:${Math.round((Number(v) / maxV) * 100)}%"></div></div>
      </div>`).join("");
  }

  function renderAdminOverview(ov) {
    const k = ov.kpis;
    $("a-kpi-strip").innerHTML = [
      ["Active Incidents", k.active_incidents, ""],
      ["Critical Emergencies", k.critical_emergencies, k.critical_emergencies ? "danger" : ""],
      ["SLA Breached", k.sla_breached, k.sla_breached ? "danger" : "ok"],
      ["Responders Ready", `${k.responders_available} / ${k.responders_total}`, ""],
      ["Shelter Beds Open", `${k.shelter_available_beds} / ${k.shelter_total_beds}`, ""],
      ["Active Advisories", k.active_alerts, ""],
      ["Blocked Roads", k.blocked_roads, k.blocked_roads ? "danger" : ""],
      ["Critical Bridges", k.critical_bridges, ""],
    ].map(([l, v, c]) => `<div class="kpi-box ${c}"><small>${esc(l)}</small><strong>${esc(v)}</strong></div>`).join("");

    renderBars("chart-by-type", ov.by_type, "");
    renderBars("chart-by-status", ov.by_status, "ok");
    $("chart-shelters").innerHTML = (ov.shelters_summary || []).map((s) => `
      <div class="bar-row">
        <div class="bar-head"><span>${esc(s.name)}</span><strong>${s.occupied}/${s.capacity}</strong></div>
        <div class="bar-track"><div class="bar-fill ${s.occupancy_pct >= 85 ? "danger" : (s.occupancy_pct >= 65 ? "warn" : "ok")}" style="width:${Math.min(100, s.occupancy_pct)}%"></div></div>
      </div>`).join("");

    $("a-recent-audit").innerHTML = `<table><thead><tr><th>Time</th><th>Actor</th><th>Role</th><th>Action</th><th>Target</th><th>Details</th></tr></thead><tbody>
      ${(ov.recent_audit || []).map((a) => `<tr><td>${esc(a.created_at)}</td><td><strong>${esc(a.actor)}</strong></td><td>${esc(a.actor_role)}</td><td><code>${esc(a.action)}</code></td><td>${esc(a.target)}</td><td>${esc(a.details)}</td></tr>`).join("")}
    </tbody></table>`;
  }

  function populateAdminSelects() {
    if (!mapData) return;
    const locOpts = mapData.locations.map((l) => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
    ["cmp-from", "cmp-to"].forEach((id) => {
      const el = $(id), prev = el.value;
      el.innerHTML = locOpts;
      if (prev && mapData.locations.includes(prev)) el.value = prev;
    });
    if ($("cmp-to").options.length > 5 && !$("cmp-to").dataset.init) { $("cmp-to").selectedIndex = 5; $("cmp-to").dataset.init = "1"; }
    $("al-target").innerHTML = '<option value="All Sectors">All Sectors</option>' + locOpts;

    const active = adminDisasters.filter((d) => d.status !== "Resolved");
    const disOpts = active.length ? active.map((d) => `<option value="${d.id}">${esc(d.tracking_code)} · ${esc(d.type)} @ ${esc(d.location)} (Sev ${d.severity})</option>`).join("") : '<option value="">No active incidents</option>';
    ["ks-dis", "a-dis", "a-res-dis"].forEach((id) => { const el = $(id), prev = el.value; el.innerHTML = disOpts; if (prev) el.value = prev; });

    const avail = mapData.volunteers.filter((v) => v.is_available);
    $("a-vol").innerHTML = avail.length ? avail.map((v) => `<option value="${esc(v.id)}">${esc(v.id)} — ${esc(v.group)} @ ${esc(v.location)}</option>`).join("") : '<option value="">No available responders</option>';

    $("a-road").innerHTML = mapData.graph.edges.map((e) => `<option value="${esc(e.from)}||${esc(e.to)}">${esc(e.from)} ↔ ${esc(e.to)} (${e.weight} km)${e.blocked ? " [CLOSED]" : ""}</option>`).join("");
  }

  function renderAdminDisasters() {
    const box = $("a-disaster-list");
    if (!adminDisasters.length) { box.innerHTML = '<div class="card muted">No incidents logged yet.</div>'; return; }
    box.innerHTML = adminDisasters.map((d) => {
      const cls = d.status === "Resolved" ? "resolved" : (d.is_emergency ? "emg" : "");
      const stCls = d.status === "Resolved" ? "b-ok" : (d.status === "Pending" ? "b-warn" : "b-norm");
      const slaBadge = d.status !== "Resolved"
        ? (d.sla_breached ? `<span class="badge b-emg" style="margin-left:4px;">SLA BREACHED (${Math.abs(d.sla_remaining_min)}m over)</span>` : `<span class="badge b-teal" style="margin-left:4px;">SLA ${d.sla_remaining_min}m left</span>`)
        : "";
      return `<div class="d-card ${cls}">
        <div class="row-between">
          <div>
            <strong>${esc(d.tracking_code)} — ${esc(d.type)} @ ${esc(d.location)}</strong>
            <span class="badge ${d.is_emergency ? "b-emg" : "b-norm"}" style="margin-left:6px;">${d.is_emergency ? "CRITICAL" : "Standard"}</span>
            <span class="badge ${stCls}" style="margin-left:4px;">${esc(d.status)}</span>
            <span class="badge b-norm" style="margin-left:4px;">Sev ${d.severity}/10</span>
            ${slaBadge}
            <div class="small muted" style="margin-top:2px;">Reporter: ${esc(d.reported_by)} · ${esc(d.timestamp)} · Affected: ${d.people_affected}</div>
          </div>
          <div class="row-gap">
            ${d.status === "Pending" ? `<button type="button" class="btn btn-soft btn-xs" data-a-verify="${d.id}">Verify</button>` : ""}
            <button type="button" class="btn btn-danger btn-xs" data-a-del="${d.id}">Delete</button>
          </div>
        </div>
        ${renderTimelinePills(d.status, d.timeline)}
        <p class="small" style="margin:8px 0 0;">${esc(d.description)}</p>
        <div class="d-meta">
          <span>Supplies: <strong>${esc(d.supplies_needed || "None")}</strong></span>
          <span>Responders: <strong>${d.assigned_count} / ${d.volunteers_needed}</strong>
            ${(d.assigned_volunteers || []).map((vid) => ` <button type="button" class="btn btn-secondary btn-xs" data-a-recall="${d.id}||${esc(vid)}">Recall ${esc(vid)}</button>`).join("")}
          </span>
        </div>
        ${d.closure_notes ? `<div class="small muted mt-12"><strong>Closure:</strong> ${esc(d.closure_notes)}</div>` : ""}
        ${(d.updates || []).length ? `<div class="mt-12">${d.updates.map((u) => `<div class="small" style="padding:4px 8px;border-left:2px solid var(--primary);margin-top:4px;background:var(--subtle);"><strong>[${esc(u.priority)}]</strong> ${esc(u.description)} <span class="muted">— ${esc(u.volunteer_id)}, ${esc(u.timestamp)}</span></div>`).join("")}</div>` : ""}
      </div>`;
    }).join("");

    box.querySelectorAll("[data-a-verify]").forEach((b) => b.addEventListener("click", async () => {
      await api("/api/verify", { method: "POST", body: JSON.stringify({ disaster_id: Number(b.getAttribute("data-a-verify")) }) });
      loadAdminAll();
    }));
    box.querySelectorAll("[data-a-del]").forEach((b) => b.addEventListener("click", async () => {
      await api("/api/delete-disaster", { method: "POST", body: JSON.stringify({ disaster_id: Number(b.getAttribute("data-a-del")) }) });
      loadAdminAll();
    }));
    box.querySelectorAll("[data-a-recall]").forEach((b) => b.addEventListener("click", async () => {
      const [did, vid] = b.getAttribute("data-a-recall").split("||");
      await api("/api/unassign", { method: "POST", body: JSON.stringify({ disaster_id: Number(did), volunteer_id: vid }) });
      loadAdminAll();
    }));
  }

  function renderAdminRoster() {
    if (!mapData) return;
    $("a-vol-roster").innerHTML = mapData.volunteers.map((v) => `
      <div class="vol-card ${v.is_available ? "" : "busy"}">
        <strong>${esc(v.id)}</strong> · ${esc(v.group)}
        <div class="small muted">${esc(v.location)}</div>
        <div class="small" style="margin-top:4px;">${v.is_available ? '<span class="badge b-ok">Standby</span>' : `<span class="badge b-warn">#${v.assigned_to} · ${esc(v.mission_stage)}</span>`}</div>
      </div>`).join("");
  }

  function renderAdminAlerts(alerts) {
    $("a-alert-list").innerHTML = alerts.map((a) => `
      <div class="d-card ${a.is_active ? (a.severity === "Critical" ? "emg" : "") : "resolved"}" style="padding:10px;">
        <div class="row-between">
          <div><strong>${esc(a.title)}</strong> <span class="badge ${a.is_active ? "b-ok" : "b-warn"}">${a.is_active ? "Active" : "Archived"}</span></div>
          <button type="button" class="btn btn-secondary btn-xs" data-toggle-alert="${a.id}">${a.is_active ? "Archive" : "Reactivate"}</button>
        </div>
        <div class="small muted">${esc(a.severity)} · ${esc(a.target_location)} · ${esc(a.created_at)}</div>
      </div>`).join("") || '<p class="small muted">No advisories yet.</p>';
    $("a-alert-list").querySelectorAll("[data-toggle-alert]").forEach((b) => b.addEventListener("click", async () => {
      await api(`/api/alerts/${b.getAttribute("data-toggle-alert")}/toggle`, { method: "POST" });
      loadAdminAll();
    }));
  }

  function renderAdminShelterMgr(shelters) {
    $("a-shelter-mgr").innerHTML = shelters.map((s) => `
      <div class="d-card" style="padding:10px;">
        <div class="row-between"><strong>${esc(s.name)}</strong><span class="small muted">${esc(s.location)} · Cap ${s.capacity}</span></div>
        <div class="row-gap mt-12">
          <input type="number" min="0" max="${s.capacity}" value="${s.occupied}" data-sh-occ="${s.id}" style="width:90px;">
          <select data-sh-st="${s.id}" style="width:110px;">
            <option${s.status === "Open" ? " selected" : ""}>Open</option>
            <option${s.status === "Full" ? " selected" : ""}>Full</option>
            <option${s.status === "Closed" ? " selected" : ""}>Closed</option>
          </select>
          <button type="button" class="btn btn-soft btn-xs" data-sh-save="${s.id}">Save</button>
        </div>
      </div>`).join("");
    $("a-shelter-mgr").querySelectorAll("[data-sh-save]").forEach((b) => b.addEventListener("click", async () => {
      const id = b.getAttribute("data-sh-save");
      const occ = Number(document.querySelector(`[data-sh-occ="${id}"]`).value);
      const st = document.querySelector(`[data-sh-st="${id}"]`).value;
      await api(`/api/shelters/${id}/update`, { method: "POST", body: JSON.stringify({ occupied: occ, status: st }) });
      loadAdminAll();
    }));
  }

  // ---- Admin Maps ----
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
    mainLayers.forEach((l) => mainMap.removeLayer(l)); mainLayers = [];
    const coord = Object.fromEntries(mapData.graph.nodes.map((n) => [n.id, [n.lat, n.lon]]));
    const critSet = new Set((mapData.graph.critical_roads || []).map((b) => [b.from, b.to].sort().join("||")));
    const showBridges = $("chk-bridges").checked;

    mapData.graph.edges.forEach((e) => {
      const isCrit = showBridges && critSet.has([e.from, e.to].sort().join("||")) && !e.blocked;
      const ln = L.polyline([coord[e.from], coord[e.to]], { color: e.blocked ? "#dc2626" : (isCrit ? "#d97706" : "#94a3b8"), weight: e.blocked ? 3.5 : (isCrit ? 5 : 2.5), dashArray: e.blocked ? "6,6" : null }).addTo(mainMap);
      ln.bindTooltip(`${e.from} ↔ ${e.to}: ${e.weight} km${e.blocked ? " [CLOSED]" : (isCrit ? " [CRITICAL BRIDGE]" : "")}`);
      ln.on("click", async () => {
        await api(e.blocked ? "/api/unblock-road" : "/api/block-road", { method: "POST", body: JSON.stringify({ from: e.from, to: e.to, reason: "Toggled on GIS command map" }) });
        loadAdminAll();
      });
      mainLayers.push(ln);
    });

    if ($("chk-mst").checked) {
      const { ok, data } = await api("/api/mst");
      if (ok && data.edges) data.edges.forEach((e) => mainLayers.push(L.polyline([coord[e.from], coord[e.to]], { color: "#059669", weight: 5, opacity: 0.85 }).addTo(mainMap)));
    }
    if ($("chk-shelters").checked && mapData.shelters) {
      mapData.shelters.forEach((s) => mainLayers.push(L.circleMarker([s.lat + 0.0022, s.lon + 0.0022], { radius: 6.5, color: "#fff", fillColor: "#0f766e", fillOpacity: 0.95, weight: 1.5 })
        .bindPopup(`<strong>${esc(s.name)}</strong> (${esc(s.kind)})<br>${s.available_beds}/${s.capacity} beds open · ${esc(s.status)}`).addTo(mainMap)));
    }
    mapData.graph.nodes.forEach((n) => mainLayers.push(L.circleMarker([n.lat, n.lon], { radius: 4.5, color: "#334155", fillColor: "#fff", fillOpacity: 1, weight: 2 })
      .bindTooltip(n.id, { permanent: true, direction: "top", offset: [0, -6], className: "node-label" }).addTo(mainMap)));
    mapData.disasters.forEach((d) => mainLayers.push(L.circleMarker([d.lat, d.lon], { radius: 9.5, color: "#991b1b", fillColor: "#dc2626", fillOpacity: 0.92, weight: 2 })
      .bindPopup(`<strong>${esc(d.tracking_code)} ${esc(d.type)}</strong><br>${esc(d.location)} · Sev ${d.severity}/10`).addTo(mainMap)));
    mapData.volunteers.forEach((v, idx) => {
      const j = (idx % 5 - 2) * 0.0012;
      mainLayers.push(L.circleMarker([v.lat + j, v.lon - j], { radius: 5, color: "#fff", fillColor: v.is_available ? "#2563eb" : "#d97706", fillOpacity: 0.9, weight: 1.5 })
        .bindPopup(`<strong>${esc(v.id)}</strong> (${esc(v.group)})<br>${v.is_available ? "Standby" : "Assigned #" + v.assigned_to}`).addTo(mainMap));
    });
  }

  function plotAlgoLines(edges, color, dash) {
    ensureAlgoMap();
    algoLayers.forEach((l) => algoMap.removeLayer(l)); algoLayers = [];
    if (!mapData) return;
    const coord = Object.fromEntries(mapData.graph.nodes.map((n) => [n.id, [n.lat, n.lon]]));
    mapData.graph.edges.forEach((e) => algoLayers.push(L.polyline([coord[e.from], coord[e.to]], { color: e.blocked ? "#dc2626" : "#cbd5e1", weight: 2, dashArray: e.blocked ? "5,5" : null }).addTo(algoMap)));
    const pts = [];
    edges.forEach(([u, v]) => { algoLayers.push(L.polyline([coord[u], coord[v]], { color, weight: 5, dashArray: dash || null }).addTo(algoMap)); pts.push(coord[u], coord[v]); });
    mapData.graph.nodes.forEach((n) => algoLayers.push(L.circleMarker([n.lat, n.lon], { radius: 4, color: "#334155", fillColor: "#fff", fillOpacity: 1, weight: 1.5 }).bindTooltip(n.id, { direction: "top" }).addTo(algoMap)));
    if (pts.length) algoMap.fitBounds(pts, { padding: [30, 30] });
  }

  // ---- Admin Actions & DAA ----
  $("a-refresh-all").addEventListener("click", loadAdminAll);
  $("a-refresh-map").addEventListener("click", loadAdminAll);
  $("chk-mst").addEventListener("change", renderMainMap);
  $("chk-bridges").addEventListener("change", renderMainMap);
  $("chk-shelters").addEventListener("change", renderMainMap);
  $("a-refresh-audit").addEventListener("click", loadAuditLogs);

  $("btn-smart-assign").addEventListener("click", async () => {
    const did = Number($("a-dis").value); if (!did) return;
    const r = await api("/api/auto-assign", { method: "POST", body: JSON.stringify({ disaster_id: did, deployment_message: $("a-msg").value }) });
    msg("a-assign-msg", r.data.message || r.data.error, r.ok); loadAdminAll();
  });
  $("btn-manual-assign").addEventListener("click", async () => {
    const did = Number($("a-dis").value), vid = $("a-vol").value; if (!did || !vid) return;
    const r = await api("/api/assign", { method: "POST", body: JSON.stringify({ disaster_id: did, volunteer_id: vid, deployment_message: $("a-msg").value }) });
    msg("a-assign-msg", r.data.message || r.data.error, r.ok); loadAdminAll();
  });
  $("btn-resolve").addEventListener("click", async () => {
    const did = Number($("a-res-dis").value); if (!did) return;
    const r = await api("/api/resolve", { method: "POST", body: JSON.stringify({ disaster_id: did, closure_notes: $("a-closure-notes").value }) });
    msg("a-res-msg", r.data.message || r.data.error, r.ok); $("a-closure-notes").value = ""; loadAdminAll();
  });
  $("a-alert-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const r = await api("/api/alerts", { method: "POST", body: JSON.stringify({ title: $("al-title").value, severity: $("al-sev").value, target_location: $("al-target").value, message: $("al-msg").value }) });
    msg("al-out-msg", r.data.message || r.data.error, r.ok);
    if (r.ok) { $("a-alert-form").reset(); loadAdminAll(); }
  });
  $("btn-block-road").addEventListener("click", async () => {
    const [a, b] = $("a-road").value.split("||");
    const r = await api("/api/block-road", { method: "POST", body: JSON.stringify({ from: a, to: b, reason: $("a-road-reason").value || "Hazard / closure" }) });
    msg("a-road-msg", r.data.message || r.data.error, r.ok); loadAdminAll();
  });
  $("btn-unblock-road").addEventListener("click", async () => {
    const [a, b] = $("a-road").value.split("||");
    const r = await api("/api/unblock-road", { method: "POST", body: JSON.stringify({ from: a, to: b }) });
    msg("a-road-msg", r.data.message || r.data.error, r.ok); loadAdminAll();
  });

  $("btn-compare-route").addEventListener("click", async () => {
    const { ok, data } = await api("/api/compare-routing", { method: "POST", body: JSON.stringify({ from: $("cmp-from").value, to: $("cmp-to").value }) });
    if (!ok || data.error) { $("cmp-out").innerHTML = `<div class="callout callout-warn">${esc(data.error || "Failed")}</div>`; return; }
    const dj = data.dijkstra, as = data.astar;
    $("cmp-out").innerHTML = `<div class="callout callout-ok mb-12">Optimal cost matched: <strong>${dj.distance_km} km</strong> (~${dj.eta_minutes} min) · A* saved <strong>${data.astar_nodes_saved} node(s)</strong> (${data.astar_reduction_pct}%)</div>
      <table><thead><tr><th>Algo</th><th>Explored</th><th>Distance</th><th>Path</th></tr></thead><tbody>
      <tr><td><strong>Dijkstra</strong></td><td>${dj.nodes_explored}</td><td>${dj.distance_km} km</td><td>${esc(dj.path.join(" → "))}</td></tr>
      <tr><td><strong>A*</strong></td><td>${as.nodes_explored}</td><td>${as.distance_km} km</td><td>${esc(as.path.join(" → "))}</td></tr></tbody></table>`;
    const pairs = []; for (let i = 0; i < as.path.length - 1; i++) pairs.push([as.path[i], as.path[i + 1]]);
    plotAlgoLines(pairs, "#1d4ed8");
  });

  $("btn-run-ks").addEventListener("click", async () => {
    const did = Number($("ks-dis").value); if (!did) return;
    const budget = $("ks-budget").value ? Number($("ks-budget").value) : null;
    const { ok, data } = await api("/api/optimize", { method: "POST", body: JSON.stringify({ disaster_id: did, budget }) });
    if (!ok || data.error) { $("ks-out").innerHTML = `<div class="callout callout-warn">${esc(data.error || "Failed")}</div>`; return; }
    const k = data.knapsack;
    $("ks-out").innerHTML = `<div class="callout mb-12">Budget <strong>${k.budget}</strong> · 0/1 DP: <strong>${k.total_value}</strong> vs Greedy: <strong>${k.greedy.total_value}</strong> (+${k.dp_advantage} advantage, ${k.dp_cells} DP cells)</div>
      <div class="small"><strong>Selected:</strong> ${k.selected.map((v) => `${esc(v.id)} (${esc(v.group)}, val ${v.value}, cost ${v.cost})`).join(", ")}</div>
      ${data.supplies ? `<div class="small muted mt-12"><strong>Supplies:</strong> ${esc(data.supplies.selected_supplies.join(", "))} (${data.supplies.total_weight}/${data.supplies.capacity} wt)</div>` : ""}`;
  });

  $("btn-run-mst").addEventListener("click", async () => {
    const { data } = await api("/api/mst");
    $("mst-out").innerHTML = `<div class="callout callout-ok mb-12">MST: <strong>${data.mst_total_km} km</strong> vs Full <strong>${data.full_network_km} km</strong> (saves ${data.distance_saved_km} km) · Connected: <strong>${data.spans_entire_city ? "Yes" : "No"}</strong></div>
      <div class="small">${data.edges.map((e) => `${esc(e.from)} ↔ ${esc(e.to)} (${e.weight} km)`).join("<br>")}</div>`;
    plotAlgoLines(data.edges.map((e) => [e.from, e.to]), "#059669");
  });

  $("btn-run-uf").addEventListener("click", async () => {
    const { data } = await api("/api/connectivity");
    $("uf-out").innerHTML = `<div class="callout ${data.fully_connected ? "callout-ok" : "callout-warn"} mb-12">${data.fully_connected ? "Fully connected (1 component)" : data.total_components + " disconnected components"} · Active: ${data.edges_active} · Closed: ${data.edges_blocked}</div>
      <div class="small"><strong>Tarjan Critical Bridges (${data.critical_roads.length}):</strong> ${data.critical_roads.length ? data.critical_roads.map((b) => `${esc(b.from)} ↔ ${esc(b.to)}`).join(", ") : "None"}</div>`;
    if (data.critical_roads.length) plotAlgoLines(data.critical_roads.map((b) => [b.from, b.to]), "#d97706", "6,5");
  });

  async function loadSystemDesign() {
    const { ok, data } = await api("/api/admin/system-design");
    if (!ok) return;
    $("sys-tables").innerHTML = `<table><thead><tr><th>Table</th><th>Rows</th><th>Primary Key</th><th>Foreign Keys</th></tr></thead><tbody>
      ${data.tables.map((t) => `<tr><td><code>${esc(t.table)}</code></td><td>${t.rows}</td><td>${esc(t.primary_key.join(", "))}</td><td>${esc(t.foreign_keys.join("; ") || "—")}</td></tr>`).join("")}
    </tbody></table>`;
    $("sys-sla").innerHTML = `<table><thead><tr><th>Tier</th><th>Target</th><th>Escalation</th></tr></thead><tbody>
      ${data.sla_matrix.map((s) => `<tr><td>${esc(s.tier)}</td><td><strong>${s.target_min} min</strong></td><td>${esc(s.escalation)}</td></tr>`).join("")}
    </tbody></table>`;
    $("sys-sec").innerHTML = data.security_controls.map((c) => `<li>${esc(c)}</li>`).join("");
    $("sys-algos").innerHTML = `<table><thead><tr><th>Algorithm / Structure</th><th>Complexity</th><th>Operational Purpose</th></tr></thead><tbody>
      ${data.algorithms.map((a) => `<tr><td><strong>${esc(a.name)}</strong></td><td><code>${esc(a.complexity)}</code></td><td>${esc(a.purpose)}</td></tr>`).join("")}
    </tbody></table>`;
  }

  async function loadAuditLogs() {
    const { ok, data } = await api("/api/admin/audit-logs");
    if (!ok) return;
    $("a-audit-table").innerHTML = `<table><thead><tr><th>ID</th><th>Timestamp</th><th>Actor</th><th>Role</th><th>Action</th><th>Target</th><th>Details</th><th>IP</th></tr></thead><tbody>
      ${data.map((a) => `<tr><td>${a.id}</td><td>${esc(a.created_at)}</td><td><strong>${esc(a.actor)}</strong></td><td>${esc(a.actor_role)}</td><td><code>${esc(a.action)}</code></td><td>${esc(a.target)}</td><td>${esc(a.details)}</td><td>${esc(a.ip_address)}</td></tr>`).join("")}
    </tbody></table>`;
  }

  // ---- Init ----
  updateAuthUI();
  const me = await api("/api/me");
  if (me.ok && me.data.authenticated) showApp({ username: me.data.username, role: me.data.role, full_name: me.data.full_name });
})();
