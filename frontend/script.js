/* ResQFlow Production Frontend — Real Dehradun Street Routing, Zero Jargon, First-Run Setup */
(async function () {
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  let cfg = null, user = null, loginRole = "user", isRegister = false;
  let portalMeta = null, mapData = null, adminDisasters = [];
  let mainMap = null, mainLayers = [];
  let plannerMap = null, plannerLayers = [];
  let dsMap = null, dsLayers = [], dsOptions = [], dsIncident = null;
  let volMap = null;

  const ROLES = {
    user: {
      label: "Citizen", section: "CITIZEN PORTAL", defaultPanel: "c-report", allowRegister: true,
      nav: [
        { id: "c-report", label: "Report Emergency" },
        { id: "c-reports", label: "My Reports" },
        { id: "c-shelters", label: "Hospitals & Shelters" },
        { id: "c-alerts", label: "Public Advisories" },
      ],
    },
    volunteer: {
      label: "Field Unit", section: "FIELD UNIT CONSOLE", defaultPanel: "v-mission", allowRegister: false,
      nav: [
        { id: "v-mission", label: "Assigned Mission" },
        { id: "v-shelters", label: "Hospitals & Shelters" },
        { id: "v-alerts", label: "Advisories & Closures" },
      ],
    },
    admin: {
      label: "Operations Officer", section: "CONTROL ROOM", defaultPanel: "a-overview", allowRegister: false,
      nav: [
        { id: "a-overview", label: "Operations Dashboard" },
        { id: "a-dispatch", label: "Incident Queue" },
        { id: "a-map", label: "Live Map" },
        { id: "a-planner", label: "Route & Resource Planner" },
        { id: "a-ops", label: "Alerts & Roads" },
        { id: "a-directory", label: "Units & Directory" },
        { id: "a-activity", label: "Activity Log" },
      ],
    },
  };

  async function api(url, opts) {
    const isForm = opts && opts.body instanceof FormData;
    const res = await fetch(url, Object.assign({ headers: isForm ? {} : { "Content-Type": "application/json" } }, opts || {}));
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  }

  function msg(id, text, ok) {
    const el = $(id); if (!el) return;
    el.textContent = text || "";
    el.className = "msg " + (ok ? "ok" : "err");
  }

  function applyConfig(c) {
    cfg = c;
    document.title = `${c.app_name} — ${c.region_name}`;
    $("brand-name").textContent = c.app_name;
    $("brand-region").textContent = c.region_name;
    $("s-min-len").textContent = c.min_password_len;
    $("setup-address").textContent = c.office_address || "";
    const h = c.helplines;
    $("hdr-helplines").innerHTML = [
      ["Emergency", h.emergency], ["DEOC", h.deoc], ["Ambulance", h.ambulance],
    ].map(([l, v]) => `<span class="hl-pill">${esc(l)} <strong>${esc(v)}</strong></span>`).join("");
    $("auth-helpline-strip").textContent = `24×7 Emergency: ${h.emergency}  ·  Dehradun DEOC: ${h.deoc}${h.deoc_landline ? " / " + h.deoc_landline : ""}  ·  Ambulance: ${h.ambulance}`;
    $("sf-lines").innerHTML = `Emergency: <strong>${esc(h.emergency)}</strong><br>DEOC: <strong>${esc(h.deoc)}</strong>${h.deoc_landline ? "<br>" + esc(h.deoc_landline) : ""}<br>Ambulance: <strong>${esc(h.ambulance)}</strong><br>Fire &amp; Rescue: <strong>${esc(h.fire)}</strong>`;
    $("c-helpline-grid").innerHTML = [
      [h.emergency, "National Emergency"], [h.deoc, "DEOC Toll-Free"],
      [h.ambulance, "Medical Ambulance"], [h.fire, "Fire & Rescue"],
      ...(h.deoc_landline ? [[h.deoc_landline, "Collectorate Control"]] : []),
      ...(h.usdma ? [[h.usdma, "State Disaster Authority"]] : []),
    ].map(([n, l]) => `<div><strong>${esc(n)}</strong><small>${esc(l)}</small></div>`).join("");
    $("c-guide-list").innerHTML = [
      `<li>Every report receives an official case reference number and target response time.</li>`,
      `<li>Control-room officers review attached scene photos before dispatching field units.</li>`,
      `<li>Target response: <strong>${c.sla_rules.critical_min} min</strong> (Critical), <strong>${c.sla_rules.high_min} min</strong> (High), <strong>${c.sla_rules.standard_min} min</strong> (Standard).</li>`,
      `<li>Track updates live under <strong>My Reports</strong>.</li>`,
    ].join("");
    $("cr-photos-label").textContent = `Scene Photo Proof (${c.evidence.require_photo_proof ? "Required" : "Recommended"} · JPEG / PNG / WEBP)`;
    $("cr-photos-hint").textContent = `Up to ${c.evidence.max_files} photo(s), max ${c.evidence.max_upload_mb} MB each. Verified for file integrity on upload.`;
    $("cr-photos").required = Boolean(c.evidence.require_photo_proof);
  }

  // ---- Photo Lightbox ----
  function openModal(ev) {
    $("ev-modal-title").textContent = `${ev.evidence_kind === "scene_proof" ? "On-Scene Photo" : "Report Photo"} — ${ev.original_name}`;
    $("ev-modal-img").src = ev.url;
    $("ev-modal-meta").innerHTML = `Uploaded by <strong>${esc(ev.uploaded_by)}</strong> · ${esc(ev.uploaded_at)} · ${(ev.byte_size / 1024).toFixed(1)} KB${ev.caption ? "<br>Note: " + esc(ev.caption) : ""}<br>Verification checksum: <span class="tiny">${esc(ev.sha256_hash.slice(0, 24))}…</span>`;
    $("ev-modal").classList.remove("hidden");
  }
  $("ev-modal-close").addEventListener("click", () => { $("ev-modal").classList.add("hidden"); $("ev-modal-img").src = ""; });
  $("ev-modal").addEventListener("click", (e) => { if (e.target === $("ev-modal")) { $("ev-modal").classList.add("hidden"); $("ev-modal-img").src = ""; } });

  function bindThumbs(root, list) {
    const byId = new Map((list || []).map((e) => [String(e.id), e]));
    root.querySelectorAll("[data-ev-id]").forEach((img) => img.addEventListener("click", () => {
      const ev = byId.get(img.getAttribute("data-ev-id")); if (ev) openModal(ev);
    }));
  }
  function renderPhotos(evList) {
    if (!evList || !evList.length) return '<span class="badge b-warn">No Photo Attached</span>';
    return `<div class="thumb-row mt-8">${evList.map((e) => `<div class="ev-box"><img src="${esc(e.url)}" data-ev-id="${e.id}" class="ev-thumb" alt="${esc(e.original_name)}" loading="lazy"><small>${e.evidence_kind === "scene_proof" ? "Scene" : "Report"} · ${(e.byte_size / 1024).toFixed(0)}KB</small></div>`).join("")}</div>`;
  }

  // ---- Initial Admin Setup ----
  $("setup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const { ok, data } = await api("/api/setup", {
      method: "POST",
      body: JSON.stringify({
        full_name: $("s-fullname").value.trim(),
        username: $("s-user").value.trim(),
        phone: $("s-phone").value.trim(),
        password: $("s-pass").value,
        confirm_password: $("s-confirm").value,
      }),
    });
    if (ok && data.success) {
      $("setup-view").classList.add("hidden");
      showApp({ username: data.username, role: data.role, full_name: data.full_name });
    } else msg("setup-msg", data.message || "Could not initialize system.", false);
  });

  // ---- Standard Auth ----
  function updateAuthUI() {
    const r = ROLES[loginRole];
    document.querySelectorAll(".role-btn").forEach((b) => b.classList.toggle("active", b.getAttribute("data-login-role") === loginRole));
    $("auth-title").textContent = isRegister ? "Citizen Registration" : `${r.label} Sign In`;
    $("auth-sub").textContent = isRegister ? "Create an account to submit and track emergency reports." : "Enter your assigned credentials to continue.";
    $("auth-submit").textContent = isRegister ? "Create Account" : "Sign In";
    $("auth-switch-wrap").classList.toggle("hidden", !r.allowRegister);
    $("reg-name-group").classList.toggle("hidden", !isRegister);
    $("reg-phone-group").classList.toggle("hidden", !isRegister);
    $("auth-toggle-btn").textContent = isRegister ? "Already have an account? Sign in" : "New resident? Register a citizen account";
  }
  document.querySelectorAll(".role-btn").forEach((b) => b.addEventListener("click", () => { loginRole = b.getAttribute("data-login-role"); isRegister = false; msg("auth-msg", "", true); updateAuthUI(); }));
  $("pw-toggle-btn").addEventListener("click", () => { const inp = $("auth-pass"); const show = inp.type === "password"; inp.type = show ? "text" : "password"; $("pw-toggle-btn").textContent = show ? "Hide" : "Show"; });
  $("auth-toggle-btn").addEventListener("click", () => { if (loginRole !== "user") return; isRegister = !isRegister; msg("auth-msg", "", true); updateAuthUI(); });
  $("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = { username: $("auth-user").value.trim(), password: $("auth-pass").value };
    if (isRegister) { payload.full_name = $("auth-fullname").value.trim(); payload.phone = $("auth-phone").value.trim(); }
    else payload.expected_role = loginRole;
    const { ok, data } = await api(isRegister ? "/api/register" : "/api/login", { method: "POST", body: JSON.stringify(payload) });
    if (ok && data.success) showApp({ username: data.username, role: data.role, full_name: data.full_name });
    else msg("auth-msg", data.message || "Sign in failed.", false);
  });
  $("logout-btn").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }); location.reload(); });
  $("menu-btn").addEventListener("click", () => $("sidebar").classList.toggle("open"));

  // ---- Workspace ----
  function showApp(u) {
    user = u;
    const rc = ROLES[u.role] || ROLES.user;
    $("setup-view").classList.add("hidden"); $("auth-view").classList.add("hidden");
    $("app-view").classList.remove("hidden"); $("hdr-user").classList.remove("hidden"); $("menu-btn").classList.remove("hidden");
    $("hdr-role").textContent = rc.label;
    $("hdr-name").textContent = u.full_name && u.full_name !== u.username ? u.full_name : u.username;
    $("sidebar-section-label").textContent = rc.section;
    const nav = $("main-nav");
    nav.innerHTML = rc.nav.map((t, i) => `<button type="button" class="nav-item${i === 0 ? " active" : ""}" data-panel="${t.id}">${esc(t.label)}</button>`).join("");
    nav.querySelectorAll(".nav-item").forEach((btn) => btn.addEventListener("click", () => { $("sidebar").classList.remove("open"); switchPanel(btn.getAttribute("data-panel")); }));
    switchPanel(rc.defaultPanel);
    if (u.role === "user") loadCitizenAll();
    else if (u.role === "volunteer") loadVolunteerAll();
    else loadAdminAll();
  }

  function switchPanel(id) {
    document.querySelectorAll("#main-nav .nav-item").forEach((b) => b.classList.toggle("active", b.getAttribute("data-panel") === id));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "panel-" + id));
    if (id === "a-map") { ensureMainMap(); renderMainMap(); setTimeout(() => mainMap.invalidateSize(), 120); }
    if (id === "a-dispatch") { setTimeout(() => { if (dsMap) dsMap.invalidateSize(); loadDispatchSupport(); }, 80); }
    if (id === "a-planner") { ensurePlannerMap(); setTimeout(() => plannerMap.invalidateSize(), 120); }
    if (id === "a-directory") loadDirectory();
    if (id === "a-activity") loadActivityLog();
    if (id === "v-mission") loadVolunteerMission();
    if (id === "c-reports") loadCitizenReports();
  }

  function renderBanner(alerts) {
    const el = $("alert-banner");
    const top = (alerts || []).filter((a) => a.severity === "Critical" || a.severity === "Warning")[0];
    if (!top || (user && user.role === "admin")) { el.classList.add("hidden"); return; }
    el.className = "callout mb-14 " + (top.severity === "Critical" ? "callout-danger" : "callout-warn");
    el.innerHTML = `<strong>${esc(top.severity.toUpperCase())} ADVISORY (${esc(top.target_location)}):</strong> ${esc(top.title)} — ${esc(top.message)}`;
  }

  function renderSteps(status) {
    if (status === "Rejected") return '<div class="step-row"><span class="step-chip rej">Dismissed</span></div>';
    const order = ["Pending", "Verified", "InProgress", "OnScene", "Resolved"];
    const lbl = { Pending: "Reported", Verified: "Verified", InProgress: "Dispatched", OnScene: "On Scene", Resolved: "Resolved" };
    const idx = order.indexOf(status);
    return `<div class="step-row">${order.map((s, i) => `<span class="step-chip${i <= idx ? " done" : ""}">${lbl[s]}</span>`).join("")}</div>`;
  }

  function renderFacilities(elId, list) {
    const box = $(elId);
    if (!list || !list.length) { box.innerHTML = '<div class="card muted">No facilities listed.</div>'; return; }
    box.innerHTML = list.map((s) => {
      const cls = s.status === "Closed" ? "closed" : (s.status === "Full" ? "full" : "");
      const stCls = s.status === "Open" ? "b-ok" : (s.status === "Full" ? "b-warn" : "b-crit");
      const rtTxt = s.distance_km != null ? `${s.distance_km} km · ~${s.eta_minutes} min` : "—";
      const via = (s.directions || []).map((d) => d.road_name).filter(Boolean);
      return `<div class="facility-card ${cls}">
        <div class="row-between"><strong>${esc(s.name)}</strong><span class="badge ${stCls}">${esc(s.status)}</span></div>
        <div class="small muted mt-4">${esc(s.kind)} · ${esc(s.location)}</div>
        ${s.address ? `<div class="tiny muted mt-4">${esc(s.address)}</div>` : ""}
        <div class="case-meta"><span>Available: <strong>${s.available_beds} / ${s.capacity}</strong></span><span>Drive: <strong>${esc(rtTxt)}</strong></span></div>
        ${via.length ? `<div class="tiny muted mt-4">Via: ${esc(via.join(" → "))}</div>` : ""}
        <div class="small mt-4">Phone: <strong>${esc(s.contact_phone || (cfg && cfg.helplines.deoc) || "")}</strong></div>
      </div>`;
    }).join("");
  }

  function renderAlertsList(elId, list) {
    $(elId).innerHTML = (list && list.length)
      ? list.map((a) => `<div class="case-card ${a.severity === "Critical" ? "crit" : ""}"><div class="row-between"><strong>${esc(a.title)}</strong><span class="badge ${a.severity === "Critical" ? "b-crit" : (a.severity === "Warning" ? "b-warn" : "b-info")}">${esc(a.severity)}</span></div><p class="small mt-4">${esc(a.message)}</p><div class="tiny muted">${esc(a.target_location)} · ${esc(a.created_at)}</div></div>`).join("")
      : '<p class="small muted">No active advisories at this time.</p>';
  }

  function renderClosedRoads(elId, list) {
    $(elId).innerHTML = (list && list.length)
      ? list.map((r) => `<div class="case-card crit"><strong>${esc(r.from)} – ${esc(r.to)}</strong> <span class="badge b-crit">CLOSED</span><div class="small muted mt-4">${esc(r.reason)} · ${esc(r.blocked_at)}</div></div>`).join("")
      : '<div class="callout callout-ok small">All monitored Dehradun road corridors are currently open.</div>';
  }

  // Photo preview
  $("cr-photos").addEventListener("change", () => {
    const pv = $("cr-photo-preview"); pv.innerHTML = "";
    Array.from($("cr-photos").files || []).slice(0, cfg ? cfg.evidence.max_files : 3).forEach((f) => {
      const url = URL.createObjectURL(f);
      const wrap = document.createElement("div"); wrap.className = "ev-box";
      const img = document.createElement("img"); img.src = url; img.className = "ev-thumb"; img.onload = () => URL.revokeObjectURL(url);
      const sm = document.createElement("small"); sm.textContent = f.name;
      wrap.append(img, sm); pv.appendChild(wrap);
    });
  });

  // ---- Citizen ----
  async function loadCitizenAll() {
    const m = await api("/api/portal-meta");
    if (m.ok) {
      portalMeta = m.data;
      const locOpts = portalMeta.locations.map((l) => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
      $("cr-type").innerHTML = portalMeta.disaster_types.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("");
      $("cr-loc").innerHTML = locOpts; $("c-shelter-origin").innerHTML = locOpts;
      $("cr-sup-grid").innerHTML = (portalMeta.supply_names || []).map((s) => `<label class="sup-chip"><input type="checkbox" name="cr-sup-chk" value="${esc(s)}"> ${esc(s)}</label>`).join("");
      renderBanner(portalMeta.alerts); renderAlertsList("c-alert-list", portalMeta.alerts); renderClosedRoads("c-road-list", portalMeta.blocked_roads);
    }
    await Promise.all([loadCitizenReports(), loadCitizenShelters()]);
  }
  async function loadCitizenReports() {
    const { ok, data } = await api("/api/disasters");
    const box = $("c-report-list");
    if (!ok || !data.length) { box.innerHTML = '<div class="card muted">You have not filed any reports yet.</div>'; return; }
    const evAll = [];
    box.innerHTML = data.map((d) => {
      (d.evidence || []).forEach((e) => evAll.push(e));
      const cls = d.status === "Resolved" ? "done" : (d.status === "Rejected" ? "rej" : (d.is_emergency ? "crit" : ""));
      const stCls = d.status === "Resolved" ? "b-ok" : (d.status === "Rejected" ? "b-crit" : (d.status === "Pending" ? "b-warn" : "b-info"));
      return `<div class="case-card ${cls}">
        <div class="row-between"><div><strong>${esc(d.tracking_code)} — ${esc(d.type)} · ${esc(d.location)}</strong> <span class="badge ${stCls}">${esc(d.status)}</span><div class="tiny muted mt-4">${esc(d.timestamp)} · Target response: ${d.sla_minutes} min</div></div>
          ${d.status === "Pending" ? `<button type="button" class="btn btn-danger btn-xs" data-c-del="${d.id}">Cancel</button>` : ""}</div>
        ${renderSteps(d.status)}<p class="small mt-8">${esc(d.description)}</p>${renderPhotos(d.evidence)}
        ${d.rejection_reason ? `<div class="callout callout-danger small mt-8"><strong>Dismissed:</strong> ${esc(d.rejection_reason)}</div>` : ""}
        ${d.closure_notes ? `<div class="callout callout-ok small mt-8"><strong>Resolution:</strong> ${esc(d.closure_notes)}</div>` : ""}
      </div>`;
    }).join("");
    bindThumbs(box, evAll);
    box.querySelectorAll("[data-c-del]").forEach((b) => b.addEventListener("click", async () => { await api("/api/delete-disaster", { method: "POST", body: JSON.stringify({ disaster_id: Number(b.getAttribute("data-c-del")) }) }); loadCitizenReports(); }));
  }
  async function loadCitizenShelters() {
    const o = $("c-shelter-origin").value || "";
    const { ok, data } = await api("/api/shelters" + (o ? `?origin=${encodeURIComponent(o)}` : ""));
    if (ok) renderFacilities("c-shelter-list", data);
  }
  $("c-report-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData();
    fd.append("type", $("cr-type").value); fd.append("location", $("cr-loc").value);
    fd.append("severity", $("cr-sev").value); fd.append("people_affected", $("cr-people").value);
    const chosenSupplies = Array.from(document.querySelectorAll('input[name="cr-sup-chk"]:checked')).map((el) => el.value).join(", ");
    fd.append("supplies_needed", chosenSupplies); fd.append("description", $("cr-desc").value);
    fd.append("evidence_caption", $("cr-caption").value);
    if ($("cr-emg").checked) fd.append("is_emergency", "true");
    Array.from($("cr-photos").files || []).forEach((f) => fd.append("photos", f));
    const { ok, data } = await api("/api/report", { method: "POST", body: fd });
    msg("cr-msg", data.message || data.error, ok && data.success);
    if (ok && data.success) { $("c-report-form").reset(); $("cr-photo-preview").innerHTML = ""; loadCitizenReports(); }
  });
  $("c-refresh-reports").addEventListener("click", loadCitizenReports);
  $("c-find-shelters").addEventListener("click", loadCitizenShelters);

  // ---- Field Unit ----
  async function loadVolunteerAll() {
    const m = await api("/api/portal-meta");
    if (m.ok) {
      portalMeta = m.data;
      $("v-shelter-origin").innerHTML = portalMeta.locations.map((l) => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
      renderBanner(portalMeta.alerts); renderAlertsList("v-alert-list", portalMeta.alerts); renderClosedRoads("v-road-list", portalMeta.blocked_roads);
    }
    await Promise.all([loadVolunteerMission(), loadVolunteerShelters()]);
  }
  async function loadVolunteerShelters() {
    const o = $("v-shelter-origin").value || "";
    const { ok, data } = await api("/api/shelters" + (o ? `?origin=${encodeURIComponent(o)}` : ""));
    if (ok) renderFacilities("v-shelter-list", data);
  }
  $("v-find-shelters").addEventListener("click", loadVolunteerShelters);

  async function loadVolunteerMission() {
    const { ok, data } = await api("/api/volunteer-mission");
    const box = $("v-mission-content");
    if (!ok) { box.innerHTML = `<div class="card muted">${esc(data.error || "Unavailable.")}</div>`; return; }
    const locOpts = (data.available_locations || []).map((l) => `<option value="${esc(l)}"${l === data.location ? " selected" : ""}>${esc(l)}</option>`).join("");
    if (!data.disaster_details) {
      box.innerHTML = `<div class="page-head"><div><p class="eyebrow">Field Unit</p><h1>${esc(data.name)} — Standby</h1></div></div>
        <div class="card"><p class="muted small mb-12">No active mission assigned. Keep your current area updated so the control room can dispatch accurately.</p>
        <div class="row-gap"><select id="v-checkin-loc" class="w-auto">${locOpts}</select><button type="button" class="btn btn-primary btn-sm" id="v-checkin-btn">Update Current Area</button></div><p class="msg" id="v-checkin-msg"></p></div>`;
      $("v-checkin-btn").addEventListener("click", async () => { const r = await api("/api/volunteer-location", { method: "POST", body: JSON.stringify({ location: $("v-checkin-loc").value }) }); msg("v-checkin-msg", r.data.message || r.data.error, r.ok); if (r.ok) loadVolunteerMission(); });
      return;
    }
    const d = data.disaster_details, rt = data.recommended_route || {}, shs = data.nearest_shelters || [];
    const via = (rt.directions || []).map((s) => `${s.road_name} (${s.distance_km} km)`).join(" → ");
    box.innerHTML = `<div class="page-head"><div><p class="eyebrow">Active Mission</p><h1>${esc(d.tracking_code)} — ${esc(d.type)}</h1></div><span class="badge ${d.is_emergency ? "b-crit" : "b-info"}">${d.is_emergency ? "CRITICAL" : "Priority " + d.severity + "/10"}</span></div>
      <div class="split-asym">
        <div class="card">
          <p class="small"><strong>Instructions:</strong> ${esc(data.admin_message || "Proceed safely.")}</p>
          <p class="small muted">Area: <strong>${esc(d.location)}</strong> · Team: <strong>${esc([data.id, ...(data.team_members || [])].join(", "))}</strong> · Current Status: <span class="badge b-info">${esc(data.mission_stage)}</span></p>
          <div class="row-gap mt-8 mb-12">
            <button type="button" class="btn btn-secondary btn-sm" data-v-stage="EnRoute">En Route</button>
            <button type="button" class="btn btn-primary btn-sm" data-v-stage="OnScene">On Scene</button>
            <button type="button" class="btn btn-success btn-sm" data-v-stage="Stabilized">Stabilized</button>
          </div>
          <div class="callout ${rt.error ? "callout-warn" : "callout-ok"} small mb-12">${rt.error ? esc(rt.error) : `<strong>Recommended Route (${rt.distance_km} km · ~${rt.eta_minutes} min):</strong> ${esc(via || (rt.path || []).join(" → "))}`}</div>
          <div id="vol-map" class="map-box-sm mb-12"></div>
          <div class="row-gap"><select id="v-checkin-loc" class="w-auto">${locOpts}</select><button type="button" class="btn btn-secondary btn-sm" id="v-checkin-btn">Update My Area</button></div>
          <p class="msg" id="v-stage-msg"></p>
          <hr class="sep"><h3>Scene Photos</h3>${renderPhotos(d.evidence)}
        </div>
        <div>
          <div class="card mb-14"><h3>Upload On-Scene Photo</h3><input id="v-ev-files" type="file" accept="image/jpeg,image/png,image/webp" multiple class="mb-10"><input id="v-ev-cap" placeholder="Short caption (optional)" class="mb-10"><button type="button" class="btn btn-primary btn-sm btn-block" id="v-ev-upload">Upload Photo</button><p class="msg" id="v-ev-msg"></p></div>
          <div class="card mb-14"><h3>Log Field Update</h3><div class="fg"><select id="v-prio"><option>Normal</option><option>Crisis</option><option>Casualty</option></select></div><div class="fg"><textarea id="v-upd-txt" rows="3" placeholder="Report on-scene status, injuries, or support needed..."></textarea></div><button type="button" class="btn btn-secondary btn-sm btn-block" id="v-send-upd">Send Update</button><p class="msg" id="v-upd-msg"></p></div>
          <div class="card"><h3>Nearest Open Hospitals</h3>${shs.map((s) => `<div class="case-card" style="padding:10px;"><strong>${esc(s.name)}</strong><div class="tiny muted">${s.distance_km != null ? s.distance_km + " km (~" + s.eta_minutes + " min)" : "—"} · ${s.available_beds} beds open · ${esc(s.contact_phone)}</div></div>`).join("") || '<p class="small muted">None available.</p>'}</div>
        </div>
      </div>`;
    bindThumbs(box, d.evidence);
    box.querySelectorAll("[data-v-stage]").forEach((b) => b.addEventListener("click", async () => { const r = await api("/api/volunteer-stage", { method: "POST", body: JSON.stringify({ stage: b.getAttribute("data-v-stage") }) }); msg("v-stage-msg", r.data.message || r.data.error, r.ok); if (r.ok) setTimeout(loadVolunteerMission, 300); }));
    $("v-checkin-btn").addEventListener("click", async () => { const r = await api("/api/volunteer-location", { method: "POST", body: JSON.stringify({ location: $("v-checkin-loc").value }) }); msg("v-stage-msg", r.data.message || r.data.error, r.ok); if (r.ok) setTimeout(loadVolunteerMission, 300); });
    $("v-ev-upload").addEventListener("click", async () => { const fd = new FormData(); fd.append("caption", $("v-ev-cap").value); Array.from($("v-ev-files").files || []).forEach((f) => fd.append("photos", f)); const r = await api(`/api/incidents/${d.id}/evidence`, { method: "POST", body: fd }); msg("v-ev-msg", r.data.message || r.data.error, r.ok); if (r.ok) setTimeout(loadVolunteerMission, 300); });
    $("v-send-upd").addEventListener("click", async () => { const r = await api("/api/volunteer-update", { method: "POST", body: JSON.stringify({ disaster_id: d.id, priority: $("v-prio").value, description: $("v-upd-txt").value }) }); msg("v-upd-msg", r.data.message || r.data.error, r.ok); if (r.ok) $("v-upd-txt").value = ""; });

    if (rt.geometry && rt.geometry.length) {
      setTimeout(() => {
        if (volMap) { volMap.remove(); volMap = null; }
        volMap = L.map("vol-map").setView(rt.geometry[0], cfg ? cfg.default_map_zoom : 12);
        L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: "© OpenStreetMap contributors", maxZoom: 18 }).addTo(volMap);
        const line = L.polyline(rt.geometry, { color: "#1a56db", weight: 5, opacity: 0.9 }).addTo(volMap);
        (rt.coordinates || []).forEach((p, idx, arr) => L.circleMarker([p.lat, p.lon], { radius: idx === arr.length - 1 ? 8 : 5, color: idx === arr.length - 1 ? "#b91c1c" : "#1a56db", fillColor: "#fff", fillOpacity: 1, weight: 2 }).bindTooltip(p.name, { permanent: true, direction: "top", offset: [0, -6], className: "node-label" }).addTo(volMap));
        volMap.fitBounds(line.getBounds(), { padding: [30, 30] });
      }, 60);
    }
  }

  // ---- Officer / Admin ----
  async function loadAdminAll() {
    const [mRes, dRes, oRes, alRes, shRes] = await Promise.all([api("/api/map-data"), api("/api/disasters"), api("/api/admin/overview"), api("/api/alerts?all=1"), api("/api/shelters")]);
    if (mRes.ok) mapData = mRes.data;
    if (dRes.ok) adminDisasters = dRes.data;
    if (oRes.ok) renderOverview(oRes.data);
    populateAdminSelects(); renderIncidentQueue();
    if (alRes.ok) renderAdminAlerts(alRes.data);
    if (shRes.ok) renderShelterMgr(shRes.data);
    if (mainMap) renderMainMap();
    if ($("panel-a-dispatch").classList.contains("active")) loadDispatchSupport();
  }

  // ---- Dispatch Support Comparison Graph + Live Curved Street Map ----
  function ensureDsMap() { if (!dsMap) dsMap = makeMap("ds-map"); }

  function plotDispatchOption(opt) {
    if (!opt || !dsIncident) return;
    ensureDsMap();
    dsLayers.forEach((l) => dsMap.removeLayer(l)); dsLayers = [];
    document.querySelectorAll(".ds-row").forEach((el) => el.classList.toggle("selected", el.getAttribute("data-ds-id") === opt.id));
    if ($("a-vol").querySelector(`option[value="${opt.id}"]`)) $("a-vol").value = opt.id;

    if (opt.geometry && opt.geometry.length >= 2) {
      const routeLine = L.polyline(opt.geometry, { color: "#1a56db", weight: 5, opacity: 0.92 }).addTo(dsMap);
      dsLayers.push(routeLine);
      dsLayers.push(L.circleMarker(opt.geometry[0], { radius: 7, color: "#fff", fillColor: "#047857", fillOpacity: 1, weight: 2 }).bindTooltip(`${opt.name} (${opt.base_area})`, { permanent: true, direction: "top", offset: [0, -6], className: "node-label" }).addTo(dsMap));
      const incPt = opt.geometry[opt.geometry.length - 1];
      dsLayers.push(L.circleMarker(incPt, { radius: 9, color: "#fff", fillColor: "#b91c1c", fillOpacity: 1, weight: 2 }).bindTooltip(`${dsIncident.tracking_code} (${dsIncident.incident_area})`, { permanent: true, direction: "top", offset: [0, -6], className: "node-label" }).addTo(dsMap));
      dsMap.fitBounds(routeLine.getBounds(), { padding: [36, 36] });
    }
    const via = (opt.directions || []).map((s) => `${s.road_name} (${s.distance_km} km)`).join(" → ");
    $("ds-route-note").innerHTML = `<strong>${esc(opt.name)}</strong> · ${esc(opt.distance_km)} km (~${esc(opt.eta_minutes)} min) · Tel: <strong>${esc(opt.phone || "112")}</strong><br>${esc(via || "Same area — immediate dispatch")}`;
  }

  async function loadDispatchSupport() {
    const did = Number($("a-dis").value);
    const chartBox = $("ds-chart");
    if (!did) {
      chartBox.innerHTML = '<p class="small muted">No active incident selected.</p>';
      $("ds-subtitle").textContent = "No active cases awaiting dispatch.";
      $("ds-route-note").textContent = "";
      return;
    }
    const { ok, data } = await api("/api/dispatch-options", { method: "POST", body: JSON.stringify({ disaster_id: did }) });
    if (!ok || data.error) { chartBox.innerHTML = `<p class="small muted">${esc(data.error || "Unable to compute routes.")}</p>`; return; }
    dsIncident = data;
    dsOptions = data.options || [];
    $("ds-subtitle").textContent = `Comparing ${dsOptions.length} reachable rescue agency/agencies for ${data.tracking_code} (${data.incident_type} at ${data.incident_area}). Click any row to preview its route.`;
    if (!dsOptions.length) { chartBox.innerHTML = '<p class="small muted">No available units have an open road route to this area.</p>'; return; }
    const maxEta = Math.max(...dsOptions.map((o) => Number(o.eta_minutes)), 1);
    chartBox.innerHTML = dsOptions.map((o, idx) => `
      <div class="ds-row" data-ds-id="${esc(o.id)}">
        <div class="bar-head" style="gap:8px;align-items:flex-start;">
          <span><strong>${esc(o.name)}</strong> ${idx === 0 && o.specialty_match ? '<span class="badge b-ok">BEST MATCH</span>' : (o.specialty_match ? '<span class="badge b-ok">MATCH</span>' : '<span class="badge b-info">' + esc(o.agency_type) + '</span>')}</span>
          <strong style="white-space:nowrap;flex-shrink:0;">${o.distance_km} km · ${o.eta_minutes} min</strong>
        </div>
        <div class="bar-track"><div class="bar-fill ${o.specialty_match ? "ok" : ""}" style="width:${Math.max(8, Math.round((Number(o.eta_minutes) / maxEta) * 100))}%"></div></div>
        <div class="tiny muted mt-4">${esc(o.base_area)} · ${esc(o.specialty)} · Tel ${esc(o.phone || "112")}</div>
      </div>`).join("");
    chartBox.querySelectorAll(".ds-row").forEach((el) => el.addEventListener("click", () => {
      const opt = dsOptions.find((x) => x.id === el.getAttribute("data-ds-id"));
      if (opt) plotDispatchOption(opt);
    }));
    setTimeout(() => { ensureDsMap(); dsMap.invalidateSize(); plotDispatchOption(dsOptions[0]); }, 60);
  }

  function renderBars(elId, obj, cls) {
    const entries = Object.entries(obj || {});
    if (!entries.length) { $(elId).innerHTML = '<p class="small muted">No incidents recorded yet.</p>'; return; }
    const maxV = Math.max(...entries.map((e) => Number(e[1])), 1);
    $(elId).innerHTML = entries.map(([k, v]) => `<div class="bar-row"><div class="bar-head"><span>${esc(k)}</span><strong>${esc(v)}</strong></div><div class="bar-track"><div class="bar-fill ${cls || ""}" style="width:${Math.round((Number(v) / maxV) * 100)}%"></div></div></div>`).join("");
  }

  function renderOverview(ov) {
    const k = ov.kpis;
    if (cfg) $("a-overview-title").textContent = `${cfg.app_name} — Operations Dashboard`;
    $("a-kpi-strip").innerHTML = [
      ["Active Cases", k.active_incidents, ""],
      ["Awaiting Review", k.pending_review, k.pending_review ? "warn" : "ok"],
      ["Overdue Response", k.overdue_sla, k.overdue_sla ? "danger" : "ok"],
      ["Scene Photos", k.photo_proofs, ""],
      ["Units Available", `${k.units_ready} / ${k.units_total}`, ""],
      ["Hospital / Staging Capacity", `${k.beds_available} / ${k.beds_total}`, ""],
      ["Closed Roads", k.roads_closed, k.roads_closed ? "danger" : ""],
      ["Single-Access Roads", k.single_access_roads, k.single_access_roads ? "warn" : ""],
    ].map(([l, v, c]) => `<div class="kpi-box ${c}"><small>${esc(l)}</small><strong>${esc(v)}</strong></div>`).join("");
    renderBars("chart-by-type", ov.by_type, "");
    renderBars("chart-by-status", ov.by_status, "ok");
    renderBars("chart-by-agency", ov.by_agency, "ok");
    $("chart-shelters").innerHTML = (ov.facilities_summary || []).map((s) => `<div class="bar-row"><div class="bar-head"><span>${esc(s.name)}</span><strong>${s.occupied}/${s.capacity}</strong></div><div class="bar-track"><div class="bar-fill ${s.occupancy_pct >= 85 ? "danger" : (s.occupancy_pct >= 65 ? "warn" : "ok")}" style="width:${Math.min(100, s.occupancy_pct)}%"></div></div></div>`).join("");
    $("a-recent-audit").innerHTML = (ov.recent_audit && ov.recent_audit.length)
      ? `<table><thead><tr><th>Time</th><th>Officer</th><th>Action</th><th>Reference</th><th>Details</th></tr></thead><tbody>${ov.recent_audit.map((a) => `<tr><td>${esc(a.created_at)}</td><td><strong>${esc(a.actor)}</strong></td><td>${esc(a.action)}</td><td>${esc(a.target)}</td><td>${esc(a.details)}</td></tr>`).join("")}</tbody></table>`
      : '<p class="small muted">No activity logged yet.</p>';
  }

  function populateAdminSelects() {
    if (!mapData) return;
    const locOpts = mapData.locations.map((l) => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
    ["rt-from", "rt-to"].forEach((id) => { const el = $(id), prev = el.value; el.innerHTML = locOpts; if (prev && mapData.locations.includes(prev)) el.value = prev; });
    if ($("rt-to").options.length > 1 && !$("rt-to").dataset.init) { $("rt-to").selectedIndex = Math.min(4, $("rt-to").options.length - 1); $("rt-to").dataset.init = "1"; }
    $("al-target").innerHTML = '<option value="All Areas">All Areas</option>' + locOpts;
    const active = adminDisasters.filter((d) => !["Resolved", "Rejected"].includes(d.status));
    const disOpts = active.length ? active.map((d) => `<option value="${d.id}">${esc(d.tracking_code)} — ${esc(d.type)} (${esc(d.location)})</option>`).join("") : '<option value="">No active cases</option>';
    ["a-dis", "a-res-dis", "rp-dis"].forEach((id) => { const el = $(id), prev = el.value; el.innerHTML = disOpts; if (prev) el.value = prev; });
    const avail = mapData.volunteers.filter((v) => v.is_available);
    $("a-vol").innerHTML = avail.length ? avail.map((v) => `<option value="${esc(v.id)}">${esc(v.id)} — ${esc(v.group)} (${esc(v.location)})</option>`).join("") : '<option value="">No available units</option>';
    $("a-road").innerHTML = mapData.graph.edges.map((e) => `<option value="${esc(e.from)}||${esc(e.to)}">${esc(e.road_name ? e.road_name + " — " : "")}${esc(e.from)} – ${esc(e.to)} (${e.weight} km)${e.blocked ? " [CLOSED]" : ""}</option>`).join("");
  }

  function renderIncidentQueue() {
    const box = $("a-disaster-list");
    if (!adminDisasters.length) { box.innerHTML = '<div class="card muted">No emergency reports have been filed yet. New citizen submissions will appear here automatically.</div>'; return; }
    const evAll = [];
    box.innerHTML = adminDisasters.map((d) => {
      (d.evidence || []).forEach((e) => evAll.push(e));
      const cls = d.status === "Resolved" ? "done" : (d.status === "Rejected" ? "rej" : (d.is_emergency ? "crit" : ""));
      const stCls = d.status === "Resolved" ? "b-ok" : (d.status === "Rejected" ? "b-crit" : (d.status === "Pending" ? "b-warn" : "b-info"));
      const closed = ["Resolved", "Rejected"].includes(d.status);
      const sla = !closed ? (d.sla_breached ? `<span class="badge b-crit">Overdue ${Math.abs(d.sla_remaining_min)}m</span>` : `<span class="badge b-ok">${d.sla_remaining_min}m remaining</span>`) : "";
      return `<div class="case-card ${cls}">
        <div class="row-between">
          <div><strong>${esc(d.tracking_code)} — ${esc(d.type)} · ${esc(d.location)}</strong> <span class="badge ${stCls}">${esc(d.status)}</span> <span class="badge b-info">Priority ${d.severity}/10</span> ${sla}
            <div class="tiny muted mt-4">Reported by ${esc(d.reported_by)} · ${esc(d.timestamp)} · Affected: ${d.people_affected}</div></div>
          <div class="row-gap">
            ${d.status === "Pending" ? `<button type="button" class="btn btn-primary btn-xs" data-a-verify="${d.id}">Verify</button>` : ""}
            ${!closed ? `<button type="button" class="btn btn-secondary btn-xs" data-a-reject="${d.id}">Dismiss</button>` : ""}
            <button type="button" class="btn btn-danger btn-xs" data-a-del="${d.id}">Delete</button>
          </div>
        </div>
        ${renderSteps(d.status)}<p class="small mt-8">${esc(d.description)}</p>${renderPhotos(d.evidence)}
        <div class="case-meta">
          <span>Supplies: <strong>${esc(d.supplies_needed || "None specified")}</strong></span>
          <span>Units Assigned: <strong>${d.assigned_count} / ${d.volunteers_needed}</strong> ${(d.assigned_volunteers || []).map((v) => `<button type="button" class="btn btn-secondary btn-xs" data-a-recall="${d.id}||${esc(v)}">Recall ${esc(v)}</button>`).join(" ")}</span>
        </div>
        ${d.rejection_reason ? `<div class="tiny muted mt-8"><strong>Dismissal Reason:</strong> ${esc(d.rejection_reason)}</div>` : ""}
        ${d.closure_notes ? `<div class="tiny muted mt-8"><strong>Resolution Summary:</strong> ${esc(d.closure_notes)}</div>` : ""}
      </div>`;
    }).join("");
    bindThumbs(box, evAll);
    box.querySelectorAll("[data-a-verify]").forEach((b) => b.addEventListener("click", async () => { await api("/api/verify", { method: "POST", body: JSON.stringify({ disaster_id: Number(b.getAttribute("data-a-verify")) }) }); loadAdminAll(); }));
    box.querySelectorAll("[data-a-reject]").forEach((b) => b.addEventListener("click", async () => {
      const reason = prompt("Reason for dismissing this report (e.g., Duplicate report / Unverifiable):", "");
      if (!reason) return;
      const r = await api("/api/reject", { method: "POST", body: JSON.stringify({ disaster_id: Number(b.getAttribute("data-a-reject")), reason }) });
      if (!r.ok) alert(r.data.error || "Could not dismiss.");
      loadAdminAll();
    }));
    box.querySelectorAll("[data-a-del]").forEach((b) => b.addEventListener("click", async () => { if (!confirm("Permanently remove this case and its photos?")) return; await api("/api/delete-disaster", { method: "POST", body: JSON.stringify({ disaster_id: Number(b.getAttribute("data-a-del")) }) }); loadAdminAll(); }));
    box.querySelectorAll("[data-a-recall]").forEach((b) => b.addEventListener("click", async () => { const [did, vid] = b.getAttribute("data-a-recall").split("||"); await api("/api/unassign", { method: "POST", body: JSON.stringify({ disaster_id: Number(did), volunteer_id: vid }) }); loadAdminAll(); }));
  }

  // ---- Real Curved Street Maps ----
  function makeMap(elId) {
    const center = (mapData && mapData.center) ? [mapData.center.lat, mapData.center.lon] : [30.3243, 78.0419];
    const m = L.map(elId).setView(center, (mapData && mapData.zoom) || (cfg && cfg.default_map_zoom) || 12);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: "© OpenStreetMap contributors", maxZoom: 18 }).addTo(m);
    return m;
  }
  function ensureMainMap() { if (!mainMap) mainMap = makeMap("main-map"); }
  function ensurePlannerMap() { if (!plannerMap) plannerMap = makeMap("planner-map"); }

  async function renderMainMap() {
    if (!mainMap || !mapData) return;
    mainLayers.forEach((l) => mainMap.removeLayer(l)); mainLayers = [];
    const singleSet = new Set((mapData.graph.critical_roads || []).map((b) => [b.from, b.to].sort().join("||")));
    const showSingle = $("chk-single").checked;
    mapData.graph.edges.forEach((e) => {
      const isSingle = showSingle && singleSet.has([e.from, e.to].sort().join("||")) && !e.blocked;
      const pts = e.geometry && e.geometry.length >= 2 ? e.geometry : [];
      if (!pts.length) return;
      const ln = L.polyline(pts, {
        color: e.blocked ? "#b91c1c" : (isSingle ? "#b45309" : "#64748b"),
        weight: e.blocked ? 4.5 : (isSingle ? 4.5 : 2.8),
        dashArray: e.blocked ? "7,6" : null,
        opacity: 0.85,
      }).addTo(mainMap);
      ln.bindTooltip(`${e.road_name || (e.from + " – " + e.to)}: ${e.weight} km (~${e.typical_min} min)${e.blocked ? " [CLOSED]" : (isSingle ? " [NO DETOUR]" : "")}`);
      ln.on("click", async () => {
        if (e.blocked) await api("/api/unblock-road", { method: "POST", body: JSON.stringify({ from: e.from, to: e.to }) });
        else {
          const reason = prompt(`Mark "${e.road_name || e.from + " – " + e.to}" closed. Enter reason:`, "Road hazard / obstruction");
          if (!reason) return;
          await api("/api/block-road", { method: "POST", body: JSON.stringify({ from: e.from, to: e.to, reason }) });
        }
        loadAdminAll();
      });
      mainLayers.push(ln);
    });
    if ($("chk-essential").checked) {
      const { ok, data } = await api("/api/essential-corridors");
      if (ok && data.corridors) data.corridors.forEach((c) => mainLayers.push(L.polyline(c.geometry, { color: "#047857", weight: 5, opacity: 0.9 }).addTo(mainMap)));
    }
    if ($("chk-shelters").checked) (mapData.shelters || []).forEach((s) => mainLayers.push(L.circleMarker([s.lat, s.lon], { radius: 7, color: "#fff", fillColor: "#047857", fillOpacity: 0.95, weight: 2 }).bindPopup(`<strong>${esc(s.name)}</strong><br>${esc(s.kind)} · ${s.available_beds}/${s.capacity} open<br>${esc(s.contact_phone)}`).addTo(mainMap)));
    mapData.graph.nodes.forEach((n) => mainLayers.push(L.circleMarker([n.lat, n.lon], { radius: 4, color: "#0f294a", fillColor: "#fff", fillOpacity: 1, weight: 2 }).bindTooltip(n.id, { permanent: true, direction: "top", offset: [0, -6], className: "node-label" }).addTo(mainMap)));
    mapData.disasters.forEach((d) => mainLayers.push(L.circleMarker([d.lat, d.lon], { radius: 10, color: "#fff", fillColor: "#b91c1c", fillOpacity: 0.95, weight: 2 }).bindPopup(`<strong>${esc(d.tracking_code)}</strong><br>${esc(d.type)} · Priority ${d.severity}/10`).addTo(mainMap)));
    mapData.volunteers.forEach((v, idx) => { const j = (idx % 4 - 1.5) * 0.0014; mainLayers.push(L.circleMarker([v.lat + j, v.lon - j], { radius: 6, color: "#fff", fillColor: v.is_available ? "#1a56db" : "#b45309", fillOpacity: 0.95, weight: 1.5 }).bindPopup(`<strong>${esc(v.name)}</strong> (${esc(v.group)})`).addTo(mainMap)); });
  }

  function drawPlannerGeoms(list, color, dash) {
    ensurePlannerMap(); plannerLayers.forEach((l) => plannerMap.removeLayer(l)); plannerLayers = [];
    if (mapData) mapData.graph.edges.forEach((e) => { if (e.geometry && e.geometry.length >= 2) plannerLayers.push(L.polyline(e.geometry, { color: e.blocked ? "#b91c1c" : "#cbd5e1", weight: 2.2, dashArray: e.blocked ? "5,5" : null }).addTo(plannerMap)); });
    const bounds = [];
    list.forEach((geom) => { if (geom && geom.length >= 2) { const ln = L.polyline(geom, { color, weight: 5, dashArray: dash || null, opacity: 0.92 }).addTo(plannerMap); plannerLayers.push(ln); bounds.push(ln.getBounds()); } });
    if (mapData) mapData.graph.nodes.forEach((n) => plannerLayers.push(L.circleMarker([n.lat, n.lon], { radius: 3.5, color: "#334155", fillColor: "#fff", fillOpacity: 1, weight: 1.5 }).bindTooltip(n.id, { direction: "top" }).addTo(plannerMap)));
    if (bounds.length) { const b = bounds.reduce((acc, cur) => acc.extend(cur), bounds[0]); plannerMap.fitBounds(b, { padding: [30, 30] }); }
  }

  // ---- Operations & Planner Actions ----
  $("a-refresh-all").addEventListener("click", loadAdminAll);
  $("a-refresh-map").addEventListener("click", loadAdminAll);
  $("a-dis").addEventListener("change", loadDispatchSupport);
  $("btn-refresh-ds").addEventListener("click", loadDispatchSupport);
  $("chk-essential").addEventListener("change", renderMainMap);
  $("chk-single").addEventListener("change", renderMainMap);
  $("chk-shelters").addEventListener("change", renderMainMap);
  $("a-refresh-audit").addEventListener("click", loadActivityLog);

  $("btn-smart-assign").addEventListener("click", async () => { const did = Number($("a-dis").value); if (!did) return; const r = await api("/api/auto-assign", { method: "POST", body: JSON.stringify({ disaster_id: did, deployment_message: $("a-msg").value }) }); msg("a-assign-msg", r.data.message || r.data.error, r.ok); loadAdminAll(); });
  $("btn-manual-assign").addEventListener("click", async () => { const did = Number($("a-dis").value), vid = $("a-vol").value; if (!did || !vid) return; const r = await api("/api/assign", { method: "POST", body: JSON.stringify({ disaster_id: did, volunteer_id: vid, deployment_message: $("a-msg").value }) }); msg("a-assign-msg", r.data.message || r.data.error, r.ok); loadAdminAll(); });
  $("btn-resolve").addEventListener("click", async () => { const did = Number($("a-res-dis").value); if (!did) return; const r = await api("/api/resolve", { method: "POST", body: JSON.stringify({ disaster_id: did, closure_notes: $("a-closure-notes").value }) }); msg("a-res-msg", r.data.message || r.data.error, r.ok); $("a-closure-notes").value = ""; loadAdminAll(); });

  $("btn-plan-route").addEventListener("click", async () => {
    const { ok, data } = await api("/api/plan-route", { method: "POST", body: JSON.stringify({ from: $("rt-from").value, to: $("rt-to").value }) });
    if (!ok || data.error) { $("rt-out").innerHTML = `<div class="callout callout-warn">${esc(data.error || "Could not calculate route.")}</div>`; return; }
    $("rt-out").innerHTML = `<div class="callout callout-ok mb-10"><strong>${data.distance_km} km</strong> · Estimated drive time <strong>${data.eta_minutes} min</strong></div>
      <table><thead><tr><th>Step</th><th>Road</th><th style="white-space:nowrap;">Distance</th><th style="white-space:nowrap;">Est.</th></tr></thead><tbody>${(data.directions || []).map((s) => `<tr><td>${esc(s.from)} → ${esc(s.to)}</td><td>${esc(s.road_name)}</td><td style="white-space:nowrap;">${s.distance_km} km</td><td style="white-space:nowrap;">${s.typical_min} min</td></tr>`).join("")}</tbody></table>`;
    drawPlannerGeoms([data.geometry], "#1a56db");
  });

  $("btn-plan-res").addEventListener("click", async () => {
    const did = Number($("rp-dis").value); if (!did) { $("rp-out").textContent = "No active incident available yet."; return; }
    const budget = $("rp-budget").value ? Number($("rp-budget").value) : null;
    const { ok, data } = await api("/api/plan-resources", { method: "POST", body: JSON.stringify({ disaster_id: did, budget }) });
    if (!ok || data.error) { $("rp-out").innerHTML = `<div class="callout callout-warn">${esc(data.error || "Unavailable.")}</div>`; return; }
    const units = data.recommended_units || [];
    const sup = data.recommended_supplies;
    const bPct = Math.min(100, Math.round((data.budget_used / Math.max(1, data.budget_limit)) * 100));
    const loadPct = sup ? Math.min(100, Math.round((sup.total_weight / Math.max(1, sup.capacity)) * 100)) : 0;
    const maxCost = Math.max(...units.map((u) => Number(u.cost_units)), 1);
    $("rp-out").innerHTML = `
      <div class="two-col">
        <div>
          <div class="bar-row"><div class="bar-head"><span><strong>Dispatch Budget Used</strong></span><strong>${data.budget_used} / ${data.budget_limit} units (${bPct}%)</strong></div><div class="bar-track"><div class="bar-fill ${bPct > 90 ? "warn" : "ok"}" style="width:${bPct}%"></div></div></div>
          ${sup ? `<div class="bar-row mt-8"><div class="bar-head"><span><strong>Relief Vehicle Load</strong></span><strong>${sup.total_weight} / ${sup.capacity} units (${loadPct}%)</strong></div><div class="bar-track"><div class="bar-fill" style="width:${loadPct}%"></div></div></div>` : ""}
          <div class="small mt-8"><strong>Readiness Score:</strong> ${data.readiness_score} (from ${data.available_units_checked} available agency unit(s))</div>
          ${sup && sup.selected_supplies && sup.selected_supplies.length ? `<div class="small mt-4"><strong>Recommended Supplies:</strong> ${esc(sup.selected_supplies.join(", "))}</div>` : ""}
          ${sup && sup.unrecognized_items && sup.unrecognized_items.length ? `<div class="callout callout-warn tiny mt-8">Ignored invalid / non-catalog supply entries: <strong>${esc(sup.unrecognized_items.join(", "))}</strong></div>` : ""}
        </div>
        <div>
          <div class="small mb-10"><strong>Recommended Response Agencies (${units.length})</strong></div>
          ${units.length ? units.map((u) => `<div class="bar-row"><div class="bar-head"><span><strong>${esc(u.name)}</strong> ${u.specialty_match ? '<span class="badge b-ok">MATCH</span>' : ""}</span><span>${u.cost_units} units</span></div><div class="bar-track"><div class="bar-fill ${u.specialty_match ? "ok" : ""}" style="width:${Math.round((u.cost_units / maxCost) * 100)}%"></div></div><div class="tiny muted">${esc(u.specialty)} · ${esc(u.area)}</div></div>`).join("") : '<p class="small muted">No units fit inside that budget limit — try increasing the budget override.</p>'}
        </div>
      </div>`;
  });

  $("btn-net-status").addEventListener("click", async () => {
    const { data } = await api("/api/network-status");
    $("ns-out").innerHTML = `<div class="callout ${data.all_areas_reachable ? "callout-ok" : "callout-warn"} mb-10">${data.all_areas_reachable ? "All Dehradun areas are currently reachable." : data.connected_zones + " disconnected zone(s) detected."} Open roads: <strong>${data.roads_open}</strong> · Closed: <strong>${data.roads_closed}</strong></div>
      <div class="small"><strong>Roads without alternate detour (${(data.single_access_roads || []).length}):</strong> ${(data.single_access_roads || []).length ? data.single_access_roads.map((r) => `${esc(r.road_name || r.from + " – " + r.to)}`).join(", ") : "None — alternate detours exist everywhere."}</div>`;
    if (data.single_access_roads && data.single_access_roads.length && mapData) {
      const lookup = new Map(mapData.graph.edges.map((e) => [[e.from, e.to].sort().join("||"), e.geometry]));
      drawPlannerGeoms(data.single_access_roads.map((r) => lookup.get([r.from, r.to].sort().join("||"))).filter(Boolean), "#b45309", "6,5");
    }
  });

  $("btn-ess-corr").addEventListener("click", async () => {
    const { data } = await api("/api/essential-corridors");
    $("ec-out").innerHTML = `<div class="callout callout-ok mb-10"><strong>${data.corridor_count}</strong> essential corridors (<strong>${data.essential_km} km</strong>) keep all areas connected out of ${data.total_open_km} km open.</div>
      <div class="small">${(data.corridors || []).map((c) => `${esc(c.road_name || c.from + " – " + c.to)} (${c.weight} km)`).join("<br>")}</div>`;
    drawPlannerGeoms((data.corridors || []).map((c) => c.geometry), "#047857");
  });

  $("a-alert-form").addEventListener("submit", async (e) => { e.preventDefault(); const r = await api("/api/alerts", { method: "POST", body: JSON.stringify({ title: $("al-title").value, severity: $("al-sev").value, target_location: $("al-target").value, message: $("al-msg").value }) }); msg("al-out-msg", r.data.message || r.data.error, r.ok); if (r.ok) { $("a-alert-form").reset(); loadAdminAll(); } });
  $("btn-block-road").addEventListener("click", async () => { const [a, b] = $("a-road").value.split("||"); const r = await api("/api/block-road", { method: "POST", body: JSON.stringify({ from: a, to: b, reason: $("a-road-reason").value || "Road closed" }) }); msg("a-road-msg", r.data.message || r.data.error, r.ok); loadAdminAll(); });
  $("btn-unblock-road").addEventListener("click", async () => { const [a, b] = $("a-road").value.split("||"); const r = await api("/api/unblock-road", { method: "POST", body: JSON.stringify({ from: a, to: b }) }); msg("a-road-msg", r.data.message || r.data.error, r.ok); loadAdminAll(); });

  function renderAdminAlerts(alerts) {
    $("a-alert-list").innerHTML = alerts.length
      ? alerts.map((a) => `<div class="case-card ${a.is_active ? (a.severity === "Critical" ? "crit" : "") : "done"}" style="padding:10px;"><div class="row-between"><div><strong>${esc(a.title)}</strong> <span class="badge ${a.is_active ? "b-ok" : "b-warn"}">${a.is_active ? "Live" : "Archived"}</span></div><button type="button" class="btn btn-secondary btn-xs" data-toggle-alert="${a.id}">${a.is_active ? "Archive" : "Publish"}</button></div><div class="tiny muted">${esc(a.severity)} · ${esc(a.target_location)} · ${esc(a.created_at)}</div></div>`).join("")
      : '<p class="small muted">No advisories published yet.</p>';
    $("a-alert-list").querySelectorAll("[data-toggle-alert]").forEach((b) => b.addEventListener("click", async () => { await api(`/api/alerts/${b.getAttribute("data-toggle-alert")}/toggle`, { method: "POST" }); loadAdminAll(); }));
  }

  function renderShelterMgr(list) {
    $("a-shelter-mgr").innerHTML = list.map((s) => `<div class="case-card" style="padding:10px;"><div class="row-between"><strong>${esc(s.name)}</strong><span class="tiny muted">Cap ${s.capacity}</span></div><div class="row-gap mt-8"><input type="number" min="0" max="${s.capacity}" value="${s.occupied}" data-sh-occ="${s.id}" style="width:90px;"><select data-sh-st="${s.id}" style="width:105px;"><option${s.status === "Open" ? " selected" : ""}>Open</option><option${s.status === "Full" ? " selected" : ""}>Full</option><option${s.status === "Closed" ? " selected" : ""}>Closed</option></select><button type="button" class="btn btn-secondary btn-xs" data-sh-save="${s.id}">Save</button></div></div>`).join("");
    $("a-shelter-mgr").querySelectorAll("[data-sh-save]").forEach((b) => b.addEventListener("click", async () => {
      const id = b.getAttribute("data-sh-save");
      await api(`/api/shelters/${id}/update`, { method: "POST", body: JSON.stringify({ occupied: Number(document.querySelector(`[data-sh-occ="${id}"]`).value), status: document.querySelector(`[data-sh-st="${id}"]`).value }) });
      loadAdminAll();
    }));
  }

  // ---- Units & Directory ----
  async function loadDirectory() {
    const { ok, data } = await api("/api/admin/directory"); if (!ok) return;
    const locOpts = data.locations.map((l) => `<option value="${esc(l.name)}">${esc(l.name)}</option>`).join("");
    $("mv-loc").innerHTML = locOpts; $("ms-loc").innerHTML = locOpts;
    $("mv-grp").innerHTML = data.skill_groups.map((g) => `<option value="${esc(g.name)}">${esc(g.name)}</option>`).join("");
    $("a-roster-heading").textContent = `Official Rescue Agencies & Units (${data.volunteers.length})`;
    $("a-vol-roster").innerHTML = data.volunteers.length
      ? data.volunteers.map((v) => `<div class="unit-card ${v.is_available ? "" : "busy"}">
          <strong>${esc(v.name)}</strong>
          <div class="tiny muted">${esc(v.agency_type)} · ${esc(v.location)}</div>
          ${v.phone ? `<div class="tiny mt-4">Tel: <strong>${esc(v.phone)}</strong></div>` : ""}
          <div class="row-between mt-8">
            ${v.is_available ? '<span class="badge b-ok">Available</span>' : `<span class="badge b-warn">${esc(v.mission_stage)}</span>`}
            <button type="button" class="btn btn-secondary btn-xs" data-set-pw="${esc(v.id)}">Set Login</button>
          </div>
        </div>`).join("")
      : '<p class="small muted">No field response units registered yet.</p>';
    $("a-vol-roster").querySelectorAll("[data-set-pw]").forEach((btn) => btn.addEventListener("click", async () => {
      const vid = btn.getAttribute("data-set-pw");
      const pw = prompt(`Set field-unit login password for "${vid}" (min ${cfg ? cfg.min_password_len : 8} characters):`, "");
      if (!pw) return;
      const r = await api(`/api/admin/responders/${encodeURIComponent(vid)}/password`, { method: "POST", body: JSON.stringify({ password: pw }) });
      alert(r.data.message || r.data.error);
    }));
    $("m-settings-table").innerHTML = `<table><thead><tr><th>Setting</th><th>Value</th><th>Description</th></tr></thead><tbody>${data.settings.map((s) => `<tr><td><strong>${esc(s.key.replace(/_/g, " "))}</strong></td><td><input data-setting-key="${esc(s.key)}" value="${esc(s.value)}" style="min-width:190px;"></td><td class="small muted">${esc(s.description)}</td></tr>`).join("")}</tbody></table>`;
  }
  $("m-vol-form").addEventListener("submit", async (e) => { e.preventDefault(); const r = await api("/api/admin/responders", { method: "POST", body: JSON.stringify({ id: $("mv-id").value, name: $("mv-name").value, skill_group: $("mv-grp").value, location: $("mv-loc").value, phone: $("mv-phone").value, password: $("mv-pw").value }) }); msg("mv-msg", r.data.message || r.data.error, r.ok); if (r.ok) { $("m-vol-form").reset(); loadDirectory(); loadAdminAll(); } });
  $("m-sh-form").addEventListener("submit", async (e) => { e.preventDefault(); const r = await api("/api/admin/shelters", { method: "POST", body: JSON.stringify({ name: $("ms-name").value, kind: $("ms-kind").value, location: $("ms-loc").value, capacity: Number($("ms-cap").value), address: $("ms-addr").value, contact_phone: $("ms-phone").value }) }); msg("ms-msg", r.data.message || r.data.error, r.ok); if (r.ok) { $("m-sh-form").reset(); loadDirectory(); loadAdminAll(); } });
  $("btn-save-settings").addEventListener("click", async () => { const payload = {}; document.querySelectorAll("[data-setting-key]").forEach((inp) => { payload[inp.getAttribute("data-setting-key")] = inp.value; }); const r = await api("/api/admin/settings", { method: "POST", body: JSON.stringify({ settings: payload }) }); msg("m-set-msg", r.data.message || r.data.error, r.ok); if (r.ok) { const c = await api("/api/config"); if (c.ok) applyConfig(c.data); } });

  async function loadActivityLog() {
    const { ok, data } = await api("/api/admin/audit-logs"); if (!ok) return;
    $("a-audit-table").innerHTML = data.length
      ? `<table><thead><tr><th>Time</th><th>Officer / User</th><th>Role</th><th>Action</th><th>Reference</th><th>Details</th><th>IP</th></tr></thead><tbody>${data.map((a) => `<tr><td>${esc(a.created_at)}</td><td><strong>${esc(a.actor)}</strong></td><td>${esc(a.actor_role)}</td><td>${esc(a.action)}</td><td>${esc(a.target)}</td><td>${esc(a.details)}</td><td>${esc(a.ip_address)}</td></tr>`).join("")}</tbody></table>`
      : '<p class="small muted">No activity recorded yet.</p>';
  }

  // ---- Boot ----
  const cRes = await api("/api/config");
  if (cRes.ok) applyConfig(cRes.data);
  if (cfg && cfg.needs_setup) {
    $("setup-view").classList.remove("hidden");
    return;
  }
  const me = await api("/api/me");
  if (me.ok && me.data.authenticated) showApp({ username: me.data.username, role: me.data.role, full_name: me.data.full_name });
  else { $("auth-view").classList.remove("hidden"); updateAuthUI(); }
})();
