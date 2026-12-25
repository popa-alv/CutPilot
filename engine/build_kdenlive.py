#!/usr/bin/env python3
"""
build_kdenlive.py — Generic Kdenlive (.kdenlive + .kdenlivetitle) project generator
para el flujo oficial de `estilo-yt-edit` (Solar Drip).

Uso:
  python build_kdenlive.py [--project <ruta_proyecto>]

Lee (relativo a <ruta_proyecto>):
  - src/edit_config.json
  - assets/overlays/studio-layout.json

Genera:
  - assets/overlays/kdenlive_mode1_hud_clean.png       (placa Modo 1 100 % libre de texto)
  - output/kdenlive/titles/<card_id>.kdenlivetitle     (tarjetas 100 % editables: placa + pills + textos)
  - output/kdenlive/<slug>.kdenlive                    (proyecto MLT/Kdenlive con pistas V1-V4 y A1-A4)
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw


TICKS_PER_FRAME = 200_000
SAMPLE_RATE = 48_000


def hex_to_rgba_str(hex_color: str, alpha: int = 255) -> str:
    h = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return f"255,255,255,{alpha}"
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return f"{r},{g},{b},{alpha}"


def resolve_asset_path(project_root: Path, rel_path: str) -> Path:
    clean = rel_path.lstrip("/\\")
    return (project_root / clean).resolve()


def linear_to_db(vol: float) -> float:
    return 20.0 * math.log10(max(float(vol), 1e-4))


def field_color_hex(field_name: str, card: dict) -> str:
    if field_name == "tag":
        return "#0B1020"
    if field_name == "topTag":
        return "#EAF0FF"
    if field_name in ("timeStr", "title1"):
        return card.get("titleColor", "#FFFFFF")
    if field_name in ("deltaStr", "title2", "chip2", "footerRight"):
        return card.get("secondaryColor", "#00E5FF")
    if field_name in ("chip1", "stratTitle", "footerLeft"):
        return "#FFB347"
    return card.get("bodyColor", "#F2F6FF")


def map_qt_align(align: str | None) -> int:
    if align == "right":
        return 2
    if align == "center":
        return 4
    return 1


def ensure_clean_mode1_plate(project_root: Path) -> Path:
    src = (project_root / "assets" / "overlays" / "capcut_mode1_hud.png").resolve()
    dst = (project_root / "assets" / "overlays" / "kdenlive_mode1_hud_clean.png").resolve()
    if not src.exists():
        raise FileNotFoundError(f"Missing Mode 1 plate PNG: {src}")
    im = Image.open(src).convert("RGBA")
    draw = ImageDraw.Draw(im)
    # Remove baked top-left title text while preserving left diamond & right // + logo
    draw.rectangle((68, 12, 560, 68), fill=(10, 15, 31, 235))
    im.save(dst)
    return dst


def plate_png_for_card(project_root: Path, card: dict, clean_mode1_plate: Path) -> Path:
    if card.get("mode") == 1:
        return clean_mode1_plate
    if card.get("hasArrow"):
        return (project_root / "assets" / "overlays" / "capcut_mode2_card_arrow.png").resolve()
    return (project_root / "assets" / "overlays" / "capcut_mode2_card.png").resolve()


def build_kdenlivetitle_xml(
    project_root: Path,
    card: dict,
    layout_item: dict,
    duration_frames: int,
    clean_mode1_plate: Path,
) -> str:
    plate_path = plate_png_for_card(project_root, card, clean_mode1_plate)
    if not plate_path.exists():
        raise FileNotFoundError(f"Missing plate PNG: {plate_path}")

    angle = float(layout_item.get("angle", card.get("rotation", 0.0)) or 0.0)
    out_frame = max(1, duration_frames - 1)

    lines: list[str] = [
        f'<kdenlivetitle duration="{duration_frames}" LC_NUMERIC="C" width="1920" height="1080" out="{out_frame}">',
        '  <item type="QGraphicsPixmapItem" z-index="0">',
        '    <position x="0" y="0">',
        '      <transform>1,0,0,0,1,0,0,0,1</transform>',
        '    </position>',
        f'    <content url="{escape(plate_path.as_posix())}"/>',
        '  </item>',
    ]

    for field in layout_item.get("fields", []):
        breaks = field.get("breaks") or []
        text = "\n".join(str(b) for b in breaks if str(b).strip() != "")
        if not text:
            continue

        field_name = str(field.get("field", ""))
        style = field.get("style") or {}
        family = str(style.get("family") or "Segoe UI")
        size = int(round(float(style.get("size") or 24)))
        weight = int(round(float(style.get("weight") or 700)))
        italic = 1 if style.get("italic") else 0
        align = map_qt_align(style.get("align"))
        tracking = float(style.get("tracking") or 0.0)
        outline_w = int(round(float(style.get("strokeWidth") or 0)))
        color_rgba = hex_to_rgba_str(field_color_hex(field_name, card), 255)

        if abs(angle) > 0.01 and field.get("polygon"):
            pos_x = float(field["polygon"][0]["x"])
            pos_y = float(field["polygon"][0]["y"])
            rad = math.radians(angle)
            c = math.cos(rad)
            s = math.sin(rad)
            transform = f"{c:.6f},{s:.6f},0,{-s:.6f},{c:.6f},0,0,0,1"
        else:
            pos_x = float(field.get("x", 0))
            pos_y = float(field.get("y", 0))
            c, s = 1.0, 0.0
            transform = "1,0,0,0,1,0,0,0,1"

        # Native pill background (QGraphicsRectItem, z-index=1) matching Solar Drip
        pill_spec: tuple[str, str, int, float, float] | None = None
        if field_name == "tag":
            pill_spec = ("255,107,26,255", "255,107,26,255", 0, 12.0, 5.0)
        elif field_name in ("deltaStr", "chip2"):
            pill_spec = ("11,16,32,220", "0,229,255,255", 2, 10.0, 5.0)
        elif field_name == "chip1":
            pill_spec = ("11,16,32,220", "255,107,26,255", 2, 10.0, 5.0)

        if pill_spec is not None:
            brush_rgba, pen_rgba, pen_w, pad_x, pad_y = pill_spec
            fw = float(field.get("w", 120))
            fh = float(field.get("h", size))
            rx = pos_x - pad_x * c + pad_y * s
            ry = pos_y - pad_x * s - pad_y * c
            rw = fw + 2.0 * pad_x
            rh = fh + 2.0 * pad_y
            lines.extend(
                [
                    '  <item type="QGraphicsRectItem" z-index="1">',
                    f'    <position x="{rx:.2f}" y="{ry:.2f}">',
                    f'      <transform>{transform}</transform>',
                    '    </position>',
                    (
                        f'    <content brushcolor="{brush_rgba}" pencolor="{pen_rgba}" '
                        f'penwidth="{pen_w}" rect="0,0,{rw:.1f},{rh:.1f}"/>'
                    ),
                    '  </item>',
                ]
            )

        lines.extend(
            [
                '  <item type="QGraphicsTextItem" z-index="2">',
                f'    <position x="{pos_x:.2f}" y="{pos_y:.2f}">',
                f'      <transform>{transform}</transform>',
                '    </position>',
                (
                    f'    <content font="{escape(family)}" font-pixel-size="{size}" '
                    f'font-weight="{weight}" font-italic="{italic}" font-underline="0" '
                    f'font-color="{color_rgba}" font-outline="{outline_w}" '
                    f'font-outline-color="7,11,40,255" alignment="{align}" '
                    f'letter-spacing="{tracking:.2f}" line-spacing="0">'
                    f'{escape(text)}</content>'
                ),
                '  </item>',
            ]
        )

    lines.append('  <startviewport rect="0,0,1920,1080"/>')
    lines.append('  <endviewport rect="0,0,1920,1080"/>')
    lines.append('  <background color="0,0,0,0"/>')
    lines.append("</kdenlivetitle>")
    return "\n".join(lines)


def build_dock_rect_expr(seg: dict, clip_in: int) -> str | None:
    mode = seg.get("mode", "fullscreen")
    dock = seg.get("dock") or {}
    kind = dock.get("kind", "none")
    at_f = int(dock.get("atFrame", 0) or 0)
    dur_f = int(dock.get("durationFrames", 0) or 0)
    vb = seg.get("videoBox") or {"x": 561, "y": 153, "w": 1311, "h": 738}
    dock_rect = f"{int(vb['x'])} {int(vb['y'])} {int(vb['w'])} {int(vb['h'])} 1.000000"
    full_rect = "0 0 1920 1080 1.000000"

    if mode != "mode1":
        return None
    if kind == "in" and dur_f > 0:
        t0 = clip_in
        t1 = clip_in + at_f
        t2 = clip_in + at_f + dur_f
        return f"{t0}={full_rect};{t1}~={full_rect};{t2}={dock_rect}"
    if kind == "out" and dur_f > 0:
        t0 = clip_in
        t1 = clip_in + at_f
        t2 = min(clip_in + int(seg["frameCount"]) - 1, clip_in + at_f + dur_f)
        return f"{t0}={dock_rect};{t1}~={dock_rect};{t2}={full_rect}"
    return f"{clip_in}={dock_rect}"


def build_card_fade_rect(dur_f: int, fade_frames: int = 6) -> str | None:
    if dur_f < fade_frames * 2 + 2:
        return None
    f_in = fade_frames
    f_out_start = dur_f - 1 - fade_frames
    f_end = dur_f - 1
    return (
        f"0=0 0 1920 1080 0.000000;"
        f"{f_in}=0 0 1920 1080 1.000000;"
        f"{f_out_start}=0 0 1920 1080 1.000000;"
        f"{f_end}=0 0 1920 1080 0.000000"
    )


def build_project(project_root: Path) -> None:
    edit_config_path = project_root / "src" / "edit_config.json"
    studio_layout_path = project_root / "assets" / "overlays" / "studio-layout.json"
    out_dir = project_root / "output" / "kdenlive"
    titles_dir = out_dir / "titles"

    config = json.loads(edit_config_path.read_text(encoding="utf-8"))
    layout = json.loads(studio_layout_path.read_text(encoding="utf-8"))
    layout_items = layout.get("items") or {}

    slug = str(config["meta"].get("slug") or project_root.name)
    kdenlive_path = out_dir / f"{slug}.kdenlive"

    fps = int(config["meta"]["fps"])
    width = int(config["meta"]["width"])
    height = int(config["meta"]["height"])

    video_path = resolve_asset_path(project_root, config["meta"]["videoSrc"])
    if not video_path.exists():
        raise FileNotFoundError(f"Missing video source: {video_path}")
    video_posix = video_path.as_posix()

    segments = [s for s in config["segments"] if not s.get("disabled")]
    total_frames = sum(int(s["frameCount"]) for s in segments)
    last_frame = max(0, total_frames - 1)

    out_dir.mkdir(parents=True, exist_ok=True)
    titles_dir.mkdir(parents=True, exist_ok=True)

    clean_mode1_plate = ensure_clean_mode1_plate(project_root)
    referenced_files: set[Path] = {video_path, clean_mode1_plate}

    # 1. Generate .kdenlivetitle files for all cards
    cards = sorted(config["cards"], key=lambda c: int(c["startFrame"]))
    card_titles_xml: dict[str, str] = {}
    card_backup_pngs: dict[str, Path] = {}

    for card in cards:
        cid = card["id"]
        if cid not in layout_items:
            raise KeyError(f"Card '{cid}' not found in studio-layout.json")
        item = layout_items[cid]
        dur = max(1, int(card["endFrame"]) - int(card["startFrame"]))
        title_xml = build_kdenlivetitle_xml(project_root, card, item, dur, clean_mode1_plate)
        title_file = titles_dir / f"{cid}.kdenlivetitle"
        title_file.write_text(title_xml, encoding="utf-8")
        card_titles_xml[cid] = title_xml

        referenced_files.add(plate_png_for_card(project_root, card, clean_mode1_plate))

        backup_png = (project_root / "assets" / "overlays" / item["file"]).resolve()
        if not backup_png.exists():
            raise FileNotFoundError(f"Missing backup PNG: {backup_png}")
        card_backup_pngs[cid] = backup_png
        referenced_files.add(backup_png)

    # 2. Collect audio assets
    bgm_track = config["audio"]["tracks"]["bgm"]
    game_track = config["audio"]["tracks"]["game"]
    sfx_track = config["audio"]["tracks"]["sfx"]

    bgm_clip = bgm_track["clips"][0]
    bgm_path = resolve_asset_path(project_root, bgm_clip["file"])
    if not bgm_path.exists():
        raise FileNotFoundError(f"Missing BGM: {bgm_path}")
    referenced_files.add(bgm_path)

    unique_sfx_paths: dict[str, Path] = {}
    sfx_producer_ids: dict[str, str] = {}
    for clip in sfx_track["clips"]:
        p = resolve_asset_path(project_root, clip["file"])
        if not p.exists():
            raise FileNotFoundError(f"Missing SFX: {p}")
        referenced_files.add(p)
        key = p.as_posix()
        if key not in unique_sfx_paths:
            unique_sfx_paths[key] = p
            sfx_producer_ids[key] = f"prod_sfx_{len(unique_sfx_paths)}"

    # 3. Split SFX clips into non-overlapping lanes (A3, A4, ...)
    sfx_lanes: list[list[tuple[int, int, str, float]]] = [[], []]
    sfx_lane_ends = [0, 0]
    sorted_sfx = sorted(sfx_track["clips"], key=lambda c: int(c["startSample"]))
    for clip in sorted_sfx:
        start_f = int(round(int(clip["startSample"]) / SAMPLE_RATE * fps))
        dur_f = max(1, int(round(int(clip["window"]["length"]) / SAMPLE_RATE * fps)))
        end_f = start_f + dur_f
        p_key = resolve_asset_path(project_root, clip["file"]).as_posix()
        prod_id = sfx_producer_ids[p_key]
        vol = float(clip.get("volume", 1.0)) * float(sfx_track.get("volume", 1.0))

        placed = False
        for lane_idx in range(len(sfx_lanes)):
            if start_f >= sfx_lane_ends[lane_idx]:
                sfx_lanes[lane_idx].append((start_f, dur_f, prod_id, vol))
                sfx_lane_ends[lane_idx] = end_f
                placed = True
                break
        if not placed:
            sfx_lanes.append([(start_f, dur_f, prod_id, vol)])
            sfx_lane_ends.append(end_f)

    # 4. Build MLT XML for Kdenlive
    xml_parts: list[str] = [
        '<?xml version="1.0" encoding="utf-8"?>',
        (
            f'<mlt LC_NUMERIC="C" producer="main_bin" '
            f'root="{escape(project_root.as_posix())}" version="7.28.0">'
        ),
        (
            f'  <profile colorspace="709" description="HD 1080p 30 fps" '
            f'display_aspect_den="9" display_aspect_num="16" '
            f'frame_rate_den="1" frame_rate_num="{fps}" height="{height}" '
            f'progressive="1" sample_aspect_den="1" sample_aspect_num="1" width="{width}"/>'
        ),
    ]

    # Black track producer
    xml_parts.extend(
        [
            f'  <producer id="black_track" in="0" out="{last_frame}">',
            f'    <property name="length">{total_frames}</property>',
            '    <property name="eof">continue</property>',
            '    <property name="resource">black</property>',
            '    <property name="aspect_ratio">1</property>',
            '    <property name="mlt_service">color</property>',
            '    <property name="mlt_image_format">rgba</property>',
            '    <property name="set.test_audio">0</property>',
            '  </producer>',
        ]
    )

    bin_entries: list[str] = []
    next_kdenlive_id = 2

    def alloc_kid() -> int:
        nonlocal next_kdenlive_id
        val = next_kdenlive_id
        next_kdenlive_id += 1
        return val

    # Main video bin producer + dedicated track producers (never share across tracks!)
    video_kid = alloc_kid()
    xml_parts.extend(
        [
            '  <producer id="prod_video_main" in="0" out="10000">',
            '    <property name="length">10001</property>',
            '    <property name="eof">pause</property>',
            f'    <property name="resource">{escape(video_posix)}</property>',
            '    <property name="mlt_service">avformat</property>',
            f'    <property name="kdenlive:id">{video_kid}</property>',
            f'    <property name="kdenlive:clipname">{escape(video_path.name)}</property>',
            '  </producer>',
            '  <producer id="prod_video_bg" in="0" out="10000">',
            '    <property name="length">10001</property>',
            '    <property name="eof">pause</property>',
            f'    <property name="resource">{escape(video_posix)}</property>',
            '    <property name="mlt_service">avformat</property>',
            '    <property name="set.test_audio">1</property>',
            '    <property name="set.test_image">0</property>',
            f'    <property name="kdenlive:id">{video_kid}</property>',
            '  </producer>',
            '  <producer id="prod_video_v2" in="0" out="10000">',
            '    <property name="length">10001</property>',
            '    <property name="eof">pause</property>',
            f'    <property name="resource">{escape(video_posix)}</property>',
            '    <property name="mlt_service">avformat</property>',
            '    <property name="set.test_audio">1</property>',
            '    <property name="set.test_image">0</property>',
            f'    <property name="kdenlive:id">{video_kid}</property>',
            '  </producer>',
            '  <producer id="prod_video_a1" in="0" out="10000">',
            '    <property name="length">10001</property>',
            '    <property name="eof">pause</property>',
            f'    <property name="resource">{escape(video_posix)}</property>',
            '    <property name="mlt_service">avformat</property>',
            '    <property name="set.test_audio">0</property>',
            '    <property name="set.test_image">1</property>',
            f'    <property name="kdenlive:id">{video_kid}</property>',
            '  </producer>',
        ]
    )
    bin_entries.append(f'    <entry producer="prod_video_main" in="0" out="{last_frame}"/>')

    # Separate timewarp producers for V1 (bg), V2 (gameplay), and A1 (audio, pitch preserved)
    seg_producers_bg: dict[str, tuple[str, int, int]] = {}
    seg_producers_v2: dict[str, tuple[str, int, int]] = {}
    seg_producers_a1: dict[str, tuple[str, int, int]] = {}
    for seg in segments:
        sid = seg["id"]
        speed = float(seg.get("speed", 1.0))
        src_in_f = int(round(int(seg["srcStartTick"]) / TICKS_PER_FRAME))
        frame_count = int(seg["frameCount"])

        if abs(speed - 1.0) > 1e-4:
            prod_bg = f"prod_warp_bg_{sid}"
            prod_v2 = f"prod_warp_v2_{sid}"
            prod_a1 = f"prod_warp_a1_{sid}"
            clip_in = int(round(src_in_f / speed))
            clip_out = clip_in + frame_count - 1
            warp_len = clip_out + 100
            if seg.get("mode") == "mode1":
                xml_parts.extend(
                    [
                        f'  <producer id="{prod_bg}" in="0" out="{warp_len - 1}">',
                        f'    <property name="length">{warp_len}</property>',
                        '    <property name="eof">pause</property>',
                        f'    <property name="resource">{speed}:{escape(video_posix)}</property>',
                        '    <property name="mlt_service">timewarp</property>',
                        f'    <property name="warp_speed">{speed}</property>',
                        f'    <property name="warp_resource">{escape(video_posix)}</property>',
                        '    <property name="warp_pitch">0</property>',
                        '    <property name="set.test_audio">1</property>',
                        '    <property name="set.test_image">0</property>',
                        f'    <property name="kdenlive:id">{video_kid}</property>',
                        '  </producer>',
                    ]
                )
                seg_producers_bg[sid] = (prod_bg, clip_in, clip_out)

            xml_parts.extend(
                [
                    f'  <producer id="{prod_v2}" in="0" out="{warp_len - 1}">',
                    f'    <property name="length">{warp_len}</property>',
                    '    <property name="eof">pause</property>',
                    f'    <property name="resource">{speed}:{escape(video_posix)}</property>',
                    '    <property name="mlt_service">timewarp</property>',
                    f'    <property name="warp_speed">{speed}</property>',
                    f'    <property name="warp_resource">{escape(video_posix)}</property>',
                    '    <property name="warp_pitch">0</property>',
                    '    <property name="set.test_audio">1</property>',
                    '    <property name="set.test_image">0</property>',
                    f'    <property name="kdenlive:id">{video_kid}</property>',
                    '  </producer>',
                    f'  <producer id="{prod_a1}" in="0" out="{warp_len - 1}">',
                    f'    <property name="length">{warp_len}</property>',
                    '    <property name="eof">pause</property>',
                    f'    <property name="resource">{speed}:{escape(video_posix)}</property>',
                    '    <property name="mlt_service">timewarp</property>',
                    f'    <property name="warp_speed">{speed}</property>',
                    f'    <property name="warp_resource">{escape(video_posix)}</property>',
                    '    <property name="warp_pitch">1</property>',
                    '    <property name="set.test_audio">0</property>',
                    '    <property name="set.test_image">1</property>',
                    f'    <property name="kdenlive:id">{video_kid}</property>',
                    '  </producer>',
                ]
            )
            seg_producers_v2[sid] = (prod_v2, clip_in, clip_out)
            seg_producers_a1[sid] = (prod_a1, clip_in, clip_out)
        else:
            clip_in = src_in_f
            clip_out = clip_in + frame_count - 1
            if seg.get("mode") == "mode1":
                seg_producers_bg[sid] = ("prod_video_bg", clip_in, clip_out)
            seg_producers_v2[sid] = ("prod_video_v2", clip_in, clip_out)
            seg_producers_a1[sid] = ("prod_video_a1", clip_in, clip_out)

    # BGM producer
    bgm_kid = alloc_kid()
    xml_parts.extend(
        [
            f'  <producer id="prod_bgm" in="0" out="{last_frame}">',
            f'    <property name="length">{total_frames}</property>',
            '    <property name="eof">pause</property>',
            f'    <property name="resource">{escape(bgm_path.as_posix())}</property>',
            '    <property name="mlt_service">avformat</property>',
            f'    <property name="kdenlive:id">{bgm_kid}</property>',
            f'    <property name="kdenlive:clipname">{escape(bgm_path.name)}</property>',
            '  </producer>',
        ]
    )
    bin_entries.append(f'    <entry producer="prod_bgm" in="0" out="{last_frame}"/>')

    # SFX producers
    for p_key, p_path in unique_sfx_paths.items():
        pid = sfx_producer_ids[p_key]
        kid = alloc_kid()
        xml_parts.extend(
            [
                f'  <producer id="{pid}" in="0" out="300">',
                '    <property name="length">301</property>',
                '    <property name="eof">pause</property>',
                f'    <property name="resource">{escape(p_path.as_posix())}</property>',
                '    <property name="mlt_service">avformat</property>',
                f'    <property name="kdenlive:id">{kid}</property>',
                f'    <property name="kdenlive:clipname">{escape(p_path.name)}</property>',
                '  </producer>',
            ]
        )
        bin_entries.append(f'    <entry producer="{pid}" in="0" out="60"/>')

    # Title producers (editable .kdenlivetitle cards)
    for card in cards:
        cid = card["id"]
        dur = max(1, int(card["endFrame"]) - int(card["startFrame"]))
        kid = alloc_kid()
        pid = f"prod_title_{cid}"
        xml_parts.extend(
            [
                f'  <producer id="{pid}" in="0" out="{dur - 1}">',
                f'    <property name="length">{dur}</property>',
                '    <property name="eof">pause</property>',
                '    <property name="resource"/>',
                '    <property name="mlt_service">kdenlivetitle</property>',
                '    <property name="kdenlive:clip_type">2</property>',
                f'    <property name="kdenlive:id">{kid}</property>',
                f'    <property name="kdenlive:clipname">Card Editable - {escape(cid)}</property>',
                f'    <property name="xmldata">{escape(card_titles_xml[cid])}</property>',
                '  </producer>',
            ]
        )
        bin_entries.append(f'    <entry producer="{pid}" in="0" out="{dur - 1}"/>')

    # Backup baked PNG producers
    for card in cards:
        cid = card["id"]
        dur = max(1, int(card["endFrame"]) - int(card["startFrame"]))
        kid = alloc_kid()
        pid = f"prod_baked_{cid}"
        png_posix = card_backup_pngs[cid].as_posix()
        xml_parts.extend(
            [
                f'  <producer id="{pid}" in="0" out="{total_frames - 1}">',
                f'    <property name="length">{total_frames}</property>',
                '    <property name="eof">pause</property>',
                f'    <property name="resource">{escape(png_posix)}</property>',
                '    <property name="mlt_service">qimage</property>',
                '    <property name="ttl">25</property>',
                '    <property name="aspect_ratio">1</property>',
                f'    <property name="kdenlive:id">{kid}</property>',
                f'    <property name="kdenlive:clipname">Card PNG Backup - {escape(cid)}</property>',
                '  </producer>',
            ]
        )
        bin_entries.append(f'    <entry producer="{pid}" in="0" out="{dur - 1}"/>')

    # main_bin playlist (version 1.04 cleanly auto-upgrades in Kdenlive 24+/25+)
    xml_parts.extend(
        [
            '  <playlist id="main_bin">',
            '    <property name="kdenlive:docproperties.decimalPoint">.</property>',
            '    <property name="kdenlive:docproperties.kdenliveversion">22.12.0</property>',
            '    <property name="kdenlive:docproperties.profile">atsc_1080p_30</property>',
            '    <property name="kdenlive:docproperties.version">1.04</property>',
            '    <property name="xml_retain">1</property>',
            *bin_entries,
            '  </playlist>',
        ]
    )

    track_tractors: list[tuple[str, bool, bool]] = []  # (tractor_id, is_audio, hide_video)

    def add_track(
        track_key: str,
        track_name: str,
        entries_xml: list[str],
        is_audio: bool,
        hide_video: bool = False,
        track_volume: float | None = None,
    ) -> None:
        pl_a = f"playlist_{track_key}_a"
        pl_b = f"playlist_{track_key}_b"
        tr_id = f"tractor_{track_key}"
        xml_parts.append(f'  <playlist id="{pl_a}">')
        if is_audio:
            xml_parts.append('    <property name="kdenlive:audio_track">1</property>')
        xml_parts.extend(entries_xml)
        xml_parts.append("  </playlist>")

        xml_parts.append(f'  <playlist id="{pl_b}">')
        if is_audio:
            xml_parts.append('    <property name="kdenlive:audio_track">1</property>')
        xml_parts.append("  </playlist>")

        xml_parts.append(f'  <tractor id="{tr_id}" in="0" out="{last_frame}">')
        if is_audio:
            xml_parts.append('    <property name="kdenlive:audio_track">1</property>')
        xml_parts.append(f'    <property name="kdenlive:track_name">{escape(track_name)}</property>')
        hide_attr = ' hide="video"' if is_audio else ' hide="audio"'
        xml_parts.append(f'    <track{hide_attr} producer="{pl_a}"/>')
        xml_parts.append(f'    <track{hide_attr} producer="{pl_b}"/>')
        if is_audio and track_volume is not None:
            xml_parts.extend(
                [
                    f'    <filter id="filter_vol_{track_key}">',
                    '      <property name="mlt_service">volume</property>',
                    f'      <property name="level">{linear_to_db(track_volume):.2f}</property>',
                    '    </filter>',
                ]
            )
        xml_parts.append("  </tractor>")
        track_tractors.append((tr_id, is_audio, hide_video))

    # Audio Tracks: A4 (SFX 2), A3 (SFX), A2 (BGM), A1 (Game Audio)
    for lane_idx in range(len(sfx_lanes) - 1, -1, -1):
        lane = sfx_lanes[lane_idx]
        if not lane and lane_idx > 0:
            continue
        entries: list[str] = []
        cursor = 0
        for start_f, dur_f, prod_id, vol in lane:
            if start_f > cursor:
                entries.append(f'    <blank length="{start_f - cursor}"/>')
            entries.extend(
                [
                    f'    <entry producer="{prod_id}" in="0" out="{dur_f - 1}">',
                    f'      <filter id="filter_sfx_{lane_idx}_{start_f}">',
                    '        <property name="mlt_service">volume</property>',
                    f'        <property name="level">{linear_to_db(vol):.2f}</property>',
                    '      </filter>',
                    '    </entry>',
                ]
            )
            cursor = start_f + dur_f
        t_key = f"a_sfx_{lane_idx + 1}"
        t_name = "SFX" if lane_idx == 0 else f"SFX {lane_idx + 1}"
        add_track(t_key, t_name, entries, is_audio=True)

    bgm_vol = float(bgm_track.get("volume", 0.34))
    add_track(
        "a_bgm",
        "BGM - Solar Drip",
        [f'    <entry producer="prod_bgm" in="0" out="{last_frame}"/>'],
        is_audio=True,
        track_volume=bgm_vol,
    )

    game_entries: list[str] = []
    for idx_seg, seg in enumerate(segments):
        prod_id, clip_in, clip_out = seg_producers_a1[seg["id"]]
        if idx_seg == 0:
            fade_in_samples = int((game_track.get("clips") or [{}])[0].get("fadeIn", 0) or 0)
            fade_in_frames = int(round(fade_in_samples / SAMPLE_RATE * fps)) if fade_in_samples > 0 else 0
            if fade_in_frames > 0:
                game_entries.extend(
                    [
                        f'    <entry producer="{prod_id}" in="{clip_in}" out="{clip_out}">',
                        f'      <filter id="filter_game_fadein" in="{clip_in}" out="{clip_out}">',
                        '        <property name="mlt_service">volume</property>',
                        f'        <property name="level">{clip_in}=-60;{clip_in + fade_in_frames}=0</property>',
                        '      </filter>',
                        '    </entry>',
                    ]
                )
            else:
                game_entries.append(f'    <entry producer="{prod_id}" in="{clip_in}" out="{clip_out}"/>')
        else:
            game_entries.append(f'    <entry producer="{prod_id}" in="{clip_in}" out="{clip_out}"/>')
    game_vol = float(game_track.get("volume", 0.85))
    add_track("a_game", "Game Audio", game_entries, is_audio=True, track_volume=game_vol)

    # Video Track V1 (Blurred fullscreen background for Mode 1)
    v1_bg_entries: list[str] = []
    for seg in segments:
        sid = seg["id"]
        if seg.get("mode") == "mode1":
            prod_id, clip_in, clip_out = seg_producers_bg[sid]
            v1_bg_entries.extend(
                [
                    f'    <entry producer="{prod_id}" in="{clip_in}" out="{clip_out}">',
                    f'      <filter id="filter_bg_blur_{sid}">',
                    '        <property name="mlt_service">avfilter.gblur</property>',
                    '        <property name="kdenlive_id">avfilter.gblur</property>',
                    '        <property name="av.sigma">24</property>',
                    '        <property name="av.steps">2</property>',
                    '      </filter>',
                    f'      <filter id="filter_bg_dim_{sid}">',
                    '        <property name="mlt_service">brightness</property>',
                    '        <property name="kdenlive_id">brightness</property>',
                    '        <property name="level">0.48</property>',
                    '      </filter>',
                    '    </entry>',
                ]
            )
        else:
            v1_bg_entries.append(f'    <blank length="{int(seg["frameCount"])}"/>')
    add_track("v1_bg_blur", "Fondo Difuminado (Modo 1)", v1_bg_entries, is_audio=False)

    # Video Track V2 (Gameplay with slow-mo & Mode 1 dock)
    v2_entries: list[str] = []
    for seg in segments:
        sid = seg["id"]
        prod_id, clip_in, clip_out = seg_producers_v2[sid]
        rect_expr = build_dock_rect_expr(seg, clip_in)
        if rect_expr:
            v2_entries.extend(
                [
                    f'    <entry producer="{prod_id}" in="{clip_in}" out="{clip_out}">',
                    f'      <filter id="filter_dock_{sid}" in="{clip_in}" out="{clip_out}">',
                    '        <property name="rotate_center">1</property>',
                    '        <property name="mlt_service">qtblend</property>',
                    '        <property name="kdenlive_id">qtblend</property>',
                    f'        <property name="rect">{rect_expr}</property>',
                    '        <property name="compositing">0</property>',
                    '        <property name="distort">0</property>',
                    '        <property name="rotation">0=0</property>',
                    '      </filter>',
                    '    </entry>',
                ]
            )
        else:
            v2_entries.append(f'    <entry producer="{prod_id}" in="{clip_in}" out="{clip_out}"/>')
    add_track("v2_gameplay", "Gameplay", v2_entries, is_audio=False)

    # Video Track V3 (Tarjetas Solar Drip Editables with smooth 6-frame fade in/out)
    v3_entries: list[str] = []
    cursor = 0
    for card in cards:
        cid = card["id"]
        start_f = int(card["startFrame"])
        end_f = int(card["endFrame"])
        dur_f = max(1, end_f - start_f)
        if start_f > cursor:
            v3_entries.append(f'    <blank length="{start_f - cursor}"/>')
        fade_rect = build_card_fade_rect(dur_f, fade_frames=6)
        if fade_rect:
            v3_entries.extend(
                [
                    f'    <entry producer="prod_title_{cid}" in="0" out="{dur_f - 1}">',
                    f'      <filter id="filter_fade_{cid}" in="0" out="{dur_f - 1}">',
                    '        <property name="rotate_center">1</property>',
                    '        <property name="mlt_service">qtblend</property>',
                    '        <property name="kdenlive_id">qtblend</property>',
                    f'        <property name="rect">{fade_rect}</property>',
                    '        <property name="compositing">0</property>',
                    '        <property name="distort">0</property>',
                    '        <property name="rotation">0=0</property>',
                    '      </filter>',
                    '    </entry>',
                ]
            )
        else:
            v3_entries.append(f'    <entry producer="prod_title_{cid}" in="0" out="{dur_f - 1}"/>')
        cursor = start_f + dur_f
    add_track("v3_cards_editable", "Tarjetas Solar Drip (Editables)", v3_entries, is_audio=False)

    # Video Track V4 (Tarjetas Horneadas Backup PNG, hidden by default)
    v4_entries: list[str] = []
    cursor = 0
    for card in cards:
        cid = card["id"]
        start_f = int(card["startFrame"])
        end_f = int(card["endFrame"])
        dur_f = max(1, end_f - start_f)
        if start_f > cursor:
            v4_entries.append(f'    <blank length="{start_f - cursor}"/>')
        v4_entries.append(f'    <entry producer="prod_baked_{cid}" in="0" out="{dur_f - 1}"/>')
        cursor = start_f + dur_f
    add_track(
        "v4_cards_backup",
        "Tarjetas Horneadas (Backup PNG)",
        v4_entries,
        is_audio=False,
        hide_video=True,
    )

    # Master tractor
    xml_parts.append(f'  <tractor id="tractor_main" in="0" out="{last_frame}">')
    xml_parts.append('    <track producer="black_track"/>')
    for tr_id, _is_audio, hide_video in track_tractors:
        hide_attr = ' hide="video"' if hide_video else ""
        xml_parts.append(f'    <track{hide_attr} producer="{tr_id}"/>')

    for idx, (_tr_id, is_audio, _hide_video) in enumerate(track_tractors, start=1):
        if is_audio:
            xml_parts.extend(
                [
                    f'    <transition id="trans_mix_{idx}">',
                    '      <property name="a_track">0</property>',
                    f'      <property name="b_track">{idx}</property>',
                    '      <property name="mlt_service">mix</property>',
                    '      <property name="kdenlive_id">mix</property>',
                    '      <property name="internal_added">237</property>',
                    '      <property name="always_active">1</property>',
                    '      <property name="accepts_blanks">1</property>',
                    '      <property name="sum">1</property>',
                    '    </transition>',
                ]
            )
        else:
            xml_parts.extend(
                [
                    f'    <transition id="trans_blend_{idx}">',
                    '      <property name="a_track">0</property>',
                    f'      <property name="b_track">{idx}</property>',
                    '      <property name="compositing">0</property>',
                    '      <property name="distort">0</property>',
                    '      <property name="rotate_center">0</property>',
                    '      <property name="mlt_service">qtblend</property>',
                    '      <property name="kdenlive_id">qtblend</property>',
                    '      <property name="internal_added">237</property>',
                    '      <property name="always_active">1</property>',
                    '    </transition>',
                ]
            )

    xml_parts.append("  </tractor>")
    xml_parts.append("</mlt>")

    kdenlive_path.write_text("\n".join(xml_parts) + "\n", encoding="utf-8")

    # 5. Built-in verification
    ET.parse(kdenlive_path)
    for card in cards:
        ET.parse(titles_dir / f"{card['id']}.kdenlivetitle")

    missing = [p for p in referenced_files if not p.exists()]
    if missing:
        raise FileNotFoundError(f"Missing referenced files: {missing}")

    root = ET.parse(kdenlive_path).getroot()
    for pl in root.findall("playlist"):
        for blank in pl.findall("blank"):
            length = int(blank.attrib["length"])
            if length < 0:
                raise ValueError(f"Negative blank ({length}) in playlist {pl.attrib.get('id')}")

    print(f"OK: {kdenlive_path}")
    print(f"OK: {len(cards)} tarjetas .kdenlivetitle en {titles_dir}")
    print(f"OK: Duracion total = {total_frames} frames ({total_frames / fps:.2f}s @ {fps} fps)")
    print(f"OK: {len(referenced_files)} archivos multimedia verificados en disco")
    print(f"OK: {len(track_tractors)} pistas creadas ({len([t for t in track_tractors if not t[1]])} video, {len([t for t in track_tractors if t[1]])} audio)")


def build_composed(root, cfg, render):
    """Keep authored cuts on the composed picture and preserve the verified audio master."""
    from studio_model import atomic_write, compile_timeline, contained

    frames=render["frames"]
    out=str(frames-1)
    document=ET.Element("mlt",{"LC_NUMERIC":"C","producer":"main_bin","root":root.as_posix(),"version":"7.28.0"})
    ET.SubElement(document,"profile",dict(description="HD 1080p 30 fps",width="1920",height="1080",
        frame_rate_num="30",frame_rate_den="1",progressive="1",sample_aspect_num="1",sample_aspect_den="1",
        display_aspect_num="16",display_aspect_den="9",colorspace="709"))

    def properties(node, values):
        for name,value in values.items():
            ET.SubElement(node,"property",name=name).text=str(value)

    def producer(id_, values):
        element=ET.SubElement(document,"producer",id=id_,out=out)
        properties(element,{"length":frames,"eof":"pause",**values})

    producer("black_track",{"resource":"black","mlt_service":"color","mlt_image_format":"rgba","set.test_audio":1})
    for role, name, kid in (("mix","Mezcla PCM",2),("picture","Imagen compuesta",3)):
        file=contained(root,render[role])
        if not file.is_file():
            raise FileNotFoundError(file)
        media={"resource":file.as_posix(),"mlt_service":"avformat","kdenlive:id":kid,"kdenlive:clipname":name}
        producer(role+"_bin",media)
        producer(role,{**media,"set.test_image":int(role=="mix"),"set.test_audio":int(role=="picture")})

    bin_=ET.SubElement(document,"playlist",id="main_bin")
    properties(bin_,{"kdenlive:docproperties.decimalPoint":".","kdenlive:docproperties.kdenliveversion":"22.12.0",
        "kdenlive:docproperties.profile":"atsc_1080p_30","kdenlive:docproperties.version":"1.04","xml_retain":1})
    for role in ("mix","picture"):
        ET.SubElement(bin_,"entry",{"producer":role+"_bin","in":"0","out":out})

    cuts=sorted({0,frames,*(span["start"] for span in compile_timeline(cfg)["video"])})
    for role, name, boundaries in (("mix","Mezcla PCM",(0,frames)),("picture","Imagen compuesta",cuts)):
        audio=role=="mix"
        first=ET.SubElement(document,"playlist",id=role+"_a")
        for a,b in zip(boundaries,boundaries[1:]):
            ET.SubElement(first,"entry",{"producer":role,"in":str(a),"out":str(b-1)})
        second=ET.SubElement(document,"playlist",id=role+"_b")
        track=ET.SubElement(document,"tractor",id=role+"_track",out=out)
        properties(track,{"kdenlive:track_name":name})
        if audio:
            for entry in (first,second,track):
                properties(entry,{"kdenlive:audio_track":1})
        for lane in (role+"_a",role+"_b"):
            ET.SubElement(track,"track",producer=lane,hide="video" if audio else "audio")

    master=ET.SubElement(document,"tractor",id="tractor_main",out=out)
    for track in ("black_track","mix_track","picture_track"):
        ET.SubElement(master,"track",producer=track)
    for index,service,props in ((1,"mix",{"sum":1,"accepts_blanks":1}),(2,"qtblend",{"compositing":0})):
        transition=ET.SubElement(master,"transition")
        properties(transition,{"a_track":0,"b_track":index,"mlt_service":service,"kdenlive_id":service,
                               "internal_added":237,"always_active":1,**props})
    folder=contained(root,"output/kdenlive")
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/f"{cfg['meta']['slug']}-{render['revision'][:12]}.kdenlive"
    ET.indent(document)
    atomic_write(path,ET.tostring(document,encoding="utf-8",xml_declaration=True))
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Genera proyecto Kdenlive (.kdenlive + .kdenlivetitle) para estilo-yt-edit.")
    parser.add_argument(
        "--project",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Path to projects/<slug>/ (defaults to parent of src/).",
    )
    parser.add_argument("--composicion",action="store_true",help="Exportar la imagen compuesta con cortes y la mezcla PCM")
    args = parser.parse_args()
    root=args.project.resolve()
    raw=json.loads((root / "src/edit_config.json").read_bytes())
    if raw.get("schemaVersion",2)<4 and not args.composicion:
        build_project(root)
    else:
        from render_preview import ensure_revision
        from studio_model import configuration, project_path

        root=project_path(root)
        cfg,media,_=configuration(root)
        print(build_composed(root,cfg,ensure_revision(root,cfg,media,print)))


def build_kdenlive_project(project_root: Path, cfg: dict, media: dict = None) -> Path:
    """Generate a valid multi-source Kdenlive (.kdenlive) MLT XML project for CutPilot v4/v5."""
    from xml.sax.saxutils import escape
    from studio_model import compile_timeline, media_path

    project_root = Path(project_root).resolve()
    slug = str((cfg.get("meta") or {}).get("slug") or project_root.name)
    out_dir = project_root / "output/kdenlive"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{slug}.kdenlive"

    tl = compile_timeline(cfg)
    segments = [s for s in cfg.get("segments", []) if not s.get("disabled")]
    unique_sources = []
    for s in segments:
        if s["source"] not in unique_sources:
            unique_sources.append(s["source"])

    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<mlt LC_NUMERIC="C" producer="main_bin" version="7.22.0" root="' + escape(project_root.as_posix()) + '">',
        '  <profile description="HD 1080p 30 fps" width="1920" height="1080" progressive="1" sample_aspect_num="1" sample_aspect_den="1" display_aspect_num="16" display_aspect_den="9" frame_rate_num="30" frame_rate_den="1" colorspace="709"/>',
    ]
    source_prod_ids = {}
    for idx, src in enumerate(unique_sources):
        pid = f"prod_video_{idx}"
        source_prod_ids[src] = pid
        src_path = media_path(project_root, src).as_posix()
        lines.append(f'  <producer id="{pid}" in="0" out="{max(0, tl["frames"] - 1)}">')
        lines.append(f'    <property name="resource">{escape(src_path)}</property>')
        lines.append('    <property name="mlt_service">avformat-novalidate</property>')
        lines.append('  </producer>')

    audio_prods = {}
    for tk in ("bgm", "sfx"):
        for c in cfg.get("audio", {}).get("tracks", {}).get(tk, {}).get("clips", []):
            f = c.get("file")
            if f and f not in audio_prods:
                pid = f"prod_audio_{len(audio_prods)}"
                audio_prods[f] = pid
                apath = media_path(project_root, f).as_posix()
                lines.append(f'  <producer id="{pid}">')
                lines.append(f'    <property name="resource">{escape(apath)}</property>')
                lines.append('    <property name="mlt_service">avformat-novalidate</property>')
                lines.append('  </producer>')

    lines.append('  <playlist id="playlist_video">')
    for s in segments:
        pid = source_prod_ids[s["source"]]
        in_f = int(s["srcStartTick"]) // 200000
        out_f = max(in_f, in_f + int(s["frameCount"]) - 1)
        lines.append(f'    <entry producer="{pid}" in="{in_f}" out="{out_f}"/>')
    lines.append('  </playlist>')

    lines.append('  <playlist id="playlist_audio">')
    for tk in ("bgm", "sfx"):
        for c in cfg.get("audio", {}).get("tracks", {}).get(tk, {}).get("clips", []):
            pid = audio_prods.get(c.get("file"))
            if not pid:
                continue
            dur_f = max(1, (int(c["endSample"]) - int(c["startSample"])) // 1600)
            lines.append(f'    <entry producer="{pid}" in="0" out="{dur_f - 1}"/>')
    lines.append('  </playlist>')

    lines.extend([
        '  <tractor id="tractor0" in="0" out="' + str(max(0, tl["frames"] - 1)) + '">',
        '    <track producer="playlist_video"/>',
        '    <track producer="playlist_audio"/>',
        '  </tractor>',
        '</mlt>',
        '',
    ])
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


if __name__ == "__main__":
    main()
