from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules

root = Path(SPECPATH).parents[1]
sys.path.insert(0, str(root / "backend"))
streamlit_datas, streamlit_binaries, streamlit_hidden = collect_all("streamlit")
cookies_datas, cookies_binaries, cookies_hidden = collect_all("streamlit_cookies_controller")
hidden = streamlit_hidden + cookies_hidden
for package in ("app.integrations", "app.credential_stores", "app.llm_providers"):
    hidden += collect_submodules(package)


def data_tree(source: Path, destination: str):
    return [
        (str(item), str(Path(destination) / item.relative_to(source).parent))
        for item in source.rglob("*")
        if item.is_file() and "tests" not in item.parts and "__pycache__" not in item.parts
    ]


datas = streamlit_datas + cookies_datas + data_tree(root / "backend" / "app", "backend/app")
datas += data_tree(root / "frontend", "frontend")
datas += data_tree(root / "plugins", "plugins")
datas += data_tree(root / ".apm", ".apm")

a = Analysis(
    [str(root / "packaging" / "windows" / "service.py")],
    pathex=[str(root / "backend")],
    binaries=streamlit_binaries + cookies_binaries,
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tests"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="verge-service",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="verge-service",
)
