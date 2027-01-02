# -*- coding: utf-8 -*-
"""web_api.py  ブラウザ版の受け口。web.js から call(命令, JSON) で呼ばれる。"""
import json
import os
import re
import traceback
import warnings

warnings.filterwarnings("ignore")
import byouga
import kumi
import kyotsu
from idml_core import IdmlError

kumi.BUNDLE.update(min="/w/min.otf", go="/w/go.otf")
byouga.RAW = {}                                          # 写真は中身だけ渡し、絵にするのは画面の側
kyotsu.S["koz"] = False


def write(path):
    if os.path.exists(path):
        os.remove(path)
    kyotsu.S["doc"].save(path)


def run(cmd, a):
    S = kyotsu.S
    if cmd == "open":
        kyotsu.open_("/w/in.idml", re.sub(r"\.idml$", "", a["name"], flags=re.I), a.get("log"))
        return kyotsu.view()
    if cmd == "src_open":
        return kyotsu.source("/w/src.idml", re.sub(r"\.idml$", "", a["name"], flags=re.I))
    if cmd in ("save", "draft"):
        if S["doc"] is None:
            raise IdmlError("ファイルを開いていない")
        write("/w/%s.idml" % cmd)
        if cmd == "save":
            S["saved"] = len(S["doc"].undo_)
        return dict(kyotsu.view() if cmd == "save" else {}, records=S["doc"].log, name=S["name"])
    return kyotsu.do(cmd, a)


def call(cmd, body):
    try:
        r = run(cmd, json.loads(body))
    except IdmlError as e:
        r = dict(error=str(e))
    except Exception as e:
        traceback.print_exc()
        r = dict(error="思わぬ誤り（元の状態に戻した）: %s" % e)
    return json.dumps(r, ensure_ascii=False)


def photo(key):
    return byouga.RAW[key]
