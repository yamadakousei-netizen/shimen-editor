# -*- coding: utf-8 -*-
"""matome.py  いくつかをまとめて扱う操作（一緒に動かす・そろえる・写して貼る・本文の枠・検索と置換）。Shimen に混ぜて使う。

words は [[本文の印, 行, 語], ...]、ids は枠の印の並び。頁の座標（dx, dy・left など）は、見る向きを回す前のもの。
"""
import copy

from idml_core import IdmlError, _fix_tails, _sib_indent
from idml_yomu import ap
from peiji import _n


class Matome:
    # ------------------------------------------------ 頁の上での場所
    def _rects(self):
        """囲み・網・写真の場所 {印: (頁, [左,上,右,下], 種類, 枠)}。親頁とグループの中は入れない。"""
        out = {}
        for n, p in enumerate(self.doc.pages):
            for it in p["items"]:
                if it["master"] or it["el"].getparent().tag != "Spread":
                    continue
                q = [ap(it["m"], x, y) for x in (it["x0"], it["x0"] + it["w"]) for y in (it["y0"], it["y0"] + it["h"])]
                kind = "text" if it["tag"] in ("TextFrame", "EndnoteTextFrame") else \
                    "photo" if any(x.tag in ("PDF", "Image", "EPS") for x in it["el"]) else "box"
                out[it["id"]] = (n, [min(v[0] for v in q), min(v[1] for v in q), max(v[0] for v in q), max(v[1] for v in q)], kind, it)
        return out

    def _frame_of(self, sid, c):
        """(頁, 枠, 段の始まり)。"""
        f = self.frames[sid]
        (n, fid, k), length, _ = f["F"][c["line"]["f"]]
        it = next(i for q, i in f["items"] if i["id"] == fid)
        return n, it, k * (length + it["gut"])

    def _word_rect(self, sid, c, w):
        n, it, off = self._frame_of(sid, c)
        t, _, _, r = it["inset"]
        x = it["x0"] + it["w"] - r - (c["line"]["y"] + c["line"]["size"] / 2) - w["size"] / 2 + w["shift"]
        y = it["y0"] + t + off
        q = [ap(it["m"], u, v) for u in (x, x + w["size"]) for v in (y + w["start"], y + w["end"])]
        return n, [min(v[0] for v in q), min(v[1] for v in q), max(v[0] for v in q), max(v[1] for v in q)]

    def _placed(self):
        """位置の決まった語の一覧 [(本文, 行, 語, 頁, 場所)]。"""
        return [(sid, c["para"], k) + self._word_rect(sid, c, w) for sid, cs in self.cols.items() if self.frames[sid]["vert"]
                for c in cs for k, w in enumerate(c["words"])]

    def _carried(self, moved):
        """中の語が全部動く囲み・網の印。"""
        P, out = self._placed(), []
        for i, (n, r, kind, _) in self._rects().items():
            if kind != "box":
                continue
            inside = [v[:3] for v in P if v[3] == n and r[0] <= (v[4][0] + v[4][2]) / 2 <= r[2] and r[1] <= (v[4][1] + v[4][3]) / 2 <= r[3]]
            if inside and all(v in moved for v in inside):
                out.append(i)
        return out

    def _push(self, sid, c, lx, ly, ids):
        """枠の向きの (lx, ly) だけ、囲み・網を動かす。"""
        m = self._frame_of(sid, c)[1]["m"]
        for i in ids:
            self.d.move_item(i, m[0] * lx + m[2] * ly, m[1] * lx + m[3] * ly)

    # ------------------------------------------------ 語をまとめて動かす
    def _by_para(self, words):
        out = {}
        for sid, para, k in words:
            c = self.col(sid, int(para))
            if not 0 <= int(k) < len(c["words"]):
                raise IdmlError("語がない")
            out.setdefault((sid, int(para)), set()).add(int(k))
        return out

    def _shift_words(self, sid, para, new):
        """1行の中の語 {語: 新しい始まり} を動かす。"""
        c = self.col(sid, para)
        ws = self._model(sid, c)
        self._mark_joins(c, ws)
        d = {k: v - ws[k]["start"] for k, v in new.items()}
        for k in range(1, len(ws)):
            if abs(d.get(k, 0) - d.get(k - 1, 0)) > 1e-6:
                ws[k]["join"] = False
        for k, v in d.items():
            if ws[k]["start"] + v < self._indent(c) - .01:
                raise IdmlError("行の頭より上には動かせない")
            ws[k]["start"] += v
            ws[k]["end"] += v
        o = sorted(ws, key=lambda w: w["start"])
        for a, b in zip(o, o[1:]):
            if a["end"] > b["start"] + .05 and not b.get("join"):
                raise IdmlError("ほかの語と重なる")
        self._write(sid, c, ws)
        self.want += [(sid, para, w["start"] + .1) for k, w in enumerate(ws) if k in new]

    def _shift_cols(self, sid, paras, d):
        """行をまとめて左(+)右(-)へ動かす。ほかの行は動かない。"""
        cs, P = self.cols[sid], set(paras)
        if 0 in P:
            raise IdmlError("いちばん右の行は、本文の枠ごと動かす")
        for k in range(len(cs) - 1):
            v = (d if k + 1 in P else 0) - (d if k in P else 0)
            if v:
                if not cs[k]["ok"]:
                    raise IdmlError("となりの行に折り返しか特別な部品があり、動かせない")
                self._set_lead(sid, k, cs[k]["lead"] + v)

    def op_group_move(self, words=(), ids=(), along=0, across=0, dx=0, dy=0, carry=True):
        """語（行に沿って along、行ごと左へ across）と枠（頁の座標で dx, dy）を一緒に動かす。文字の枠を選んでいれば、中の語は枠と一緒に動く。"""
        along, across, dx, dy = float(along), float(across), float(dx), float(dy)
        ids = list(dict.fromkeys(ids))
        inner = {i: self._inside(i) for i in ids if self._is_text(i)}
        mine = set().union(*inner.values())
        words = [(s, int(p), int(k)) for s, p, k in words]
        kept = [(s, p, self.col(s, p)["words"][k]["start"] + .1) for s, p, k in words if (s, p, k) in mine]
        P = self._by_para([w for w in words if w not in mine])
        if across:
            P = {k: set(range(len(self.cols[k[0]][k[1]]["words"]))) for k in P}
        if along and P:
            low = min(self.cols[s][p]["words"][min(v)]["start"] - self._indent(self.cols[s][p]) for (s, p), v in P.items())
            if along < -low:                                    # 行の頭で止める
                dx, dy = (v * -low / along for v in (dx, dy))
                along = -low
        moved = {(s, p, k) for (s, p), v in P.items() for k in v}
        with_frame = [i for i in self._carried(mine) if i not in ids] if carry and mine else []
        extra = [i for i in self._carried(moved | mine) if i not in ids and i not in with_frame] if carry and P else []
        for (s, p), v in P.items() if along else ():
            self._shift_words(s, p, {k: self.cols[s][p]["words"][k]["start"] + along for k in v})
        if across:
            for s in {k[0] for k in P}:
                self._shift_cols(s, [p for q, p in P if q == s], across)
            self.want += [(s, p, self.cols[s][p]["words"][k]["start"] + .1) for s, p, k in moved]
        if extra:
            s, p = next(iter(P))
            self._push(s, self.cols[s][p], -across, along, extra)
        for i in ids + with_frame:
            self.d.move_item(i, dx, dy)
        self._on_page(ids)
        self.want += kept
        self.want_ids += ids
        return "%d 個を一緒に動かす" % (len(moved) + len(ids) + len(extra) + len(with_frame))

    def _goer(self, ids):
        """枠を動かす道具。文字の枠には、中の語の囲み・網も付いて行く。"""
        box = {i: [x for x in self._carried(self._inside(i)) if x not in ids] for i in ids if self._is_text(i)}

        def go(i, dx, dy):
            for x in [i] + box.get(i, []):
                self.d.move_item(x, dx, dy)
        return go

    def _on_page(self, ids):
        """動かした枠が頁の外へ出て、画面から消えてしまわないか。"""
        was = [i for i in ids if i in self._rects()]
        if was:
            self._settle()
            now = self._rects()
            if any(i not in now for i in was):
                raise IdmlError("枠が頁の外へ出てしまう")

    def _is_text(self, i):
        return self.d.item(i)[1].tag in ("TextFrame", "EndnoteTextFrame")

    def _inside(self, i):
        """文字の枠の中の、位置の決まった語。"""
        return {(sid, c["para"], k) for sid, f in self.frames.items() if any(it["id"] == i for _, it in f["items"])
                for c in self.cols[sid] if c["words"] and self._frame_of(sid, c)[1]["id"] == i for k in range(len(c["words"]))}

    def op_group_delete(self, words=(), ids=(), paras=()):
        """語・枠・段落を一度に消す。文字の枠は、中の文字ごと消える。"""
        gone = {s for s, f in self.frames.items() if f["items"] and all(it["id"] in ids for _, it in f["items"])}
        words, paras = [w for w in words if w[0] not in gone], sorted({(s, int(p)) for s, p in paras if s not in gone}, reverse=True)
        P = self._by_para(words)
        for (s, p), v in P.items():
            c = self.cols[s][p]
            ws = self._model(s, c)
            self._mark_joins(c, ws)
            for k in range(1, len(ws)):
                if k - 1 in v:
                    ws[k]["join"] = False
            self._write(s, c, [w for k, w in enumerate(ws) if k not in v])
        for s, p in paras:
            self.op_para_delete(s, p)
        for i in dict.fromkeys(ids):
            self.op_item_delete(i)
        return "%d 個を消す" % (sum(map(len, P.values())) + len(set(ids)) + len(paras))

    # ------------------------------------------------ そろえる
    def op_words_align(self, words, how="head", carry=True):
        """語の頭（head）か末尾（tail）を、はじめの語にそろえる。"""
        if len(words) < 2 or how not in ("head", "tail"):
            raise IdmlError("語を2つ以上選ぶ")
        P = self._by_para(words)
        s, p, k = words[0]
        key = self.cols[s][int(p)]["words"][int(k)]
        push = []
        for (s, p), v in P.items():
            new = {q: key["start"] if how == "head" else key["end"] - (w["end"] - w["start"])
                   for q, w in enumerate(self.cols[s][p]["words"]) if q in v}
            if len(new) > 1:
                raise IdmlError("同じ行の語どうしは、そろえられない")
            q = next(iter(new))
            if carry:
                push.append((s, p, new[q] - self.cols[s][p]["words"][q]["start"], self._carried({(s, p, q)})))
            self._shift_words(s, p, new)
        for s, p, d, box in push:
            self._push(s, self.cols[s][p], 0, d, box)
        return "語の%sをそろえる（%d 語）" % ("頭" if how == "head" else "末尾", len(words))

    def op_items_align(self, ids, how):
        """はじめの枠にそろえる：left right top bottom cx cy。等間隔：dx dy。同じ大きさ：w h（写真は縦横の比を保つ）。"""
        ids = list(dict.fromkeys(ids))
        R = self._rects()
        if any(i not in R for i in ids):
            raise IdmlError("この枠は、そろえられない")
        if how in ("w", "h") and any(R[i][2] == "text" for i in ids):
            raise IdmlError("文字の枠の大きさは、そろえられない")
        go = self._goer(ids)
        if len(ids) < (3 if how in ("dx", "dy") else 2):
            raise IdmlError("%d つ以上選ぶ" % (3 if how in ("dx", "dy") else 2))
        k = R[ids[0]][1]
        name = dict(left="端", right="端", top="端", bottom="端", cx="中心", cy="中心", dx="間", dy="間", w="大きさ", h="大きさ").get(how)
        if name is None:
            raise IdmlError("そろえ方 %s はない" % how)
        if how in ("dx", "dy"):
            a = 0 if how == "dx" else 1
            if len({R[i][0] for i in ids}) > 1:
                raise IdmlError("同じ頁の中だけで行う")
            o = sorted(ids, key=lambda i: R[i][1][a])
            room = R[o[-1]][1][a + 2] - R[o[0]][1][a] - sum(R[i][1][a + 2] - R[i][1][a] for i in o)
            y = R[o[0]][1][a]
            for i in o:
                r = R[i][1]
                go(i, *((y - r[0], 0) if a == 0 else (0, y - r[1])))
                y += r[a + 2] - r[a] + room / (len(o) - 1)
        for i in ids[1:] if how not in ("dx", "dy") else ():
            r = R[i][1]
            if how in ("w", "h"):
                a = 0 if how == "w" else 1
                s = (k[a + 2] - k[a]) / (r[a + 2] - r[a])
                w, h = r[2] - r[0], r[3] - r[1]
                photo = R[i][2] == "photo"
                self._scale(i, s if photo or a == 0 else 1, s if photo or a == 1 else 1, w, h, photo)
            else:
                d = {"left": (k[0] - r[0], 0), "right": (k[2] - r[2], 0), "top": (0, k[1] - r[1]), "bottom": (0, k[3] - r[3]),
                     "cx": ((k[0] + k[2] - r[0] - r[2]) / 2, 0), "cy": (0, (k[1] + k[3] - r[1] - r[3]) / 2)}[how]
                go(i, *d)
        self._on_page(ids)
        self.want_ids += ids
        return "%d 個の%sをそろえる" % (len(ids), name)

    def _scale(self, i, sx, sy, w, h, photo):
        """枠を左上（頁の座標）を止めて拡大・縮小する。写真は中身も同じ率で。"""
        n, e = self.d.item(i)
        q = None
        if photo:
            L, T, _, _ = self.d.item_bounds(i)
            (a, b, c, d, tx, ty), _ = self.d._geom(e)
            det = a * d - b * c
            q = ((d * (L - tx) - c * (T - ty)) / det, (-b * (L - tx) + a * (T - ty)) / det)
        self.d.resize_item(i, 0, 0, w * (sx - 1), h * (sy - 1))
        if photo:
            g = next(x for x in e if x.tag in ("PDF", "Image", "EPS"))
            v = [float(x) for x in g.get("ItemTransform").split()]
            v = [x * sx for x in v[:4]] + [q[0] + (v[4] - q[0]) * sx, q[1] + (v[5] - q[1]) * sx]
            g.set("ItemTransform", " ".join(_n(x) for x in v))
            self.d.touch(n)

    # ------------------------------------------------ 写して貼る
    def copy(self, words=(), ids=()):
        """選んだ物を控える（誌面は変えない）。"""
        R, items, out, P = self._rects(), [], [], self._by_para(words)
        for i in dict.fromkeys(ids):
            if i not in R or R[i][2] == "text":
                raise IdmlError("本文の枠は写せない。頁ごと写す")
            n, e = self.d.item(i)
            sib = e.getparent()
            tf = sib.find("TextFrame")
            items.append(dict(el=copy.deepcopy(e), page=R[i][0], org=self._page(R[i][0])[2:],
                              behind=tf is not None and sib.index(e) < sib.index(tf)))
        for (sid, p), v in P.items():
            c = self.cols[sid][p]
            ws = self._model(sid, c)
            n, it, off = self._frame_of(sid, c)
            t, _, _, r = it["inset"]
            for k in sorted(v):
                memo = {}
                ch = [[a, None if b is None else memo.setdefault(id(b), copy.deepcopy(b)), dict(o), dict(q)] for a, b, o, q in ws[k]["chars"]]
                out.append(dict(chars=ch, size=c["size"], page=n, text=c["words"][k]["text"],
                                at=ap(it["m"], it["x0"] + it["w"] - r - c["line"]["y"] - c["line"]["size"] / 2, it["y0"] + t + off + ws[k]["start"])))
        if not items and not out:
            raise IdmlError("写す物を選ぶ")
        self.clip = dict(items=items, words=out)
        return len(items) + len(out)

    def op_clip_paste(self, page, dx=0, dy=0):
        """控えた物を、page（0から）の同じ場所から (dx, dy) ずらして貼る。"""
        if not self.clip:
            raise IdmlError("写した物がない")
        page = int(page)
        n, sp, px, py = self._page(page)
        for x in self.clip["items"]:
            e = copy.deepcopy(x["el"])
            self._new_ids(e)
            tf = sp.find("TextFrame") if x["behind"] else None
            if tf is not None:
                tf.addprevious(e)
                e.tail = _sib_indent(tf)
            else:
                ind = _sib_indent(sp[-1])
                sp[-1].tail, e.tail = ind, sp[-1].tail
                sp.append(e)
            self.d.touch(n)
            self.d.move_item(e.get("Self"), px - x["org"][0] + float(dx), py - x["org"][1] + float(dy))
            self.want_ids.append(e.get("Self"))
        for x in self.clip["words"]:
            X, Y = x["at"][0] + float(dx), x["at"][1] + float(dy)
            sid, u, start = self._text_at(page, X, Y)
            para = self._put(sid, u, start, x["size"], lambda c: [self._fit_char(c, *v) for v in x["chars"]], tol=.3)
            self.want.append((sid, para, start + .1))
            self._settle()
        return "写した %d 個を %s頁に貼る" % (len(self.clip["items"]) + len(self.clip["words"]), self.doc.pages[page]["name"])

    @staticmethod
    def _fit_char(c, ch, tpl, ov, a):
        """段落スタイルの違う行に貼っても同じ見え方になるよう、違う所だけを直接の指定にする。"""
        ov = dict(ov)
        for k in ("PointSize", "BaselineShift", "FillColor", "AppliedFont", "FontStyle", "Tracking", "HorizontalScale", "VerticalScale"):
            if k not in ov and (tpl is None or tpl.get(k) is None and tpl.find("Properties/" + k) is None) and a.get(k) != c["attr"].get(k):
                v = a.get(k)
                if v is not None:
                    ov[k] = v if isinstance(v, str) else _n(v)
        return [ch, tpl, ov, dict(a)]

    def _text_at(self, page, X, Y):
        """頁の点が入る縦組みの本文と、右端からの距離・行の頭からの距離。"""
        for sid, f in self.frames.items():
            for n, it in f["items"]:
                if n != page or f["flow"] or it["cols"] != 1:
                    continue
                a, b, c, d, e, g = it["m"]
                det = a * d - b * c
                x = (d * (X - e) - c * (Y - g)) / det - it["x0"]
                y = (-b * (X - e) + a * (Y - g)) / det - it["y0"]
                if 0 <= x <= it["w"] and -1 <= y <= it["h"]:
                    return sid, it["w"] - it["inset"][3] - x, max(0.0, y - it["inset"][0])
        raise IdmlError("貼る場所に、縦組みの本文の枠がない")

    # ------------------------------------------------ 本文の枠
    def _text_frame(self, id):
        for sid, f in self.frames.items():
            for n, it in f["items"]:
                if it["id"] == id:
                    return sid, f, it
        raise IdmlError("本文の枠でない")

    def op_frame_move(self, id, dx, dy, carry=True):
        """本文の枠を動かす。中の語に付いた囲み・網も一緒に動く。"""
        sid, _, _ = self._text_frame(id)
        for i in [id] + (self._carried(self._inside(id)) if carry and self.frames[sid]["vert"] else []):
            self.d.move_item(i, float(dx), float(dy))
        self.want_ids.append(id)
        return "本文の枠を動かす（%.1f, %.1f）" % (float(dx), float(dy))

    def op_frame_resize(self, id, left=0, top=0, right=0, bottom=0, keep=True):
        """本文の枠の大きさを変える。keep なら、右端や上端が動いても文字は今の場所に残す。"""
        sid, f, it = self._text_frame(id)
        if it["cols"] != 1:
            raise IdmlError("段組みの枠の大きさは変えられない")
        a, b, c, d = it["m"][:4]
        if not f["vert"] or len(f["items"]) != 1 or not all(x["ok"] for x in self.cols[sid]):
            keep = False
        v = [float(x) for x in (left, top, right, bottom)]
        X = [(v[0], v[2]), (v[1], v[3])]                        # 頁の x の辺（左・右）、y の辺（上・下）
        # 枠の向きで、右端と上端がどれだけ外へ動くか
        r = X[0][1] * a if a > .5 else -X[0][0] if a < -.5 else X[1][1] if b > .5 else -X[1][0]
        t = X[1][0] * -1 if d > .5 else X[1][1] if d < -.5 else -X[0][0] if c > .5 else X[0][1]
        if keep and t < -.01:
            self._shift_all(sid, t)
        if keep and r < -.01:
            self._pad(sid, r)
        self.d.resize_item(id, *v)
        if keep and (r > .01 or t > .01):
            self._settle()
            if t > .01:
                self._shift_all(sid, t)
            if r > .01:
                self._settle()
                self._pad(sid, r)
        self.want_ids.append(id)
        return "本文の枠の大きさを変える"

    def _shift_all(self, sid, d):
        for c in self.cols[sid]:
            if c["words"]:
                self._shift_words(sid, c["para"], {k: w["start"] + d for k, w in enumerate(c["words"])})
        self.want.clear()

    def _pad(self, sid, r):
        """いちばん右に r(pt) の空きを足す・減らす（文字のない行で作る）。"""
        c = self.cols[sid][0]
        if not c["words"] and len(self.cols[sid]) > 1:
            v = c["lead"] + r
            if v < -.01:
                raise IdmlError("右の行に文字があるので、そこまで縮められない")
            if v < .01 and not c["chars"]:
                self.d.story(sid).delete_paragraph(0)
            else:
                self._set_lead(sid, 0, max(0, v))
        elif r < 0:
            raise IdmlError("右の行に文字があるので縮められない")
        else:
            st = self.d.story(sid)
            st.insert_paragraph(0, [("", {"PointSize": _n(c["size"])})], st.paragraphs()[0].style)
            self._set_lead(sid, 0, max(0, r - (c["attr"].get("SpaceBefore", 0) or 0)))

    # ------------------------------------------------ 検索と置換
    def find(self, q):
        """文字を探す。戻り：(見つかった所の一覧, 表の中にある数)。"""
        if not q:
            raise IdmlError("探す文字を入れる")
        out, cell = [], 0
        for sid, cs in self.cols.items():
            st = self.d.story(sid)
            cell += sum(x.text.count(q) for x in st.cells())
            for k, p in enumerate(st.paragraphs()):
                t, i = p.text, 0
                while (i := t.find(q, i)) >= 0:
                    c = cs[k] if k < len(cs) else None
                    word, ok = None, False
                    if c is not None and c["ok"]:
                        word = next((j for j, w in enumerate(c["words"]) if set(range(i, i + len(q))) <= set(w["idx"])), None)
                        ok = word is not None
                    else:
                        ok = all(a.kind == "char" for a in p.atoms[i:i + len(q)])
                    line = None
                    if c is not None:
                        line = next((x for x in c["lines"] if x["its"] and x["its"][0].pi - c["base"] <= i <= x["its"][-1].pi - c["base"]), c["line"])
                    page = self.frames[sid]["F"][line["f"]][0][0] if line and line["f"] is not None else None
                    out.append(dict(sid=sid, para=k, pos=i, word=word, ok=ok, page=page, a=t[max(0, i - 10):i].strip("　 "), q=q,
                                    b=t[i + len(q):i + len(q) + 10].strip("　 ")))
                    i += len(q)
        out.sort(key=lambda h: (h["page"] is None, h["page"] or 0))
        return out, cell

    def op_text_replace(self, hits, q, new):
        """見つけた所 [[本文, 行, 字の位置], ...] の q を new に置きかえる。"""
        if not q or not hits:
            raise IdmlError("置きかえる所がない")
        P = {}
        for sid, para, pos in hits:
            P.setdefault((sid, int(para)), set()).add(int(pos))
        for (sid, para), S in P.items():
            st = self.d.story(sid)
            ps = st.paragraphs()
            if any(ps[para].text[i:i + len(q)] != q for i in S):
                raise IdmlError("誌面が変わっている。もう一度探す")
            c = self.cols[sid][para]
            if not c["ok"]:                                     # 折り返しのある本文：字だけを置きかえる
                base = sum(len(p.atoms) for p in ps[:para])
                for i in sorted(S, reverse=True):
                    st.replace_range(base + i, base + i + len(q), new)
                continue
            by = {}
            for i in S:
                k = next((j for j, w in enumerate(c["words"]) if set(range(i, i + len(q))) <= set(w["idx"])), None)
                if k is None:
                    raise IdmlError("大きさや書き方の違う字にまたがる所は、置きかえられない")
                by.setdefault(k, []).append(c["words"][k]["idx"].index(i))
            for n, k in enumerate(sorted(by, reverse=True)):
                if n:
                    self._settle()
                t = self.cols[sid][para]["words"][k]["text"]
                for i in sorted(by[k], reverse=True):
                    t = t[:i] + new + t[i + len(q):]
                self.op_word_text(sid, para, k, t)
        return "「%s」→「%s」を %d か所置きかえる" % (q, new, sum(map(len, P.values())))
