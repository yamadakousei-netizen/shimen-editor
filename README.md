# 誌面エディタ（試作）

IDML を開き、写真と文字を頁の上で直す道具。ファイルは使う人の端末のブラウザの中だけで扱い、外へ送りません。
保存した IDML は、印刷に回す前に必ず InDesign で確かめてください。Adobe とは関係のない、個人の試作です。

## 使っている部品
Pyodide (MPL-2.0)、CPython (PSF)、lxml (BSD-3-Clause)、fontTools (MIT)、Pillow (MIT-CMU)、pypdf (BSD-3-Clause)、PDF.js (Apache-2.0)、
源ノ明朝・源ノ角ゴシック (SIL OFL 1.1)。Python の部品の条件文は各 whl の中、ほかは pdfjs/ と font/ にあります。
