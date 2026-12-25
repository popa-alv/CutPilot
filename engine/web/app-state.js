'use strict';
(() => {
  const C = globalThis.StudioCore;
  const { FPS, SR, SAMPLES } = C;
  const $ = id => document.getElementById(id);

  const S = {
    activeSlug: null,
    projectsDir: '',
    projects: [],
    cfg: null,
    timeline: null,
    media: {},
    gameAssets: {},
    savedBytes: '',
    etag: null,
    storedSchema: 5,
    editSequence: 0,
    acknowledged: 0,
    conflict: false,
    frame: 0,
    selected: null,        // {kind, id}
    multiSelected: [],     // [{kind, id}, ...]
    clipboard: null,       // {kind, data}
    timelineTool: 'select',// 'select' | 'razor'
    loopEnabled: false,
    snapping: true,
    zoom: 1,
    px: 1,
    transaction: null,
    undoStack: [],
    redoStack: [],
    gesture: null,
    editing: null,
    cropKey: null,
    transport: null,
    evaluated: null,
    keyChannel: 'position',
    stageKeys: false,
    renderJob: null,
    libraryTab: 'media',   // 'media' | 'audio' | 'templates'
    inspectorTab: 'main',
    desktop: false,
    saveTimer: null,
    saveInFlight: false,
    snapshots: [],
    cacheStats: null,
    viewerZoom: 'fit',
  };

  const CutPilot = (window.CutPilot = {
    C,
    $,
    S,
    api: {},
    actions: {},
    viewer: {},
    timeline: {},
    inspector: {},
    modals: {},
    initApp: null,
  });

  function setStatus(msg) {
    const el = $('statusMsg');
    if (el) el.textContent = msg || 'Ready';
  }

  function setSaveBadge(mode, text) {
    const b = $('saveBadge');
    if (!b) return;
    b.className = 'save-badge' + (mode ? ' ' + mode : '');
    b.textContent = text;
  }

  function fmtTimecode(f) {
    const total = Math.max(0, Math.floor(f || 0));
    const ff = total % FPS;
    const secTotal = Math.floor(total / FPS);
    const ss = secTotal % 60;
    const mm = Math.floor(secTotal / 60);
    return `${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}:${String(ff).padStart(2, '0')}`;
  }

  function itemName(item) {
    if (!item) return 'No selection';
    if (item.label) return item.label;
    if (item.title1 || item.title2) return [item.title1, item.title2].filter(Boolean).join(' ');
    if (item.tag) return item.tag;
    if (item.text) return item.text.slice(0, 28);
    if (item.file) return item.file.split('/').pop();
    return item.id || 'Elemento';
  }

  function target(sel = S.selected, cfg = S.cfg) {
    if (!sel || !cfg) return null;
    if (sel.kind === 'segment') return cfg.segments.find(s => s.id === sel.id) || null;
    if (sel.kind === 'card') return cfg.cards.find(c => c.id === sel.id) || null;
    if (sel.kind === 'element') return cfg.freeElements.find(e => e.id === sel.id) || null;
    if (sel.kind === 'game' || sel.kind === 'bgm' || sel.kind === 'sfx') {
      return cfg.audio.tracks[sel.kind].clips.find(c => c.id === sel.id) || null;
    }
    return null;
  }

  function isLaneLocked(kind) {
    return Boolean(S.cfg?.ui?.lockedLanes?.includes(kind));
  }

  function isLaneHidden(kind) {
    return Boolean(S.cfg?.ui?.hiddenLanes?.includes(kind));
  }

  function uniqueId(prefix = 'item') {
    const used = new Set();
    if (S.cfg) {
      for (const s of S.cfg.segments) used.add(s.id);
      for (const c of S.cfg.cards) used.add(c.id);
      for (const e of S.cfg.freeElements) used.add(e.id);
      for (const m of S.cfg.markers) used.add(m.id);
      for (const k of C.TRACKS) for (const c of S.cfg.audio.tracks[k].clips) used.add(c.id);
    }
    let n = 1;
    let cand = `${prefix}-${n}`;
    while (used.has(cand)) cand = `${prefix}-${++n}`;
    return cand;
  }

  function assignZ() {
    if (!S.cfg) return 0;
    const all = [...S.cfg.cards, ...S.cfg.freeElements];
    return all.length ? Math.max(...all.map(x => x.z || 0)) + 1 : 0;
  }

  function updateUndoButtons() {
    if ($('btnUndo')) $('btnUndo').disabled = !S.undoStack.length;
    if ($('btnRedo')) $('btnRedo').disabled = !S.redoStack.length;
  }

  function recompile(renderAll = true) {
    if (!S.cfg) return;
    S.timeline = C.compileTimeline(S.cfg);
    if (S.timeline.frames === 0) S.frame = 0;
    else S.frame = C.clamp(S.frame, 0, S.timeline.frames - 1);
    const emptyEl = $('emptyProjectOverlay');
    if (emptyEl) emptyEl.hidden = S.timeline.frames > 0;
    const hiddenBadge = $('hiddenLayersBadge');
    if (hiddenBadge) hiddenBadge.hidden = !(S.cfg.ui?.hiddenLanes?.length > 0);
    if ($('safeGuideSelect') && S.cfg.ui) $('safeGuideSelect').value = S.cfg.ui.safeGuide || 'none';
    if (renderAll) {
      CutPilot.viewer.applySafeGuide?.();
      CutPilot.timeline.renderTimeline?.();
      CutPilot.viewer.updateView?.();
      CutPilot.inspector.renderContext?.();
      CutPilot.inspector.renderInspector?.();
    }
  }

  function pick(sel, additive = false) {
    if (additive && sel) {
      const idx = S.multiSelected.findIndex(x => x.kind === sel.kind && x.id === sel.id);
      if (idx >= 0) S.multiSelected.splice(idx, 1);
      else S.multiSelected.push(sel);
      S.selected = sel;
    } else {
      S.selected = sel;
      S.multiSelected = sel ? [sel] : [];
    }
    CutPilot.timeline.updateSelection?.();
    CutPilot.inspector.renderContext?.();
    CutPilot.inspector.renderInspector?.();
    CutPilot.viewer.paintEditor?.();
  }

  function begin(label) {
    if (S.transaction) return;
    S.transaction = { label, before: C.copy(S.cfg), beforeSel: S.selected ? { ...S.selected } : null };
  }

  function commit() {
    if (!S.transaction) return;
    const tx = S.transaction;
    S.transaction = null;
    try {
      S.cfg = C.normalizeConfig(S.cfg, S.media);
    } catch (err) {
      S.cfg = tx.before;
      setStatus('Change rejected: ' + err.message);
      recompile(true);
      return false;
    }
    const afterStr = JSON.stringify(S.cfg);
    if (afterStr === JSON.stringify(tx.before)) return false;
    S.undoStack.push({ label: tx.label, before: tx.before, after: C.copy(S.cfg), sel: tx.beforeSel });
    if (S.undoStack.length > 100) S.undoStack.shift();
    S.redoStack = [];
    S.editSequence++;
    updateUndoButtons();
    setSaveBadge('dirty', '● Unsaved changes');
    recompile(true);
    scheduleSave();
    return true;
  }

  function cancel() {
    if (!S.transaction) return;
    S.cfg = S.transaction.before;
    S.transaction = null;
    recompile(true);
  }

  function perform(label, fn) {
    begin(label);
    try {
      const res = fn(S.cfg);
      if (res === false) { cancel(); return false; }
      return commit();
    } catch (err) {
      cancel();
      setStatus(err.message);
      return false;
    }
  }

  function history(dir) {
    if (S.transaction) cancel();
    const stack = dir < 0 ? S.undoStack : S.redoStack;
    const other = dir < 0 ? S.redoStack : S.undoStack;
    if (!stack.length) return;
    const entry = stack.pop();
    other.push(entry);
    S.cfg = C.copy(dir < 0 ? entry.before : entry.after);
    if (dir < 0 && entry.sel) S.selected = entry.sel;
    S.editSequence++;
    updateUndoButtons();
    setSaveBadge('dirty', '● Unsaved changes');
    setStatus((dir < 0 ? 'Undone: ' : 'Redone: ') + entry.label);
    recompile(true);
    scheduleSave();
  }

  // --- API Helpers ---
  async function apiJson(url, opts = {}) {
    const res = await fetch(url, {
      headers: { ...(opts.body ? { 'Content-Type': 'application/json' } : {}), ...(opts.headers || {}) },
      ...opts,
    });
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { error: text }; }
    if (!res.ok) {
      const err = new Error(data.error || `Error HTTP ${res.status}`);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return { data, etag: res.headers.get('ETag'), status: res.status };
  }

  function scheduleSave() {
    if (S.saveTimer) clearTimeout(S.saveTimer);
    S.saveTimer = setTimeout(() => { flushSave(); }, 450);
  }

  async function flushSave() {
    if (S.saveTimer) { clearTimeout(S.saveTimer); S.saveTimer = null; }
    if (!S.cfg || S.saveInFlight || S.acknowledged >= S.editSequence) return true;
    const seq = S.editSequence;
    S.saveInFlight = true;
    setSaveBadge('saving', 'Saving changes…');
    try {
      const { etag } = await apiJson('/api/save', {
        method: 'POST',
        headers: S.etag ? { 'If-Match': S.etag } : {},
        body: JSON.stringify(S.cfg),
      });
      if (etag) S.etag = etag;
      S.acknowledged = seq;
      S.conflict = false;
      setSaveBadge('', '✓ Saved');
      setStatus('Saved');
      return true;
    } catch (err) {
      if (err.status === 412) {
        S.conflict = true;
        setSaveBadge('error', '⚠ Conflict');
        setStatus('Saved edit changed on disk. Reload the project.');
      } else {
        setSaveBadge('error', '⚠ Save error');
        setStatus('Save error: ' + err.message);
      }
      return false;
    } finally {
      S.saveInFlight = false;
      if (S.editSequence > S.acknowledged && !S.conflict) scheduleSave();
    }
  }

  async function refreshProjects() {
    const { data } = await apiJson('/api/projects');
    S.activeSlug = data.activeSlug;
    S.projectsDir = data.projectsDir;
    S.projects = data.projects || [];
    const active = S.projects.find(p => p.slug === S.activeSlug);
    const pill = $('btnProjectSwitch');
    if (pill) pill.textContent = `📁 ${active ? active.title : (S.activeSlug || 'Project')} ▾`;
    if (window.pywebview?.api?.set_window_title && active) {
      try { window.pywebview.api.set_window_title(active.title); } catch {}
    }
    return data;
  }

  async function load() {
    CutPilot.viewer.reset?.();
    setStatus('Loading project…');
    try {
      const [healthRes, cfgRes, mediaRes] = await Promise.all([
        apiJson('/api/health'),
        apiJson('/api/config'),
        apiJson('/api/media'),
      ]);
      S.activeSlug = healthRes.data.activeSlug;
      S.projectsDir = healthRes.data.projectsDir;
      S.media = mediaRes.data.assets || {};
      S.gameAssets = mediaRes.data.game || {};
      S.storedSchema = mediaRes.data.storedSchema || 5;
      S.etag = cfgRes.etag;
      S.cfg = C.normalizeConfig(cfgRes.data, S.media);
      S.undoStack = [];
      S.redoStack = [];
      S.selected = null;
      S.multiSelected = [];
      S.editSequence = 0;
      S.acknowledged = 0;
      S.conflict = false;
      S.frame = 0;
      const firstActive = S.cfg.segments.find(s => !s.disabled);
      if (firstActive) CutPilot.viewer.preloadSource?.(firstActive.source);
      updateUndoButtons();
      setSaveBadge('', '✓ Saved');
      document.title = `CutPilot — ${S.cfg.meta.title || S.activeSlug}`;
      await refreshProjects();
      recompile(true);
      CutPilot.inspector.renderLibrary?.();
      setStatus('Ready');
      // Refresh snapshots & cache stats in background and update Project inspector
      apiJson('/api/snapshots').then(r => {
        S.snapshots = r.data.snapshots || [];
        if (!S.selected) CutPilot.inspector.renderInspector?.();
      }).catch(() => {});
      apiJson('/api/cache/stats').then(r => {
        S.cacheStats = r.data;
        if (!S.selected) CutPilot.inspector.renderInspector?.();
      }).catch(() => {});
    } catch (err) {
      setStatus('Start CutPilot to load the project. (' + err.message + ')');
      setSaveBadge('error', 'Offline');
    }
  }

  async function openProject(slug) {
    if (!slug || slug === S.activeSlug) return;
    await flushSave();
    CutPilot.viewer.stop?.();
    await apiJson('/api/projects/open', { method: 'POST', body: JSON.stringify({ slug }) });
    await load();
  }

  async function importFiles(fileList, dropTarget = null) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    for (const file of files) {
      if (/\.cutpilot$/i.test(file.name)) {
        setStatus(`Importing bundle ${file.name}…`);
        const res = await fetch('/api/projects/import-bundle?name=' + encodeURIComponent(file.name) + '&open=1', {
          method: 'POST',
          headers: { 'Content-Type': 'application/octet-stream' },
          body: file,
        });
        const data = await res.json();
        if (!res.ok) { setStatus(data.error || 'Error importing .cutpilot bundle'); continue; }
        setStatus(`Project imported: ${data.project.title}`);
        await load();
        continue;
      }
      setStatus(`Importing ${file.name}…`);
      try {
        const res = await fetch('/api/import?name=' + encodeURIComponent(file.name), {
          method: 'POST',
          headers: { 'Content-Type': 'application/octet-stream' },
          body: file,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Import failed');
        S.media[data.asset] = data.info;
        CutPilot.inspector.renderLibrary?.();
        if (dropTarget === 'video' || (data.info.kind === 'video' && S.timeline.frames === 0)) {
          insertVideo(data.asset);
        } else if (dropTarget === 'audio' && data.info.kind === 'audio') {
          addAudio(data.asset, 'sfx', S.frame);
        } else if (dropTarget === 'image' && data.info.kind === 'image') {
          addVisual('logo', { file: data.asset });
        }
        setStatus(`Imported: ${file.name}`);
      } catch (err) {
        setStatus('Import error: ' + err.message);
      }
    }
  }

  // --- Core NLE Actions (F3 + F5) ---
  function insertVideo(asset) {
    const info = S.media[asset];
    if (!info || info.kind !== 'video') return;
    perform('Add video clip', cfg => {
      const sid = uniqueId('seg');
      const n = info.frames;
      const seg = {
        id: sid, source: asset, label: asset.split('/').pop().replace(/\.[^.]+$/, ''),
        mode: 'fullscreen', srcStartTick: 0, srcEndTick: info.videoTicks, speed: 1, frameCount: n,
        disabled: false, continuityId: sid,
        retime: { startTick: 0, endTick: info.videoTicks, offsetFrame: 0, lengthFrames: n },
        motionWindow: C.fresh(n), videoBox: C.copy(C.FULL),
        dock: { kind: 'none', atFrame: 0, durationFrames: 0 },
        transitionOut: { type: 'none', durationFrames: 0 },
        grade: { brightness: 0, contrast: 1, saturation: 1, vignette: 0, blur: 0, light: 0 },
        zoomPan: { enabled: false, startBox: C.copy(C.UNIT), endBox: C.copy(C.UNIT) },
      };
      cfg.segments.push(seg);
      if (info.audioStream != null) {
        cfg.audio.tracks.game.clips.push({
          id: uniqueId('game'), segmentId: sid, startSample: 0, endSample: n * SAMPLES,
          sourceSample: 0, window: C.fresh(n * SAMPLES), volume: 1, mute: false, solo: false, fadeIn: 0, fadeOut: 0,
        });
      }
      S.selected = { kind: 'segment', id: sid };
    });
  }

  function addVisual(type, extra = {}) {
    if (!S.cfg) return;
    if (isLaneLocked(type === 'card' ? 'card' : 'element')) {
      setStatus('Track is locked.');
      return;
    }
    const maxF = Math.max(S.timeline.frames, 90);
    const start = Math.min(S.frame, Math.max(0, maxF - 1));
    const end = Math.min(Math.max(maxF, start + 90), start + (extra.duration || 90));
    perform('Add visual layer', cfg => {
      const id = uniqueId(type === 'card' ? 'card' : type);
      const base = { id, startFrame: start, endFrame: Math.max(start + 1, end), z: assignZ(), window: C.fresh(Math.max(1, end - start)), animIn: 'fade', animInDur: 6, animOut: 'fade', animOutDur: 6 };
      if (type === 'card') {
        const mode = extra.mode || 2;
        const card = { ...base, mode, segmentId: null, tag: 'NOTE', title1: 'Title', title2: 'Highlight', lines: ['Key detail from this clip'], hasArrow: Boolean(extra.hasArrow) };
        cfg.cards.push(card);
        S.selected = { kind: 'card', id };
      } else {
        const el = { ...base, type, ...extra };
        if (type === 'text') {
          el.text = extra.text ?? 'New text';
          el.color = extra.color ?? '#FFFFFF';
          el.fontSize = extra.fontSize ?? 48;
          el.box = extra.box ?? { x: 640, y: 432, w: 640, h: 160 };
          if (extra.bg) el.bg = extra.bg;
        } else if (type === 'arrow') {
          el.points = [{ x: 420, y: 520 }, { x: 640, y: 360 }, { x: 860, y: 460 }];
        } else if (type === 'logo') {
          el.file = extra.file || cfg.meta.logoSrc || '/engine-assets/default_logo.png';
        }
        cfg.freeElements.push(el);
        S.selected = { kind: 'element', id };
      }
    });
  }

  function addAudio(asset, track = 'sfx', atFrame = S.frame) {
    const info = S.media[asset];
    if (!info || info.kind !== 'audio') return;
    if (isLaneLocked(track)) { setStatus('Audio track is locked.'); return; }
    perform('Add audio clip', cfg => {
      const id = uniqueId(track);
      const start = Math.max(0, atFrame * SAMPLES);
      const len = info.samples || SR;
      cfg.audio.tracks[track].clips.push({
        id, file: asset, startSample: start, endSample: start + len, sourceSample: 0,
        window: C.fresh(len), volume: 1, mute: false, solo: false, fadeIn: 0, fadeOut: 0,
      });
      S.selected = { kind: track, id };
    });
  }

  function clipSlice(c, a, b) {
    const start = Math.max(a, c.startSample);
    const end = Math.min(b, c.endSample);
    const shift = start - c.startSample;
    if (end <= start) return null;
    return {
      ...C.copy(c),
      startSample: start - a,
      endSample: end - a,
      sourceSample: c.sourceSample + shift,
      window: { offset: c.window.offset + shift, length: c.window.length },
    };
  }

  function setSegmentSpeed(segId, value) {
    return perform('Change speed', cfg => {
      const s = cfg.segments.find(x => x.id === segId);
      if (!s) return false;
      const v = C.quant(C.clamp(Number(value) || 1, 0.25, 4), 100) / 100;
      if (s.speed === v) return false;
      const old = s.speed;
      const ratio = old / v;
      const oldRetime = C.copy(s.retime);
      const n = Math.max(1, Math.floor((s.srcEndTick - s.srcStartTick) / (2000 * C.quant(v, 100)) + 0.5));
      s.speed = v;
      s.frameCount = n;
      s.retime = { startTick: s.srcStartTick, endTick: s.srcEndTick, offsetFrame: 0, lengthFrames: n };
      s.motionWindow = C.fresh(n);
      s.dock.atFrame = Math.floor(s.dock.atFrame * ratio + 0.5);
      s.dock.durationFrames = C.clamp(Math.floor(s.dock.durationFrames * ratio + 0.5), 0, 300);
      const maxS = n * SAMPLES;
      const remap = x => Math.floor(x * ratio + 0.5);
      cfg.audio.tracks.game.clips = cfg.audio.tracks.game.clips.flatMap(c => {
        if (c.segmentId !== s.id) return [c];
        const a = Math.max(0, remap(c.startSample));
        const b = Math.min(maxS, remap(c.endSample));
        const tick = oldRetime.startTick + c.sourceSample * 125 * old;
        const sourceSample = Math.max(0, Math.floor((tick - s.srcStartTick) / (125 * v) + 0.5));
        if (b <= a || sourceSample >= maxS) return [];
        const offset = Math.max(0, remap(c.window.offset));
        const endSample = Math.min(b, a + maxS - sourceSample);
        if (endSample <= a) return [];
        return [{
          ...c,
          startSample: a,
          endSample,
          sourceSample,
          fadeIn: remap(c.fadeIn),
          fadeOut: remap(c.fadeOut),
          window: { offset, length: Math.max(offset + endSample - a, remap(c.window.length)) },
        }];
      });
      return true;
    });
  }

  function setVideoLayoutPreset(presetKey) {
    const sel = S.selected;
    if (!sel || sel.kind !== 'segment') return false;
    return perform('Change video framing', cfg => {
      const s = cfg.segments.find(x => x.id === sel.id);
      if (!s) return false;
      const options = {
        full: C.copy(C.FULL),
        wide80: { x: 192, y: 108, w: 1536, h: 864 },
        dock68: {
          x: cfg.theme.dockX, y: cfg.theme.dockY,
          w: Math.floor(1920 * cfg.theme.dockScale + 0.5),
          h: Math.floor(1080 * cfg.theme.dockScale + 0.5),
        },
        zoom120: { x: -192, y: -108, w: 2304, h: 1296 },
      };
      if (!options[presetKey]) return false;
      s.videoBox = options[presetKey];
      s.dock = { kind: 'none', atFrame: 0, durationFrames: 0 };
      s.mode = presetKey === 'dock68' ? 'mode1' : 'fullscreen';
      return true;
    });
  }

  function splitOne(cfg, sel, atFrame) {
    if (!sel || isLaneLocked(sel.kind)) return false;
    if (sel.kind === 'segment') {
      const span = S.timeline.video.find(v => v.id === sel.id);
      if (!span || atFrame <= span.start || atFrame >= span.end) return false;
      const idx = cfg.segments.findIndex(s => s.id === sel.id);
      const seg = cfg.segments[idx];
      const totalLen = seg.frameCount;
      const leftN = atFrame - span.start;
      const rightN = totalLen - leftN;
      const step = C.quant(seg.speed, 100) * 2000;
      const splitTick = seg.srcStartTick + leftN * step;
      const rightId = uniqueId(seg.id);
      const rightSeg = C.copy(seg);
      rightSeg.id = rightId;
      rightSeg.srcStartTick = splitTick;
      rightSeg.frameCount = rightN;
      rightSeg.retime = { ...seg.retime, offsetFrame: seg.retime.offsetFrame + leftN };
      rightSeg.motionWindow = { offset: seg.motionWindow.offset + leftN, length: seg.motionWindow.length };
      seg.srcEndTick = splitTick;
      seg.frameCount = leftN;
      seg.transitionOut = { type: 'none', durationFrames: 0 };
      cfg.segments.splice(idx + 1, 0, rightSeg);
      // Split/reassign linked game audio clips safely with clipSlice
      cfg.audio.tracks.game.clips = cfg.audio.tracks.game.clips.flatMap(gc => {
        if (gc.segmentId !== seg.id) return [gc];
        const left = clipSlice(gc, 0, leftN * SAMPLES);
        const right = clipSlice(gc, leftN * SAMPLES, totalLen * SAMPLES);
        if (right) {
          right.segmentId = rightId;
          if (left) right.id = uniqueId('game');
        }
        return [left, right].filter(Boolean);
      });
      // Reassign/split cards & freeElements linked to this segment
      for (const key of ['cards', 'freeElements']) {
        cfg[key] = cfg[key].flatMap(item => {
          if (item.segmentId !== seg.id || item.endFrame <= atFrame) return [item];
          if (item.startFrame >= atFrame) return [{ ...item, segmentId: rightId }];
          const right = {
            ...C.copy(item),
            id: uniqueId(key === 'cards' ? 'card' : 'element'),
            segmentId: rightId,
            startFrame: atFrame,
            window: { ...item.window, offset: item.window.offset + atFrame - item.startFrame },
          };
          item.endFrame = atFrame;
          return [item, right];
        });
      }
      return true;
    }
    if (sel.kind === 'card' || sel.kind === 'element') {
      const list = sel.kind === 'card' ? cfg.cards : cfg.freeElements;
      const idx = list.findIndex(x => x.id === sel.id);
      if (idx < 0) return false;
      const it = list[idx];
      if (atFrame <= it.startFrame || atFrame >= it.endFrame) return false;
      const right = C.copy(it);
      right.id = uniqueId(sel.kind);
      right.startFrame = atFrame;
      right.window = { offset: it.window.offset + (atFrame - it.startFrame), length: it.window.length };
      it.endFrame = atFrame;
      list.splice(idx + 1, 0, right);
      return true;
    }
    if (sel.kind === 'bgm' || sel.kind === 'sfx') {
      const list = cfg.audio.tracks[sel.kind].clips;
      const idx = list.findIndex(x => x.id === sel.id);
      if (idx < 0) return false;
      const c = list[idx];
      const cutS = atFrame * SAMPLES;
      if (cutS <= c.startSample || cutS >= c.endSample) return false;
      const right = C.copy(c);
      right.id = uniqueId(sel.kind);
      right.startSample = cutS;
      right.sourceSample = c.sourceSample + (cutS - c.startSample);
      right.window = { offset: c.window.offset + (cutS - c.startSample), length: c.window.length };
      c.endSample = cutS;
      list.splice(idx + 1, 0, right);
      return true;
    }
    return false;
  }

  function split(atFrame = S.frame, sel = S.selected) {
    if (!sel) return false;
    return perform('Split at playhead', cfg => splitOne(cfg, sel, atFrame));
  }

  function splitAllAtPlayhead(atFrame = S.frame) {
    if (!S.cfg || !S.timeline) return false;
    return perform('Split all at playhead', cfg => {
      let changed = false;
      const segSpan = S.timeline.video.find(v => atFrame > v.start && atFrame < v.end);
      if (segSpan && splitOne(cfg, { kind: 'segment', id: segSpan.id }, atFrame)) changed = true;
      for (const c of [...cfg.cards]) {
        if (atFrame > c.startFrame && atFrame < c.endFrame && splitOne(cfg, { kind: 'card', id: c.id }, atFrame)) changed = true;
      }
      for (const e of [...cfg.freeElements]) {
        if (atFrame > e.startFrame && atFrame < e.endFrame && splitOne(cfg, { kind: 'element', id: e.id }, atFrame)) changed = true;
      }
      const cutS = atFrame * SAMPLES;
      for (const tk of ['bgm', 'sfx']) {
        for (const cl of [...cfg.audio.tracks[tk].clips]) {
          if (cutS > cl.startSample && cutS < cl.endSample && splitOne(cfg, { kind: tk, id: cl.id }, atFrame)) changed = true;
        }
      }
      return changed;
    });
  }

  function trimToPlayhead(side) {
    const sel = S.selected;
    if (!sel || isLaneLocked(sel.kind)) return false;
    return perform(side === 'start' ? 'Trim start to playhead' : 'Trim end to playhead', cfg => {
      if (sel.kind === 'segment') {
        const span = S.timeline.video.find(v => v.id === sel.id);
        const seg = cfg.segments.find(s => s.id === sel.id);
        if (!span || !seg || S.frame <= span.start || S.frame >= span.end) return false;
        const step = C.quant(seg.speed, 100) * 2000;
        if (side === 'start') {
          const origLen = seg.frameCount;
          const delta = S.frame - span.start;
          seg.srcStartTick += delta * step;
          seg.frameCount -= delta;
          seg.retime.offsetFrame += delta;
          seg.motionWindow.offset += delta;
          cfg.audio.tracks.game.clips = cfg.audio.tracks.game.clips.flatMap(c => {
            if (c.segmentId !== seg.id) return [c];
            const sliced = clipSlice(c, delta * SAMPLES, origLen * SAMPLES);
            return sliced ? [sliced] : [];
          });
        } else {
          const newN = S.frame - span.start;
          seg.srcEndTick = seg.srcStartTick + newN * step;
          seg.frameCount = newN;
          cfg.audio.tracks.game.clips = cfg.audio.tracks.game.clips.flatMap(c => {
            if (c.segmentId !== seg.id) return [c];
            const sliced = clipSlice(c, 0, newN * SAMPLES);
            return sliced ? [sliced] : [];
          });
        }
        return true;
      }
      if (sel.kind === 'card' || sel.kind === 'element') {
        const it = target(sel, cfg);
        if (!it || S.frame <= it.startFrame || S.frame >= it.endFrame) return false;
        if (side === 'start') {
          const delta = S.frame - it.startFrame;
          it.startFrame = S.frame;
          it.window.offset += delta;
        } else {
          it.endFrame = S.frame;
        }
        return true;
      }
      if (sel.kind === 'bgm' || sel.kind === 'sfx') {
        const c = target(sel, cfg);
        const fS = S.frame * SAMPLES;
        if (!c || fS <= c.startSample || fS >= c.endSample) return false;
        if (side === 'start') {
          const delta = fS - c.startSample;
          c.startSample = fS;
          c.sourceSample += delta;
          c.window.offset += delta;
        } else {
          c.endSample = fS;
        }
        return true;
      }
      return false;
    });
  }

  function remove() {
    const targets = S.multiSelected.length ? [...S.multiSelected] : (S.selected ? [S.selected] : []);
    if (!targets.length) return false;
    return perform('Delete selection', cfg => {
      let changed = false;
      for (const sel of targets) {
        if (isLaneLocked(sel.kind)) continue;
        if (sel.kind === 'segment') {
          cfg.segments = cfg.segments.filter(s => s.id !== sel.id);
          cfg.audio.tracks.game.clips = cfg.audio.tracks.game.clips.filter(c => c.segmentId !== sel.id);
          for (const x of [...cfg.cards, ...cfg.freeElements]) if (x.segmentId === sel.id) x.segmentId = null;
          changed = true;
        } else if (sel.kind === 'card') {
          cfg.cards = cfg.cards.filter(c => c.id !== sel.id);
          changed = true;
        } else if (sel.kind === 'element') {
          cfg.freeElements = cfg.freeElements.filter(e => e.id !== sel.id);
          changed = true;
        } else if (sel.kind === 'bgm' || sel.kind === 'sfx' || sel.kind === 'game') {
          cfg.audio.tracks[sel.kind].clips = cfg.audio.tracks[sel.kind].clips.filter(c => c.id !== sel.id);
          changed = true;
        }
      }
      if (changed) { S.selected = null; S.multiSelected = []; }
      return changed;
    });
  }

  function rippleDelete() {
    const sel = S.selected;
    if (!sel || sel.kind !== 'segment' || isLaneLocked('segment')) return remove();
    const span = S.timeline.video.find(v => v.id === sel.id);
    if (!span) return remove();
    return perform('Ripple delete', cfg => {
      const removedFrames = span.end - span.start;
      cfg.segments = cfg.segments.filter(s => s.id !== sel.id);
      cfg.audio.tracks.game.clips = cfg.audio.tracks.game.clips.filter(c => c.segmentId !== sel.id);
      for (const x of [...cfg.cards, ...cfg.freeElements]) {
        if (x.segmentId === sel.id) { x.segmentId = null; continue; }
        if (!x.segmentId && x.startFrame >= span.end) {
          x.startFrame = Math.max(0, x.startFrame - removedFrames);
          x.endFrame = Math.max(x.startFrame + 1, x.endFrame - removedFrames);
        }
      }
      for (const m of cfg.markers) {
        if (m.frame >= span.end) m.frame = Math.max(0, m.frame - removedFrames);
      }
      const deltaS = removedFrames * SAMPLES;
      for (const tk of ['bgm', 'sfx']) {
        if (isLaneLocked(tk)) continue;
        for (const c of cfg.audio.tracks[tk].clips) {
          if (c.startSample >= span.end * SAMPLES) {
            c.startSample = Math.max(0, c.startSample - deltaS);
            c.endSample = Math.max(c.startSample + 1, c.endSample - deltaS);
          }
        }
      }
      S.selected = null;
      S.multiSelected = [];
      return true;
    });
  }

  function copySelection() {
    const it = target();
    if (!it || !S.selected) return;
    S.clipboard = { kind: S.selected.kind, data: C.copy(it) };
    setStatus('Copied to clipboard');
  }

  function pasteSelection() {
    if (!S.clipboard || !S.cfg) return;
    const { kind, data } = S.clipboard;
    if (isLaneLocked(kind)) { setStatus('Target track is locked.'); return; }
    perform('Paste at playhead', cfg => {
      const clone = C.copy(data);
      clone.id = uniqueId(kind);
      if (kind === 'card' || kind === 'element') {
        const dur = Math.max(1, clone.endFrame - clone.startFrame);
        clone.startFrame = S.frame;
        clone.endFrame = S.frame + dur;
        clone.z = assignZ();
        (kind === 'card' ? cfg.cards : cfg.freeElements).push(clone);
        S.selected = { kind, id: clone.id };
        return true;
      }
      if (kind === 'bgm' || kind === 'sfx') {
        const dur = Math.max(1, clone.endSample - clone.startSample);
        clone.startSample = S.frame * SAMPLES;
        clone.endSample = clone.startSample + dur;
        cfg.audio.tracks[kind].clips.push(clone);
        S.selected = { kind, id: clone.id };
        return true;
      }
      return false;
    });
  }

  function pasteStyle() {
    if (!S.clipboard || !S.selected) return;
    const src = S.clipboard;
    const dstSel = S.selected;
    perform('Paste style', cfg => {
      const dst = target(dstSel, cfg);
      if (!dst) return false;
      if (src.kind === 'segment' && dstSel.kind === 'segment') {
        dst.grade = C.copy(src.data.grade);
        dst.transitionOut = C.copy(src.data.transitionOut);
        return true;
      }
      if ((src.kind === 'card' || src.kind === 'element') && (dstSel.kind === 'card' || dstSel.kind === 'element')) {
        if (src.data.typography && dst.typography) dst.typography = C.copy(src.data.typography);
        if (src.data.fontSize && dst.fontSize) dst.fontSize = src.data.fontSize;
        if (src.data.color && dst.color) dst.color = src.data.color;
        if (src.data.bg && dst.bg) dst.bg = C.copy(src.data.bg);
        for (const k of ['animIn', 'animInDur', 'animOut', 'animOutDur']) {
          if (src.data[k] !== undefined) dst[k] = src.data[k];
        }
        return true;
      }
      return false;
    });
  }

  function duplicate() {
    copySelection();
    pasteSelection();
  }

  function toggleMarker(atFrame = S.frame) {
    perform('Toggle marker', cfg => {
      const idx = cfg.markers.findIndex(m => m.frame === atFrame);
      if (idx >= 0) cfg.markers.splice(idx, 1);
      else cfg.markers.push({ id: uniqueId('mk'), frame: atFrame, label: `M${cfg.markers.length + 1}`, color: cfg.theme.orange });
      return true;
    });
  }

  function setWorkArea(which) {
    perform(which === 'in' ? 'Mark In' : 'Mark Out', cfg => {
      cfg.workArea = cfg.workArea || { inFrame: null, outFrame: null };
      if (which === 'in') {
        cfg.workArea.inFrame = S.frame;
        if (cfg.workArea.outFrame !== null && cfg.workArea.outFrame <= S.frame) cfg.workArea.outFrame = null;
      } else {
        cfg.workArea.outFrame = Math.min(Math.max(1, S.timeline.frames), S.frame + 1);
        if (cfg.workArea.inFrame !== null && cfg.workArea.inFrame >= cfg.workArea.outFrame) cfg.workArea.inFrame = 0;
      }
      return true;
    });
  }

  function clearWorkArea() {
    perform('Clear In/Out area', cfg => {
      cfg.workArea = { inFrame: null, outFrame: null };
      return true;
    });
  }

  function jumpCutOrMarker(dir) {
    if (!S.timeline || !S.timeline.frames) return;
    const pts = new Set([0, S.timeline.frames - 1]);
    for (const v of S.timeline.video) pts.add(v.start);
    for (const m of S.timeline.markers) pts.add(m.frame);
    const sorted = [...pts].sort((a, b) => a - b);
    const next = dir < 0 ? [...sorted].reverse().find(f => f < S.frame) : sorted.find(f => f > S.frame);
    if (next !== undefined) CutPilot.viewer.seek?.(next);
  }

  function nudgeSelection(dx, dy) {
    const it = target();
    if (!it || !it.box || isLaneLocked(S.selected.kind)) return;
    perform('Move layer', cfg => {
      const d = target(S.selected, cfg);
      d.box.x = Math.round(d.box.x + dx);
      d.box.y = Math.round(d.box.y + dy);
      return true;
    });
  }

  function alignSelection(mode) {
    const it = target();
    if (!it || !it.box || isLaneLocked(S.selected.kind)) return;
    perform('Align layer', cfg => {
      const d = target(S.selected, cfg);
      const b = d.box;
      if (mode === 'left') b.x = 64;
      else if (mode === 'centerH') b.x = Math.round((1920 - b.w) / 2);
      else if (mode === 'right') b.x = Math.round(1920 - b.w - 64);
      else if (mode === 'top') b.y = 54;
      else if (mode === 'centerV') b.y = Math.round((1080 - b.h) / 2);
      else if (mode === 'bottom') b.y = Math.round(1080 - b.h - 54);
      return true;
    });
  }

  function toggleLaneLock(lane) {
    perform('Lock/unlock track', cfg => {
      const list = cfg.ui.lockedLanes;
      const idx = list.indexOf(lane);
      if (idx >= 0) list.splice(idx, 1); else list.push(lane);
      return true;
    });
  }

  function toggleLaneHide(lane) {
    perform('Show/hide track', cfg => {
      const list = cfg.ui.hiddenLanes;
      const idx = list.indexOf(lane);
      if (idx >= 0) list.splice(idx, 1); else list.push(lane);
      return true;
    });
  }

  function setSafeGuide(guide) {
    perform('Change visual guide', cfg => {
      cfg.ui.safeGuide = guide;
      return true;
    });
  }

  function setAudioPreset(preset) {
    const map = {
      balanced: { game: 0.85, bgm: 0.34, sfx: 1.0 },
      gameplay: { game: 1.0, bgm: 0.18, sfx: 0.9 },
      music: { game: 0.35, bgm: 0.85, sfx: 0.8 },
    };
    const vals = map[preset];
    if (!vals) return;
    perform('Apply audio preset', cfg => {
      cfg.audio.tracks.game.volume = vals.game;
      cfg.audio.tracks.bgm.volume = vals.bgm;
      cfg.audio.tracks.sfx.volume = vals.sfx;
      return true;
    });
  }

  function setTimelineTool(tool) {
    S.timelineTool = tool;
    $('btnToolSelect')?.classList.toggle('active', tool === 'select');
    $('btnToolRazor')?.classList.toggle('active', tool === 'razor');
    $('tlLanes')?.classList.toggle('razor-mode', tool === 'razor');
  }

  function shortcut(e) {
    const tag = (e.target?.tagName || '').toUpperCase();
    const typing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target?.isContentEditable;
    const mod = e.ctrlKey || e.metaKey;
    const k = e.key.toLowerCase();

    if (mod && k === 's') {
      e.preventDefault();
      if (e.shiftKey) CutPilot.modals.openSaveAs?.();
      else flushSave();
      return;
    }
    if (mod && k === 'n') { e.preventDefault(); CutPilot.modals.openNewProject?.(); return; }
    if (mod && k === 'o') { e.preventDefault(); CutPilot.modals.openProjectHub?.(); return; }
    if (mod && k === 'e') { e.preventDefault(); CutPilot.modals.openExportDialog?.(); return; }
    if (e.key === 'Escape') {
      $('projectPopover').hidden = true;
      $('contextMenu').hidden = true;
      if (S.timelineTool === 'razor') setTimelineTool('select');
      return;
    }
    if (typing || document.querySelector('dialog[open]')) return;

    if (mod && k === 'z') { e.preventDefault(); history(e.shiftKey ? 1 : -1); return; }
    if (mod && k === 'y') { e.preventDefault(); history(1); return; }
    if (mod && k === 'c') { e.preventDefault(); copySelection(); return; }
    if (mod && k === 'v') { e.preventDefault(); if (e.shiftKey) pasteStyle(); else pasteSelection(); return; }
    if (mod && k === 'd') { e.preventDefault(); duplicate(); return; }
    if (mod && (e.key === '+' || e.key === '=')) { e.preventDefault(); CutPilot.timeline.zoomStep?.(1); return; }
    if (mod && e.key === '-') { e.preventDefault(); CutPilot.timeline.zoomStep?.(-1); return; }

    if (e.altKey && e.key.startsWith('Arrow')) {
      e.preventDefault();
      const step = e.shiftKey ? 10 : 1;
      const dx = e.key === 'ArrowLeft' ? -step : e.key === 'ArrowRight' ? step : 0;
      const dy = e.key === 'ArrowUp' ? -step : e.key === 'ArrowDown' ? step : 0;
      nudgeSelection(dx, dy);
      return;
    }
    if (e.altKey && k === 'x') { e.preventDefault(); clearWorkArea(); return; }

    if (e.key === ' ') { e.preventDefault(); CutPilot.viewer.togglePlay?.(); return; }
    if (k === 'j') { e.preventDefault(); CutPilot.viewer.playback?.(-1); return; }
    if (k === 'k') { e.preventDefault(); CutPilot.viewer.stop?.(); return; }
    if (k === 'l') {
      e.preventDefault();
      if (e.shiftKey) {
        S.loopEnabled = !S.loopEnabled;
        $('btnLoop')?.setAttribute('aria-pressed', String(S.loopEnabled));
        setStatus(S.loopEnabled ? 'In–Out loop enabled' : 'Loop disabled');
      } else CutPilot.viewer.playback?.(1);
      return;
    }
    if (e.key === 'ArrowLeft') { e.preventDefault(); CutPilot.viewer.seek?.(S.frame - (e.shiftKey ? 10 : 1)); return; }
    if (e.key === 'ArrowRight') { e.preventDefault(); CutPilot.viewer.seek?.(S.frame + (e.shiftKey ? 10 : 1)); return; }
    if (e.key === 'ArrowUp') { e.preventDefault(); jumpCutOrMarker(-1); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); jumpCutOrMarker(1); return; }
    if (e.key === 'Home') { e.preventDefault(); CutPilot.viewer.seek?.(0); return; }
    if (e.key === 'End') { e.preventDefault(); CutPilot.viewer.seek?.(Math.max(0, (S.timeline?.frames || 1) - 1)); return; }
    if (k === 'i') { e.preventDefault(); setWorkArea('in'); return; }
    if (k === 'o') { e.preventDefault(); setWorkArea('out'); return; }
    if (k === 'v') { e.preventDefault(); setTimelineTool('select'); return; }
    if (k === 'b') { e.preventDefault(); setTimelineTool('razor'); return; }
    if (k === 'c') { e.preventDefault(); if (e.shiftKey) splitAllAtPlayhead(); else split(); return; }
    if (k === 'q') { e.preventDefault(); trimToPlayhead('start'); return; }
    if (k === 'w') { e.preventDefault(); trimToPlayhead('end'); return; }
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); if (e.shiftKey) rippleDelete(); else remove(); return; }
    if (k === 'm') { e.preventDefault(); toggleMarker(); return; }
    if (k === 's') { e.preventDefault(); S.snapping = !S.snapping; $('btnSnap')?.setAttribute('aria-pressed', String(S.snapping)); return; }
    if (k === 'd') { e.preventDefault(); CutPilot.viewer.toggleAnnotate?.(); return; }
    if (e.shiftKey && k === 'z') { e.preventDefault(); CutPilot.timeline.zoomToFit?.(); return; }
    if (e.key === '?' || e.key === 'F1') { e.preventDefault(); CutPilot.modals.openShortcuts?.(); return; }
  }

  Object.assign(CutPilot.api, { apiJson, load, flushSave, scheduleSave, refreshProjects, openProject, importFiles });
  Object.assign(CutPilot.actions, {
    setStatus, setSaveBadge, fmtTimecode, itemName, target, pick, recompile,
    begin, commit, cancel, perform, history, uniqueId, assignZ,
    isLaneLocked, isLaneHidden, insertVideo, addVisual, addAudio,
    duplicate, remove, rippleDelete, split, splitAllAtPlayhead, trimToPlayhead,
    copySelection, pasteSelection, pasteStyle, toggleMarker, setWorkArea, clearWorkArea,
    jumpCutOrMarker, nudgeSelection, alignSelection, toggleLaneLock, toggleLaneHide,
    setSafeGuide, setAudioPreset, setTimelineTool, setSegmentSpeed, setVideoLayoutPreset, clipSlice,
  });

  CutPilot.initApp = function initApp() {
    window.addEventListener('keydown', shortcut);
    window.addEventListener('resize', () => CutPilot.viewer.fitStage?.());
    window.addEventListener('click', e => {
      if (!e.target.closest('.project-pill-wrap')) $('projectPopover').hidden = true;
      if (!e.target.closest('#contextMenu')) $('contextMenu').hidden = true;
    });
    // Global drag & drop from Windows Explorer
    window.addEventListener('dragover', e => e.preventDefault());
    window.addEventListener('drop', e => {
      e.preventDefault();
      if (e.dataTransfer?.files?.length) {
        const onStage = Boolean(e.target.closest('#stageDropZone'));
        importFiles(e.dataTransfer.files, onStage ? 'video' : null);
      }
    });

    $('btnUndo')?.addEventListener('click', () => history(-1));
    $('btnRedo')?.addEventListener('click', () => history(1));
    $('btnSaveNow')?.addEventListener('click', () => flushSave());
    $('btnToolSelect')?.addEventListener('click', () => setTimelineTool('select'));
    $('btnToolRazor')?.addEventListener('click', () => setTimelineTool('razor'));
    $('btnSplit')?.addEventListener('click', () => split());
    $('btnSplitAll')?.addEventListener('click', () => splitAllAtPlayhead());
    $('btnMarker')?.addEventListener('click', () => toggleMarker());
    $('btnSnap')?.addEventListener('click', () => {
      S.snapping = !S.snapping;
      $('btnSnap').setAttribute('aria-pressed', String(S.snapping));
    });
    $('btnMarkIn')?.addEventListener('click', () => setWorkArea('in'));
    $('btnMarkOut')?.addEventListener('click', () => setWorkArea('out'));
    $('btnLoop')?.addEventListener('click', () => {
      S.loopEnabled = !S.loopEnabled;
      $('btnLoop').setAttribute('aria-pressed', String(S.loopEnabled));
    });
    $('btnImportMedia')?.addEventListener('click', () => $('importInput').click());
    $('btnEmptyImport')?.addEventListener('click', () => $('importInput').click());
    $('importInput')?.addEventListener('change', e => { importFiles(e.target.files); e.target.value = ''; });
    $('safeGuideSelect')?.addEventListener('change', e => setSafeGuide(e.target.value));

    CutPilot.viewer.init?.();
    CutPilot.timeline.init?.();
    CutPilot.inspector.init?.();
    CutPilot.modals.init?.();

    // Detect pywebview desktop bridge
    if (window.pywebview?.api) S.desktop = true;
    window.addEventListener('pywebviewready', () => { S.desktop = true; });

    load();
  };
})();
