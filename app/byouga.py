# -*- coding: utf-8 -*-
"""byouga.py  Shimen の今の姿を HTML にする（画面用・見本 PDF 用）。"""
import base64
import hashlib
import html
import json
import os
import pathlib
import subprocess
import tempfile

import kumi
from egaku import draw
from idml_core import unesc
from idml_yomu import PG, ap
from sutairu import is_bold

RAW = None                     # ブラウザ版だけ：写真の中身をそのまま渡す入れ物
IMG = {}                       # 写真の中身の印 -> png
EDGE = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe"]

CSS = """
.p{position:relative;overflow:hidden;background:#fff}
.f{position:absolute;transform-origin:0 0;left:0;top:0}
.p i{position:absolute;font-style:normal;white-space:pre;writing-mode:vertical-rl}
.p i.h{writing-mode:horizontal-tb}
.p b{font-weight:normal}
.p u{position:absolute}
"""


def font_css():
    if "MS Mincho" in kumi.SUB:
        return "@font-face{font-family:KozX;src:url('%s')}" % pathlib.Path(kumi.SUB["MS Mincho"][1]).as_uri()
    return ""


def image(g):
    c = g.find("Properties/Contents")
    if c is None or not c.text:
        return None
    k = hashlib.sha1(c.text.encode()).hexdigest()
    if RAW is not None:
        if k not in RAW:
            RAW[k] = base64.b64decode(c.text)
        return k
    if k not in IMG:
        import pymupdf
        raw = base64.b64decode(c.text)
        if b"%PDF" in raw[:1024]:
            IMG[k] = pymupdf.open(stream=raw, filetype="pdf")[0].get_pixmap(dpi=200).tobytes("png")
        else:
            try:
                IMG[k] = pymupdf.Pixmap(raw).tobytes("png")
            except Exception:
                return None
    return k


def color(doc, name, tint=None):
    v = doc.colors.get(name)
    if v and tint not in (None, "-1"):
        t = float(tint) / 100
        v = "#%02x%02x%02x" % tuple(round(255 - (255 - int(v[i:i + 2], 16)) * t) for i in (1, 3, 5))
    return v


def page(s, n, inline=False):
    """n 頁目(0から)の HTML。inline=True なら写真を中に埋め込む。"""
    doc, p = s.doc, s.doc.pages[n]
    H = ['<div class=p data-page=%d style="width:%.3fpx;height:%.3fpx">' % (n, p["w"], p["h"])]
    for it in p["items"]:
        a, b, c, d, _, _ = it["m"]
        ox, oy = ap(it["m"], it["x0"], it["y0"])
        text = it["tag"] in ("TextFrame", "EndnoteTextFrame")
        g = None if text else next((x for x in it["el"] if x.tag in ("PDF", "Image", "EPS")), None)
        st = "width:%.3fpx;height:%.3fpx;transform:matrix(%.6f,%.6f,%.6f,%.6f,%.3f,%.3f);" % (
            it["w"], it["h"], a, b, c, d, ox, oy)
        if it["stroke"] in doc.colors and it["sw"]:
            st += "outline:%.2fpx solid %s;outline-offset:%.2fpx;" % (it["sw"], doc.colors[it["stroke"]], -it["sw"] / 2)
        fill = color(doc, it["fill"], it["el"].get("FillTint"))
        if fill and not text:
            st += "background:%s;" % fill
        kind = "text" if text else "photo" if g is not None else "shade" if fill else "box"
        H.append('<div class="f %s%s" data-id="%s" data-kind=%s data-m="%s" data-w=%.3f data-h=%.3f%s style="%s">' % (
            kind, " master" if it["master"] else "", it["id"], kind, ",".join("%.6f" % v for v in (a, b, c, d, ox, oy)),
            it["w"], it["h"], ' data-story="%s" data-flow=%d' % (it["story"], s.frames.get(it["story"], {}).get("flow", False)) if text else "", st))
        if g is not None:
            k = image(g)
            if k:
                gb = g.find("Properties/GraphicBounds")
                L, T, R, B = [float(gb.get(q)) for q in ("Left", "Top", "Right", "Bottom")]
                q = [float(v) for v in g.get("ItemTransform").split()]
                src = "data:image/png;base64," + base64.b64encode(IMG[k]).decode() if inline else "/img/%s" % k
                H.append('<div style="position:absolute;inset:0;overflow:hidden"><img draggable=false src="%s" style="position:absolute;'
                         'left:0;top:0;width:%.3fpx;height:%.3fpx;transform-origin:0 0;transform:matrix(%f,%f,%f,%f,%f,%f)"></div>'
                         % (src, R - L, B - T, q[0], q[1], q[2], q[3], q[4] + L * q[0] - it["x0"], q[5] + T * q[3] - it["y0"]))
        elif text:
            H.append(master_text(s, it, p) if it["master"] else story_text(s, it))
        H.append("</div>")
    H.append("</div>")
    return "".join(H)


def master_text(s, it, p):
    ps = s.doc.story(it["story"])
    for q in ps:
        q["chars"] = [(x, y) for ch, y in q["chars"] for x in (p["name"] if ch == PG else ch)]
    vert = s.doc.storyx[it["story"]].find("StoryPreference").get("StoryOrientation") == "Vertical"
    L, _ = kumi.compose(ps, [(0, it["h"] if vert else it["w"], it["w"] if vert else it["h"])], vert, True)
    return "".join(draw(x, it["w"], vert, s.doc) for x in L if x["f"] is not None)


def story_text(s, it):
    sid = it["story"]
    fr = s.frames.get(sid)
    if not fr:
        return ""
    t, l, b, r = it["inset"]
    out, told = [], set()
    for c in s.cols[sid]:
        for line in c["lines"]:
            if line["f"] is not None:                          # 2段目からは、段の幅と間だけずらす
                (_, _, col), length, _ = fr["F"][line["f"]]
                off = col * (length + it["gut"])
                line = dict(line, pos=[q + off for q in line["pos"]]) if off and fr["vert"] else line
            if line["f"] is None or fr["F"][line["f"]][0][1] != it["id"]:
                continue
            iw = it["w"] - l - r
            if not c["ok"]:
                full = "" if c["para"] in told else ' data-text="%s" data-style="%s" data-ex="%s"' % (
                    html.escape(c["text"], True), html.escape(c["style"] or "", True),
                    html.escape(json.dumps([c["ex"][0], [[i, s.doc.endn.get(x, 0)] for i, x in c["ex"][1]]], ensure_ascii=False), True))
                told.add(c["para"])
                z, y = line["size"] or 10, line["y"]
                body = draw(line, iw, fr["vert"], s.doc) if line["its"] else \
                    '<u style="left:%.2fpx;top:%.2fpx;width:%.2fpx;height:%.2fpx"></u>' % ((iw - y - z, 0, z, 2 * z) if fr["vert"] else (0, y, 2 * z, z))
                out.append('<b class=pl data-sid="%s" data-para=%d%s>%s</b>' % (sid, c["para"], full, body))
                continue
            for k, w in enumerate(c["words"]):
                sub = dict(line, its=w["its"], pos=[q for x, q in zip(line["its"], line["pos"]) if x in w["its"]])
                note = [(j, x.ruby) for j, x in enumerate(w["its"]) if x.ruby]
                a0 = w["its"][note[0][0]].a if note else {}
                x = iw - (line["y"] + line["size"] / 2) - w["size"] / 2 + w["shift"]
                out.append('<b class=w data-sid="%s" data-para=%d data-word=%d data-start=%.3f data-end=%.3f data-x=%.3f data-size=%g '
                           'data-shift=%g data-from=%d data-to=%d data-bold=%d data-kenten=%d data-cs="%s" data-color="%s" data-text="%s" data-note="%s" data-char=%d data-dx=%g data-dy=%g>%s</b>' % (
                               sid, c["para"], k, w["start"], w["end"], x, w["size"], w["shift"], w["idx"][0], w["idx"][-1] + 1, is_bold(w["its"][0].a), w["its"][0].a.get("KentenKind", "None") != "None",
                               html.escape(unesc(w["its"][0].a.get("_cs") or ""), True),
                               html.escape(str(w["its"][0].a.get("FillColor", "")), True), html.escape(w["text"], True),
                               html.escape(note[0][1], True) if note else "", note[0][0] if note else 0,
                               a0.get("RubyXOffset", 0) or 0, a0.get("RubyYOffset", 0) or 0, draw(sub, iw, True, s.doc)))
    body = "".join(out)
    return '<div style="position:absolute;left:%.3fpx;top:%.3fpx">%s</div>' % (l, t, body) if (l or t) else body


def whole(s):
    W, H = s.doc.W, s.doc.H
    return ('<!doctype html><meta charset=utf-8><style>%s@page{margin:0;size:%.3fpt %.3fpt}html,body{margin:0}%s'
            '.p{page-break-after:always;zoom:1.3333333;contain:strict}</style>' % (font_css(), W + .5, H + .5, CSS)
            + "".join(page(s, n, True) for n in range(len(s.doc.pages))))


def to_pdf(s, path):
    """見本の PDF（確認用。印刷用ではない）。"""
    exe = next((e for e in EDGE if os.path.exists(e)), None)
    if exe is None:
        raise RuntimeError("Edge か Chrome が見つからない")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        h = os.path.join(t, "a.html")
        pathlib.Path(h).write_text(whole(s), encoding="utf-8")
        subprocess.run([exe, "--headless=new", "--disable-gpu", "--allow-file-access-from-files", "--no-pdf-header-footer",
                        "--user-data-dir=" + os.path.join(tempfile.gettempdir(), "shimen_edge"),
                        "--print-to-pdf=" + os.path.abspath(path), pathlib.Path(h).as_uri()],
                       check=True, capture_output=True, timeout=180)
