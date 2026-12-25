/* ==========================================================================
   CAMERA_RIG v2 — Deterministic Virtual 2D/2.5D Camera for HyperFrames
   Zero requestAnimationFrame; pure function of composition time `t`.
   API:
     - config: { zoomInterp: "log" | "linear" }
     - clamp, lerp, smoothstep, EASINGS, cubicBezier
     - evalCamera, evalCameraSmooth, toTransform
     - focusRect, beatPunch, parallaxTransform
     - cameraVelocity, motionBlurPx, organicDrift, impactShake, composeCamera
   ========================================================================== */
(() => {
  const clamp = (v, min = 0, max = 1) => Math.max(min, Math.min(max, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const smoothstep = (e0, e1, x) => {
    const t = clamp((x - e0) / (e1 - e0));
    return t * t * (3 - 2 * t);
  };

  function cubicBezier(x1, y1, x2, y2) {
    const cx = 3 * x1;
    const bx = 3 * (x2 - x1) - cx;
    const ax = 1 - cx - bx;
    const cy = 3 * y1;
    const by = 3 * (y2 - y1) - cy;
    const ay = 1 - cy - by;

    const sampleX = (u) => ((ax * u + bx) * u + cx) * u;
    const sampleY = (u) => ((ay * u + by) * u + cy) * u;
    const sampleDX = (u) => (3 * ax * u + 2 * bx) * u + cx;

    return (t) => {
      const x = clamp(t);
      if (x <= 0) return 0;
      if (x >= 1) return 1;
      let u = x;
      for (let i = 0; i < 6; i += 1) {
        const err = sampleX(u) - x;
        if (Math.abs(err) < 1e-6) return sampleY(u);
        const dx = sampleDX(u);
        if (Math.abs(dx) < 1e-6) break;
        u -= err / dx;
      }
      let lo = 0;
      let hi = 1;
      u = x;
      for (let i = 0; i < 12; i += 1) {
        const sx = sampleX(u);
        if (Math.abs(sx - x) < 1e-6) break;
        if (x > sx) lo = u;
        else hi = u;
        u = 0.5 * (lo + hi);
      }
      return sampleY(u);
    };
  }

  const EASINGS = {
    linear: (t) => clamp(t),
    sineInOut: (t) => -(Math.cos(Math.PI * clamp(t)) - 1) / 2,
    power2In: (t) => {
      const x = clamp(t);
      return x * x;
    },
    power2Out: (t) => {
      const x = clamp(t);
      return 1 - (1 - x) * (1 - x);
    },
    easeInOut: (t) => {
      const x = clamp(t);
      return x < 0.5 ? 2 * x * x : 1 - ((-2 * x + 2) ** 2) / 2;
    },
    power3Out: (t) => 1 - (1 - clamp(t)) ** 3,
    power3InOut: (t) => {
      const x = clamp(t);
      return x < 0.5 ? 4 * x * x * x : 1 - ((-2 * x + 2) ** 3) / 2;
    },
    power4Out: (t) => 1 - (1 - clamp(t)) ** 4,
    expoIn: (t) => {
      const x = clamp(t);
      return x === 0 ? 0 : 2 ** (10 * x - 10);
    },
    expoOut: (t) => {
      const x = clamp(t);
      return x === 1 ? 1 : 1 - 2 ** (-10 * x);
    },
    expoInOut: (t) => {
      const x = clamp(t);
      if (x === 0 || x === 1) return x;
      return x < 0.5 ? 2 ** (20 * x - 10) / 2 : (2 - 2 ** (-20 * x + 10)) / 2;
    },
    circInOut: (t) => {
      const x = clamp(t);
      return x < 0.5
        ? (1 - Math.sqrt(1 - (2 * x) ** 2)) / 2
        : (Math.sqrt(1 - (-2 * x + 2) ** 2) + 1) / 2;
    },
    backOut: (t) => {
      const c1 = 1.70158;
      const c3 = c1 + 1;
      const x = clamp(t);
      return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2;
    },
    backInOut: (t) => {
      const c1 = 1.70158;
      const c2 = c1 * 1.525;
      const x = clamp(t);
      return x < 0.5
        ? ((2 * x) ** 2 * ((c2 + 1) * 2 * x - c2)) / 2
        : ((2 * x - 2) ** 2 * ((c2 + 1) * (2 * x - 2) + c2) + 2) / 2;
    },
    elasticOut: (t) => {
      const x = clamp(t);
      if (x === 0 || x === 1) return x;
      const c4 = (2 * Math.PI) / 4.2;
      return 2 ** (-10 * x) * Math.sin((x * 10 - 0.75) * c4) + 1;
    },
  };

  const DEFAULTS = {
    x: 0,
    y: 0,
    zoom: 1,
    rotate: 0,
    skewX: 0,
    perspective: 1400,
    rotX: 0,
    rotY: 0,
  };

  const CHANNELS = Object.keys(DEFAULTS);
  const config = { zoomInterp: "log" };
  const sortCache = new WeakMap();

  function getSorted(keyframes) {
    const cached = sortCache.get(keyframes);
    if (cached && cached.len === keyframes.length) return cached.sorted;
    const sorted = keyframes.slice().sort((a, b) => a.t - b.t);
    sortCache.set(keyframes, { len: keyframes.length, sorted });
    return sorted;
  }

  function resolveEase(ease) {
    if (typeof ease === "function") return ease;
    if (Array.isArray(ease) && ease.length === 4) {
      return cubicBezier(ease[0], ease[1], ease[2], ease[3]);
    }
    return EASINGS[ease] || EASINGS.easeInOut;
  }

  function interpZoom(a, b, u, mode) {
    if (mode === "linear") return lerp(a, b, u);
    const la = Math.log(Math.max(1e-4, a));
    const lb = Math.log(Math.max(1e-4, b));
    return Math.exp(lerp(la, lb, u));
  }

  /**
   * Evaluate a sorted array of camera keyframes [{ t, x, y, zoom, rotate, skewX, perspective, rotX, rotY, ease, cut, zoomInterp }].
   */
  function evalCamera(keyframes, t, stageW = 1920, stageH = 1080) {
    if (!keyframes || keyframes.length === 0) {
      return { ...DEFAULTS, transform: "none" };
    }
    const sorted = getSorted(keyframes);
    if (t <= sorted[0].t) {
      const state = { ...DEFAULTS, ...sorted[0] };
      return { ...state, transform: toTransform(state, stageW, stageH) };
    }
    const last = sorted[sorted.length - 1];
    if (t >= last.t) {
      const state = { ...DEFAULTS, ...last };
      return { ...state, transform: toTransform(state, stageW, stageH) };
    }

    let prev = sorted[0];
    let next = last;
    for (let i = 0; i < sorted.length - 1; i += 1) {
      if (t >= sorted[i].t && t <= sorted[i + 1].t) {
        prev = sorted[i];
        next = sorted[i + 1];
        break;
      }
    }

    if (next.cut) {
      const state = { ...DEFAULTS, ...prev };
      return { ...state, transform: toTransform(state, stageW, stageH) };
    }

    const span = Math.max(1e-6, next.t - prev.t);
    const u = resolveEase(next.ease)((t - prev.t) / span);
    const zMode = next.zoomInterp || config.zoomInterp;
    const state = {};
    for (let i = 0; i < CHANNELS.length; i += 1) {
      const key = CHANNELS[i];
      const a = prev[key] ?? DEFAULTS[key];
      const b = next[key] ?? DEFAULTS[key];
      state[key] = key === "zoom" ? interpZoom(a, b, u, zMode) : lerp(a, b, u);
    }
    return { ...state, transform: toTransform(state, stageW, stageH) };
  }

  /**
   * Cubic Hermite camera evaluator with continuous velocity and zero overshoot at extrema / hold keyframes.
   */
  function evalCameraSmooth(keyframes, t, stageW = 1920, stageH = 1080) {
    if (!keyframes || keyframes.length === 0) {
      return { ...DEFAULTS, transform: "none" };
    }
    const sorted = getSorted(keyframes);
    if (t <= sorted[0].t) {
      const state = { ...DEFAULTS, ...sorted[0] };
      return { ...state, transform: toTransform(state, stageW, stageH) };
    }
    const last = sorted[sorted.length - 1];
    if (t >= last.t) {
      const state = { ...DEFAULTS, ...last };
      return { ...state, transform: toTransform(state, stageW, stageH) };
    }

    let idx = 0;
    for (let i = 0; i < sorted.length - 1; i += 1) {
      if (t >= sorted[i].t && t <= sorted[i + 1].t) {
        idx = i;
        break;
      }
    }
    const prev = sorted[idx];
    const next = sorted[idx + 1];
    if (next.cut) {
      const state = { ...DEFAULTS, ...prev };
      return { ...state, transform: toTransform(state, stageW, stageH) };
    }

    const h = Math.max(1e-6, next.t - prev.t);
    const s = clamp((t - prev.t) / h);
    const s2 = s * s;
    const s3 = s2 * s;
    const h00 = 2 * s3 - 3 * s2 + 1;
    const h10 = s3 - 2 * s2 + s;
    const h01 = -2 * s3 + 3 * s2;
    const h11 = s3 - s2;

    const getVal = (kf, key) => {
      const v = kf[key] ?? DEFAULTS[key];
      return key === "zoom" ? Math.log(Math.max(1e-4, v)) : v;
    };

    const getTangent = (i, key) => {
      if (i <= 0 || i >= sorted.length - 1) return 0;
      const k = sorted[i];
      if (k.hold || k.cut || sorted[i + 1].cut) return 0;
      const pPrev = getVal(sorted[i - 1], key);
      const pCurr = getVal(k, key);
      const pNext = getVal(sorted[i + 1], key);
      const d1 = pCurr - pPrev;
      const d2 = pNext - pCurr;
      if (d1 * d2 <= 0) return 0;
      const dt = Math.max(1e-6, sorted[i + 1].t - sorted[i - 1].t);
      return (pNext - pPrev) / dt;
    };

    const state = {};
    for (let i = 0; i < CHANNELS.length; i += 1) {
      const key = CHANNELS[i];
      const p0 = getVal(prev, key);
      const p1 = getVal(next, key);
      const m0 = getTangent(idx, key);
      const m1 = getTangent(idx + 1, key);
      const v = h00 * p0 + h10 * h * m0 + h01 * p1 + h11 * h * m1;
      state[key] = key === "zoom" ? Math.exp(v) : v;
    }
    return { ...state, transform: toTransform(state, stageW, stageH) };
  }

  function toTransform(cam, stageW = 1920, stageH = 1080) {
    const cx = stageW * 0.5;
    const cy = stageH * 0.5;
    const tx = -cam.x;
    const ty = -cam.y;
    const parts = [];
    if (cam.perspective && (cam.rotX || cam.rotY)) {
      parts.push(`perspective(${cam.perspective.toFixed(0)}px)`);
    }
    parts.push(`translate3d(${cx.toFixed(2)}px, ${cy.toFixed(2)}px, 0)`);
    parts.push(`scale(${cam.zoom.toFixed(5)})`);
    if (cam.rotate) parts.push(`rotate(${cam.rotate.toFixed(3)}deg)`);
    if (cam.skewX) parts.push(`skewX(${cam.skewX.toFixed(3)}deg)`);
    if (cam.rotX) parts.push(`rotateX(${cam.rotX.toFixed(3)}deg)`);
    if (cam.rotY) parts.push(`rotateY(${cam.rotY.toFixed(3)}deg)`);
    parts.push(`translate3d(${(-cx + tx).toFixed(2)}px, ${(-cy + ty).toFixed(2)}px, 0)`);
    return parts.join(" ");
  }

  /**
   * Compute { x, y, zoom } to frame a target rectangle { x, y, width, height }.
   * Optional 5th arg: { anchorX = 0.5, anchorY = 0.5, offsetX = 0, offsetY = 0 }.
   */
  function focusRect(rect, stageW = 1920, stageH = 1080, padding = 0.88, opts = null) {
    const zx = (stageW * padding) / Math.max(1, rect.width);
    const zy = (stageH * padding) / Math.max(1, rect.height);
    const zoom = Math.min(zx, zy);
    const ax = opts && opts.anchorX !== undefined ? opts.anchorX : 0.5;
    const ay = opts && opts.anchorY !== undefined ? opts.anchorY : 0.5;
    const ox = opts && opts.offsetX !== undefined ? opts.offsetX : 0;
    const oy = opts && opts.offsetY !== undefined ? opts.offsetY : 0;
    const x = rect.x + rect.width * 0.5 - stageW * ax + ox;
    const y = rect.y + rect.height * 0.5 - stageH * ay + oy;
    return { x, y, zoom };
  }

  function beatPunch(t, beatTimes = [], strength = 1, decay = 8.5) {
    let val = 0;
    for (let i = 0; i < beatTimes.length; i += 1) {
      if (beatTimes[i] > t) break;
      const dt = t - beatTimes[i];
      if (dt >= 0 && dt < 0.8) {
        val = Math.max(val, strength * Math.exp(-dt * decay));
      }
    }
    return val;
  }

  function parallaxTransform(cam, depth = 1) {
    const px = -cam.x * (depth - 1);
    const py = -cam.y * (depth - 1);
    return `translate3d(${px.toFixed(2)}px, ${py.toFixed(2)}px, 0)`;
  }

  function cameraVelocity(keyframes, t, opts = {}) {
    const fps = opts.fps || 30;
    const smooth = opts.smooth !== false;
    const stageW = opts.stageW || 1920;
    const stageH = opts.stageH || 1080;
    const dt = 1 / fps;
    const evalFn = smooth ? evalCameraSmooth : evalCamera;
    const c0 = evalFn(keyframes, t, stageW, stageH);
    const c1 = evalFn(keyframes, t - dt, stageW, stageH);
    const c2 = evalFn(keyframes, t + dt, stageW, stageH);
    const span = 2 * dt;
    const vx = ((c2.x - c1.x) / span) * c0.zoom;
    const vy = ((c2.y - c1.y) / span) * c0.zoom;
    const vzoom = (Math.log(Math.max(1e-4, c2.zoom)) - Math.log(Math.max(1e-4, c1.zoom))) / span;
    const speedPx = Math.hypot(vx, vy) + Math.abs(vzoom) * 0.5 * Math.hypot(stageW, stageH);
    return { vx, vy, vzoom, speedPx };
  }

  function motionBlurPx(speedPx, shutter = 0.5, fps = 30, max = 40) {
    return Math.min(max, (Math.max(0, speedPx) * shutter) / Math.max(1, fps));
  }

  function hashSeed(n) {
    let x = (n | 0) ^ 0x9e3779b9;
    x = Math.imul(x ^ (x >>> 16), 0x85ebca6b);
    x = Math.imul(x ^ (x >>> 13), 0xc2b2ae35);
    return ((x ^ (x >>> 16)) >>> 0) / 4294967296;
  }

  function organicDrift(t, opts = {}) {
    const seed = opts.seed ?? 1;
    const ampX = opts.ampX ?? 3;
    const ampY = opts.ampY ?? 2;
    const ampRot = opts.ampRot ?? 0.15;
    const freq = opts.freq ?? 0.18;
    const w1 = 2 * Math.PI * freq;
    const w2 = w1 * 1.618;
    const w3 = w1 * 2.414;
    const p1 = hashSeed(seed * 13 + 1) * 6.28318;
    const p2 = hashSeed(seed * 13 + 2) * 6.28318;
    const p3 = hashSeed(seed * 13 + 3) * 6.28318;
    const x = ampX * (0.55 * Math.sin(w1 * t + p1) + 0.3 * Math.sin(w2 * t + p2) + 0.15 * Math.sin(w3 * t + p3));
    const y = ampY * (0.55 * Math.cos(w1 * t + p2) + 0.3 * Math.sin(w2 * t + p3) + 0.15 * Math.cos(w3 * t + p1));
    const rotate = ampRot * (0.6 * Math.sin(w1 * t + p3) + 0.4 * Math.cos(w2 * t + p1));
    return { x, y, rotate };
  }

  function impactShake(t, impacts = [], opts = {}) {
    const amp = opts.amp ?? 14;
    const decay = opts.decay ?? 9;
    const freq = opts.freq ?? 22;
    const seed = opts.seed ?? 1;
    const win = opts.window ?? 0.6;
    let x = 0;
    let y = 0;
    let rotate = 0;
    for (let i = 0; i < impacts.length; i += 1) {
      const dt = t - impacts[i];
      if (dt >= 0 && dt < win) {
        const env = amp * Math.exp(-dt * decay);
        const phase = hashSeed(seed + i * 7) * 6.28318;
        x += env * Math.sin(2 * Math.PI * freq * dt + phase);
        y += env * 0.78 * Math.cos(2 * Math.PI * freq * 1.31 * dt + phase);
        rotate += (env / Math.max(1, amp)) * 0.65 * Math.sin(2 * Math.PI * freq * 0.85 * dt + phase);
      }
    }
    return { x, y, rotate };
  }

  function composeCamera(base, ...offsets) {
    const out = { ...DEFAULTS, ...base };
    for (let i = 0; i < offsets.length; i += 1) {
      const off = offsets[i];
      if (!off) continue;
      if (off.x) out.x += off.x;
      if (off.y) out.y += off.y;
      if (off.rotate) out.rotate += off.rotate;
      if (off.skewX) out.skewX += off.skewX;
      if (off.rotX) out.rotX += off.rotX;
      if (off.rotY) out.rotY += off.rotY;
      if (off.zoomMul) out.zoom *= off.zoomMul;
    }
    return { ...out, transform: toTransform(out) };
  }

  window.CAMERA_RIG = {
    config,
    clamp,
    lerp,
    smoothstep,
    EASINGS,
    cubicBezier,
    evalCamera,
    evalCameraSmooth,
    toTransform,
    focusRect,
    beatPunch,
    parallaxTransform,
    cameraVelocity,
    motionBlurPx,
    organicDrift,
    impactShake,
    composeCamera,
  };
})();
