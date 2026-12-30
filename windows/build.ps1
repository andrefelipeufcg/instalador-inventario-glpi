param([string]$Portal = $env:PROVISIONING_URL, [switch]$PrepareOnly)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$uri = $null
if (![Uri]::TryCreate($Portal, 'Absolute', [ref]$uri) -or $uri.Scheme -ne 'https' -or
    $uri.UserInfo -or $uri.Query -or $uri.Fragment -or $uri.AbsolutePath -notmatch '^(/[A-Za-z0-9._~-]+)*/?$') {
    throw 'Informe a URL HTTPS pública do GLPI (origem, ou origem mais o caminho do plugin), sem usuário ou parâmetros.'
}
$version = '1.21'
$name = "GLPI-Agent-$version-x64.msi"
$expected = '152bd777abc5a6d0e8a1f163af25c6b8c166f47895d115076b480863a5f0de6c'
New-Item -ItemType Directory -Path files,build -Force | Out-Null
$msi = Join-Path files $name
if (!(Test-Path -LiteralPath $msi)) {
    $temp = Join-Path files "$name.download"
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/glpi-project/glpi-agent/releases/download/$version/$name" -OutFile $temp
    if ((Get-FileHash $temp).Hash -ne $expected) { throw 'Hash incorreto no download.' }
    Move-Item -LiteralPath $temp -Destination $msi -Force
}
if ((Get-FileHash $msi).Hash -ne $expected) { throw 'MSI diferente da versão homologada para este build.' }
@{portal=$uri.GetLeftPart('Path').TrimEnd('/'); msi=$name; sha256=$expected} | ConvertTo-Json | Set-Content -Encoding Ascii build/public.json
if ($PrepareOnly) { return }
python -m PyInstaller --clean --noconfirm windows/InstaladorGLPI.spec
if ($LASTEXITCODE) { throw 'PyInstaller falhou.' }
