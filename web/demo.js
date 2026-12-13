/* In-browser demo robot. Mirrors the Pi API so the dashboard works with no hardware
   (for example on the Vercel deployment). Same logic as pi/strawshield/controller.py, simplified. */
(() => {
  "use strict";

  const W = 640, H = 480, SPACING = 150;
  const JOINTS = ["base", "shoulder", "elbow", "cutter"];
  const LIMITS = { base: [0, 180], shoulder: [15, 165], elbow: [0, 180], cutter: [20, 110] };
  const POSES = {
    home: { base: 90, shoulder: 110, elbow: 60, cutter: 30 },
    scan: { base: 90, shoulder: 125, elbow: 45, cutter: 30 },
    rest: { base: 90, shoulder: 150, elbow: 20, cutter: 30 },
  };
  const DISEASES = ["Leaf Spot", "Angular Leafspot", "Powdery Mildew Leaf"];
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function rng(seed) { // mulberry32
    return () => {
      seed |= 0; seed = (seed + 0x6D2B79F5) | 0;
      let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  class Stop extends Error {}

  class DemoRobot {
    constructor(canvas) {
      this.ctx = canvas.getContext("2d");
      this.started = Date.now();
      this.mode = "manual"; this.state = "idle"; this.estop = false; this.fire = false;
      this.env = { flame: false, rain: false, dark: false };
      this.drive = { action: "stop", speed: 0, left: 0, right: 0 };
      this.angles = { ...POSES.home };
      this.goal = { ...POSES.home };
      this.aiEnabled = true; this.confidence = 0.45;
      this.busy = false; this.target = null; this.detections = [];
      this.offset = 0; this.removed = new Set(); this.truth = [];
      this.deadline = 0; this.frames = 0; this.eventId = 0; this.events = [];
      this.infHist = []; this.overallHist = [];
      this.stats = { inference_ms: 0, inference_avg_ms: 0, overall_ms: 0, overall_avg_ms: 0, vision_fps: 8,
        frames: 0, leaves_removed: 0, cut_attempts: 0, by_disease: {} };
      this.rand = rng(7);
      this.running = true;
      this.event("info", "Demo robot started. Everything here is simulated in your browser.");
      this.lastT = performance.now();
      this.tick = this.tick.bind(this);
      requestAnimationFrame(this.tick);
      this.visionTimer = setInterval(() => this.vision(), 125);
    }

    stop() { this.running = false; clearInterval(this.visionTimer); }

    event(level, message) {
      this.events.push({ id: ++this.eventId, t: Date.now() / 1000, level, message });
      if (this.events.length > 200) this.events.shift();
    }
    safe() { return !this.estop && !this.fire; }
    check() { if (!this.safe()) throw new Stop(); }

    setTracks(action, speed) {
      const t = { forward: [speed, speed], backward: [-speed, -speed], left: [-speed, speed], right: [speed, -speed], stop: [0, 0] }[action];
      this.drive = { action, speed: action === "stop" ? 0 : speed, left: t[0], right: t[1] };
    }
    halt() { this.setTracks("stop", 0); this.goal = { ...this.angles }; }

    // -------------------------------------------------------- world
    leaf(i) {
      const r = rng(i * 7919 + 13);
      return { i, x: i * SPACING + (r() - 0.5) * 50, y: (0.35 + r() * 0.37) * H, rx: 38 + r() * 17, ry: 26 + r() * 12,
        a: (r() - 0.5) * 70, infected: r() < 0.4, disease: DISEASES[Math.floor(r() * 3)],
        spots: Array.from({ length: 5 }, () => [r() - 0.5, (r() - 0.5) * 0.8, 4 + r() * 5]) };
    }

    tick(now) {
      if (!this.running) return;
      const dt = Math.min(0.1, (now - this.lastT) / 1000);
      this.lastT = now;
      // drive dead-man
      if (this.mode === "manual" && this.drive.action !== "stop" && Date.now() > this.deadline) this.setTracks("stop", 0);
      const fwd = this.drive.left * this.drive.right > 0 ? (this.drive.left + this.drive.right) / 2 : 0;
      this.offset += fwd * 220 * dt;
      // servo easing (2 deg / 12 ms like the Pi)
      let moving = false;
      for (const j of JOINTS) {
        const d = this.goal[j] - this.angles[j];
        if (Math.abs(d) > 0.05) {
          moving = true;
          const step = Math.min(Math.abs(d), 160 * dt);
          this.angles[j] += Math.sign(d) * step;
        }
      }
      this.moving = moving;
      this.draw();
      requestAnimationFrame(this.tick);
    }

    draw() {
      const c = this.ctx;
      c.fillStyle = "#705438"; c.fillRect(0, 0, W, H);
      c.fillStyle = "#563E28"; c.fillRect(0, H * 0.82, W, H);
      const truth = [];
      const first = Math.floor((this.offset - 100) / SPACING), last = Math.floor((this.offset + W + 100) / SPACING) + 1;
      for (let i = first; i <= last; i++) {
        if (this.removed.has(i)) continue;
        const L = this.leaf(i);
        const cx = L.x - this.offset, cy = L.y;
        if (cx < -80 || cx > W + 80) continue;
        c.strokeStyle = "#326E28"; c.lineWidth = 4;
        c.beginPath(); c.moveTo(cx, cy); c.lineTo(cx, H * 0.9); c.stroke();
        c.save(); c.translate(cx, cy); c.rotate((L.a * Math.PI) / 180);
        c.fillStyle = L.infected ? "#5F8C3C" : "#3CA046";
        c.beginPath(); c.ellipse(0, 0, L.rx, L.ry, 0, 0, Math.PI * 2); c.fill();
        c.strokeStyle = "#235F23"; c.lineWidth = 2; c.stroke();
        c.beginPath(); c.moveTo(-L.rx * 0.8, 0); c.lineTo(L.rx * 0.8, 0); c.stroke();
        c.restore();
        if (L.infected) for (const [sx, sy, r] of L.spots) {
          c.fillStyle = "#6E3228"; c.beginPath(); c.arc(cx + sx * L.rx, cy + sy * L.ry, r, 0, Math.PI * 2); c.fill();
        }
        truth.push({ i, cx, cy, rx: L.rx, ry: L.ry, infected: L.infected, disease: L.disease });
      }
      this.truth = truth;
      if (this.env.dark) { c.fillStyle = "rgba(10,14,20,0.55)"; c.fillRect(0, 0, W, H); }
      if (this.env.rain) {
        c.strokeStyle = "rgba(200,220,255,0.35)"; c.lineWidth = 1;
        for (let k = 0; k < 60; k++) { const x = (k * 97 + performance.now() / 3) % W, y = (k * 53 + performance.now() / 2) % H; c.beginPath(); c.moveTo(x, y); c.lineTo(x - 4, y + 12); c.stroke(); }
      }
      // boxes
      c.font = "bold 13px system-ui, sans-serif";
      for (const d of this.detections) {
        const [x1, y1, x2, y2] = d.box;
        const col = d.status === "infected" ? "#C8213A" : "#2E7A4C";
        c.strokeStyle = col; c.lineWidth = 2; c.strokeRect(x1, y1, x2 - x1, y2 - y1);
        const text = `${d.label} ${Math.round(d.confidence * 100)}%`;
        const tw = c.measureText(text).width;
        c.fillStyle = col; c.fillRect(x1, y1 - 20, tw + 10, 20);
        c.fillStyle = "#fff"; c.fillText(text, x1 + 5, y1 - 6);
        if (d.status === "infected") {
          const [cx, cy] = d.center;
          c.beginPath(); c.moveTo(cx - 7, cy); c.lineTo(cx + 7, cy); c.moveTo(cx, cy - 7); c.lineTo(cx, cy + 7); c.stroke();
        }
      }
      if (this.target) {
        const [cx, cy] = this.target.center;
        c.strokeStyle = "#FFC800"; c.lineWidth = 2;
        c.beginPath(); c.arc(cx, cy, 22, 0, Math.PI * 2); c.stroke();
        c.fillStyle = "#FFC800"; c.beginPath(); c.arc(cx, cy, 4, 0, Math.PI * 2); c.fill();
      }
    }

    vision() {
      if (!this.aiEnabled) { this.detections = []; return; }
      const ms = 70 + this.rand() * 50;
      const out = [];
      for (const L of this.truth) {
        if (L.cx <= 0 || L.cx >= W) continue;
        let conf = 0.6 + this.rand() * 0.35;
        if (this.env.dark) conf -= 0.2;
        if (conf < this.confidence) continue;
        const j = (this.rand() - 0.5) * 6;
        const box = [L.cx - L.rx + j, L.cy - L.ry + j, L.cx + L.rx + j, L.cy + L.ry + j];
        const label = L.infected ? L.disease : "healthy";
        out.push({ label, confidence: conf, box, center: [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2],
          status: L.infected ? "infected" : "healthy" });
      }
      this.detections = out;
      this.frames++;
      this.infHist.push(ms); if (this.infHist.length > 50) this.infHist.shift();
      Object.assign(this.stats, { inference_ms: Math.round(ms), frames: this.frames,
        inference_avg_ms: Math.round(this.infHist.reduce((a, b) => a + b, 0) / this.infHist.length) });
    }

    // -------------------------------------------------------- arm
    async moveTo(targets) {
      for (const [j, a] of Object.entries(targets)) this.goal[j] = Math.max(LIMITS[j][0], Math.min(LIMITS[j][1], a));
      await sleep(30);
      while (JOINTS.some((j) => Math.abs(this.goal[j] - this.angles[j]) > 0.1)) { this.check(); await sleep(20); }
    }

    solve(cx, cy) { // same maths as kinematics.py
      const k = { l1: 0.105, l2: 0.098, sh: 0.085, ch: 0.2, d: 0.15, hf: 62.2, vf: 48.8 };
      const nx = (cx - W / 2) / (W / 2), ny = (cy - H / 2) / (H / 2);
      const yaw = Math.atan(nx * Math.tan((k.hf * Math.PI) / 360)) * 180 / Math.PI;
      const z = k.ch - k.d * ny * Math.tan((k.vf * Math.PI) / 360) - k.sh;
      const reach = k.d / Math.max(0.2, Math.cos((yaw * Math.PI) / 180));
      let x = reach, y = z;
      const dist = Math.hypot(x, y), reachable = dist <= (k.l1 + k.l2);
      if (!reachable) { const s = 0.98 * (k.l1 + k.l2) / dist; x *= s; y *= s; }
      const c2 = Math.max(-1, Math.min(1, (x * x + y * y - k.l1 ** 2 - k.l2 ** 2) / (2 * k.l1 * k.l2)));
      const t2 = Math.atan2(-Math.sqrt(1 - c2 * c2), c2);
      const t1 = Math.atan2(y, x) - Math.atan2(k.l2 * Math.sin(t2), k.l1 + k.l2 * Math.cos(t2));
      const deg = (r) => (r * 180) / Math.PI;
      return { base: 90 - yaw, shoulder: deg(t1), elbow: 180 + deg(t2), reachable };
    }

    async cut(det) {
      const t0 = performance.now();
      const [cx, cy] = det.center;
      const sol = this.solve(cx, cy);
      this.target = { center: det.center, label: det.label, angles: sol, reachable: sol.reachable };
      this.busy = true; const prev = this.state; this.state = "cutting"; this.stats.cut_attempts++;
      try {
        this.halt();
        await this.moveTo({ cutter: 95 });
        await this.moveTo({ base: sol.base });
        await this.moveTo({ shoulder: sol.shoulder, elbow: sol.elbow });
        await this.moveTo({ cutter: 25 });
        await sleep(400); this.check();
        // remove leaf nearest the target
        let best = null, bd = 60;
        for (const L of this.truth) { const d = Math.hypot(L.cx - cx, L.cy - cy); if (d < bd) { bd = d; best = L; } }
        if (best) this.removed.add(best.i);
        await this.moveTo({ cutter: 95 });
        await this.moveTo(POSES.scan);
        const overall = performance.now() - t0 + this.stats.inference_ms;
        this.overallHist.push(overall); if (this.overallHist.length > 20) this.overallHist.shift();
        this.stats.overall_ms = Math.round(overall);
        this.stats.overall_avg_ms = Math.round(this.overallHist.reduce((a, b) => a + b, 0) / this.overallHist.length);
        this.stats.leaves_removed++;
        this.stats.by_disease[det.label] = (this.stats.by_disease[det.label] || 0) + 1;
        this.event("cut", `Removed ${det.label} leaf (${Math.round(det.confidence * 100)}%) in ${Math.round(overall)} ms`);
        return true;
      } catch (e) {
        if (e instanceof Stop) { this.event("warn", "Cut cancelled by a safety stop"); return false; }
        throw e;
      } finally {
        this.busy = false; this.target = null;
        if (this.state === "cutting") this.state = prev === "cutting" ? "idle" : prev;
      }
    }

    infected(inReach = false) {
      return this.detections
        .filter((d) => d.status === "infected" && (!inReach || Math.abs(d.center[0] - W / 2) <= 0.3 * W))
        .sort((a, b) => b.confidence - a.confidence);
    }

    async wait(ms) {
      const end = Date.now() + ms;
      while (Date.now() < end) { if (this.mode !== "auto") throw new Stop(); this.check(); await sleep(30); }
    }

    async autoLoop() {
      try { await this.moveTo(POSES.scan); } catch { /* ignore */ }
      while (this.mode === "auto" && this.running) {
        try {
          this.check();
          if (this.env.rain) { this.setTracks("stop", 0); this.state = "paused: rain"; await this.wait(500); continue; }
          this.state = "patrolling"; this.setTracks("forward", 0.45);
          await this.wait(800);
          this.setTracks("stop", 0); await this.wait(400);
          this.state = "scanning";
          let cuts = 0;
          for (let k = 0; k < 3 && cuts < 3; k++) {
            await this.wait(150);
            const hits = this.infected(true);
            if (hits.length && await this.cut(hits[0])) cuts++;
            this.state = "scanning";
          }
        } catch (e) {
          this.setTracks("stop", 0);
          if (this.mode === "auto" && !this.safe()) { await sleep(200); continue; }
          break;
        }
      }
      this.setTracks("stop", 0);
      if (this.safe()) this.state = "idle";
    }

    // -------------------------------------------------------- API
    status(since) {
      const dets = this.detections.map((d) => ({ ...d }));
      return {
        t: Date.now() / 1000, sim: true, demo: true, uptime: Math.round((Date.now() - this.started) / 1000),
        mode: this.mode, state: this.state, estop: this.estop, fire_alarm: this.fire, safe: this.safe(), busy: this.busy,
        env: { ...this.env }, drive: { ...this.drive },
        arm: { angles: Object.fromEntries(JOINTS.map((j) => [j, Math.round(this.angles[j] * 10) / 10])), moving: this.moving, limits: LIMITS },
        camera: { backend: "demo", width: W, height: H, fps: 30 },
        ai: { backend: "mock", model: "demo", enabled: this.aiEnabled, confidence: this.confidence, classes: [...DISEASES, "healthy"], targets_in_model: DISEASES },
        detections: dets, infected_in_view: dets.filter((d) => d.status === "infected").length,
        target: this.target, stats: { ...this.stats, vision_fps: 8 }, cpu_temp: null,
        events: this.events.filter((e) => e.id > since),
      };
    }

    async request(method, path, body = {}) {
      await sleep(15);
      const [route, query] = path.split("?");
      const fail = (msg) => { throw new Error(msg); };
      const needManual = () => {
        if (this.mode !== "manual") fail("Switch to manual mode first");
        if (!this.safe()) fail("Robot is stopped by a safety alarm");
        if (this.busy) fail("Arm is busy");
      };
      if (method === "GET" && route === "/api/status") return this.status(Number(new URLSearchParams(query).get("since") || 0));
      if (method === "GET" && route === "/api/health") return { ok: true, name: "StrawShield", sim: true };
      switch (route) {
        case "/api/drive": {
          if (body.action === "stop") { this.setTracks("stop", 0); if (this.state.startsWith("driving")) this.state = "idle"; return { ok: true }; }
          needManual();
          this.setTracks(body.action, body.speed ?? 0.6);
          this.deadline = Date.now() + 700;
          this.state = "driving " + body.action;
          return { ok: true };
        }
        case "/api/arm/servo": needManual(); this.moveTo({ [body.joint]: Number(body.angle) }).catch(() => {}); return { ok: true };
        case "/api/arm/pose": needManual(); this.moveTo(POSES[body.name] || POSES.home).catch(() => {}); return { ok: true };
        case "/api/arm/cutter": needManual(); this.moveTo({ cutter: body.action === "open" ? 95 : 25 }).catch(() => {}); return { ok: true };
        case "/api/arm/cut": {
          needManual();
          const det = body.index != null ? this.detections[body.index] : this.infected()[0];
          if (!det) fail("No infected leaf in view");
          this.cut(det);
          return { ok: true };
        }
        case "/api/mode":
          if (body.mode === this.mode) return { ok: true };
          if (body.mode === "auto") {
            if (!this.safe()) fail("Clear the safety alarm before starting auto mode");
            this.mode = "auto"; this.aiEnabled = true;
            this.event("info", "Auto mode started: patrolling the row");
            this.autoLoop();
          } else { this.mode = "manual"; this.setTracks("stop", 0); if (this.safe()) this.state = "idle"; this.event("info", "Manual mode"); }
          return { ok: true };
        case "/api/estop":
          if (body.engaged && !this.estop) { this.estop = true; this.mode = "manual"; this.halt(); this.state = "e-stop"; this.event("alert", "Emergency stop engaged"); }
          else if (!body.engaged && this.estop) { this.estop = false; this.state = this.fire ? "fire alarm" : "idle"; this.event("info", "Emergency stop released"); }
          return { ok: true };
        case "/api/alarm/reset":
          if (this.env.flame) { this.event("warn", "Flame is still detected, so the alarm can't be cleared yet"); return { ok: true }; }
          if (this.fire) { this.fire = false; this.state = this.estop ? "e-stop" : "idle"; this.event("info", "Fire alarm cleared"); }
          return { ok: true };
        case "/api/ai":
          if ("enabled" in body) { if (!body.enabled && this.mode === "auto") fail("Auto mode needs detection on"); this.aiEnabled = !!body.enabled; }
          if ("confidence" in body) this.confidence = Math.max(0.05, Math.min(0.95, Number(body.confidence)));
          return { ok: true };
        case "/api/sim/sensors":
          for (const k of ["flame", "rain", "dark"]) if (k in body) {
            const v = !!body[k];
            if (v !== this.env[k]) {
              this.env[k] = v;
              if (k === "flame" && v) { this.fire = true; this.mode = "manual"; this.halt(); this.state = "fire alarm"; this.event("alert", "Flame detected: robot stopped. Clear the alarm when it's safe."); }
              if (k === "rain") this.event(v ? "warn" : "info", v ? "Rain detected" : "Rain stopped");
              if (k === "dark") this.event(v ? "warn" : "info", v ? "Light is low: detection accuracy drops below 400 lux" : "Light level is good again");
            }
          }
          return { ok: true };
        default: fail("Unknown command " + route);
      }
      return { ok: true };
    }
  }

  window.DemoRobot = DemoRobot;
})();
