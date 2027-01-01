# -*- coding: utf-8 -*-
"""chuuki.py  ルビと注。Shimen に混ぜて使う。

注の印には2通りある。
  後注：InDesign の後注機能の印（番号は自動）。印と、後注の本文の中の範囲（EndnoteRange）が対になる。
  番号：字にルビとして付けた数字（番号は手打ち）。後注の機能を使っていないファイルではこちら。
註の一覧（「1　…」「01…」と番号を手で打った段落の並び）があれば、注を足す・消すときに一緒に直す。
"""
import copy
import re
import unicodedata

from lxml import etree as ET

from idml_core import IdmlError, OBJ, PROP_TYPES, _fix_tails, _kids, _put, _remove, _sib_indent

NOSTYLE = "CharacterStyle/$ID/[No character style]"
RUBY = ("RubyFlag", "RubyString", "RubyType")
HEAD = re.compile(r"^([\s　]*)([0-9０-９]{1,3})(?![0-9０-９年月日])([　\s]*)")
FEFF = "\ufeff"


def _int(t):
    return int(unicodedata.normalize("NFKC", t))


def _like(n, old, pad=0):
    """番号 n を、もとの番号の書き方（全角）と桁（pad）にそろえる。"""
    s = str(n).zfill(pad)
    return s.translate(str.maketrans("0123456789", "０１２３４５６７８９")) if old and old[0] in "０１２３４５６７８９" else s


def is_num(r):
    return bool(r) and r.isascii() and r.isdigit()


def look(c):
    """ルビを除いた書式。これが同じなら、分かれていても同じ書式とみなす。"""
    if c is None:
        return None
    pr = c.find("Properties")
    return ({k: v for k, v in c.attrib.items() if k not in RUBY},
            sorted((x.tag, x.text) for x in pr) if pr is not None else [])


def join_runs(st, start, end):
    """本文の start〜end 字目が、同じ書式の別々の範囲に分かれていたら、1つにまとめる。"""
    cs = []
    for a in st.atoms()[start:end]:
        if a.csr not in cs:
            cs.append(a.csr)
    a = cs[0]
    for b in cs[1:]:
        if a.getnext() is not b or look(a) != look(b) or a.get("RubyFlag") != b.get("RubyFlag"):
            raise IdmlError("書式の違う字にまたがっては付けられない")
        ind = a.text
        for x in _kids(b):
            last = _kids(a)[-1]
            if last.tag == x.tag == "Content" and not len(last) and not len(x):
                last.text = (last.text or "") + (x.text or "")
            else:
                a.append(x)
        _fix_tails(a, ind)
        _remove(b)


def extras(p):
    """段落の中のルビ [[始め, 終わり, 読み]] と、後注の印 [[位置, 印]]。"""
    rb, en, i = [], [], 0
    at = [a for a in p.atoms if a.kind != "br"]
    while i < len(at):
        a, j = at[i], i + 1
        if a.kind == "obj:Endnote":
            en.append([i, a.node.get("Self")])
        elif a.csr is not None and a.csr.get("RubyFlag") == "1" and a.csr.get("RubyString"):
            while j < len(at) and at[j].csr is a.csr:
                j += 1
            rb.append([i, j, a.csr.get("RubyString")])
        i = j
    return rb, en


def _pad(olds):
    """「01」のように 0 を付ける形なら、その桁の数。"""
    return max((len(x) for x in olds if unicodedata.normalize("NFKC", x).startswith("0")), default=0)


class Chuuki:
    # ------------------------------------------------ ルビ
    def op_para_ruby(self, sid, para, start, end, ruby):
        """段落の start〜end 字目にルビを付ける・変える。ruby が空なら外す。"""
        st, ps, para = self._para(sid, para)
        start, end, ruby = int(start), int(end), (ruby or "").strip()
        at = [a for a in ps[para].atoms if a.kind != "br"]
        if not 0 <= start < end <= len(at):
            raise IdmlError("ルビを付ける字を選ぶ")
        if any(a.kind != "char" for a in at[start:end]):
            raise IdmlError("注や表の印には、ルビを付けられない")
        for s, e, r in extras(ps[para])[0]:
            if s < end and start < e and not (start <= s and e <= end):
                if start >= s and end <= e:                    # ルビの付いた字の一部を選んだ：その範囲ごと直す
                    start, end = s, e
                else:
                    raise IdmlError("「%s」にはルビ「%s」が付いている。その範囲ごと選ぶ" % (ps[para].text[s:e], r))
        base = sum(len(p.atoms) for p in ps[:para])
        word = ps[para].text[start:end]
        had = {a.csr for a in at[start:end] if a.csr.get("RubyFlag") == "1"}
        if not ruby:
            if not had:
                raise IdmlError("ルビが付いていない")
            for c in had:
                for k in RUBY:
                    c.attrib.pop(k, None)
        else:
            for c in had:
                for k in RUBY:
                    c.attrib.pop(k, None)
            join_runs(st, base + start, base + end)
            c = st._isolate_chars(base + start, base + end)
            c.set("RubyFlag", "1")
            c.set("RubyString", ruby)
            if end - start > 1:                                # 空白で区切ってあれば1字ずつ、なければ全体に
                c.set("RubyType", "PerCharacterRuby" if len(ruby.split()) == end - start else "GroupRuby")
        self.d.touch(st.part)
        self._want_par(sid, para)
        return "「%s」%s" % (word, "にルビ「%s」" % ruby if ruby else "のルビを外す")

    def op_word_ruby(self, sid, para, word, start, end, ruby):
        """1行ずつ置いた誌面の語の、start〜end 字目にルビを付ける。空なら外す。"""
        c = self.col(sid, int(para))
        ws = self._model(sid, c)
        self._mark_joins(c, ws)
        if not 0 <= int(word) < len(ws):
            raise IdmlError("語がない")
        ch, start, end, ruby = ws[int(word)]["chars"], int(start), int(end), (ruby or "").strip()
        if not 0 <= start < end <= len(ch):
            raise IdmlError("ルビを付ける字を選ぶ")
        run = ch[start:end]
        for q in run:
            if q[1] is not None and q[1].get("RubyFlag", "0") != "0" and any(o[1] is q[1] and o not in run for o in ch):
                raise IdmlError("ルビの付いた字の一部だけは直せない。その範囲ごと選ぶ")
        if ruby and any(look(q[1]) != look(run[0][1]) for q in run):
            raise IdmlError("書式の違う字にまたがっては付けられない")
        ov = dict(run[0][2])
        ov.update(dict(RubyFlag="1", RubyString=ruby, RubyType="GroupRuby" if end - start > 1 else None) if ruby else dict.fromkeys(RUBY))
        for q in run:
            q[1] = run[0][1] if ruby else q[1]
            q[2] = ov if ruby else dict(q[2], **dict.fromkeys(RUBY))
        self._write(sid, c, ws)
        w = c["words"][int(word)]
        self.want.append((sid, int(para), w["start"] + .1))
        return "「%s」%s" % (w["text"][start:end], "にルビ「%s」" % ruby if ruby else "のルビを外す")

    # ------------------------------------------------ 注の印を数える
    def _order(self):
        """本文を読む順（頁の順、頁の中では部品の順）に。"""
        k = {it["id"]: (n, i) for n, p in enumerate(self.doc.pages) for i, it in enumerate(p["items"]) if not it["master"]}
        return sorted(self.frames, key=lambda s: k.get(self.frames[s]["items"][0][1]["id"], (0, 0)))

    def _marks(self):
        """注の印の一覧（読む順）。後注があれば後注、なければルビの数字。"""
        en, nm = [], []
        for o, sid in enumerate(self._order()):
            if self._note_story() and self._note_story().id == sid:
                continue
            for k, p in enumerate(self.d.story(sid).paragraphs()):
                rb, e = extras(p)
                en += [dict(at=(o, k, i), sid=sid, para=k, pos=i, id=x) for i, x in e]
                at = [a for a in p.atoms if a.kind != "br"]
                nm += [dict(at=(o, k, i), sid=sid, para=k, pos=i, num=int(r), csr=at[i].csr) for i, j, r in rb if is_num(r)]
        for i, x in enumerate(en, 1):
            x["num"] = i
        return ("end", en) if en else ("num", nm)

    def _note_story(self):
        if getattr(self, "_ns", (None,))[0] is not self.doc:
            n = next((n for n in self.d.parts if n.startswith("Stories/") and b'IsEndnoteStory="true"' in self.d.parts[n]
                      and b"<EndnoteRange" in self.d.parts[n]), None)
            self._ns = (self.doc, n)
        n = self._ns[1]
        return next((s for s in self.d.stories() if s.part == n), None) if n else None

    def _note_list(self):
        """註の一覧：1 から順に番号を打った、同じスタイルの段落の並び。(本文, [(段落, 頭の形)])"""
        best = (None, [])
        for sid, f in self.frames.items():
            if not f["flow"]:
                continue
            ps = self.d.story(sid).paragraphs()
            hit = [(k, m, _int(m.group(2))) for k, p in enumerate(ps) for m in [HEAD.match(p.text)] if m and p.text != m.group(0)]
            for i, (k, m, v) in enumerate(hit):
                if v != 1:
                    continue
                run = [(k, m)]
                for k2, m2, v2 in hit[i + 1:]:
                    if v2 == len(run) + 1 and ps[k2].style == ps[k].style:
                        run.append((k2, m2))
                if len(run) > len(best[1]) and len(run) >= 3:
                    best = (sid, run)
        return best

    def _renumber(self, sid, run, step, pad):
        st = self.d.story(sid)
        ps = st.paragraphs()
        for k, m in reversed(run):
            base = sum(len(p.atoms) for p in ps[:k])
            a, b = m.span(2)
            st.replace_range(base + a, base + b, _like(_int(m.group(2)) + step, m.group(2), pad), on_ruby="keep")

    def _runs_like(self, st, para, text):
        """となりの段落と同じ見え方になる、新しい段落の中身。"""
        ps = st.paragraphs()
        if not 0 <= para < len(ps):
            return [(text, {})]
        n = {}
        for a in ps[para].atoms:
            if a.kind == "char" and a.csr is not None and a.csr.get("RubyFlag", "0") == "0" and a.csr.get("Position", "Normal") == "Normal":
                n[a.csr] = n.get(a.csr, 0) + 1
        if not n:
            return [(text, {})]
        c = max(n, key=n.get)
        at = {k: v for k, v in c.attrib.items() if k != "AppliedCharacterStyle" and not k.startswith(("Ruby", "Warichu", "Kenten", "Tatechuyoko"))}
        pr = c.find("Properties")
        at.update({x.tag: x.text for x in (pr if pr is not None else ()) if x.tag in PROP_TYPES and not x.tag.startswith("Ruby")})
        return [(text, dict(at, style=c.get("AppliedCharacterStyle")))]

    # ------------------------------------------------ 注を足す・消す
    def note_hint(self, sid, para, pos, word=None):
        """注を足す前の見込み：種類・番号の候補・印の数・一覧の数。"""
        kind, M = self._marks()
        run = self._note_list()[1]
        o, para, pos = self._order().index(sid), int(para), int(pos)
        if kind == "end":
            n = len([x for x in M if x["at"] < (o, para, pos)]) + 1
        else:
            i = self.cols[sid][para]["words"][int(word)]["idx"][pos - 1] if word is not None else pos - 1
            before = [x["num"] for x in M if x["at"] <= (o, para, i)]
            after = [x["num"] for x in M if x["at"] > (o, para, i)]
            n = before[-1] + 1 if before else after[0] if after else len(run) + 1
        nums = [x["num"] for x in M]
        return dict(kind=kind, n=n, marks=len(M), list=len(run), order=nums == sorted(nums))

    def op_note_add(self, sid, para, pos, text="", word=None, num=None):
        """para の pos 字目の後ろ（語なら word の pos 字目まで）に注を足し、後ろの番号を1つずつずらす。
        num は番号（後注の機能では自動なので使わない）。省くと、すぐ前の注の次。"""
        para, pos, text = int(para), int(pos), re.sub(r"[\r\n\t]", "", text or "").strip()
        kind, M = self._marks()
        o = self._order().index(sid) if sid in self.frames else -1
        if o < 0:
            raise IdmlError("ここには注を足せない")
        c = None
        if word is not None:
            c = self.col(sid, para)
            here = (o, para, c["words"][int(word)]["idx"][pos - 1])
        else:
            st, ps, para = self._para(sid, para)
            size = len([a for a in ps[para].atoms if a.kind != "br"])
            if not 1 <= pos <= size:
                raise IdmlError("注を付ける字の後ろに、文字の入る所（カーソル）を置く")
            here = (o, para, pos - 1)
        lsid, run = self._note_list()
        told = []
        if kind == "end":
            if word is not None:
                raise IdmlError("このファイルの注は後注の機能なので、1行ずつ置いた誌面には足せない")
            n = len([x for x in M if x["at"] < (o, para, pos)]) + 1
            self._put_endnote(sid, para, pos, text, M, n)
            later = len(M) - n + 1
        else:
            if any(x["at"] == here for x in M):
                raise IdmlError("この字には、もう注番号が付いている")
            n = int(num) if num else self.note_hint(sid, para, pos, word)["n"]
            if not 1 <= n <= max([x["num"] for x in M] + [len(run)]) + 1:
                raise IdmlError("番号は 1 から %d までにする" % (max([x["num"] for x in M] + [len(run)]) + 1))
            late = [x for x in M if x["num"] >= n]
            for x in late:
                x["csr"].set("RubyString", _like(x["num"] + 1, "", _pad([y["csr"].get("RubyString") for y in M])))
                self.d.touch(self.d.story(x["sid"]).part)
            later = len(late)
            if word is not None:
                self.op_word_ruby(sid, para, word, pos - 1, pos, _like(n, "", _pad([y["csr"].get("RubyString") for y in M])))
            else:
                self.op_para_ruby(sid, para, pos - 1, pos, _like(n, "", _pad([y["csr"].get("RubyString") for y in M])))
                self.want_ids.clear()
        if run and n <= len(run) + 1:
            st = self.d.story(lsid)
            near = run[min(n - 1, len(run) - 1)]
            m = near[1]
            gap = sum(b[0] - a[0] == 2 for a, b in zip(run, run[1:])) > len(run) / 2           # 1件ごとに空の行を入れる形か
            style = st.paragraphs()[near[0]].style
            pad = _pad([q.group(2) for _, q in run])
            self._renumber(lsid, run[n - 1:], 1, pad)
            k = near[0] if n <= len(run) else near[0] + 1
            line = self._runs_like(st, near[0], m.group(1) + _like(n, m.group(2), pad) + m.group(3) + text)
            if gap and n > len(run):
                st.insert_paragraph(k, "", style)
                k += 1
            st.insert_paragraph(k, line, style)
            if gap and n <= len(run):
                st.insert_paragraph(k + 1, "", style)
            told.append("註の一覧にも足す")
            if M and len(run) != len(M):
                told.append("印は %d、一覧は %d で数が合っていなかった" % (len(M), len(run)))
        elif run:
            told.append("註の一覧は %d までなので、直していない" % len(run))
        elif kind == "num" and text:
            told.append("註の一覧が見つからないので、番号だけ")
        if word is None:
            self._want_par(sid, para)
        if later:
            told.append("後ろの %d 個の番号をずらす" % later)
        return "注 %d を足す" % n + ("（%s）" % "、".join(told) if told else "")

    def _put_endnote(self, sid, para, pos, text, M, n):
        """後注の印と、後注の本文の範囲を作る。書き方は、このファイルにある後注に合わせる。"""
        st, notes = self.d.story(sid), self._note_story()
        if notes is None:
            raise IdmlError("後注の本文が見つからない")
        ps = st.paragraphs()
        at = [a for a in ps[para].atoms if a.kind != "br"]
        a = at[pos - 1]
        tpl = next((e.getparent() for s in self._order() for e in self.d.story(s).el.iter("Endnote")), None)
        new = ET.Element("CharacterStyleRange", {k: v for k, v in tpl.attrib.items()} if _kids(tpl) == [tpl.find("Endnote")] else {"AppliedCharacterStyle": NOSTYLE})
        if _kids(tpl) == [tpl.find("Endnote")] and tpl.find("Properties") is not None:
            new.append(copy.deepcopy(tpl.find("Properties")))
        nid, rid = self._next_id(), self._next_id()
        ET.SubElement(new, "Endnote", {"Self": nid, "EndnoteTextRange": rid})
        same = [x for x in st.atoms() if x.csr is a.csr]
        ind = a.csr.text
        if same[-1].node is a.node and same[-1].off == a.off and same[-1].slot == a.slot:
            ref = a.csr                                        # 書式の切れ目：そのまま後ろへ
        elif a.csr.get("RubyFlag", "0") != "0":
            raise IdmlError("ルビの付いた字の途中には、注を足せない")
        else:
            base = sum(len(p.atoms) for p in ps[:para])
            ref = st._isolate_chars(base + pos - 1, base + pos)
        _put(new, ref, before=False)
        _fix_tails(new, ind if ind and not ind.strip() else _sib_indent(new) + "\t")
        self.d.touch(st.part)
        # 後注の本文：次の注の範囲の前に入れる
        r = ET.Element("EndnoteRange", {"Self": rid, "SourceEndnote": nid})
        c = ET.SubElement(r, "Content")
        c.text = FEFF
        pi = ET.ProcessingInstruction("ACE", "4")
        pi.tail = "　" + text + FEFF
        c.append(pi)
        own = {e.get("SourceEndnote"): e for e in notes.el.iter("EndnoteRange")}
        nxt = next((own[x["id"]] for x in M[n - 1:] if x["id"] in own), None)
        br = ET.Element("Br")
        if nxt is not None:
            _put(r, nxt, before=True)
            _put(br, nxt, before=True)
        else:
            last = _kids(list(notes.el.iter("CharacterStyleRange"))[-1])[-1]
            if last.tag != "Br":
                _put(br, last, before=False)
                last = br
            _put(r, last, before=False)
        _fix_tails(r, _sib_indent(r) + "\t")
        self.d.touch(notes.part)

    def op_note_delete(self, sid, para, pos, word=None):
        """para の pos 字目（語なら word の pos 字目）の注を消し、後ろの番号を詰める。註の一覧の文も消す。"""
        para, pos = int(para), int(pos)
        kind, M = self._marks()
        if word is not None:
            c = self.col(sid, para)
            pos = c["words"][int(word)]["idx"][pos]
        x = next((x for x in M if x["sid"] == sid and x["para"] == para and x["pos"] == pos), None)
        if x is None:
            raise IdmlError("ここに注はない")
        n, told = x["num"], []
        if kind == "end":
            st = self.d.story(sid)
            self._drop_mark(st, next(e for e in st.el.iter("Endnote") if e.get("Self") == x["id"]))
            later = len(M) - n
        else:
            pads = _pad([y["csr"].get("RubyString") for y in M])
            for k in RUBY:
                x["csr"].attrib.pop(k, None)
            alone = sum(y["num"] == n for y in M) == 1             # 同じ番号がほかにもあれば、ずらさない
            late = [y for y in M if y["num"] > n] if alone else []
            for y in late:
                y["csr"].set("RubyString", _like(y["num"] - 1, "", pads))
                self.d.touch(self.d.story(y["sid"]).part)
            self.d.touch(self.d.story(sid).part)
            later = len(late)
        if (kind == "end" or alone) and self._list_drop(n):
            told.append("註の一覧からも消す")
        if word is None:
            self._want_par(sid, para)
        if later:
            told.append("後ろの %d 個の番号を詰める" % later)
        return "注 %d を消す" % n + ("（%s）" % "、".join(told) if told else "")

    def _drop_mark(self, st, e):
        """後注の印と、後注の本文の中の範囲を消す。"""
        c, me, notes = e.getparent(), e.get("Self"), self._note_story()
        _remove(e if _kids(c) != [e] else c)
        self.d.touch(st.part)
        r = next((r for r in notes.el.iter("EndnoteRange") if r.get("SourceEndnote") == me), None) if notes else None
        if r is not None:
            gone = [r]                                         # 次の注の範囲の手前まで（範囲の外に出た文も同じ注のもの）
            while gone[-1].getnext() is not None and gone[-1].getnext().tag != "EndnoteRange":
                gone.append(gone[-1].getnext())
            if gone[-1].getnext() is None and gone[-1].tag != "Br" and r.getprevious() is not None and r.getprevious().tag == "Br":
                gone.insert(0, r.getprevious())
            for g in gone:
                _remove(g)
            self.d.touch(notes.part)
        return me

    def _list_drop(self, n):
        """註の一覧から n 番を消し、後ろの番号を詰める。"""
        lsid, run = self._note_list()
        if run and n <= len(run):
            st = self.d.story(lsid)
            end = run[n][0] if n < len(run) else run[n - 1][0] + 1
            if n == len(run) and n > 1 and run[n - 1][0] - run[n - 2][0] == 2 and not st.paragraphs()[run[n - 1][0] - 1].text.strip("　 "):
                run[n - 1] = (run[n - 1][0] - 1, run[n - 1][1])
            self._renumber(lsid, run[n:], -1, _pad([q.group(2) for _, q in run]))
            for k in range(end - 1, run[n - 1][0] - 1, -1):
                st.delete_paragraph(k)
            return True
        return False
