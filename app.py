"""云端启动器。

仓库里只放一个打包文件 habitat_bundle.b64（zip+base64），启动时解到临时目录，
再把真正的界面跑起来。这样做的原因很现实：这套系统有十几个模块，
逐文件提交容易出现版本不同步，打包成一份可以保证云端与本地完全一致。

运行：streamlit run app.py（Streamlit Cloud 会自动执行本文件）
"""
import base64
import io
import pathlib
import runpy
import sys
import tempfile
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
BUNDLE = HERE / "habitat_bundle.b64"
TARGET = pathlib.Path(tempfile.gettempdir()) / "habitat_agent_code"


def unpack() -> pathlib.Path:
    TARGET.mkdir(parents=True, exist_ok=True)
    marker = TARGET / ".stamp"
    if marker.exists():
        return TARGET
    if not BUNDLE.exists():
        raise FileNotFoundError("缺少 habitat_bundle.b64，无法启动")
    raw = base64.b64decode(BUNDLE.read_bytes())
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        z.extractall(TARGET)
    marker.write_text("ok", encoding="utf-8")
    return TARGET


code_dir = unpack()
if str(code_dir) not in sys.path:
    sys.path.insert(0, str(code_dir))
runpy.run_path(str(code_dir / "app.py"), run_name="__main__")
