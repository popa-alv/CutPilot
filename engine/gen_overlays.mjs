import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const DEFAULT_ENGINE = fs.realpathSync(path.dirname(fileURLToPath(import.meta.url)));
const STUDIO_HOME = path.resolve(DEFAULT_ENGINE, "..");

function loadLocalEnv(envPath) {
  if (!fs.existsSync(envPath)) return;
  try {
    for (const rawLine of fs.readFileSync(envPath, "utf8").split(/\r?\n/)) {
      const line = rawLine.trim();
      if (!line || line.startsWith("#")) continue;
      const eq = line.indexOf("=");
      if (eq <= 0) continue;
      const key = line.slice(0, eq).trim();
      let val = line.slice(eq + 1).trim();
      if (val.length >= 2 && val[0] === val[val.length - 1] && (val[0] === '"' || val[0] === "'")) {
        val = val.slice(1, -1);
      }
      if (key && !(key in process.env)) process.env[key] = val;
    }
  } catch {}
}

loadLocalEnv(path.join(STUDIO_HOME, ".env.local"));

const TOOLCHAIN_SISTEMA = process.env.CUTPILOT_TOOLCHAIN_DIR?.trim()
  ? path.join(process.env.CUTPILOT_TOOLCHAIN_DIR.trim(), "sistema")
  : null;
const FACES = ["Segoe UI","Arial","Arial Black","Impact","Trebuchet MS","Georgia","Consolas","Bahnschrift"];
const sha = bytes => createHash("sha256").update(bytes).digest("hex");

let _sharpMod = null;
function sharp() {
  if (_sharpMod) return _sharpMod;
  const candidates = [path.join(STUDIO_HOME, "node_modules/sharp"), "sharp"];
  if (TOOLCHAIN_SISTEMA) candidates.push(path.join(TOOLCHAIN_SISTEMA, "node_modules/sharp"));
  for (const modPath of candidates) {
    try {
      _sharpMod = require(modPath);
      return _sharpMod;
    } catch {}
  }
  throw new Error("'sharp' was not found. Run 'npm install' in the CutPilot root directory or set CUTPILOT_TOOLCHAIN_DIR in .env.local.");
}

function resolveFfprobe() {
  if (process.env.CUTPILOT_FFPROBE_PATH?.trim()) return process.env.CUTPILOT_FFPROBE_PATH.trim();
  if (TOOLCHAIN_SISTEMA) {
    const candidate = path.join(TOOLCHAIN_SISTEMA, "tools/ffmpeg/ffprobe.exe");
    if (fs.existsSync(candidate)) return candidate;
  }
  return "ffprobe";
}

function localPath(rootDir, p, existing = true) {
  const absolute = path.resolve(rootDir, p);
  let check = absolute;
  while (!fs.existsSync(check) && path.dirname(check) !== check) check = path.dirname(check);
  const resolved = path.resolve(fs.realpathSync(check), path.relative(check, absolute));
  const inside = path.relative(rootDir, resolved);
  if (inside === ".." || inside.startsWith(".." + path.sep) || path.isAbsolute(inside) ||
    /^src[\\/]snapshots(?:[\\/]|$)/i.test(inside) || (existing && !fs.existsSync(resolved))) {
    throw new Error("Invalid project path: " + p);
  }
  return resolved;
}

function resolveAssetPath(engineDir, projectDir, asset) {
  if (asset.startsWith("/engine-assets/")) {
    const assetsRoot = path.join(engineDir, "assets");
    return localPath(assetsRoot, asset.slice("/engine-assets/".length), true);
  }
  const p = localPath(projectDir, asset.slice(1), true);
  const namespace = path.join(projectDir, asset.split("/")[1]);
  if (!p.toLowerCase().startsWith((namespace + path.sep).toLowerCase())) {
    throw new Error("Invalid asset namespace: " + asset);
  }
  return p;
}

export function loadCore(engineDir = DEFAULT_ENGINE) {
  const corePath = path.join(engineDir, "web/studio-core.js");
  const source = fs.readFileSync(corePath, "utf8");
  const context = vm.createContext(Object.create(null), {codeGeneration:{strings:false,wasm:false}});
  new vm.Script(source, {filename:"studio-core.js"}).runInContext(context, {timeout:4000});
  return context.StudioCore;
}

export function probeMedia(raw, core = loadCore(), engineDir = DEFAULT_ENGINE, projectDir = DEFAULT_ENGINE) {
  const refs = new Map();
  if (raw.meta?.logoSrc) refs.set(raw.meta.logoSrc, "image");
  const ver = raw.schemaVersion ?? 2;
  if (ver >= 4) {
    for (const segment of raw.segments ?? []) refs.set(segment.source, "video");
    for (const item of raw.freeElements ?? []) if (item.type === "logo" && item.file) refs.set(item.file, "image");
  } else if (raw.meta?.videoSrc) {
    refs.set(raw.meta.videoSrc, "video");
  }
  const audio = raw.audio ?? {};
  if (ver === 2) {
    if (audio.bgmSrc) refs.set(audio.bgmSrc, "audio");
    for (const c of audio.sfx ?? []) refs.set(c.file, "audio");
  } else {
    for (const k of ["bgm", "sfx"]) {
      for (const c of audio.tracks?.[k]?.clips ?? []) refs.set(c.file, "audio");
    }
  }
  return Object.fromEntries([...refs].map(([asset, kind]) => {
    core.asset(asset, "asset");
    const p = resolveAssetPath(engineDir, projectDir, asset);
    const stat = fs.statSync(p, {bigint:true});
    const info = {kind, size:Number(stat.size), mtimeNs:String(stat.mtimeNs)};
    if (kind !== "image") {
      const dump = execFileSync(resolveFfprobe(),
        ["-v","error","-show_streams","-of","json",p],
        {encoding:"utf8", cwd:projectDir, windowsHide:true});
      const {streams} = JSON.parse(dump);
      const video = streams.find(s => s.codec_type === "video");
      const sound = streams.find(s => s.codec_type === "audio");
      if (kind === "video") {
        if (video?.avg_frame_rate !== "30/1" || video.r_frame_rate !== "30/1" || video.width !== 1920 || video.height !== 1080 ||
          !Number(video.nb_frames) || !["1:1","N/A"].includes(video.sample_aspect_ratio ?? "1:1")) {
          throw new Error(asset + " must be 1920x1080/30 CFR");
        }
        info.frames = Number(video.nb_frames);
        info.videoTicks = info.frames * 200000;
        info.videoStream = video.index;
        info.color = Object.fromEntries(["color_space","color_range","color_primaries","color_transfer"].filter(k => video[k]).map(k => [k, video[k]]));
      }
      if (kind === "audio" && !sound) throw new Error(asset + " has no audio stream");
      info.audioStream = sound?.index ?? null;
      if (sound) {
        const [u, v] = sound.time_base.split("/").map(Number);
        info.samples = sound.duration_ts === undefined
          ? core.quant(Number(sound.duration ?? 0), 48000)
          : Math.floor(sound.duration_ts * u * 48000 / v + .5);
        info.channels = sound.channels;
      }
    }
    return [asset, info];
  }));
}

const measurementCache = new Map();
const faceCache = new Map();
const fontSamples = "MMMM iii WgQ 7-#?";
function raster(svg) {
  return sharp()(Buffer.from(svg), {limitInputPixels:100_000_000}).ensureAlpha();
}
async function faceFor(core, family, weight, italic) {
  const key = [family, weight, italic].join("/");
  if (!faceCache.has(key)) faceCache.set(key, (async () => {
    for (const face of [...new Set([family, "Segoe UI", "Arial"])]) {
      const samples = await Promise.all(["monospace", "serif"].map(fallback => {
        const s = {family:face + ", " + fallback, size:32, weight, italic, tracking:0, align:"left"};
        return raster(core.svgDoc(core.glyph(fontSamples, s, 12, 56, "#FFFFFF"), {x:0,y:0,w:450,h:84})).raw().toBuffer();
      }));
      if (samples[0].equals(samples[1])) return face;
    }
    return "Arial, sans-serif";
  })());
  return faceCache.get(key);
}
async function metrics(core, text, style) {
  if (!text) return 0;
  const s = {...style, align:"left"}, key = JSON.stringify([text, s]);
  if (!measurementCache.has(key)) {
    if (measurementCache.size > 4096) measurementCache.clear();
    measurementCache.set(key, (async () => {
      const count = [...text].length;
      if (count > 200 && (s.size + s.tracking) * count > 16000) return 16001;
      const pad = Math.ceil(s.size * 1.6 + s.strokeWidth + 16);
      const width = Math.min(18000, Math.max(2 * pad + 2, Math.ceil(count * (s.size * 1.4 + Math.max(0, s.tracking)) + pad * 2)));
      const height = Math.ceil(s.size * 3 + pad);
      const glyph = core.glyph(text, s, pad, s.size * 1.6, "#FFFFFF", Boolean(s.strokeWidth));
      const data = await raster(core.svgDoc(glyph, {x:0,y:0,w:width,h:height})).raw().toBuffer();
      let left = width, right = -1;
      for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) if (data[(y * width + x) * 4 + 3]) {
        if (x < left) left = x;
        if (x > right) right = x;
      }
      return right < 0 ? 0 : Math.max(right + 1 - pad, right + 1 - left) + (/ $/.test(text) ? s.size * .26 + s.tracking : 0);
    })());
  }
  return measurementCache.get(key);
}
async function logoData(engineDir, projectDir, asset, template) {
  const source = fs.readFileSync(resolveAssetPath(engineDir, projectDir, asset));
  if (!template) {
    const png = await sharp()(source).rotate().png().toBuffer();
    return {layer:"data:image/png;base64," + png.toString("base64"), hash:sha(source)};
  }
  const mask = Buffer.from('<svg width="58" height="58"><rect width="58" height="58" rx="10" fill="white"/></svg>');
  const png = await sharp()(source).resize(58, 58, {fit:"cover"}).ensureAlpha().composite([{input:mask, blend:"dest-in"}]).png().toBuffer();
  return {uri:"data:image/png;base64," + png.toString("base64"), hash:sha(source)};
}
async function itemLayout(core, cfg, item, logo) {
  const fonts = new Map();
  if (item.typography) {
    const families = item.typography.fontFamily === "template" ? FACES : [item.typography.fontFamily];
    const weights = item.typography.bold === null ? [400, 500, 600, 700] : [item.typography.bold ? 700 : 400];
    await Promise.all(families.flatMap(family => weights.map(async weight => {
      fonts.set(family + "/" + weight, await faceFor(core, family, weight, item.typography.italic));
    })));
  }
  const layout = await core.layout(item, (text, s) => metrics(core, text, s), {
    logo: item.type === "logo" ? logo?.layer : item.mode === 1 ? logo?.uri : undefined,
    resolve: (f, w) => fonts.get(f + "/" + w) ?? f,
    meta: cfg.meta,
  });
  return {layout, fonts:Object.fromEntries([...fonts].sort())};
}

async function paintPixels(core, l, bounds, shadow, border = "") {
  const layer = part => Buffer.from(core.svgDoc(part, bounds));
  const effects = [];
  if (l.shadowLayer) {
    let image = raster(core.svgDoc(l.shadowLayer, bounds));
    if (shadow.blur > 0) image = image.blur(Math.max(.3, shadow.blur));
    effects.push({input:await image.png().toBuffer()});
  }
  effects.push({input:layer(l.textLayer + l.legacyArrow + border)});
  return raster(core.svgDoc(l.shape, bounds)).composite(effects).toColourspace("srgb").png().toBuffer();
}

function writeOut(dest, bytes) {
  fs.mkdirSync(path.dirname(dest), {recursive:true});
  const tmp = dest + "." + process.pid + "." + Math.random().toString(16).slice(2) + ".tmp";
  try { fs.writeFileSync(tmp, bytes); fs.renameSync(tmp, dest); }
  finally { if (fs.existsSync(tmp)) fs.unlinkSync(tmp); }
}
const json = data => JSON.stringify(data, null, 2) + "\n";

async function renderItem(core, cfg, item, logo, dir, {stage = false} = {}) {
  if (item.type === "hfTitle") return {title:true, ...core.titleLayout(item)};
  const {layout, fonts} = await itemLayout(core, cfg, item, logo);
  const {ink, shape, shadowLayer, textLayer, legacyArrow, markup, ...geometry} = layout;
  const {id, startFrame, endFrame, z, window, animIn, animOut, animInDur, animOutDur, segmentId, keyframes, ...paint} = item;
  const metaExtra = item.mode === 1 ? {h:cfg.meta.channelHandle, s:cfg.meta.channelSocials} : null;
  const hash = sha(json({v:core.VERSION, fonts, logo:item.mode === 1 || item.type === "logo" ? logo?.hash ?? null : null, metaExtra, paint, engine:sharp().versions}));
  const bounds = {x:Math.floor(ink.x), y:Math.floor(ink.y), w:Math.ceil(ink.x + ink.w) - Math.floor(ink.x), h:Math.ceil(ink.y + ink.h) - Math.floor(ink.y)};
  if (bounds.w * bounds.h > 40_000_000) throw new Error(item.id + ": artwork bounds exceed the raster budget");
  const file = hash + ".png", metadata = {hash, file, bounds, ...geometry, fonts};
  const pngPath = path.join(dir, file);
  if (!fs.existsSync(pngPath)) {
    writeOut(pngPath, await paintPixels(core, layout, bounds, item.typography?.shadow));
  }
  writeOut(path.join(dir, hash + ".json"), json(metadata));
  if (stage) {
    const frame = cfg.segments.find(s => s.id === item.segmentId)?.videoBox ?? {x:561,y:153,w:1311,h:738};
    const border = item.mode === 1 ? core.border(item, frame) : "";
    const alias = "prev_" + item.id + ".png";
    writeOut(path.join(dir, alias), await paintPixels(core, layout, core.FULL, item.typography?.shadow, border));
  }
  return metadata;
}

async function main(argv = process.argv.slice(2)) {
  const opts = {};
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (!arg.startsWith("--") && !opts.project) opts.project = arg;
    else if (["--engine","--project","--config","--output","--item","--manifest"].includes(arg) && i + 1 < argv.length) opts[arg.slice(2)] = argv[++i];
    else throw new Error("Usage: gen_overlays.mjs [project | --project path] [--engine path] [--config file] [--manifest file] [--output dir] [--item id]");
  }
  const engineDir = opts.engine ? fs.realpathSync(opts.engine) : DEFAULT_ENGINE;
  const projectDir = opts.project ? fs.realpathSync(opts.project) : process.cwd();
  const core = loadCore(engineDir);
  const defaultCfg = fs.existsSync(path.join(projectDir, "edit_config.json")) ? "edit_config.json" : "src/edit_config.json";
  const cfgPath = opts.config ? path.resolve(projectDir, opts.config) : localPath(projectDir, defaultCfg);
  const raw = JSON.parse(fs.readFileSync(cfgPath, "utf8"));
  const media = opts.manifest
    ? JSON.parse(fs.readFileSync(path.resolve(projectDir, opts.manifest), "utf8"))
    : probeMedia(raw, core, engineDir, projectDir);
  const cfg = core.normalizeConfig(raw, media);
  const dir = opts.output ? path.resolve(projectDir, opts.output) : localPath(projectDir, "assets/overlays", false);
  const logos = new Map();
  function artwork(item) {
    if (item.mode !== 1 && item.type !== "logo") return;
    const template = item.mode === 1;
    const source = item.file ?? cfg.meta.logoSrc ?? "/engine-assets/default_logo.png";
    const key = source + "/" + template;
    if (!logos.has(key)) logos.set(key, logoData(engineDir, projectDir, source, template));
    return logos.get(key);
  }
  const visuals = [...cfg.cards, ...cfg.freeElements];
  if (opts.item) {
    const item = visuals.find(x => x.id === opts.item);
    if (!item) throw new Error("Unknown visual item");
    console.log(JSON.stringify(await renderItem(core, cfg, item, await artwork(item), dir)));
    return;
  }
  const entries = Object.create(null);
  for (const item of visuals) {
    entries[item.id] = await renderItem(core, cfg, item, await artwork(item), dir, {stage: !opts.output});
    if (entries[item.id].file) console.log("RENDERED", item.id, entries[item.id].file);
  }
  writeOut(path.join(dir, "studio-layout.json"), json({version:core.VERSION, items:entries}));
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(error => { console.error(error.message); process.exitCode = 1; });
}
