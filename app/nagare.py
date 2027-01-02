# -*- coding: utf-8 -*-
"""nagare.py  つながった本文の頁（あふれたら頁を足す・間に頁を足す・頁を抜いてつなぎ直す）。Shimen に混ぜて使う。"""
import copy

from idml_core import IdmlError

GROW = ("para.", "note.", "text.", "story.", "style.", "char.")                          # あふれたときに頁を足してよい操作
MAX_GROW = 20


class Nagare:
    def _can_grow(self, sid):
        """本文があふれたとき、頁を足してよい本文か（つながった枠か、頁いっぱいの枠）。"""
        f = self.frames.get(sid)
        if not f or not f["items"] or any(it["tag"] != "TextFrame" or it["el"].getparent().tag != "Spread" for _, it in f["items"]):
            return False
        n, it = f["items"][-1]
        p = self.doc.pages[n]
        return len(f["items"]) > 1 or f["flow"] and it["w"] * it["h"] > .4 * p["w"] * p["h"] or it["w"] * it["h"] > .5 * p["w"] * p["h"]

    def _grow(self, op_name, over):
        """あふれが増えた本文に、無くなるまで頁を足す。足した頁の数を返す。"""
        n = 0
        more = lambda: [k for k, v in self.over.items() if k in over and v > over[k]]
        while self.grow and op_name.startswith(GROW) and more():
            sid = next((k for k in more() if self._can_grow(k)), None)
            if sid is None:
                break
            if n >= MAX_GROW:
                raise IdmlError("本文が枠から大きくあふれる（%d 頁足しても足りない）" % n)
            try:
                self._link_page(sid)
            except IdmlError as e:
                raise IdmlError("本文が枠からあふれるが、頁を足せない：%s" % e)
            self._settle()
            n += 1
        return n

    def _link_page(self, sid, after=None):
        """本文 sid の after 頁（省くと最後の頁）の後ろに、枠のつながった頁を足す。"""
        F = self.frames[sid]["items"]
        if after is None:
            after = F[-1][0]
        here = [it["id"] for n, it in F if n == after]
        b = self._book()
        num = self._numbers(b)[after] + 1
        size = {}
        for n, it in F:
            size[n] = size.get(n, 0) + it["w"] * it["h"]
        # 手本の頁：左右が同じ側、枠がいちばん広い、近い、の順に選ぶ
        model = min(size, key=lambda n: (b["facing"] and b["pages"][n]["side"] != num % 2, -round(size[n] / max(size.values()), 1), abs(n - after)))
        src = b["pages"][model]
        olds = [next((e for e in src["items"] if e.get("Self") == it["id"]), None) for n, it in F if n == model]
        if any(e is None for e in olds):
            raise IdmlError("本文の枠がグループの中にある")
        el, new = copy.deepcopy(src["el"]), [copy.deepcopy(e) for e in olds]
        m = self._renew([el] + new)
        v = (el.get("OverrideList") or "").split()
        el.set("OverrideList", " ".join(x for a, c in zip(v[::2], v[1::2]) if c in m for x in (a, m[c])))
        n0, prev = self.d.item(here[-1])
        nxt = prev.get("NextTextFrame", "n")
        chain = [prev] + new
        for x, y in zip(chain, chain[1:]):
            x.set("NextTextFrame", y.get("Self"))
            y.set("PreviousTextFrame", x.get("Self"))
        new[-1].set("NextTextFrame", nxt)
        self.d.touch(n0)
        if nxt != "n":
            n1, e = self.d.item(nxt)
            e.set("PreviousTextFrame", new[-1].get("Self"))
            self.d.touch(n1)
        order = [e.get("Self") for e in src["items"]]           # 重なりの順は手本のまま
        back = {c: a for a, c in m.items()}
        i = self._sec_of(b, after)
        b["pages"].insert(after + 1, dict(src, el=el, items=sorted(new, key=lambda e: order.index(back[e.get("Self")])), dirty=True))
        b["lens"][i] += 1
        self._rebuild(b)

    def _thread_on(self, page):
        """頁にある、ほかの頁とつながった本文の印。"""
        return next((sid for sid, f in self.frames.items() if len({n for n, _ in f["items"]}) > 1 and any(n == page for n, _ in f["items"])
                     and all(it["tag"] == "TextFrame" for _, it in f["items"])), None)

    def _unlink(self, items):
        """消す頁の枠を本文のつながりから抜き、前後をつなぎ直す。文字はほかの枠へ流れる。"""
        fr, kept = {x.get("Self"): x for e in items for x in e.iter("TextFrame")}, set()
        for x in fr.values():
            p, last = x.get("PreviousTextFrame", "n"), x
            if p in fr:
                continue                                       # 続きの枠は、はじめの枠と一緒に扱う
            while last.get("NextTextFrame", "n") in fr:
                last = fr[last.get("NextTextFrame")]
            n = last.get("NextTextFrame", "n")
            if p == "n" and n == "n":
                continue
            for a, k, v in ((p, "NextTextFrame", n), (n, "PreviousTextFrame", p)):
                if a != "n":
                    part, e = self.d.item(a)
                    e.set(k, v)
                    self.d.touch(part)
            x.set("PreviousTextFrame", "n")
            last.set("NextTextFrame", "n")
            kept.add(x.get("ParentStory"))
        return kept
