'use strict';
(() => {
  const CutPilot = window.CutPilot;
  const { C, $, S, api, actions } = CutPilot;
  const { FPS, SAMPLES } = C;

  const pCanvas = $('programCanvas');
  const pctx = pCanvas.getContext('2d', { alpha: false });
  const scratch = document.createElement('canvas');
  scratch.width = 1920; scratch.height = 1080;
  const sctx = scratch.getContext('2d', { alpha: false });
  const cardSurface = document.createElement('canvas');
  cardSurface.width = 1920; cardSurface.height = 1080;
  const cardCtx = cardSurface.getContext('2d');
  const glyphCtx = document.createElement('canvas').getContext('2d');

  const exactImg = $('exactFrame');
  const stage = $('stage');
  const stageShell = $('stageShell');
  const hitRoot = $('stageHits');
  const annCanvas = $('annotateCanvas');
  const actx = annCanvas.getContext('2d');

  // Detached <video> elements (never display:none in DOM) so WebView2/Chromium decodes reliably
  const videoSlots = Array.from({ length: 2 }, () => {
    const video = document.createElement('video');
    video.muted = true;
    video.playsInline = true;
    video.preload = 'auto';
    const slot = { video, id: null, source: null, target: -1, confirmed: -1, playing: false, listening: false };
    video.addEventListener('loadeddata', () => {
      if (!S.transport?.playing) drawProgram();
    });
    return slot;
  });

  const visualCache = new Map();
  const logoSources = new Map();
  const titleAtlases = new Map();

  let proofCtrl = null;
  let proofTimer = null;
  let proofGen = 0;
  let exactFrame = -1;
  let audioCtx = null;
  let audioBuf = null;
  let audioHash = null;
  let audioSrcNode = null;
  let rafId = null;

  // Annotation state
  let annActive = false;
  let annTool = 'pen';
  let annColor = '#FF3B30';
  let annStrokes = [];
  let annDrawing = null;

  function setQualityBadge(msg) {
    const el = $('qualityBadge');
    if (!el) return;
    el.textContent = msg || '';
    el.hidden = !msg;
  }

  function fitStage() {
    if (!stage || !stageShell) return;
    const rect = stageShell.getBoundingClientRect();
    let scale = rect.width / 1920;
    if (S.viewerZoom === '0.5') scale = 0.5;
    else if (S.viewerZoom === '1') scale = 1;
    stage.style.transform = `scale(${scale})`;
  }

  function reset() {
    stop(false);
    proofGen++;
    if (proofTimer) { clearTimeout(proofTimer); proofTimer = null; }
    if (proofCtrl) { proofCtrl.abort(); proofCtrl = null; }
    exactFrame = -1;
    exactImg.hidden = true;
    exactImg.removeAttribute('src');
    setQualityBadge('');
    for (const slot of videoSlots) {
      slot.video.pause();
      slot.playing = false;
      slot.id = null;
      slot.source = null;
      slot.target = -1;
      slot.confirmed = -1;
      slot.video.removeAttribute('src');
      try { slot.video.load(); } catch {}
    }
    visualCache.clear();
    logoSources.clear();
    titleAtlases.clear();
    audioBuf = null;
    audioHash = null;
    annStrokes = [];
    redrawAnnotations();
  }

  function setSlotSource(slot, source) {
    if (slot.source === source) return;
    slot.video.pause();
    slot.playing = false;
    slot.source = source;
    slot.target = -1;
    slot.confirmed = -1;
    slot.video.src = source;
    slot.video.load();
  }

  function preloadSource(source) {
    if (!source) return;
    for (const slot of videoSlots) {
      slot.id = null;
      setSlotSource(slot, source);
    }
  }

  function syncSlot(slot, s, play) {
    const { video } = slot;
    const seg = S.cfg?.segments.find(v => v.id === s.id);
    const time = (s.sourceFrame + 0.4) / FPS;
    if (video.readyState === 0) return;
    if (!play && slot.playing) {
      video.pause();
      slot.playing = false;
    }
    if (play) {
      const rate = seg ? seg.speed : 1;
      if (Math.abs(video.playbackRate - rate) > 0.005) {
        try { video.playbackRate = rate; } catch {}
      }
      if (!slot.playing) {
        slot.playing = true;
        video.play().catch(() => { slot.playing = false; });
      }
    }
    if ((!play && slot.target !== s.sourceFrame) || Math.abs(video.currentTime - time) > (play ? 0.1 : 0.015)) {
      slot.target = s.sourceFrame;
      slot.confirmed = -1;
      try { video.currentTime = time; } catch {}
      const srcSnap = slot.source;
      if (video.requestVideoFrameCallback) {
        video.requestVideoFrameCallback((_, data) => {
          if (slot.source !== srcSnap) return;
          slot.confirmed = Math.floor(data.mediaTime * FPS + 0.01);
          if ((!S.transport?.playing || S.transport.dir < 0) && slot.confirmed === slot.target) {
            drawProgram();
          }
        });
      }
    }
    if (!video.seeking && video.readyState >= 2 && Math.floor(video.currentTime * FPS + 0.01) === s.sourceFrame &&
        (!video.requestVideoFrameCallback || (slot.confirmed < 0 && slot.target !== s.sourceFrame))) {
      slot.confirmed = s.sourceFrame;
    }
    if (!slot.listening) {
      slot.listening = true;
      video.addEventListener('seeked', () => {
        slot.confirmed = Math.floor(video.currentTime * FPS + 0.01);
        if (!S.transport?.playing || S.transport.dir < 0) drawProgram();
      });
    }
  }

  function drawBox(ctx, b) {
    ctx.beginPath();
    for (const [i, p] of C.chamfer(b).entries()) {
      if (i) ctx.lineTo(p.x, p.y);
      else ctx.moveTo(p.x, p.y);
    }
    ctx.closePath();
  }

  function drawVignette(ctx, b, strength, start = 0.35) {
    const radius = Math.hypot(b.w, b.h) / 2;
    const cx = b.x + b.w / 2, cy = b.y + b.h / 2;
    const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, radius);
    grad.addColorStop(start, 'transparent');
    grad.addColorStop(1, `rgba(0,0,0,${strength})`);
    ctx.fillStyle = grad;
    ctx.fillRect(b.x, b.y, b.w, b.h);
  }

  function drawGameplay(ctx, video, pic, alpha = 1) {
    if (!video || video.readyState < 2) return;
    const cr = pic.crop || C.UNIT;
    const b = pic.box || C.FULL;
    const g = pic.grade || {};
    const full = b.x === 0 && b.y === 0 && b.w === 1920 && b.h === 1080;
    const vw = video.videoWidth || 1920, vh = video.videoHeight || 1080;
    const src = [cr.x * vw, cr.y * vh, cr.w * vw, cr.h * vh];

    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'high';

    const filters = [];
    if (g.contrast !== undefined && g.contrast !== 1) filters.push(`contrast(${g.contrast})`);
    if (g.brightness) filters.push(`brightness(${1 + 2 * g.brightness})`);
    if (g.saturation !== undefined && g.saturation !== 1) filters.push(`saturate(${g.saturation})`);
    if (g.blur) filters.push(`blur(${g.blur}px)`);

    if (!full) {
      ctx.filter = [...filters, 'blur(22px)', 'brightness(0.72)', 'saturate(0.85)'].join(' ');
      ctx.drawImage(video, ...src, -20, -20, 1960, 1120);
      ctx.filter = 'none';
      drawBox(ctx, b);
      ctx.clip();
    }

    ctx.filter = filters.join(' ') || 'none';
    ctx.drawImage(video, ...src, b.x, b.y, b.w, b.h);
    ctx.filter = 'none';

    if (g.light > 0) {
      ctx.fillStyle = `rgba(255,255,255,${0.32 * g.light})`;
      ctx.fillRect(b.x, b.y, b.w, b.h);
    }
    if (g.vignette > 0) {
      drawVignette(ctx, b, 0.72 * g.vignette, 0.35);
    }
    ctx.restore();
  }

  function drawBorder(ctx, item, box) {
    const { x, y, w, h } = box;
    const c = Math.min(21, w / 2, h / 2);
    ctx.save();
    drawBox(ctx, box);
    ctx.strokeStyle = item.accentColor + 'EB';
    ctx.lineWidth = 3;
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x, y + Math.min(72, h));
    ctx.lineTo(x, y + c);
    ctx.lineTo(x + c, y);
    ctx.lineTo(x + Math.min(81, w), y);
    ctx.strokeStyle = item.secondaryColor;
    ctx.lineWidth = 5;
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x + w - Math.min(81, w), y + h);
    ctx.lineTo(x + w - c, y + h);
    ctx.lineTo(x + w, y + h - c);
    ctx.lineTo(x + w, y + h - Math.min(78, h));
    ctx.strokeStyle = '#FFB347';
    ctx.stroke();
    ctx.restore();
  }

  function loadImage(src) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error('No se pudo decodificar la imagen'));
      img.src = src;
    });
  }

  function browserMeasure(text, s) {
    glyphCtx.font = `${s.italic ? 'italic ' : ''}${s.weight} ${s.size}px "${s.family}"`;
    const m = glyphCtx.measureText(text);
    return Math.max(m.width, (m.actualBoundingBoxLeft || 0) + (m.actualBoundingBoxRight || 0)) +
      [...text].length * (s.tracking || 0) + (s.strokeWidth || 0);
  }

  function visualLogo(item) {
    if (item.mode !== 1 && item.type !== 'logo') return null;
    const asset = item.file || S.cfg?.meta?.logoSrc || '/engine-assets/default_logo.png';
    if (!logoSources.has(asset)) {
      const p = fetch(asset)
        .then(r => { if (!r.ok) throw new Error('Logo no disponible'); return r.blob(); })
        .then(blob => new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = reject;
          reader.readAsDataURL(blob);
        }))
        .catch(() => null);
      logoSources.set(asset, p);
    }
    return logoSources.get(asset);
  }

  function paintSig(item) {
    const { startFrame, endFrame, z, window: w, animIn, animOut, animInDur, animOutDur, segmentId, keyframes, ...paint } = item;
    return JSON.stringify([paint, S.cfg?.meta?.channelHandle || '', S.cfg?.meta?.channelSocials || '', S.cfg?.meta?.logoSrc || '']);
  }

  function titleArt(item) {
    const sig = JSON.stringify([item.text, item.color, item.intensity]);
    let entry = visualCache.get(item.id);
    if (entry?.sig !== sig) {
      entry = { sig, title: true, layout: C.titleLayout(item), bitmap: null, proofRequested: false };
      visualCache.set(item.id, entry);
    }
    entry.layout = C.titleLayout(item);
    if (!S.transaction && !entry.proofRequested) {
      entry.proofRequested = true;
      api.apiJson('/api/layout', {
        method: 'POST',
        body: JSON.stringify({ config: S.cfg, id: item.id, frame: Math.min(S.frame, Math.max(0, (S.timeline?.frames || 1) - 1)), generation: proofGen }),
      }).then(({ data }) => {
        if (!data.atlas) return null;
        if (!titleAtlases.has(data.atlas)) {
          if (titleAtlases.size >= 4) titleAtlases.delete(titleAtlases.keys().next().value);
          titleAtlases.set(data.atlas, loadImage(data.atlas).catch(e => { titleAtlases.delete(data.atlas); throw e; }));
        }
        return titleAtlases.get(data.atlas);
      }).then(bmp => {
        if (!bmp || visualCache.get(item.id) !== entry) return;
        entry.bitmap = bmp;
        if (!S.transport?.playing) drawProgram();
      }).catch(() => {});
    }
    return entry;
  }

  function requestVisualArt(item) {
    if (item.type === 'hfTitle') return titleArt(item);
    const sig = paintSig(item);
    let entry = visualCache.get(item.id);
    const needsLayout = entry?.sig !== sig;
    if (needsLayout) {
      entry = { sig, layout: null, bitmap: null, exact: false, proofRequested: false };
      visualCache.set(item.id, entry);
    }
    const isCurrent = () => visualCache.get(item.id) === entry;
    const onChanged = () => {
      if (isCurrent() && S.cfg) {
        drawProgram();
        if (!S.transport?.playing) paintEditor();
      }
    };
    if (needsLayout) {
      Promise.resolve(visualLogo(item))
        .then(logo => C.layout(item, browserMeasure, { logo, meta: S.cfg?.meta }))
        .then(async g => {
          if (!isCurrent() || entry.exact) return;
          entry.layout = { ...g, bounds: g.ink };
          const img = await loadImage('data:image/svg+xml;charset=utf-8,' + encodeURIComponent(C.svgDoc(g.markup, g.ink)));
          if (!isCurrent() || entry.exact) return;
          entry.bitmap = img;
          onChanged();
        })
        .catch(() => {});
    }
    if (!S.transaction && !entry.proofRequested) {
      entry.proofRequested = true;
      api.apiJson('/api/layout', {
        method: 'POST',
        body: JSON.stringify({ config: S.cfg, id: item.id, frame: Math.min(S.frame, Math.max(0, (S.timeline?.frames || 1) - 1)), generation: proofGen }),
      }).then(async ({ data }) => {
        if (!isCurrent() || !data.png) return;
        const img = await loadImage(data.png);
        if (!isCurrent()) return;
        entry.layout = data;
        entry.bitmap = img;
        entry.exact = true;
        onChanged();
      }).catch(() => {});
    }
    return entry;
  }

  function drawVisual(ctx, v, entry, domBox) {
    if (!entry?.bitmap || !entry?.layout || v.alpha <= 0) return;
    const anchor = entry.layout.pivot || C.center(entry.layout.bounds);
    const bounds = entry.layout.bounds;
    const pv = v.pivot || { x: 0, y: 0 };
    const piv = { x: anchor.x + pv.x, y: anchor.y + pv.y };
    ctx.save();
    ctx.globalAlpha = v.alpha;
    ctx.translate(piv.x + v.dx, piv.y + v.dy);
    ctx.scale(v.scale, v.scale);
    ctx.translate(-piv.x, -piv.y);
    if (entry.title) {
      const n = C.titleFrame(v.k, v.item.window.length);
      const tw = C.TITLE.w / 2, th = C.TITLE.h / 2;
      ctx.drawImage(entry.bitmap, (n % C.TITLE.columns) * tw, Math.floor(n / C.TITLE.columns) * th, tw, th, bounds.x, bounds.y, bounds.w, bounds.h);
    } else if (v.item.mode === 1 && domBox) {
      if (v.alpha === 1) {
        ctx.drawImage(entry.bitmap, bounds.x, bounds.y);
        drawBorder(ctx, v.item, domBox);
      } else {
        cardCtx.clearRect(0, 0, 1920, 1080);
        cardCtx.drawImage(entry.bitmap, bounds.x, bounds.y);
        drawBorder(cardCtx, v.item, domBox);
        ctx.drawImage(cardSurface, 0, 0, 1920, 1080);
      }
    } else {
      ctx.drawImage(entry.bitmap, bounds.x, bounds.y);
    }
    ctx.restore();
  }

  function drawProgram() {
    if (!S.cfg || !S.timeline || !S.timeline.frames) {
      pctx.fillStyle = '#070B28';
      pctx.fillRect(0, 0, 1920, 1080);
      if ($('viewerClipLabel')) $('viewerClipLabel').textContent = 'Empty project';
      if ($('timeReadout')) $('timeReadout').textContent = '00:00:00 / 00:00:00';
      return;
    }
    const state = C.evaluateFrame(S.cfg, S.timeline, S.frame);
    S.evaluated = state;
    if ($('timeReadout')) {
      $('timeReadout').textContent = `${actions.fmtTimecode(S.frame)} / ${actions.fmtTimecode(S.timeline.frames)}`;
    }
    const domSeg = state.dominant ? S.cfg.segments.find(s => s.id === state.dominant.id) : null;
    if ($('viewerClipLabel')) $('viewerClipLabel').textContent = domSeg ? actions.itemName(domSeg) : 'Sin clip activo';

    const advancing = Boolean(S.transport?.playing && S.transport.dir === 1);
    const used = new Set();
    const layers = [];
    for (const s of state.pictures) {
      const available = videoSlots.filter(v => !used.has(v));
      const free = available.filter(v => !state.pictures.some(p => p.id === v.id));
      const slot = available.find(v => v.id === s.id) || free.find(v => v.source === s.source) || free[0] || available[0];
      used.add(slot);
      if (slot.id !== s.id) { slot.id = s.id; slot.target = -1; slot.confirmed = -1; }
      setSlotSource(slot, s.source);
      syncSlot(slot, s, advancing);
      if (slot.video.readyState >= 2 && !slot.video.seeking && (advancing || slot.confirmed === s.sourceFrame)) {
        layers.push({ s, slot });
      }
    }
    const idle = videoSlots.find(slot => !used.has(slot));
    if (idle?.playing) { idle.video.pause(); idle.playing = false; }

    // Pre-warm visual entries even if video is still seeking
    const visualEntries = state.visuals
      .filter(v => !actions.isLaneHidden(v.kind))
      .map(v => ({ v, entry: requestVisualArt(v.item) }));

    // Avoid flashing blank navy while video seeks to target frame
    if (!layers.length) return;

    sctx.fillStyle = '#070B28';
    sctx.fillRect(0, 0, 1920, 1080);

    if (layers.length === 2) {
      const prevRun = S.timeline.runs[layers[0].s.run];
      if (prevRun?.cut?.type === 'wipe-left') {
        drawGameplay(sctx, layers[0].slot.video, layers[0].s, 1);
        sctx.save();
        const cutX = Math.round(1920 * (1 - layers[1].s.weight));
        sctx.beginPath();
        sctx.rect(cutX, 0, 1920 - cutX, 1080);
        sctx.clip();
        drawGameplay(sctx, layers[1].slot.video, layers[1].s, 1);
        sctx.restore();
      } else {
        drawGameplay(sctx, layers[0].slot.video, layers[0].s, 1);
        drawGameplay(sctx, layers[1].slot.video, layers[1].s, layers[1].s.weight);
      }
    } else {
      drawGameplay(sctx, layers[0].slot.video, layers[0].s, 1);
    }

    pctx.fillStyle = '#070B28';
    pctx.fillRect(0, 0, 1920, 1080);
    const punch = state.effects.find(e => e.type === 'zoom-punch')?.strength || 0;
    const z = 1 + 0.12 * punch;
    pctx.drawImage(scratch, 960 * (1 - z), 540 * (1 - z), 1920 * z, 1080 * z);

    for (const [type, rgba] of [['flash-orange', '255,107,26'], ['fade-black', '0,0,0'], ['fade-white', '255,255,255']]) {
      const st = state.effects.find(e => e.type === type)?.strength;
      if (st) {
        pctx.fillStyle = `rgba(${rgba},${st})`;
        pctx.fillRect(0, 0, 1920, 1080);
      }
    }

    for (const { v, entry } of visualEntries) {
      drawVisual(pctx, v, entry, state.dominant?.box);
    }
  }

  function queueProof() {
    if (proofTimer) { clearTimeout(proofTimer); proofTimer = null; }
    if (proofCtrl) { proofCtrl.abort(); proofCtrl = null; }
    exactImg.hidden = true;
    exactFrame = -1;
    if (!S.cfg || !S.timeline || !S.timeline.frames || S.transport?.playing) return;
    if (S.cfg.ui?.hiddenLanes?.length > 0) return;
    const gen = ++proofGen;
    const f = Math.min(S.frame, S.timeline.frames - 1);
    proofTimer = setTimeout(async () => {
      proofCtrl = new AbortController();
      try {
        const res = await fetch('/api/frame', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ config: S.cfg, frame: f, generation: gen }),
          signal: proofCtrl.signal,
        });
        if (!res.ok) {
          if (gen === proofGen) setQualityBadge('Vista previa provisional');
          return;
        }
        const data = await res.json();
        if (gen !== proofGen || S.transport?.playing || f !== Math.min(S.frame, S.timeline.frames - 1)) return;
        exactImg.src = data.png;
        await exactImg.decode();
        if (gen !== proofGen || S.transport?.playing || f !== Math.min(S.frame, S.timeline.frames - 1)) return;
        exactFrame = f;
        exactImg.hidden = false;
        setQualityBadge('');
      } catch (err) {
        if (err?.name !== 'AbortError' && gen === proofGen) {
          setQualityBadge('Vista previa provisional');
        }
      }
    }, 150);
  }

  function paintEditor() {
    if (!hitRoot) return;
    hitRoot.innerHTML = '';
    if (!S.evaluated || !S.cfg) return;
    for (const v of S.evaluated.visuals) {
      if (actions.isLaneHidden(v.kind)) continue;
      const b = v.item.box || (v.item.type === 'arrow' ? C.arrowGeometry(v.item).bounds : null);
      if (!b) continue;
      const sel = S.selected && S.selected.kind === v.kind && S.selected.id === v.item.id;
      const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      rect.setAttribute('x', b.x + v.dx);
      rect.setAttribute('y', b.y + v.dy);
      rect.setAttribute('width', b.w);
      rect.setAttribute('height', b.h);
      rect.setAttribute('fill', sel ? 'rgba(131,169,255,0.08)' : 'transparent');
      rect.setAttribute('stroke', sel ? '#83A9FF' : 'rgba(255,255,255,0.22)');
      rect.setAttribute('stroke-width', sel ? '3' : '1.5');
      rect.dataset.kind = v.kind;
      rect.dataset.id = v.item.id;
      hitRoot.appendChild(rect);
      if (sel && v.item.box && !actions.isLaneLocked(v.kind)) {
        const h = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
        h.setAttribute('cx', b.x + v.dx + b.w);
        h.setAttribute('cy', b.y + v.dy + b.h);
        h.setAttribute('r', '10');
        h.setAttribute('fill', '#83A9FF');
        h.dataset.handle = 'resize';
        h.dataset.kind = v.kind;
        h.dataset.id = v.item.id;
        hitRoot.appendChild(h);
      }
    }
  }

  function updateView() {
    drawProgram();
    paintEditor();
    CutPilot.timeline.updateHead?.();
    queueProof();
  }

  function seek(f) {
    if (!S.timeline || !S.timeline.frames) return;
    stop(false);
    S.frame = C.clamp(Math.floor(f), 0, S.timeline.frames - 1);
    updateView();
  }

  function stopAudio() {
    if (audioSrcNode) {
      try { audioSrcNode.stop(); } catch {}
      try { audioSrcNode.disconnect(); } catch {}
      audioSrcNode = null;
    }
  }

  function stop(proof = true) {
    if (rafId) { cancelAnimationFrame(rafId); rafId = null; }
    stopAudio();
    for (const slot of videoSlots) {
      if (slot.playing) { slot.video.pause(); slot.playing = false; }
    }
    if (S.transport) S.transport.playing = false;
    S.transport = null;
    if ($('btnPlay')) $('btnPlay').textContent = '▶';
    if (proof && S.cfg) queueProof();
  }

  async function ensureAudioMix() {
    try {
      const { data } = await api.apiJson('/api/mix', {
        method: 'POST',
        body: JSON.stringify({ config: S.cfg, frame: S.frame, generation: proofGen }),
      });
      if (data.hash === audioHash && audioBuf) return audioBuf;
      if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const res = await fetch(data.url);
      if (!res.ok) return null;
      const ab = await res.arrayBuffer();
      audioBuf = await audioCtx.decodeAudioData(ab);
      audioHash = data.hash;
      return audioBuf;
    } catch {
      return null;
    }
  }

  function startAudioAt(frameIdx) {
    stopAudio();
    if (!audioBuf || !audioCtx) return;
    if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
    const src = audioCtx.createBufferSource();
    src.buffer = audioBuf;
    src.connect(audioCtx.destination);
    const offset = Math.max(0, frameIdx / FPS);
    if (offset < audioBuf.duration) src.start(0, offset);
    audioSrcNode = src;
  }

  async function playback(dir = 1) {
    if (!S.timeline || !S.timeline.frames) return;
    stop(false);
    exactImg.hidden = true;
    const wa = S.cfg.workArea || {};
    const loopIn = wa.inFrame ?? 0;
    const loopOut = wa.outFrame ?? S.timeline.frames;
    if (dir > 0 && S.frame >= loopOut - 1) S.frame = loopIn;
    const transport = { playing: true, dir, startFrame: S.frame, startTime: performance.now() };
    S.transport = transport;
    if ($('btnPlay')) $('btnPlay').textContent = '⏸';
    if (dir === 1) {
      await ensureAudioMix();
      if (S.transport !== transport) return;
      transport.startTime = performance.now();
      startAudioAt(transport.startFrame);
    }
    drawProgram();
    function tick(now) {
      if (S.transport !== transport || !transport.playing) return;
      const elapsedFrames = Math.floor(((now - transport.startTime) / 1000) * FPS) * transport.dir;
      let nextF = transport.startFrame + elapsedFrames;
      if (transport.dir > 0 && nextF >= loopOut) {
        if (S.loopEnabled && loopOut > loopIn) {
          transport.startFrame = loopIn;
          transport.startTime = now;
          nextF = loopIn;
          if (transport.dir === 1) startAudioAt(loopIn);
        } else {
          S.frame = Math.max(0, loopOut - 1);
          stop(true);
          drawProgram();
          CutPilot.timeline.updateHead?.();
          return;
        }
      } else if (transport.dir < 0 && nextF < 0) {
        S.frame = 0;
        stop(true);
        drawProgram();
        CutPilot.timeline.updateHead?.();
        return;
      }
      if (nextF !== S.frame) {
        S.frame = C.clamp(nextF, 0, S.timeline.frames - 1);
        drawProgram();
        CutPilot.timeline.updateHead?.(true);
      }
      rafId = requestAnimationFrame(tick);
    }
    rafId = requestAnimationFrame(tick);
  }

  function togglePlay() {
    if (S.transport?.playing) stop(true);
    else playback(1);
  }

  // --- Safe Guides (5 presets) ---
  function applySafeGuide() {
    const hz = $('hudZones');
    if (!hz || !S.cfg) return;
    const mode = S.cfg.ui?.safeGuide || 'none';
    hz.innerHTML = '';
    hz.classList.toggle('visible', mode !== 'none');
    if (mode === 'none') return;
    if (mode === 'safe169') {
      hz.innerHTML =
        '<div class="hz" style="left:96px;top:54px;width:1728px;height:972px;background:none">Action 90%</div>' +
        '<div class="hz" style="left:192px;top:108px;width:1536px;height:864px;border-color:#00E5FF;color:#00E5FF;background:none">Title 80%</div>';
    } else if (mode === 'thirds') {
      hz.innerHTML =
        '<div style="position:absolute;left:33.33%;top:0;bottom:0;border-left:2px dashed #83A9FF88"></div>' +
        '<div style="position:absolute;left:66.66%;top:0;bottom:0;border-left:2px dashed #83A9FF88"></div>' +
        '<div style="position:absolute;top:33.33%;left:0;right:0;border-top:2px dashed #83A9FF88"></div>' +
        '<div style="position:absolute;top:66.66%;left:0;right:0;border-top:2px dashed #83A9FF88"></div>';
    } else if (mode === 'hud-smo') {
      hz.innerHTML =
        '<div class="hz" style="left:44px;top:38px;width:270px;height:96px">MONEDAS</div>' +
        '<div class="hz" style="right:44px;top:38px;width:300px;height:110px">CRONO</div>' +
        '<div class="hz" style="right:44px;bottom:38px;width:220px;height:120px">VIDA</div>';
    } else if (mode === 'youtube') {
      hz.innerHTML =
        '<div class="hz" style="left:220px;bottom:76px;width:1480px;height:120px;border-color:#FFB347;color:#FFB347">YouTube subtitle area</div>' +
        '<div class="hz" style="right:64px;top:64px;width:460px;height:260px">Tarjeta final</div>';
    }
  }

  // --- Annotations & Fixed copyAnnotatedPrompt ---
  function redrawAnnotations() {
    actx.clearRect(0, 0, 1920, 1080);
    for (const st of annStrokes) {
      actx.save();
      actx.strokeStyle = st.color;
      actx.fillStyle = st.color;
      actx.lineWidth = 6;
      actx.lineCap = 'round';
      actx.lineJoin = 'round';
      if (st.tool === 'pen' && st.pts.length > 1) {
        actx.beginPath();
        actx.moveTo(st.pts[0].x, st.pts[0].y);
        for (let i = 1; i < st.pts.length; i++) actx.lineTo(st.pts[i].x, st.pts[i].y);
        actx.stroke();
      } else if (st.tool === 'rect' && st.pts.length >= 2) {
        const a = st.pts[0], b = st.pts[st.pts.length - 1];
        actx.strokeRect(a.x, a.y, b.x - a.x, b.y - a.y);
      } else if (st.tool === 'arrow' && st.pts.length >= 2) {
        const a = st.pts[0], b = st.pts[st.pts.length - 1];
        actx.beginPath();
        actx.moveTo(a.x, a.y);
        actx.lineTo(b.x, b.y);
        actx.stroke();
        const ang = Math.atan2(b.y - a.y, b.x - a.x);
        actx.beginPath();
        actx.moveTo(b.x, b.y);
        actx.lineTo(b.x - 28 * Math.cos(ang - 0.45), b.y - 28 * Math.sin(ang - 0.45));
        actx.lineTo(b.x - 28 * Math.cos(ang + 0.45), b.y - 28 * Math.sin(ang + 0.45));
        actx.closePath();
        actx.fill();
      }
      actx.restore();
    }
  }

  function toggleAnnotate(force) {
    annActive = force !== undefined ? Boolean(force) : !annActive;
    $('annotateBar').hidden = !annActive;
    $('btnAnnotate')?.classList.toggle('active', annActive);
    annCanvas.classList.toggle('drawing', annActive);
  }

  async function copyAnnotatedPrompt() {
    if (!S.cfg || !S.timeline) return;
    actions.setStatus('Capturando fotograma anotado…');
    const comp = document.createElement('canvas');
    comp.width = 1920; comp.height = 1080;
    const cctx = comp.getContext('2d');
    if (!exactImg.hidden && exactImg.complete) cctx.drawImage(exactImg, 0, 0, 1920, 1080);
    else cctx.drawImage(pCanvas, 0, 0, 1920, 1080);
    cctx.drawImage(annCanvas, 0, 0, 1920, 1080);
    const dataUrl = comp.toDataURL('image/png');
    const { data: saved } = await api.apiJson('/api/annotate/save', {
      method: 'POST',
      body: JSON.stringify({ frame: S.frame, imageDataUrl: dataUrl }),
    });
    const segSpan = S.timeline.video.find(s => S.frame >= s.start && S.frame < s.end);
    const segObj = segSpan ? S.cfg.segments.find(s => s.id === segSpan.id) : null;
    const visible = [...S.cfg.cards, ...S.cfg.freeElements]
      .filter(i => S.frame >= i.startFrame && S.frame < i.endFrame)
      .map(i => ({
        id: i.id,
        type: i.type || ('mode' + (i.mode ?? 2)),
        label: actions.itemName(i),
        text: i.text ?? [i.tag, i.title1, i.title2, i.timeStr].filter(Boolean).join(' · '),
        box: i.box ?? null,
      }));
    const note = $('aiPromptInput')?.value?.trim() || '';
    const prompt = [
      'Edit this CutPilot project (1920x1080, 30 fps, schemaVersion: 5).',
      `Proyecto: ${S.cfg.meta.title} (${S.activeSlug})`,
      `Fotograma actual: ${S.frame} (${actions.fmtTimecode(S.frame)})`,
      `Segmento activo: ${segObj ? segObj.id + ' (' + segObj.label + ')' : 'ninguno'}`,
      `Captura anotada guardada en: ${saved.path}`,
      `Capas visibles: ${JSON.stringify(visible)}`,
      note ? `Instruction: ${note}` : 'Describe the changes and return a JSON proposal with {baseRevision, config}.',
    ].join('\n');
    try { await navigator.clipboard.writeText(prompt); } catch {}
    actions.setStatus('Prompt copiado y captura guardada en ' + saved.relativePath);
  }

  async function saveStillFrame() {
    if (!S.cfg || !S.timeline?.frames) return;
    actions.setStatus('Guardando captura 1080p…');
    try {
      const { data } = await api.apiJson('/api/frame/save-still', {
        method: 'POST',
        body: JSON.stringify({ config: S.cfg, frame: S.frame }),
      });
      actions.setStatus(`Captura guardada: output/capturas/${data.filename}`);
    } catch (err) {
      actions.setStatus('Error al capturar: ' + err.message);
    }
  }

  async function freezeCurrentFrame() {
    if (!S.cfg || !S.timeline?.frames) return;
    actions.setStatus('Congelando fotograma…');
    try {
      const { data } = await api.apiJson('/api/frame/freeze', {
        method: 'POST',
        body: JSON.stringify({ config: S.cfg, frame: S.frame }),
      });
      S.media[data.asset] = data.info;
      CutPilot.inspector.renderLibrary?.();
      actions.addVisual('logo', { file: data.asset, box: { x: 0, y: 0, w: 1920, h: 1080 }, duration: 60 });
      actions.setStatus('Freeze frame added (60 f)');
    } catch (err) {
      actions.setStatus('Error al congelar: ' + err.message);
    }
  }

  function init() {
    fitStage();
    $('btnStart')?.addEventListener('click', () => seek(0));
    $('btnPrev')?.addEventListener('click', () => seek(S.frame - 1));
    $('btnPlay')?.addEventListener('click', togglePlay);
    $('btnNext')?.addEventListener('click', () => seek(S.frame + 1));
    $('btnSaveStill')?.addEventListener('click', saveStillFrame);
    $('viewerZoomSelect')?.addEventListener('change', e => { S.viewerZoom = e.target.value; fitStage(); });

    $('timeReadout')?.addEventListener('click', () => {
      if (!S.timeline?.frames) return;
      const raw = prompt('Saltar a fotograma (ej. 450) o segundos (ej. 12.5s):', String(S.frame));
      if (raw === null) return;
      const s = raw.trim();
      if (/s$/i.test(s)) seek(Math.round(parseFloat(s) * FPS));
      else if (s.includes(':')) {
        const parts = s.split(':').map(Number);
        if (parts.length === 2) seek(parts[0] * 60 * FPS + parts[1] * FPS);
        else if (parts.length === 3) seek(parts[0] * 60 * FPS + parts[1] * FPS + parts[2]);
      } else if (!Number.isNaN(Number(s))) seek(Number(s));
    });

    // Direct stage manipulation (drag / resize)
    let drag = null;
    hitRoot?.addEventListener('pointerdown', e => {
      const el = e.target.closest('[data-id]');
      if (!el) { actions.pick(null); return; }
      const kind = el.dataset.kind, id = el.dataset.id;
      actions.pick({ kind, id });
      if (actions.isLaneLocked(kind)) { actions.setStatus('Pista bloqueada'); return; }
      const item = actions.target({ kind, id });
      if (!item || !item.box) return;
      const rect = stage.getBoundingClientRect();
      const sx = 1920 / rect.width, sy = 1080 / rect.height;
      actions.begin(el.dataset.handle === 'resize' ? 'Redimensionar capa' : 'Mover capa');
      drag = {
        kind, id, mode: el.dataset.handle || 'move',
        startX: e.clientX, startY: e.clientY, sx, sy,
        orig: C.copy(item.box),
      };
      hitRoot.setPointerCapture(e.pointerId);
    });
    hitRoot?.addEventListener('pointermove', e => {
      if (!drag) return;
      const item = actions.target({ kind: drag.kind, id: drag.id });
      if (!item?.box) return;
      const dx = (e.clientX - drag.startX) * drag.sx;
      const dy = (e.clientY - drag.startY) * drag.sy;
      if (drag.mode === 'resize') {
        item.box.w = Math.max(40, Math.round(drag.orig.w + dx));
        item.box.h = Math.max(30, Math.round(drag.orig.h + dy));
      } else {
        item.box.x = Math.round(drag.orig.x + dx);
        item.box.y = Math.round(drag.orig.y + dy);
      }
      drawProgram();
      paintEditor();
    });
    hitRoot?.addEventListener('pointerup', () => {
      if (!drag) return;
      drag = null;
      actions.commit();
    });

    // Annotation canvas events
    $('btnAnnotate')?.addEventListener('click', () => toggleAnnotate());
    $('btnAnnClose')?.addEventListener('click', () => toggleAnnotate(false));
    $('btnAnnClear')?.addEventListener('click', () => { annStrokes = []; redrawAnnotations(); });
    $('btnCopyPrompt')?.addEventListener('click', copyAnnotatedPrompt);
    document.querySelectorAll('[data-ann-tool]').forEach(btn => {
      btn.addEventListener('click', () => {
        annTool = btn.dataset.annTool;
        document.querySelectorAll('[data-ann-tool]').forEach(b => b.classList.toggle('active', b === btn));
      });
    });
    document.querySelectorAll('[data-ann-color]').forEach(btn => {
      btn.addEventListener('click', () => {
        annColor = btn.dataset.annColor;
        document.querySelectorAll('[data-ann-color]').forEach(b => b.classList.toggle('active', b === btn));
      });
    });
    annCanvas?.addEventListener('pointerdown', e => {
      if (!annActive) return;
      const rect = annCanvas.getBoundingClientRect();
      const pt = { x: (e.clientX - rect.left) * (1920 / rect.width), y: (e.clientY - rect.top) * (1080 / rect.height) };
      annDrawing = { tool: annTool, color: annColor, pts: [pt] };
      annStrokes.push(annDrawing);
      annCanvas.setPointerCapture(e.pointerId);
      redrawAnnotations();
    });
    annCanvas?.addEventListener('pointermove', e => {
      if (!annDrawing) return;
      const rect = annCanvas.getBoundingClientRect();
      const pt = { x: (e.clientX - rect.left) * (1920 / rect.width), y: (e.clientY - rect.top) * (1080 / rect.height) };
      annDrawing.pts.push(pt);
      redrawAnnotations();
    });
    annCanvas?.addEventListener('pointerup', () => { annDrawing = null; });
  }

  Object.assign(CutPilot.viewer, {
    init, reset, preloadSource, fitStage, drawProgram, updateView, paintEditor, seek, stop, playback, togglePlay,
    applySafeGuide, toggleAnnotate, copyAnnotatedPrompt, saveStillFrame, freezeCurrentFrame,
    _videoSlots: videoSlots,
  });
})();
