# -*- coding: utf-8 -*-
"""torikomi.py  ほかの誌面（IDML）のスタイルを、今の誌面に取り込む。Shimen に混ぜて使う。

決まり：取り込んだスタイルの見え方は、元の誌面と同じにする。
  ・スタイルが頼っている色・書体・線の種類・禁則などは一緒に運ぶ。同じ名前で中身が違う色は、別の名前で足す。
  ・元にしているスタイルは、今の誌面に無ければ一緒に入れる。同じ名前のものがあればそれにつなぎ、違う値だけを書き足す。
  ・いちばん下の［段落スタイルなし］の初めの値は誌面ごとに違うので、その差も書き足す。
取り込む元は、要る所だけを抜き出した形（pack）で操作に渡す。直しの記録だけで、後から同じ操作をやり直せる。
"""
import copy
import re
import uuid

from lxml import etree as ET

from idml_core import Idml, IdmlError, _fix_tails, _parse, _put, _sib_indent, unesc
from sutairu import KIND, NAME, NOPARA, NOSTYLE

FONTS = ("AppliedFont", "RubyFont", "KentenFont", "BulletsFont")
MAPS = ("Language", "KinsokuTable", "MojikumiTable", "NumberingList")
SKIP = {"Self", "Name", "NextStyle", "Imported", "StyleUniqueId", "KeyboardShortcut", "ExtendedKeyboardShortcut", "SplitDocument", "EmitCss", "IncludeClass",
        "EmptyNestedStyles", "EmptyLineStyles", "EmptyGrepStyles", "BasedOn", "PreviewColor"}
OWN = ("Self", "Name", "NextStyle", "Imported", "StyleUniqueId", "KeyboardShortcut", "ExtendedKeyboardShortcut")      # 置きかえても、今のまま残す
FLAG = dict(AllGREPStyles="EmptyGrepStyles", AllNestedStyles="EmptyNestedStyles", AllLineStyles="EmptyLineStyles")
MINOR = re.compile("CornerRadius$|^DiacriticPosition$")        # 違っていても「中身が違う」とは言わない
COLOR_SKIP = {"Self", "SwatchCreatorID", "SwatchColorGroupReference", "ConvertToHsb", "Visible", "ColorEditable", "ColorRemovable"}
SAY = dict(AppliedFont="書体", FontStyle="太さ", PointSize="大きさ", Leading="行送り", Justification="そろえ", FillColor="色", FirstLineIndent="1行目の字下げ",
           LeftIndent="行の頭の字下げ", RightIndent="行の末尾の空き", SpaceBefore="前の空き", SpaceAfter="後ろの空き", Tracking="字送り", KentenKind="傍点",
           Position="上付き・下付き", StrokeWeight="太らせる線", StrokeColor="線の色", Mojikumi="文字組み", KinsokuSet="禁則", TabList="タブ",
           AllGREPStyles="正規表現スタイル", AllNestedStyles="先頭文字スタイル", BaselineShift="ずらし", AppliedLanguage="言語", RubyFontSize="ルビの大きさ", RubyFont="ルビの書体",
           HorizontalScale="字の幅", VerticalScale="字の高さ", KeepWithNext="次の段落と離さない", RuleAbove="上の線", RuleBelow="下の線", AutoTcy="自動の縦中横")
_els = lambda e: [x for x in e if isinstance(x.tag, str)]


def _num(v):
    try:
        return round(float(v), 3)
    except (TypeError, ValueError):
        return v


class Moto:
    """スタイルと、それが頼る物の置き場。取り込む元にも、今の誌面にも使う。"""

    def __init__(self, sty, gra, fon, dm, name=""):
        self.sty, self.gra, self.fon, self.dm, self.name = sty, gra, fon, dm, name
        self.look()

    def look(self):
        self.styles = {k: {e.get("Self"): e for e in self.sty.iter(v)} for k, v in KIND.items()}
        self.graphic = {e.get("Self"): e for e in _els(self.gra)}
        self.family = {e.get("Name"): e for e in _els(self.fon)}
        self.maps = {e.get("Self"): e for e in _els(self.dm) if e.tag in MAPS}
        self.lang = {e.get("Name"): e.get("Self") for e in self.maps.values() if e.tag == "Language"}
        self._eff, self._sig = {}, {}

    @classmethod
    def of(cls, d, name=""):
        return cls(*[d.tree(n).getroot() for n in ("Resources/Styles.xml", "Resources/Graphic.xml", "Resources/Fonts.xml", "designmap.xml")], name)

    @classmethod
    def unpack(cls, p):
        return cls(*[_parse(p[k].encode("utf-8")).getroot() for k in ("sty", "gra", "fon", "dm")], p["name"])

    def base(self, kind, ref):
        """元にしているスタイルの印。無ければ None。"""
        b = self.styles[kind][ref].find("Properties/BasedOn")
        if b is None or not b.text:
            return None
        b = b.text.strip()
        if b not in self.styles[kind]:
            b = KIND[kind] + "/" + b
        return b if b in self.styles[kind] and b != ref and "$ID/[" not in b else None

    def chain(self, kind, ref):
        out = []
        while ref and ref not in out:
            out.append(ref)
            ref = self.base(kind, ref)
        return out

    @staticmethod
    def own(e):
        o = {k: v for k, v in e.attrib.items() if k not in SKIP}
        p = e.find("Properties")
        o.update({x.tag: x for x in (_els(p) if p is not None else ()) if x.tag not in SKIP})
        return o

    def root(self, kind):
        e = self.styles[kind].get(NOPARA if kind == "p" else NOSTYLE)
        return self.own(e) if e is not None else {}

    def eff(self, kind, ref):
        """たどって決まる値の全部。"""
        if (kind, ref) not in self._eff:
            a = dict(self.root(kind))
            for r in reversed(self.chain(kind, ref)):
                a.update(self.own(self.styles[kind][r]))
            self._eff[kind, ref] = a
        return self._eff[kind, ref]

    # ---- くらべるための形：名前や印でなく、中身で
    def canon(self, k, v):
        if isinstance(v, str):
            return self.word(v)
        if not _els(v):
            return self.word(v.text or "")
        return tuple((x.tag, tuple((a, self.word(b)) for a, b in sorted(x.attrib.items()) if a not in ("Self", "type")), self.canon(x.tag, x)) for x in _els(v))

    def word(self, v):
        if v in self.graphic:
            return self.color(v)
        if v.startswith("CharacterStyle/"):
            return ("字", self.sig("c", v)) if v in self.styles["c"] and "$ID/[" not in v else ("字",)
        if v in self.maps and not v.split("/")[1].startswith("$ID/"):
            return self.thing(self.maps[v])
        return _num(v)

    def thing(self, e):
        return (e.tag,) + tuple((a, self.word(b)) for a, b in sorted(e.attrib.items()) if a != "Self") + tuple(
            self.thing(x) if _els(x) or x.attrib else (x.tag, self.word(x.text or "")) for x in _els(e))

    def color(self, ref):
        e = self.graphic[ref]
        drop = COLOR_SKIP | ({"Name"} if e.tag != "StrokeStyle" and e.get("Model") != "Spot" else set())
        return (e.tag,) + tuple((a, self.word(b) if a != "ColorValue" else tuple(map(_num, b.split()))) for a, b in sorted(e.attrib.items()) if a not in drop) + tuple(
            self.stop(x) for x in _els(e))

    def stop(self, e):
        return (e.tag,) + tuple((a, self.word(b)) for a, b in sorted(e.attrib.items()) if a != "Self") + tuple(self.stop(x) if _els(x) or x.attrib else (x.tag, self.word(x.text or "")) for x in _els(e))

    def sig(self, kind, ref):
        if (kind, ref) not in self._sig:
            self._sig[kind, ref] = None                            # 輪になっていても止まらないように
            self._sig[kind, ref] = tuple(sorted(((k, self.canon(k, v)) for k, v in self.eff(kind, ref).items()), key=lambda x: x[0]))
        return self._sig[kind, ref]

    # ---- 頼っている物
    def needs(self, kind, ref):
        """("g" 色など・"c" 文字スタイル・"m" 禁則など・"f" 書体, 印) の集まり。"""
        out = set()

        def word(tag, v):
            if v in self.graphic:
                out.add(("g", v))
            elif v.startswith("CharacterStyle/") and v in self.styles["c"] and "$ID/[" not in v:
                out.add(("c", v))
            elif v in self.maps:
                out.add(("m", v))
            elif tag == "AppliedLanguage" and v in self.lang:
                out.add(("m", self.lang[v]))
            elif tag in FONTS and v in self.family:
                out.add(("f", v))

        def walk(tag, v):
            if isinstance(v, str):
                return word(tag, v)
            for x in v.iter():
                if isinstance(x.tag, str):
                    for a, b in x.attrib.items():
                        word(a, b)
                    if x.text and not _els(x):
                        word(x.tag, x.text.strip())
        for k, v in self.eff(kind, ref).items():
            walk(k, v)
        return out

    def pack(self, picks):
        """選んだスタイルと、それが頼る物だけを抜き出す。"""
        want, todo = set(), [(x["kind"], self.find(x["kind"], x["name"])) for x in picks]
        gra, fam, mp = set(), set(), set()
        while todo:
            k, r = todo.pop()
            if (k, r) in want:
                continue
            want.add((k, r))
            todo += [(k, x) for x in self.chain(k, r)[1:]]
            for t, v in self.needs(k, r):
                if t == "c":
                    todo.append(("c", v))
                else:
                    dict(g=gra, f=fam, m=mp)[t].add(v)
        n = -1
        while n != len(gra):                                       # 色の中で使っている色
            n = len(gra)
            for g in list(gra):
                gra |= {v for x in self.graphic[g].iter() if isinstance(x.tag, str) for v in list(x.attrib.values()) + [(x.text or "").strip()] if v in self.graphic}
        for f in list(fam):                                        # 合成フォントの中の書体
            fam |= {x.text for x in self.family[f].iter("AppliedFont") if x.text in self.family}
        sty = copy.deepcopy(self.sty)
        for e in [x for x in _els(sty) if not x.tag.startswith(("RootParagraphStyle", "RootCharacterStyle"))]:
            sty.remove(e)
        keep = want | {("p", NOPARA), ("c", NOSTYLE)}
        for k, t in KIND.items():
            for e in list(sty.iter(t)):
                if (k, e.get("Self")) not in keep:
                    e.getparent().remove(e)
        for t in ("ParagraphStyleGroup", "CharacterStyleGroup"):
            for e in reversed(list(sty.iter(t))):
                if not any(True for v in KIND.values() for _ in e.iter(v)):
                    e.getparent().remove(e)
        text = lambda tag, L: "<%s>%s</%s>" % (tag, "".join(ET.tostring(x, encoding="unicode", with_tail=False) for x in L), tag)
        return dict(name=self.name, sty=ET.tostring(sty, encoding="unicode"), gra=text("Graphic", [e for r, e in self.graphic.items() if r in gra]),
                    fon=text("Fonts", [e for r, e in self.family.items() if r in fam]), dm=text("Document", [e for r, e in self.maps.items() if r in mp]))

    def find(self, kind, name):
        for r in self.styles[kind]:
            if name == unesc(r):
                return r
        raise IdmlError("取り込む元に、%s「%s」がない" % (NAME[kind], name))


def open_source(path, name):
    """取り込む元を開く。path はファイルの場所か、中身の入れ物。"""
    try:
        d = Idml(path)
        m = Moto.of(d, name)
    except IdmlError:
        raise
    except Exception:
        raise IdmlError("「%s」は IDML として読めない" % name)
    m.used = dict(p={}, c={})
    for n in d.parts:
        if n.startswith("Stories/"):
            for e in d.tree(n).getroot().iter("ParagraphStyleRange", "CharacterStyleRange"):
                k = "p" if e.tag[0] == "P" else "c"
                r = e.get("AppliedParagraphStyle" if k == "p" else "AppliedCharacterStyle")
                m.used[k][r] = m.used[k].get(r, 0) + 1
    return m


class Hakobi:
    """取り込みの1回分。src から、今の誌面 tgt へ。"""

    def __init__(self, sh, src):
        self.sh, self.src, self.tgt = sh, src, Moto.of(sh.d)
        self.memo, self.touched = {}, set()
        self.got = dict(styles=[], chars=[], colors=[], fonts=[], maps=[], flat=[])

    # ---- 色・線の種類
    def graphic(self, ref):
        if ("g", ref) in self.memo:
            return self.memo["g", ref]
        s, t = self.src, self.tgt
        e, sig = s.graphic[ref], s.color(ref)
        name = e.get("Name") or ""
        plain = name in ("", "$ID/")
        if ref in t.graphic and t.color(ref) == sig and (plain or t.graphic[ref].get("Name") == name):
            new = ref
        else:                                                      # 前に別の名前で足した、同じ色
            new = next((r for r, x in t.graphic.items() if x.tag == e.tag and ((x.get("Name") or "") in ("", "$ID/") if plain else re.fullmatch(re.escape(name) + r"( \d+)?", x.get("Name") or ""))
                        and t.color(r) == sig), None)
        if new is None:
            x = copy.deepcopy(e)
            x.tail = None
            if plain:
                new = e.tag + "/" + self.sh._next_id()
            else:
                have, n, full = {q.get("Name") for q in t.graphic.values()}, 1, name
                while full in have or e.tag + "/" + self.esc(full) in t.graphic:
                    n += 1
                    full = "%s %d" % (name, n)
                new = ref if full == name and ref not in t.graphic else e.tag + "/" + self.esc(full)
                x.set("Name", full)
            x.set("Self", new)
            self.inner(x)
            same = [q for q in _els(t.gra) if q.tag == x.tag]
            _put(x, same[-1] if same else _els(t.gra)[-1], before=False)
            if x.get("SwatchColorGroupReference") is not None:
                x.set("SwatchColorGroupReference", "n")
                g = next((q for q in _els(t.dm) if q.tag == "ColorGroup" and q.get("IsRootColorGroup") == "true"), None)
                if g is not None and x.get("Visible") != "false" and len(g):
                    w = ET.Element("ColorGroupSwatch", Self=self.sh._next_id(), SwatchItemRef=new)
                    _put(w, _els(g)[-1], before=False)
                    x.set("SwatchColorGroupReference", w.get("Self"))
                    self.touched.add("designmap.xml")
            self.touched.add("Resources/Graphic.xml")
            t.look()
            if not plain:
                self.got["colors"].append([name.replace("$ID/", ""), x.get("Name").replace("$ID/", "")])
        self.memo["g", ref] = new
        return new

    @staticmethod
    def esc(name):
        return name.replace("%", "%25").replace(":", "%3a")

    def inner(self, x):
        """写した部品の中：印を新しくし、ほかの物への参照を付けかえる。"""
        for y in x.iter():
            if isinstance(y.tag, str):
                if y is not x and y.get("Self"):
                    y.set("Self", self.sh._next_id())
                for a, b in y.attrib.items():
                    if a != "Self" and b in self.src.graphic and y.get("Self") != b:
                        y.set(a, self.graphic(b))
                if not _els(y) and (y.text or "").strip() in self.src.graphic:
                    y.text = self.graphic(y.text.strip())

    # ---- 書体・言語・禁則など（同じ名前があれば、今の誌面のものを使う）
    def font(self, name):
        s, t = self.src.family.get(name), self.tgt.family.get(name)
        if s is None or ("f", name) in self.memo:
            return
        self.memo["f", name] = name
        for x in s.iter("AppliedFont"):
            if x.text:
                self.font(x.text)
        if t is not None and (t.tag != s.tag or s.tag != "FontFamily"):
            return
        new = copy.deepcopy(s)
        new.tail = None
        if t is not None:                                          # 書体はあるが、太さが足りない
            have = {x.get("FontStyleName") for x in t.iter("Font")}
            for x in [x for x in new.iter("Font") if x.get("FontStyleName") not in have]:
                x.set("Self", self.sh._next_id())
                if _els(t):
                    _put(x, _els(t)[-1], before=False)
                else:
                    t.append(x)
                self.touched.add("Resources/Fonts.xml")
            return
        new.set("Self", ("CompositeFont/" + self.esc(name)) if s.tag == "CompositeFont" else "di" + self.sh._next_id()[1:])
        self.inner(new)
        L = [x for x in _els(self.tgt.fon) if x.tag == s.tag] or _els(self.tgt.fon)
        _put(new, L[-1], before=False)
        self.touched.add("Resources/Fonts.xml")
        self.tgt.look()
        self.got["fonts"].append(name)

    def map(self, ref):
        if ref not in self.tgt.maps and ("m", ref) not in self.memo:
            e = copy.deepcopy(self.src.maps[ref])
            e.tail = None
            self.inner(e)
            L = [x for x in _els(self.tgt.dm) if x.tag == e.tag] or [x for x in _els(self.tgt.dm) if x.tag in MAPS] or _els(self.tgt.dm)[:1]
            _put(e, L[-1], before=False)
            self.touched.add("designmap.xml")
            self.tgt.look()
            self.got["maps"].append((e.get("Name") or "").replace("$ID/", ""))
        self.memo["m", ref] = ref
        return ref

    # ---- スタイルの中身
    def word(self, tag, v):
        if v in self.src.graphic:
            return self.graphic(v)
        if v.startswith("CharacterStyle/"):
            return self.to.get(("c", v), v if "$ID/[" in v else NOSTYLE)
        if v in self.src.maps:
            return self.map(v)
        if tag == "AppliedLanguage" and v in self.src.lang:
            self.map(self.src.lang[v])
        elif tag in FONTS:
            self.font(v)
        return v

    def value(self, k, v):
        """src の値を、今の誌面で使える形に写す。"""
        if isinstance(v, str):
            return self.word(k, v)
        x = copy.deepcopy(v)
        x.tail = None
        for y in x.iter():
            if isinstance(y.tag, str):
                for a, b in y.attrib.items():
                    y.set(a, self.word(a, b))
                if y.text and not _els(y):
                    y.text = self.word(y.tag, y.text)
        return x

    def write(self, e, k, v):
        """要素 e に値を1つ書く。"""
        if isinstance(v, str):
            e.set(k, v)
            return
        pr = e.find("Properties")
        old = pr.find(k)
        if old is not None:
            v.tail = old.tail
            pr.replace(old, v)
        else:
            pr.append(v)
            _fix_tails(pr, _sib_indent(e) + "\t\t")
        if k in FLAG and e.get(FLAG[k]) is not None:
            e.set(FLAG[k], "false" if _els(v) else "true")

    def set_base(self, kind, e, base):
        b = e.find("Properties/BasedOn")
        b.set("type", "object" if base else "string")
        b.text = base or unesc(NOPARA if kind == "p" else NOSTYLE)

    def group(self, kind, e):
        """群（フォルダ）の中のスタイルなら、今の誌面の同じ名前の群。無ければ作る。"""
        g, path = e.getparent(), []
        while g is not None and g.tag.endswith("StyleGroup") and not g.tag.startswith("Root"):
            path.insert(0, g)
            g = g.getparent()
        at = next(x for x in _els(self.tgt.sty) if x.tag == "Root" + KIND[kind] + "Group")
        for g in path:
            n = next((x for x in _els(at) if x.tag == g.tag and x.get("Self") == g.get("Self")), None)
            if n is None:
                n = ET.Element(g.tag, dict(g.attrib))
                self.append(at, n)
            at = n
        return at

    @staticmethod
    def append(at, n):
        if _els(at):
            _put(n, _els(at)[-1], before=False)
        else:
            at.append(n)
            _fix_tails(at, _sib_indent(at) + "\t")

    # ---- 本体
    def run(self, picks):
        s, t = self.src, self.tgt
        self.to, jobs, self.replaced, swap = {}, [], set(), set()
        for x in picks:                                            # 選んだもの
            kind, how = x["kind"], x.get("how", "add")
            ref = s.find(kind, x["name"])
            if "$ID/[" in ref:
                raise IdmlError("このスタイルは取り込めない")
            if (kind, ref) in self.to:
                continue
            if ref in t.styles[kind]:
                if self.same(kind, ref, ref):
                    self.to[kind, ref] = ref
                    continue
                if how == "replace":
                    self.to[kind, ref] = ref
                    swap.add((kind, ref))
                elif how == "rename":
                    self.to[kind, ref] = self.free(kind, ref)
                else:
                    raise IdmlError("同じ名前の%s「%s」がもうある。置きかえるか、別の名前で入れるかを選ぶ" % (NAME[kind], unesc(ref)))
            else:
                self.to[kind, ref] = ref
            jobs.append((kind, ref))
        if not jobs:
            raise IdmlError("取り込むものがない（選んだスタイルは、もう同じものがある）")
        picked, k = len(jobs), 0
        while k < len(jobs):                                       # 一緒に要るもの
            kind, ref = jobs[k]
            k += 1
            for b in s.chain(kind, ref)[1:]:
                if (kind, b) not in self.to and b not in t.styles[kind]:
                    self.to[kind, b] = b
                    jobs.append((kind, b))
                    self.got["styles"].append(unesc(b))
            for q, c in s.needs(kind, ref):
                if q == "c" and ("c", c) not in self.to:
                    if c in t.styles["c"] and self.same("c", c, c):
                        self.to["c", c] = c
                        continue
                    self.to["c", c] = self.free("c", c) if c in t.styles["c"] else c
                    jobs.append(("c", c))
                    self.got["chars"].append([unesc(c), unesc(self.to["c", c])])
        jobs.sort(key=lambda x: (x[0] == "p", len(s.chain(*x))))
        uid = {e.get("StyleUniqueId") for v in t.styles.values() for e in v.values()}
        for kind, ref in jobs:
            src, new = s.styles[kind][ref], self.to[kind, ref]
            own = s.own(src)
            pr = ET.Element("Properties")
            ET.SubElement(pr, "BasedOn")
            p = src.find("Properties/PreviewColor")
            if p is not None:
                x = self.value("PreviewColor", p)
                pr.append(x)
            else:
                ET.SubElement(pr, "PreviewColor", type="enumeration").text = "Nothing"
            if (kind, ref) in swap:
                e = t.styles[kind][new]
                for a in [a for a in e.attrib if a not in OWN]:
                    del e.attrib[a]
                for x in list(e):
                    e.remove(x)
                self.replaced.add((kind, new))
            else:
                like = next((e for r, e in t.styles[kind].items() if "$ID/[" not in r), next(iter(t.styles[kind].values())))
                e = ET.Element(KIND[kind], Self=new, Name=unesc(new))
                e.set("Imported", "false")
                if kind == "p":
                    e.set("NextStyle", new)
                u = src.get("StyleUniqueId") or ""
                if like.get("StyleUniqueId") is not None:
                    e.set("StyleUniqueId", "$ID/" if u in ("", "$ID/") else str(uuid.uuid5(uuid.NAMESPACE_OID, u + new)) if u in uid else u)
                    uid.add(e.get("StyleUniqueId"))
                for a, v in (("KeyboardShortcut", "0 0"), ("ExtendedKeyboardShortcut", "0 0 0")):
                    if like.get(a) is not None:
                        e.set(a, v)
                self.append(self.group(kind, src), e)
            for a in src.attrib:
                if a in SKIP and a not in OWN:
                    e.set(a, src.get(a))
            for a, v in own.items():
                v = self.value(a, v)
                if isinstance(v, str):
                    e.set(a, v)
                else:
                    pr.append(v)
            e.append(pr)
            ind = _sib_indent(e)
            _fix_tails(e, ind + "\t")
            _fix_tails(pr, ind + "\t\t")
            b = s.base(kind, ref)
            b = self.to.get((kind, b), b) if b else None
            self.set_base(kind, e, None)
            t.look()
            if b and b in t.styles[kind] and new not in t.chain(kind, b):      # 親子が輪になるときは、つながない
                self.set_base(kind, e, b)
                t.look()
            self.touched.add("Resources/Styles.xml")
        for kind, ref in jobs:                                     # 次に来るスタイル
            if kind == "p" and (kind, ref) not in swap:
                n = s.styles[kind][ref].get("NextStyle")
                n = self.to.get((kind, n), n)
                if n in t.styles[kind]:
                    t.styles[kind][self.to[kind, ref]].set("NextStyle", n)
        for kind, ref in sorted(jobs, key=lambda x: (x[0] == "p", len(t.chain(x[0], self.to[x])))):
            self.bake(kind, ref, self.to[kind, ref])
        for n in self.touched:
            self.sh.d.touch(n)
        return picked

    def bake(self, kind, ref, new):
        """見え方が元の誌面と違う所だけを、値で書き足す。"""
        s, t = self.src, self.tgt
        e = t.styles[kind][new]
        for turn in (0, 1):
            want, have, root = s.eff(kind, ref), t.eff(kind, new), t.root(kind)
            if turn == 0 and t.base(kind, new) and [k for k in have if k not in want and k not in root]:
                self.set_base(kind, e, None)                       # 元の誌面に無い指定がかかる：つなぐのをやめて、全部を値で持つ
                t.look()
                self.got["flat"].append(unesc(new))
                continue
            for k, v in want.items():
                if k not in have and k in s.root(kind) and s.canon(k, want[k]) == s.canon(k, s.root(kind)[k]):
                    continue                                       # 版の違いで、今の誌面に項目そのものがない（初めの値のまま）
                v = self.value(k, v)
                if k not in have or t.canon(k, have[k]) != t.canon(k, v):
                    self.write(e, k, v)
            break
        t.look()

    def same(self, kind, a, b):
        return not differ(self.src, self.tgt, kind, a, b)

    def free(self, kind, ref):
        name, n = unesc(ref).replace("$ID/NormalParagraphStyle", "基本段落").replace("$ID/", ""), 2
        have = {unesc(r) for r in self.tgt.styles[kind]} | {unesc(r) for (k, _), r in self.to.items() if k == kind} | {unesc(r) for r in self.src.styles[kind]}
        while "%s %d" % (name, n) in have:
            n += 1
        return KIND[kind] + "/" + self.esc("%s %d" % (name, n))


def differ(s, t, kind, a, b):
    """元の誌面 s のスタイル a と、今の誌面 t のスタイル b の、違う項目。"""
    A, B, ra, rb = s.eff(kind, a), t.eff(kind, b), s.root(kind), t.root(kind)
    out = []
    for k in list(A) + [k for k in B if k not in A]:
        if MINOR.search(k) or k not in A and k in rb and k not in ra or k not in B and k in ra and k not in rb:      # 版の違いで、片方に項目そのものがない
            continue
        if k not in A or k not in B or s.canon(k, A[k]) != t.canon(k, B[k]):
            out.append(k)
    return out


def _say(m, k, v):
    if v is None:
        return "なし"
    v = v if isinstance(v, str) else (v.text or "").strip() if not _els(v) else ""
    if k in ("FillColor", "StrokeColor"):
        return ((m.graphic[v].get("Name") if v in m.graphic else v) or "").replace("$ID/", "")
    return str(_num(v)) if k in ("PointSize", "Leading", "FirstLineIndent", "LeftIndent", "RightIndent", "SpaceBefore", "SpaceAfter", "Tracking", "StrokeWeight", "AppliedFont", "FontStyle", "BaselineShift", "RubyFontSize",
                                "HorizontalScale", "VerticalScale") else ""


class Torikomi:
    def style_source(self, src):
        """取り込む元のスタイルの一覧。state は new（新しい）・same（同じものがある）・diff（同じ名前で中身が違う）。"""
        t, L = Moto.of(self.d), []
        for kind in KIND:
            for ref in src.styles[kind]:
                if "$ID/[" in ref:
                    continue
                A = src.eff(kind, ref)
                x = dict(kind=kind, n=unesc(ref), used=src.used[kind].get(ref, 0), desc=" ".join(
                    w for w in [_say(src, k, A.get(k)) if A.get(k) is not None else "" for k in ("AppliedFont", "FontStyle", "PointSize")] if w).replace("$ID/", ""))
                if ref in t.styles[kind]:
                    D = differ(src, t, kind, ref, ref)
                    B = t.eff(kind, ref)
                    x["state"] = "diff" if D else "same"
                    if D:
                        said = [SAY[k] + (" %s→%s" % (p, q) if p != q and (p or q) else "") for k in SAY if k in D for p, q in [(_say(t, k, B.get(k)), _say(src, k, A.get(k)))]]
                        n = len([k for k in D if k not in SAY])
                        x["diff"] = said + (["細かい設定 %d" % n] if n else [])
                else:
                    x["state"] = "new"
                L.append(x)
        return dict(name=src.name, list=sorted(L, key=lambda x: -x["used"]))

    def op_style_import(self, pack, picks):
        """ほかの誌面のスタイルを取り込む。pack は Moto.pack で抜き出したもの、picks は [{kind, name, how: add・replace・rename}]。"""
        if not picks:
            raise IdmlError("取り込むスタイルを選ぶ")
        h = Hakobi(self, Moto.unpack(pack))
        n = h.run(picks)
        g = h.got
        self.brought = dict(g, replaced=len(h.replaced))
        more = ["%s %d" % (t, len(g[k])) for k, t in (("styles", "元のスタイル"), ("chars", "文字スタイル"), ("colors", "色"), ("fonts", "書体"), ("maps", "禁則・言語など")) if g[k]]
        return "「%s」からスタイルを %d 個取り込む%s" % (pack["name"], n, "（一緒に %s）" % "・".join(more) if more else "")
