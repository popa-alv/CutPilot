'use strict';
(() => {
  const CutPilot = window.CutPilot;
  const { C, $, S, api, actions } = CutPilot;
  const { FPS } = C;

  let previewAsset = null;

  function fmtBytes(b) {
    if (!b) return '0 MB';
    const mb = b / (1024 * 1024);
    return mb >= 1024 ? (mb / 1024).toFixed(2) + ' GB' : mb.toFixed(1) + ' MB';
  }

  function switchLibraryTab(tab) {
    S.libraryTab = tab;
    document.querySelectorAll('[data-lib-tab]').forEach(b => b.classList.toggle('active', b.dataset.libTab === tab));
    $('libraryTabMedia').hidden = tab !== 'media';
    $('libraryTabAudio').hidden = tab !== 'audio';
    $('libraryTabTemplates').hidden = tab !== 'templates';
  }

  function openMediaPreview(asset, info) {
    previewAsset = { asset, info };
    const box = $('libraryPreview');
    const holder = $('mediaPreview');
    holder.innerHTML = '';
    if (info.kind === 'video') {
      const v = document.createElement('video');
      v.src = asset; v.controls = true; v.preload = 'metadata';
      holder.appendChild(v);
    } else if (info.kind === 'audio') {
      const a = document.createElement('audio');
      a.src = asset; a.controls = true; a.preload = 'metadata';
      holder.appendChild(a);
    } else {
      const img = document.createElement('img');
      img.src = asset; img.alt = '';
      holder.appendChild(img);
    }
    $('btnSetLogo').hidden = info.kind !== 'image';
    box.hidden = false;
  }

  function renderLibrary() {
    const q = ($('librarySearch')?.value || '').trim().toLowerCase();
    const mediaBox = $('libraryTabMedia');
    const audioBox = $('libraryTabAudio');
    if (!mediaBox || !audioBox) return;
    mediaBox.innerHTML = '';
    audioBox.innerHTML = '';

    const entries = Object.entries(S.media || {}).sort((a, b) => a[0].localeCompare(b[0]));
    for (const [asset, info] of entries) {
      const name = asset.split('/').pop();
      if (q && !name.toLowerCase().includes(q)) continue;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.draggable = true;
      btn.addEventListener('dragstart', e => {
        e.dataTransfer.setData('application/x-cutpilot-asset', asset);
        e.dataTransfer.effectAllowed = 'copy';
      });
      const icon = info.kind === 'video' ? '🎬' : info.kind === 'audio' ? (info.builtin ? '✨' : '🎵') : '🖼';
      const metaText = info.kind === 'video'
        ? `${(info.frames / FPS).toFixed(1)}s · 1080p`
        : info.kind === 'audio'
          ? `${(info.samples / C.SR).toFixed(1)}s${info.builtin ? ' · CutPilot' : ''}`
          : 'Image';
      btn.innerHTML = `<span class="file-icon">${icon}</span><span class="file-copy"><strong>${C.esc(name)}</strong><small>${C.esc(metaText)}</small></span>`;
      btn.addEventListener('click', () => openMediaPreview(asset, info));
      btn.addEventListener('dblclick', () => {
        if (info.kind === 'video') actions.insertVideo(asset);
        else if (info.kind === 'audio') actions.addAudio(asset, 'sfx', S.frame);
        else actions.addVisual('logo', { file: asset });
      });
      if (info.kind === 'audio') audioBox.appendChild(btn);
      else mediaBox.appendChild(btn);
    }
    if (!mediaBox.children.length) mediaBox.innerHTML = '<small style="color:var(--muted)">No media yet. Drag files here or click + Import.</small>';
    if (!audioBox.children.length) audioBox.innerHTML = '<small style="color:var(--muted)">No audio files yet.</small>';
  }

  function renderContext() {
    const kindEl = $('contextKind');
    const nameEl = $('contextName');
    const ctrls = $('contextControls');
    if (!ctrls) return;
    ctrls.innerHTML = '';
    const item = actions.target();
    if (!item || !S.selected) {
      kindEl.textContent = 'Project';
      nameEl.textContent = S.cfg?.meta?.title || 'No selection';
      const b1 = document.createElement('button');
      b1.type = 'button'; b1.className = 'compact'; b1.textContent = '+ Text';
      b1.onclick = () => actions.addVisual('text');
      const b2 = document.createElement('button');
      b2.type = 'button'; b2.className = 'compact'; b2.textContent = '+ Subtitle';
      b2.onclick = () => addSubtitleTemplate();
      ctrls.append(b1, b2);
      return;
    }
    const labels = { segment: 'Video clip', card: 'Card', element: 'Visual layer', game: 'Game audio', bgm: 'Music', sfx: 'SFX' };
    kindEl.textContent = labels[S.selected.kind] || S.selected.kind;
    nameEl.textContent = actions.itemName(item);

    const addBtn = (txt, fn, cls = 'compact') => {
      const b = document.createElement('button');
      b.type = 'button'; b.className = cls; b.textContent = txt;
      b.onclick = fn;
      ctrls.appendChild(b);
    };
    addBtn('Split (C)', () => actions.split());
    addBtn('Trim start (Q)', () => actions.trimToPlayhead('start'));
    addBtn('Trim end (W)', () => actions.trimToPlayhead('end'));
    if (S.selected.kind !== 'segment') addBtn('Duplicate', () => actions.duplicate());
    addBtn('Copy style', () => actions.copySelection());
    addBtn('Paste style', () => actions.pasteStyle());
    addBtn('Delete', () => actions.remove(), 'compact danger');
  }

  function addSubtitleTemplate() {
    actions.addVisual('text', {
      text: 'Featured subtitle',
      fontSize: 44,
      box: { x: 260, y: 890, w: 1400, h: 110 },
      typography: { fontFamily: 'Segoe UI', bold: true, align: 'center' },
      bg: { enabled: true, color: '#0B1020', alpha: 0.82, paddingX: 28, paddingY: 14, radius: 14 },
    });
  }

  function addLowerThirdTemplate() {
    actions.addVisual('text', {
      text: 'Name · Role or key fact',
      fontSize: 36,
      box: { x: 96, y: 860, w: 720, h: 110 },
      animIn: 'slide-left', animInDur: 8, animOut: 'fade', animOutDur: 8,
      typography: { fontFamily: 'Segoe UI', bold: true, align: 'left' },
      bg: { enabled: true, color: '#0B1020', alpha: 0.85, paddingX: 24, paddingY: 14, radius: 12 },
    });
  }

  function makeField(label, inputEl, wide = false) {
    const wrap = document.createElement('div');
    wrap.className = 'field' + (wide ? ' wide' : '');
    const lb = document.createElement('label');
    lb.textContent = label;
    wrap.append(lb, inputEl);
    return wrap;
  }

  function bindInput(el, label, setter) {
    el.addEventListener('change', () => {
      actions.perform(label, cfg => { setter(cfg, el); return true; });
    });
    return el;
  }

  function renderTabs(tabs) {
    const strip = $('inspectorTabs');
    if (!strip) return;
    strip.innerHTML = '';
    if (!tabs.some(t => t.id === S.inspectorTab)) S.inspectorTab = tabs[0].id;
    for (const t of tabs) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'tab-btn' + (S.inspectorTab === t.id ? ' active' : '');
      b.textContent = t.label;
      b.onclick = () => { S.inspectorTab = t.id; renderInspector(); };
      strip.appendChild(b);
    }
  }

  function renderProjectInspector(root) {
    const tabs = [
      { id: 'main', label: 'Project' },
      { id: 'mix', label: 'Mix' },
      { id: 'ai', label: 'AI / Draw' },
    ];
    renderTabs(tabs);
    $('inspectorTitle').textContent = 'Project';

    if (S.inspectorTab === 'main') {
      const grid = document.createElement('div');
      grid.className = 'inspector-grid card-box';
      const tIn = Object.assign(document.createElement('input'), { value: S.cfg.meta.title });
      bindInput(tIn, 'Change title', (cfg, el) => { cfg.meta.title = el.value; });
      const hIn = Object.assign(document.createElement('input'), { value: S.cfg.meta.channelHandle || '' });
      bindInput(hIn, 'Change handle', (cfg, el) => { cfg.meta.channelHandle = el.value.slice(0, 64); });
      const sIn = Object.assign(document.createElement('input'), { value: S.cfg.meta.channelSocials || '' });
      bindInput(sIn, 'Change socials', (cfg, el) => { cfg.meta.channelSocials = el.value.slice(0, 64); });
      grid.append(
        makeField('Project title', tIn, true),
        makeField('Channel handle', hIn),
        makeField('Socials', sIn)
      );
      root.appendChild(grid);

      // Snapshots panel
      const snapBox = document.createElement('div');
      snapBox.className = 'card-box';
      snapBox.innerHTML = '<h3>Versions (Snapshots)</h3>';
      const row = document.createElement('div');
      row.className = 'transport-row';
      row.style.marginTop = '6px';
      const snapInput = Object.assign(document.createElement('input'), { placeholder: 'e.g. Before transitions' });
      const snapBtn = Object.assign(document.createElement('button'), { type: 'button', className: 'compact primary', textContent: 'Save' });
      snapBtn.onclick = async () => {
        await api.flushSave();
        await api.apiJson('/api/snapshots/create', { method: 'POST', body: JSON.stringify({ label: snapInput.value }) });
        snapInput.value = '';
        const { data } = await api.apiJson('/api/snapshots');
        S.snapshots = data.snapshots || [];
        actions.setStatus('Snapshot saved');
        renderInspector();
      };
      row.append(snapInput, snapBtn);
      snapBox.appendChild(row);
      for (const sn of (S.snapshots || []).slice(0, 8)) {
        const sr = document.createElement('div');
        sr.className = 'snapshot-row';
        sr.innerHTML = `<span><strong>${C.esc(sn.label)}</strong><br><small style="color:var(--muted)">${sn.frames} f</small></span>`;
        const rb = Object.assign(document.createElement('button'), { type: 'button', className: 'compact', textContent: 'Restore' });
        rb.onclick = async () => {
          if (!confirm(`Restore "${sn.label}"? An automatic backup will be saved first.`)) return;
          await api.flushSave();
          const { data, etag } = await api.apiJson('/api/snapshots/restore', {
            method: 'POST',
            headers: S.etag ? { 'If-Match': S.etag } : {},
            body: JSON.stringify({ id: sn.id }),
          });
          if (etag) S.etag = etag;
          S.cfg = C.normalizeConfig(data.config, S.media);
          actions.recompile(true);
          actions.setStatus('Snapshot restored');
        };
        sr.appendChild(rb);
        snapBox.appendChild(sr);
      }
      root.appendChild(snapBox);

      // Cache panel
      const cacheBox = document.createElement('div');
      cacheBox.className = 'card-box';
      const bytes = S.cacheStats?.totalReclaimableBytes || 0;
      cacheBox.innerHTML = `<h3>Project cache</h3><p style="font-size:11px;color:var(--muted);margin:4px 0">Current cache: <strong>${fmtBytes(bytes)}</strong></p>`;
      const clrBtn = Object.assign(document.createElement('button'), { type: 'button', className: 'compact', textContent: 'Clear preview cache' });
      clrBtn.onclick = async () => {
        const { data } = await api.apiJson('/api/cache/clear', { method: 'POST', body: '{}' });
        S.cacheStats = (await api.apiJson('/api/cache/stats')).data;
        actions.setStatus(`Cache cleared (${fmtBytes(data.freedBytes)} freed)`);
        renderInspector();
      };
      cacheBox.appendChild(clrBtn);
      root.appendChild(cacheBox);
    } else if (S.inspectorTab === 'mix') {
      renderAudioMix(root);
    } else {
      const box = document.createElement('div');
      box.className = 'card-box';
      box.innerHTML = `
        <div class="ai-head"><strong>Lightweight visual assistant</strong><span class="ai-badge">0% CPU · No API</span></div>
        <textarea id="aiPromptInput" placeholder="Describe the edit you want to request on this frame…"></textarea>
        <div class="transport-row">
          <button type="button" id="btnAiDraw" class="compact">✏ Draw (D)</button>
          <button type="button" id="btnAiCopy" class="compact primary">📋 Copy AI prompt with screenshot</button>
          <button type="button" id="btnAiProposal" class="compact">Review JSON proposal</button>
        </div>`;
      root.appendChild(box);
      box.querySelector('#btnAiDraw').onclick = () => CutPilot.viewer.toggleAnnotate?.(true);
      box.querySelector('#btnAiCopy').onclick = () => CutPilot.viewer.copyAnnotatedPrompt?.();
      box.querySelector('#btnAiProposal').onclick = () => $('proposalInput').click();
    }
  }

  function renderAudioMix(root) {
    const presetBox = document.createElement('div');
    presetBox.className = 'card-box';
    presetBox.innerHTML = '<h3>Mix presets</h3>';
    const row = document.createElement('div');
    row.className = 'transport-row';
    row.style.marginTop = '6px';
    for (const [id, label] of [['balanced', 'Balanced'], ['gameplay', 'Gameplay'], ['music', 'Music']]) {
      const b = Object.assign(document.createElement('button'), { type: 'button', className: 'compact', textContent: label });
      b.onclick = () => actions.setAudioPreset(id);
      row.appendChild(b);
    }
    presetBox.appendChild(row);
    root.appendChild(presetBox);

    const names = { game: 'Game audio', bgm: 'Music (BGM)', sfx: 'SFX' };
    for (const tk of C.TRACKS) {
      const tr = S.cfg.audio.tracks[tk];
      const box = document.createElement('div');
      box.className = 'card-box';
      const vol = Object.assign(document.createElement('input'), { type: 'range', min: 0, max: 2, step: 0.02, value: tr.volume });
      bindInput(vol, 'Track volume', (cfg, el) => { cfg.audio.tracks[tk].volume = Number(el.value); });
      box.append(makeField(`${names[tk]} (${Math.round(tr.volume * 100)}%)`, vol));
      root.appendChild(box);
    }
  }

  function renderSegmentInspector(root, seg) {
    renderTabs([
      { id: 'main', label: 'Clip' },
      { id: 'frame', label: 'Framing' },
      { id: 'fx', label: 'Effects' },
    ]);
    $('inspectorTitle').textContent = 'Video clip';

    if (S.inspectorTab === 'main') {
      const grid = document.createElement('div');
      grid.className = 'inspector-grid card-box';
      const lbl = Object.assign(document.createElement('input'), { value: seg.label || '' });
      bindInput(lbl, 'Rename clip', (cfg, el) => { actions.target(S.selected, cfg).label = el.value; });
      const spd = Object.assign(document.createElement('input'), { type: 'number', min: 0.25, max: 4, step: 0.05, value: seg.speed });
      spd.addEventListener('change', () => { actions.setSegmentSpeed(seg.id, Number(spd.value)); });
      const spdRow = document.createElement('div');
      spdRow.className = 'transport-row wide';
      for (const r of [0.5, 0.68, 1, 1.5, 2]) {
        const b = Object.assign(document.createElement('button'), { type: 'button', className: 'compact', textContent: `${r}×` });
        b.onclick = () => actions.setSegmentSpeed(seg.id, r);
        spdRow.appendChild(b);
      }
      const presetRow = document.createElement('div');
      presetRow.className = 'transport-row wide';
      for (const [k, txt] of [['full', '100% Full'], ['wide80', '80% Wide'], ['dock68', '68% Dock'], ['zoom120', '120% Zoom']]) {
        const b = Object.assign(document.createElement('button'), { type: 'button', className: 'compact', textContent: txt });
        b.onclick = () => actions.setVideoLayoutPreset(k);
        presetRow.appendChild(b);
      }
      const freezeBtn = Object.assign(document.createElement('button'), { type: 'button', className: 'compact wide', textContent: '❄ Freeze current frame' });
      freezeBtn.onclick = () => CutPilot.viewer.freezeCurrentFrame?.();
      grid.append(makeField('Name', lbl, true), makeField('Speed (0.25× – 4×)', spd, true), spdRow, presetRow, freezeBtn);
      root.appendChild(grid);
    } else if (S.inspectorTab === 'frame') {
      const grid = document.createElement('div');
      grid.className = 'inspector-grid card-box';
      const cutSel = document.createElement('select');
      const cutNames = {
        none: 'None', crossfade: 'Crossfade', 'flash-orange': 'Solar Flash',
        'zoom-punch': 'Zoom Punch', 'fade-black': 'Fade to black',
        'fade-white': 'Fade to white', 'wipe-left': 'Wipe left',
      };
      for (const c of C.CUTS) {
        const opt = document.createElement('option');
        opt.value = c; opt.textContent = cutNames[c] || c;
        if (seg.transitionOut.type === c) opt.selected = true;
        cutSel.appendChild(opt);
      }
      bindInput(cutSel, 'Exit transition', (cfg, el) => {
        const s = actions.target(S.selected, cfg);
        s.transitionOut.type = el.value;
        s.transitionOut.durationFrames = el.value === 'none' ? 0 : Math.max(6, s.transitionOut.durationFrames || 12);
      });
      const dur = Object.assign(document.createElement('input'), { type: 'number', min: 0, max: 60, value: seg.transitionOut.durationFrames });
      bindInput(dur, 'Transition duration (f)', (cfg, el) => {
        actions.target(S.selected, cfg).transitionOut.durationFrames = C.clamp(parseInt(el.value, 10) || 0, 0, 60);
      });
      const dockSel = document.createElement('select');
      for (const [val, txt] of [['none', 'No dock'], ['in', 'Dock in'], ['out', 'Dock out']]) {
        const o = new Option(txt, val);
        if (seg.dock.kind === val) o.selected = true;
        dockSel.appendChild(o);
      }
      bindInput(dockSel, 'Dock mode', (cfg, el) => { actions.target(S.selected, cfg).dock.kind = el.value; });
      const dockAt = Object.assign(document.createElement('input'), { type: 'number', value: seg.dock.atFrame });
      bindInput(dockAt, 'Dock start (f)', (cfg, el) => { actions.target(S.selected, cfg).dock.atFrame = parseInt(el.value, 10) || 0; });
      const dockDur = Object.assign(document.createElement('input'), { type: 'number', min: 0, max: 300, value: seg.dock.durationFrames });
      bindInput(dockDur, 'Dock duration (f)', (cfg, el) => { actions.target(S.selected, cfg).dock.durationFrames = C.clamp(parseInt(el.value, 10) || 0, 0, 300); });
      grid.append(
        makeField('Exit transition', cutSel, true),
        makeField('Transition duration (f)', dur, true),
        makeField('Dock animation', dockSel, true),
        makeField('Dock start (f)', dockAt),
        makeField('Dock duration (f)', dockDur)
      );
      for (const [k, lbl] of [['x', 'X'], ['y', 'Y'], ['w', 'Width'], ['h', 'Height']]) {
        const inp = Object.assign(document.createElement('input'), { type: 'number', value: Math.round(seg.videoBox[k]) });
        bindInput(inp, 'Framing ' + lbl, (cfg, el) => { actions.target(S.selected, cfg).videoBox[k] = Number(el.value) || 0; });
        grid.appendChild(makeField('Video ' + lbl, inp));
      }
      root.appendChild(grid);
    } else {
      const grid = document.createElement('div');
      grid.className = 'inspector-grid card-box';
      const labels = { brightness: 'Brightness', contrast: 'Contrast', saturation: 'Saturation', vignette: 'Vignette', blur: 'Blur', light: 'Light' };
      for (const [k, [, lo, hi]] of Object.entries(C.GRADE)) {
        const inp = Object.assign(document.createElement('input'), { type: 'range', min: lo, max: hi, step: 0.02, value: seg.grade[k] });
        bindInput(inp, 'Adjust ' + labels[k], (cfg, el) => { actions.target(S.selected, cfg).grade[k] = Number(el.value); });
        grid.appendChild(makeField(labels[k], inp));
      }
      root.appendChild(grid);
    }
  }

  function renderVisualInspector(root, item) {
    renderTabs([
      { id: 'main', label: 'Content' },
      { id: 'style', label: 'Style' },
      { id: 'anim', label: 'Animation' },
    ]);
    $('inspectorTitle').textContent = S.selected.kind === 'card' ? 'Card' : 'Visual layer';

    if (S.inspectorTab === 'main') {
      const grid = document.createElement('div');
      grid.className = 'inspector-grid card-box';
      if (item.type === 'text') {
        const ta = Object.assign(document.createElement('textarea'), { value: item.text || '' });
        bindInput(ta, 'Edit text', (cfg, el) => { actions.target(S.selected, cfg).text = el.value; });
        const col = Object.assign(document.createElement('input'), { type: 'color', value: item.color || '#FFFFFF' });
        bindInput(col, 'Text color', (cfg, el) => { actions.target(S.selected, cfg).color = el.value; });
        const fs = Object.assign(document.createElement('input'), { type: 'number', min: 8, max: 240, value: item.fontSize || 48 });
        bindInput(fs, 'Size (px)', (cfg, el) => { actions.target(S.selected, cfg).fontSize = Number(el.value); });
        grid.append(makeField('Text', ta, true), makeField('Color', col), makeField('Size (px)', fs));

        // Background box (bg) controls
        const bg = item.bg || { enabled: false, color: '#0B1020', alpha: 0.78, paddingX: 20, paddingY: 12, radius: 12 };
        const bgChk = Object.assign(document.createElement('input'), { type: 'checkbox', checked: Boolean(bg.enabled) });
        bindInput(bgChk, 'Text background', (cfg, el) => { actions.target(S.selected, cfg).bg.enabled = el.checked; });
        const bgCol = Object.assign(document.createElement('input'), { type: 'color', value: bg.color });
        bindInput(bgCol, 'Background color', (cfg, el) => { actions.target(S.selected, cfg).bg.color = el.value; });
        const bgAlpha = Object.assign(document.createElement('input'), { type: 'range', min: 0, max: 1, step: 0.05, value: bg.alpha });
        bindInput(bgAlpha, 'Background opacity', (cfg, el) => { actions.target(S.selected, cfg).bg.alpha = Number(el.value); });
        const bgRad = Object.assign(document.createElement('input'), { type: 'number', min: 0, max: 64, value: bg.radius });
        bindInput(bgRad, 'Corner radius', (cfg, el) => { actions.target(S.selected, cfg).bg.radius = Number(el.value); });
        grid.append(
          makeField('Show background box', bgChk, true),
          makeField('Background color', bgCol),
          makeField('Radius', bgRad),
          makeField('Background opacity', bgAlpha, true)
        );
      } else if (S.selected.kind === 'card') {
        const fieldLabels = {
          topTag: 'Header', tag: 'Tag', timeStr: 'Time', deltaStr: 'Delta',
          stratTitle: 'Strategy title', footerLeft: 'Left footer', footerRight: 'Right footer',
          title1: 'Title 1', title2: 'Title 2', chip1: 'Chip 1', chip2: 'Chip 2',
        };
        for (const fk of (C.CARD_FIELDS[item.mode] || [])) {
          const inp = Object.assign(document.createElement('input'), { value: item[fk] || '' });
          bindInput(inp, 'Edit ' + (fieldLabels[fk] || fk), (cfg, el) => { actions.target(S.selected, cfg)[fk] = el.value; });
          grid.appendChild(makeField(fieldLabels[fk] || fk, inp, fk === 'topTag' || fk === 'tag'));
        }
        const linesTa = Object.assign(document.createElement('textarea'), { value: (item.lines || []).join('\n') });
        bindInput(linesTa, 'Text lines', (cfg, el) => { actions.target(S.selected, cfg).lines = el.value.split('\n'); });
        grid.appendChild(makeField('Text lines', linesTa, true));
        const alphaIn = Object.assign(document.createElement('input'), { type: 'range', min: 0, max: 1, step: 0.05, value: item.alpha });
        bindInput(alphaIn, 'Panel opacity', (cfg, el) => { actions.target(S.selected, cfg).alpha = Number(el.value); });
        grid.appendChild(makeField(`Opacity (${Math.round(item.alpha * 100)}%)`, alphaIn, true));
        for (const [ck, clbl] of [['accentColor', 'Accent'], ['secondaryColor', 'Secondary'], ['titleColor', 'Title'], ['bodyColor', 'Body'], ['bgColor', 'Background']]) {
          const ci = Object.assign(document.createElement('input'), { type: 'color', value: item[ck] || '#FFFFFF' });
          bindInput(ci, clbl + ' color', (cfg, el) => { actions.target(S.selected, cfg)[ck] = el.value; });
          grid.appendChild(makeField(clbl, ci));
        }
        if (item.mode === 2) {
          for (const [bk, blbl] of [['showDrips', 'Drips'], ['showChips', 'Chips'], ['hasArrow', 'Arrow']]) {
            const cb = Object.assign(document.createElement('input'), { type: 'checkbox', checked: Boolean(item[bk]) });
            bindInput(cb, blbl, (cfg, el) => { actions.target(S.selected, cfg)[bk] = el.checked; });
            grid.appendChild(makeField(blbl, cb));
          }
        }
      } else if (item.type === 'hfTitle') {
        const tIn = Object.assign(document.createElement('input'), { value: item.text || '' });
        bindInput(tIn, 'Title text', (cfg, el) => { actions.target(S.selected, cfg).text = el.value; });
        grid.append(makeField('Title text', tIn, true));
      }
      root.appendChild(grid);
    } else if (S.inspectorTab === 'style') {
      const box = document.createElement('div');
      box.className = 'card-box';
      if (item.box) {
        box.innerHTML = '<h3>Viewer alignment</h3>';
        const alignRow = document.createElement('div');
        alignRow.className = 'align-row';
        alignRow.style.marginTop = '6px';
        for (const [mode, icon, title] of [
          ['left', '⟸', 'Left'], ['centerH', '↔', 'Center H'], ['right', '⟹', 'Right'],
          ['top', '⟰', 'Top'], ['centerV', '↕', 'Center V'], ['bottom', '⟱', 'Bottom'],
        ]) {
          const b = Object.assign(document.createElement('button'), { type: 'button', textContent: icon, title });
          b.onclick = () => actions.alignSelection(mode);
          alignRow.appendChild(b);
        }
        box.appendChild(alignRow);
        const geo = document.createElement('div');
        geo.className = 'inspector-grid';
        geo.style.marginTop = '8px';
        for (const [k, lbl] of [['x', 'X'], ['y', 'Y'], ['w', 'Width'], ['h', 'Height']]) {
          const inp = Object.assign(document.createElement('input'), { type: 'number', value: Math.round(item.box[k]) });
          bindInput(inp, 'Geometry ' + lbl, (cfg, el) => { actions.target(S.selected, cfg).box[k] = Number(el.value) || 0; });
          geo.appendChild(makeField(lbl, inp));
        }
        if (item.rotation !== undefined) {
          const rot = Object.assign(document.createElement('input'), { type: 'number', min: -180, max: 180, step: 0.5, value: item.rotation });
          bindInput(rot, 'Rotation', (cfg, el) => { actions.target(S.selected, cfg).rotation = Number(el.value) || 0; });
          geo.appendChild(makeField('Rotation (°)', rot, true));
        }
        box.appendChild(geo);
      }
      root.appendChild(box);
    } else {
      const grid = document.createElement('div');
      grid.className = 'inspector-grid card-box';
      const sf = Object.assign(document.createElement('input'), { type: 'number', min: 0, value: item.startFrame });
      bindInput(sf, 'Start frame', (cfg, el) => {
        const d = actions.target(S.selected, cfg);
        d.startFrame = Math.max(0, parseInt(el.value, 10) || 0);
        if (d.endFrame <= d.startFrame) d.endFrame = d.startFrame + 1;
        d.window = C.fresh(d.endFrame - d.startFrame);
      });
      const ef = Object.assign(document.createElement('input'), { type: 'number', min: 1, value: item.endFrame });
      bindInput(ef, 'End frame', (cfg, el) => {
        const d = actions.target(S.selected, cfg);
        d.endFrame = Math.max(d.startFrame + 1, parseInt(el.value, 10) || d.startFrame + 1);
        d.window = C.fresh(d.endFrame - d.startFrame);
      });
      grid.append(makeField('Start frame', sf), makeField('End frame', ef));
      const animLabels = { none: 'None', fade: 'Fade', 'slide-left': 'Slide left', 'slide-right': 'Slide right', 'slide-up': 'Slide up', pop: 'Pop', zoom: 'Zoom' };
      for (const [ak, lbl] of [['animIn', 'In'], ['animOut', 'Out']]) {
        const sel = document.createElement('select');
        for (const a of C.ANIMS) {
          const o = new Option(animLabels[a] || a, a);
          if (item[ak] === a) o.selected = true;
          sel.appendChild(o);
        }
        bindInput(sel, lbl + ' animation', (cfg, el) => {
          const d = actions.target(S.selected, cfg);
          d[ak] = el.value;
          d[ak + 'Dur'] = el.value === 'none' ? 0 : Math.max(6, d[ak + 'Dur'] || 6);
        });
        const dur = Object.assign(document.createElement('input'), { type: 'number', min: 0, max: 150, value: item[ak + 'Dur'] || 0 });
        bindInput(dur, lbl + ' duration', (cfg, el) => {
          actions.target(S.selected, cfg)[ak + 'Dur'] = Math.max(0, parseInt(el.value, 10) || 0);
        });
        grid.append(makeField(lbl, sel), makeField(lbl + ' (f)', dur));
      }
      root.appendChild(grid);
    }
  }

  function renderInspector() {
    const root = $('inspector');
    if (!root || !S.cfg) return;
    root.innerHTML = '';
    const item = actions.target();
    if (!item || !S.selected) {
      renderProjectInspector(root);
    } else if (S.selected.kind === 'segment') {
      renderSegmentInspector(root, item);
    } else if (S.selected.kind === 'card' || S.selected.kind === 'element') {
      renderVisualInspector(root, item);
    } else {
      renderTabs([{ id: 'main', label: 'Clip' }, { id: 'mix', label: 'Mix' }]);
      $('inspectorTitle').textContent = 'Audio';
      if (S.inspectorTab === 'mix') renderAudioMix(root);
      else {
        const grid = document.createElement('div');
        grid.className = 'inspector-grid card-box';
        const vol = Object.assign(document.createElement('input'), { type: 'range', min: 0, max: 2, step: 0.05, value: item.volume });
        bindInput(vol, 'Clip volume', (cfg, el) => { actions.target(S.selected, cfg).volume = Number(el.value); });
        grid.append(makeField(`Volume (${Math.round(item.volume * 100)}%)`, vol, true));
        root.appendChild(grid);
      }
    }
  }

  function init() {
    document.querySelectorAll('[data-lib-tab]').forEach(btn => {
      btn.addEventListener('click', () => switchLibraryTab(btn.dataset.libTab));
    });
    $('librarySearch')?.addEventListener('input', renderLibrary);
    $('btnClosePreview')?.addEventListener('click', () => { $('libraryPreview').hidden = true; previewAsset = null; });
    $('btnInsertMedia')?.addEventListener('click', () => {
      if (!previewAsset) return;
      const { asset, info } = previewAsset;
      if (info.kind === 'video') actions.insertVideo(asset);
      else if (info.kind === 'audio') actions.addAudio(asset, 'sfx', S.frame);
      else actions.addVisual('logo', { file: asset });
    });
    $('btnSetLogo')?.addEventListener('click', () => {
      if (!previewAsset || previewAsset.info.kind !== 'image') return;
      actions.perform('Set project logo', cfg => { cfg.meta.logoSrc = previewAsset.asset; return true; });
    });

    // Templates
    $('btnAddText')?.addEventListener('click', () => actions.addVisual('text'));
    $('btnAddSubtitle')?.addEventListener('click', addSubtitleTemplate);
    $('btnAddLowerThird')?.addEventListener('click', addLowerThirdTemplate);
    $('btnAddLogo')?.addEventListener('click', () => actions.addVisual('logo'));
    $('btnAddM1')?.addEventListener('click', () => actions.addVisual('card', { mode: 1 }));
    $('btnAddM2')?.addEventListener('click', () => actions.addVisual('card', { mode: 2 }));
    $('btnAddM2Arrow')?.addEventListener('click', () => actions.addVisual('card', { mode: 2, hasArrow: true }));
    $('btnAddCue')?.addEventListener('click', () => actions.addVisual('cue'));
    $('btnAddArrow')?.addEventListener('click', () => actions.addVisual('arrow'));
    $('btnAddTitle')?.addEventListener('click', () => actions.addVisual('hfTitle'));
  }

  Object.assign(CutPilot.inspector, { init, renderLibrary, renderContext, renderInspector });
})();
