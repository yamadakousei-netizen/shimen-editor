# -*- coding: utf-8 -*-
"""sousa.py  誌面の操作（語・行・写真・囲み）。画面からも Claude からも、必ずここを通す。

用語
  行(para)：縦組みの1行＝1段落。 語(word)：空白・大きさ・上下ずらしで区切られた文字のまとまり。
  位置(start)：行の頭からの距離(pt)。行と行の間は行送り(pt)で決まる。
空白の数や行送りの計算はすべてここで引き受ける。元のファイルには書かない（idml_core が止める）。
"""
import base64
import copy
import os
import re

from lxml import etree as ET

import kumi
import shashin
from idml_core import Idml, IdmlError, _fix_tails, _remove, _set_props, _sib_indent
from idml_yomu import Doc
from bunshou import Bunshou
from chuuki import Chuuki, extras
from danraku import Danraku
from gaido import Gaido
from matome import Matome
from nagare import Nagare
from peiji import Peiji, _n
from sutairu import Sutairu
from torikomi import Torikomi

NOSTYLE = "CharacterStyle/$ID/[No character style]"
MAX_UNDO = 200


def koz_on(on):
    """MS Mincho を小塚ゴシックで見せる（無い PC では何もしない）。"""
    kumi.SUB.clear()
    k = kumi.koz("KozGoPr6N-Regular")
    if on and k:
        for n in ("MS Mincho", "ＭＳ 明朝"):
            kumi.SUB[n] = ("KozX", k[0], 0)
    kumi.adv.cache_clear()
    return bool(k)

NOT_HEAD = ("RightAlign", "CenterAlign", "RightJustified", "CenterJustified", "ToBindingSide", "AwayFromBindingSide")

class Shimen(Peiji, Matome, Danraku, Chuuki, Nagare, Bunshou, Sutairu, Torikomi, Gaido):
    gpick = None                                               # 置いた・動かした線の印

    def __init__(self, path):
        self.d = Idml(path)
        self.path = path
        self.undo_, self.redo_, self.log = [], [], []
        self._idn, self.clip, self.picked = 0, None, None
        self.grow = False                                      # 本文があふれたら、頁を足す
        self.want, self.want_ids = [], []                      # 操作の後に選び直す語・枠
        self.layout()

    # ------------------------------------------------ 状態
    def _state(self):
        return dict(self.d.parts), list(self.log)

    def _load(self, st):
        self.d.parts, self.log = dict(st[0]), list(st[1])
        self.d._trees, self.d.touched = {}, set()
        self.layout()

    def _settle(self):
        """変えた部品だけを書き出し、組み直す。"""
        p = dict(self.d.parts)
        for n in self.d.touched:
            p[n] = self.d.data(n)
        self.d.parts = p
        self.d.touched = set()
        self.layout()

    def run(self, op_name, /, **a):
        """操作を1つ行う。失敗したら必ず元の状態に戻す。"""
        f = OPS.get(op_name)
        if f is None:
            raise IdmlError("操作 %s はない" % op_name)
        before, over = self._state(), dict(self.over)
        self._idn, self.want, self.want_ids, self.picked = 0, [], [], None
        try:
            msg = f(self, **a)
            self._settle()
            grown = self._grow(op_name, over)
            if grown:
                msg += "　＋ 本文がつながる頁を %d 頁足す" % grown
            if any(v > over.get(k, 0) for k, v in self.over.items() if k in over):
                if not op_name.startswith(("story.", "style.", "char.")):
                    raise IdmlError("本文が枠からあふれる")
                if op_name != "story.write":                     # 書式の直しは止めず、あふれた字数を知らせる
                    msg += "　枠からあふれる字が %d 字になった" % sum(self.over.values())
            self.picked = self._pick_again()
        except Exception:
            self._load(before)
            raise
        last = self.log[-1] if self.log else None
        if a.get("merge") and last and last["op"] == op_name and last["args"].get("sid") == a.get("sid") and self.undo_ and not self.redo_:
            self.log.pop()                                     # 続けて打った分は、1つの直しにまとめる
        else:
            self.undo_.append(before)
        del self.undo_[:-MAX_UNDO]
        self.redo_.clear()
        keep = {k: v for k, v in a.items() if k != "data"}
        self.log.append(dict(op=op_name, args=keep, msg=msg, **({"grow": True} if grown else {})))
        return msg

    def _pick_again(self):
        """動かした物を、動いた後の番号で選び直す。"""
        out = [dict(id=i) if isinstance(i, str) else dict(par=True, sid=i[0], para=i[1]) for i in self.want_ids]
        for sid, para, y in self.want:
            cs = self.cols.get(sid, [])
            for k, w in enumerate(cs[para]["words"] if para < len(cs) else []):
                q = dict(sid=sid, para=para, word=k)
                if w["start"] - .2 <= y <= w["end"] and q not in out:
                    out.append(q)
                    break
        return out or None

    def undo(self):
        self.picked = None
        if self.undo_:
            self.redo_.append(self._state())
            self._load(self.undo_.pop())

    def redo(self):
        self.picked = None
        if self.redo_:
            self.undo_.append(self._state())
            self._load(self.redo_.pop())

    def save(self, path):
        if os.path.exists(path):
            raise IdmlError("同じ名前のファイルがある: " + path)
        self.d.save(path)

    # ------------------------------------------------ 組んだ姿
    def layout(self):
        self.doc = Doc(self.d.parts)
        self.cols, self.frames, self.over = {}, {}, {}
        old, self._memo = getattr(self, "_memo", {}), {}
        part = {self.d.tree(n).getroot().find("Story").get("Self"): n for n in self.d.parts if n.startswith("Stories/")}
        for sid, fr in self.doc.threads().items():
            geo = [(n, i["id"], i["w"], i["h"], i["inset"], i["cols"], i["gut"]) for n, i in fr]
            key = (self.d.parts[part[sid]], self.d.parts["Resources/Styles.xml"], repr(geo), repr(sorted(kumi.SUB)),
                   repr([self.doc.endn.get(e.get(k)) for e in self.doc.storyx[sid].iter("Endnote", "EndnoteRange") for k in ("Self", "SourceEndnote")]))
            if sid in old and old[sid][0] == key:              # 変わっていない本文は組み直さない
                self._memo[sid] = old[sid]
                self.cols[sid], self.over[sid] = old[sid][1:3]
                self.frames[sid] = dict(old[sid][3], items=fr)
                continue
            ps = self.doc.story(sid)
            vert = self.doc.storyx[sid].find("StoryPreference").get("StoryOrientation") == "Vertical"
            F = []
            for n, i in fr:
                t, l, b, r = i["inset"]
                il, bl = (i["h"] - t - b, i["w"] - l - r) if vert else (i["w"] - l - r, i["h"] - t - b)
                for c in range(i["cols"]):
                    F.append(((n, i["id"], c), (il - (i["cols"] - 1) * i["gut"]) / i["cols"], bl))
            L, ov = kumi.compose(ps, F, vert, True)
            self.over[sid] = ov
            core = self.d.story(sid).paragraphs()
            base, cs = 0, []
            for k, p in enumerate(ps):
                ls = [x for x in L if x["para"] == k and not x.get("cell")]
                n_core = len([a for a in core[k].atoms if a.kind != "br"]) if k < len(core) else -1
                ok = vert and len(ls) <= 1 and n_core == len(p["chars"]) and all(
                    a.kind in ("char", "br") for a in core[k].atoms)
                c = dict(para=k, line=ls[0] if ls else None, lines=ls, base=base, ok=ok, words=[], attr=p["attr"],
                         br=p.get("br", p["attr"]), chars=p["chars"], text=core[k].text if k < len(core) else "",
                         style=core[k].style if k < len(core) else None, ex=extras(core[k]) if k < len(core) else ([], []),
                         obj=[(a.kind, a.node.get("Self")) for a in core[k].atoms if a.ch == "\ufffc"] if k < len(core) else [])
                c["size"] = ls[0]["size"] if ls else c["br"].get("PointSize", 12)
                its = ls[0]["its"] if ls else []
                c["lead"] = max((t.lead for t in its), default=kumi.lead_of(c["br"]))
                if ok and ls and ls[0]["f"] is not None:
                    c["words"] = self._words(ls[0], base)
                cs.append(c)
                base += len(p["chars"]) + 1
            # 流れる本文（つながった枠・横組み・折り返しの多い本文）は、位置でなく段落で扱う
            wrap = sum(len(c["lines"]) > 1 for c in cs)
            flow = not vert or len(fr) > 1 or wrap > .15 * len(cs)
            if flow:
                for c in cs:
                    c.update(ok=False, words=[])
            self.cols[sid] = cs
            self.frames[sid] = dict(F=F, vert=vert, items=fr, flow=flow, tail=bool(core) and core[-1].atoms[-1].kind == "br", n=len(core))
            self._memo[sid] = (key, cs, ov, self.frames[sid])

    @staticmethod
    def _words(line, base):
        ws, cur = [], None
        for t, p in zip(line["its"], line["pos"]):
            if not t.ch.strip():
                cur = None
                continue
            key = (round(t.size, 3), round(t.bs, 3))
            if cur is None or cur["key"] != key:
                cur = dict(key=key, start=p, end=p + t.w, idx=[], its=[], size=t.size, shift=t.bs)
                ws.append(cur)
            k = t.pi - base
            cur["idx"] += list(range(k, k + len(t.ch)))
            cur["its"].append(t)
            cur["end"] = p + t.w
        for w in ws:
            w["text"] = "".join(t.ch for t in w["its"])
        return ws

    def col(self, sid, para, edit=True):
        try:
            c = self.cols[sid][para]
        except (KeyError, IndexError):
            raise IdmlError("行がない")
        if edit and not c["ok"]:
            raise IdmlError("この行は折り返しか特別な部品があり、位置の編集はできない。段落として直す")
        return c

    # ------------------------------------------------ 語を1字ずつの形で扱う
    def _chars(self, sid, c, w):
        at = [a for a in self.d.story(sid).paragraphs()[c["para"]].atoms if a.kind == "char"]
        return [[at[k].ch, at[k].csr, {}, c["chars"][k][1]] for k in w["idx"]]

    @staticmethod
    def _width(chars):
        cs = []
        for ch, _, ov, a in chars:
            a = dict(a)
            for k in ("PointSize", "BaselineShift"):
                if k in ov and (ov[k] is not None or k != "PointSize"):
                    a[k] = float(ov[k] or 0)
            cs.append((ch, a))
        its = kumi.items(dict(chars=cs), 0, True)
        return kumi.measure(its, 0, len(its), False)[0] if its else 0

    def _model(self, sid, c):
        out = []
        for w in c["words"]:
            out.append(dict(start=w["start"], end=w["end"], chars=self._chars(sid, c, w), last=w["its"][-1],
                            first=w["its"][0]))
        return out

    def _write(self, sid, c, ws, size=None, touched=None):
        """行を語の並びから書き直す。離れた語は位置を守り、重なる語は後ろへ送る。"""
        st = self.d.story(sid)
        _, tops = st._isolate(c["para"])
        psr0, S, lead = tops[0], size or c["size"], c["lead"]
        grow = (S - c["size"]) / 2                             # 行が太くなっても、行の中心を動かさない
        prev_c = self.cols[sid][c["para"] - 1] if c["para"] else None
        if abs(grow) < 1e-6 or prev_c is None or not prev_c["ok"] or prev_c["lead"] < grow or lead + grow < 0:
            grow = 0
        lead += grow
        has_br = any(a.kind == "br" for a in st.paragraphs()[c["para"]].atoms)
        ind1 = _sib_indent(psr0)
        ind2, ind3 = ind1 + "\t", ind1 + "\t\t"
        psr = ET.Element("ParagraphStyleRange", dict(psr0.attrib))
        pr = psr0.find("Properties")
        if pr is not None:
            psr.append(copy.deepcopy(pr))

        def csr(text, tpl, ov, br=False):
            e = ET.SubElement(psr, "CharacterStyleRange",
                              dict(tpl.attrib) if tpl is not None else {"AppliedCharacterStyle": NOSTYLE})
            p = tpl.find("Properties") if tpl is not None else None
            if p is not None:
                e.append(copy.deepcopy(p))
            if br:
                ET.SubElement(e, "Br")
            else:
                ET.SubElement(e, "Content").text = text
            _fix_tails(e, ind3)
            if e.find("Properties") is not None:
                _fix_tails(e.find("Properties"), ind3 + "\t")
            _set_props(e, dict(ov, Leading=_n(lead)))

        def space(gap):
            """gap(pt) ちょうどの空き。全角空白と、最後の1つの字送りで作る（書体の空白幅に左右されない）。"""
            n = max(1, int((gap + 1e-6) // S))
            rest = gap - n * S
            if n > 1:
                csr("　" * (n - 1), None, {"PointSize": _n(S)})
            tr = round(rest / S * 1000)
            csr("　", None, {"PointSize": _n(S), **({"Tracking": _n(tr)} if tr else {})})

        ws = [w for w in ws if w["chars"]]
        order = sorted(range(len(ws)), key=lambda k: ws[k]["start"])
        y, prev = self._indent(c), None                        # 字下げは段落の側にあるので、空白に数えない
        for k in order:
            w = ws[k]
            if w["start"] < y - 0.05 and prev is None:
                w["start"] = y
            wd = self._width(w["chars"])
            gap = w["start"] - y
            joined = prev is not None and w.get("join")
            if joined:
                gap = 0
            if gap > 0.05:
                space(gap)
                y = w["start"]
            groups = []
            for ch, tpl, ov, _ in w["chars"]:
                if groups and groups[-1][1] is tpl and (groups[-1][2] is ov or groups[-1][2] == ov and not ov.get("RubyString")):
                    groups[-1][0] += ch
                else:
                    groups.append([ch, tpl, ov])
            for t, tpl, ov in groups:
                csr(t, tpl, ov)
            y += wd
            prev = w
        if ws and c["line"] and c["line"]["its"] and c["attr"].get("Justification") in NOT_HEAD:      # 末尾・中央そろえの行は、後ろの空きも残す（無くすと行ごとずれる）
            edge = c["line"]["pos"][-1] + c["line"]["its"][-1].w
            if edge - y > .05:
                space(edge - y)
        big = max((float(o.get("PointSize") or a.get("PointSize", 12)) for w in ws for _, _, o, a in w["chars"]), default=0)
        if big < S - 0.01 and not any((e.findtext("Content") or "").strip() == "" and e.find("Content") is not None
                                      for e in psr.iter("CharacterStyleRange")) and ws:
            csr("　", None, {"PointSize": _n(S), "Tracking": "-1000"})     # 行の幅を保つための、幅0の空白
        if has_br or not ws:                                   # 空の行は、段落の終わりだけで表す
            csr("", None, {"PointSize": _n(S)}, br=True)
        _fix_tails(psr, ind2)
        psr0.addprevious(psr)
        psr.tail = ind1
        for t in tops:
            _remove(t)
        self.d.touch(st.part)
        if grow:
            self._set_lead(sid, c["para"] - 1, prev_c["lead"] - grow)
        if y > self._length(sid, c) + 0.5:
            raise IdmlError("文字が枠の長さを %.1fpt 超える" % (y - self._length(sid, c)))

    @staticmethod
    def _indent(c):
        if c["line"] and c["line"]["pos"]:
            return c["line"]["pos"][0]
        return (c["attr"].get("LeftIndent", 0) or 0) + (c["attr"].get("FirstLineIndent", 0) or 0)

    def _length(self, sid, c):
        f = c["line"]["f"] if c["line"] and c["line"]["f"] is not None else 0
        return self.frames[sid]["F"][f][1]

    def _mark_joins(self, c, ws):
        """もともと空白なしで続いていた語は、続いたままにする。"""
        for k in range(1, len(ws)):
            a, b = c["words"][k - 1], c["words"][k]
            g = kumi.glue(a["its"][-1], b["its"][0])[0]
            ws[k]["join"] = abs(b["start"] - a["end"] - g) < 0.05

    # ------------------------------------------------ 語の操作
    def op_word_text(self, sid, para, word, text):
        """語の文字を変える。変えない字の書式と注番号は残る。"""
        c = self.col(sid, para)
        ws = self._model(sid, c)
        self._mark_joins(c, ws)
        w = _pick(ws, word)
        old = c["words"][word]["text"]
        text = re.sub(r"[\r\n\t]", "", text)
        if not text.strip():
            return self.op_word_delete(sid, para, word)
        o, n = w["chars"], text
        i = 0
        while i < min(len(o), len(n)) and o[i][0] == n[i]:
            i += 1
        j = 0
        while j < min(len(o), len(n)) - i and o[-1 - j][0] == n[-1 - j]:
            j += 1
        mid, gone = n[i:len(n) - j], o[i:len(o) - j]
        inside = i > 0 and j > 0 and o[i - 1][1] is o[len(o) - j][1] if (i > 0 and j > 0) else False
        new = []
        for k, ch in enumerate(mid):
            src = gone[k] if k < len(gone) else (new[-1] if new else (o[i - 1] if i else o[0]))
            same = k < len(gone)
            ov = dict(src[2])
            if src[1] is not None and src[1].get("RubyFlag", "0") != "0" and not same and not inside:
                ov.update(RubyFlag=None, RubyString=None, RubyXOffset=None, RubyYOffset=None)
            new.append([ch, src[1], ov, src[3]])
        w["chars"] = o[:i] + new + (o[len(o) - j:] if j else [])
        self._write(sid, c, ws)
        return "「%s」→「%s」" % (old, text)

    def op_word_move(self, sid, para, word, start, carry=True):
        """語を行の中で動かす（start は行の頭からの pt）。carry なら、語を囲む囲み・網も一緒に動く。"""
        c = self.col(sid, para)
        ws = self._model(sid, c)
        self._mark_joins(c, ws)
        w = _pick(ws, word)
        k = ws.index(w)
        if k + 1 < len(ws):
            ws[k + 1]["join"] = False
        w["join"] = False
        wd, was = w["end"] - w["start"], w["start"]
        box = self._carried({(sid, int(para), k)}) if carry else []
        w["start"] = max(self._indent(c), float(start))
        for a in ws:
            if a is not w and not (a["end"] <= w["start"] + .01 or a["start"] >= w["start"] + wd - .01):
                raise IdmlError("ほかの語と重なる")
        self._write(sid, c, ws)
        self._push(sid, c, 0, w["start"] - was, box)
        self.want.append((sid, int(para), w["start"] + .1))
        return "「%s」を %.1fpt の位置へ" % (c["words"][word]["text"], w["start"])

    def op_word_format(self, sid, para, word, size=None, shift=None, color=None):
        """語の大きさ(pt)、左右ずらし(pt)、色（ファイルにある色の名前。例 Color/Black）。"""
        if color is not None and color not in self.doc.colors:
            raise IdmlError("色 %s はこのファイルにない" % color)
        c = self.col(sid, para)
        ws = self._model(sid, c)
        self._mark_joins(c, ws)
        w = _pick(ws, word)
        for ch in w["chars"]:
            if size is not None:
                if not 3 <= float(size) <= 72:
                    raise IdmlError("大きさは 3〜72pt")
                ch[2]["PointSize"] = _n(size)
            if shift is not None:
                ch[2]["BaselineShift"] = _n(shift)
            if color is not None:
                ch[2]["FillColor"] = color
        S = max([c["size"]] + ([float(size)] if size else []))
        self._write(sid, c, ws, S)
        return "「%s」%s%s%s" % (c["words"][word]["text"], " 大きさ%s" % size if size is not None else "",
                              " ずらし%s" % shift if shift is not None else "",
                              " 色 %s" % color.split("/")[-1] if color else "")

    def op_word_note(self, sid, para, word, note, char=0, dx=None, dy=None):
        """注番号（ルビ）を付ける・変える・外す（空文字）。char は語の何字目か。"""
        c = self.col(sid, para)
        ws = self._model(sid, c)
        self._mark_joins(c, ws)
        w = _pick(ws, word)
        if not 0 <= int(char) < len(w["chars"]):
            raise IdmlError("その字がない")
        ch = w["chars"][int(char)]
        if ch[1] is not None and ch[1].get("RubyFlag", "0") != "0":
            for o in w["chars"]:                      # 同じ範囲の字のルビをまとめて置きかえる
                if o[1] is ch[1] and o is not ch:
                    o[2].update(RubyFlag=None, RubyString=None, RubyXOffset=None, RubyYOffset=None)
        if note:
            ch[2].update(RubyFlag="1", RubyString=str(note))
            for k, v in (("RubyXOffset", dx), ("RubyYOffset", dy)):
                if v is not None:
                    ch[2][k] = _n(v)
        else:
            ch[2].update(RubyFlag=None, RubyString=None, RubyXOffset=None, RubyYOffset=None)
        self._write(sid, c, ws)
        return "「%s」の注番号を%s" % (c["words"][word]["text"], "「%s」に" % note if note else "外す")

    def op_word_delete(self, sid, para, word):
        c = self.col(sid, para)
        ws = self._model(sid, c)
        self._mark_joins(c, ws)
        w = _pick(ws, word)
        k = ws.index(w)
        if k + 1 < len(ws):
            ws[k + 1]["join"] = False
        ws.remove(w)
        self._write(sid, c, ws)
        return "「%s」を消す" % c["words"][word]["text"]

    def op_word_add(self, sid, para, start, text, size=8, shift=0, note=None):
        """行の中の空いた所に語を足す。"""
        c = self.col(sid, para)
        self._add(sid, c, start, self._plain(c, text, size, shift, note), size)
        return "「%s」を足す" % re.sub(r"[\r\n\t]", "", text)

    @staticmethod
    def _plain(c, text, size, shift=0, note=None):
        """行の書式で、新しい字の並びを作る。"""
        text = re.sub(r"[\r\n\t]", "", text)
        if not text.strip():
            raise IdmlError("文字がない")
        a = dict(c["br"], PointSize=float(size), BaselineShift=float(shift))
        for k in ("_ruby", "RubyFlag", "RubyString"):
            a.pop(k, None)
        ov = {"PointSize": _n(size), "BaselineShift": _n(shift) if float(shift) else None}
        chars = [[ch, None, dict(ov), a] for ch in text]
        if note:
            chars[0][2].update(RubyFlag="1", RubyString=str(note))
        return chars

    def _add(self, sid, c, start, chars, size):
        ws = self._model(sid, c)
        self._mark_joins(c, ws)
        w = dict(start=max(0.0, float(start)), chars=chars)
        end = w["start"] + self._width(w["chars"])
        for o in ws:
            if not (o["end"] <= w["start"] + .01 or o["start"] >= end - .01):
                raise IdmlError("ほかの語と重なる")
        for o in ws:
            if o["start"] >= end - .01:
                o["join"] = False
                break
        ws.append(w)
        self._write(sid, c, ws, max(c["size"], float(size)))

    # ------------------------------------------------ 行の操作
    def _set_lead(self, sid, para, v):
        if v < 0:
            raise IdmlError("となりの行を越えて動かせない")
        st = self.d.story(sid)
        _, tops = st._isolate(para)
        for t in tops:
            for e in t.findall("CharacterStyleRange"):
                _set_props(e, {"Leading": _n(v)})
        self.d.touch(st.part)

    def op_col_move(self, sid, para, d, carry=True):
        """行を左(+)右(-)へ動かす。前後の行は動かない。carry なら、囲み・網も一緒に動く。"""
        c = self.col(sid, para)
        d = float(d)
        box = self._carried({(sid, int(para), k) for k in range(len(c["words"]))}) if carry and c["words"] else []
        self._shift_cols(sid, [int(para)], d)
        self._push(sid, c, -d, 0, box)
        return "行「%s」を %.1fpt 動かす" % (_head(c), d)

    def op_col_add(self, sid, para, d, size=10.5):
        """para の行から左へ d(pt) の所に、空の行を足す。"""
        c = self.col(sid, para, edit=False)
        d = float(d)
        last = para + 1 >= len(self.cols[sid])
        st = self.d.story(sid)
        style = st.paragraphs()[para].style
        st.insert_paragraph(para + 1, [("", {"PointSize": _n(size)})], style)
        if last:                                               # 末尾の空の行にも段落の終わりを付ける
            e = [x for x in st.el.iter("CharacterStyleRange")][-1]
            ET.SubElement(e, "Br")
        self._set_lead(sid, para, d)
        self._set_lead(sid, para + 1, c["lead"] if last else c["lead"] - d)
        return "行を足す"

    def op_col_delete(self, sid, para):
        """行を消す。ほかの行は動かない。"""
        c = self.col(sid, para)
        if para == 0 or len(self.cols[sid]) == 1:
            self._write(sid, c, [])
        else:
            p = self.cols[sid][para - 1]
            self.d.story(sid).delete_paragraph(para)
            self._set_lead(sid, para - 1, p["lead"] + c["lead"])
        return "行「%s」を消す" % _head(c)

    def op_put(self, sid, x, start, text, size=8, note=None):
        """枠の中の好きな位置に語を置く。x は右端からの距離（行の中心）。近い行があればそこへ、なければ行を作る。"""
        self._put(sid, float(x), start, float(size), lambda c: self._plain(c, text, size, 0, note))
        return "「%s」を足す" % re.sub(r"[\r\n\t]", "", text)

    def _put(self, sid, x, start, size, make, tol=2.0):
        """make(行) が作る字の並びを置き、置いた行の番号を返す。"""
        fr = self.frames[sid]
        if fr["flow"] or fr["items"][0][1]["cols"] != 1:
            raise IdmlError("流れる本文には、位置を決めて置けない。段落として足す")
        if not self.cols[sid]:                                 # 空の枠：はじめの行を作る
            st = self.d.story(sid)
            st.insert_paragraph(0, [("", {"PointSize": _n(size)})], self._usual_style())
            ET.SubElement([e for e in st.el.iter("CharacterStyleRange")][-1], "Br")
            self._settle()
        cs = [c for c in self.cols[sid] if c["line"] is not None and c["line"]["f"] is not None]
        near = min(cs, key=lambda c: abs(c["line"]["y"] + c["size"] / 2 - x), default=None)
        if near is not None and abs(near["line"]["y"] + near["size"] / 2 - x) <= tol and near["ok"]:
            try:
                self._add(sid, near, start, make(near), size)
                return near["para"]
            except IdmlError as e:
                if "重なる" not in str(e):
                    raise
        if near is None:
            raise IdmlError("本文の枠に行がない")
        top = x - size / 2
        prev = [c for c in cs if c["line"]["y"] <= top + 1e-6]
        if not prev:
            raise IdmlError("いちばん右の行より右には置けない。本文の枠を右へ広げる")
        p = prev[-1]
        self.op_col_add(sid, p["para"], top - p["line"]["y"], size)
        self._settle()
        self.want = [(s, q + (s == sid and q > p["para"]), y) for s, q, y in self.want]     # 後ろの行の番号がずれる
        self._add(sid, self.col(sid, p["para"] + 1), start, make(self.col(sid, p["para"] + 1)), size)
        return p["para"] + 1

    # ------------------------------------------------ 枠・写真・囲み
    def _photo(self, sid):
        n, e = self.d.item(sid)
        g = next((x for x in e if x.tag in ("PDF", "Image", "EPS")), None)
        if g is None:
            raise IdmlError("写真の枠でない")
        return n, e, g

    def op_item_move(self, id, dx, dy):
        self.d.move_item(id, float(dx), float(dy))
        return "枠を動かす（%.1f, %.1f）" % (float(dx), float(dy))

    def op_item_resize(self, id, left=0, top=0, right=0, bottom=0):
        self.d.resize_item(id, float(left), float(top), float(right), float(bottom))
        return "枠の大きさを変える"

    def op_item_delete(self, id):
        n, e = self.d.item(id)
        if e.tag == "TextFrame":
            return self.op_frame_delete(id)
        _remove(e)
        self.d.touch(n)
        return "枠を消す"

    def _new_ids(self, e):
        for x in e.iter():
            if isinstance(x.tag, str) and x.get("Self"):
                x.set("Self", self._next_id())

    def _page(self, page):
        """頁の部品名・要素・見開きの座標での左上。"""
        k = -1
        for n in self._spread_parts():
            sp = self.d.tree(n).getroot().find("Spread")
            for p in sp.findall("Page"):
                k += 1
                if k == int(page):
                    v = [float(q) for q in p.get("ItemTransform").split()]
                    y0, x0 = [float(q) for q in p.get("GeometricBounds").split()[:2]]
                    return n, sp, v[4] + x0, v[5] + y0
        raise IdmlError("頁がない")

    def _spread_parts(self):
        dm = self.d.tree("designmap.xml").getroot()
        return [e.get("src") for e in dm if isinstance(e.tag, str) and e.tag.endswith("}Spread")]

    def _template(self, photo):
        for n in self._spread_parts():
            for e in self.d.tree(n).getroot().iter("Rectangle"):
                g = any(c.tag in ("PDF", "Image", "EPS") for c in e)
                if g == photo and (photo or float(e.get("StrokeWeight") or 0) > 0):
                    return e
        if photo and getattr(self, "_photo_tpl", None) is not None:
            return self._photo_tpl
        if not photo and getattr(self, "_box_tpl", None) is not None:
            return self._box_tpl
        raise IdmlError("手本になる%sがこのファイルにない" % ("写真の枠" if photo else "囲み"))

    def _add_rect(self, page, rect, photo):
        """rect は頁の座標（左, 上, 右, 下）。手本の枠を写して作る。"""
        n, sp, px, py = self._page(page)
        e = copy.deepcopy(self._template(photo))
        self._new_ids(e)
        ind = _sib_indent(sp[-1])
        sp[-1].tail, tail = ind, sp[-1].tail
        sp.append(e)
        e.tail = tail
        L, T, R, B = self.d.item_bounds(e.get("Self"))
        l, t, r, b = [float(v) for v in rect]
        self.d.touch(n)
        # いったん左上を合わせ、それから大きさを変える
        self.d.move_item(e.get("Self"), l + px - L, t + py - T)
        self.d.resize_item(e.get("Self"), 0, 0, (r - l) - (R - L), (b - t) - (B - T))
        return n, sp, e

    def op_box_add(self, page, rect):
        _, _, e = self._add_rect(page, rect, False)
        return "囲みを足す"

    def op_shade_add(self, page, rect, tint=20):
        """文字の後ろに網（うすい灰色）を敷く。"""
        n, sp, e = self._add_rect(page, rect, False)
        e.set("StrokeWeight", "0")
        e.set("StrokeColor", "Swatch/None")
        e.set("FillColor", "Color/Black")
        e.set("FillTint", _n(tint))
        tf = sp.find("TextFrame")
        if tf is not None:
            _remove(e)
            tf.addprevious(e)
            e.tail = _sib_indent(tf)
        return "網を敷く"

    def op_photo_replace(self, id, data, name=""):
        """写真を差し替える。data は jpg / png / pdf の中身（bytes か base64）。枠の中に全体を入れる。"""
        raw = base64.b64decode(data) if isinstance(data, str) else data
        n, e, g = self._photo(id)
        if g.tag != "PDF":
            raise IdmlError("この写真の形の差し替えは未対応（%s）" % g.tag)
        _, pts = self.d._geom(e)
        P = [tuple(map(float, p.get("Anchor").split())) for p in pts]
        x0, y0 = min(p[0] for p in P), min(p[1] for p in P)
        w, h = max(p[0] for p in P) - x0, max(p[1] for p in P) - y0
        out, pw, ph = shashin.to_pdf(raw, w, h)
        s = min(w / pw, h / ph)
        c = g.find("Properties/Contents")
        wrap = len(((c.text or "")[:400]).split("\n")[0]) if "\n" in (c.text or "")[:400] else 0
        b = base64.b64encode(out).decode()
        c.text = ET.CDATA("\n".join(b[i:i + wrap] for i in range(0, len(b), wrap)) if wrap else b)
        gb = g.find("Properties/GraphicBounds")
        for k, v in (("Left", 0), ("Top", 0), ("Right", pw), ("Bottom", ph)):
            gb.set(k, _n(v))
        m = g.find("MetadataPacketPreference")
        if m is not None:
            _remove(m)
        a = g.find("PDFAttribute")
        if a is not None:
            a.set("PageNumber", "1")
        g.set("ItemTransform", " ".join(_n(v) for v in (s, 0, 0, s, x0 + (w - pw * s) / 2, y0 + (h - ph * s) / 2)))
        self.d.touch(n)
        return "写真を差し替える" + ("（%s）" % name if name else "")

    def op_photo_add(self, page, rect, data, name=""):
        _, _, e = self._add_rect(page, rect, True)
        self.op_photo_replace(e.get("Self"), data)
        return "写真を足す" + ("（%s）" % name if name else "")

    def op_photo_fit(self, id, scale=1, dx=0, dy=0):
        """枠はそのまま、中の写真だけを拡大・縮小、移動する（枠の向きの pt）。"""
        n, e, g = self._photo(id)
        _, pts = self.d._geom(e)
        P = [tuple(map(float, p.get("Anchor").split())) for p in pts]
        cx, cy = (min(p[0] for p in P) + max(p[0] for p in P)) / 2, (min(p[1] for p in P) + max(p[1] for p in P)) / 2
        a, b, c, d, x, y = [float(v) for v in g.get("ItemTransform").split()]
        s = float(scale)
        if not 0.05 < s < 20:
            raise IdmlError("倍率が範囲の外")
        g.set("ItemTransform", " ".join(_n(v) for v in (a * s, b * s, c * s, d * s, cx + (x - cx) * s + float(dx),
                                                        cy + (y - cy) * s + float(dy))))
        self.d.touch(n)
        return "写真の見せ方を変える"

    def op_page_clear(self, page):
        """頁の写真・囲みと本文を空にする（新しい頁を組む下地）。"""
        for photo, k in ((True, "_photo_tpl"), (False, "_box_tpl")):
            try:
                setattr(self, k, copy.deepcopy(self._template(photo)))
            except IdmlError:                                  # 手本がなければ、そのまま
                pass
        pg = self.doc.pages[int(page)]
        for it in pg["items"]:
            if it["master"]:
                continue
            if it["tag"] == "EndnoteTextFrame" or it["story"] and len(self.frames[it["story"]]["items"]) > 1:
                raise IdmlError("ほかの頁とつながった本文があるので、白紙にできない")
            if it["tag"] == "TextFrame":
                st = self.d.story(it["story"])
                if not self.cols.get(it["story"]):
                    continue
                while len(st.paragraphs()) > 1:
                    st.delete_paragraph(len(st.paragraphs()) - 1)
                c = self.cols[it["story"]][0]
                c = dict(c, size=10.5, lead=21.5)
                self._write(it["story"], c, [])
            else:
                try:
                    n, e = self.d.item(it["id"])
                except IdmlError:
                    continue                                   # 同じグループと一緒に消えた
                while e.getparent().tag != "Spread":
                    e = e.getparent()
                _remove(e)
                self.d.touch(n)
        return "頁を白紙にする"


def _words_all(self):
    """頁(1から)・行・語の一覧。"""
    for sid, cs in self.cols.items():
        for c in cs:
            for k, w in enumerate(c["words"]):
                yield dict(page=self.frames[sid]["F"][c["line"]["f"]][0][0] + 1, sid=sid, para=c["para"], word=k, text=w["text"],
                           start=w["start"], size=w["size"], note=" ".join(x.ruby for x in w["its"] if x.ruby))


def _run_plan(self, x):
    """案を1つ行う。語は文字で探し、1つに決まらなければ止める。"""
    a = dict(x["args"])
    if x.get("at"):
        q = x["at"]
        hit = [w for w in self.words() if w["text"] == q["text"] and q.get("page") in (None, w["page"])]
        n = q.get("nth")
        if not hit or (n is None and len(hit) > 1) or (n is not None and not 1 <= n <= len(hit)):
            raise IdmlError("「%s」が %d か所あり、1つに決まらない" % (q["text"], len(hit)))
        h = hit[(n or 1) - 1]
        a.update(sid=h["sid"], para=h["para"])
        if x["op"].startswith("word.") and x["op"] != "word.add":
            a["word"] = h["word"]
    return self.run(x["op"], **a)


Shimen.words, Shimen.run_plan = _words_all, _run_plan


def check_plan(plan):
    """外から来た案の形を確かめ、画面に出す説明を付ける。"""
    if not isinstance(plan, list) or len(plan) > 2000:
        raise IdmlError("案の形が違う")
    out = []
    for x in plan:
        if not isinstance(x, dict) or x.get("op") not in OPS or not isinstance(x.get("args", {}), dict):
            raise IdmlError("案の中に知らない操作がある: %s" % (x.get("op") if isinstance(x, dict) else x))
        at = x.get("at")
        if at is not None and not (isinstance(at, dict) and isinstance(at.get("text"), str)):
            raise IdmlError("案の at の形が違う")
        a = {k: v for k, v in x.get("args", {}).items() if k != "data"}
        out.append(dict(op=x["op"], at=at, args=x.get("args", {}), why=str(x.get("why", "")),
                        show="%s%s %s" % ("%s頁「%s」 " % (at.get("page", "?"), at["text"]) if at else "", x["op"],
                                          "、".join("%s=%s" % i for i in a.items()))))
    return out


OPS = {k[3:].replace("_", ".", 1): getattr(Shimen, k) for k in dir(Shimen) if k.startswith("op_")}


def _pick(ws, k):
    if not 0 <= int(k) < len(ws):
        raise IdmlError("語がない")
    return ws[int(k)]


def _head(c):
    return "".join(w["text"] for w in c["words"])[:12]
