"""PPTX → PDF (LibreOffice UNO). 한글과 영문·숫자 사이에 LibreOffice가 자동으로 넣는 간격을 끄고 내보낸다.

PowerPoint는 이 간격을 넣지 않으므로, 끄는 쪽이 원래 디자인에 가깝다("2분 8초"가 "2 분 8 초"로 벌어지는 문제).
시스템 python3(LibreOffice pyuno 포함)로 실행:  python3 scripts/pptx_to_pdf.py deck.pptx out.pdf
"""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import uno
from com.sun.star.beans import PropertyValue


def _pv(name, value):
    p = PropertyValue()
    p.Name, p.Value = name, value
    return p


def _fix_text(obj):
    try:
        obj.setPropertyValue("ParaIsCharacterDistance", False)
    except Exception:
        pass
    try:
        en = obj.getText().createEnumeration()
    except Exception:
        return
    while en.hasMoreElements():
        para = en.nextElement()
        try:
            para.setPropertyValue("ParaIsCharacterDistance", False)
        except Exception:
            pass


def _walk(shapes):
    for i in range(shapes.getCount()):
        sh = shapes.getByIndex(i)
        st = sh.getShapeType()
        if st == "com.sun.star.drawing.GroupShape":
            _walk(sh)
        elif st == "com.sun.star.drawing.TableShape":
            model = sh.getPropertyValue("Model")
            for r in range(model.getRows().getCount()):
                for c in range(model.getColumns().getCount()):
                    _fix_text(model.getCellByPosition(c, r))
        else:
            _fix_text(sh)


def main(src: str, dst: str):
    src_url = Path(src).resolve().as_uri()
    dst_url = Path(dst).resolve().as_uri()
    pipe = f"diligent_{os.getpid()}"
    with tempfile.TemporaryDirectory(prefix="lo_uno_") as prof:
        env = dict(os.environ, SAL_USE_VCLPLUGIN="svp")
        proc = subprocess.Popen(
            ["soffice", f"-env:UserInstallation={Path(prof).as_uri()}", "--headless", "--invisible", "--norestore",
             "--nologo", f"--accept=pipe,name={pipe};urp;StarOffice.ComponentContext"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            local = uno.getComponentContext()
            resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
            ctx = None
            for _ in range(60):
                try:
                    ctx = resolver.resolve(f"uno:pipe,name={pipe};urp;StarOffice.ComponentContext")
                    break
                except Exception:
                    time.sleep(0.5)
            if ctx is None:
                raise RuntimeError("LibreOffice에 연결하지 못함")
            desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
            doc = desktop.loadComponentFromURL(src_url, "_blank", 0, (_pv("Hidden", True),))
            pages = doc.getDrawPages()
            for i in range(pages.getCount()):
                _walk(pages.getByIndex(i))
            masters = doc.getMasterPages()
            for i in range(masters.getCount()):
                _walk(masters.getByIndex(i))
            doc.storeToURL(dst_url, (_pv("FilterName", "impress_pdf_Export"),))
            doc.close(True)
            try:
                desktop.terminate()
            except Exception:
                pass
        finally:
            time.sleep(0.5)
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
    print("saved", dst)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
