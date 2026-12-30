# Instalação silenciosa do GLPI Agent com o pacote em que este script está.
# O ambiente (homologação ou produção) é o do pacote: cada build aponta para um portal.
# Uso, no PowerShell como administrador (troque D:\ pelo local do pacote):
#   powershell -ExecutionPolicy Bypass -File "D:\InstaladorGLPI\_internal\instalar-silencioso.ps1"

$ErrorActionPreference = 'Stop'

$identidade = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $identidade.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Warning 'Abra o PowerShell como administrador e rode novamente.'
    exit 2
}

$pacote = Split-Path -Parent $PSScriptRoot
# O nome do executável leva a tag da release (ex.: InstaladorGLPIv1.0.0.exe).
$nomeExe = @(Get-ChildItem -LiteralPath $pacote -Filter 'InstaladorGLPI*.exe' -File | Select-Object -ExpandProperty Name)
if (-not $nomeExe) {
    Write-Warning "Executável InstaladorGLPI não encontrado em $pacote."
    exit 3
}
# Duas versões na mesma pasta também misturam a pasta _internal.
if ($nomeExe.Count -gt 1) {
    Write-Warning "Há mais de uma versão do instalador em ${pacote}: $($nomeExe -join ', '). Extraia só uma versão em uma pasta nova e rode novamente."
    exit 3
}

# O instalador só roda de uma pasta que apenas administradores podem alterar.
$destinoBase = Join-Path $env:ProgramFiles 'InstaladorGLPI'
$data = Get-Date -Format 'yyyyMMdd-HHmmss'
if ($pacote.TrimEnd('\').StartsWith($env:ProgramFiles.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
    $pasta = $pacote
} else {
    $pasta = Join-Path $destinoBase $data
    Write-Host "Copiando o pacote para $pasta..."
    New-Item -ItemType Directory -Path $pasta -Force | Out-Null
    Copy-Item -Path (Join-Path $pacote '*') -Destination $pasta -Recurse -Force
}

$exe = Join-Path $pasta $nomeExe[0]
$log = Join-Path $destinoBase "instalacao-$data.log"
New-Item -ItemType Directory -Path $destinoBase -Force | Out-Null

Write-Host "Iniciando instalação silenciosa em $env:COMPUTERNAME..."
Write-Host "Log: $log"
$processo = Start-Process -FilePath $exe -WorkingDirectory $pasta -ArgumentList "--silent --log-file `"$log`"" -PassThru

$lidas = 0
do {
    $terminou = $processo.WaitForExit(1000)
    if (Test-Path -LiteralPath $log -PathType Leaf) {
        try {
            $linhas = @(Get-Content -LiteralPath $log -Encoding UTF8)
            $linhas | Select-Object -Skip $lidas
            $lidas = $linhas.Count
        } catch {
            # Outro programa pode bloquear o log por um instante; a próxima leitura mostra o que faltou.
        }
    }
} until ($terminou)

$codigo = $processo.ExitCode
Write-Host "Instalador encerrado. Código de saída: $codigo"
switch ($codigo) {
    0 { Write-Host 'Agente instalado ou reconfigurado. Confira no GLPI se o horário do último inventário avançou.' }
    2 { Write-Warning 'Faltaram privilégios administrativos.' }
    3 { Write-Warning 'Confira a conexão com o GLPI e o prazo da autorização, e tente novamente.' }
    5 { Write-Warning 'O instalador não conseguiu criar o arquivo de log.' }
    6 { Write-Warning "O pacote precisa estar em $destinoBase." }
    default { Write-Warning 'Confira a última etapa exibida acima antes de tentar novamente.' }
}
exit $codigo
