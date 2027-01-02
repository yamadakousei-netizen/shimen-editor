# -*- coding: utf-8 -*-
"""sutairu.py  段落スタイル・文字スタイルの登録と直し、一部の字だけの書式。Shimen に混ぜて使う。

書式の値（values）は、画面とやりとりする名前で受け渡す。
  AppliedFont・FontStyle（書体と太さ。必ず組で）、PointSize、Leading（数か Auto）、Justification、FirstLineIndent、LeftIndent、
  RightIndent、SpaceBefore、SpaceAfter、Tracking、BaselineShift、FillColor、KentenKind、Position、Fuchi（字の外側を線で太らせる）
太字：書体に太いものがあればそれに変え、なければ Fuchi で太らせる（明朝の MS 明朝などには太いものがない）。
"""
import collections
import re
import uuid
from xml.sax.saxutils import escape

from lxml import etree as ET

import kumi
from idml_core import IdmlError, _fix_tails, _kids, _put, _remove, _set_props, _sib_indent, unesc
from idml_yomu import EN, own
from peiji import _n

NOSTYLE = "CharacterStyle/$ID/[No character style]"
NOPARA = "ParagraphStyle/$ID/[No paragraph style]"
KIND = dict(p="ParagraphStyle", c="CharacterStyle")
NAME = dict(p="段落スタイル", c="文字スタイル")
LIMIT = dict(PointSize=(3, 200), FirstLineIndent=(-500, 500), LeftIndent=(0, 800), RightIndent=(0, 800), SpaceBefore=(0, 800),
             SpaceAfter=(0, 800), Tracking=(-1000, 10000), BaselineShift=(-200, 200))
LABEL = dict(PointSize="字の大きさ", FirstLineIndent="1行目の字下げ", LeftIndent="行の頭の字下げ", RightIndent="行の末尾の空き", SpaceBefore="前の空き",
             SpaceAfter="後ろの空き", Tracking="字送り", BaselineShift="ずらし", Leading="行送り")
CHAR = ("AppliedFont", "FontStyle", "PointSize", "Tracking", "BaselineShift", "FillColor", "KentenKind", "Position")
PARA = ("AppliedFont", "FontStyle", "PointSize", "Leading", "Justification", "FirstLineIndent", "LeftIndent", "RightIndent", "SpaceBefore", "SpaceAfter",
        "Tracking", "FillColor")
KENTEN = ("None", "KentenSesameDot", "KentenWhiteSesameDot", "KentenBlackCircle", "KentenWhiteCircle", "KentenSmallBlackCircle", "KentenSmallWhiteCircle",
          "KentenBlackTriangle", "KentenWhiteTriangle", "KentenBullseye", "KentenFisheye", "Custom")
CLEAR = CHAR + ("StrokeWeight", "StrokeColor", "StrokeTint", "FillTint", "Skew", "HorizontalScale", "VerticalScale")
META = ("Imported", "SplitDocument", "EmitCss", "IncludeClass", "EmptyNestedStyles", "EmptyLineStyles", "EmptyGrepStyles")
BOLD = re.compile(r"(?i)^(b|h|db|eb|ub|e|u|heavy|black.*|.*bold.*|w[6-9])$")
THICK = ("Bold", "B", "W7", "W6", "DB", "DemiBold", "Semibold", "SemiBold", "Heavy", "H", "EB", "W8", "W9", "Black")      # 太字に選ぶ順
PLAIN = ("Regular", "R", "W3", "W4", "Medium", "M", "W5", "Light", "L", "EL")
ALL = 10 ** 9


def fuchi(a):
    """字の外側の線で太らせてあるか。"""
    try:
        return a.get("StrokeColor") not in (None, "", "Swatch/None", "n") and float(a.get("StrokeWeight") or 0) > 0
    except ValueError:
        return False


def is_bold(a):
    return bool(BOLD.match(a.get("FontStyle") or "")) or fuchi(a)


def _plain_look(a):
    """見え方を比べるための形（場所の印やスタイルの名前を除く）。"""
    return repr(sorted(((k, v) for k, v in a.items() if k not in ("_id", "_p", "_cs", "_ruby", "RubyString", "NextStyle")), key=lambda x: x[0]))


class Sutairu:
    # ------------------------------------------------ 一覧と今の値
    def fonts(self):
        """このファイルの書体 [[名前, 太さ, 書き出した PC に入っていたか]]。"""
        out = []
        for f in self.d.tree("Resources/Fonts.xml").getroot().iter("FontFamily"):
            for x in f.iter("Font"):
                v = [f.get("Name"), x.get("FontStyleName"), x.get("Status") == "Installed"]
                if v[0] and v[1] and v not in out:
                    out.append(v)
        return out

    def _weights(self, fam):
        return [s for f, s, _ in self.fonts() if f == fam]

    def char_style_names(self):
        """選べる文字スタイル。"""
        data = self.d.parts["Resources/Styles.xml"]
        if getattr(self, "_csty", (None,))[0] is not data:
            self._csty = (data, [n for n in self.d.styles("CharacterStyle") if not n.startswith("$ID/[")])
        return self._csty[1]

    def _texts_all(self):
        """本文と表の升目のすべて [(印, 本文, 升目か)]。"""
        for st in self.d.stories():
            yield st.id, st, False
            for c in st.cells():
                yield st.id, c, True

    def style_list(self):
        """スタイルの一覧。used は使っている段落（文字スタイルは範囲）の数。"""
        used = dict(p=collections.Counter(), c=collections.Counter())
        for _, st, _ in self._texts_all():
            used["p"].update(p.style for p in st.paragraphs() if p.style)
        for n in self.d.parts:
            if n.startswith("Stories/"):
                used["c"].update(unesc(e.get("AppliedCharacterStyle")) for e in self.d.tree(n).getroot().iter("CharacterStyleRange") if _kids(e))
        out = dict(fonts=self.fonts(), kumi=sorted(kumi.JU))
        for k, kind in KIND.items():
            L = []
            for n, e in self.d.styles(kind).items():
                if not n.startswith("$ID/["):
                    b = e.find("Properties/BasedOn")
                    L.append(dict(n=n, used=used[k][n], base=unesc(b.text) if b is not None and b.get("type") == "object" else ""))
            out[k] = sorted(L, key=lambda x: -x["used"])
        return out

    @staticmethod
    def _values(a, keys):
        """値を画面の形にする。無いものは入れない。"""
        out = {}
        for k in keys:
            v = a.get(k)
            if v is None:
                continue
            if k in LIMIT or k == "Leading" and v != "Auto":
                v = round(float(v), 3)
                v = int(v) if v == int(v) else v
            out[k] = v
        return out

    def _resolved(self, kind, ref):
        """スタイルをたどって決まる値。段落は、指定の無い所を［段落スタイルなし］の値で埋める。"""
        a = dict(self.doc.style(NOPARA)) if kind == "p" else {}
        a.update(self.doc.style(ref))
        return a

    def style_get(self, kind, name):
        """直す画面に出す、今の値。"""
        ref = self.d.style_ref(KIND[kind], name)
        a = self._resolved(kind, ref)
        e = self.d.styles(KIND[kind])[unesc(ref)]
        b = e.find("Properties/BasedOn")
        v = self._values(a, PARA if kind == "p" else CHAR)
        if kind == "p" or a.get("StrokeColor") is not None:
            v["Fuchi"] = fuchi(a)
        return dict(kind=kind, name=unesc(ref), values=v, base=unesc(b.text) if b is not None else "", indent="OneEmIndent" in str(a.get("Mojikumi", "")),
                    fixed=unesc(ref).startswith("$ID/"))

    def look_get(self, kind, sid, para, start=0, stop=ALL):
        """選んだ段落（kind p）か字（kind c）の、今の見え方の値。登録の画面の初めの値にする。"""
        st, ps, para = self._para(sid, para)
        c = self.cols[sid][para]
        if kind == "p":
            n = collections.Counter()
            D = {}
            for ch, a in c["chars"]:
                if ch != EN and not a.get("RubyFlag") == "1":
                    n[id(a)] += 1
                    D[id(a)] = a
            a = dict(c["attr"], **(D[n.most_common(1)[0][0]] if n else c["br"]))
            v = self._values(a, PARA)
            v["Fuchi"] = fuchi(a)
            return dict(kind=kind, name="", values=v, base=c["style"], indent="OneEmIndent" in str(a.get("Mojikumi", "")), fixed=False)
        at = [a for a in [a for a in ps[para].atoms if a.kind != "br"][int(start):int(stop)] if a.kind == "char"]
        if not at:
            raise IdmlError("字を選ぶ")
        ref = at[0].csr.get("AppliedCharacterStyle") or NOSTYLE
        a = dict(self.doc.style(ref))
        a.update(own(at[0].csr))
        v = self._values(a, [k for k in CHAR if not (k == "BaselineShift" and c["ok"])])
        if a.get("StrokeColor") is not None:
            v["Fuchi"] = fuchi(a)
        if "AppliedFont" in v:
            v.setdefault("FontStyle", self._effective(c, at[0].csr, {}).get("FontStyle", "Regular"))
        return dict(kind=kind, name="", values=v, base="", indent=False, fixed=False)

    # ------------------------------------------------ 値を確かめて、ファイルの書き方にする
    def _attrs(self, values, now):
        """values を属性にする。now は今効いている値（色や大きさを合わせるため）。None は指定を外す。"""
        out, v = {}, dict(values)
        fu = v.pop("Fuchi", "-")
        if "AppliedFont" in v or "FontStyle" in v:
            f = v.get("AppliedFont", now.get("AppliedFont"))
            s = v.get("FontStyle", now.get("FontStyle") if "AppliedFont" not in v else None)
            if f is None and v.get("FontStyle") is None:
                out.update(AppliedFont=None, FontStyle=None)
            else:
                have = self._weights(f)
                if not have and f != now.get("AppliedFont"):
                    raise IdmlError("書体「%s」は、このファイルの書体の一覧にない" % f)
                if s is None:
                    s = next((x for x in PLAIN if x in have), have[0] if have else "Regular")
                if have and s not in have and (f, s) != (now.get("AppliedFont"), now.get("FontStyle")):
                    raise IdmlError("書体「%s」に、太さ「%s」はない" % (f, s))
                if "AppliedFont" in v:
                    out["AppliedFont"] = f
                out["FontStyle"] = s
            v.pop("AppliedFont", None)
            v.pop("FontStyle", None)
        for k, x in v.items():
            if k not in CHAR and k not in PARA:
                raise IdmlError("書式 %s は扱えない" % k)
            if x is None or x == "":
                out[k] = None
            elif k in LIMIT or k == "Leading":
                if k == "Leading" and x == "Auto":
                    out[k] = x
                    continue
                lo, hi = LIMIT.get(k, (1, 500))
                try:
                    x = float(x)
                except (TypeError, ValueError):
                    raise IdmlError("%sは数で入れる" % LABEL[k])
                if not lo <= x <= hi:
                    raise IdmlError("%sは %g〜%g" % (LABEL[k], lo, hi))
                out[k] = _n(x)
            else:
                if k == "FillColor" and x not in self.doc.colors or k == "Justification" and x not in kumi.JU or k == "KentenKind" and x not in KENTEN \
                        or k == "Position" and x not in ("Normal", "Superscript", "Subscript"):
                    raise IdmlError("%s はこのファイルでは使えない" % x)
                out[k] = x
        col = out.get("FillColor") or now.get("FillColor") or "Color/Black"
        size = float(out.get("PointSize") or now.get("PointSize") or 10)
        if fu is True:
            out.update(StrokeWeight=_n(round(size * .02, 2)), StrokeColor=col)
        elif fu is False:
            out["StrokeColor"] = "Swatch/None"
        elif fu is None:
            out.update(StrokeWeight=None, StrokeColor=None)
        elif fuchi(now) and out.get("FillColor"):                 # 太らせた線の色も、字の色に合わせる
            out["StrokeColor"] = col
        return out

    # ------------------------------------------------ 登録・直し・削除
    def _clean_name(self, kind, name, prefix="", old=None):
        name = re.sub(r"[\t\r\n]+", " ", name or "").strip()
        if not name:
            raise IdmlError("スタイルの名前を入れる")
        if len(name) > 80 or re.search(r"[:\x00-\x1f\[\]]", name) or name.startswith("$ID"):
            raise IdmlError("スタイルの名前に「:」「[」「]」は使えない（80字まで）")
        full = prefix + name
        if full != old and full in self.d.styles(KIND[kind]):
            raise IdmlError("同じ名前の%s「%s」がもうある" % (NAME[kind], name))
        return full, KIND[kind] + "/" + full.replace("%", "%25").replace(":", "%3a")

    def op_style_add(self, kind, name, base=None, values=None, at=None):
        """スタイルを登録する。段落スタイルは base（元にするスタイル）と違う値だけを持つ。
        at があれば、その段落・字にすぐ付ける。 段落 {sid, para, para2}、字 {sid, a:[段落, 字], b:[段落, 字]}"""
        if kind not in KIND:
            raise IdmlError("スタイルの種類が違う")
        full, ref = self._clean_name(kind, name)
        S = self.d.styles(KIND[kind])
        none = NOPARA if kind == "p" else NOSTYLE
        bref = self.d.style_ref(KIND[kind], base) if base else none
        now = self._resolved(kind, bref)
        at_ = self._attrs({k: v for k, v in (values or {}).items() if v is not None and v != ""}, now)
        if kind == "p":
            at_ = self._differ(at_, now)
        if kind == "c" and not at_ and not base:
            raise IdmlError("大きさ・書体・色・傍点などを、1つは決める")
        self._fit_indent(at_, now)
        like = S[unesc(bref)] if unesc(bref) in S and not unesc(bref).startswith("$ID/[") else next((e for n, e in S.items() if not n.startswith("$ID/[")), S[unesc(none)])
        root = S[unesc(none)].getparent()
        e = ET.Element(KIND[kind], {"Self": ref, "Name": full})
        for k in META:
            if like.get(k) is not None:
                e.set(k, like.get(k))
        e.set("Imported", "false")
        if kind == "p":
            e.set("NextStyle", ref)
        for k, v in (("KeyboardShortcut", "0 0"), ("ExtendedKeyboardShortcut", "0 0 0")):
            if like.get(k) is not None:
                e.set(k, v)
        u = like.get("StyleUniqueId")
        if u is not None:
            e.set("StyleUniqueId", "$ID/" if u in ("", "$ID/") else str(uuid.uuid4()))
        sib = like if like.getparent() is root else [x for x in root if x.tag == KIND[kind]][-1]
        _put(e, sib, before=False)
        ind = _sib_indent(e)
        pr = ET.SubElement(e, "Properties")
        b = ET.SubElement(pr, "BasedOn", {"type": "string" if unesc(bref).startswith("$ID/[") else "object"})
        b.text = unesc(bref) if unesc(bref).startswith("$ID/[") else bref
        ET.SubElement(pr, "PreviewColor", {"type": "enumeration"}).text = "Nothing"
        _fix_tails(e, ind + "\t")
        _fix_tails(pr, ind + "\t\t")
        _set_props(e, at_)
        self.d.touch("Resources/Styles.xml")
        msg = "%s「%s」を登録する" % (NAME[kind], full)
        if at:
            self._settle()
            if kind == "p":
                a, b = int(at["para"]), int(at.get("para2", at["para"]))
                for k in range(a, b + 1):
                    self._put_para_style(at["sid"], k, full)
                self._want_par(at["sid"], a)
                msg += "（選んだ%s段落に付ける）" % ("" if a == b else "%d " % (b - a + 1))
            else:
                self._char_run(at["sid"], at["a"], at["b"], dict(style=full))
                msg += "（選んだ字に付ける）"
        return msg

    @staticmethod
    def _differ(at, now):
        """now と同じ値を除く。"""
        out = {}
        for k, v in at.items():
            w = now.get(k)
            try:
                same = abs(float(v) - float(w)) < 5e-4
            except (TypeError, ValueError):
                same = v == w
            if not same:
                out[k] = v
        if "AppliedFont" in out and "FontStyle" in at:             # 書体と太さは組で持つ
            out["FontStyle"] = at["FontStyle"]
        if "StrokeWeight" in at and ("StrokeWeight" in out or "StrokeColor" in out):
            out.update(StrokeWeight=at["StrokeWeight"], StrokeColor=at["StrokeColor"])
        elif fuchi(now) is False and at.get("StrokeColor") == "Swatch/None":
            out.pop("StrokeColor", None)
        return out

    @staticmethod
    def _fit_indent(at, now):
        if "FirstLineIndent" in at or "LeftIndent" in at:
            f, l = [float(at.get(k) if at.get(k) is not None else now.get(k, 0) or 0) for k in ("FirstLineIndent", "LeftIndent")]
            if f + l < -1e-6:
                raise IdmlError("1行目の字下げをマイナスにするときは、行の頭の字下げを同じ分だけ大きくする")

    def op_style_edit(self, kind, name, values=None, rename=None):
        """登録してあるスタイルの中身か名前を変える。使っている所は全部変わる。"""
        old = self.style_get(kind, name)
        ref = self.d.style_ref(KIND[kind], name)
        if unesc(ref).startswith("$ID/["):
            raise IdmlError("このスタイルは直せない")
        now = self._resolved(kind, ref)
        at = self._attrs(values or {}, now)
        self._fit_indent(at, now)
        e = self.d.styles(KIND[kind])[unesc(ref)]
        if at:
            _set_props(e, at)
            self.d.touch("Resources/Styles.xml")
        pre = unesc(ref).rpartition(":")[0]
        pre += ":" if pre else ""
        msg = "%s「%s」を直す" % (NAME[kind], old["name"].replace("$ID/NormalParagraphStyle", "基本段落"))
        if rename is not None and pre + rename != unesc(ref):
            if old["fixed"]:
                raise IdmlError("このスタイルの名前は変えられない")
            full, new = self._clean_name(kind, rename, pre, unesc(ref))
            if new != ref:
                e.set("Self", new)
                e.set("Name", full)
                self.d.touch("Resources/Styles.xml")
                for el, k in self._refs(ref):
                    if k is None:
                        el.text = el.text.replace(ref, new)
                    else:
                        el.set(k, new)
                msg += "（名前を「%s」に）" % full
        elif not at:
            raise IdmlError("変えた所がない")
        return msg

    def _refs(self, ref):
        """スタイルを指している所 [(要素, 属性の名前か None)]。見つけた部品には、触った印を付ける。"""
        out = []
        raw = escape(ref, {'"': "&quot;", "'": "&apos;"}).encode()
        for n, data in self.d.parts.items():
            if not n.endswith(".xml") or n.startswith("META-INF") or n != "Resources/Styles.xml" and raw not in data and ref.encode() not in data:
                continue
            for e in self.d.tree(n).getroot().iter():
                if not isinstance(e.tag, str):
                    continue
                hit = [(e, k) for k, v in e.attrib.items() if v == ref and k != "Self"]
                if e.text and len(e.text) < len(ref) + 40 and e.text.strip() == ref:
                    hit.append((e, None))
                if hit:
                    out += hit
                    self.d.touch(n)
        return out

    def op_style_delete(self, kind, name):
        """どこでも使っていないスタイルを消す。"""
        ref = self.d.style_ref(KIND[kind], name)
        if unesc(ref).startswith("$ID/"):
            raise IdmlError("このスタイルは消せない")
        e = self.d.styles(KIND[kind])[unesc(ref)]
        R = [(x, k) for x, k in self._refs(ref) if x is not e]
        if R:
            kin = sum(x.tag in ("BasedOn",) or k == "NextStyle" for x, k in R)
            raise IdmlError("「%s」は %d か所で使っているので消せない%s" % (unesc(ref), len(R), "（元にしているスタイルが %d）" % kin if kin else ""))
        _remove(e)
        self.d.touched = {"Resources/Styles.xml"}
        return "%s「%s」を消す" % (NAME[kind], unesc(ref))

    def _put_para_style(self, sid, para, style):
        """段落にスタイルを付ける。スタイルと同じ値の直接の指定は外し、後でスタイルを直したときに付いて来るようにする。"""
        st, ps, para = self._para(sid, para)
        st.set_paragraph_style(para, style)
        if not self.frames[sid]["flow"]:                          # 1行ずつ置いた枠では、空白の大きさが位置を決めているので触らない
            return
        now = self._resolved("p", self.d.style_ref("ParagraphStyle", style))
        for p in {id(a.psr): a.psr for a in st.paragraphs()[para].atoms}.values():
            self._drop_same(p, now, {})
            for c in p.findall("CharacterStyleRange"):
                cs = self.doc.style(c.get("AppliedCharacterStyle") or NOSTYLE)
                self._drop_same(c, now, dict(cs, **own(p)))
        self.d.touch(st.part)

    def _drop_same(self, el, now, other):
        o = own(el)
        keys = [k for k in PARA if k in o and k not in other]
        gone = [k for k in keys if k not in self._differ({k: str(o[k])}, now)]
        line = {k: str(o[k]) for k in ("StrokeWeight", "StrokeColor") if k in o}      # 太らせる線は、太さと色を組で比べる
        if line and not any(k in other for k in ("StrokeWeight", "StrokeColor")):
            n0 = {k: now.get(k) for k in line}
            if fuchi(line) and len(line) == 2:
                same = fuchi(now) and line["StrokeColor"] == n0["StrokeColor"] and abs(float(line["StrokeWeight"]) - float(n0["StrokeWeight"])) < 5e-4
            else:                                                  # 太らせない指定
                same = not fuchi(now) and line.get("StrokeColor") in (None, "Swatch/None", n0.get("StrokeColor")) and "StrokeColor" in line
            gone += list(line) if same else []
        if ("AppliedFont" in o) != ("AppliedFont" in gone) and "FontStyle" in gone:
            gone.remove("FontStyle")                              # 書体だけが残ると、太さの名前が合わなくなる
        if gone:
            _set_props(el, dict.fromkeys(gone))

    # ------------------------------------------------ 一部の字だけの書式
    def _effective(self, c, csr, ov):
        """字に効いている値。ov は、これから付ける属性。"""
        a = dict(c["attr"])
        a.update(self.doc.style(ov.get("AppliedCharacterStyle") or (csr.get("AppliedCharacterStyle") if csr is not None else None) or NOSTYLE))
        o = own(csr) if csr is not None else {}
        for k, v in ov.items():
            o.pop(k, None)
            if v is not None:
                o[k] = float(v) if k in LIMIT else v
        a.update(o)
        return a

    def _char_attrs(self, c, csr, values, placed):
        """1つの範囲に付ける属性を決める。"""
        v = dict(values)
        ov = {}
        if v.pop("clear", False):
            ov.update({k: None for k in CLEAR if not (placed and k in ("PointSize", "BaselineShift"))}, AppliedCharacterStyle=NOSTYLE)
        if "style" in v:
            n = v.pop("style")
            ref = self.d.style_ref("CharacterStyle", n) if n else NOSTYLE
            ov["AppliedCharacterStyle"] = ref
            for k in self.doc.style(ref):                          # スタイルで決まる値は、直接の指定を外す
                if k in CLEAR:
                    ov[k] = None
            if "AppliedFont" in ov or "FontStyle" in ov:
                ov.update(AppliedFont=None, FontStyle=None)
        bold, kenten = v.pop("bold", None), v.pop("kenten", None)
        now = self._effective(c, csr, ov)
        if v:
            ov.update(self._attrs(v, now))
            now = self._effective(c, csr, ov)
        if kenten is not None:
            ov["KentenKind"] = "KentenSesameDot" if kenten else None
            if not kenten and self._effective(c, csr, ov).get("KentenKind", "None") != "None":
                ov["KentenKind"] = "None"
        if bold is True and not is_bold(now):
            have = self._weights(now.get("AppliedFont"))
            w = next((x for x in THICK if x in have), None)
            ov.update(dict(FontStyle=w) if w else self._attrs(dict(Fuchi=True), now))
        elif bold is False and is_bold(now):
            ov.update(StrokeWeight=None, StrokeColor=None)
            if BOLD.match(now.get("FontStyle") or ""):
                have = self._weights(now.get("AppliedFont"))
                ov["FontStyle"] = None
                q = self._effective(c, csr, ov).get("FontStyle") or ""
                if BOLD.match(q) or have and q not in have:
                    ov["FontStyle"] = next((x for x in PLAIN if x in have), "Regular")
            if fuchi(self._effective(c, csr, ov)):
                ov["StrokeColor"] = "Swatch/None"
        return ov

    def _char_run(self, sid, a, b, values):
        if sid not in self.cols:
            raise IdmlError("本文がない")
        (k, i), (k2, j) = [int(x) for x in a], [int(x) for x in b]
        if (k2, j) < (k, i):
            (k, i), (k2, j) = (k2, j), (k, i)
        if not 0 <= k <= k2 < max(len(self.cols[sid]), 1) or not self.cols[sid]:
            raise IdmlError("段落がない")
        n, word = 0, ""
        for q in range(k, k2 + 1):
            c = self.cols[sid][q]
            s, e = i if q == k else 0, j if q == k2 else len(c["text"])
            if s >= e:
                continue
            word = word or c["text"][s:e]
            if c["ok"]:
                if n and q > k:
                    self._settle()                                # 前の行を書き直したので、今の位置を読み直す
                    c = self.cols[sid][q]
                n += self._char_placed(sid, c, range(s, e), values)
            else:
                n += self._char_flow(sid, c, s, e, values)
        if not n:
            raise IdmlError("書式を付ける字を選ぶ")
        return word.replace("\ufffc", ""), n

    def _char_placed(self, sid, c, on, values):
        """1行ずつ置いた行：語の場所を守って書き直す。on は字の番号の集まり。"""
        ws = self._model(sid, c)
        self._mark_joins(c, ws)
        hit = []
        for w, v in zip(ws, c["words"]):
            hit += [(w, q) for q, x in zip(w["chars"], v["idx"]) if x in on]
        if not hit:
            return 0
        rubied = {id(q[1]) for _, q in hit if q[1] is not None and q[1].get("RubyFlag", "0") != "0"}
        hit += [(w, q) for w in ws for q in w["chars"] if id(q[1]) in rubied and not any(q is y for _, y in hit)]
        ovs, big = {}, c["size"]
        for _, q in hit:
            ov = ovs.setdefault(id(q[1]), self._char_attrs(c, q[1], values, True))
            q[2], a = ov, self._effective(c, q[1], ov)
            q[3] = dict(a, **{k: q[3][k] for k in ("_ruby", "_id") if k in q[3]})
            big = max(big, float(a.get("PointSize", 12)))
        first = min((w for w, _ in hit), key=lambda w: w["start"])
        self._write(sid, c, ws, big)
        self.want.append((sid, c["para"], first["start"] + .1))
        return len(hit)

    def _char_flow(self, sid, c, s, e, values):
        """折り返して流れる本文：字の範囲を切り分けて付ける。"""
        st = self.d.story(sid)
        ps = st.paragraphs()
        base = sum(len(p.atoms) for p in ps[:c["para"]])
        at = st.atoms()
        s, e = base + s, base + e
        rb = lambda x: x.csr is not None and x.csr.get("RubyFlag", "0") != "0"
        while s > base and rb(at[s]) and at[s - 1].csr is at[s].csr:      # ルビの付いた字は、その範囲ごと
            s -= 1
        while e < len(at) and rb(at[e - 1]) and at[e].csr is at[e - 1].csr and at[e].kind == "char":
            e += 1
        G = []
        for x in at[s:e]:
            if x.kind != "char":
                continue
            if x.slot != "text" or len(x.node) or x.node.getparent() is not x.csr:
                raise IdmlError("自動番号・リンクの中の字には付けられない")
            if G and G[-1][0] is x.node:
                G[-1][2] = x.off + 1
            else:
                G.append([x.node, x.off, x.off + 1])
        done, n = [], 0
        for node, lo, hi in G:
            csr = node.getparent()
            ov = self._char_attrs(c, csr, values, False)
            mid = st._isolate_node(node, csr, lo, hi)
            _set_props(mid, ov)
            done.append(mid)
            n += hi - lo
        for mid in done:
            self._tidy(mid)
        self.d.touch(st.part)
        return n

    @staticmethod
    def _tidy(a):
        """となりと同じ書式なら、1つの範囲にまとめる。"""
        from chuuki import look
        ok = lambda x: x is not None and x.tag == "CharacterStyleRange" and x.get("RubyFlag", "0") == "0" and all(
            y.tag in ("Content", "Br") and not len(y) for y in _kids(x))
        for a, b in ((a, a.getnext()), (a.getprevious(), a)):
            if a is None or b is None or a.getparent() is None or b.getparent() is None or not ok(a) or not ok(b) or look(a) != look(b):
                continue
            ind = a.text
            for x in _kids(b):
                k = _kids(a)
                if k and k[-1].tag == x.tag == "Content":
                    k[-1].text = (k[-1].text or "") + (x.text or "")
                    b.remove(x)
                else:
                    a.append(x)
            _fix_tails(a, ind)
            _remove(b)
            return Sutairu._tidy(a)

    def op_char_formats(self, values, words=(), paras=()):
        """選んだ語 [[本文, 行, 語], ...] と段落 [[本文, 段落], ...] の、全部の字の書式を一度に変える。values は char.format と同じ。"""
        if not values:
            raise IdmlError("書式を決める")
        n, last, P = 0, None, self._by_para(words)
        whole = {(s, int(p)) for s, p in paras}
        for s, p in sorted(whole | set(P)):
            if not 0 <= p < len(self.cols.get(s, ())):
                raise IdmlError("段落がない")
            c = self.cols[s][p]
            if not c["ok"]:
                try:
                    n += self._char_flow(s, c, 0, len(c["text"]), values)
                except IdmlError as e:
                    raise IdmlError("段落「%s」：%s" % (c["text"].replace("\ufffc", "")[:12], e))
                self._want_par(s, p)
                continue
            if last == s:
                self._settle()                                    # 前の行を書き直したので、今の位置を読み直す
                c = self.cols[s][p]
            pick = range(len(c["words"])) if (s, p) in whole else sorted(P[s, p])
            at = [c["words"][k]["start"] + .1 for k in pick]
            keep = list(self.want)
            n += self._char_placed(s, c, {i for k in pick for i in c["words"][k]["idx"]}, values)
            self.want = keep + [(s, p, y) for y in at]
            last = s
        if not n:
            raise IdmlError("書式を付ける字を選ぶ")
        return "選んだ %d か所（%d 字）を %s" % (sum(map(len, P.values())) + len(whole), n, self._said(values))

    def op_para_styles(self, paras, style):
        """選んだ段落 [[本文, 段落], ...] の段落スタイルを、一度に変える。"""
        L = sorted({(s, int(p)) for s, p in paras})
        if not L:
            raise IdmlError("段落を選ぶ")
        for s, p in L:
            self.op_para_style(s, p, style)
        return "%d 段落のスタイルを「%s」に" % (len(L), style)

    def op_char_format(self, sid, a, b, values):
        """a=[段落, 字] から b=[段落, 字] までの字の書式を変える。
        values：bold・kenten（真偽）、clear（書式を外す）、style（文字スタイルの名前。空なら外す）と、初めに挙げた書式。"""
        if not values:
            raise IdmlError("書式を決める")
        word, n = self._char_run(sid, a, b, values)
        return "「%s」（%d 字）を %s" % (word.replace("\n", "")[:12] + ("…" if len(word) > 12 else ""), n, self._said(values))

    @staticmethod
    def _said(values):
        t = []
        for k, v in values.items():
            t.append({"bold": "太字" if v else "太字をやめる", "kenten": "傍点" if v else "傍点をやめる", "clear": "書式を外す",
                      "style": "文字スタイル「%s」" % v if v else "文字スタイルを外す", "PointSize": "大きさ %s" % v, "FillColor": "色 %s" % str(v).split("/")[-1],
                      "AppliedFont": "書体 %s" % v}.get(k, None if k == "FontStyle" else "%s %s" % (LABEL.get(k, k), v)))
        return "・".join(x for x in t if x)

    # ------------------------------------------------ 文章の画面に渡す、字の書式
    def face_runs(self, c):
        """段落の基本と違う字の範囲 [{a, b, f}]。f は b 太字・k 傍点・z 大きさ・c 色・p 上付き下付き・g 書体・s 文字スタイル。"""
        if len(c["chars"]) != len(c["text"]):
            return []
        base, memo, out = c["attr"], {}, []
        for i, (_, a) in enumerate(c["chars"]):
            if id(a) not in memo:
                f = {}
                if is_bold(a) != is_bold(base):
                    f["b"] = int(is_bold(a))
                if a.get("KentenKind", "None") != "None":
                    f["k"] = 1
                if abs(a.get("PointSize", 12) - base.get("PointSize", 12)) > .01:
                    f["z"] = round(a.get("PointSize", 12), 2)
                if a.get("FillColor") != base.get("FillColor"):
                    f["c"] = self.doc.colors.get(a.get("FillColor"), "#000000")
                if a.get("Position", "Normal") in ("Superscript", "Subscript"):
                    f["p"] = a["Position"][:3]
                if a.get("AppliedFont") != base.get("AppliedFont"):
                    f["g"] = a.get("AppliedFont") or ""
                n = unesc(a.get("_cs") or "")
                if n and not n.startswith("$ID/["):
                    f["s"] = n
                memo[id(a)] = f
            f = memo[id(a)]
            if out and out[-1]["b"] == i and out[-1]["f"] == f:
                out[-1]["b"] = i + 1
            elif f:
                out.append(dict(a=i, b=i + 1, f=f))
        return out

    # ------------------------------------------------ 変える前に、響く所を調べる
    def _look_all(self):
        out = {}
        for sid, cs in self.cols.items():
            F = self.frames[sid]["F"]
            for c in cs:
                memo = {}
                for _, a in c["chars"]:
                    memo.setdefault(id(a), a)
                pg = {F[x["f"]][0][0] for x in c["lines"] if x["f"] is not None}
                out[sid, c["para"]] = ([_plain_look(a) for a in ([c["attr"]] + list(memo.values()))], pg)
        return out

    def _style_sigs(self):
        out = {}
        for k, kind in KIND.items():
            for n, e in self.d.styles(kind).items():
                a = self._resolved(k, e.get("Self"))
                out[k, n] = _plain_look(a) + "".join(_plain_look(self.doc.style(x[0])) for x in a.get("_grep", []))
        return out

    def style_try(self, op, **args):
        """試しに直し、響く段落・頁・あふれ・頁数を数えてから、元に戻す。"""
        if not op.startswith("style."):
            raise IdmlError("試せるのは、スタイルの直しだけ")
        keep = self._state(), list(self.undo_), list(self.redo_), self.picked
        A, sa, p0, o0 = self._look_all(), self._style_sigs(), len(self.doc.pages), sum(self.over.values())
        try:
            msg = self.run(op, **args)
            B, sb, p1, o1 = self._look_all(), self._style_sigs(), len(self.doc.pages), sum(self.over.values())
            hit = [k for k in B if k in A and A[k][0] != B[k][0]]
            pages = sorted(set().union(*[A[k][1] | B[k][1] for k in hit]) if hit else [])
            names = [self.doc.pages[n]["name"] for n in pages if n < len(self.doc.pages)]
            gone = {k for k in sb if sa.get(k) != sb[k] and k in sa}
            other = 0                                             # 表の中と、親頁の柱など
            for sid, st, cell in self._texts_all():
                if cell or sid not in self.cols:
                    for p in st.paragraphs():
                        other += ("p", p.style) in gone or any(("c", unesc(x.csr.get("AppliedCharacterStyle"))) in gone for x in p.atoms if x.csr is not None)
        finally:
            self._load(keep[0])
            self.undo_, self.redo_, self.picked = keep[1:]
        return dict(msg=msg, paras=len(hit), pages=names, other=other, kin=max(0, len(gone) - (self.brought["replaced"] if op == "style.import" else 1)), p0=p0, p1=p1, o0=o0, o1=o1)
