/* =========================================================
   FreelanceHub — shared client code
   - API helper + login guard
   - sidebar / top bar shell
   - notification bell (live, via Socket.IO)
   - incoming video-call popup (works on every page)
   ========================================================= */
(function () {
  const TOKEN_KEY = "fh_token";
  const USER_KEY = "fh_user";

  const FH = (window.FH = {});

  /* ---------- tiny helpers ---------- */
  FH.$ = (sel, root = document) => root.querySelector(sel);
  FH.$$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  FH.esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  FH.money = (n) => (n ? "₹" + Number(n).toLocaleString("en-IN") : "Negotiable");
  FH.qs = (name) => new URLSearchParams(location.search).get(name);
  FH.chips = (csv) =>
    String(csv || "").split(",").map((s) => s.trim()).filter(Boolean)
      .map((s) => `<span class="chip">${FH.esc(s)}</span>`).join("");

  FH.ago = (ts) => {
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + " min ago";
    if (s < 86400) return Math.floor(s / 3600) + " h ago";
    if (s < 86400 * 7) return Math.floor(s / 86400) + " d ago";
    return new Date(ts * 1000).toLocaleDateString();
  };

  const COLORS = ["#1d4e89", "#2f855a", "#b7791f", "#9c4a3c", "#4a6572", "#6b5b95", "#2c7a7b", "#8a5a44"];
  FH.avatar = (name, cls = "") => {
    const n = String(name || "?").trim();
    let h = 0;
    for (const ch of n) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    return `<div class="avatar ${cls}" style="background:${COLORS[h % COLORS.length]}">${FH.esc(n.charAt(0).toUpperCase())}</div>`;
  };

  /* ---------- session ---------- */
  FH.token = () => localStorage.getItem(TOKEN_KEY);
  FH.user = () => {
    try { return JSON.parse(localStorage.getItem(USER_KEY) || "null"); } catch (e) { return null; }
  };
  FH.setSession = (token, user) => {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, JSON.stringify(user));
  };
  FH.clearSession = () => {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
  };
  FH.logout = async () => {
    try { await FH.api("/api/logout", { method: "POST" }); } catch (e) { /* ignore */ }
    FH.clearSession();
    location.href = "login.html";
  };

  /* ---------- API ---------- */
  FH.api = async (path, opts = {}) => {
    const headers = { "Content-Type": "application/json" };
    if (FH.token()) headers.Authorization = "Bearer " + FH.token();
    const res = await fetch(path, {
      method: opts.method || "GET",
      headers,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      keepalive: true,
    });
    let data = {};
    try { data = await res.json(); } catch (e) { /* non-json */ }
    if (res.status === 401 && FH.token()) {
      FH.clearSession();
      location.href = "login.html";
      throw new Error("Session expired");
    }
    if (!res.ok) throw new Error(data.error || "Something went wrong (" + res.status + ")");
    return data;
  };

  /* ---------- toast ---------- */
  FH.toast = (title, body = "", kind = "", onClick) => {
    let stack = FH.$(".toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "toast-stack";
      document.body.appendChild(stack);
    }
    const t = document.createElement("div");
    t.className = "toast " + kind;
    t.innerHTML = `<strong>${FH.esc(title)}</strong>${body ? FH.esc(body) : ""}`;
    if (onClick) t.addEventListener("click", onClick);
    stack.appendChild(t);
    setTimeout(() => t.remove(), 5200);
  };

  /* ---------- modal ---------- */
  FH.modal = (html, { onClose } = {}) => {
    const back = document.createElement("div");
    back.className = "modal-back";
    back.innerHTML = `<div class="modal">${html}</div>`;
    const close = () => { back.remove(); if (onClose) onClose(); };
    back.addEventListener("mousedown", (e) => { if (e.target === back) close(); });
    document.body.appendChild(back);
    const x = FH.$(".modal-close", back);
    if (x) x.addEventListener("click", close);
    return { el: FH.$(".modal", back), close };
  };

  /* ---------- live socket ---------- */
  FH.socket = null;
  FH.connectSocket = () => {
    if (FH.socket || typeof io === "undefined" || !FH.token()) return FH.socket;
    FH.socket = io({ auth: { token: FH.token() } });
    return FH.socket;
  };
  const listeners = {};
  FH.on = (evt, fn) => {
    (listeners[evt] = listeners[evt] || []).push(fn);
  };
  const fire = (evt, data) => (listeners[evt] || []).forEach((fn) => fn(data));

  /* ---------- notification styling ---------- */
  const NOTE_ICON = {
    new_project: ["plus", "blue"],
    request_received: ["myrequests", ""],
    request_accepted: ["check", "green"],
    request_rejected: ["x", "red"],
    invite: ["star", ""],
    task_update: ["check", "green"],
    file_update: ["clip", "blue"],
    risk_alert: ["alert", "red"],
  };

  /* ---------- sidebar navigation ---------- */
  const svg = (d, z = 19) => `<svg viewBox="0 0 24 24" width="${z}" height="${z}" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
  const ICON = {
    dashboard: svg('<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>'),
    work: svg('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M8 13l2.5 2.5L16 10"/>'),
    chat: svg('<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>'),
    browse: svg('<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>'),
    post: svg('<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>'),
    myprojects: svg('<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>'),
    myrequests: svg('<path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4z"/>'),
    ai: svg('<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>'),
    profile: svg('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),
    resume: svg('<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>'),
    logout: svg('<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5M21 12H9"/>'),
    bell: svg('<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/>'),
    video: svg('<rect x="2" y="6" width="14" height="12" rx="2"/><path d="M22 8l-6 4 6 4z"/>'),
    mic: svg('<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/>'),
    screen: svg('<rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>'),
    phone: svg('<path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.5 2.1L8.1 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.7 2z"/>'),
    expand: svg('<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>'),
    smile: svg('<circle cx="12" cy="12" r="9"/><path d="M8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01"/>'),
    clip: svg('<path d="M21 11l-9.2 9.2a5.5 5.5 0 0 1-7.8-7.8L13 3.5a3.7 3.7 0 0 1 5.2 5.2l-9 9a1.8 1.8 0 0 1-2.6-2.6l8.2-8.2"/>'),
    check: svg('<path d="M5 12l5 5 9-10"/>'),
    x: svg('<path d="M6 6l12 12M18 6L6 18"/>'),
    alert: svg('<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18h.01"/>'),
    star: svg('<path d="M12 3l2.8 6 6.2.7-4.6 4.3 1.3 6.3L12 17l-5.7 3.3 1.3-6.3L3 9.7 9.2 9z"/>'),
    download: svg('<path d="M12 3v12M7 11l5 5 5-5M4 21h16"/>'),
    file: svg('<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>'),
    plus: svg('<path d="M12 5v14M5 12h14"/>'),
  };
  FH.icon = (n, z) => (ICON[n] || "").replace(/width="19" height="19"/, `width="${z || 19}" height="${z || 19}"`);
  const NAV_GROUPS = [
    ["WORKSPACE", [
      { id: "dashboard", label: "Dashboard", href: "dashboard.html" },
      { id: "work", label: "Active Work", href: "active-work.html", badge: "activeWork" },
      { id: "chat", label: "Chat", href: "chat.html", badge: "unreadChats" },
    ]],
    ["MARKETPLACE", [
      { id: "browse", label: "Find Work", href: "browse.html" },
      { id: "post", label: "Post a Project", href: "post-project.html" },
      { id: "myprojects", label: "My Projects", href: "my-projects.html", badge: "pendingRequests" },
      { id: "myrequests", label: "My Requests", href: "my-requests.html" },
    ]],
    ["SMART TOOLS", [{ id: "ai", label: "AI Tools", href: "ai-tools.html" }]],
    ["ACCOUNT", [
      { id: "resume", label: "Resume & Portfolio", href: "resume.html" },
      { id: "profile", label: "My Profile", href: "profile.html" },
    ]],
  ];
  const navHTML = (items, active) =>
    items.map((i) => `
      <a href="${i.href}" class="${i.id === active ? "active" : ""}" data-nav="${i.id}">
        <span class="ni">${ICON[i.id]}</span><span class="nl">${i.label}</span>
        ${i.tag ? `<span class="tag">${i.tag}</span>` : ""}
        ${i.badge ? `<span class="count" data-badge="${i.badge}" hidden>0</span>` : ""}
      </a>`).join("");
  const sidebarNav = (active) => NAV_GROUPS.map(([label, items]) =>
    `<div class="nav-label">${label}</div><nav class="nav">${navHTML(items, active)}</nav>`).join("");

  /* ---------- page shell ---------- */
  // FH.page({ nav: "browse", title: "Find Work", flush: false }, async (content) => { ... })
  FH.page = async (opts, render) => {
    if (!FH.token()) { location.href = "login.html"; return; }
    let me = FH.user();
    try {
      me = (await FH.api("/api/me")).user;
      localStorage.setItem(USER_KEY, JSON.stringify(me));
    } catch (e) { return; }

    document.body.innerHTML = `
      <aside class="sidebar" id="sidebar">
        <a href="dashboard.html" class="logo"><span class="logo-mark"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"><circle cx="9" cy="12" r="5.2"/><circle cx="15" cy="12" r="5.2"/></svg></span><span>Freelance<b>Hub</b></span></a>
        <div class="side-scroll">${sidebarNav(opts.nav)}</div>
        <div class="side-user">
          ${FH.avatar(me.name)}
          <div class="who"><strong>${FH.esc(me.name)}</strong><small>${FH.esc(me.email)}</small></div>
          <button class="logout" id="logoutBtn" title="Log out">${ICON.logout}</button>
        </div>
      </aside>
      <div class="main">
        <header class="topbar">
          <button class="menu-btn" id="menuBtn" aria-label="Menu">☰</button>
          <h1>${FH.esc(opts.title || "")}</h1>
          <div class="top-right">
            <div class="bell-wrap">
              <button class="bell" id="bell" aria-label="Notifications">${ICON.bell}<span class="dot" id="bellDot" hidden>0</span></button>
              <div class="bell-panel" id="bellPanel" hidden>
                <div class="bp-head"><strong>Notifications</strong><button class="link-btn" id="markAll">Mark all as read</button></div>
                <div class="bp-tabs">
                  <button class="bp-tab on" data-tab="all">All</button>
                  <button class="bp-tab" data-tab="new_project">New projects</button>
                  <button class="bp-tab" data-tab="requests">Requests</button>
                </div>
                <div class="bp-list" id="bellList"></div>
                <a class="bp-foot" href="notifications.html">View all notifications</a>
              </div>
            </div>
          </div>
        </header>
        <main class="content ${opts.flush ? "flush" : ""}" id="content"></main>
      </div>`;

    FH.$("#logoutBtn").addEventListener("click", FH.logout);
    FH.$("#menuBtn").addEventListener("click", () => FH.$("#sidebar").classList.toggle("open"));
    setupBell();
    FH.connectSocket();
    setupLiveEvents();
    refreshBadges();

    try {
      await render(FH.$("#content"), me);
    } catch (e) {
      FH.$("#content").innerHTML = `<div class="form-error">${FH.esc(e.message)}</div>`;
    }
  };

  /* ---------- sidebar badges ---------- */
  async function refreshBadges() {
    try {
      const [dash, unread] = await Promise.all([FH.api("/api/dashboard"), FH.api("/api/unread-count")]);
      setBadge("pendingRequests", dash.stats.requests_received);
      setBadge("unreadChats", unread.messages);
      FH.api("/api/workspaces").then((w) => setBadge("activeWork", w.workspaces.filter((x) => x.insights.risk_level === "high").length)).catch(() => {});
    } catch (e) { /* ignore */ }
  }
  FH.refreshBadges = refreshBadges;
  function setBadge(name, n) {
    const el = FH.$(`[data-badge="${name}"]`);
    if (!el) return;
    el.textContent = n > 99 ? "99+" : n;
    el.hidden = !n;
  }

  /* ---------- bell ---------- */
  let notes = [];
  let unread = 0;
  let tab = "all";

  function noteHTML(n) {
    const [icon, color] = NOTE_ICON[n.type] || ["bell", ""];
    return `<a class="note ${n.is_read ? "" : "unread"}" data-id="${n.id}" href="${FH.esc(n.link || "#")}">
      <div class="nico ${color}">${FH.icon(icon, 17)}</div>
      <div><strong>${FH.esc(n.title)}</strong>${n.body ? `<span>${FH.esc(n.body)}</span>` : ""}<time>${FH.ago(n.created_at)}</time></div>
    </a>`;
  }
  FH.noteHTML = noteHTML;

  function renderBell() {
    const dot = FH.$("#bellDot");
    if (!dot) return;
    dot.textContent = unread > 99 ? "99+" : unread;
    dot.hidden = !unread;
    const list = FH.$("#bellList");
    const shown = notes.filter((n) =>
      tab === "all" ? true : tab === "requests" ? n.type.startsWith("request") : n.type === tab);
    list.innerHTML = shown.length
      ? shown.slice(0, 30).map(noteHTML).join("")
      : `<div class="empty">${tab === "new_project" ? "No new projects yet" : "You're all caught up"}</div>`;
  }

  async function loadNotes() {
    try {
      const d = await FH.api("/api/notifications");
      notes = d.notifications;
      unread = d.unread;
      renderBell();
    } catch (e) { /* ignore */ }
  }

  function setupBell() {
    const panel = FH.$("#bellPanel");
    FH.$("#bell").addEventListener("click", (e) => {
      e.stopPropagation();
      panel.hidden = !panel.hidden;
      if (!panel.hidden) loadNotes();
    });
    document.addEventListener("click", (e) => { if (!panel.contains(e.target)) panel.hidden = true; });
    FH.$("#markAll").addEventListener("click", async () => {
      await FH.api("/api/notifications/read", { method: "POST", body: {} });
      notes.forEach((n) => (n.is_read = 1));
      unread = 0;
      renderBell();
    });
    FH.$$(".bp-tab").forEach((b) => b.addEventListener("click", () => {
      tab = b.dataset.tab;
      FH.$$(".bp-tab").forEach((x) => x.classList.toggle("on", x === b));
      renderBell();
    }));
    FH.$("#bellList").addEventListener("click", async (e) => {
      const a = e.target.closest(".note");
      if (!a) return;
      const id = Number(a.dataset.id);
      const n = notes.find((x) => x.id === id);
      if (n && !n.is_read) {
        n.is_read = 1; unread = Math.max(0, unread - 1);
        FH.api("/api/notifications/read", { method: "POST", body: { ids: [id] } }).catch(() => {});
      }
    });
    loadNotes();
  }

  /* ---------- live events ---------- */
  function setupLiveEvents() {
    const s = FH.socket;
    if (!s) return;

    s.on("notification", (n) => {
      notes.unshift(n);
      unread += 1;
      renderBell();
      const bell = FH.$("#bell");
      if (bell) { bell.classList.remove("ring"); void bell.offsetWidth; bell.classList.add("ring"); }
      FH.toast(n.title, n.body, "", () => { location.href = n.link || "notifications.html"; });
      refreshBadges();
      fire("notification", n);
    });

    s.on("message", (m) => {
      refreshBadges();
      fire("message", m);
    });
    s.on("messages-read", (d) => fire("messages-read", d));
    s.on("workspace-update", (d) => fire("workspace-update", d));

    // ----- incoming video call -----
    let ringModal = null;
    let ringTimer = null;
    const stopRing = () => {
      if (ringTimer) clearInterval(ringTimer);
      ringTimer = null;
      if (ringModal) { ringModal.close(); ringModal = null; }
    };
    const beep = () => {
      try {
        const ctx = (FH._audio = FH._audio || new (window.AudioContext || window.webkitAudioContext)());
        const o = ctx.createOscillator(), g = ctx.createGain();
        o.frequency.value = 520; g.gain.value = 0.06;
        o.connect(g); g.connect(ctx.destination);
        o.start(); o.stop(ctx.currentTime + 0.25);
      } catch (e) { /* autoplay blocked */ }
    };
    s.on("incoming-call", ({ from, room }) => {
      if (location.pathname.endsWith("call.html")) return;
      stopRing();
      ringModal = FH.modal(`
        <div class="call-modal">
          ${FH.avatar(from.name)}
          <h2>${FH.esc(from.name)}</h2>
          <p class="sub">is video calling you…</p>
          <div class="row">
            <button class="btn btn-danger" id="declineCall">Decline</button>
            <button class="btn btn-green" id="acceptCall">Accept</button>
          </div>
        </div>`);
      ringModal.el.parentElement.style.zIndex = 500;
      beep(); ringTimer = setInterval(beep, 1600);
      FH.$("#acceptCall").onclick = () => {
        stopRing();
        location.href = `call.html?with=${from.id}&room=${encodeURIComponent(room)}`;
      };
      FH.$("#declineCall").onclick = () => {
        s.emit("call-decline", { to: from.id });
        stopRing();
      };
    });
    s.on("call-cancelled", () => { stopRing(); FH.toast("Missed video call"); });
  }

  /* ---------- notifications page helper ---------- */
  FH.loadNotifications = async () => (await FH.api("/api/notifications")).notifications;

  /* ---------- active work cards (dashboard + list page) ---------- */
  FH.workCard = (w) => {
    const i = w.insights, lvl = { low: "good", medium: "mid", high: "low" }[i.risk_level];
    const other = w.team.filter((m) => m.id !== (FH.user() || {}).id).map((m) => m.name.split(" ")[0]).join(", ");
    return `<a class="work-card" href="workspace.html?project=${w.project.id}">
      <div class="wc-top"><h3>${FH.esc(w.project.title)}</h3><span class="match-pill ${lvl}">${FH.esc(i.headline)}</span></div>
      <small style="color:var(--muted)">${w.role === "owner" ? "With" : "Client:"} ${FH.esc(other || "—")} · ${i.days_left === null ? "no deadline" : i.days_left < 0 ? Math.abs(i.days_left) + " d overdue" : i.days_left + " d left"}</small>
      <div class="wc-bar"><div class="bar"><i style="width:${i.progress}%"></i></div><b>${i.progress}%</b></div>
      <div class="wc-foot"><span>${i.done}/${i.total} tasks</span><span>${w.files} file(s)</span><span>risk ${i.risk_score}</span></div></a>`;
  };
  window.FH_activeWork = async (box) => {
    try {
      const { workspaces } = await FH.api("/api/workspaces");
      if (!workspaces.length) return;
      box.innerHTML = `<div class="page-head" style="margin-bottom:14px"><h2 style="font-size:20px">Active work</h2><a href="active-work.html" class="btn btn-ghost btn-sm">All workspaces →</a></div>
        <div class="work-grid" style="margin-bottom:26px">${workspaces.slice(0, 3).map(FH.workCard).join("")}</div>`;
    } catch (e) { /* ignore */ }
  };

  /* ---------- AI display helpers (shared) ---------- */
  const tone = (n) => (n >= 75 ? "good" : n >= 50 ? "mid" : "low");
  FH.ring = (n, label = "", invert = false, plain = false) => `
    <div class="ring ${plain ? "plain" : tone(invert ? 100 - n : n)}" style="--v:${n}"><svg viewBox="0 0 36 36"><circle class="bg" cx="18" cy="18" r="15.5"/>
      <circle class="fg" cx="18" cy="18" r="15.5" stroke-dasharray="${(n * 97.4) / 100} 97.4"/></svg><b>${n}</b>${label ? `<small>${label}</small>` : ""}</div>`;
  FH.matchPill = (m) => `<span class="match-pill ${tone(m.score)}" title="AI match score">${m.score}% · ${FH.esc(m.label)}</span>`;
  FH.bars = (b) => Object.entries(b).map(([k, v]) =>
    `<div class="bar-row"><span>${FH.esc(k.replace("_", " "))}</span><div class="bar"><i style="width:${Math.min(100, v * (k === "skills" ? 100 / 55 : k === "similarity" ? 5 : k === "availability" ? 20 : 10))}%"></i></div><em>${v}</em></div>`).join("");
  FH.matchDetail = (m) => `
    <div class="ai-detail">
      <div class="ai-cols"><div><h5>Why this match</h5><ul>${m.reasons.map((r) => `<li>${FH.esc(r)}</li>`).join("") || "<li>No strong signals yet</li>"}</ul>
        ${m.missing.length ? `<p class="miss">Missing: ${m.missing.map((x) => FH.esc(x)).join(", ")}</p>` : ""}</div>
        <div><h5>Score breakdown</h5>${FH.bars(m.breakdown)}</div></div></div>`;
  FH.analysisHTML = (a) => `
    <div class="analysis">
      <div class="analysis-top">${FH.ring(a.score)}<div><strong>${FH.esc(a.verdict)}</strong>
        <small>Requirement coverage ${a.coverage}% · ${a.words} words</small>
        <div class="price-line ${a.price.status}">${FH.esc(a.price.text)}</div></div></div>
      <div class="ai-cols">
        <div>${a.strengths.length ? `<h5>Strengths</h5><ul class="ok">${a.strengths.map((x) => `<li>${FH.esc(x)}</li>`).join("")}</ul>` : ""}
          ${a.concerns.length ? `<h5>Concerns</h5><ul class="warn">${a.concerns.map((x) => `<li>${FH.esc(x)}</li>`).join("")}</ul>` : ""}</div>
        <div>${a.questions.length ? `<h5>Suggested questions</h5><ul>${a.questions.map((x) => `<li>${FH.esc(x)}</li>`).join("")}</ul>` : ""}
          ${a.missing.length ? `<h5>Not yet covered</h5><div>${a.missing.slice(0, 8).map((x) => `<span class="chip warn">${FH.esc(x)}</span>`).join("")}</div>` : ""}</div></div>
    </div>`;
  FH.estimateHTML = (d) => {
    const f = (n) => "₹" + Number(n).toLocaleString("en-IN");
    return `<div class="budget-result"><small>AI ESTIMATE · ${FH.esc(d.confidence)} confidence</small><strong>${f(d.low)} – ${f(d.high)}</strong>
      <p style="margin:0 0 10px;font-size:12px;color:var(--muted)">${d.weeks} week(s) · ${d.team_size} member(s) · ${FH.esc(d.complexity)} complexity</p>
      ${d.breakdown.map((b) => `<div class="bar-row"><span>${FH.esc(b.label)}</span><div class="bar"><i style="width:${b.percent * 1.6}%"></i></div><em>${f(b.amount)}</em></div>`).join("")}
      <ul class="drivers">${d.drivers.map((x) => `<li>${FH.esc(x)}</li>`).join("")}</ul></div>`;
  };

  /* ---------- profile popup (shared) ---------- */
  // Shows basic info before a request is accepted, full info (email, phone, bio…) after.
  FH.profileBody = (u, full) => `
    <div style="text-align:center">
      ${FH.avatar(u.name, "lg")}
      <h2 style="margin-top:10px">${FH.esc(u.name)}</h2>
      <p class="sub" style="margin:2px 0 0">${FH.esc(u.headline || u.company || "")}</p>
    </div>
    <div class="kv">
      ${u.skills ? `<div><small>Skills</small>${FH.chips(u.skills)}</div>` : ""}
      ${u.rate ? `<div><small>Hourly rate</small>₹${Number(u.rate).toLocaleString("en-IN")}/hr</div>` : ""}
      ${u.company ? `<div><small>Company</small>${FH.esc(u.company)}</div>` : ""}
      ${full && u.bio ? `<div><small>About</small>${FH.esc(u.bio)}</div>` : ""}
      ${full && u.location ? `<div><small>Location</small>${FH.esc(u.location)}</div>` : ""}
      ${full ? `<div class="contact-box"><b>Contact details</b>
          <span>${FH.esc(u.email)}</span>${u.phone ? `<span>${FH.esc(u.phone)}</span>` : ""}</div>`
             : `<div class="locked">Email, phone and full profile unlock once the request is accepted.</div>`}
    </div>`;
  FH.profileModal = async (uid) => {
    const d = await FH.api("/api/users/" + uid);
    const m = FH.modal(`<button class="modal-close" aria-label="Close">✕</button>${FH.profileBody(d.user, d.full)}
      <div style="margin-top:18px;display:grid;gap:8px"><a class="btn btn-ghost btn-block" href="portfolio.html?id=${uid}">Portfolio &amp; resume</a>
      ${d.full && uid !== (FH.user() || {}).id ? `<a class="btn btn-primary btn-block" href="chat.html?with=${uid}">Message</a>` : ""}</div>`);
    return m;
  };

  /* ---------- resume / portfolio helpers (shared) ---------- */
  const PRETTY = { nodejs: "Node.js", "next.js": "Next.js", mongodb: "MongoDB", postgresql: "PostgreSQL", javascript: "JavaScript", typescript: "TypeScript", fastapi: "FastAPI", graphql: "GraphQL", mysql: "MySQL", sqlite: "SQLite", "ci/cd": "CI/CD", "ui/ux": "UI/UX", "rest api": "REST API", pytorch: "PyTorch", tensorflow: "TensorFlow", "power bi": "Power BI", "react native": "React Native", "spring boot": "Spring Boot", websockets: "WebSockets", html: "HTML", css: "CSS", sql: "SQL", aws: "AWS", gcp: "GCP", php: "PHP", nlp: "NLP", seo: "SEO", ios: "iOS", jquery: "jQuery", wordpress: "WordPress", "c++": "C++", "c#": "C#", ".net": ".NET" };
  FH.pretty = (s) => PRETTY[String(s).toLowerCase()] || String(s).replace(/\b\w/g, (c) => c.toUpperCase());
  FH.safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "");
  FH.fetchBlob = async (path) => {
    const res = await fetch(path, { headers: { Authorization: "Bearer " + FH.token() } });
    if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.error || "Could not load the file"); }
    return res.blob();
  };
  FH.saveBlob = (blob, name) => {
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  };
  // PDF preview + download modal. Works for anyone who is allowed to see the resume.
  FH.resumeViewer = async (uid, name = "Resume") => {
    const m = FH.modal(`<button class="modal-close" aria-label="Close">✕</button><h2>${FH.esc(name)}'s resume</h2>
      <p class="sub">Preview — use Download to keep a copy.</p><div id="rvBox" class="pdf-box"><span class="spin" style="border-color:#1d4e8955;border-top-color:#1d4e89"></span></div>
      <div style="margin-top:14px"><button class="btn btn-primary" id="rvDl">Download PDF</button></div>`);
    m.el.style.maxWidth = "900px";
    let url = "";
    const close = m.close; m.close = () => { if (url) URL.revokeObjectURL(url); close(); };
    try {
      const blob = await FH.fetchBlob(`/api/users/${uid}/resume/file`);
      url = URL.createObjectURL(blob);
      FH.$("#rvBox", m.el).innerHTML = `<iframe src="${url}#toolbar=0" title="Resume preview"></iframe>`;
      FH.$("#rvDl", m.el).onclick = () => FH.saveBlob(blob, `${name.replace(/\s+/g, "_")}_resume.pdf`);
    } catch (e) { FH.$("#rvBox", m.el).innerHTML = `<div class="form-error">${FH.esc(e.message)}</div>`; FH.$("#rvDl", m.el).hidden = true; }
    return m;
  };
  FH.portfolioCard = (it, editable = false) => {
    const gh = FH.safeUrl(it.github_url), live = FH.safeUrl(it.project_url);
    return `<article class="pf-card" data-item="${it.id}">
      <div class="pf-gallery">${it.images.length
        ? `<img class="pf-main" src="${FH.esc(it.images[0].url)}" alt="${FH.esc(it.title)} screenshot" loading="lazy">
           ${it.images.length > 1 ? `<div class="pf-thumbs">${it.images.map((im, i) => `<img src="${FH.esc(im.url)}" data-big="${FH.esc(im.url)}" class="${i ? "" : "on"}" alt="">`).join("")}</div>` : ""}`
        : `<div class="pf-noimg"><small>No screenshots</small></div>`}</div>
      <div class="pf-body"><h3>${FH.esc(it.title)}</h3>
        ${it.description ? `<p>${FH.esc(it.description)}</p>` : ""}
        <div>${FH.chips(it.tags)}</div>
        <div class="pf-links">${gh ? `<a class="btn btn-ghost btn-sm" href="${FH.esc(gh)}" target="_blank" rel="noopener noreferrer">⌥ GitHub</a>` : ""}
          ${live ? `<a class="btn btn-primary btn-sm" href="${FH.esc(live)}" target="_blank" rel="noopener noreferrer">↗ Live project</a>` : ""}
          ${editable ? `<button class="btn btn-ghost btn-sm" data-edit="${it.id}">Edit</button><button class="btn btn-danger btn-sm" data-del="${it.id}">Delete</button>` : ""}</div></div></article>`;
  };
  FH.bindGallery = (root) => FH.$$(".pf-thumbs img", root).forEach((t) => (t.onclick = () => {
    const card = t.closest(".pf-card"); FH.$(".pf-main", card).src = t.dataset.big;
    FH.$$(".pf-thumbs img", card).forEach((x) => x.classList.toggle("on", x === t));
  }));
  FH.skillGroups = (skills, mark = () => "") => {
    const g = {};
    skills.forEach((s) => (g[s.category] = g[s.category] || []).push(s));
    return Object.entries(g).map(([cat, list]) => `<div class="sk-group"><h5>${FH.esc(cat)}</h5>${list.map((s) =>
      `<span class="chip sk ${mark(s)}" title="${s.mentions ? s.mentions + " mention(s)" : "from portfolio"}">${FH.esc(s.pretty || s.skill)}</span>`).join("")}</div>`).join("");
  };
  FH.matchReport = (m) => `
    <div class="analysis">
      <div class="analysis-top">${FH.ring(m.score)}<div><strong>${FH.esc(m.title || "Match")} — ${FH.esc(m.label)} match</strong>
        <small>${m.matched.length} of ${m.required_skills.length} required skills covered</small>
        ${m.experience_fit ? `<div class="price-line ${m.experience_fit.ok === false ? "very_low" : m.experience_fit.ok ? "below" : ""}">${FH.esc(m.experience_fit.text)}</div>` : ""}</div></div>
      <div class="ai-cols"><div><h5>Skills you have</h5><div>${m.matched.map((x) => `<span class="chip">${FH.esc(FH.pretty(x))}</span>`).join("") || "<small>None yet</small>"}</div>
        <h5 style="margin-top:12px">Score breakdown</h5>${FH.bars(m.breakdown)}</div>
        <div><h5>Missing skills</h5><div>${m.missing.map((x) => `<span class="chip warn">${FH.esc(FH.pretty(x))}</span>`).join("") || "<small>Nothing missing — great fit! </small>"}</div>
        ${m.recommendations.length ? `<h5 style="margin-top:12px">What to learn</h5>${FH.recList(m.recommendations)}` : ""}</div></div>
      ${!m.has_resume ? `<p class="miss" style="margin-top:10px">Upload your resume to include its skills in this score.</p>` : ""}
    </div>`;
  FH.recList = (recs) => recs.map((r) => `<div class="rec"><div><strong>${FH.esc(FH.pretty(r.skill))}</strong> <span class="badge ${r.effort === "Quick win" ? "open" : "pending"}">${FH.esc(r.effort)}</span>
      <small>${FH.esc(r.reason)}</small></div><a class="btn btn-ghost btn-sm" href="${FH.esc(r.search_url)}" target="_blank" rel="noopener noreferrer">Find tutorials ↗</a></div>`).join("");

  /* ---------- project card (shared) ---------- */
  FH.projectMeta = (p) => `
    <div class="meta">
      <span><b>${FH.esc(p.owner ? p.owner.name : "")}</b></span>
      ${p.category ? `<span>${FH.esc(p.category)}</span>` : ""}
      ${p.deadline ? `<span>${FH.esc(p.deadline)}</span>` : ""}
      ${p.experience && p.experience !== "any" ? `<span>${FH.esc(p.experience)}</span>` : ""}
      <span>${FH.ago(p.created_at)}</span>
    </div>`;
})();
