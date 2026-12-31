# -*- coding: utf-8 -*-
"""shashin.py  写真（jpg・png・pdf）を、IDML に埋め込む1頁の PDF にする。Pillow と pypdf だけを使う（配れる条件の部品）。"""
import glob
import io
import os
import sys
import zlib

from idml_core import IdmlError

for _w in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ブラウザ版", "部品", "py", "pypdf-*.whl")):
    sys.path.append(_w)


def to_pdf(raw, w, h):
    """(PDF の中身, 幅pt, 高さpt)。絵は w×h に収まる大きさの頁にする。"""
    if b"%PDF" in raw[:1024]:
        return _from_pdf(raw)
    from PIL import Image, ImageOps
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        turned = im.getexif().get(0x0112, 1) != 1
        icc = im.info.get("icc_profile")
        if im.format == "JPEG" and not turned and im.mode in ("L", "RGB", "CMYK"):
            data, filt = raw, "/DCTDecode"                       # そのまま入れる（画質が落ちない）
            inv = im.mode == "CMYK" and "adobe" in im.info
        else:
            im = ImageOps.exif_transpose(im)
            if im.mode.startswith("I"):                          # 16bit の灰色
                im, icc = im.point(lambda v: v / 256).convert("L"), None
            if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, "white")
                bg.paste(im, mask=im.getchannel("A"))
                im = bg
            elif im.mode not in ("L", "RGB"):
                im, icc = im.convert("RGB"), None
            data, filt, inv = zlib.compress(im.tobytes(), 6), "/FlateDecode", False
    except Exception:
        raise IdmlError("写真として読めない（jpg・png・pdf）")
    n = {"L": 1, "RGB": 3, "CMYK": 4}[im.mode]
    if icc and icc[16:20] != {1: b"GRAY", 3: b"RGB ", 4: b"CMYK"}[n]:
        icc = None
    s = min(w / im.width, h / im.height)
    pw, ph = im.width * s, im.height * s
    dev = {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}[n]
    c = b"q %.4f 0 0 %.4f 0 0 cm /I Do Q" % (pw, ph)
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 %.4f %.4f]/Resources<</XObject<</I 5 0 R>>>>/Contents 4 0 R>>" % (pw, ph),
            _stream("", c),
            _stream("/Type/XObject/Subtype/Image/Width %d/Height %d/BitsPerComponent 8/ColorSpace%s/Filter%s%s" % (
                im.width, im.height, "[/ICCBased 6 0 R]" if icc else dev, filt, "/Decode[1 0 1 0 1 0 1 0]" if inv else ""), data)]
    if icc:
        objs.append(_stream("/N %d/Alternate%s/Filter/FlateDecode" % (n, dev), zlib.compress(icc)))
    out, pos = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for k, o in enumerate(objs, 1):
        pos.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (k, o)
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % p for p in pos)
    out += b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    return bytes(out), pw, ph


def _stream(head, data):
    return b"<<" + head.encode() + b"/Length %d>>\nstream\n" % len(data) + data + b"\nendstream"


def _from_pdf(raw):
    try:
        from pypdf import PdfReader, PdfWriter
        w = PdfWriter()
        p = w.add_page(PdfReader(io.BytesIO(raw)).pages[0])
        if p.rotation:
            p.transfer_rotation_to_content()
        p.mediabox = p.cropbox
        b = p.mediabox
        out = io.BytesIO()
        w.write(out)
        return out.getvalue(), float(b.width), float(b.height)
    except Exception:
        raise IdmlError("この PDF は読めない（鍵がかかっているか、壊れている）")
