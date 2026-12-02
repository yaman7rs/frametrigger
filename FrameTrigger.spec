# PyInstaller recipe: python -m PyInstaller --noconfirm FrameTrigger.spec
from PyInstaller.utils.hooks import collect_data_files

datas = collect_data_files("customtkinter")                       # CustomTkinter's themes and fonts
datas += [("frametrigger/official/bundled", "frametrigger/official/bundled")]  # shipped official setups
datas += [("frametrigger/resources", "frametrigger/resources")]                # icon

a = Analysis(["run_frametrigger.py"], pathex=["."], datas=datas, hiddenimports=[], excludes=["pytest"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="FrameTrigger", console=False, upx=False,
          version=None, icon="frametrigger/resources/icon.ico")
