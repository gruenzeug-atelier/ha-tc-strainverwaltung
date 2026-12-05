"""Automatische Tests 1 bis 6. Start: python3 tests/test_all.py
Braucht zusätzlich: opencv-python-headless, pypdf, pypdfium2, numpy (nur zum Testen)."""
import io
import json
import os
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]
import shims  # noqa
shims.install()

TMP = tempfile.mkdtemp()
os.environ["TC_DB"] = os.path.join(TMP, "test.db")

import cv2  # noqa
import numpy as np  # noqa
import pypdfium2  # noqa
from pypdf import PdfReader  # noqa
from PIL import Image  # noqa
import main  # noqa
from main import (Neu, Ids, Druck, neu, loeschen, liste, druck, layout_label,
                  label_image, mm, groesse, qr_text, MIN_PX, MODULE_MIN)

PRESETS = [(50, 30), (40, 25), (35, 20)]
ORIENTS = ["quer", "hoch"]
EXTREM = ("lang", "maximal", "ein_wort")
CASES = {
    "normal": ("Strawberry Fields", "Mama 1", "MS + 1 mg/l BAP"),
    "lang": ("Super Lemon Haze Auto Platinum Cut", "Mutterpflanze Nummer Zwölf", "MS Basal Salt + 0,5 mg/l BAP"),
    "maximal": ("Extrem Langer Strainname Mit Vielen Wö", "Mutter Pflanze Nr. 12 Hauptzelt", "MS Basal + 0,5 mg/l BAP + 1 NAA"),
    "ein_wort": ("A" * 40, "B" * 30, "C" * 30),
    "umlaute": ("Öl Ärger Übung", "Mütterchen", "Nährmedium ß"),
    "leer": ("Zkittlez", "-", "-"),
}


def cut(n, case):
    s, m, med = CASES[case]
    return {"id": n, "nummer": "SF-%03d" % n, "kuerzel": "SF", "strain": s,
            "mutter": m, "datum": "2026-12-05", "medium": med}


def decode(arr):
    d = cv2.QRCodeDetector()
    txt, _, _ = d.detectAndDecode(arr)
    return txt


def sub(code):
    full = ("import sys; sys.path[:0]=[%r,%r]; import shims; shims.install(); import main, json; " % (HERE, ROOT)) + code
    r = subprocess.run([sys.executable, "-c", full], capture_output=True, text=True, env=os.environ)
    if r.returncode:
        raise RuntimeError(r.stderr[-500:])
    return r.stdout.strip()


results = []


def test(nr, name):
    def deco(fn):
        try:
            info = fn()
            results.append((nr, name, True, info or ""))
        except Exception as e:  # noqa
            results.append((nr, name, False, str(e)))
        return fn
    return deco


@test(1, "Nummernvergabe")
def t1():
    ids = neu(Neu(strain="Strawberry Fields", kuerzel="sf", mutter="M", datum="2026-12-05", anzahl=3))["ids"]
    nums = [c["nummer"] for c in liste()]
    assert sorted(nums) == ["SF-001", "SF-002", "SF-003"], nums
    loeschen(Ids(ids=ids[1:]))
    neu(Neu(strain="Strawberry Fields", kuerzel="SF", datum="2026-12-05", anzahl=2))
    neu(Neu(strain="Anderer", kuerzel="ab", datum="2026-12-05", anzahl=1))
    nums = sorted(c["nummer"] for c in liste())
    assert nums == ["AB-001", "SF-001", "SF-004", "SF-005"], nums
    out = sub("print(main.neu(main.Neu(strain='X', kuerzel='SF', datum='2026-12-05', anzahl=1))['ids'])")
    nums = sorted(c["nummer"] for c in liste())
    assert "SF-006" in nums and len(set(nums)) == len(nums), nums
    return "fortlaufend, nach Löschen nicht neu vergeben, nach Neustart weiter (SF-006)"


@test(2, "Speichern und Laden nach Neustart")
def t2():
    before = liste()
    after = json.loads(sub("print(json.dumps(main.liste()))"))
    assert before == after and len(before) == 5, (len(before), len(after))
    return "%d Cuts nach Neustart identisch" % len(after)


LAYOUTS = {}


@test(3, "Etiketten für alle Größen, quer und hoch, Extremfälle")
def t3():
    bad, grenzen = [], []
    for (w, h) in PRESETS:
        for o in ORIENTS:
            ww, hh = groesse(w, h, o)
            for name in CASES:
                L = layout_label(cut(1, name), ww, hh)
                LAYOUTS[(w, h, o, name)] = L
                if not L["ok"]:
                    (grenzen if name in EXTREM else bad).append("%dx%d %s %s" % (w, h, o, name))
    assert not bad, "nicht passend: " + ", ".join(bad)
    return "%d Kombinationen; Grenze erreicht (Warnung wird angezeigt) bei: %s" % (
        len(LAYOUTS), ", ".join(grenzen) or "keine")


@test(4, "Alle fünf Angaben vollständig, nichts abgeschnitten, lesbar")
def t4():
    errs, minsize = [], 999
    for key, L in LAYOUTS.items():
        w, h, o, name = key
        if not L["ok"]:
            continue
        c = cut(1, name)
        want = "".join(t.replace(" ", "") for t, _, _ in L["items"])
        got = "".join(l["text"].replace(" ", "") for l in L["lines"])
        if want != got:
            errs.append("%s Text unvollständig" % (key,))
        tx, bw, bh = L["text_box"]
        for l in L["lines"]:
            minsize = min(minsize, l["font"].size)
            if l["font"].size < MIN_PX:
                errs.append("%s Schrift zu klein" % (key,))
            if l["x"] < tx - 1 or l["x"] + l["w"] > tx + bw + 1:
                errs.append("%s Zeile seitlich außerhalb" % (key,))
            if l["y"] < L["pad"] - 1 or l["y"] + l["h"] > L["H"] - L["pad"] + 1:
                errs.append("%s Zeile oben/unten außerhalb" % (key,))
        img, _ = label_image(c, *groesse(w, h, o))
        a = np.array(img)
        if (a[:3].min() < 255) or (a[-3:].min() < 255) or (a[:, :3].min() < 255) or (a[:, -3:].min() < 255):
            errs.append("%s Rand nicht weiß (abgeschnitten)" % (key,))
    assert not errs, "; ".join(sorted(set(errs))[:8])
    return "Mindestschrift %d px (Vorgabe %d px = 6 pt)" % (minsize, MIN_PX)


@test(5, "QR-Code zurücklesen")
def t5():
    errs, smallest = [], 999
    for key, L in LAYOUTS.items():
        w, h, o, name = key
        c = cut(1, name)
        img, _ = label_image(c, *groesse(w, h, o))
        if not L["ok"] and name in EXTREM:
            continue
        txt = decode(np.array(img))
        if txt != qr_text(c):
            errs.append("%s gelesen: %r" % (key, txt[:40]))
        if L["scale"] < MODULE_MIN:
            errs.append("%s Modul zu klein" % (key,))
        if (w, h) == (35, 20):
            smallest = min(smallest, L["qr"][2] / 300 * 25.4)
    assert not errs, "; ".join(errs[:6])
    return "alle zurückgelesen, Inhalt exakt; kleinster QR auf 35x20: %.1f mm" % smallest


@test(6, "PDF und PNG: Seitengröße, Auflösung, eine Seite pro Etikett")
def t6():
    ids = sorted(c["id"] for c in liste())[:3]
    for (w, h) in PRESETS:
        for o in ORIENTS:
            ww, hh = groesse(w, h, o)
            r = druck(Druck(ids=ids, w=w, h=h, orient=o, layout="single", format="pdf"))
            rd = PdfReader(io.BytesIO(r.body))
            assert len(rd.pages) == 3, "Seitenzahl"
            pdf = pypdfium2.PdfDocument(r.body)
            rows = {c["id"]: c for c in liste()}
            for i, pg in enumerate(rd.pages):
                pw = float(pg.mediabox.width) * 25.4 / 72
                ph = float(pg.mediabox.height) * 25.4 / 72
                assert abs(pw - ww) < 0.2 and abs(ph - hh) < 0.2, (w, h, o, pw, ph)
                bm = pdf[i].render(scale=300 / 72).to_pil().convert("L")
                assert abs(bm.width - mm(ww)) <= 2 and abs(bm.height - mm(hh)) <= 2, (bm.size,)
                txt = decode(np.array(bm))
                assert txt == qr_text(rows[ids[i]]), ("QR im PDF", w, h, o, txt[:30])
            z = druck(Druck(ids=ids, w=w, h=h, orient=o, layout="single", format="png"))
            zf = zipfile.ZipFile(io.BytesIO(z.body))
            assert len(zf.namelist()) == 3
            for n in zf.namelist():
                im = Image.open(io.BytesIO(zf.read(n)))
                assert im.size == (mm(ww), mm(hh)), im.size
                assert abs(im.info["dpi"][0] - 300) < 1
            one = druck(Druck(ids=ids[:1], w=w, h=h, orient=o, layout="single", format="png"))
            im = Image.open(io.BytesIO(one.body))
            assert im.size == (mm(ww), mm(hh)) and abs(im.info["dpi"][0] - 300) < 1
    return "3 Größen x 2 Ausrichtungen: Maße in mm, 300 dpi, 1 Seite pro Etikett, QR im PDF lesbar"


print()
for nr, name, ok, info in sorted(results):
    print("Test %d (%s): %s %s" % (nr, name, "BESTANDEN" if ok else "NICHT BESTANDEN", "- " + info if info else ""))
sys.exit(0 if all(r[2] for r in results) else 1)
