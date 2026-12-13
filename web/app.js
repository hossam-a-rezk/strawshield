/* StrawShield dashboard: talks to the Pi's Flask API, or to the in-browser demo robot. */
(() => {
  "use strict";

  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const JOINTS = [
    ["base", "Base"], ["shoulder", "Shoulder"], ["elbow", "Elbow"], ["cutter", "Cutter"],
  ];
  const STORE = "strawshield.robot";
  const KNOWN_ADDRESSES = ["http://10.12.194.1:8000", "http://raspberrypi.local:8000"]; // USB cable, Wi-Fi

  // ------------------------------------------------------------ connection
  const conn = { base: "", token: "", demo: null, live: false, fails: 0, since: 0 };

  async function request(method, path, body) {
    if (conn.demo) return conn.demo.request(method, path, body);
    const headers = { "Content-Type": "application/json" };
    if (conn.token) headers["X-API-Token"] = conn.token;
    const res = await fetch(conn.base + path, {
      method, headers, body: body ? JSON.stringify(body) : undefined, cache: "no-store",
    });
    let data = null;
    try { data = await res.json(); } catch { /* non-JSON */ }
    if (!res.ok) throw new Error((data && data.error) || `Robot answered ${res.status}`);
    return data;
  }
  const get = (p) => request("GET", p);
  const post = (p, b = {}) => request("POST", p, b);

  async function control(path, body, okMsg) {
    try {
      await post(path, body);
      if (okMsg) toast(okMsg);
      poll(true);
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function probe(base) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), 3000);
    try {
      const r = await fetch(base + "/api/health", { signal: ctl.signal, cache: "no-store" });
      if (!r.ok) return false;
      const j = await r.json();
      return j && j.name === "StrawShield";
    } catch { return false; } finally { clearTimeout(t); }
  }

  function setConn(kind, text) {
    const el = $("#conn");
    el.className = "conn " + kind;
    $("#conn-text").textContent = text;
  }

  function useRobot(base, token) {
    conn.demo && conn.demo.stop();
    conn.demo = null;
    conn.base = base.replace(/\/+$/, "");
    conn.token = token || "";
    conn.since = 0;
    $("#demo-canvas").hidden = true;
    const v = $("#video");
    v.src = conn.base + "/api/video.mjpg";
    v.hidden = false;
    v.onload = () => { $("#lens-empty").hidden = true; };
    v.onerror = () => { $("#lens-empty").hidden = false; };
    $("#lens-empty").hidden = true;
    clearLog();
    poll(true);
  }

  function useDemo() {
    $("#video").hidden = true;
    $("#video").removeAttribute("src");
    const canvas = $("#demo-canvas");
    canvas.hidden = false;
    $("#lens-empty").hidden = true;
    conn.demo = new window.DemoRobot(canvas);
    conn.since = 0;
    clearLog();
    setConn("demo", "Demo robot (simulated in this browser)");
    poll(true);
  }

  async function boot() {
    const params = new URLSearchParams(location.search);
    const saved = JSON.parse(localStorage.getItem(STORE) || "{}");
    if (params.get("robot")) {
      saved.url = params.get("robot");
      localStorage.setItem(STORE, JSON.stringify(saved));
    }
    if (params.has("demo")) return useDemo();

    if (location.protocol.startsWith("http") && await probe(location.origin)) {
      return useRobot(location.origin, saved.token);
    }
    if (saved.url && await probe(saved.url.replace(/\/+$/, ""))) {
      return useRobot(saved.url, saved.token);
    }
    // Opened from a file or plain http: look for the robot on the USB cable and on Wi-Fi.
    if (location.protocol !== "https:") {
      const found = await Promise.all(KNOWN_ADDRESSES.map(async (u) => (await probe(u)) ? u : null));
      const url = found.find(Boolean);
      if (url) return useRobot(url, saved.token);
    }
    setConn("bad", "No robot connected");
    openSettings();
  }

  // ------------------------------------------------------------ settings dialog
  const dlg = $("#settings");
  function openSettings() {
    const saved = JSON.parse(localStorage.getItem(STORE) || "{}");
    $("#robot-url").value = saved.url || "";
    $("#robot-token").value = saved.token || "";
    $("#settings-error").textContent = "";
    $("#https-hint").hidden = location.protocol !== "https:";
    if (!dlg.open) dlg.showModal();
  }
  $("#settings-btn").addEventListener("click", openSettings);
  $$(".quick-addr .chip").forEach((b) => b.addEventListener("click", () => {
    $("#robot-url").value = b.dataset.addr;
    $("#settings-error").textContent = "";
    $("#robot-url").focus();
  }));
  $("#settings-form").addEventListener("submit", async (ev) => {
    const action = ev.submitter && ev.submitter.value;
    if (action === "demo") return useDemo();
    if (action !== "connect") return;
    ev.preventDefault();
    let url = $("#robot-url").value.trim();
    const token = $("#robot-token").value.trim();
    if (!url) { $("#settings-error").textContent = "Enter the robot's address, for example http://raspberrypi.local:8000"; return; }
    if (!/^https?:\/\//.test(url)) url = "http://" + url;
    $("#connect-btn").disabled = true;
    $("#settings-error").textContent = "";
    const ok = await probe(url.replace(/\/+$/, ""));
    $("#connect-btn").disabled = false;
    if (!ok) {
      $("#settings-error").textContent = location.protocol === "https:" && url.startsWith("http:")
        ? "The browser blocked this http:// address. Use an https:// tunnel address."
        : "The robot didn't answer at that address. Check that it's on and on the same network.";
      return;
    }
    localStorage.setItem(STORE, JSON.stringify({ url, token }));
    dlg.close();
    useRobot(url, token);
  });

  // ------------------------------------------------------------ polling
  let pollTimer = null;
  let polling = false;
  async function poll(now = false) {
    if (now) { clearTimeout(pollTimer); }
    if (polling) return;
    polling = true;
    try {
      const s = await get("/api/status?since=" + conn.since);
      conn.fails = 0;
      if (!conn.live) conn.live = true;
      if (!conn.demo) setConn("ok", s.sim ? "Connected to the robot (simulation mode)" : "Connected to the robot");
      render(s);
    } catch (e) {
      conn.fails += 1;
      if (conn.fails >= 3) setConn("bad", "Robot not responding. Retrying…");
    } finally {
      polling = false;
      clearTimeout(pollTimer);
      pollTimer = setTimeout(poll, conn.fails ? 1500 : 300);
    }
  }

  // ------------------------------------------------------------ rendering
  let last = null;

  function stateClass(s) {
    if (s.estop || s.fire_alarm) return "stop";
    if (s.state === "cutting") return "cut";
    if (s.state.startsWith("paused")) return "wait";
    if (s.state === "patrolling" || s.state === "scanning" || s.state.startsWith("driving")) return "go";
    return "";
  }
  const STATE_TEXT = {
    idle: "Idle", patrolling: "Patrolling the row", scanning: "Scanning leaves", cutting: "Removing a leaf",
    "e-stop": "Emergency stop", "fire alarm": "Fire alarm", "paused: rain": "Paused for rain",
    "paused: low light": "Paused for low light",
  };

  function render(s) {
    last = s;
    // mode + e-stop
    $("#mode-manual").setAttribute("aria-checked", String(s.mode === "manual"));
    $("#mode-auto").setAttribute("aria-checked", String(s.mode === "auto"));
    $("#estop").setAttribute("aria-pressed", String(s.estop));
    $("#estop-label").textContent = s.estop ? "Release stop" : "Emergency stop";

    const pill = $("#state-pill");
    pill.className = "state-pill " + stateClass(s);
    pill.textContent = STATE_TEXT[s.state] || (s.state.startsWith("driving") ? "Driving " + s.state.slice(8) : s.state);

    renderAlerts(s);
    renderEnv(s);

    // camera readout
    $("#r-inf").textContent = s.stats.inference_ms ? Math.round(s.stats.inference_ms) : "–";
    $("#r-fps").textContent = s.camera.fps || "–";
    $("#r-model").textContent = "Model " + (s.ai.model || s.ai.backend);
    const ai = $("#ai-enabled");
    if (document.activeElement !== ai) ai.checked = s.ai.enabled;
    const conf = $("#conf");
    if (document.activeElement !== conf) {
      conf.value = Math.round(s.ai.confidence * 100);
      $("#conf-out").textContent = conf.value + "%";
    }
    const hint = $("#model-hint");
    if (s.ai.backend === "yolo" && (!s.ai.targets_in_model || !s.ai.targets_in_model.length)) {
      hint.hidden = false;
      hint.textContent = `The loaded model (${s.ai.model}) has no strawberry disease classes, so the robot will show boxes but never cut. Copy your trained model to pi/models and set it in config.yaml.`;
    } else hint.hidden = true;

    renderDetections(s);
    renderDrive(s);
    renderArm(s);
    renderNumbers(s);
    renderLog(s.events || []);
  }

  function renderAlerts(s) {
    const box = $("#alerts");
    const items = [];
    if (s.fire_alarm) items.push(["red", "Flame detected. The robot has stopped and won't move until you clear the alarm.", s.env.flame ? null : ["Clear fire alarm", "/api/alarm/reset"]]);
    if (s.estop) items.push(["red", "Emergency stop is on. Motors and arm are halted.", ["Release stop", "/api/estop", { engaged: false }]]);
    if (s.env.rain && !s.fire_alarm) items.push(["amber", s.mode === "auto" ? "Rain detected. Auto patrol is paused to protect the electronics." : "Rain detected. Consider bringing the robot under cover.", null]);
    if (s.env.dark && !s.fire_alarm) items.push(["amber", "Light is low. Detection accuracy drops below about 400 lux.", null]);
    const key = JSON.stringify(items.map((i) => i[1]));
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    box.innerHTML = "";
    for (const [tone, text, action] of items) {
      const div = document.createElement("div");
      div.className = "alert " + tone;
      const p = document.createElement("p");
      p.textContent = text;
      div.append(p);
      if (action) {
        const b = document.createElement("button");
        b.className = "btn";
        b.textContent = action[0];
        b.onclick = () => control(action[1], action[2] || {});
        div.append(b);
      }
      box.append(div);
    }
  }

  function renderEnv(s) {
    const set = (id, cls, text) => {
      const li = $("#env-" + id);
      li.className = cls;
      $(".env-text", li).textContent = text;
    };
    set("flame", s.env.flame ? "alarm" : "", s.env.flame ? "Flame detected" : "No flame");
    set("rain", s.env.rain ? "warn" : "", s.env.rain ? "Wet, rain detected" : "Dry");
    set("dark", s.env.dark ? "warn" : "", s.env.dark ? "Too dark for reliable detection" : "Good light for detection");
    $$(".sim-toggle").forEach((b) => {
      b.hidden = !s.sim;
      b.setAttribute("aria-pressed", String(!!s.env[b.dataset.sensor]));
      b.textContent = s.env[b.dataset.sensor] ? "Simulating" : "Simulate";
    });
  }

  function renderDetections(s) {
    const list = $("#det-list");
    const manual = s.mode === "manual" && s.safe && !s.busy;
    $("#cut-best").disabled = !(manual && s.infected_in_view > 0);
    const key = JSON.stringify([s.detections.map((d) => [d.label, Math.round(d.confidence * 20)]), manual]);
    if (list.dataset.key === key) return;
    list.dataset.key = key;
    list.innerHTML = "";
    if (!s.detections.length) {
      const li = document.createElement("li");
      li.className = "empty";
      li.textContent = s.ai.enabled ? "No leaves detected in this frame." : "Detection is off.";
      list.append(li);
      return;
    }
    const order = { infected: 0, healthy: 1, other: 2 };
    s.detections.map((d, i) => ({ ...d, i }))
      .sort((a, b) => order[a.status] - order[b.status] || b.confidence - a.confidence)
      .forEach((d) => {
        const li = document.createElement("li");
        li.className = d.status;
        const pct = Math.round(d.confidence * 100);
        const note = d.status === "infected" ? "infected" : d.status === "healthy" ? "healthy" : "not a target";
        li.innerHTML = `<span class="sw" aria-hidden="true"></span>
          <span class="name"></span>
          <span class="bar" role="img" aria-label="${pct}% confidence"><i style="width:${pct}%"></i></span>`;
        const name = $(".name", li);
        name.textContent = d.label;
        const small = document.createElement("small");
        small.textContent = `${pct}%, ${note}`;
        name.append(small);
        if (d.status === "infected") {
          const b = document.createElement("button");
          b.className = "btn mini";
          b.textContent = "Remove";
          b.disabled = !manual;
          b.onclick = () => control("/api/arm/cut", { index: d.i }, "Removing the leaf");
          li.append(b);
        } else li.append(document.createElement("span"));
        list.append(li);
      });
  }

  function renderDrive(s) {
    const d = s.drive;
    $("#drive-readout").textContent = d.action === "stop" ? "Stopped" :
      `${d.action[0].toUpperCase() + d.action.slice(1)} at ${Math.round(d.speed * 100)}%`;
    const disabled = s.mode !== "manual" || !s.safe;
    $$("#dpad button").forEach((b) => { if (b.dataset.drive !== "stop") b.disabled = disabled; });
  }

  // arm sliders
  const sliders = {};
  function buildJoints() {
    const host = $("#joints");
    for (const [key, label] of JOINTS) {
      const row = document.createElement("div");
      row.className = "joint";
      row.innerHTML = `<label for="j-${key}">${label}</label>
        <input type="range" id="j-${key}" min="0" max="180" step="1" value="90">
        <output for="j-${key}" id="o-${key}">90</output>`;
      host.append(row);
      const input = $("input", row);
      sliders[key] = { input, out: $("output", row), dragging: false, timer: null };
      const send = () => post("/api/arm/servo", { joint: key, angle: Number(input.value) }).catch((e) => toast(e.message, true));
      input.addEventListener("input", () => {
        sliders[key].out.textContent = input.value;
        clearTimeout(sliders[key].timer);
        sliders[key].timer = setTimeout(send, 60);
      });
      input.addEventListener("pointerdown", () => { sliders[key].dragging = true; });
      window.addEventListener("pointerup", () => { sliders[key].dragging = false; });
      input.addEventListener("focus", () => { sliders[key].dragging = true; });
      input.addEventListener("blur", () => { sliders[key].dragging = false; });
    }
  }

  function renderArm(s) {
    const disabled = s.mode !== "manual" || !s.safe || s.busy;
    for (const [key] of JOINTS) {
      const sl = sliders[key];
      const lim = s.arm.limits[key];
      sl.input.min = lim[0]; sl.input.max = lim[1];
      sl.input.disabled = disabled;
      if (!sl.dragging) {
        sl.input.value = Math.round(s.arm.angles[key]);
        sl.out.textContent = Math.round(s.arm.angles[key]);
      }
    }
    $$("[data-pose],[data-cutter]").forEach((b) => { b.disabled = disabled; });
    $("#arm-readout").textContent = s.busy ? "Cutting sequence" : s.arm.moving ? "Moving" : "Still";
  }

  function renderNumbers(s) {
    const st = s.stats;
    $("#n-removed").textContent = st.leaves_removed;
    $("#n-inf").textContent = st.inference_avg_ms ? Math.round(st.inference_avg_ms) : "–";
    $("#n-overall").textContent = st.overall_avg_ms ? Math.round(st.overall_avg_ms) : "–";
    $("#n-attempts").textContent = st.cut_attempts;
    $("#n-frames").textContent = st.frames.toLocaleString();
    $("#n-temp").textContent = s.cpu_temp ?? "–";
    const h = Math.floor(s.uptime / 3600), m = Math.floor((s.uptime % 3600) / 60);
    $("#uptime").textContent = `Running for ${h ? h + " h " : ""}${m} min`;
    const ul = $("#by-disease");
    const entries = Object.entries(st.by_disease || {});
    const key = JSON.stringify(entries);
    if (ul.dataset.key !== key) {
      ul.dataset.key = key;
      ul.innerHTML = "";
      for (const [name, n] of entries.sort((a, b) => b[1] - a[1])) {
        const li = document.createElement("li");
        li.textContent = `${name}: ${n}`;
        ul.append(li);
      }
    }
  }

  // ------------------------------------------------------------ activity log
  function clearLog() {
    $("#log").innerHTML = '<li class="empty">Nothing has happened yet.</li>';
  }
  function renderLog(events) {
    if (!events.length) return;
    const log = $("#log");
    const empty = $(".empty", log);
    if (empty) empty.remove();
    for (const e of events) {
      conn.since = Math.max(conn.since, e.id);
      const li = document.createElement("li");
      const t = document.createElement("time");
      const d = new Date(e.t * 1000);
      t.dateTime = d.toISOString();
      t.textContent = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
      const span = document.createElement("span");
      span.className = e.level + "-l";
      span.textContent = e.message;
      li.append(t, span);
      log.prepend(li);
    }
    while (log.children.length > 150) log.lastChild.remove();
  }
  $("#log-clear").addEventListener("click", clearLog);

  // ------------------------------------------------------------ controls
  $$(".segmented button").forEach((b) => b.addEventListener("click", () => {
    control("/api/mode", { mode: b.dataset.mode }, b.dataset.mode === "auto" ? "Auto patrol started" : "Manual control");
  }));
  $("#estop").addEventListener("click", () => {
    const engaged = !(last && last.estop);
    control("/api/estop", { engaged }, engaged ? "Emergency stop engaged" : "Emergency stop released");
  });
  $("#ai-enabled").addEventListener("change", (e) => control("/api/ai", { enabled: e.target.checked }));
  $("#conf").addEventListener("input", (e) => { $("#conf-out").textContent = e.target.value + "%"; });
  $("#conf").addEventListener("change", (e) => control("/api/ai", { confidence: Number(e.target.value) / 100 }));
  $("#cut-best").addEventListener("click", () => control("/api/arm/cut", {}, "Removing the top infected leaf"));
  $$("[data-pose]").forEach((b) => b.addEventListener("click", () => control("/api/arm/pose", { name: b.dataset.pose })));
  $$("[data-cutter]").forEach((b) => b.addEventListener("click", () => control("/api/arm/cutter", { action: b.dataset.cutter })));
  $$(".sim-toggle").forEach((b) => b.addEventListener("click", () => {
    const on = b.getAttribute("aria-pressed") !== "true";
    control("/api/sim/sensors", { [b.dataset.sensor]: on });
  }));
  $("#speed").addEventListener("input", (e) => { $("#speed-out").textContent = e.target.value + "%"; });

  // hold-to-drive with a resend loop (the robot's dead-man stops it if these stop arriving)
  let driveTimer = null, driveAction = null;
  function startDrive(action, btn) {
    if (action === "stop") { stopDrive(); return; }
    if (driveAction === action) return;
    stopDrive(false);
    driveAction = action;
    $$("#dpad button").forEach((b) => b.classList.toggle("held", b === btn));
    const send = () => post("/api/drive", { action, speed: Number($("#speed").value) / 100 })
      .catch((e) => { toast(e.message, true); stopDrive(); });
    send();
    driveTimer = setInterval(send, 250);
  }
  function stopDrive(sendStop = true) {
    clearInterval(driveTimer);
    driveTimer = null;
    driveAction = null;
    $$("#dpad button").forEach((b) => b.classList.remove("held"));
    if (sendStop) post("/api/drive", { action: "stop" }).catch(() => {});
  }
  $$("#dpad button").forEach((b) => {
    b.addEventListener("pointerdown", (e) => { e.preventDefault(); b.setPointerCapture(e.pointerId); startDrive(b.dataset.drive, b); });
    b.addEventListener("pointerup", () => stopDrive());
    b.addEventListener("pointercancel", () => stopDrive());
    b.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); startDrive(b.dataset.drive, b); } });
    b.addEventListener("keyup", (e) => { if (e.key === "Enter" || e.key === " ") stopDrive(); });
  });
  const KEYS = { w: "forward", arrowup: "forward", s: "backward", arrowdown: "backward",
    a: "left", arrowleft: "left", d: "right", arrowright: "right" };
  function typing(e) { return /input|textarea|select/i.test(e.target.tagName) || dlg.open; }
  window.addEventListener("keydown", (e) => {
    if (typing(e) || e.repeat) return;
    const action = KEYS[e.key.toLowerCase()];
    if (!action) return;
    e.preventDefault();
    startDrive(action, $(`#dpad [data-drive="${action}"]`));
  });
  window.addEventListener("keyup", (e) => {
    if (typing(e)) return;
    if (KEYS[e.key.toLowerCase()] === driveAction) stopDrive();
  });
  window.addEventListener("blur", () => { if (driveAction) stopDrive(); });

  // ------------------------------------------------------------ toast
  let toastTimer = null;
  function toast(msg, err = false) {
    const t = $("#toast");
    t.textContent = msg;
    t.className = "toast show" + (err ? " err" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.className = "toast" + (err ? " err" : ""); }, 2600);
  }

  buildJoints();
  clearLog();
  boot();
})();
