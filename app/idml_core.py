# -*- coding: utf-8 -*-
"""idml_core.py  IDML を安全に書き換えるための試作の核（検証用、2026-12-31）

考え方
  ・さわらない部品（zip の中のファイル）は、元のバイト列をそのまま写す。
  ・さわった部品だけ XML を書き出す。書き出しは Adobe の書き方（タブ字下げ、" />"、&apos; など）に
    そろえ、変えていない行がバイトの上でも変わらないようにする。
  ・わからないもの（注・表・リンクなどの部品）を壊しそうな操作は、黙って進めず IdmlError で止める。
"""
import copy
import os
import re
import uuid
import zipfile
from lxml import etree as ET

PKG = "http://ns.adobe.com/AdobeInDesign/idml/1.0/packaging"
OBJ = "￼"          # 文字でない部品（注の印・表・枠・自動の番号）の代わりの1字
# 直接指定を消すときも残す、内容にかかわる属性
CONTENT_ATTRS = ("Ruby", "Warichu", "Kenten", "Tatechuyoko", "Position", "ParagraphBreakType",
                 "AppliedConditions", "OTFFigureStyle", "Jidori")
# <Properties> の子として書くもの
PROP_TYPES = {"Leading": "unit", "AppliedFont": "string", "RubyFont": "string",
              "RubyFontStyle": "string", "BasedOn": "object", "Mojikumi": "enumeration"}
WRAPPERS = ("EndnoteRange", "XMLElement", "HyperlinkTextSource", "CrossReferenceSource",
            "HyperlinkTextDestination", "ParagraphDestination", "Change")
SKIP = ("Properties", "StoryPreference", "InCopyExportOption", "GridDataInformation", "MetadataPacketPreference")


class IdmlError(Exception):
    pass


# ---------------------------------------------------------------- 書き出し
_TOK = re.compile(r"<!\[CDATA\[.*?\]\]>|<!--.*?-->|<\?.*?\?>|<[^>]*>", re.S)


def _parse(data):
    return ET.fromstring(data, ET.XMLParser(strip_cdata=False, resolve_entities=False,
                                            remove_blank_text=False, huge_tree=True)).getroottree()


def _serialize(tree, original=b""):
    """lxml の書き出しを Adobe の書き方にそろえる。"""
    body = ET.tostring(tree, encoding="unicode")

    def fix(m):
        t = m.group(0)
        if t.startswith(("<!", "<?")):
            return t
        t = t.replace("'", "&apos;").replace("&#10;", "&#xa;").replace("&#9;", "&#x9;").replace("&#13;", "&#xd;")
        if t.endswith("/>"):
            tag = re.match(r"<([\w:]+)", t).group(1)
            if tag == "Content" or 'type="string"' in t:     # Adobe は空の文字列だけ <a></a> と書く
                return t[:-2].rstrip() + "></%s>" % tag
            return t[:-2].rstrip() + " />"
        return t
    body = _TOK.sub(fix, body)
    body = re.sub("[\U00010000-\U0010ffff]", lambda m: "&#x%x;" % ord(m.group(0)), body)
    body = re.sub(r"\A((?:<\?(?:[^?]|\?(?!>))*\?>)+)<", lambda m: m.group(1).replace("?><?", "?>\n<?") + "\n<", body)
    m = re.match(rb"(\xef\xbb\xbf)?(<\?xml[^>]*\?>)?(\r?\n)?", original)
    head = (m.group(0) if m else b"") or b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    tail = re.search(rb"[\r\n]*\Z", original).group(0)
    return head + body.rstrip("\n").encode("utf-8") + tail


# ---------------------------------------------------------------- 本文の1字ずつの見え方
class Atom:
    """本文の1字（または部品1つ）。node/slot/off で XML の中の位置を持つ。"""
    __slots__ = ("ch", "kind", "node", "slot", "off", "csr", "psr")

    def __init__(self, ch, kind, node, slot, off, csr, psr):
        self.ch, self.kind, self.node, self.slot = ch, kind, node, slot
        self.off, self.csr, self.psr = off, csr, psr


def _walk(el, csr, psr, out):
    for e in el:
        if not isinstance(e.tag, str):
            continue
        t = e.tag
        if t in SKIP:
            continue
        if t == "ParagraphStyleRange":
            _walk(e, csr, e, out)
        elif t == "CharacterStyleRange":
            _walk(e, e, psr, out)
        elif t == "Content":
            for i, c in enumerate(e.text or ""):
                out.append(Atom(c, "char", e, "text", i, csr, psr))
            for pi in e:                                   # <?ACE n?> の類
                out.append(Atom(OBJ, "pi", pi, None, 0, csr, psr))
                for i, c in enumerate(pi.tail or ""):
                    out.append(Atom(c, "char", pi, "tail", i, csr, psr))
        elif t == "Br":
            out.append(Atom("\n", "br", e, None, 0, csr, psr))
        elif t in WRAPPERS:
            _walk(e, csr, psr, out)                        # 文字を包む部品。中の文字は本文
        else:
            out.append(Atom(OBJ, "obj:" + t, e, None, 0, csr, psr))


class Para:
    def __init__(self, atoms):
        self.atoms = atoms

    @property
    def text(self):
        return "".join(a.ch for a in self.atoms if a.kind != "br")

    @property
    def style(self):
        p = self.atoms[0].psr if self.atoms else None
        return None if p is None else unesc(p.get("AppliedParagraphStyle"))

    @property
    def objects(self):
        return [a.kind for a in self.atoms if a.kind.startswith(("obj:", "pi"))]


def unesc(s):
    return (s or "").split("/", 1)[-1].replace("%3a", ":").replace("%25", "%")


def _kids(e):
    return [x for x in e if x.tag != "Properties"]


# ---------------------------------------------------------------- 本文
class Story:
    """el は <Story> か <Cell>（表の升目）。"""

    def __init__(self, doc, part, el):
        self.doc, self.part, self.el = doc, part, el

    @property
    def id(self):
        return self.el.get("Self")

    def atoms(self):
        out = []
        _walk(self.el, None, None, out)
        return out

    def paragraphs(self):
        res, cur = [], []
        for a in self.atoms():
            cur.append(a)
            if a.kind == "br":
                res.append(Para(cur))
                cur = []
        if cur:
            res.append(Para(cur))
        return res

    @property
    def text(self):
        return "".join(a.ch for a in self.atoms())

    def cells(self):
        return [Story(self.doc, self.part, c) for c in self.el.iter("Cell")]

    def runs(self):
        """同じ書式の続きごとの [始め, 終わり, CSR]。"""
        out = []
        for i, a in enumerate(self.atoms()):
            if out and out[-1][2] is a.csr:
                out[-1][1] = i + 1
            else:
                out.append([i, i + 1, a.csr])
        return out

    # -------- 文字
    def replace_range(self, start, end, new, ruby=None, on_ruby="error"):
        """本文の start〜end 字目を new に置き換える。new は start の字の書式を引き継ぐ。

        ruby     ：None=さわらない／""=ルビを外す／"よみ"=new 全体に付けるルビ
        on_ruby  ：ルビ付きの字にかかるとき error（止める）/ keep（ルビをそのまま）/ drop（外す）
        """
        if "\n" in new or OBJ in new:
            raise IdmlError("段落の追加は insert_paragraph、部品は別の操作で行う")
        at = self.atoms()
        if not 0 <= start <= end <= len(at):
            raise IdmlError("範囲が本文の外")
        tgt = at[start:end]
        bad = sorted({a.kind for a in tgt if a.kind != "char"})
        if bad:
            raise IdmlError("範囲に部品か段落の終わりが入っている: %s" % bad)
        if start == end:
            if new:
                self._insert_at(at, start, new)
                self.doc.touch(self.part)
            return
        self._guard_ruby(at, start, end, ruby, on_ruby)
        groups = {}
        for a in tgt:
            groups.setdefault((a.node, a.slot), []).append(a.off)
        for k, ((node, slot), offs) in enumerate(groups.items()):
            s = getattr(node, slot)
            lo, hi = min(offs), max(offs) + 1
            setattr(node, slot, s[:lo] + (new if k == 0 else "") + s[hi:])
        self._prune({a.csr for a in tgt})
        if ruby is not None and new:
            self._set_ruby(start, start + len(new), ruby)
        self.doc.touch(self.part)

    def _insert_at(self, at, pos, new):
        # 前の字の書式を引き継ぐ。ただしルビ・上付き・割注の字には足さず、となりの普通の字を優先する
        def special(a):
            return a.csr is not None and any(a.csr.get(k) for k in ("RubyFlag", "Position", "Warichu"))
        prev = at[pos - 1] if pos > 0 else None
        nxt = at[pos] if pos < len(at) else None
        inside = prev is not None and nxt is not None and prev.csr is nxt.csr
        cand = [(a, d) for a, d in ((prev, 1), (nxt, 0)) if a is not None and a.kind == "char"
                and (inside or not special(a))]
        if cand:
            a, d = cand[0]
            s = getattr(a.node, a.slot)
            setattr(a.node, a.slot, s[:a.off + d] + new + s[a.off + d:])
            return
        ref = nxt if nxt is not None else prev             # 空の段落・部品やルビのとなり
        if ref is None:
            raise IdmlError("空の本文への挿入は insert_paragraph で行う")
        if ref.kind == "pi":
            if nxt is ref:
                raise IdmlError("自動番号の前には入れられない")
            ref.node.tail = new + (ref.node.tail or "")
            return
        c = ET.Element("Content")
        c.text = new
        if special(ref):                                   # ルビ付きの字の外に、書式なしの範囲を作る
            n = ET.Element("CharacterStyleRange",
                           {"AppliedCharacterStyle": "CharacterStyle/$ID/[No character style]"})
            n.append(c)
            _fix_tails(n, ref.csr.text)
            _put(n, ref.csr, before=(nxt is ref))
        else:
            _put(c, ref.node, before=(nxt is ref))

    def _guard_ruby(self, at, start, end, ruby, on_ruby):
        if on_ruby not in ("error", "keep", "drop"):
            raise IdmlError("on_ruby は error / keep / drop")
        for c in {a.csr for a in at[start:end] if a.csr is not None and a.csr.get("RubyFlag", "0") != "0"}:
            idx = [i for i, a in enumerate(at) if a.csr is c]
            whole = idx[0] >= start and idx[-1] < end
            if on_ruby == "keep" or (ruby is not None and whole):
                continue
            if on_ruby == "drop":
                for k in [k for k in c.attrib if k in ("RubyFlag", "RubyString")]:
                    del c.attrib[k]
                continue
            raise IdmlError("ルビ『%s』の付いた字にかかる。ruby= か on_ruby= で扱いを決める" % c.get("RubyString"))

    def _prune(self, csrs):
        """空になった Content と CSR を片づける。"""
        for c in csrs:
            if c is None:
                continue
            for x in list(c.iter("Content")):
                if not (x.text or "") and len(x) == 0:
                    _remove(x)
            if not _kids(c) and c.getparent() is not None and len(_kids(c.getparent())) > 1:
                _remove(c)

    def _isolate_chars(self, start, end):
        """start〜end 字目だけを含む CSR を作って返す（1つの Content の中のときだけ割る）。"""
        at = self.atoms()[start:end]
        node, slot, csr = at[0].node, at[0].slot, at[0].csr
        if any(a.node is not node or a.slot != slot for a in at):
            raise IdmlError("書式の違う字にまたがる")
        if node.tag != "Content" or len(node) or node.getparent() is not csr:
            raise IdmlError("自動番号や注の中の字には付けられない")
        return self._isolate_node(node, csr, at[0].off, at[-1].off + 1)

    @staticmethod
    def _isolate_node(node, csr, lo, hi):
        """Content（node）の lo〜hi 字目だけを含む CSR を作って返す。"""
        s = node.text
        kids = _kids(csr)
        i = kids.index(node)
        ind_csr, ind_kid = _sib_indent(csr), _sib_indent(node)
        if len(kids) == 1 and lo == 0 and hi == len(s):
            return csr

        def clone(children):
            n = ET.Element("CharacterStyleRange", dict(csr.attrib))
            pr = csr.find("Properties")
            if pr is not None:
                n.append(copy.deepcopy(pr))
            for k in children:
                n.append(k)
            _fix_tails(n, ind_kid)
            return n

        def content(t):
            c = ET.Element("Content")
            c.text = t
            return c
        before = kids[:i] + ([content(s[:lo])] if lo else [])
        after = ([content(s[hi:])] if hi < len(s) else []) + kids[i + 1:]
        mid = clone([content(s[lo:hi])])
        parts = ([clone(before)] if before else []) + [mid] + ([clone(after)] if after else [])
        parent, pos, tail = csr.getparent(), csr.getparent().index(csr), csr.tail
        parent.remove(csr)
        for k, p in enumerate(parts):
            parent.insert(pos + k, p)
            p.tail = ind_csr if k < len(parts) - 1 else tail
        return mid

    def _set_ruby(self, start, end, ruby):
        csr = self._isolate_chars(start, end)
        for k in ("RubyFlag", "RubyString"):
            csr.attrib.pop(k, None)
        if ruby:
            csr.set("RubyFlag", "1")
            csr.set("RubyString", ruby)

    def set_ruby(self, start, end, ruby):
        self._set_ruby(start, end, ruby)
        self.doc.touch(self.part)

    def set_char_format(self, start, end, style=None, **attrs):
        """1つの書式の範囲の中の字に、文字スタイル・直接指定を付ける（値 None は外す）。"""
        csr = self._isolate_chars(start, end)
        if style is not None:
            csr.set("AppliedCharacterStyle", self.doc.style_ref("CharacterStyle", style))
        _set_props(csr, attrs)
        self.doc.touch(self.part)

    def set_object_format(self, pos, style=None, **attrs):
        """注の印など、部品1つだけを含む CSR の書式を変える。"""
        a = self.atoms()[pos]
        if not a.kind.startswith("obj:") or _kids(a.csr) != [a.node]:
            raise IdmlError("部品だけの範囲でない")
        if style is not None:
            a.csr.set("AppliedCharacterStyle", self.doc.style_ref("CharacterStyle", style))
        _set_props(a.csr, attrs)
        self.doc.touch(self.part)

    # -------- 段落
    def _split_after(self, node):
        """node（Br）の直後で CSR・PSR を割り、段落の境と PSR の境を一致させる。"""
        cur = node
        while cur.getparent() is not self.el:
            par = cur.getparent()
            if par is None:
                raise IdmlError("本文の外")
            rest = list(cur.itersiblings())
            if rest:
                if par.tag not in ("CharacterStyleRange", "ParagraphStyleRange"):
                    raise IdmlError("%s の途中では段落を分けられない" % par.tag)
                ind, pind, tail = _sib_indent(cur), _sib_indent(par), par.tail
                new = ET.Element(par.tag, dict(par.attrib))
                pr = par.find("Properties")
                if pr is not None:
                    new.append(copy.deepcopy(pr))
                for r in rest:
                    new.append(r)
                _fix_tails(new, ind)
                _fix_tails(par, ind)
                par.addnext(new)
                new.tail, par.tail = tail, pind
            cur = par

    def _isolate(self, i):
        ps = self.paragraphs()
        if not 0 <= i < len(ps):
            raise IdmlError("段落番号が範囲の外")
        for a in ps[i].atoms:
            if a.psr is None or a.psr.getparent() is not self.el:
                raise IdmlError("XML タグなどに包まれた段落は扱えない")
        if i > 0:
            self._split_after(ps[i - 1].atoms[-1].node)
        p = self.paragraphs()[i]
        if p.atoms[-1].kind == "br":
            self._split_after(p.atoms[-1].node)
        p = self.paragraphs()[i]
        tops = []
        for a in p.atoms:
            if a.psr not in tops:
                tops.append(a.psr)
        return p, tops

    def set_paragraph_style(self, i, style, clear_overrides=False, **attrs):
        ref = self.doc.style_ref("ParagraphStyle", style)
        _, tops = self._isolate(i)
        for t in tops:
            t.set("AppliedParagraphStyle", ref)
            _set_props(t, attrs)
            for c in t.findall("CharacterStyleRange") if clear_overrides else []:
                for k in list(c.attrib):
                    if k != "AppliedCharacterStyle" and not k.startswith(CONTENT_ATTRS):
                        del c.attrib[k]
                pr = c.find("Properties")
                if pr is not None:
                    for e in list(pr):
                        if not e.tag.startswith(CONTENT_ATTRS):
                            _remove(e)
                    if len(pr) == 0:
                        _remove(pr)
        self.doc.touch(self.part)

    def insert_paragraph(self, i, runs, style):
        """i 番目の段落の前に入れる（i==段落数 なら末尾）。runs: 文字列か [(文字, {属性})]。"""
        if isinstance(runs, str):
            runs = [(runs, {})]
        ref = self.doc.style_ref("ParagraphStyle", style)
        n = len(self.paragraphs())
        if not 0 <= i <= n:
            raise IdmlError("段落番号が範囲の外")
        i1 = _sib_indent(self.el[-1])
        i2, i3 = i1 + "\t", i1 + "\t\t"
        psr = ET.Element("ParagraphStyleRange", {"AppliedParagraphStyle": ref})
        for t, at in runs:
            if "\n" in t or OBJ in t:
                raise IdmlError("runs に改行・部品は入れられない")
            at = dict(at)
            csr = ET.SubElement(psr, "CharacterStyleRange", {
                "AppliedCharacterStyle":
                    self.doc.style_ref("CharacterStyle", at.pop("style", "$ID/[No character style]"))})
            r = at.pop("ruby", None)
            if r:
                csr.set("RubyFlag", "1")
                csr.set("RubyString", r)
            if t:
                ET.SubElement(csr, "Content").text = t
            _fix_tails(csr, i3)
            _set_props(csr, at)
        last = psr[-1]
        if i < n:
            _, tops = self._isolate(i)
            if last.get("RubyFlag"):                       # 段落の終わりはルビの範囲に入れない
                last = ET.SubElement(psr, "CharacterStyleRange",
                                     {"AppliedCharacterStyle": "CharacterStyle/$ID/[No character style]"})
            ET.SubElement(last, "Br")
            _fix_tails(last, i3)
            _fix_tails(psr, i2)
            tops[0].addprevious(psr)
            psr.tail = i1
        else:
            if n and self.paragraphs()[-1].atoms[-1].kind != "br":
                _, tops = self._isolate(n - 1)             # 今の末尾に段落の終わりを足す
                c = tops[-1].findall("CharacterStyleRange")[-1]
                ET.SubElement(c, "Br")
                _fix_tails(c, i3)
            _fix_tails(psr, i2)
            tail = self.el[-1].tail
            self.el[-1].tail = i1
            self.el.append(psr)
            psr.tail = tail
        self.doc.touch(self.part)

    def delete_paragraph(self, i, force=False):
        ps = self.paragraphs()
        if len(ps) <= 1:
            raise IdmlError("最後の1段落は消せない")
        if not 0 <= i < len(ps):
            raise IdmlError("段落番号が範囲の外")
        if ps[i].objects and not force:
            raise IdmlError("段落に部品がある: %s" % ps[i].objects)
        if any(k in ("obj:Endnote", "obj:Footnote") for k in ps[i].objects):
            raise IdmlError("注の印のある段落は注の操作で消す")
        last_nobr = ps[i].atoms[-1].kind != "br"
        _, tops = self._isolate(i)
        for t in tops:
            _remove(t)
        if last_nobr:                                      # 前の段落の終わりの Br を外す
            a = self.atoms()[-1]
            if a.kind == "br":
                _remove(a.node)
                self._prune({a.csr})
        self.doc.touch(self.part)

    def split_paragraph(self, pos):
        """pos 字目の前に段落の終わりを入れる。書式は両方とも元のまま。"""
        a = self.atoms()[pos]
        br = ET.Element("Br")
        if a.kind == "char" and a.node.tag == "Content" and a.off > 0:
            c = a.node
            if len(c):
                raise IdmlError("自動番号のある所では分けられない")
            rest = ET.Element("Content")
            rest.text, c.text = c.text[a.off:], c.text[:a.off]
            _put(br, c, before=False)
            _put(rest, br, before=False)
        elif a.kind == "br" or a.kind.startswith("obj:") or (a.kind == "char" and a.slot == "text"):
            _put(br, a.node, before=True)
        else:
            raise IdmlError("ここでは分けられない")
        self.doc.touch(self.part)

    def merge_with_next(self, i):
        """段落 i の終わりを取り、次の段落とつなぐ。段落スタイルは i のものになる。"""
        ps = self.paragraphs()
        if not 0 <= i < len(ps) - 1:
            raise IdmlError("次の段落がない")
        attrs = dict(ps[i].atoms[0].psr.attrib)
        _, nxt = self._isolate(i + 1)
        for t in nxt:
            t.attrib.clear()
            t.attrib.update(attrs)
        a = self.paragraphs()[i].atoms[-1]
        _remove(a.node)
        self._prune({a.csr})
        if not any(_kids(c) for c in _kids(a.psr)) and a.psr.getparent() is not None:
            _remove(a.psr)                                 # 空の段落だった
        self.doc.touch(self.part)


# ---------------------------------------------------------------- 字下げ（空白）の扱い
def _sib_indent(e):
    """e と同じ段に兄弟を置くときの、改行＋タブ。"""
    p = e.getparent()
    return p.text if p is not None and p.text and not p.text.strip() else "\n"


def _put(new, ref, before):
    ind, tail = _sib_indent(ref), ref.tail
    if before:
        ref.addprevious(new)
        new.tail, ref.tail = ind, tail
    else:
        ref.addnext(new)
        ref.tail, new.tail = ind, tail


def _fix_tails(parent, ind):
    parent.text = ind
    kids = list(parent)
    for k in kids[:-1]:
        k.tail = ind
    if kids:
        kids[-1].tail = ind[:-1] if ind.endswith("\t") else ind


def _remove(e):
    p, prev, tail = e.getparent(), e.getprevious(), e.tail
    last = e.getnext() is None
    e.tail = None
    p.remove(e)
    if last and prev is not None:
        prev.tail = tail


def _set_props(el, attrs):
    """属性か <Properties> の子かを名前で振り分けて書く。None は外す。"""
    for k, v in attrs.items():
        if k in PROP_TYPES:
            pr = el.find("Properties")
            if v is None:
                if pr is not None and pr.find(k) is not None:
                    _remove(pr.find(k))
                    if len(pr) == 0:
                        _remove(pr)
                continue
            if pr is None:
                pr = ET.Element("Properties")
                ind = el.text if el.text and not el.text.strip() else "\n"
                el.insert(0, pr)
                _fix_tails(el, ind)
                pr.text = ind + "\t"
            x = pr.find(k)
            if x is None:
                x = ET.SubElement(pr, k, {"type": PROP_TYPES[k]})
                _fix_tails(pr, pr.text)
            if k == "Leading":
                x.set("type", "enumeration" if v == "Auto" else "unit")
            x.text = str(v)
        elif v is None:
            el.attrib.pop(k, None)
        else:
            el.set(k, str(v))


# ---------------------------------------------------------------- 文書
class Idml:
    def __init__(self, path):
        self.path = path
        self.parts, self.infos = {}, []
        with zipfile.ZipFile(path) as z:
            for i in z.infolist():
                self.infos.append(i)
                self.parts[i.filename] = z.read(i)
        if self.parts.get("mimetype", b"").strip() != b"application/vnd.adobe.indesign-idml-package":
            raise IdmlError("IDML でない")
        self._trees, self.touched = {}, set()

    def tree(self, part):
        if part not in self._trees:
            self._trees[part] = _parse(self.parts[part])
        return self._trees[part]

    def touch(self, part):
        self.touched.add(part)

    def add_part(self, name, tree, like):
        """部品（見開き・本文）を足す。like は書き方の手本にする部品。"""
        if name in self.parts:
            raise IdmlError("同じ名前の部品がある " + name)
        self.parts[name] = _serialize(tree, self.parts[like])
        self._trees.pop(name, None)

    def remove_part(self, name):
        self.parts.pop(name)
        self._trees.pop(name, None)
        self.touched.discard(name)

    def stories(self):
        return [Story(self, n, self.tree(n).getroot().find("Story")) for n in self.parts if n.startswith("Stories/")]

    def story(self, sid):
        for s in self.stories():
            if s.id == sid:
                return s
        raise IdmlError("本文 %s がない" % sid)

    # -------- スタイル
    def styles(self, kind="ParagraphStyle"):
        return {unesc(e.get("Self")): e for e in self.tree("Resources/Styles.xml").getroot().iter(kind)}

    def style_ref(self, kind, name):
        for nm, e in self.styles(kind).items():
            if name in (nm, e.get("Self"), e.get("Self").split("/", 1)[-1]):
                return e.get("Self")
        raise IdmlError("%s『%s』は定義されていない" % (kind, name))

    def set_style(self, kind, name, **attrs):
        ref = self.style_ref(kind, name)
        for e in self.styles(kind).values():
            if e.get("Self") == ref:
                _set_props(e, attrs)
        self.touch("Resources/Styles.xml")

    def add_character_style(self, name, after=None, **attrs):
        """既存の文字スタイルを型にして新しい文字スタイルを足す。"""
        if name in self.styles("CharacterStyle"):
            raise IdmlError("同じ名前のスタイルがある")
        ref = self.style_ref("CharacterStyle", after or list(self.styles("CharacterStyle"))[-1])
        old = [e for e in self.styles("CharacterStyle").values() if e.get("Self") == ref][0]
        e = ET.Element("CharacterStyle", {"Self": "CharacterStyle/" + name.replace(":", "%3a"), "Imported": "false",
                                          "SplitDocument": "false", "EmitCss": "true",
                                          "StyleUniqueId": str(uuid.uuid4()), "IncludeClass": "true",
                                          "KeyboardShortcut": "0 0", "Name": name})
        _put(e, old, before=False)
        ind = _sib_indent(e)
        pr = ET.SubElement(e, "Properties")
        ET.SubElement(pr, "BasedOn", {"type": "string"}).text = "$ID/[No character style]"
        ET.SubElement(pr, "PreviewColor", {"type": "enumeration"}).text = "Nothing"
        _fix_tails(e, ind + "\t")
        _fix_tails(pr, ind + "\t\t")
        _set_props(e, attrs)
        self.touch("Resources/Styles.xml")

    def set_endnote_option(self, **props):
        """後注の設定（番号の形 EndnoteNumberingStyle、番号の位置 EndnoteMarkerPositioning など）。"""
        pr = self.tree("designmap.xml").getroot().find("EndnoteOption/Properties")
        for k, v in props.items():
            if pr is None or pr.find(k) is None:
                raise IdmlError("後注の設定 %s がない" % k)
            pr.find(k).text = v
        self.touch("designmap.xml")

    def resolved(self, kind, name, key):
        """BasedOn をたどって、実際に効く値を返す（値, それを決めているスタイル名）。"""
        st = self.styles(kind)
        nm, seen = unesc(self.style_ref(kind, name)), set()
        while nm in st and nm not in seen:
            seen.add(nm)
            e = st[nm]
            x = e.find("Properties/" + key) if key in PROP_TYPES else None
            v = x.text if x is not None else e.get(key)
            if v is not None:
                return v, nm
            b = e.find("Properties/BasedOn")
            if b is None:
                break
            nm = unesc(b.text) if b.get("type") == "object" else b.text
        return None, None

    # -------- 枠
    def item(self, sid):
        for n in self.parts:
            if n.startswith(("Spreads/", "MasterSpreads/")):
                for e in self.tree(n).getroot().iter():
                    if isinstance(e.tag, str) and e.get("Self") == sid and e.get("ItemTransform"):
                        return n, e
        raise IdmlError("枠 %s がない" % sid)

    def move_item(self, sid, dx, dy):
        """親（見開き）の座標で dx, dy ポイント動かす（右・下が正）。"""
        n, e = self.item(sid)
        v = e.get("ItemTransform").split()
        v[4], v[5] = _num(float(v[4]) + dx), _num(float(v[5]) + dy)
        e.set("ItemTransform", " ".join(v))
        self.touch(n)

    @staticmethod
    def _geom(e):
        m = [float(x) for x in e.get("ItemTransform").split()]
        return m, list(e.find("Properties/PathGeometry").iter("PathPointType"))

    def item_bounds(self, sid):
        """親（見開き）の座標での (左, 上, 右, 下)。"""
        (a, b, c, d, tx, ty), pts = self._geom(self.item(sid)[1])
        q = []
        for p in pts:
            x, y = map(float, p.get("Anchor").split())
            q.append((a * x + c * y + tx, b * x + d * y + ty))
        return min(p[0] for p in q), min(p[1] for p in q), max(p[0] for p in q), max(p[1] for p in q)

    def resize_item(self, sid, left=0, top=0, right=0, bottom=0):
        """見開きの座標で、それぞれの辺を動かす量（右・下が正）。直角の四角い枠だけ。"""
        n, e = self.item(sid)
        (a, b, c, d, tx, ty), pts = self._geom(e)
        det = a * d - b * c
        if not (abs(b) + abs(c) < 1e-9 or abs(a) + abs(d) < 1e-9):
            raise IdmlError("斜めに回した枠は扱わない")
        if len(pts) != 4:
            raise IdmlError("四角い枠だけを扱う")
        L, T, R, B = self.item_bounds(sid)
        if R + right - L - left <= 0 or B + bottom - T - top <= 0:
            raise IdmlError("大きさが負になる")
        for p in pts:
            for k in ("Anchor", "LeftDirection", "RightDirection"):
                xs, ys = p.get(k).split()
                x, y = float(xs), float(ys)
                X, Y = a * x + c * y + tx, b * x + d * y + ty
                u = X + (left if abs(X - L) < abs(X - R) else right) - tx
                w = Y + (top if abs(Y - T) < abs(Y - B) else bottom) - ty
                x2, y2 = (d * u - c * w) / det, (-b * u + a * w) / det
                p.set(k, "%s %s" % (xs if abs(x2 - x) < 1e-9 else _num(x2), ys if abs(y2 - y) < 1e-9 else _num(y2)))
        # 1段の枠の「段の幅」（縦組みでは枠の中の高さの側）を合わせる
        pref = e.find("TextFramePreference")
        if e.tag == "TextFrame" and pref is not None and pref.get("TextColumnFixedWidth") \
                and pref.get("TextColumnCount", "1") == "1":
            P = [tuple(map(float, p.get("Anchor").split())) for p in pts]
            w = max(p[0] for p in P) - min(p[0] for p in P)
            h = max(p[1] for p in P) - min(p[1] for p in P)
            v = self.story(e.get("ParentStory")).el.find("StoryPreference").get("StoryOrientation") == "Vertical"
            ins = [float(x.text) for x in pref.iter("ListItem")][:4]
            ins = ins if len(ins) == 4 else [0, 0, 0, 0]
            pref.set("TextColumnFixedWidth", _num((h - ins[0] - ins[2]) if v else (w - ins[1] - ins[3])))
        self.touch(n)

    # -------- 書き出しと点検
    def data(self, part):
        return _serialize(self.tree(part), self.parts[part]) if part in self.touched else self.parts[part]

    def save(self, path, check=True):
        if os.path.abspath(path) == os.path.abspath(self.path):
            raise IdmlError("元のファイルには上書きしない")
        if check:
            e = self.check()
            if e:
                raise IdmlError("点検で問題: " + " / ".join(e[:5]))
        tmp = path + ".tmp"
        infos = [i for i in sorted(self.infos, key=lambda i: i.filename != "mimetype") if i.filename in self.parts]
        have = {i.filename for i in infos}
        for n in self.parts:                                # 足した頁・本文
            if n not in have:
                i = zipfile.ZipInfo(n, infos[0].date_time)
                i.external_attr = infos[-1].external_attr
                infos.append(i)
        with zipfile.ZipFile(tmp, "w") as z:
            for i in infos:
                zi = zipfile.ZipInfo(i.filename, i.date_time)
                zi.compress_type = zipfile.ZIP_STORED if i.filename == "mimetype" else zipfile.ZIP_DEFLATED
                zi.external_attr = i.external_attr
                z.writestr(zi, self.data(i.filename))
        os.replace(tmp, path)

    def check(self):
        """内側の参照のつじつま。問題の一覧を返す（空なら良し）。"""
        err, ids, roots = [], {}, {}
        for n in self.parts:
            if n.endswith(".xml") and not n.startswith("META-INF"):
                roots[n] = _parse(self.data(n)).getroot()
                for e in roots[n].iter():
                    if isinstance(e.tag, str) and e.get("Self"):
                        if e.get("Self") in ids:
                            err.append("Self の重複 %s" % e.get("Self"))
                        ids[e.get("Self")] = e.tag
        dm = roots["designmap.xml"]
        srcs = [e.get("src") for e in dm.iter() if isinstance(e.tag, str) and e.tag.startswith("{%s}" % PKG)]
        err += ["部品がない " + s for s in srcs if s not in self.parts]
        err += ["designmap に載っていない " + n for n in self.parts
                if n.startswith(("Stories/", "Spreads/", "MasterSpreads/")) and n not in srcs]
        for e in dm.iter("Section"):
            if e.get("PageStart") and ids.get(e.get("PageStart")) != "Page":
                err.append("節の始まりの頁がない %s" % e.get("PageStart"))
        n_page = sum(len(r.findall("Spread/Page")) for n, r in roots.items() if n.startswith("Spreads/"))
        if dm.find("Section") is not None and sum(int(e.get("Length") or 0) for e in dm.iter("Section")) != n_page:
            err.append("節の長さの合計が頁の数と合わない")
        err += ["StoryList の先がない " + v for v in (dm.get("StoryList") or "").split() if v not in ids]
        keys = ("AppliedParagraphStyle", "AppliedCharacterStyle", "ParentStory", "NextTextFrame",
                "PreviousTextFrame", "AppliedObjectStyle", "EndnoteTextRange", "SourceEndnote",
                "AppliedMaster", "ItemLayer")
        for n, r in roots.items():
            for e in r.iter():
                if not isinstance(e.tag, str):
                    continue
                for k in keys:
                    v = e.get(k)
                    if v and v != "n" and v not in ids:
                        err.append("%s: %s=%s の先がない" % (n, k, v))
                if e.tag == "Content" and re.search("[\r\n]", "".join(e.itertext())):
                    err.append(n + ": Content に改行")
        return err


def _num(x):
    s = repr(round(x, 12))
    return s[:-2] if s.endswith(".0") else s
