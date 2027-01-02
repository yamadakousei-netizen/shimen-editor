# -*- coding: utf-8 -*-
"""bunshou.py  文章を書く画面（本文をまるごと続けて書く）の受け口。Shimen に混ぜて使う。

画面からは本文の全部の文字が来る。今の本文と比べ、違う所だけを直す。変えていない字の書式・ルビ・注はそのまま残る。
本文の文字は、段落の終わりを改行、注や表の印を OBJ の1字で表す（Story.text と同じ）。
"""
import difflib

from lxml import etree as ET

from chuuki import RUBY, extras
from idml_core import IdmlError, OBJ, _put, _remove

NOSTYLE = "CharacterStyle/$ID/[No character style]"
LABEL = {"obj:Table": "表", "obj:Footnote": "脚注", "pi": "番号"}
BIG = 1500 * 1500                                           # 1字ずつ比べる大きさの上限（字数の積）


def _diff(a, b):
    """違う所の一覧 [(始め, 終わり, 新しい文字)]。a の位置で、前から順に。"""
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    j = 0
    while j < min(len(a), len(b)) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    x, y = a[i:len(a) - j], b[i:len(b) - j]
    if not x or not y:
        return [(i, i + len(x), y)] if x or y else []
    if len(x) * len(y) <= BIG:
        m = difflib.SequenceMatcher(None, x, y, False)
        if m.ratio() < .35 and OBJ not in x:                # ほとんど別の文：まるごと入れかえる
            return [(i, i + len(x), y)]
        return [(i + p, i + q, y[r:s]) for t, p, q, r, s in m.get_opcodes() if t != "equal"]
    p, q = x.splitlines(True), y.splitlines(True)
    if len(p) < 2 and len(q) < 2:
        return [(i, i + len(x), y)]
    at = [0]
    for v in p:
        at.append(at[-1] + len(v))
    out = []
    for t, p1, p2, q1, q2 in difflib.SequenceMatcher(None, p, q, False).get_opcodes():
        if t == "equal":
            continue
        u, v = "".join(p[p1:p2]), "".join(q[q1:q2])
        part = _diff(u, v) if len(u) * len(v) <= BIG else [(0, len(u), v)]
        out += [(i + at[p1] + c, i + at[p1] + d, w) for c, d, w in part]
    return out


class Bunshou:
    def story_view(self, sid):
        """文章を書く画面に渡す形。段落ごとの 文字 t・スタイル s・ルビ r・印の名前 o。"""
        if sid not in self.frames:
            raise IdmlError("本文がない")
        f, cs = self.frames[sid], self.cols[sid]
        if f["n"] == len(cs):                                 # 組んだときに読んだ結果をそのまま使う
            out = [dict(t=c["text"], s=c["style"], r=c["ex"][0], o=[
                "注%d" % self.doc.endn.get(i, 0) if k == "obj:Endnote" else LABEL.get(k, "印") for k, i in c["obj"]], f=self.face_runs(c)) for c in cs]
            tail = f["tail"]
        else:
            ps = self.d.story(sid).paragraphs()
            out = [dict(t=p.text, s=p.style, r=extras(p)[0], o=["印"] * p.text.count(OBJ), f=[]) for p in ps]
            tail = bool(ps) and ps[-1].atoms[-1].kind == "br"
        if not out or tail:
            out.append(dict(t="", s=out[-1]["s"] if out else self._blank_style(self.d.story(sid)), r=[], o=[], f=[]))
        text = "\n".join(p["t"] for p in out)
        size = {n: self.doc.style(self.d.style_ref("ParagraphStyle", n)).get("PointSize", 12) for n in {p["s"] for p in out} if n}
        return dict(sid=sid, paras=out, text=text, size=size, over=self.over.get(sid, 0), flow=f["flow"], vert=f["vert"],
                    grow=self._can_grow(sid))

    def _blank_style(self, st):
        e = st.el.find("ParagraphStyleRange")
        if e is not None:
            n = next((n for n, x in self.d.styles().items() if x.get("Self") == e.get("AppliedParagraphStyle")), None)
            if n:
                return n
        return self._usual_style()

    def op_story_write(self, sid, text, styles=None, merge=False):
        """本文をまるごと text にする。styles は行（改行で分けた段落）ごとの段落スタイル。"""
        if sid not in self.frames:
            raise IdmlError("本文がない")
        st = self.d.story(sid)
        text = text.replace("\r", "")
        old = st.text
        gone = []
        D = _diff(old, text)
        if not st.atoms():
            self._first(st, text)
        else:
            num = {}
            if any(OBJ in old[a:b] for a, b, _ in D):           # 注の印にかかるときだけ、番号を数える
                kind, M = self._marks()
                num = {x["id"]: x["num"] for x in M} if kind == "end" else {}
            for a, b, new in reversed(D):
                gone += self._swap(st, a, b, new, num)
        if st.text != text:
            raise IdmlError("思ったとおりに直せない所がある。少しずつ直す")
        if styles:
            for k, p in enumerate(st.paragraphs()):
                if k < len(styles) and styles[k] and p.style != styles[k]:
                    st.set_paragraph_style(k, styles[k])
        told = ""
        for n in sorted(gone, reverse=True):
            told = "、注 %s を消す" % "・".join(map(str, sorted(gone)))
            if self._list_drop(n):
                told += "（註の一覧からも）"
        self.d.touch(st.part)
        add, cut = sum(len(n) for _, _, n in D), sum(b - a for a, b, _ in D)
        return "文章を書く（＋%d 字 −%d 字%s）" % (add, cut, told)

    # ------------------------------------------------ 1か所ずつ直す
    def _first(self, st, text):
        """まだ1字もない本文に書く。"""
        style = self._blank_style(st)
        like = st.el.find("ParagraphStyleRange/CharacterStyleRange")
        at = {k: v for k, v in like.attrib.items() if k != "AppliedCharacterStyle"} if like is not None else {}
        flat = text.replace("\n", "")
        if flat:
            for e in st.el.findall("ParagraphStyleRange"):
                _remove(e)
            st.insert_paragraph(0, [(flat, at)], style)
        self._breaks(st, 0, text)

    def _breaks(self, st, a, new):
        """改行を抜いて入れた new の、改行の所で段落を分ける。"""
        cut = [k - i for i, k in enumerate(k for k, x in enumerate(new) if x == "\n")]
        for k in reversed(cut):
            if st.atoms():
                self._br_at(st, a + k)
            else:
                self._only_br(st)

    def _swap(self, st, a, b, new, num):
        """a〜b 字目を new に。消えた後注の番号を返す。"""
        at = st.atoms()
        kinds = [x.kind for x in at[a:b]]
        if OBJ in new:
            raise IdmlError("注や表の印は、写したり動かしたりできない")
        if new and "\n" not in new and kinds and set(kinds) == {"char"}:
            st.replace_range(a, b, new, on_ruby="keep")         # 字だけの入れかえ：はじめの字の書式を引き継ぐ
            return []
        gone, i = [], b
        while i > a:
            j = i
            while j > a and kinds[j - 1 - a] == "char":
                j -= 1
            if j < i:
                st.replace_range(j, i, "", on_ruby="keep")
                i = j
                continue
            k = kinds[i - 1 - a]
            if k == "br":
                self._join_at(st, i - 1)
            elif k == "obj:Endnote":
                n = self._drop_mark(st, st.atoms()[i - 1].node)
                if n in num:
                    gone.append(num[n])
            else:
                raise IdmlError("%sは、ここでは消せない" % LABEL.get(k, "この印"))
            i -= 1
        flat = new.replace("\n", "")
        if flat:
            if st.atoms():
                st.replace_range(a, a, flat)
            else:
                self._first(st, flat)
        self._breaks(st, a, new)
        return gone

    def _join_at(self, st, pos):
        """pos 字目の段落の終わりを取る。空の段落は、消すだけにして次の段落のスタイルを守る。"""
        ps, n = st.paragraphs(), 0
        for k, p in enumerate(ps):
            n += len(p.atoms)
            if pos < n:
                break
        if k == len(ps) - 1:
            a = ps[k].atoms[-1]
            if len(st.atoms()) == 1:                           # 空の1行だけになる：書式の入れ物は残す
                _remove(a.node)
            else:
                _remove(a.node)
                st._prune({a.csr})
        elif len(ps[k].atoms) == 1:
            st.delete_paragraph(k)
        else:
            st.merge_with_next(k)

    def _only_br(self, st):
        c = next(st.el.iter("CharacterStyleRange"), None)
        if c is None:
            st.insert_paragraph(0, "", self._usual_style())
            c = next(st.el.iter("CharacterStyleRange"))
        ET.SubElement(c, "Br")

    def _br_at(self, st, pos):
        """pos 字目の前に、段落の終わりを入れる。ルビの範囲には入れない。"""
        at, br = st.atoms(), ET.Element("Br")
        if pos >= len(at):
            a = at[-1]
            n = a.node if a.slot != "tail" else a.node.getparent()
            if a.csr is not None and a.csr.get("RubyFlag", "0") != "0":
                _put(self._br_range(), a.csr, before=False)
            else:
                _put(br, n, before=False)
            return
        a = at[pos]
        if a.kind != "br" and a.csr is not None and a.csr.get("RubyFlag", "0") != "0":
            if pos == 0 or at[pos - 1].csr is not a.csr:
                _put(self._br_range(), a.csr, before=True)
                return
            for k in RUBY:                                     # ルビの付いた字の途中で分けた：ルビは外す
                a.csr.attrib.pop(k, None)
        st.split_paragraph(pos)

    @staticmethod
    def _br_range():
        c = ET.Element("CharacterStyleRange", {"AppliedCharacterStyle": NOSTYLE})
        c.text = "\n\t\t\t\t\t"
        ET.SubElement(c, "Br").tail = "\n\t\t\t\t"
        return c
