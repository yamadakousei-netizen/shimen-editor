# -*- coding: utf-8 -*-
"""gaido.py  ガイド（そろえるための線。印刷には出ない）と、余白・段の線。Shimen に混ぜて使う。

線の向き axis は、回す前の頁で h（横の線。at は頁の上から）か v（縦の線。at は頁の左から）。at は pt。
IDML の書き方（InDesign が書き出した実物に合わせた）：線は Page の中の Guide。Location は定規の原点から測る
（ViewPreference の RulerOrigin。見開きなら見開きの左上）。FitToPage が false なら、見開きぜんたいにわたる線。
"""
import re

from lxml import etree as ET

from idml_core import IdmlError, _fix_tails, _put, _remove
from idml_yomu import mat
from peiji import _n

NEAR = .05                                                     # これより近ければ、同じ所の線
LINE = {"Cyan": "#00a5c4", "Magenta": "#d6007f", "Red": "#d62b1f", "Green": "#1f9a3a", "Blue": "#2b55d6", "LightBlue": "#3f9be0"}


def places(sp):
    """見開きの中の頁 [{el, x, y, w, h}]（見開きの座標での左上）。"""
    out = []
    for p in sp.findall("Page"):
        y0, x0, y1, x1 = map(float, p.get("GeometricBounds").split())
        m = mat(p.get("ItemTransform"))
        out.append(dict(el=p, x=m[4] + x0, y=m[5] + y0, w=x1 - x0, h=y1 - y0))
    return out


def origin(ruler, ps, k, h):
    """k 番目の頁に書いた線の位置を測り始める点。"""
    if ruler == "PageOrigin":
        return ps[k]["y"] if h else ps[k]["x"]
    if h:
        return min(p["y"] for p in ps)
    return max(p["x"] for p in ps) if ruler == "SpineOrigin" and len(ps) == 2 else min(p["x"] for p in ps)


def side(p):
    return -1 if p["x"] < -.5 else 1                           # のどの左の頁か右の頁か


class Gaido:
    def _ruler(self):
        m = re.search(rb'<ViewPreference [^>]*RulerOrigin="(\w+)"', self.d.parts["Resources/Preferences.xml"])
        return m.group(1).decode() if m else "SpreadOrigin"

    def _lines_of(self, sp, hidden, master=False):
        """見開き1つの線を、頁ごとに。"""
        ps, ruler = places(sp), self._ruler()
        out = [[] for _ in ps]
        for k, e in [(k, e) for k, p in enumerate(ps) for e in p["el"].findall("Guide")] + [(0, e) for e in sp.findall("Guide")]:
            if e.get("ItemLayer") in hidden:
                continue
            h = e.get("Orientation") == "Horizontal"
            v = origin(ruler, ps, k, h) + float(e.get("Location") or 0)
            on = lambda p: p["x"] - .01 <= v <= p["x"] + p["w"] + .01
            if e.get("FitToPage") != "false" and e.getparent().tag == "Page":
                to = [k]
                if not h:                                       # 頁の境の線は、となりの頁に書かれていることがある
                    to = [i for i, p in enumerate(ps) if i != k and on(p) and str(side(p)) == e.get("PageIndex") != str(side(ps[k]))] or to
                wide = False
            else:
                to, wide = [i for i, p in enumerate(ps) if h or on(p)], True
            c = e.findtext("Properties/GuideColor") or ""
            for i in to:
                out[i].append(dict(id=e.get("Self"), axis="h" if h else "v", at=round(v - ps[i]["y" if h else "x"], 4), wide=wide,
                                   lock=master or e.get("Locked") == "true", master=master, color=LINE.get(c, LINE["Cyan"])))
        return out

    def guides(self):
        """頁ごとの線の一覧。親頁の線は master（動かせない）。"""
        hidden = {x.get("Self") for x in self.d.tree("designmap.xml").getroot().iter("Layer") if x.get("Visible") == "false" or x.get("ShowGuides") == "false"}
        out, memo = [], {}

        def up(mid, x, seen=()):
            ms = self.doc.masters.get(mid)
            if ms is None or mid in seen:
                return []
            if mid not in memo:
                memo[mid] = (places(ms), self._lines_of(ms, hidden, True))
            ps, L = memo[mid]
            if not ps:
                return []
            k = min(range(len(ps)), key=lambda i: abs(ps[i]["x"] - x))
            return up(ps[k]["el"].get("AppliedMaster"), ps[k]["x"], seen + (mid,)) + L[k]
        for sp in self.doc.spreads:
            for p, L in zip(places(sp), self._lines_of(sp, hidden)):
                out.append(L + (up(p["el"].get("AppliedMaster"), p["x"]) if sp.get("ShowMasterItems") != "false" else []))
        return out

    def margins(self):
        """頁ごとの余白と段の線 {box: [左,上,右,下], x: [...], y: [...]}。見開きの左の頁では、余白の左右が入れかわる。"""
        facing = b'FacingPages="true"' in self.d.parts["Resources/Preferences.xml"]
        out = []
        for sp in self.doc.spreads:
            for p in places(sp):
                e = p["el"].find("MarginPreference")
                if e is None:
                    out.append(None)
                    continue
                f = lambda k: float(e.get(k) or 0)
                a, b = ("Right", "Left") if facing and side(p) < 0 else ("Left", "Right")
                l, t, r, u = f(a), f("Top"), p["w"] - f(b), p["h"] - f("Bottom")
                v = e.get("ColumnDirection") == "Vertical"
                q = [round((t if v else l) + float(x), 3) for x in (e.get("ColumnsPositions") or "").split()][1:-1]
                out.append(dict(box=[round(x, 3) for x in (l, t, r, u)], x=[] if v else q, y=q if v else []))
        return out

    # ------------------------------------------------ 線を書く
    def _gpages(self):
        """全部の頁 [(部品, 見開きの中の頁の一覧, 何番目か)]。"""
        return [(n, ps, k) for n in self._spread_parts() for ps in [places(self.d.tree(n).getroot().find("Spread"))] for k in range(len(ps))]

    def _gfind(self, id):
        for n in self._spread_parts():
            for e in self.d.tree(n).getroot().iter("Guide"):
                if e.get("Self") == id:
                    if e.get("Locked") == "true":
                        raise IdmlError("固定された線なので、動かしたり消したりできない")
                    return n, e
        raise IdmlError("線がない（親頁の線は、ここでは直せない）")

    def _gsay(self, axis, at, n=1, turn=0, page=0):
        """知らせの言い方。turn は画面で回して見ている角度（見えている向きで、上か左から）。"""
        p, h, t = self.doc.pages[int(page or 0)], axis == "h", int(turn) % 360
        if t in ((90, 180) if h else (180, 270)):
            at = (p["h"] if h else p["w"]) - at
        h = h == (t % 180 == 0)
        return "%sの線（頁の%sから %.1f mm）%s" % ("横" if h else "縦", "上" if h else "左", at * 25.4 / 72, "を %d 頁に" % n if n > 1 else "")

    def _gcheck(self, axis, at, p):
        if axis not in ("h", "v"):
            raise IdmlError("線の向きは h か v")
        if not -.01 <= at <= (p["h"] if axis == "h" else p["w"]) + .01:
            raise IdmlError("線が頁の外に出る")

    def _gput(self, page, axis, at):
        n, ps, k = self._gpages()[page]
        p, h = ps[k], axis == "h"
        self._gcheck(axis, at, p)
        dm = self.d.tree("designmap.xml").getroot()
        L = [x for x in dm.iter("Layer") if x.get("Visible") != "false" and x.get("Locked") != "true" and x.get("ShowGuides") != "false"] or list(dm.iter("Layer"))
        e = ET.Element("Guide", dict(Self=self._next_id(), OverriddenPageItemProps="", Orientation="Horizontal" if h else "Vertical",
                                     Location=_n(p["y" if h else "x"] + at - origin(self._ruler(), ps, k, h)), FitToPage="true", ViewThreshold="5", Locked="false",
                                     ItemLayer=L[0].get("Self"), PageIndex=str(side(p)), GuideType="Ruler", GuideZone="1"))
        ET.SubElement(ET.SubElement(e, "Properties"), "GuideColor", type="enumeration").text = "Cyan"
        old = p["el"].find("Guide")                             # 新しい線ほど前に書かれる
        if old is not None:
            _put(e, old, before=True)
        else:
            kids = [x for x in p["el"] if isinstance(x.tag, str)]
            _put(e, kids[-1], before=False)
        ind = next((x for x in (p["el"].text,) if x and not x.strip()), "\n\t\t\t")
        _fix_tails(e, ind + "\t")
        _fix_tails(e[0], ind + "\t\t")
        self.d.touch(n)
        return e.get("Self")

    def op_guide_add(self, axis, at, page=0, every=False, turn=0):
        """線を置く。every なら全部の頁の同じ所に（もう線がある頁は飛ばす）。"""
        at, page, G, made = float(at), int(page), self.guides(), {}
        if not 0 <= page < len(G):
            raise IdmlError("頁がない")
        for i in range(len(G)) if every else [page]:
            if not any(g["axis"] == axis and abs(g["at"] - at) < NEAR for g in G[i]):
                made[i] = self._gput(i, axis, at)
        if not made:
            raise IdmlError("同じ所に、もう線がある")
        self.gpick = made.get(page)
        return self._gsay(axis, at, len(made), turn, page) + ("置く" if len(made) > 1 else "を置く")

    def _gsame(self, id, page, every):
        """線 id と、（every なら）ほかの頁の同じ所にある線 [(頁, 線)]。"""
        G = self.guides()
        hit = [(i, g) for i, L in enumerate(G) for g in L if g["id"] == id and not g["master"] and (page is None or i == int(page))]
        if not hit:
            raise IdmlError("線がない（親頁の線は、ここでは直せない）")
        a, out = hit[0][1], {id: hit[0]}
        for i, L in enumerate(G) if every else ():
            for g in L:
                if g["axis"] == a["axis"] and abs(g["at"] - a["at"]) < NEAR and not g["lock"]:
                    out.setdefault(g["id"], (i, g))
        return list(out.values())

    def op_guide_move(self, id, at, page=None, every=False, turn=0):
        """線を頁の at の所へ動かす。every なら、ほかの頁の同じ所の線も一緒に。"""
        at, L, P = float(at), self._gsame(id, page, every), self._gpages()
        for i, g in L:
            n, e = self._gfind(g["id"])
            self._gcheck(g["axis"], at, P[i][1][P[i][2]])
            e.set("Location", _n(float(e.get("Location")) + at - g["at"]))
            self.d.touch(n)
        self.gpick = id
        return self._gsay(L[0][1]["axis"], at, len(L), turn, L[0][0]) + ("動かす" if len(L) > 1 else "へ動かす")

    def op_guide_delete(self, id=None, page=None, every=False, turn=0):
        """線を消す。id を省くと、page の（every なら全部の頁の）線を全部消す。"""
        if id is None:
            L = {g["id"]: (i, g) for i, q in enumerate(self.guides()) for g in q if not g["lock"] and (every or i == int(page or 0))}
            L = list(L.values())
            if not L:
                raise IdmlError("消せる線がない")
        else:
            L = self._gsame(id, page, every)
        for _, g in L:
            n, e = self._gfind(g["id"])
            _remove(e)
            self.d.touch(n)
        self.gpick = None
        return "%d 本の線を消す" % len(L) if id is None else self._gsay(L[0][1]["axis"], L[0][1]["at"], len(L), turn, L[0][0]) + ("消す" if len(L) > 1 else "を消す")

    # ------------------------------------------------ 選んだものを線にそろえる
    def op_line_align(self, axis, at, edge="lo", words=(), ids=(), carry=True, turn=0):
        """選んだもの（枠・語）を、それぞれの頁の at の所にそろえる。edge は lo（上・左の端）hi（下・右の端）mid（中心）。"""
        at, a, ids = float(at), 1 if axis == "h" else 0, list(dict.fromkeys(ids))
        if axis not in ("h", "v") or edge not in ("lo", "hi", "mid"):
            raise IdmlError("そろえ方が違う")
        pos = lambda r: {"lo": r[a], "hi": r[a + 2], "mid": (r[a] + r[a + 2]) / 2}[edge]
        R = self._rects()
        if any(i not in R for i in ids):
            raise IdmlError("この枠は、そろえられない")
        mine = set().union(*(self._inside(i) for i in ids if self._is_text(i)))
        P = self._by_para([w for w in ((s, int(p), int(k)) for s, p, k in words) if w not in mine])
        if not ids and not P:
            raise IdmlError("そろえる物を選ぶ")
        go, push = self._goer(ids), []
        for i in ids:
            d = at - pos(R[i][1])
            go(i, *((0, d) if a else (d, 0)))
        for (s, p), v in P.items():
            c = self.cols[s][p]
            k = self._frame_of(s, c)[1]["m"][3 if a else 2]
            if abs(k) < .5:
                raise IdmlError("語は、行の向きの線（語の頭か末尾）にだけそろえられる")
            if len(v) > 1:
                raise IdmlError("同じ行の語どうしは、同じ線にそろえられない")
            q = next(iter(v))
            d = (at - pos(self._word_rect(s, c, c["words"][q])[1])) / k
            if carry:
                push.append((s, p, d, [x for x in self._carried({(s, p, q)}) if x not in ids]))
            self._shift_words(s, p, {q: c["words"][q]["start"] + d})
        for s, p, d, box in push:
            self._push(s, self.cols[s][p], 0, d, box)
        self._on_page(ids)
        self.want_ids += ids
        return "%d 個を%sにそろえる" % (len(ids) + len(P), self._gsay(axis, at, 1, turn, R[ids[0]][0] if ids else 0))
