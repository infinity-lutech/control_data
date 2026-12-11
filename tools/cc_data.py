#!/usr/bin/env python3
"""Control Center sets: export from Figma / update exported sets, and keep the 3 data files in sync.

Sets live in <out>/<subject>/<subject>_<stt>/ (banner.webp + data.zip). Only Figma sets below the text
"Link Animation" on page "Control Center" are used.

export (stt N, new sets only; stops if a folder already exists):
  infomationN -> "subject" text -> folder name
  banner_N    -> banner.webp @2x            bg_N  -> data/bg.webp @1x
  ic_on/ic_off (nearest) -> data/bg_ic_on/off.webp @2x
  "bg" 432x195 next to ic_1 (nearest) -> data/bg_focus.webp @2x
  items_N     -> remaining data/*.webp (see ITEMS)
  items_N > ic_focus_off > Text > TEXT fill -> labelColor of the "focus" tile
  Every PNG render is saved as lossless WebP; data/control_center_config.json is built from CONFIG.
  The 10 .pag in <anim>/<stt>/ (see PAGS) are copied flat into data/, then data/ is zipped to data.zip.

update (sets already on disk):
  items_N > ic_focus_off > Text > TEXT fill -> labelColor of id "focus" in data.zip/control_center_config.json
  infomationN "keyword": "a,b,c"            -> keyword ["a", "b", "c"]

Data files: every finished set is merged into <out>/data.json (relative paths, source of truth), then
data_cdn.json and data_github.json are rebuilt from it with absolute URLs (see URL_BASES).
A category keeps the icon it already has; a new category gets category_common/ic_cate_<id>.webp if that file
exists, else "icon": "" (reported at the end).

token: checks that FIGMA_TOKEN can read the Figma file (scope file_content:read), prints the source + Figma's error.

icon (new category): Figma component set "category control center" (ICON_SET_ID), variant "Property 1=<Name>"
  -> category_common/ic_cate_<id>.webp @3x (60x60), lossless WebP. --list shows every variant + which file exists.

anim: checks "Animation Control Center/" after it was re-downloaded: one <stt>/ folder per set (not nested one level
  deeper by the Drive zip), and the 10 .pag of PAGS in each checked stt (all, or --only).

Usage:
  python cc_data.py token
  python cc_data.py anim [--only 300-310] [--anim DIR]
  python cc_data.py icon --list
  python cc_data.py icon <id> [--variant NAME] [--force]
  python cc_data.py export --only 2 [--out DIR] [--anim DIR] [--workers N] [--dry-run]
  python cc_data.py update [--only 1,5-10] [--out DIR] [--dry-run]
Token: FIGMA_TOKEN in .env (gitignored). The FIGMA_TOKEN environment variable is only a fallback when .env has none.
"""
import argparse
import copy
import io
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"


def load_token():
    """-> (token, source). .env wins so a stale FIGMA_TOKEN environment variable can't shadow a new token."""
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "FIGMA_TOKEN" and v.strip():
                return v.strip().strip('"'), ".env"
    if os.environ.get("FIGMA_TOKEN"):
        return os.environ["FIGMA_TOKEN"], "biến môi trường FIGMA_TOKEN"
    return "", None


FILE_KEY = "2OD8WoqtHsqDLi3QqnIcmC"
PAGE_ID = "49:582"
ANCHOR_TEXT = "Link Animation"
MAX_PAIR_DISTANCE = 3000  # px on canvas; rows are ~2600px apart
TEXT_COLOR = "#CCFFFFFF"
PRICE = 100  # data.json item price
CONFIG_NAME = "control_center_config.json"
DATA_JSON = "data.json"
CATEGORY_ICON_DIR = "category_common"  # sibling of <out>, shared by every category
ICON_SET_ID = "139:1861"  # component set "category control center" (page UI), variants 20x20
ICON_SCALE = 3  # -> 60x60 like the existing category_common icons
ICON_VARIANT_PREFIX = "Property 1="
# derived data file -> URL prefix of its icon/previewUrl/resourceUrl (same layout as data.json, different host)
URL_BASES = {
    "data_cdn.json": "https://cdn-storage.lutech.vn/app/orbit_control_center/",
    "data_github.json": "https://raw.githubusercontent.com/infinity-lutech/control_data/main/",
}
# Per-set misnamed layers: stt -> {layer name in Figma: name it stands for} (uses its last copy)
LAYER_AS = {
    169: {"ic_bluetooth_on": "ic_bluetooth_off"},  # 2x ic_bluetooth_on, on/off icons identical
    **{stt: {"music": "brightness_bg"} for stt in range(203, 207)},
}

# items_N child name -> (how, scale, output name)
#   self:  export the child itself      inner: its single child frame      moon: its "ic_moon" descendant
ITEMS = {
    **{n: ("self", 2, n) for n in (
        "bg_top_left", "bg_top_right", "brightness_bg", "brightness_track", "volume_bg", "volume_track")},
    **{n: ("self", 1, n) for n in (
        "ic_sound_on", "ic_sound_off", "ic_prev", "ic_play", "ic_next", "ic_bright_ness")},
    **{n: ("inner", 1, n) for n in (
        "ic_flash_on", "ic_flash_off", "ic_clock", "ic_calculator", "ic_camera", "ic_recording",
        "ic_record_on", "ic_record_off", "ic_battery", "ic_screenshot", "ic_setting",
        "ic_rotate_on", "ic_rotate_off", "ic_ring_on", "ic_ring_off",
        "ic_wifi_on", "ic_wifi_off", "ic_bluetooth_on", "ic_bluetooth_off",
        "ic_mobile_network_on", "ic_mobile_network_off")},
    "ic_air_plan_on": ("inner", 1, "ic_air_plane_on"),
    "ic_air_plan_off": ("inner", 1, "ic_air_plane_off"),
    "ic_focus_on": ("moon", 1, "ic_focus_on"),
    "ic_focus_off": ("moon", 1, "ic_focus_off"),
}

# <anim>/<stt>/<icon>/<icon>_off|on.pag -> data/<icon>_off|on.pag
PAGS = [f"{i}/{i}_{s}.pag" for i in ("ic_flash", "ic_focus", "ic_record", "ic_ring", "ic_rotate") for s in ("off", "on")]


def _item(id_, off, on=None, row=None, col=None, enable=False):
    d = {"type": "item", "id": id_, "iconStateOffUrl": off}
    if on:
        d["iconStateOnUrl"] = on
    d["backgroundStateOffUrl"] = "bg_ic_off.webp"
    if on:
        d["backgroundStateOnUrl"] = "bg_ic_on.webp"
    if enable:
        d["enable"] = True
    if row is not None:
        d["row"], d["col"] = row, col
    return d


def _group_item(id_, off, on, enable=False):
    d = _item(id_, off, on, enable=enable)
    del d["type"]
    return d


CONFIG = {
    "version": 1,
    "styleName": "",
    "glassTheme": False,
    "backgroundUrl": "bg.webp",
    "backgroundBlur": 0.0,
    "itemsStyle": [
        {"type": "group", "id": "network_group", "backgroundUrl": "bg_top_left.webp", "row": 0, "col": 0, "items": [
            _group_item("cellular", "ic_mobile_network_off.webp", "ic_mobile_network_on.webp"),
            _group_item("airplane", "ic_air_plane_off.webp", "ic_air_plane_on.webp", enable=True),
            _group_item("wifi", "ic_wifi_off.webp", "ic_wifi_on.webp", enable=True),
            _group_item("bluetooth", "ic_bluetooth_off.webp", "ic_bluetooth_on.webp"),
        ]},
        {"type": "media", "id": "media", "backgroundUrl": "bg_top_right.webp",
         "title": "Unknown", "artis": "Unknown", "titleColor": TEXT_COLOR, "artisColor": TEXT_COLOR,
         "icPrev": "ic_prev.webp", "icPlay": "ic_play.webp", "icNext": "ic_next.webp", "row": 0, "col": 2},
        _item("rotate", "ic_rotate_off.webp", "ic_rotate_on.webp", 2, 0, enable=True),
        _item("ringtone", "ic_ring_off.webp", "ic_ring_on.webp", 2, 1, enable=True),
        {"type": "slider", "id": "brightness", "iconUrl": "ic_bright_ness.webp", "iconColor": "#FFFFFF",
         "backgroundUrl": "brightness_bg.webp", "foregroundUrl": "brightness_track.webp", "row": 2, "col": 2},
        {"type": "slider", "id": "volume", "iconUrl": "ic_sound_on.webp", "iconMuteUrl": "ic_sound_off.webp",
         "iconColor": "#FFFFFF", "backgroundUrl": "volume_bg.webp", "foregroundUrl": "volume_track.webp",
         "row": 2, "col": 3},
        {"type": "tile", "id": "focus", "enable": True, "label": "Do Not Disturb", "labelColor": "#FFFFFF",
         "iconStateOffUrl": "ic_focus_off.webp", "iconStateOnUrl": "ic_focus_on.webp",
         "iconBackgroundOffUrl": "bg_ic_off.webp", "iconBackgroundOnUrl": "bg_ic_on.webp",
         "backgroundStateOffUrl": "bg_focus.webp", "row": 3, "col": 0},
        _item("flashlight", "ic_flash_off.webp", "ic_flash_on.webp", 4, 0, enable=True),
        _item("clock", "ic_clock.webp", row=4, col=1),
        _item("calculator", "ic_calculator.webp", row=4, col=2),
        _item("camera", "ic_camera.webp", row=4, col=3),
        _item("recorder", "ic_recording.webp", row=5, col=0),
        _item("screen_recorder", "ic_record_off.webp", "ic_record_on.webp", 5, 1, enable=True),
        _item("battery", "ic_battery.webp", row=5, col=2),
        _item("screenshot", "ic_screenshot.webp", row=5, col=3),
        _item("setting", "ic_setting.webp", row=6, col=0),
    ],
}


class FatalError(Exception):
    pass


# ---------- Figma ----------

def http_get(url, headers=None, retries=6):
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=180) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                raise FatalError(f"HTTP {e.code} (token/quyền truy cập file?)")
            if e.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                raise
            wait = int(e.headers.get("Retry-After") or 0) or 2 ** (attempt + 1)
        except OSError:
            if attempt == retries - 1:
                raise
            wait = 2 ** (attempt + 1)
        print(f"  retry sau {wait}s", flush=True)
        time.sleep(wait)


class Figma:
    def __init__(self, token):
        self.headers = {"X-Figma-Token": token}

    def get(self, path):
        return json.loads(http_get(f"https://api.figma.com/v1/{path}", self.headers))

    def nodes(self, ids, depth):
        out = {}
        for i in range(0, len(ids), 50):
            out.update(self.get(f"files/{FILE_KEY}/nodes?ids={','.join(ids[i:i + 50])}&depth={depth}")["nodes"])
        return {k: v["document"] for k, v in out.items() if v}

    def render(self, ids, scale, batch):
        urls = {}
        for i in range(0, len(ids), batch):
            res = self.get(f"images/{FILE_KEY}?ids={','.join(ids[i:i + batch])}&format=png&scale={scale}")
            if res.get("err"):
                raise RuntimeError(res["err"])
            urls.update(res["images"])
        return urls


def box(n):
    b = n["absoluteBoundingBox"]
    return b["x"], b["y"], b["width"], b["height"]


def dist(a, b):
    return math.hypot(box(a)[0] - box(b)[0], box(a)[1] - box(b)[1])


def parse_only(spec):
    wanted = set()
    for part in spec.split(","):
        a, _, b = part.strip().partition("-")
        wanted.update(range(int(a), int(b or a) + 1))
    return wanted


def discover_sets(page, wanted):
    """Return ({stt: parts}, errors). parts: info/items/bg/banner/ic_on/ic_off/focus nodes."""
    kids = page["children"]
    anchor = next((n for n in kids if n["type"] == "TEXT" and n.get("characters", "").strip() == ANCHOR_TEXT), None)
    if anchor is None:
        raise FatalError(f'Không thấy text "{ANCHOR_TEXT}"')
    below = [n for n in kids if n.get("absoluteBoundingBox") and box(n)[1] > box(anchor)[1]]

    numbered, loose = {}, {"ic_on": [], "ic_off": [], "focus": []}
    for n in below:
        m = re.fullmatch(r"(items|bg|banner|infomation)_?(\d+)", n["name"].strip())
        if m:
            numbered.setdefault((m[1], int(m[2])), []).append(n)
        elif n["name"] in ("ic_on", "ic_off"):
            loose[n["name"]].append(n)
        elif n["name"] == "bg" and round(box(n)[2]) == 432 and round(box(n)[3]) == 195:
            loose["focus"].append(n)

    sets, errors = {}, {}
    for (kind, stt), cands in sorted(numbered.items(), key=lambda kv: kv[0][1]):
        if kind != "items" or (wanted and stt not in wanted):
            continue
        if len(cands) > 1:
            errors[stt] = f"{len(cands)} frame items_{stt}"
            continue
        items = cands[0]
        parts, missing = {"items": items}, []
        for k in ("bg", "banner", "infomation"):
            c = numbered.get((k, stt), [])
            if len(c) != 1:
                missing.append(f"{k}_{stt} x{len(c)}")
            else:
                parts["info" if k == "infomation" else k] = c[0]
        ref = parts.get("banner", items)
        for k, cands_k in loose.items():
            best = min(cands_k, key=lambda n: dist(n, ref), default=None)
            if best is None or dist(best, ref) > MAX_PAIR_DISTANCE:
                missing.append(f"{k} gần nhất cách {dist(best, ref):.0f}px" if best else f"{k} không có")
            else:
                parts[k] = best
        if missing:
            errors[stt] = "; ".join(missing)
        else:
            sets[stt] = parts
    return sets, errors


def read_figma_sets(figma, wanted):
    """-> (sets, details, errors): sets found below the anchor + their info/items nodes at depth 4."""
    print("Đọc page...", flush=True)
    page = figma.nodes([PAGE_ID], depth=1)[PAGE_ID]
    sets, errors = discover_sets(page, wanted)
    details = figma.nodes([p[k]["id"] for p in sets.values() for k in ("info", "items")], depth=4)
    return sets, details, errors


def text_of(node):
    return (node.get("characters") or "") + "\n".join(text_of(c) for c in node.get("children", []))


def find(node, name):
    for c in node.get("children", []):
        if c["name"] == name:
            return c
        hit = find(c, name)
        if hit:
            return hit
    return None


def hex_color(fill):
    c = fill["color"]
    a = c.get("a", 1) * fill.get("opacity", 1)
    rgb = "".join(f"{round(c[k] * 255):02X}" for k in "rgb")
    return f"#{rgb}" if round(a * 255) == 255 else f"#{round(a * 255):02X}{rgb}"


def focus_label_color(items):
    """items_N > ic_focus_off > Text > TEXT fill -> labelColor of the "focus" tile."""
    off = next((c for c in items.get("children", []) if c["name"] == "ic_focus_off"), None)
    text = find(off, "Text") if off else None
    node = text if text and text["type"] == "TEXT" else next(
        (c for c in (text or {}).get("children", []) if c["type"] == "TEXT"), None)
    fill = next((f for f in (node or {}).get("fills", []) if f["type"] == "SOLID" and f.get("visible", True)), None)
    if fill is None:
        raise ValueError("không thấy fill SOLID của ic_focus_off > Text")
    return hex_color(fill)


def read_info(info):
    """-> (subject, keywords) from the infomation text."""
    text = text_of(info)
    s = re.search(r'"subject"\s*:\s*["“]([^"”]+)["”]', text)  # Figma text sometimes has curly quotes
    k = re.search(r'"keyword"\s*:\s*["“]([^"”]*)["”]', text)
    if not s or not k:
        raise ValueError("không đọc được subject/keyword")
    keywords = [w.strip() for w in k[1].split(",") if w.strip()]
    if not keywords:
        raise ValueError("keyword rỗng")
    return s[1].split(",")[0].strip(), keywords  # "Love, Heart" -> "Love"


# ---------- data files ----------

def icon_file_name(cate_id):
    return f"ic_cate_{cate_id.replace('-', '_')}.webp"


def category_icon(out, cate_id):
    """-> category_common/ic_cate_<id>.webp relative to the repo root, or "" if the file is missing."""
    icon = out.parent / CATEGORY_ICON_DIR / icon_file_name(cate_id)
    return f"{CATEGORY_ICON_DIR}/{icon.name}" if icon.is_file() else ""


def merge_data(out, plan):
    """Merge plan {stt: {folder, subject, keywords}} into <out>/data.json content -> list of categories."""
    path = out / DATA_JSON
    old = path.read_text(encoding="utf-8").strip() if path.exists() else ""
    cats = {c["id"]: c for c in json.loads(old or "[]")}
    for p in plan.values():
        cate_dir, name = p["folder"].parent, p["folder"].name
        rel = f"{out.name}/{cate_dir.name}"
        cat = cats.setdefault(cate_dir.name, {"id": cate_dir.name, "name": "", "icon": "", "items": []})
        cat["name"] = p["subject"]
        if not cat["icon"]:  # never overwrite an icon already set (moved/renamed by hand)
            cat["icon"] = category_icon(out, cate_dir.name)
        cat["items"] = [i for i in cat["items"] if i["id"] != name] + [{
            "id": name,
            "price": PRICE,
            "previewUrl": f"{rel}/{name}/banner.webp",
            "resourceUrl": f"{rel}/{name}/data.zip",
            "keyword": p["keywords"],
        }]
    for cat in cats.values():
        cat["items"].sort(key=lambda i: int(i["id"].rsplit("_", 1)[1]))
    return sorted(cats.values(), key=lambda c: c["name"].casefold())


def with_base(data, base):
    url = lambda p: base + p if p else ""  # empty icon stays ""
    return [{**c, "icon": url(c["icon"]),
             "items": [{**i, "previewUrl": url(i["previewUrl"]), "resourceUrl": url(i["resourceUrl"])}
                       for i in c["items"]]}
            for c in data]


def write_data_files(out, plan):
    """Merge plan into data.json and rebuild every URL_BASES file from it, so the 3 files never drift."""
    data = merge_data(out, plan)
    for name, content in {DATA_JSON: data, **{n: with_base(data, b) for n, b in URL_BASES.items()}}.items():
        (out / name).write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return data


def warn_missing_icons(data):
    missing = [c["id"] for c in data if not c["icon"]]
    if missing:
        print(f"Category chưa có icon (thêm {CATEGORY_ICON_DIR}/ic_cate_<id>.webp rồi chạy lại update "
              f"--only <1 stt của category đó>): {', '.join(missing)}")


def report(folders, errors, done, pending):
    print("\nstt | folder | kết quả")
    for stt in sorted(set(folders) | set(errors)):
        result = "OK" if stt in done else f"lỗi: {errors[stt]}" if stt in errors else pending
        print(f"{stt} | {folders.get(stt, '-')} | {result}")


# ---------- export ----------

def resolve_assets(info, items, layer_as=None):
    """-> (subject, keywords, [(node_id, scale, relative dest)]); raises ValueError on a broken set."""
    subject, keywords = read_info(info)
    by_name = {}
    for c in items.get("children", []):
        by_name.setdefault(c["name"], []).append(c)
    for name, other in (layer_as or {}).items():
        if by_name.get(name) and other not in by_name:
            by_name[other] = [by_name[name].pop()]
    jobs, bad = [], []
    for name, (how, scale, out) in ITEMS.items():
        cands = by_name.get(name, [])
        if len(cands) != 1:
            bad.append(f"{name} x{len(cands)}")
            continue
        node = cands[0]
        if how == "inner":
            inner = [c for c in node.get("children", []) if c.get("visible", True)]
            if len(inner) != 1:
                bad.append(f"{name} có {len(inner)} con")
                continue
            node = inner[0]
        elif how == "moon":
            node = find(node, "ic_moon")
            if node is None:
                bad.append(f"{name} thiếu ic_moon")
                continue
        jobs.append((node["id"], scale, f"data/{out}.webp"))
    if bad:
        raise ValueError("items: " + ", ".join(bad))
    return subject, keywords, jobs


def build_config(style_name, label_color):
    cfg = copy.deepcopy(CONFIG)
    cfg["styleName"] = style_name
    next(i for i in cfg["itemsStyle"] if i["id"] == "focus")["labelColor"] = label_color
    return json.dumps(cfg, indent=4, ensure_ascii=False) + "\n"


def save_webp(url, dest):
    with Image.open(io.BytesIO(http_get(url))) as im:
        im = im.convert("RGBA")
        if im.getextrema()[3][0] == 255:  # fully opaque (bg) -> RGB like the hand-made sample
            im = im.convert("RGB")
        im.save(dest, format="WEBP", lossless=True, method=6, exact=True)


def export_set(figma, folder, jobs, pag_dir, workers, label_color):
    """Render + download one set into .<name>.tmp, then rename to folder. Returns the error, or None if OK."""
    tmp = folder.with_name(f".{folder.name}.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "data").mkdir(parents=True)
    try:
        urls = figma.render([n for n, s, _ in jobs if s == 1], scale=1, batch=100)
        urls.update(figma.render([n for n, s, _ in jobs if s == 2], scale=2, batch=10))
        missing = [rel for nid, _, rel in jobs if not urls.get(nid)]
        if missing:
            raise RuntimeError(f"không render được {missing[0]}")

        def save(job):
            nid, _, rel = job
            try:
                save_webp(urls[nid], tmp / rel)
            except Exception as e:
                raise RuntimeError(f"{rel}: {e}") from e

        with ThreadPoolExecutor(workers) as pool:
            list(pool.map(save, jobs))
        (tmp / "data" / CONFIG_NAME).write_text(build_config(folder.name, label_color), encoding="utf-8")
        for rel in PAGS:
            shutil.copyfile(pag_dir / rel, tmp / "data" / Path(rel).name)
        # Entries at the zip root: the app unzips straight into themes/<id>/ and expects the config there
        shutil.make_archive(str(tmp / "data"), "zip", root_dir=tmp / "data")
        shutil.rmtree(tmp / "data")
        tmp.rename(folder)
    except Exception as e:  # Ctrl+C is not caught: .tmp stays and the next run cleans it
        shutil.rmtree(tmp, ignore_errors=True)
        return str(e)
    return None


def cmd_export(args):
    figma, out, anim = Figma(args.token), Path(args.out), Path(args.anim)
    wanted = parse_only(args.only) if args.only else set()
    sets, details, errors = read_figma_sets(figma, wanted)

    plan = {}  # stt -> (folder, jobs, meta)
    for stt, p in sets.items():
        try:
            items = details[p["items"]["id"]]
            subject, keywords, jobs = resolve_assets(details[p["info"]["id"]], items, LAYER_AS.get(stt))
            color = focus_label_color(items)
        except (ValueError, KeyError) as e:
            errors[stt] = str(e)
            continue
        missing = [rel for rel in PAGS if not (anim / str(stt) / rel).is_file()]
        if missing:
            errors[stt] = f"thiếu {len(missing)} .pag, vd {anim.name}/{stt}/{missing[0]}"
            continue
        jobs += [(p["banner"]["id"], 2, "banner.webp"), (p["bg"]["id"], 1, "data/bg.webp"),
                 (p["ic_on"]["id"], 2, "data/bg_ic_on.webp"), (p["ic_off"]["id"], 2, "data/bg_ic_off.webp"),
                 (p["focus"]["id"], 2, "data/bg_focus.webp")]
        name = f"{subject.lower()}_{stt}"
        folder = out / subject.lower() / name
        plan[stt] = (folder, jobs, {"folder": folder, "subject": subject, "keywords": keywords, "color": color})
        print(f"  stt {stt}: {subject!r} -> {subject.lower()}/{name} | ic_on {p['ic_on']['id']} "
              f"ic_off {p['ic_off']['id']} bg_focus {p['focus']['id']} ({len(jobs)} ảnh) "
              f"| labelColor {color} | {len(keywords)} keyword")

    folders = {stt: f.name for stt, (f, *_) in plan.items()}
    if wanted - set(plan) - set(errors):
        print(f"Không thấy items_N cho stt: {sorted(wanted - set(plan) - set(errors))}")
    if errors:
        report(folders, errors, set(), "chưa chạy")
        sys.exit("Có bộ lỗi, dừng trước khi tải. Xử lý xong rồi chạy lại.")
    existing = [str(f) for f, *_ in plan.values() if f.exists()]
    if existing:
        sys.exit("Folder đã tồn tại, dừng (không tải gì). Bộ đã có thì dùng lệnh update:\n  " + "\n  ".join(existing))
    if args.dry_run:
        report(folders, errors, set(), "dry-run")
        return

    done, data = set(), None
    for stt in sorted(plan):
        folder, jobs, meta = plan[stt]
        err = export_set(figma, folder, jobs, anim / str(stt), args.workers, meta["color"])
        print(f"stt {stt}: {'lỗi' if err else 'OK'}", flush=True)
        if err:
            errors[stt] = err
            report(folders, errors, done, "chưa chạy")
            if data:
                warn_missing_icons(data)
            sys.exit("Dừng. Xử lý xong rồi chạy tiếp: --only " + ",".join(map(str, sorted(set(plan) - done))))
        # Merge right away so the data files keep every finished set even if a later one fails
        data = write_data_files(out, {stt: meta})
        done.add(stt)
    report(folders, errors, done, "chưa chạy")
    if data:
        warn_missing_icons(data)


# ---------- update ----------

def disk_sets(out):
    """-> {stt: folder} for every <out>/<cate>/<cate>_<stt>/data.zip."""
    sets = {}
    for zp in out.glob("*/*/data.zip"):
        folder = zp.parent
        m = re.fullmatch(rf"{re.escape(folder.parent.name)}_(\d+)", folder.name)
        if m:
            sets[int(m[1])] = folder
    return sets


def patched_config(zp, color):
    """-> new config bytes, or None if labelColor is already `color`."""
    with zipfile.ZipFile(zp) as z:
        cfg = json.loads(z.read(CONFIG_NAME))
    focus = [i for i in cfg["itemsStyle"] if i.get("id") == "focus"]
    if len(focus) != 1:
        raise ValueError(f'{len(focus)} item id="focus" trong {CONFIG_NAME}')
    if focus[0].get("labelColor") == color:
        return None
    focus[0]["labelColor"] = color
    return (json.dumps(cfg, indent=4, ensure_ascii=False) + "\n").encode("utf-8")


def rewrite_zip(zp, config_bytes):
    tmp = zp.with_name(".data.zip.tmp")
    with zipfile.ZipFile(zp) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info, config_bytes if info.filename == CONFIG_NAME else src.read(info))
    os.replace(tmp, zp)


def cmd_update(args):
    out = Path(args.out)
    on_disk = disk_sets(out)
    wanted = parse_only(args.only) if args.only else set(on_disk)
    errors = {stt: "không có folder trên disk" for stt in wanted - set(on_disk)}
    wanted &= set(on_disk)
    if not wanted:
        sys.exit("Không có bộ nào để xử lý.")

    sets, details, figma_errors = read_figma_sets(Figma(args.token), wanted)
    errors.update(figma_errors)

    plan = {}  # stt -> {folder, subject, keywords, color, config}
    for stt in sorted(wanted):
        folder = on_disk[stt]
        if stt not in sets:
            errors.setdefault(stt, "không thấy bộ trong Figma")
            continue
        try:
            subject, keywords = read_info(details[sets[stt]["info"]["id"]])
            if subject.lower() != folder.parent.name:
                raise ValueError(f"subject Figma {subject!r} khác folder {folder.parent.name}")
            color = focus_label_color(details[sets[stt]["items"]["id"]])
            config = patched_config(folder / "data.zip", color)
        except (ValueError, KeyError, zipfile.BadZipFile) as e:
            errors[stt] = str(e)
            continue
        plan[stt] = {"folder": folder, "subject": subject, "keywords": keywords, "color": color, "config": config}
        print(f"  stt {stt}: {folder.parent.name}/{folder.name} | labelColor {color}"
              f"{'' if config else ' (giữ nguyên)'} | {len(keywords)} keyword")

    folders = {stt: p["folder"].name for stt, p in plan.items()}
    if errors:
        report(folders, errors, set(), "chưa chạy")
        sys.exit("Có bộ lỗi, dừng trước khi ghi. Xử lý xong rồi chạy lại.")
    if args.dry_run:
        report(folders, errors, set(), "dry-run")
        return

    for p in plan.values():
        if p["config"]:
            rewrite_zip(p["folder"] / "data.zip", p["config"])
    data = write_data_files(out, plan)
    print(f"Đã ghi {DATA_JSON}, {', '.join(URL_BASES)}")
    report(folders, errors, set(plan), "chưa chạy")
    warn_missing_icons(data)


# ---------- token / icon ----------

def cmd_token(args):
    if not args.token:
        sys.exit(f"Chưa có FIGMA_TOKEN trong {ENV_FILE}")
    url = f"https://api.figma.com/v1/files/{FILE_KEY}/nodes?ids={PAGE_ID}&depth=1"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"X-Figma-Token": args.token}), timeout=60):
            pass
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(body).get("err") or json.loads(body).get("message") or body
        except ValueError:
            msg = body
        sys.exit(f"Token KHÔNG dùng được (nguồn: {args.token_source}): HTTP {e.code} {msg}")
    except urllib.error.URLError as e:
        sys.exit(f"Không kết nối được Figma: {e.reason}")
    print(f"Token OK (nguồn: {args.token_source}), đọc được file Figma {FILE_KEY}.")


def cmd_icon(args):
    figma = Figma(args.token)
    variants = {c["name"].removeprefix(ICON_VARIANT_PREFIX).strip(): c["id"]
                for c in figma.nodes([ICON_SET_ID], depth=1)[ICON_SET_ID].get("children", [])}
    icon_dir = ROOT / CATEGORY_ICON_DIR
    if args.list:
        print(f'Variant của "category control center" ({len(variants)}), [có] = đã có {CATEGORY_ICON_DIR}/ic_cate_<tên>.webp:')
        for name in sorted(variants, key=str.casefold):
            has = (icon_dir / icon_file_name(name.lower().replace(" ", "_"))).is_file()
            print(f"  {'[có]' if has else '[  ]'} {name}")
        return
    if not args.id:
        sys.exit("Thiếu <id> category (tên folder trong control/, vd neon). Xem variant: icon --list")
    wanted = args.variant or args.id.replace("_", " ").replace("-", " ")
    name = next((n for n in variants if n.casefold() == wanted.casefold()), None)
    if name is None:
        sys.exit(f'Không thấy variant {wanted!r} trong "category control center". Có: '
                 f"{', '.join(sorted(variants, key=str.casefold))}\n"
                 "Tên khác id (vd Puple cho purple) -> --variant <tên>. Chưa có -> nhờ designer thêm variant.")
    dest = icon_dir / icon_file_name(args.id)
    if dest.exists() and not args.force:
        sys.exit(f"{dest} đã có, không ghi đè. Ghi đè: thêm --force")
    url = figma.render([variants[name]], scale=ICON_SCALE, batch=1).get(variants[name])
    if not url:
        sys.exit(f"Figma không render được variant {name!r}")
    icon_dir.mkdir(exist_ok=True)
    save_webp(url, dest)
    with Image.open(dest) as im:
        print(f"Đã ghi {dest} ({im.width}x{im.height}) từ variant {name!r}")


def cmd_anim(args):
    anim = Path(args.anim)
    if not anim.is_dir():
        sys.exit(f"Không có thư mục {anim}")
    stts = {int(d.name): d for d in anim.iterdir() if d.is_dir() and d.name.isdigit()}
    if not stts:
        nested = [d for d in anim.iterdir() if d.is_dir() and any(x.name.isdigit() for x in d.iterdir() if x.is_dir())]
        hint = f" Đang bị lồng thêm 1 cấp ({nested[0].name}/): chuyển các folder <stt> lên thẳng {anim.name}/." if nested else ""
        sys.exit(f"{anim} không có folder <stt> nào.{hint}")
    print(f"{anim.name}: {len(stts)} stt, từ {min(stts)} đến {max(stts)}")
    gaps = sorted(set(range(min(stts), max(stts) + 1)) - set(stts))
    if gaps:
        print(f"  Thiếu stt: {', '.join(map(str, gaps))}")
    wanted = parse_only(args.only) if args.only else set(stts)
    errors = {stt: "không có folder" for stt in sorted(wanted - set(stts))}
    for stt in sorted(wanted & set(stts)):
        missing = [rel for rel in PAGS if not (stts[stt] / rel).is_file()]
        if missing:
            errors[stt] = f"thiếu {len(missing)}/{len(PAGS)} .pag, vd {missing[0]}"
    if errors:
        print("\nstt | lỗi")
        for stt, err in errors.items():
            print(f"{stt} | {err}")
        sys.exit(f"{len(errors)} stt chưa đủ animation.")
    print(f"OK: {len(wanted)} stt kiểm tra đủ {len(PAGS)} file .pag.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("token", help="kiểm tra FIGMA_TOKEN còn đọc được file Figma không").set_defaults(run=cmd_token)

    ico = sub.add_parser("icon", help="export icon category mới vào category_common/")
    ico.add_argument("id", nargs="?", help="id category = tên folder trong control/ (vd neon)")
    ico.add_argument("--variant", help="tên variant trong Figma nếu khác id (vd Puple)")
    ico.add_argument("--force", action="store_true", help="ghi đè icon đã có")
    ico.add_argument("--list", action="store_true", help="liệt kê variant + icon đã có")
    ico.set_defaults(run=cmd_icon)

    ani = sub.add_parser("anim", help="kiểm tra Animation Control Center/ sau khi tải lại")
    ani.add_argument("--anim", default=str(ROOT / "Animation Control Center"))
    ani.add_argument("--only", help="stt cần kiểm tra, ví dụ 303 hoặc 300-310 (mặc định: tất cả)")
    ani.set_defaults(run=cmd_anim)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", default=str(ROOT / "control"))
    common.add_argument("--only", help="stt, ví dụ 2 hoặc 1,5-10")

    exp = sub.add_parser("export", parents=[common], help="export bộ mới từ Figma")
    exp.add_argument("--anim", default=str(ROOT / "Animation Control Center"), help="chứa <stt>/ic_*/*.pag")
    exp.add_argument("--workers", type=int, default=16)
    exp.add_argument("--dry-run", action="store_true", help="chỉ in kết quả ghép bộ, không tải ảnh")
    exp.set_defaults(run=cmd_export)

    upd = sub.add_parser("update", parents=[common], help="cập nhật labelColor + keyword của bộ đã có")
    upd.add_argument("--dry-run", action="store_true", help="chỉ in kết quả, không ghi gì")
    upd.set_defaults(run=cmd_update)

    args = ap.parse_args()
    args.token, args.token_source = load_token()
    args.run(args)


if __name__ == "__main__":
    try:
        main()
    except FatalError as e:
        sys.exit(f"Lỗi: {e}")
