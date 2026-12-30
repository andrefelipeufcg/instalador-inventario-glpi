from pathlib import Path
import json
import os
import re
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)
pasta = Path(SPECPATH)
root = pasta.parent
# A tag da release entra no nome do executável (ex.: InstaladorGLPIv1.0.0.exe).
versao = os.environ.get('INSTALADOR_VERSAO', '')
if not re.fullmatch(r'[A-Za-z0-9._-]*', versao):
    raise ValueError("Versão do instalador inválida.")
# Propriedades > Detalhes do .exe: a tag fica em "Versão do produto"; "Versão do arquivo" só aceita números.
numeros = re.match(r'v(\d+)\.(\d+)\.(\d+)', versao)
numeros = tuple(int(n) for n in numeros.groups()) + (0,) if numeros else (0, 0, 0, 0)
if max(numeros) > 0xFFFF:
    raise ValueError("Versão do instalador inválida.")
versao_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numeros, prodvers=numeros),
    kids=[StringFileInfo([StringTable('041604B0', [
        StringStruct('FileDescription', 'Instalador do inventário GLPI'),
        StringStruct('FileVersion', versao or 'desenvolvimento'),
        StringStruct('ProductName', 'Instalador do inventário GLPI'),
        StringStruct('ProductVersion', versao or 'desenvolvimento'),
        StringStruct('OriginalFilename', f'InstaladorGLPI{versao}.exe'),
    ])]), VarFileInfo([VarStruct('Translation', [0x0416, 1200])])])
metadata = root / 'build' / 'public.json'
public = json.loads(metadata.read_text(encoding='utf-8'))
msi = public['msi']
if msi != Path(msi).name or not msi.endswith('-x64.msi'):
    raise ValueError("Nome do MSI inválido.")
# Grava somente os três valores públicos no módulo compilado do aplicativo.
settings = tuple(public[key] for key in ('portal', 'msi', 'sha256'))
(root / 'build' / 'release_settings.py').write_text(
    'SETTINGS = ' + repr(settings) + '\nVERSAO = ' + repr(versao) + '\n', encoding='utf-8')
a = Analysis(
    [str(pasta / 'main.py')],
    pathex=[str(root), str(root / 'build')],  # O pairing.py, comum ao Linux, fica na raiz.
    binaries=[],
    datas=[(str(root / 'files' / msi), 'files'), (str(pasta / 'instalar-silencioso.ps1'), '.')],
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
    name='InstaladorGLPI' + versao,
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
    manifest=str(pasta / 'app.manifest'),
    version=versao_info,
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
