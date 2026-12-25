'use strict';
(() => {
  const CutPilot = window.CutPilot;
  const { C, $, S, actions } = CutPilot;
  const { FPS, SAMPLES } = C;

  const area = $('tlArea');
  const content = $('tlContent');
  const ruler = $('tlRuler');
  const labels = $('tlLabels');
  const lanesEl = $('tlLanes');
  const playhead = $('playhead');

  const LANES = [
    { key: 'segment', label: 'Video', hideable: false, audio: false },
    { key: 'card', label: 'Cards', hideable: true, audio: false },
    { key: 'element', label: 'Layers', hideable: true, audio: false },
    { key: 'game', label: 'Audio', hideable: false, audio: true },
    { key: 'bgm', label: 'Music', hideable: false, audio: true },
    { key: 'sfx', label: 'SFX', hideable: false, audio: true },
  ];

  function pxPerFrame() {
    const frames = Math.max(1, S.timeline?.frames || 300);
    const baseW = Math.max(600, (area?.clientWidth || 900) - 24);
    S.px = (baseW / frames) * S.zoom;
    return S.px;
  }

  function frameFromClientX(clientX) {
    const rect = ruler.getBoundingClientRect();
    const x = Math.max(0, clientX - rect.left);
    return C.clamp(Math.round(x / S.px), 0, Math.max(0, (S.timeline?.frames || 1) - 1));
  }

  function snapFrame(wanted, length = 0, skipId = null) {
    if (!S.snapping || !S.timeline) return wanted;
    const pts = [S.frame, 0, S.timeline.frames, ...(S.timeline.markers || []).map(m => m.frame)];
    for (const v of S.timeline.video) if (v.id !== skipId) pts.push(v.start, v.end);
    for (const v of S.timeline.visuals) if (v.id !== skipId) pts.push(v.start, v.end);
    let best = wanted, dist = 8 / Math.max(S.px, 0.01);
    for (const p of pts) {
      for (const edge of [0, length]) {
        const d = Math.abs(p - edge - wanted);
        if (d < dist) { dist = d; best = p - edge; }
      }
    }
    return Math.round(best);
  }

  function updateHead(autoScroll = false) {
    if (!playhead) return;
    const x = (S.frame || 0) * S.px;
    playhead.style.left = x + 'px';
    if (autoScroll && area) {
      if (x < area.scrollLeft || x > area.scrollLeft + area.clientWidth - 40) {
        area.scrollLeft = Math.max(0, x - 80);
      }
    }
  }

  function updateSelection() {
    document.querySelectorAll('.tl-clip').forEach(el => {
      const k = el.dataset.kind, id = el.dataset.id;
      const isSel = S.selected && S.selected.kind === k && S.selected.id === id;
      const isMulti = S.multiSelected.some(x => x.kind === k && x.id === id);
      el.classList.toggle('selected', Boolean(isSel));
      el.classList.toggle('multi-selected', Boolean(isMulti && !isSel));
    });
  }

  function renderLabels(laneHeights = {}) {
    if (!labels || !S.cfg) return;
    labels.innerHTML = '';
    for (const lane of LANES) {
      const row = document.createElement('div');
      row.className = 'tl-lbl';
      row.style.height = (laneHeights[lane.key] || 30) + 'px';
      const title = document.createElement('span');
      title.textContent = lane.label;
      row.appendChild(title);
      if (lane.audio) {
        const tr = S.cfg.audio.tracks[lane.key];
        const mBtn = document.createElement('button');
        mBtn.type = 'button'; mBtn.textContent = 'M'; mBtn.title = 'Mute ' + lane.label;
        mBtn.classList.toggle('active', Boolean(tr?.mute));
        mBtn.addEventListener('click', () => actions.perform('Mute ' + lane.label, cfg => { cfg.audio.tracks[lane.key].mute = !cfg.audio.tracks[lane.key].mute; return true; }));
        const sBtn = document.createElement('button');
        sBtn.type = 'button'; sBtn.textContent = 'S'; sBtn.title = 'Solo ' + lane.label;
        sBtn.classList.toggle('active', Boolean(tr?.solo));
        sBtn.addEventListener('click', () => actions.perform('Solo ' + lane.label, cfg => { cfg.audio.tracks[lane.key].solo = !cfg.audio.tracks[lane.key].solo; return true; }));
        row.append(mBtn, sBtn);
      }
      if (lane.hideable) {
        const eye = document.createElement('button');
        eye.type = 'button';
        const hidden = actions.isLaneHidden(lane.key);
        eye.textContent = hidden ? '🙈' : '👁';
        eye.title = hidden ? 'Show track' : 'Hide track in preview';
        eye.classList.toggle('active', hidden);
        eye.addEventListener('click', () => actions.toggleLaneHide(lane.key));
        row.appendChild(eye);
      }
      const lock = document.createElement('button');
      lock.type = 'button';
      const locked = actions.isLaneLocked(lane.key);
      lock.textContent = locked ? '🔒' : '🔓';
      lock.title = locked ? 'Unlock track' : 'Lock track';
      lock.classList.toggle('active', locked);
      lock.addEventListener('click', () => actions.toggleLaneLock(lane.key));
      row.appendChild(lock);
      labels.appendChild(row);
    }
  }

  function renderRuler() {
    if (!ruler || !S.timeline) return;
    ruler.innerHTML = '';
    const frames = Math.max(1, S.timeline.frames);
    const stepSec = S.px * FPS >= 90 ? 1 : S.px * FPS >= 40 ? 2 : 5;
    for (let f = 0; f <= frames; f += stepSec * FPS) {
      const tick = document.createElement('div');
      tick.className = 'tl-tick';
      tick.style.left = (f * S.px) + 'px';
      tick.textContent = actions.fmtTimecode(f);
      ruler.appendChild(tick);
    }
    const wa = S.cfg?.workArea;
    if (wa && (wa.inFrame !== null || wa.outFrame !== null)) {
      const a = wa.inFrame ?? 0;
      const b = wa.outFrame ?? frames;
      const bar = document.createElement('div');
      bar.className = 'work-area-bar';
      bar.style.left = (a * S.px) + 'px';
      bar.style.width = Math.max(2, (b - a) * S.px) + 'px';
      ruler.appendChild(bar);
    }
    for (const m of S.timeline.markers || []) {
      const mk = document.createElement('button');
      mk.type = 'button';
      mk.className = 'marker';
      mk.style.left = (m.frame * S.px) + 'px';
      mk.style.borderColor = m.color;
      mk.textContent = m.label || 'M';
      mk.title = `Marker at ${actions.fmtTimecode(m.frame)}`;
      mk.addEventListener('click', e => { e.stopPropagation(); CutPilot.viewer.seek?.(m.frame); });
      ruler.appendChild(mk);
    }
  }

  function startClipDrag(e, kind, id, handle) {
    if (e.button !== 0 || S.timelineTool === 'razor') return;
    if (actions.isLaneLocked(kind)) { actions.setStatus('Track locked'); return; }
    if (kind === 'segment' && !handle) return;
    const origItem = actions.target({ kind, id });
    if (!origItem) return;
    e.stopPropagation();
    actions.pick({ kind, id }, e.shiftKey);
    const startX = e.clientX;
    const origPx = S.px;
    let moved = false;
    actions.begin(handle ? 'Trim clip' : 'Move clip');
    const beforeCfg = C.copy(S.cfg);

    function onMove(ev) {
      const dx = ev.clientX - startX;
      if (!moved && Math.abs(dx) < 3) return;
      moved = true;
      const deltaF = Math.round(dx / origPx);
      S.cfg = C.copy(beforeCfg);
      const it = actions.target({ kind, id }, S.cfg);
      if (!it) return;
      if (kind === 'card' || kind === 'element') {
        if (handle === 'l') {
          const edge = C.clamp(it.startFrame + deltaF, Math.max(0, it.startFrame - it.window.offset), it.endFrame - 1);
          it.window.offset += edge - it.startFrame;
          it.startFrame = edge;
        } else if (handle === 'r') {
          it.endFrame = C.clamp(it.endFrame + deltaF, it.startFrame + 1, it.startFrame + it.window.length - it.window.offset);
        } else {
          const dur = it.endFrame - it.startFrame;
          const wanted = snapFrame(C.clamp(it.startFrame + deltaF, 0, Math.max(0, S.timeline.frames - dur)), dur, id);
          it.startFrame = C.clamp(wanted, 0, Math.max(0, S.timeline.frames - dur));
          it.endFrame = it.startFrame + dur;
        }
      } else if (kind === 'bgm' || kind === 'sfx') {
        const deltaS = deltaF * SAMPLES;
        const dur = it.endSample - it.startSample;
        if (handle === 'l') {
          const edge = C.clamp(it.startSample + deltaS, Math.max(0, it.startSample - Math.min(it.window.offset, it.sourceSample)), it.endSample - SAMPLES);
          it.sourceSample += edge - it.startSample;
          it.window.offset += edge - it.startSample;
          it.startSample = edge;
        } else if (handle === 'r') {
          it.endSample = C.clamp(it.endSample + deltaS, it.startSample + SAMPLES, it.startSample + it.window.length - it.window.offset);
        } else {
          it.startSample = C.clamp(it.startSample + deltaS, 0, Math.max(0, S.timeline.samples - dur));
          it.endSample = it.startSample + dur;
        }
      } else if (kind === 'segment' && handle) {
        const r = it.retime, m = it.motionWindow, origN = it.frameCount;
        const capL = Math.min(r.offsetFrame, m.offset);
        const capR = Math.min(r.lengthFrames - r.offsetFrame - origN, m.length - m.offset - origN);
        const step = C.quant(it.speed, 100) * 2000;
        const shiftL = handle === 'l' ? C.clamp(deltaF, -capL, origN - 1) : 0;
        const newN = handle === 'l' ? origN - shiftL : origN + C.clamp(deltaF, 1 - origN, capR);
        if (newN >= 1) {
          const endIdx = r.offsetFrame + shiftL + newN;
          it.srcStartTick = r.startTick + (r.offsetFrame + shiftL) * step;
          it.srcEndTick = endIdx === r.lengthFrames ? r.endTick : r.startTick + endIdx * step;
          it.frameCount = newN;
          r.offsetFrame += shiftL;
          m.offset += shiftL;
          S.cfg.audio.tracks.game.clips = S.cfg.audio.tracks.game.clips.flatMap(c => {
            if (c.segmentId !== it.id) return [c];
            const sl = actions.clipSlice(c, shiftL * SAMPLES, (shiftL + newN) * SAMPLES);
            return sl ? [sl] : [];
          });
        }
      }
      actions.recompile(true);
    }

    function onUp() {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      if (moved) actions.commit();
      else actions.cancel();
    }

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  }

  function makeClipEl(kind, id, leftPx, widthPx, topPx, text, cls, extra = {}) {
    const el = document.createElement('div');
    el.className = 'tl-clip ' + cls;
    el.style.left = leftPx + 'px';
    el.style.width = Math.max(6, widthPx) + 'px';
    el.style.top = topPx + 'px';
    el.dataset.kind = kind;
    el.dataset.id = id;
    if (extra.thumbUrl && widthPx >= 56) {
      const img = document.createElement('img');
      img.className = 'clip-thumb';
      img.loading = 'lazy';
      img.src = extra.thumbUrl;
      img.alt = '';
      el.appendChild(img);
    }
    const sp = document.createElement('span');
    sp.textContent = text;
    el.appendChild(sp);

    for (const side of ['l', 'r']) {
      const h = document.createElement('i');
      h.className = 'trim-h ' + side;
      h.dataset.handle = side;
      h.addEventListener('pointerdown', e => startClipDrag(e, kind, id, side));
      el.appendChild(h);
    }

    el.addEventListener('pointerdown', e => {
      if (e.target.dataset.handle) return;
      startClipDrag(e, kind, id, null);
    });
    el.addEventListener('click', e => {
      e.stopPropagation();
      if (S.timelineTool === 'razor') {
        const f = frameFromClientX(e.clientX);
        actions.split(f, { kind, id });
        return;
      }
      actions.pick({ kind, id }, e.shiftKey);
    });
    el.addEventListener('contextmenu', e => {
      e.preventDefault();
      e.stopPropagation();
      actions.pick({ kind, id });
      showClipMenu(e.clientX, e.clientY, kind, id);
    });
    return el;
  }

  function showClipMenu(x, y, kind, id) {
    const menu = $('contextMenu');
    if (!menu) return;
    menu.innerHTML = '';
    const items = [
      ['Split at playhead (C)', () => actions.split(S.frame, { kind, id })],
      ['Trim start (Q)', () => actions.trimToPlayhead('start')],
      ['Trim end (W)', () => actions.trimToPlayhead('end')],
      ['Copy (Ctrl+C)', () => actions.copySelection()],
      ['Duplicate (Ctrl+D)', () => actions.duplicate()],
      ['Delete (Del)', () => actions.remove()],
    ];
    if (kind === 'segment') {
      items.push(['Ripple delete (Shift+Del)', () => actions.rippleDelete()]);
    }
    for (const [label, fn] of items) {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = label;
      b.addEventListener('click', () => { menu.hidden = true; fn(); });
      menu.appendChild(b);
    }
    menu.style.left = Math.min(x, window.innerWidth - 190) + 'px';
    menu.style.top = Math.min(y, window.innerHeight - 220) + 'px';
    menu.hidden = false;
  }

  function packRows(entries) {
    const sorted = [...entries].sort((a, b) => a.start - b.start || a.end - b.end);
    const ends = [];
    const placed = [];
    for (const item of sorted) {
      let row = ends.findIndex(e => e <= item.start);
      if (row < 0) row = ends.length;
      ends[row] = item.end;
      placed.push({ ...item, row });
    }
    return { placed, rows: Math.max(1, ends.length) };
  }

  function renderTimeline() {
    if (!S.cfg || !S.timeline || !lanesEl) return;
    const px = pxPerFrame();
    const totalW = Math.max((area?.clientWidth || 800), Math.ceil(Math.max(1, S.timeline.frames) * px) + 40);
    content.style.width = totalW + 'px';
    renderRuler();
    lanesEl.innerHTML = '';

    const laneEls = {};
    const laneHeights = {};
    for (const lane of LANES) {
      const div = document.createElement('div');
      div.className = 'tl-lane' + (actions.isLaneLocked(lane.key) ? ' lane-locked' : '');
      div.dataset.lane = lane.key;
      div.addEventListener('dragover', e => {
        if (e.dataTransfer.types.includes('application/x-cutpilot-asset')) {
          e.preventDefault();
          div.classList.add('drop-target');
        }
      });
      div.addEventListener('dragleave', () => div.classList.remove('drop-target'));
      div.addEventListener('drop', e => {
        div.classList.remove('drop-target');
        const asset = e.dataTransfer.getData('application/x-cutpilot-asset');
        if (!asset) return;
        e.preventDefault();
        e.stopPropagation();
        const info = S.media[asset];
        const at = frameFromClientX(e.clientX);
        if (info?.kind === 'video' && lane.key === 'segment') actions.insertVideo(asset);
        else if (info?.kind === 'audio' && (lane.key === 'bgm' || lane.key === 'sfx')) actions.addAudio(asset, lane.key, at);
        else if (info?.kind === 'image' && lane.key === 'element') actions.addVisual('logo', { file: asset });
      });
      lanesEl.appendChild(div);
      laneEls[lane.key] = div;
      laneHeights[lane.key] = 30;
    }

    // Video segments
    for (const span of S.timeline.video) {
      const seg = S.cfg.segments.find(s => s.id === span.id);
      if (!seg) continue;
      const srcFrame = Math.floor(seg.srcStartTick / C.FRAME_TICKS);
      const thumbUrl = `/api/thumb?asset=${encodeURIComponent(seg.source)}&frame=${srcFrame}`;
      const el = makeClipEl(
        'segment', seg.id, span.start * px, (span.end - span.start) * px, 2,
        actions.itemName(seg) + (seg.speed !== 1 ? ` (${seg.speed}×)` : ''),
        'seg-clip' + (seg.disabled ? ' inactive' : ''),
        { thumbUrl }
      );
      laneEls.segment.appendChild(el);
    }

    // Cards & Elements (stacked when overlapping)
    for (const kind of ['card', 'element']) {
      const list = S.timeline.visuals.filter(v => v.kind === kind);
      const { placed, rows } = packRows(list);
      const h = Math.max(30, 4 + rows * 26);
      laneEls[kind].style.height = h + 'px';
      laneHeights[kind] = h;
      for (const v of placed) {
        const item = actions.target({ kind: v.kind, id: v.id });
        if (!item) continue;
        const cls = v.kind === 'card' ? (item.mode === 1 ? 'card-m1' : 'card-m2') : 'free-clip';
        const el = makeClipEl(v.kind, v.id, v.start * px, (v.end - v.start) * px, 2 + v.row * 26, actions.itemName(item), cls);
        laneEls[kind].appendChild(el);
      }
    }

    // Audio tracks (stacked when overlapping)
    for (const track of ['game', 'bgm', 'sfx']) {
      const list = S.timeline.audio
        .filter(p => p.track === track)
        .map(p => ({ ...p, start: p.start / SAMPLES, end: p.end / SAMPLES }));
      const { placed, rows } = packRows(list);
      const h = Math.max(30, 4 + rows * 26);
      laneEls[track].style.height = h + 'px';
      laneHeights[track] = h;
      for (const p of placed) {
        const clip = actions.target({ kind: p.track, id: p.id });
        if (!clip) continue;
        const el = makeClipEl(
          p.track, p.id, p.start * px, (p.end - p.start) * px, 2 + p.row * 26,
          actions.itemName(clip), p.track + '-clip' + (p.enabled ? '' : ' inactive')
        );
        laneEls[track].appendChild(el);
      }
    }

    renderLabels(laneHeights);
    updateSelection();
    updateHead();
  }

  function setZoom(val) {
    S.zoom = C.clamp(Number(val) || 1, 1, 20);
    if ($('tlZoom')) $('tlZoom').value = String(S.zoom);
    if ($('zoomValue')) $('zoomValue').textContent = S.zoom.toFixed(1) + '×';
    renderTimeline();
  }

  function zoomStep(dir) {
    setZoom(S.zoom + (dir > 0 ? 1 : -1));
  }

  function zoomToFit() {
    setZoom(1);
    if (area) area.scrollLeft = 0;
  }

  function init() {
    let scrubbing = false;
    ruler?.addEventListener('pointerdown', e => {
      scrubbing = true;
      ruler.setPointerCapture(e.pointerId);
      CutPilot.viewer.seek?.(frameFromClientX(e.clientX));
    });
    ruler?.addEventListener('pointermove', e => {
      if (!scrubbing) return;
      CutPilot.viewer.seek?.(frameFromClientX(e.clientX));
    });
    ruler?.addEventListener('pointerup', () => { scrubbing = false; });

    $('tlZoom')?.addEventListener('input', e => setZoom(e.target.value));
    $('btnZoomIn')?.addEventListener('click', () => zoomStep(1));
    $('btnZoomOut')?.addEventListener('click', () => zoomStep(-1));
    $('btnZoomFit')?.addEventListener('click', zoomToFit);
    area?.addEventListener('wheel', e => {
      if (e.ctrlKey) {
        e.preventDefault();
        setZoom(S.zoom + (e.deltaY < 0 ? 0.75 : -0.75));
      }
    }, { passive: false });
  }

  Object.assign(CutPilot.timeline, {
    init, renderTimeline, updateHead, updateSelection, setZoom, zoomStep, zoomToFit,
  });
})();
