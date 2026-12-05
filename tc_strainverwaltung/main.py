import io
import json
import os
import sqlite3
import zipfile
from contextlib import contextmanager
from datetime import date
from functools import lru_cache
from typing import List

import qrcode
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field

DB = os.environ.get("TC_DB", "/data/cuts.db")
DPI = 300
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
HERE = os.path.dirname(os.path.abspath(__file__))

MIN_PX = 25        # Mindestschriftgröße: 25 px bei 300 dpi = 6 pt
COMFORT_PX = 38    # ab hier gilt die Schrift als gut lesbar
MODULE_MIN = 4     # Mindestgröße eines QR-Moduls in px (4 px = 0,34 mm)
LINE = 1.15        # Zeilenhöhe als Faktor der Schriftgröße

# Druckerprofile. Weitere Profile (Niimbot, Dymo, ESC/POS, IPP) werden später
# hier eingetragen und in direkt_drucken() behandelt. Standard: nur Datei.
PRINTER_PROFILES = {"file": "Nur Datei (PNG/PDF)"}
DEFAULTS = {"w": 50.0, "h": 30.0, "orient": "quer", "printer": "file", "layout": "single"}

MAX_STRAIN, MAX_MUTTER, MAX_MEDIUM = 40, 30, 30

app = FastAPI()


@contextmanager
def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS cuts(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nummer TEXT UNIQUE, kuerzel TEXT, strain TEXT,
                mutter TEXT, datum TEXT, medium TEXT DEFAULT '-');
            CREATE TABLE IF NOT EXISTS counters(
                kuerzel TEXT PRIMARY KEY, last INTEGER);
            CREATE TABLE IF NOT EXISTS settings(
                key TEXT PRIMARY KEY, value TEXT);
            """
        )
        cols = [r["name"] for r in c.execute("PRAGMA table_info(cuts)")]
        if "medium" not in cols:
            c.execute("ALTER TABLE cuts ADD COLUMN medium TEXT DEFAULT '-'")


init()


def clean(s: str) -> str:
    return " ".join(s.replace("|", " ").split())


class Neu(BaseModel):
    strain: str
    kuerzel: str
    mutter: str = ""
    medium: str = ""
    datum: str
    anzahl: int = Field(ge=1, le=50)


class Ids(BaseModel):
    ids: List[int]


class Einst(BaseModel):
    w: float = Field(ge=10, le=200)
    h: float = Field(ge=10, le=200)
    orient: str = "quer"
    printer: str
    layout: str


class Druck(BaseModel):
    ids: List[int]
    w: float = Field(ge=10, le=200)
    h: float = Field(ge=10, le=200)
    orient: str = "quer"
    layout: str = "single"
    format: str = "pdf"


@app.get("/")
def index():
    return FileResponse(os.path.join(HERE, "index.html"))


@app.get("/api/cuts")
def liste():
    with db() as c:
        rows = c.execute("SELECT * FROM cuts ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/strains")
def strains():
    with db() as c:
        rows = c.execute(
            """SELECT strain, kuerzel, mutter, medium FROM cuts
               WHERE id IN (SELECT MAX(id) FROM cuts GROUP BY strain COLLATE NOCASE)
               ORDER BY strain COLLATE NOCASE"""
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/medien")
def medien():
    with db() as c:
        rows = c.execute(
            "SELECT DISTINCT medium FROM cuts WHERE medium != '-' ORDER BY medium COLLATE NOCASE"
        ).fetchall()
    return [r["medium"] for r in rows]


@app.post("/api/cuts")
def neu(b: Neu):
    strain = clean(b.strain)
    k = clean(b.kuerzel).replace(" ", "").upper()
    mutter = clean(b.mutter) or "-"
    medium = clean(b.medium) or "-"
    if not strain or not k:
        raise HTTPException(400, "Strain und Kürzel angeben")
    if len(k) > 10:
        raise HTTPException(400, "Kürzel: höchstens 10 Zeichen")
    if len(strain) > MAX_STRAIN:
        raise HTTPException(400, f"Strain: höchstens {MAX_STRAIN} Zeichen")
    if len(mutter) > MAX_MUTTER:
        raise HTTPException(400, f"Mutterpflanze: höchstens {MAX_MUTTER} Zeichen")
    if len(medium) > MAX_MEDIUM:
        raise HTTPException(400, f"Medium: höchstens {MAX_MEDIUM} Zeichen")
    try:
        date.fromisoformat(b.datum)
    except ValueError:
        raise HTTPException(400, "Datum ungültig")
    out = []
    with db() as c:
        row = c.execute("SELECT last FROM counters WHERE kuerzel=?", (k,)).fetchone()
        n = row["last"] if row else 0
        for _ in range(b.anzahl):
            n += 1
            cur = c.execute(
                "INSERT INTO cuts(nummer,kuerzel,strain,mutter,datum,medium) VALUES(?,?,?,?,?,?)",
                (f"{k}-{n:03d}", k, strain, mutter, b.datum, medium),
            )
            out.append(cur.lastrowid)
        c.execute(
            "INSERT INTO counters(kuerzel,last) VALUES(?,?) "
            "ON CONFLICT(kuerzel) DO UPDATE SET last=excluded.last",
            (k, n),
        )
    return {"ids": out}


@app.post("/api/loeschen")
def loeschen(b: Ids):
    if not b.ids:
        raise HTTPException(400, "Nichts gewählt")
    with db() as c:
        c.executemany("DELETE FROM cuts WHERE id=?", [(i,) for i in b.ids])
    return {"ok": True}


@app.get("/api/einstellungen")
def einst_lesen():
    with db() as c:
        row = c.execute("SELECT value FROM settings WHERE key='main'").fetchone()
    s = dict(DEFAULTS)
    if row:
        s.update(json.loads(row["value"]))
    s["drucker"] = [{"id": k, "name": v} for k, v in PRINTER_PROFILES.items()]
    return s


@app.post("/api/einstellungen")
def einst_speichern(b: Einst):
    if b.printer not in PRINTER_PROFILES:
        raise HTTPException(400, "Unbekanntes Druckerprofil")
    if b.layout not in ("single", "sheet"):
        raise HTTPException(400, "Unbekanntes Layout")
    if b.orient not in ("quer", "hoch"):
        raise HTTPException(400, "Unbekannte Ausrichtung")
    with db() as c:
        c.execute(
            "INSERT INTO settings(key,value) VALUES('main',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (json.dumps(b.model_dump()),),
        )
    return {"ok": True}


# ---------- Etikett ----------

def mm(x: float) -> int:
    return round(x / 25.4 * DPI)


def groesse(w, h, orient):
    """Etikettengröße in mm nach Ausrichtung: quer = breiter als hoch."""
    a, b = max(w, h), min(w, h)
    return (a, b) if orient == "quer" else (b, a)


def de_datum(iso: str) -> str:
    try:
        return date.fromisoformat(iso).strftime("%d.%m.%Y")
    except ValueError:
        return iso


@lru_cache(maxsize=None)
def font(bold: bool, size: int):
    return ImageFont.truetype(FONT_B if bold else FONT, max(1, int(size)))


def qr_text(c) -> str:
    return "CUT|%s|%s|%s|%s|%s" % (c["nummer"], c["strain"], c["mutter"], c["datum"], c["medium"])


def qr_matrix(data: str, ec: str):
    q = qrcode.QRCode(
        error_correction=getattr(qrcode.constants, "ERROR_CORRECT_" + ec),
        border=0, box_size=1,
    )
    q.add_data(data)
    q.make(fit=True)
    return q.get_matrix()


def wrap(text, f, max_w):
    """Bricht Text an Wortgrenzen um, zu lange Wörter zeichenweise. Nichts geht verloren."""
    lines, cur = [], ""
    for word in text.split(" "):
        t = (cur + " " + word) if cur else word
        if f.getlength(t) <= max_w:
            cur = t
            continue
        if cur:
            lines.append(cur)
            cur = ""
        while len(word) > 1 and f.getlength(word) > max_w:
            k = len(word)
            while k > 1 and f.getlength(word[:k]) > max_w:
                k -= 1
            lines.append(word[:k])
            word = word[k:]
        cur = word
    if cur:
        lines.append(cur)
    return lines or [""]


PREFIXE = [("Mutter: ", "Medium: "), ("M: ", "Med: "), ("", "")]


def felder(c, variante=0):
    pm, pd = PREFIXE[variante]
    return [
        (c["nummer"], True, 1.25),
        (c["strain"], True, 1.0),
        (pm + c["mutter"], False, 1.0),
        (de_datum(c["datum"]), False, 1.0),
        (pd + c["medium"], False, 1.0),
    ]


def set_text(items, size, box_w):
    out, total = [], 0.0
    for text, bold, rel in items:
        f = font(bold, round(size * rel))
        for ln in wrap(text, f, box_w):
            out.append((ln, f))
            total += f.size * LINE
    return out, total


def solve_text(items, box_w, box_h):
    """Größte Schriftgröße (>= MIN_PX), bei der alles in die Box passt."""
    s = min(120, int(box_h))
    while s >= MIN_PX:
        lines, total = set_text(items, s, box_w)
        if total <= box_h:
            return s, lines, total
        s -= 1
    return None


def layout_label(c, w_mm, h_mm):
    """Probiert erst die ausführliche Beschriftung, dann kürzere Vorsilben."""
    L = None
    for v in range(len(PREFIXE)):
        L = _layout(c, w_mm, h_mm, felder(c, v))
        if L["ok"]:
            break
    return L


def _layout(c, w_mm, h_mm, items):
    W, H = mm(w_mm), mm(h_mm)
    pad = mm(1.2)
    data = qr_text(c)
    landscape = W >= H
    big = min(H - 2 * pad, W // 2) if landscape else min(W - 2 * pad, H // 2)
    matrix = qr_matrix(data, "M")
    if big // len(matrix) < MODULE_MIN:
        alt = qr_matrix(data, "L")
        if len(alt) < len(matrix):
            matrix = alt
    n = len(matrix)

    top = max(1, big // n)
    scales = list(range(top, MODULE_MIN - 1, -1)) or [top]

    def box(scale):
        qs = n * scale
        if landscape:
            return W - 3 * pad - qs, H - 2 * pad
        return W - 2 * pad, H - 3 * pad - qs

    best = None
    for scale in scales:
        bw, bh = box(scale)
        if bw < 10 or bh < 10:
            continue
        r = solve_text(items, bw, bh)
        if r is None:
            continue
        if best is None or r[0] > best[0]:
            best = (r[0], scale, r[1], r[2])
        if r[0] >= COMFORT_PX:
            break

    ok = True
    if best is None:
        ok = False
        scale = scales[-1]
        bw, bh = box(scale)
        lines, total = set_text(items, MIN_PX, max(10, bw))
        best = (MIN_PX, scale, lines, total)
    size, scale, lines, total = best
    if scale < MODULE_MIN:
        ok = False
    qs = n * scale
    bw, bh = box(scale)

    if landscape:
        qx, qy = pad, (H - qs) // 2
        tx, ty = pad + qs + pad, (H - total) / 2
    else:
        qx, qy = (W - qs) // 2, pad
        tx, ty = pad, pad + qs + pad + max(0, (bh - total) / 2)

    placed, y = [], ty
    for text, f in lines:
        placed.append({"text": text, "x": tx, "y": y, "font": f,
                       "w": f.getlength(text), "h": f.size * LINE})
        y += f.size * LINE

    return {"W": W, "H": H, "pad": pad, "matrix": matrix, "n": n, "scale": scale,
            "qr": (qx, qy, qs), "lines": placed, "size": size, "ok": ok,
            "data": data, "text_box": (tx, bw, bh), "items": items}


def label_image(c, w_mm, h_mm):
    L = layout_label(c, w_mm, h_mm)
    img = Image.new("L", (L["W"], L["H"]), 255)
    d = ImageDraw.Draw(img)
    n, scale = L["n"], L["scale"]
    qr = Image.new("L", (n, n), 255)
    qr.putdata([0 if v else 255 for row in L["matrix"] for v in row])
    qr = qr.resize((n * scale, n * scale), Image.Resampling.NEAREST)
    img.paste(qr, (L["qr"][0], L["qr"][1]))
    for ln in L["lines"]:
        d.text((ln["x"], ln["y"]), ln["text"], font=ln["font"], fill=0, anchor="la")
    return img, L["ok"]


def build_pages(cuts, w, h, orient, layout):
    w, h = groesse(w, h, orient)
    results = [label_image(c, w, h) for c in cuts]
    labels = [r[0] for r in results]
    warn = sum(1 for r in results if not r[1])
    if layout == "single":
        return labels, warn
    pw, ph = mm(210), mm(297)
    margin, gap = mm(10), mm(2)
    lw, lh = mm(w), mm(h)
    if lw > pw - 2 * margin or lh > ph - 2 * margin:
        raise HTTPException(400, "Etikett passt nicht auf A4")
    cols = (pw - 2 * margin + gap) // (lw + gap)
    rows = (ph - 2 * margin + gap) // (lh + gap)
    per = cols * rows
    ox = (pw - (cols * lw + (cols - 1) * gap)) // 2
    pages = []
    for start in range(0, len(labels), per):
        page = Image.new("L", (pw, ph), 255)
        pd = ImageDraw.Draw(page)
        for i, lab in enumerate(labels[start:start + per]):
            x = ox + (i % cols) * (lw + gap)
            y = margin + (i // cols) * (lh + gap)
            page.paste(lab, (x, y))
            pd.rectangle([x, y, x + lw - 1, y + lh - 1], outline=190, width=1)
        pages.append(page)
    return pages, warn


def holen(ids):
    if not ids:
        raise HTTPException(400, "Keine Cuts gewählt")
    with db() as c:
        q = ",".join("?" * len(ids))
        rows = c.execute(f"SELECT * FROM cuts WHERE id IN ({q}) ORDER BY id", ids).fetchall()
    if not rows:
        raise HTTPException(400, "Keine Cuts gewählt")
    return [dict(r) for r in rows]


def direkt_drucken(profil, pages):
    raise HTTPException(400, "Direktdruck für dieses Profil nicht eingerichtet")


def check(b: Druck):
    if b.layout not in ("single", "sheet"):
        raise HTTPException(400, "Unbekanntes Layout")
    if b.orient not in ("quer", "hoch"):
        raise HTTPException(400, "Unbekannte Ausrichtung")


@app.post("/api/vorschau")
def vorschau(b: Druck):
    check(b)
    pages, warn = build_pages(holen(b.ids), b.w, b.h, b.orient, b.layout)
    p = pages[0].copy()
    if b.layout == "single":
        f = max(1, min(3, 1000 // p.width))
        p = p.resize((p.width * f, p.height * f), Image.Resampling.NEAREST) if f > 1 else p
    p.thumbnail((1000, 1400))
    buf = io.BytesIO()
    p.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png",
                    headers={"X-Seiten": str(len(pages)), "X-Warnung": str(warn)})


@app.post("/api/druck")
def druck(b: Druck):
    check(b)
    pages, warn = build_pages(holen(b.ids), b.w, b.h, b.orient, b.layout)
    buf = io.BytesIO()
    if b.format == "pdf":
        bw = [p.convert("1", dither=Image.Dither.NONE) for p in pages]
        bw[0].save(buf, "PDF", resolution=float(DPI), save_all=True, append_images=bw[1:])
        mt, name = "application/pdf", "etiketten.pdf"
    elif len(pages) == 1:
        pages[0].save(buf, "PNG", dpi=(DPI, DPI))
        mt, name = "image/png", "etikett.png"
    else:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
            for i, p in enumerate(pages, 1):
                pb = io.BytesIO()
                p.save(pb, "PNG", dpi=(DPI, DPI))
                z.writestr(f"etikett_{i:03d}.png", pb.getvalue())
        mt, name = "application/zip", "etiketten_png.zip"
    return Response(
        buf.getvalue(),
        media_type=mt,
        headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Warnung": str(warn)},
    )
