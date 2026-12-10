"""云端启动器。

仓库只放这一个文件：启动时把打包好的代码下载下来、解到临时目录，再跑真正的界面。
十几个模块互相引用，逐文件提交容易版本不同步，打包成一份能保证云端跑的就是本地验证过的那份。

代码包地址失效时页面会直接报错，不会假装跑起来。换包只需改 BUNDLE_URL 和 BUNDLE_VERSION。
"""
import io
import pathlib
import runpy
import sys
import tempfile
import urllib.request
import zipfile

BUNDLE_URL = "https://aka.doubaocdn.com/s/8GyhIBsvbV"
BUNDLE_VERSION = "v4-20261210"
TARGET = pathlib.Path(tempfile.gettempdir()) / "habitat_agent_code"
MARKER = TARGET / ".stamp"


def fetch_bundle(timeout: int = 90) -> bytes:
    req = urllib.request.Request(BUNDLE_URL, headers={"User-Agent": "habitat-agent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def unpack() -> pathlib.Path:
    """MARKER 文件里存版本号：版本不一致就重新解包，防止云端拿到上一次的旧代码。"""
    if MARKER.exists() and MARKER.read_text(encoding="utf-8").strip() == BUNDLE_VERSION \
            and (TARGET / "app.py").exists():
        return TARGET
    TARGET.mkdir(parents=True, exist_ok=True)
    data = fetch_bundle()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        if "app.py" not in names or "ontology.yaml" not in names:
            raise RuntimeError("代码包内容不对，缺少 app.py 或 ontology.yaml")
        z.extractall(TARGET)
    MARKER.write_text(BUNDLE_VERSION, encoding="utf-8")
    return TARGET


try:
    code_dir = unpack()
except Exception as exc:  # noqa: BLE001
    import streamlit as st

    st.error(f"代码包下载失败：{exc}")
    st.caption("代码包放在临时地址上。若已失效，请把源码直接提交进仓库，或重新发布代码包后改 BUNDLE_URL。")
    st.stop()

if str(code_dir) not in sys.path:
    sys.path.insert(0, str(code_dir))
runpy.run_path(str(code_dir / "app.py"), run_name="__main__")
