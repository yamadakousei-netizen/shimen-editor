# -*- coding: utf-8 -*-
"""danraku.py  段落の操作（折り返して流れる本文を直す・足す・消す・入れかえる）と、文字の枠の追加・削除。Shimen に混ぜて使う。

流れる本文では字の位置を決めず、段落の中身だけを変える。行の折り返しは InDesign が決め直す（画面の折り返しは見込み）。
"""
import collections
import copy
import difflib

from lxml import etree as ET

from idml_core import IdmlError, OBJ, PKG, _fix_tails, _put, _remove, _set_props, _sib_indent
from peiji import _n

NOSTYLE = "CharacterStyle/$ID/[No character style]"


class Danraku:
    def _para(self, sid, para):
        if sid not in self.cols:
            raise IdmlError("本文がない")
        st, para = self.d.story(sid), int(para)
        ps = st.paragraphs()
        if not 0 <= para < len(ps):
            raise IdmlError("段落がない")
        return st, ps, para

    def _want_par(self, sid, para):
        self.want_ids.append((sid, para))

    # ------------------------------------------------ 段落
    def op_para_text(self, sid, para, text):
        """段落の文字を直す。変えない字の書式・ルビ・注は残る。改行を入れると、そこで段落を分ける。"""
        st, ps, para = self._para(sid, para)
        text = text.replace("\r", "")
        old = ps[para].text
        if "\t" not in old:
            text = text.replace("\t", "")
        flat = text.replace("\n", "")
        base = sum(len(p.atoms) for p in ps[:para])
        if old.count(OBJ) != flat.count(OBJ):
            raise IdmlError("注や表の印（%s）は、ここでは足したり消したりできない" % OBJ)
        for tag, a, b, c, d in reversed(difflib.SequenceMatcher(None, old, flat, False).get_opcodes()):
            if tag == "equal":
                continue
            if OBJ in old[a:b] or OBJ in flat[c:d]:
                raise IdmlError("注や表の印（%s）をまたいで直せない。印の前と後を別々に直す" % OBJ)
            if not old and not st.paragraphs()[para].atoms:
                raise IdmlError("この段落には書けない")
            st.replace_range(base + a, base + b, flat[c:d], on_ruby="keep")
        cut = [k - i for i, k in enumerate(k for k, x in enumerate(text) if x == "\n")]
        for k in reversed(cut):
            if base + k < len(st.atoms()):
                self._br_at(st, base + k)
            else:
                st.insert_paragraph(para + 1, "", ps[para].style)
        return "段落「%s」を直す%s" % (_short(flat or old), "（%d つに分ける）" % (len(cut) + 1) if cut else "")

    def op_para_add(self, sid, para, text, before=False, style=None):
        """段落を足す。スタイルは、もとの段落と同じか style。改行ごとに1段落。"""
        if sid not in self.cols:
            raise IdmlError("本文がない")
        st = self.d.story(sid)
        ps = st.paragraphs()
        lines = [x for x in text.replace("\r", "").replace("\t", "").split("\n")]
        while len(lines) > 1 and not lines[-1]:
            lines.pop()
        if not "".join(lines).strip():
            raise IdmlError("文字がない")
        k = 0 if not ps else int(para) + (0 if before else 1)
        sty = style or (ps[int(para)].style if ps else self._usual_style())
        like = [] if style or not ps else self._runs_like(st, int(para), "")      # となりの段落の、直接の書式も合わせる
        for x in reversed(lines):                              # 後ろから入れる（空の行が末尾に来ても数がずれない）
            st.insert_paragraph(k, [(x, like[0][1])] if like else x, sty)
        self._want_par(sid, k)
        return "段落「%s」を足す" % _short(lines[0]) + ("（%d 段落）" % len(lines) if len(lines) > 1 else "")

    def op_para_delete(self, sid, para):
        st, ps, para = self._para(sid, para)
        t = _short(ps[para].text)
        if len(ps) == 1:
            raise IdmlError("最後の1段落は消せない。枠ごと消す")
        st.delete_paragraph(para)
        return "段落「%s」を消す" % t

    def op_para_join(self, sid, para):
        """次の段落とつなぐ。"""
        st, ps, para = self._para(sid, para)
        t = _short(ps[para].text)
        st.merge_with_next(para)
        self._want_par(sid, para)
        return "段落「%s」を次の段落とつなぐ" % t

    def op_para_style(self, sid, para, style):
        st, ps, para = self._para(sid, para)
        st.set_paragraph_style(para, style)
        self._want_par(sid, para)
        return "段落「%s」のスタイルを「%s」に" % (_short(ps[para].text), style)

    def op_para_move(self, sid, para, step):
        """段落を1つ前（-1）か後ろ（1）へ移す。書式・ルビ・注はそのまま付いて行く。"""
        st, ps, para = self._para(sid, para)
        step = 1 if int(step) > 0 else -1
        i = para if step > 0 else para - 1
        if i < 0 or i + 1 >= len(ps):
            raise IdmlError("これより%sには移せない" % ("後ろ" if step > 0 else "前"))
        t = _short(ps[para].text)
        bare = ps[i + 1].atoms[-1].kind != "br"                 # 本文の最後の段落には、終わりの印が無い
        if bare:
            _, q = st._isolate(i + 1)
            c = q[-1].findall("CharacterStyleRange")[-1]
            ET.SubElement(c, "Br")
            _fix_tails(c, c.text if c.text and not c.text.strip() else _sib_indent(c) + "\t")
        _, b = st._isolate(i + 1)
        _, a = st._isolate(i)
        ind, end = _sib_indent(a[0]), st.el[-1].tail
        ref = b[-1]
        for x in a:
            st.el.remove(x)
            ref.addnext(x)
            ref = x
        for x in a + b:
            x.tail = ind
        st.el[-1].tail = end
        if bare:
            last = st.atoms()[-1]
            _remove(last.node)
            st._prune({last.csr})
        self.d.touch(st.part)
        self._want_par(sid, para + step)
        return "段落「%s」を1つ%sへ移す" % (t, "後ろ" if step > 0 else "前")

    def style_names(self):
        """選べる段落スタイル。使っているものを先に、多い順で。"""
        data = self.d.parts["Resources/Styles.xml"]
        if getattr(self, "_sty", (None,))[0] is not data:
            self._sty = (data, [n for n in self.d.styles() if not n.startswith("$ID/[")])
        used = collections.Counter(c["style"] for cs in self.cols.values() for c in cs if c.get("style"))
        return [n for n, _ in used.most_common() if n in self._sty[1]] + [n for n in self._sty[1] if n not in used]

    def _usual_style(self):
        used = collections.Counter(c["style"] for cs in self.cols.values() for c in cs if c.get("style"))
        return used.most_common(1)[0][0] if used else "$ID/NormalParagraphStyle"

    # ------------------------------------------------ 文字の枠
    def op_text_box(self, page, rect, text, size=None, style=None, blank=False):
        """頁の上に、新しい文字の枠を置く。組みの向きは、頁にある本文の枠に合わせる。改行ごとに1段落。blank なら空でもよい。"""
        n, sp, px, py = self._page(page)
        lines = text.replace("\r", "").replace("\t", "").split("\n")
        if not blank and not "".join(lines).strip():
            raise IdmlError("文字がない")
        src = self._frame_like(int(page))
        st0 = self.d.story(src.get("ParentStory"))
        t = copy.deepcopy(self.d.tree(st0.part))
        s = t.getroot().find("Story")
        ind = s.text if s.text and not s.text.strip() else "\n\t\t"
        for x in list(s):
            if x.tag not in ("StoryPreference", "InCopyExportOption"):
                s.remove(x)
        ref = self.d.style_ref("ParagraphStyle", style or st0_style(st0) or self._usual_style())
        for i, line in enumerate(lines):
            p = ET.SubElement(s, "ParagraphStyleRange", {"AppliedParagraphStyle": ref})
            c = ET.SubElement(p, "CharacterStyleRange", {"AppliedCharacterStyle": NOSTYLE})
            if line:
                ET.SubElement(c, "Content").text = line
            if i < len(lines) - 1:
                ET.SubElement(c, "Br")
            _fix_tails(c, ind + "\t\t")
            _fix_tails(p, ind + "\t")
            if size:
                _set_props(c, {"PointSize": _n(size)})
        _fix_tails(s, ind)
        e = copy.deepcopy(src)
        for k in ("PreviousTextFrame", "NextTextFrame"):
            e.set(k, "n")
        if e.get("OverriddenPageItemProps"):
            e.set("OverriddenPageItemProps", "")
        pref = e.find("TextFramePreference")
        if pref is not None and pref.get("TextColumnCount", "1") != "1":
            pref.set("TextColumnCount", "1")
        self._renew([e, s])
        sid = s.get("Self")
        part = "Stories/Story_%s.xml" % sid
        self.d.add_part(part, t, st0.part)
        dm = self.d.tree("designmap.xml").getroot()
        last = [x for x in dm if isinstance(x.tag, str) and x.tag == "{%s}Story" % PKG][-1]
        _put(ET.Element("{%s}Story" % PKG, {"src": part}), last, before=False)
        self._story_list(dm, add=[sid])
        self.d.touch("designmap.xml")
        ind = _sib_indent(sp[-1])
        sp[-1].tail, e.tail = ind, sp[-1].tail
        sp.append(e)
        self.d.touch(n)
        L, T, R, B = self.d.item_bounds(e.get("Self"))
        a, b, c, d = [float(v) for v in rect]
        self.d.move_item(e.get("Self"), a + px - L, b + py - T)
        self.d.resize_item(e.get("Self"), 0, 0, (c - a) - (R - L), (d - b) - (B - T))
        self._settle()
        if self.over.get(sid):
            raise IdmlError("枠が小さくて、文字が入りきらない。もう少し大きくなぞる")
        self.want_ids.append(e.get("Self"))
        return "文字の枠「%s」を足す" % (_short(lines[0]) or "空")

    def _frame_like(self, page):
        """手本にする文字の枠：同じ頁の、つながっていない枠を先に。"""
        best = None
        for n, p in enumerate(self.doc.pages):
            for it in p["items"]:
                if it["tag"] == "TextFrame" and not it["master"] and it["el"].getparent().tag == "Spread":
                    free = it["prev"] in (None, "n") and it["next"] in (None, "n")
                    k = (n != page, not free, -it["w"] * it["h"])
                    if best is None or k < best[0]:
                        best = (k, it["id"])
        if best is None:
            raise IdmlError("手本になる文字の枠がこのファイルにない")
        return self.d.item(best[1])[1]

    def op_frame_delete(self, id):
        """文字の枠を、中の文字ごと消す。"""
        n, e = self.d.item(id)
        if e.tag != "TextFrame" or e.getparent().tag != "Spread":
            raise IdmlError("この枠は消せない")
        try:
            sids = self._texts([e])
        except IdmlError:
            raise IdmlError("ほかの枠とつながった本文か、後注・リンクのある枠は消せない")
        dm = self.d.tree("designmap.xml").getroot()
        t = ""
        for s in sids:
            st = self.d.story(s)
            t = t or _short(st.text)
            _remove(next(x for x in dm if x.get("src") == st.part))
            self.d.remove_part(st.part)
        self._story_list(dm, drop=sids)
        self.d.touch("designmap.xml")
        _remove(e)
        self.d.touch(n)
        return "文字の枠「%s」を消す" % t


def st0_style(st):
    ps = st.paragraphs()
    return collections.Counter(p.style for p in ps).most_common(1)[0][0] if ps else None


def _short(t):
    t = t.replace("\n", "").replace(OBJ, "").strip("　 ")
    return t[:12] + ("…" if len(t) > 12 else "")
