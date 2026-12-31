# -*- coding: utf-8 -*-
"""tenken.py  保存・入稿の前の点検。直しはせず、気になる所を一覧にする。"""
import base64
import hashlib
import io
import math

import shashin                                              # noqa: F401  pypdf の置き場所を通す

LOW, FAIR = 200, 300                                        # 写真の細かさ（ppi）の目安
_PX = {}


def _pixels(raw):
    """埋め込み PDF の中でいちばん大きい絵の画素数と、頁の大きさ(pt)。絵がなければ None。"""
    k = hashlib.sha1(raw).hexdigest()
    if k not in _PX:
        _PX[k] = None
        try:
            from pypdf import PdfReader
            p = PdfReader(io.BytesIO(raw)).pages[0]
            best = []

            def walk(res, deep):
                x = (res or {}).get("/XObject")
                for v in (x.get_object() if x is not None else {}).values():
                    v = v.get_object()
                    if v.get("/Subtype") == "/Image":
                        best.append((int(v["/Width"]) * int(v["/Height"]), int(v["/Width"]), int(v["/Height"])))
                    elif v.get("/Subtype") == "/Form" and deep < 3 and v.get("/Resources") is not None:
                        walk(v["/Resources"].get_object(), deep + 1)
            walk(p.get("/Resources").get_object(), 0)
            if best:
                _PX[k] = max(best)[1:] + (float(p.cropbox.width), float(p.cropbox.height))
        except Exception:
            pass
    return _PX[k]


def _ppi(g):
    """写真の細かさの見込み（絵が写真いっぱいに入っているとみなす）。"""
    m = [float(v) for v in (g.get("ItemTransform") or "1 0 0 1 0 0").split()]
    s = math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))
    if g.tag == "Image" and g.get("ActualPpi"):
        return min(float(v) for v in g.get("ActualPpi").split()) / s
    c = g.find("Properties/Contents")
    if c is None or not c.text:
        return None
    q = _pixels(base64.b64decode(c.text))
    return None if q is None or not s else math.sqrt(q[0] * q[1] / (q[2] * q[3])) * 72 / s


def run(s):
    """戻り：[{level: 直す|見る, page: 頁(0から)かなし, msg, sel}]"""
    out = []

    def add(level, msg, page=None, **sel):
        out.append(dict(level=level, msg=msg, page=page, sel=sel or None))
    R, P = s._rects(), s._placed()
    word = lambda v: s.cols[v[0]][v[1]]["words"][v[2]]
    # 文字のあふれ
    for sid, n in s.over.items():
        if n:
            pg, it = s.frames[sid]["items"][-1]
            add("直す", "本文が枠から %d 字あふれる見込み" % n, pg, id=it["id"])
    # 頁の外
    for i, (n, r, kind, _) in R.items():
        p = s.doc.pages[n]
        if r[2] <= 0 or r[3] <= 0 or r[0] >= p["w"] or r[1] >= p["h"]:
            add("直す", "頁の外にある%s" % dict(text="本文の枠", photo="写真", box="囲み・網")[kind], n, id=i)
        elif kind == "photo" and (min(r[0], r[1]) < -9 or r[2] > p["w"] + 9 or r[3] > p["h"] + 9):
            add("見る", "写真が、裁ち落としの幅（3mm）を越えて頁の外に出ている", n, id=i)
    for v in P:
        p = s.doc.pages[v[3]]
        if min(v[4][:2]) < 0 or v[4][2] > p["w"] or v[4][3] > p["h"]:
            add("直す", "「%s」が頁の外に出ている" % word(v)["text"], v[3], sid=v[0], para=v[1], word=v[2])
    on = {it["id"] for p in s.doc.pages for it in p["items"]}
    for sp in s.doc.spreads:
        for e in sp:
            if e.tag in ("Rectangle", "TextFrame", "Group", "Oval", "Polygon") and e.get("Self") not in on and e.get("ItemLayer") not in s.doc.hidden \
                    and e.get("Visible") != "false" and not any(x.get("Self") in on for x in e.iter("Rectangle", "TextFrame", "Oval", "Polygon")):
                photo = any(x.tag in ("PDF", "Image", "EPS") for x in e.iter())
                add("見る", "どの頁にものっていない%sがある（%s頁の見開きの外）" % ("本文の枠" if e.tag == "TextFrame" else "写真" if photo else "枠", sp.find("Page").get("Name")))
    # 写真と文字の重なり、中に何もない囲み
    mid = [((v[4][0] + v[4][2]) / 2, (v[4][1] + v[4][3]) / 2) for v in P]
    hit = lambda r, q: r[0] <= q[0] <= r[2] and r[1] <= q[1] <= r[3]
    vert = {n for f in s.frames.values() if not f["vert"] for n, _ in f["items"]}
    rough = {s._frame_of(sid, v)[0] for sid, cs in s.cols.items() for v in cs if not v["ok"] and v["line"] and v["line"]["f"] is not None}
    for i, (n, r, kind, it) in R.items():
        if kind == "photo":
            for v, q in zip(P, mid):
                if v[3] == n and hit(r, q):
                    add("見る", "「%s」が写真に重なっている" % word(v)["text"], n, sid=v[0], para=v[1], word=v[2])
        elif kind == "box" and it["tag"] == "Rectangle" and n not in vert and n not in rough:
            if not any(v[3] == n and hit(r, q) for v, q in zip(P, mid)) and not any(
                    m == n and k == "photo" and hit(r, ((x[0] + x[2]) / 2, (x[1] + x[3]) / 2)) for m, x, k, _ in R.values()):
                add("見る", "中に語も写真もない囲み・網", n, id=i)
    # つながった枠だけで、本文の入っていない頁
    for sid, f in s.frames.items():
        if f["flow"] and len({n for n, _ in f["items"]}) > 1:
            full = {f["F"][x["f"]][0][0] for c in s.cols[sid] for x in c["lines"] if x["f"] is not None and x["its"]}
            for n in sorted({n for n, _ in f["items"]} - full):
                add("見る", "本文の枠だけで、文字の入っていない頁", n)
    # 注の印と、註の一覧の数
    kind, marks = s._marks()
    lsid, run = s._note_list()
    if run and marks and len(marks) != len(run):
        k = s.cols[lsid][run[0][0]]["lines"]
        add("見る", "注の印が %d、註の一覧が %d で、数が合わない" % (len(marks), len(run)), s.frames[lsid]["F"][k[0]["f"]][0][0] if k and k[0]["f"] is not None else None,
            par=True, sid=lsid, para=run[0][0])
    # 写真の細かさ
    fair = []
    for i, (n, r, kind, it) in R.items():
        if kind == "photo":
            v = _ppi(next(x for x in it["el"] if x.tag in ("PDF", "Image", "EPS")))
            if v is not None and v < LOW:
                add("直す", "写真の細かさが約 %d ppi しかない（印刷の目安は %d 以上）" % (v, FAIR), n, id=i)
            elif v is not None and v < FAIR:
                fair.append(v)
    if fair:
        add("見る", "写真 %d 枚の細かさが約 %d〜%d ppi（印刷の目安は %d 以上、%d を切ると粗さが目立つ）" % (len(fair), min(fair), max(fair), FAIR, LOW))
    # 注番号の重なりと抜け
    notes = {}
    for v in P:
        for x in word(v)["its"]:
            if x.ruby and x.ruby.isdigit() and x.ruby.isascii():
                q = notes.setdefault(int(x.ruby), [])
                if not q or q[-1][1] != (v[:3], x.rid):
                    q.append((v, (v[:3], x.rid)))
    if len(notes) >= 3:
        for k, q in sorted(notes.items()):
            if len(q) > 1:
                for v, _ in q[1:]:
                    add("見る", "注番号 %d が %d か所にある（ここは「%s」）" % (k, len(q), word(v)["text"]), v[3], sid=v[0], para=v[1], word=v[2])
        gone = [k for k in range(min(notes), max(notes)) if k not in notes]
        if gone:
            add("見る", "注番号の抜け：%s" % "、".join(map(str, gone[:40])) + (" ほか" if len(gone) > 40 else ""))
    # 書体
    have = {}
    for f in s.d.tree("Resources/Fonts.xml").getroot().iter("FontFamily"):
        have[f.get("Name")] = {x.get("Status") for x in f.iter("Font")}
    used = {a.get("AppliedFont") for cs in s.cols.values() for c in cs for ch, a in c["chars"] if ch.strip()} - {None, ""}
    for f in sorted(used):
        if f not in have:
            add("見る", "書体「%s」が、このファイルの書体の一覧にない" % f)
        elif "Installed" not in have[f]:
            add("見る", "書体「%s」が、IDML を書き出した PC に入っていなかった見込み" % f)
    # 部品のつじつま
    for e in s.d.check():
        add("直す", "ファイルのつじつま：" + e)
    out.sort(key=lambda x: (x["level"] != "直す", x["page"] is None, x["page"] or 0))
    return out
