"""云端启动器。

仓库只放这个文件：启动时把打包好的代码下载下来、解到临时目录，再跑真正的界面。
之所以不逐文件提交，是因为这套系统十几个模块互相引用，分开拷容易版本不同步；
打包成一份，云端跑的就和本地验证过的完全一致。

代码包地址失效时，页面会直接报错，不会假装跑起来。
换地址只需改下面这一行，同时把新包重新发布。
"""
import io
import pathlib
import runpy
import sys
import tempfile
import urllib.request
import zipfile

BUNDLE_URL = "https://aka.doubaocdn.com/s/VhHVJL1mtm"
TARGET = pathlib.Path(tempfile.gettempdir()) / "habitat_agent_code"
MARKER = TARGET / ".stamp"


def fetch_bundle(timeout: int = 90) -> bytes:
    req = urllib.request.Request(BUNDLE_URL, headers={"User-Agent": "habitat-agent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def unpack() -> pathlib.Path:
    """解到临时目录；已有完整解包就直接用，避免每次重跑都重新下载。"""
    if MARKER.exists() and (TARGET / "app.py").exists():
        return TARGET
    TARGET.mkdir(parents=True, exist_ok=True)
    data = fetch_bundle()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        if "app.py" not in names or "ontology.yaml" not in names:
            raise RuntimeError("代码包内容不对，缺少 app.py 或 ontology.yaml")
        z.extractall(TARGET)
    MARKER.write_text("ok", encoding="utf-8")
    return TARGET


try:
    code_dir = unpack()
except Exception as exc:  # noqa: BLE001
    import streamlit as st

    st.error(f"代码包下载失败：{exc}")
    st.caption("代码包地址是临时的。若已失效，请把仓库里的源码改为直接提交，或重新发布代码包后修改 app.py 里的 BUNDLE_URL。")
    st.stop()

if str(code_dir) not in sys.path:
    sys.path.insert(0, str(code_dir))
runpy.run_path(str(code_dir / "app.py"), run_name="__main__")
