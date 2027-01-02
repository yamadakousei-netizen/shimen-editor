# -*- coding: utf-8 -*-
"""peiji.py  頁の操作（写しを足す・白紙を足す・消す・入れかえる）。Shimen に混ぜて使う。

見開きは、頁番号の偶数・奇数で左右が決まる InDesign の並べ方に合わせて組み直す。
今の並びがこの決まりで説明できないファイルでは、壊さないように止める。
"""
import copy
import re

from lxml import etree as ET

from idml_core import IdmlError, PKG, _fix_tails, _num, _put, _remove
from idml_yomu import ap, mat, mul

KEEP = ("Properties", "FlattenerPreference")               # 見開きそのものの設定
NG = {"Endnote": "後注", "HyperlinkTextSource": "リンク", "HyperlinkTextDestination": "リンクの先",
      "CrossReferenceSource": "相互参照", "XMLElement": "XML のタグ"}


def _n(x):
    s = "%.6f" % float(x)
    return s.rstrip("0").rstrip(".") or "0"


def _pts(e, m=(1, 0, 0, 1, 0, 0)):
    """部品（グループの中も）の点を、見開きの座標で。"""
    m = mul(m, mat(e.get("ItemTransform")))
    out = [ap(m, *map(float, p.get("Anchor").split())) for g in e.findall("Properties/PathGeometry") for p in g.iter("PathPointType")]
    for c in e:
        if isinstance(c.tag, str) and c.get("ItemTransform") and c.tag not in ("PDF", "Image", "EPS"):
            out += _pts(c, m)
    return out


class Peiji:
    # ------------------------------------------------ 新しい印（Self）
    def _next_id(self):
        if not self._idn:
            self._idn = max((int(m, 16) for p in self.d.parts.values() for m in re.findall(rb'Self="u([0-9a-f]+)', p)), default=0)
        self._idn += 1
        return "u%x" % self._idn

    def _renew(self, els):
        """写した部品に新しい印を付け、写しどうしの参照も付けかえる。"""
        m = {x.get("Self"): self._next_id() for e in els for x in e.iter() if isinstance(x.tag, str) and x.get("Self")}
        for e in els:
            for x in e.iter():
                if isinstance(x.tag, str):
                    for k, v in x.attrib.items():
                        if v in m:
                            x.set(k, m[v])
        return m

    # ------------------------------------------------ 今の並びを読む
    def _book(self):
        dm = self.d.tree("designmap.xml").getroot()
        secs = [e for e in dm if e.tag == "Section"]
        lens = [int(e.get("Length")) for e in secs]
        parts = [(n, self.d.tree(n).getroot().find("Spread")) for n in self._spread_parts()]
        dp = next(self.d.tree("Resources/Preferences.xml").getroot().iter("DocumentPreference"))
        facing = dp.get("FacingPages") == "true"
        pages, ref, layout, size = [], {}, [], set()
        for n, sp in parts:
            ps = sp.findall("Page")
            mine = []
            for p in ps:
                y0, x0, y1, x1 = map(float, p.get("GeometricBounds").split())
                m = mat(p.get("ItemTransform"))
                if m[:4] != (1, 0, 0, 1):
                    raise IdmlError("回した頁があるので、頁の組みかえはできない")
                size.add((round(x1 - x0, 2), round(y1 - y0, 2)))
                mine.append(dict(el=p, items=[], tf=p.get("ItemTransform"), org=(m[4] + x0, m[5] + y0), w=x1 - x0, h=y1 - y0))
            for e in sp:
                if not isinstance(e.tag, str) or e.tag == "Page" or e.tag in KEEP:
                    continue
                if e.tag == "Guide":
                    k = int(e.get("PageIndex") or 0)
                elif e.get("ItemTransform") and _pts(e):
                    q = _pts(e)
                    cx = (min(v[0] for v in q) + max(v[0] for v in q)) / 2
                    k = min(range(len(mine)), key=lambda i: abs(mine[i]["org"][0] + mine[i]["w"] / 2 - cx))
                else:
                    raise IdmlError("頁の組みかえで扱えない部品がある（%s）" % e.tag)
                mine[min(k, len(mine) - 1)]["items"].append(e)
            for q in mine:
                q["from"] = [v["org"] for v in mine]
            for i, q in enumerate(mine):
                side = 0 if not facing or (len(mine) == 2 and i == 0) or (len(mine) == 1 and sp.get("BindingLocation") == "1") else 1
                q["side"] = side
                if ref.setdefault(side, q["tf"]) != q["tf"]:
                    raise IdmlError("頁の置き方がそろっていないので、頁の組みかえはできない")
            layout.append([q["el"] for q in mine])
            pages += mine
        if len(size) > 1:
            raise IdmlError("大きさの違う頁があるので、頁の組みかえはできない")
        if facing and len(ref) < 2:                            # 片側の頁しか無いときは、親頁の見開きに合わせる
            for n in self.d.parts:
                if n.startswith("MasterSpreads/"):
                    q = [p.get("ItemTransform") for p in self.d.tree(n).getroot()[0].findall("Page")]
                    if len(q) == 2:
                        for i in (0, 1):
                            ref.setdefault(i, q[i])
                        break
        if not secs or sum(lens) != len(pages):
            raise IdmlError("節の設定が特別なので、頁の組みかえはできない")
        try:
            first = int(pages[0]["el"].get("Name"))
        except ValueError:
            raise IdmlError("頁番号が算用数字でないので、頁の組みかえはできない")
        b = dict(dm=dm, secs=secs, lens=lens, parts=parts, facing=facing, pages=pages, ref=ref, layout=layout, first=first)
        nums = self._numbers(b)
        if [str(v) for v in nums] != [p["el"].get("Name") for p in pages] or \
                [len(g) for g in self._groups(nums, facing)] != [len(x) for x in layout] or \
                (facing and any(p["side"] != v % 2 for p, v in zip(pages, nums))):
            raise IdmlError("頁の並べ方が特別なので、頁の組みかえはできない")
        return b

    @staticmethod
    def _numbers(b):
        out, n = [], b["first"]
        for i, (s, length) in enumerate(zip(b["secs"], b["lens"])):
            if i and s.get("ContinueNumbering") == "false":
                n = int(s.get("PageNumberStart"))
            out += range(n, n + length)
            n += length
        return out

    @staticmethod
    def _groups(nums, facing):
        out = []
        for k, v in enumerate(nums):
            if facing and v % 2 and out and len(out[-1]) == 1 and nums[out[-1][0]] % 2 == 0:
                out[-1].append(k)
            else:
                out.append([k])
        return out

    @staticmethod
    def _sec_of(b, page):
        k = 0
        for i, n in enumerate(b["lens"]):
            k += n
            if page < k:
                return i
        raise IdmlError("頁がない")

    # ------------------------------------------------ 並べ直して書く
    def _rebuild(self, b):
        pages, dm = b["pages"], b["dm"]
        nums = self._numbers(b)
        gs = self._groups(nums, b["facing"])
        while len(b["parts"]) < len(gs):
            b["parts"].append(self._new_spread(b))
        todo = []
        for i, (g, (n, sp)) in enumerate(zip(gs, b["parts"])):
            els = [pages[k]["el"] for k in g]
            old = b["layout"][i] if i < len(b["layout"]) else []
            same = len(els) == len(old) and all(x is y for x, y in zip(els, old)) and all(
                pages[k]["el"].get("Name") == str(nums[k]) and not pages[k].get("dirty") for k in g)
            if not same:
                todo.append((g, n, sp))
        for _, _, sp in todo:
            for e in list(sp):
                if isinstance(e.tag, str) and e.tag not in KEEP:
                    sp.remove(e)
        for n, sp in b["parts"][len(gs):]:                      # 余った見開きを消す
            e = next(x for x in dm if x.get("src") == n)
            _remove(e)
            self.d.remove_part(n)
        for g, n, sp in todo:
            self._move_guides(b, [pages[k] for k in g], [nums[k] for k in g])
            for k in g:
                sp.append(pages[k]["el"])
            for j, k in enumerate(g):
                p, side = pages[k], nums[k] % 2 if b["facing"] else 0
                tf = b["ref"].get(side)
                if tf is None:
                    raise IdmlError("反対側の頁の手本がないので、頁を足せない")
                y0, x0 = [float(v) for v in p["el"].get("GeometricBounds").split()[:2]]
                m = mat(tf)
                org = (m[4] + x0, m[5] + y0)
                dx, dy = org[0] - p["org"][0], org[1] - p["org"][1]
                p["el"].set("ItemTransform", tf)
                p["el"].set("Name", str(nums[k]))
                num = [x for x in p["el"].findall("Properties/Descriptor/ListItem") if x.get("type") == "long"]
                if len(num) == 1:
                    num[0].text = str(nums[k])
                for e in p["items"]:
                    if e.tag == "Guide":
                        e.set("PageIndex", str(j))
                    elif abs(dx) > 1e-6 or abs(dy) > 1e-6:
                        v = e.get("ItemTransform").split()
                        v[4], v[5] = _num(float(v[4]) + dx), _num(float(v[5]) + dy)
                        e.set("ItemTransform", " ".join(v))
                    sp.append(e)
            sp.set("PageCount", str(len(g)))
            if b["facing"]:
                sp.set("BindingLocation", "0" if nums[g[0]] % 2 else "1")
            _fix_tails(sp, sp.text if sp.text and not sp.text.strip() else "\n\t\t")
            self.d.touch(n)
        k = 0
        for s, length in zip(b["secs"], b["lens"]):
            if s.get("AlternateLayoutLength") == s.get("Length"):
                s.set("AlternateLayoutLength", str(length))
            s.set("Length", str(length))
            s.set("PageStart", pages[k]["el"].get("Self"))
            k += length
        self.d.touch("designmap.xml")

    def _move_guides(self, b, ps, nums):
        """頁の中のガイドの位置を、新しい見開きの原点から測り直す。"""
        from gaido import origin
        new = []
        for p, v in zip(ps, nums):
            tf = b["ref"].get(v % 2 if b["facing"] else 0)
            if tf is None:
                return                                          # このあとで、手本がないと止まる
            y0, x0 = [float(q) for q in p["el"].get("GeometricBounds").split()[:2]]
            new.append((mat(tf)[4] + x0, mat(tf)[5] + y0))
        form = lambda L: [dict(x=x, y=y) for x, y in L]
        for k, p in enumerate(ps):
            was = p["from"].index(p["org"])
            for e in p["el"].findall("Guide") + [e for e in p["items"] if e.tag == "Guide"]:
                h = e.get("Orientation") == "Horizontal"
                i = 1 if h else 0
                at = origin(self._ruler(), form(p["from"]), was, h) + float(e.get("Location") or 0) - p["org"][i]
                e.set("Location", _num(new[k][i] + at - origin(self._ruler(), form(new), k, h)))
                if e.get("PageIndex") in ("-1", "1") and e.getparent() is not None and e.getparent().tag == "Page":
                    e.set("PageIndex", "-1" if new[k][0] < -.5 else "1")

    def _new_spread(self, b):
        name, old = b["parts"][-1]
        t = copy.deepcopy(self.d.tree(name))
        sp = t.getroot().find("Spread")
        for e in list(sp):
            if isinstance(e.tag, str) and e.tag not in KEEP:
                sp.remove(e)
        _fix_tails(sp, sp.text)
        sid = self._next_id()
        sp.set("Self", sid)
        tf = [mat(x.get("ItemTransform")) for _, x in b["parts"][-2:]]
        gap = (tf[1][4] - tf[0][4], tf[1][5] - tf[0][5]) if len(tf) == 2 else (0, 2 * b["pages"][0]["w"] + 2 * b["pages"][0]["h"])
        v = old.get("ItemTransform").split()
        v[4], v[5] = _num(float(v[4]) + gap[0]), _num(float(v[5]) + gap[1])
        sp.set("ItemTransform", " ".join(v))
        part = "Spreads/Spread_%s.xml" % sid
        self.d.add_part(part, t, name)
        last = [x for x in b["dm"] if isinstance(x.tag, str) and x.tag == "{%s}Spread" % PKG][-1]
        _put(ET.Element("{%s}Spread" % PKG, {"src": part}), last, before=False)
        return part, self.d.tree(part).getroot().find("Spread")

    # ------------------------------------------------ 頁の本文
    def _texts(self, items, keep=()):
        """頁の枠と本文の印。ほかの頁とつながっていれば止める。keep は、ほかの頁に残る本文。"""
        fr = [x for e in items for x in e.iter("TextFrame", "EndnoteTextFrame")]
        ids = {x.get("Self") for x in fr}
        for x in fr:
            if x.tag == "EndnoteTextFrame":
                raise IdmlError("後注の頁は、写したり消したりできない")
            if any(x.get(k, "n") not in ids | {"n"} for k in ("PreviousTextFrame", "NextTextFrame")):
                raise IdmlError("前後の頁とつながった本文のある頁は、写せない。「白紙を足す」なら、本文のつながる頁が入る")
        out = []
        for x in fr:
            if x.get("ParentStory") not in out and x.get("ParentStory") not in keep:
                out.append(x.get("ParentStory"))
        for sid in out:
            for e in self.d.story(sid).el.iter():
                if isinstance(e.tag, str) and (e.tag in NG or e.get("ParentStory")):
                    raise IdmlError("%sのある頁は、写したり消したりできない" % NG.get(e.tag, "文字の中に枠"))
        return out

    def _story_list(self, dm, add=(), drop=()):
        v = [x for x in (dm.get("StoryList") or "").split() if x not in drop]
        dm.set("StoryList", " ".join(v + [x for x in add if x not in v]))

    # ------------------------------------------------ 操作
    def op_page_dup(self, page, blank=False):
        """頁の写しを、すぐ後ろに足す。blank=True なら中を空にする（枠だけ残る）。"""
        page = int(page)
        if blank and self._thread_on(page):                    # 本文が次の頁へ続く頁では、つながった頁を間に入れる
            self._link_page(self._thread_on(page), page)
            return "%s頁の後ろに、本文のつながる頁を足す" % self.doc.pages[page]["name"]
        b = self._book()
        i = self._sec_of(b, page)
        src = b["pages"][page]
        texts = self._texts(src["items"])
        el, items = copy.deepcopy(src["el"]), [copy.deepcopy(e) for e in src["items"]]
        st = [(self.d.story(s).part, copy.deepcopy(self.d.tree(self.d.story(s).part))) for s in texts]
        m = self._renew([el] + items + [t.getroot().find("Story") for _, t in st])
        el.set("OverrideList", " ".join(m.get(v, v) for v in (el.get("OverrideList") or "").split()))    # 親頁の部品との対
        last = [x for x in b["dm"] if isinstance(x.tag, str) and x.tag == "{%s}Story" % PKG][-1:]
        for part, t in st:
            sid = t.getroot().find("Story").get("Self")
            n = "Stories/Story_%s.xml" % sid
            self.d.add_part(n, t, part)
            _put(ET.Element("{%s}Story" % PKG, {"src": n}), last[0], before=False)
            self._story_list(b["dm"], add=[sid])
        b["pages"].insert(page + 1, dict(src, el=el, items=items, dirty=True))
        b["lens"][i] += 1
        name = src["el"].get("Name")
        self._rebuild(b)
        if blank:
            self._settle()
            self.op_page_clear(page + 1)
        return "%s頁の後ろに%sを足す" % (name, "白紙の頁" if blank else "写し")

    def op_page_delete(self, page):
        page = int(page)
        b = self._book()
        i = self._sec_of(b, page)
        if len(b["pages"]) == 1:
            raise IdmlError("最後の1頁は消せない")
        if b["lens"][i] == 1:
            raise IdmlError("節の最後の1頁は消せない")
        p = b["pages"].pop(page)
        texts = self._texts(p["items"], self._unlink(p["items"]))
        gone = {x.get("Self") for e in [p["el"]] + p["items"] for x in e.iter() if isinstance(x.tag, str) and x.get("Self")}
        for s in texts:
            st = self.d.story(s)
            gone |= {x.get("Self") for x in st.el.iter() if isinstance(x.tag, str) and x.get("Self")}
            _remove(next(x for x in b["dm"] if x.get("src") == st.part))
            self.d.remove_part(st.part)
        self._story_list(b["dm"], drop=texts)
        b["lens"][i] -= 1
        if p["el"].getparent() is not None:
            for e in [p["el"]] + p["items"]:
                _remove(e)
        name = p["el"].get("Name")
        for q in b["pages"]:                                    # 同じ見開きに残る頁も書き直す
            if q["el"].getparent() is None or any(q["el"] in x and p["el"] in x for x in b["layout"]):
                q["dirty"] = True
        self._rebuild(b)
        for n in self.d.parts:
            if n == "designmap.xml" or n.startswith(("Spreads/", "MasterSpreads/", "Stories/")):
                for x in self.d.tree(n).getroot().iter():
                    if isinstance(x.tag, str) and any(v in gone for v in x.attrib.values()):
                        raise IdmlError("ほかの所からこの頁への参照があるので、消せない（%s）" % x.tag.split("}")[-1])
        return "%s頁を消す" % name

    def op_page_move(self, page, to):
        """頁を to 番目（0から）へ移す。"""
        page, to = int(page), int(to)
        b = self._book()
        if not 0 <= to < len(b["pages"]) or to == page:
            raise IdmlError("その場所へは移せない")
        if self._sec_of(b, page) != self._sec_of(b, to):
            raise IdmlError("節をまたいでは移せない")
        p = b["pages"].pop(page)
        b["pages"].insert(to, p)
        name = p["el"].get("Name")
        self._rebuild(b)
        return "%s頁を%s頁の所へ移す" % (name, p["el"].get("Name"))
