# -*- coding: utf-8 -*-
"""kyotsu.py  画面から来る命令のうち、PC 版（app.py）とブラウザ版（web_api.py）で同じもの。"""
import byouga
import sousa
import tenken
import torikomi
from idml_core import IdmlError

S = dict(doc=None, name="", koz=True, plan=[], saved=0, src=None)


def open_(path, name, log=None):
    """log があれば控えからの続き（まだ保存していない扱い）。"""
    sousa.koz_on(S["koz"])
    d = sousa.Shimen(path)
    if log:
        d.log = list(log)
    S.update(doc=d, name=name, plan=[], saved=-1 if log else 0, src=None)


def source(path, name):
    """スタイルを取り込む元の IDML を開き、一覧を返す。"""
    if S["doc"] is None:
        raise IdmlError("ファイルを開いていない")
    S["src"] = torikomi.open_source(path, name)
    return S["doc"].style_source(S["src"])


def view():
    d = S["doc"]
    if d is None:
        return dict(open=False)
    return dict(open=True, name=S["name"], koz=S["koz"], colors=d.doc.colors, pages=[byouga.page(d, n) for n in range(len(d.doc.pages))],
                size=[[p["w"], p["h"], p["name"]] for p in d.doc.pages], log=[x["msg"] for x in d.log],
                undo=len(d.undo_), redo=len(d.redo_), over=sum(d.over.values()), dirty=len(d.undo_) != S["saved"],
                pick=d.picked, clip=bool(d.clip), guides=d.guides(), margins=d.margins(), gpick=d.gpick, styles=d.style_names(), cstyles=d.char_style_names(), readonly=sum(1 for c in d.cols.values() for x in c if not x["ok"]), plan=S["plan"])


def do(cmd, a):
    d = S["doc"]
    if cmd == "close":
        S["doc"] = d = S["src"] = None
    elif cmd != "view":
        if d is None:
            raise IdmlError("ファイルを開いていない")
        d.grow = bool(a.get("grow"))
        if cmd == "op":
            args = a.get("args", {})
            if a["op"] == "story.write":                 # 保存した後の続きは、まとめない（保存していない印が出るように）
                args["merge"] = bool(args.get("merge")) and len(d.undo_) != S["saved"]
            d.run(a["op"], **args)
            if a["op"] == "story.write":
                return dict(view(), story=d.story_view(args["sid"]))
        elif cmd == "copy":
            d.copy(a.get("words", ()), a.get("ids", ()))
        elif cmd == "find":                              # 誌面を変えない命令は、結果だけを返す
            h, cell = d.find(a["q"])
            return dict(hits=h, cell=cell)
        elif cmd == "story":
            return d.story_view(a["sid"])
        elif cmd == "hint":
            return d.note_hint(**a)
        elif cmd == "styles":
            return d.style_list()
        elif cmd == "style":
            return d.style_get(**a)
        elif cmd == "look":
            return d.look_get(**a)
        elif cmd == "style_try":
            return d.style_try(a["op"], **a["args"])
        elif cmd.startswith("src_"):                     # ほかの誌面からの取り込み
            if S["src"] is None:
                raise IdmlError("取り込む元のファイルを、もう一度選ぶ")
            if cmd == "src_list":
                return d.style_source(S["src"])
            args = dict(pack=S["src"].pack(a["picks"]), picks=a["picks"])
            if cmd == "src_try":
                t = d.style_try("style.import", **args)
                return dict(t, **{"with": d.brought})
            d.run("style.import", **args)
        elif cmd == "check":
            return dict(found=tenken.run(d))
        elif cmd == "undo":
            d.undo()
        elif cmd == "redo":
            d.redo()
        elif cmd == "font":
            S["koz"] = bool(a["koz"])
            sousa.koz_on(S["koz"])
            d.layout()
        elif cmd == "plan":                              # 直しの案（Claude などが作った JSON）
            S["plan"] = [dict(x, state="") for x in sousa.check_plan(a["plan"])]
        elif cmd == "plan_do":
            x = S["plan"][int(a["i"])]
            if a["yes"]:
                d.run_plan(x)
            x["state"] = "済" if a["yes"] else "見送り"
        else:
            raise IdmlError("命令 %s はない" % cmd)
    return view()
