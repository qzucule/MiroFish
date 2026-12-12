# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: gera um único executável MiroFish-Standalone (Windows .exe, macOS, Linux).
# Uso:  pyinstaller packaging/mirofish.spec --noconfirm

import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
icon = None
if sys.platform == "win32":
    icon = str(ROOT / "packaging" / "icon.ico")
elif sys.platform == "darwin":
    icon = str(ROOT / "packaging" / "icon.png")

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "mirofish" / "static"), "mirofish/static")],
    hiddenimports=[
        "waitress", "certifi", "olefile", "mailbox", "email.policy",
        "mirofish.server", "mirofish.services.graph", "mirofish.services.environment",
        "mirofish.services.simulation", "mirofish.services.report", "mirofish.services.interact",
        "mirofish.services.projects", "mirofish.services.sources", "mirofish.web", "mirofish.mock_llm",
    ],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "PIL", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="MiroFish-Standalone",
    debug=False,
    strip=False,
    upx=False,
    console=True,   # a janela mostra o endereço local; fechá-la termina a aplicação
    icon=icon,
)
