from pathlib import Path
import json
root = Path(SPECPATH)
metadata = root / 'build' / 'public.json'
public = json.loads(metadata.read_text(encoding='utf-8'))
msi = public['msi']
if msi != Path(msi).name or not msi.endswith('-x64.msi'):
    raise ValueError("Nome do MSI inválido.")
# Grava somente os três valores públicos no módulo compilado do aplicativo.
settings = tuple(public[key] for key in ('portal', 'msi', 'sha256'))
(root / 'build' / 'release_settings.py').write_text(
    'SETTINGS = ' + repr(settings) + '\n', encoding='utf-8')
a = Analysis(
    ['main.py'],
    pathex=[str(root / 'build')],
    binaries=[],
    datas=[(str(root / 'files' / msi), 'files'), (str(root / 'instalar-silencioso.ps1'), '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='InstaladorGLPI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    manifest='app.manifest',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='InstaladorGLPI',
)
