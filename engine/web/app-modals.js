'use strict';
(() => {
  const CutPilot = window.CutPilot;
  const { C, $, S, api, actions } = CutPilot;

  let proposalState = null;
  let exportPollTimer = null;

  function slugPreview(str) {
    return (str || 'new-project')
      .normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
      .toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 64) || 'new-project';
  }

  function fmtSize(bytes) {
    if (!bytes) return '0 MB';
    const mb = bytes / (1024 * 1024);
    return mb >= 1024 ? (mb / 1024).toFixed(2) + ' GB' : mb.toFixed(1) + ' MB';
  }

  // --- Topbar Project Popover ---
  async function toggleProjectPopover() {
    const pop = $('projectPopover');
    if (!pop.hidden) { pop.hidden = true; return; }
    await api.refreshProjects();
    pop.innerHTML = '';
    for (const p of S.projects.slice(0, 5)) {
      const b = document.createElement('button');
      b.type = 'button';
      b.innerHTML = `<span>${p.isActive ? '● ' : ''}${C.esc(p.title)}</span><small style="color:var(--muted)">${p.durationSec}s</small>`;
      b.onclick = () => { pop.hidden = true; api.openProject(p.slug); };
      pop.appendChild(b);
    }
    pop.appendChild(document.createElement('hr'));
    const extra = [
      ['+ New project…', () => openNewProject()],
      ['Save as / Duplicate…', () => openSaveAs()],
      ['Open Project Manager…', () => openProjectHub()],
      ['Export .cutpilot bundle', () => { window.location.href = `/api/projects/export-bundle?slug=${encodeURIComponent(S.activeSlug)}`; }],
      ['Import .cutpilot bundle…', () => $('bundleImportInput').click()],
    ];
    for (const [label, fn] of extra) {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = label;
      b.onclick = () => { pop.hidden = true; fn(); };
      pop.appendChild(b);
    }
    pop.hidden = false;
  }

  // --- Project Hub Modal ---
  async function renderHubGrid() {
    const grid = $('hubGrid');
    if (!grid) return;
    const q = ($('hubSearch')?.value || '').trim().toLowerCase();
    const sort = $('hubSort')?.value || 'recent';
    let list = [...S.projects];
    if (q) list = list.filter(p => p.title.toLowerCase().includes(q) || p.slug.toLowerCase().includes(q));
    if (sort === 'name') list.sort((a, b) => a.title.localeCompare(b.title));
    grid.innerHTML = '';
    for (const p of list) {
      const card = document.createElement('div');
      card.className = 'project-card' + (p.isActive ? ' active' : '');
      const thumbHtml = p.coverUrl
        ? `<img loading="lazy" src="${C.esc(p.coverUrl)}" alt="">`
        : '<span>Empty project</span>';
      card.innerHTML = `
        <div class="project-thumb">${thumbHtml}${p.isActive ? '<span class="badge-active">OPEN</span>' : ''}</div>
        <strong>${C.esc(p.title)}</strong>
        <div class="project-meta"><span>${C.esc(p.slug)}</span><span>${p.durationSec}s · ${p.segmentCount} clips · ${fmtSize(p.sizeBytes)}</span></div>
        <div class="project-actions">
          <button type="button" class="compact primary" data-act="open">${p.isActive ? 'Active' : 'Open'}</button>
          <button type="button" class="compact" data-act="dup">Duplicate</button>
          <button type="button" class="compact" data-act="ren">Rename</button>
          <button type="button" class="compact" data-act="bundle">.cutpilot</button>
          <button type="button" class="compact danger" data-act="trash">Trash</button>
        </div>`;
      card.querySelector('[data-act="open"]').onclick = async () => {
        $('projectHubDialog').close();
        if (!p.isActive) await api.openProject(p.slug);
      };
      card.querySelector('[data-act="dup"]').onclick = async () => {
        await api.flushSave();
        await api.apiJson('/api/projects/save-as', { method: 'POST', body: JSON.stringify({ sourceSlug: p.slug, title: p.title + ' (copy)', switchTo: false }) });
        await api.refreshProjects();
        renderHubGrid();
      };
      card.querySelector('[data-act="ren"]').onclick = async () => {
        const next = prompt('New title for this project:', p.title);
        if (!next || next.trim() === p.title) return;
        await api.apiJson('/api/projects/rename', { method: 'POST', body: JSON.stringify({ slug: p.slug, title: next.trim() }) });
        await api.refreshProjects();
        renderHubGrid();
      };
      card.querySelector('[data-act="bundle"]').onclick = () => {
        window.location.href = `/api/projects/export-bundle?slug=${encodeURIComponent(p.slug)}`;
      };
      card.querySelector('[data-act="trash"]').onclick = async () => {
        if (!confirm(`Move "${p.title}" to projects/_trash/? (This is reversible)`)) return;
        await api.apiJson('/api/projects/trash', { method: 'POST', body: JSON.stringify({ slug: p.slug }) });
        if (p.isActive) { $('projectHubDialog').close(); await api.load(); }
        else { await api.refreshProjects(); renderHubGrid(); }
      };
      grid.appendChild(card);
    }
  }

  async function openProjectHub() {
    await api.refreshProjects();
    if ($('hubProjectsDir')) $('hubProjectsDir').textContent = S.projectsDir || 'projects/';
    renderHubGrid();
    $('projectHubDialog')?.showModal();
  }

  // --- New Project Modal ---
  function openNewProject() {
    $('newProjTitle').value = '';
    $('newProjSlugPreview').textContent = 'projects/new-project/';
    $('newProjectDialog')?.showModal();
    $('newProjTitle').focus();
  }

  // --- Save As Modal ---
  function openSaveAs() {
    $('saveAsTitle').value = (S.cfg?.meta?.title || S.activeSlug || 'Project') + ' (copy)';
    $('saveAsOutputs').checked = false;
    $('saveAsSwitch').checked = true;
    $('saveAsDialog')?.showModal();
    $('saveAsTitle').focus();
  }

  // --- Export Modal ---
  function openExportDialog() {
    if (!S.cfg) return;
    $('expFilename').value = `${S.cfg.meta.slug || 'video'}.mp4`;
    const wa = S.cfg.workArea;
    const hasRange = wa && (wa.inFrame !== null || wa.outFrame !== null);
    const rangeOpt = $('expScope').querySelector('option[value="range"]');
    if (rangeOpt) {
      rangeOpt.disabled = !hasRange;
      rangeOpt.textContent = hasRange
        ? `In–Out work area only (${actions.fmtTimecode(wa.inFrame ?? 0)} – ${actions.fmtTimecode(wa.outFrame ?? S.timeline.frames)})`
        : 'In–Out work area only (not set)';
    }
    $('expScope').value = 'full';
    $('expStatusBox').hidden = true;
    $('expResultLinks').hidden = true;
    $('btnExpCancelJob').hidden = true;
    $('exportDialog')?.showModal();
  }

  async function startExport(kind) {
    if (!S.cfg) return;
    const saved = await api.flushSave();
    if (!saved) return;
    const rev = (S.etag || '').replace(/^"|"$/g, '');
    const wa = S.cfg.workArea || {};
    const useRange = $('expScope').value === 'range' && (wa.inFrame !== null || wa.outFrame !== null);
    const body = {
      revision: rev,
      kind,
      filename: $('expFilename').value.trim() || `${S.cfg.meta.slug}.mp4`,
      quality: $('expQuality').value,
      range: useRange ? { inFrame: wa.inFrame ?? 0, outFrame: wa.outFrame ?? S.timeline.frames } : null,
      normalizeLufs: $('expLufs').checked,
      includeQa: $('expQa').checked,
    };
    $('expStatusBox').hidden = false;
    $('expResultLinks').hidden = true;
    $('expStatusText').textContent = 'Starting export…';
    try {
      const { data } = await api.apiJson('/api/render', { method: 'POST', body: JSON.stringify(body) });
      S.renderJob = data.jobId;
      $('btnExpCancelJob').hidden = false;
      pollExportJob(data.jobId);
    } catch (err) {
      $('expStatusText').textContent = 'Error: ' + err.message;
    }
  }

  function pollExportJob(jobId) {
    if (exportPollTimer) clearTimeout(exportPollTimer);
    exportPollTimer = setTimeout(async () => {
      try {
        const { data } = await api.apiJson(`/api/render/${jobId}`);
        $('expStatusText').textContent = `${data.stage || data.state}`;
        if (data.state === 'succeeded') {
          S.renderJob = null;
          $('btnExpCancelJob').hidden = true;
          const links = $('expResultLinks');
          links.innerHTML = '';
          if (data.output?.mp4) {
            const a = document.createElement('a');
            a.className = 'action-link'; a.href = '/' + data.output.mp4; a.download = $('expFilename').value || 'video.mp4';
            a.textContent = '⬇ Download MP4';
            links.appendChild(a);
          }
          if (window.pywebview?.api?.open_output_folder) {
            const b = document.createElement('button');
            b.type = 'button'; b.className = 'compact'; b.textContent = '📂 Open output folder';
            b.onclick = () => window.pywebview.api.open_output_folder(S.activeSlug);
            links.appendChild(b);
          }
          links.hidden = false;
          return;
        }
        if (data.state === 'failed' || data.state === 'canceled') {
          S.renderJob = null;
          $('btnExpCancelJob').hidden = true;
          $('expStatusText').textContent = data.state === 'canceled' ? 'Export canceled.' : ('Error: ' + (data.diagnostic || 'unknown failure'));
          return;
        }
        pollExportJob(jobId);
      } catch {
        S.renderJob = null;
        $('btnExpCancelJob').hidden = true;
      }
    }, 650);
  }

  // --- Shortcuts Sheet ---
  function openShortcuts() {
    const grid = $('shortcutsGrid');
    const groups = [
      ['Projects', [
        ['Ctrl+N', 'New project'], ['Ctrl+O', 'Project Manager'],
        ['Ctrl+S', 'Save now'], ['Ctrl+Shift+S', 'Save as'], ['Ctrl+E', 'Export'],
      ]],
      ['Transport', [
        ['Space', 'Play / Pause'], ['J / K / L', 'Reverse / Stop / Forward'],
        ['← / →', '±1 frame (+Shift ±10)'], ['↑ / ↓', 'Prev / next cut or marker'],
        ['I / O', 'Mark In / Out'], ['Alt+X', 'Clear In/Out'], ['Shift+L', 'Loop In–Out'],
      ]],
      ['Editing', [
        ['V / B', 'Select / Razor'], ['C / Shift+C', 'Split / Split all'],
        ['Q / W', 'Trim start / end'], ['Del / Shift+Del', 'Delete / Ripple delete'],
        ['Ctrl+Z / Ctrl+Y', 'Undo / Redo'], ['Ctrl+C / Ctrl+V', 'Copy / Paste'],
        ['Ctrl+Shift+V', 'Paste style'], ['M / S', 'Marker / Snap'],
      ]],
      ['Viewer & Zoom', [
        ['D', 'Draw mode'], ['Alt+Arrows', 'Nudge layer 1px (+Shift 10px)'],
        ['Ctrl+Wheel', 'Timeline zoom'], ['Shift+Z', 'Fit timeline'], ['? / F1', 'Shortcuts'],
      ]],
    ];
    grid.innerHTML = groups.map(([title, rows]) =>
      `<div class="card-box"><h3>${title}</h3>` +
      rows.map(([k, desc]) => `<div class="shortcut-item"><kbd>${k}</kbd><span>${desc}</span></div>`).join('') +
      '</div>'
    ).join('');
    $('shortcutsDialog')?.showModal();
  }

  // --- Proposal Review ---
  async function handleProposalFile(file) {
    if (!file) return;
    $('proposalFileName').textContent = file.name;
    $('proposalChanges').innerHTML = '';
    $('btnProposalApply').disabled = true;
    $('proposalDialog').showModal();
    try {
      const parsed = JSON.parse(await file.text());
      const { data } = await api.apiJson('/api/proposal/review', { method: 'POST', body: JSON.stringify(parsed) });
      proposalState = { raw: parsed, reviewed: data };
      $('proposalStatus').textContent = data.changed ? 'Valid proposal ready to apply.' : 'No changes compared to the saved version.';
      $('btnProposalApply').disabled = !data.changed;
    } catch (err) {
      proposalState = null;
      $('proposalStatus').textContent = 'Proposal rejected: ' + err.message;
    }
  }

  function init() {
    $('btnProjectSwitch')?.addEventListener('click', toggleProjectPopover);
    $('btnNewProjectTop')?.addEventListener('click', openNewProject);
    $('btnShortcuts')?.addEventListener('click', openShortcuts);
    $('btnShortcutsClose')?.addEventListener('click', () => $('shortcutsDialog').close());
    $('btnExportOpen')?.addEventListener('click', openExportDialog);

    // Hub
    $('btnHubClose')?.addEventListener('click', () => $('projectHubDialog').close());
    $('btnHubNew')?.addEventListener('click', () => { $('projectHubDialog').close(); openNewProject(); });
    $('btnHubImportBundle')?.addEventListener('click', () => $('bundleImportInput').click());
    $('btnHubImportFolder')?.addEventListener('click', async () => {
      let folder = null;
      if (window.pywebview?.api?.pick_folder) folder = await window.pywebview.api.pick_folder();
      else folder = prompt('Local path of the project folder to import:');
      if (!folder) return;
      try {
        await api.flushSave();
        await api.apiJson('/api/projects/import-folder', { method: 'POST', body: JSON.stringify({ path: folder, openNow: true }) });
        $('projectHubDialog').close();
        await api.load();
      } catch (err) {
        alert('Could not import folder: ' + err.message);
      }
    });
    $('hubSearch')?.addEventListener('input', renderHubGrid);
    $('hubSort')?.addEventListener('change', renderHubGrid);

    // New Project
    $('newProjTitle')?.addEventListener('input', e => {
      $('newProjSlugPreview').textContent = `projects/${slugPreview(e.target.value)}/`;
    });
    $('btnNewCancel')?.addEventListener('click', () => $('newProjectDialog').close());
    $('btnNewCancelX')?.addEventListener('click', () => $('newProjectDialog').close());
    $('btnNewCreate')?.addEventListener('click', async () => {
      const title = $('newProjTitle').value.trim() || 'New Project';
      await api.flushSave();
      await api.apiJson('/api/projects/create', {
        method: 'POST',
        body: JSON.stringify({
          title,
          template: $('newProjTemplate').value,
          channelHandle: $('newProjHandle').value.trim(),
          channelSocials: $('newProjSocials').value.trim(),
          openNow: true,
        }),
      });
      $('newProjectDialog').close();
      await api.load();
    });

    // Save As
    $('btnSaveAsCancel')?.addEventListener('click', () => $('saveAsDialog').close());
    $('btnSaveAsCancelX')?.addEventListener('click', () => $('saveAsDialog').close());
    $('btnSaveAsConfirm')?.addEventListener('click', async () => {
      const title = $('saveAsTitle').value.trim();
      if (!title) return;
      await api.flushSave();
      const switchTo = $('saveAsSwitch').checked;
      await api.apiJson('/api/projects/save-as', {
        method: 'POST',
        body: JSON.stringify({ title, includeOutputs: $('saveAsOutputs').checked, switchTo }),
      });
      $('saveAsDialog').close();
      if (switchTo) await api.load();
      else await api.refreshProjects();
    });

    // .cutpilot bundle file input
    $('bundleImportInput')?.addEventListener('change', e => {
      if (e.target.files?.length) api.importFiles(e.target.files);
      e.target.value = '';
    });

    // Export dialog
    $('btnExportClose')?.addEventListener('click', () => $('exportDialog').close());
    $('btnExportCloseX')?.addEventListener('click', () => $('exportDialog').close());
    $('btnExpStart')?.addEventListener('click', () => startExport('mp4'));
    $('btnExpKdenlive')?.addEventListener('click', () => startExport('kdenlive'));
    $('btnExpCapcut')?.addEventListener('click', () => startExport('capcut-spec'));
    $('btnExpCancelJob')?.addEventListener('click', async () => {
      if (!S.renderJob) return;
      await api.apiJson(`/api/render/${S.renderJob}/cancel`, { method: 'POST', body: '{}' });
    });

    // Proposal dialog
    $('proposalInput')?.addEventListener('change', e => {
      if (e.target.files?.[0]) handleProposalFile(e.target.files[0]);
      e.target.value = '';
    });
    $('btnProposalClose')?.addEventListener('click', () => $('proposalDialog').close());
    $('btnProposalApply')?.addEventListener('click', async () => {
      if (!proposalState) return;
      const { data, etag } = await api.apiJson('/api/proposal/apply', {
        method: 'POST',
        headers: S.etag ? { 'If-Match': S.etag } : {},
        body: JSON.stringify(proposalState.raw),
      });
      if (etag) S.etag = etag;
      S.cfg = C.normalizeConfig(data.config, S.media);
      $('proposalDialog').close();
      actions.recompile(true);
      actions.setStatus('Proposal applied');
    });
  }

  Object.assign(CutPilot.modals, { init, openProjectHub, openNewProject, openSaveAs, openExportDialog, openShortcuts });

  // Bootstrap CutPilot once all 6 scripts are loaded
  CutPilot.initApp();
})();
