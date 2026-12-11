# Roteiro de instalação silenciosa do GLPI Agent — Homologação

Use este roteiro em uma máquina de teste autorizada. Ele aceita apenas pré-releases publicadas com tag `vX.Y.Z-hom`. Para produção, use o [roteiro de produção](ROTEIRO-INSTALACAO-SILENCIOSA-PRODUCAO.md).

## 1. Prepare o GLPI de homologação

Abra **Configurar > Instalador do inventário** ou a [tela de aprovação da homologação](https://centraldeservicos.hom.sti.ufcg.edu.br/plugins/instaladorinventarioplugin/aprove). Peça a um administrador para conferir se **Aceitar solicitações** está ligado e se o bloco de teste está ativo, associado ao cliente OAuth correto e liberado para seu perfil ativo. Não inicie duas instalações no mesmo PC. Se já houver um agente instalado, ele será reconfigurado para o destino aprovado.

## 2. Baixe, extraia e execute

Abra o **PowerShell como administrador**, cole o bloco inteiro e informe a tag exata quando solicitado, por exemplo `v1.0.0-hom`.

```powershell
$Repositorio = 'https://github.com/andrefelipeufcg/instalador-inventario-glpi'
$NomeZip = 'InstaladorGLPI-Windows-x64.zip'

& {
    $ErrorActionPreference = 'Stop'

    $identidade = [Security.Principal.WindowsIdentity]::GetCurrent()
    $usuario = [Security.Principal.WindowsPrincipal]::new($identidade)
    if (-not $usuario.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Abra o PowerShell como administrador e rode novamente.'
    }

    $repo = $Repositorio.TrimEnd('/')
    if ($repo -notmatch '^https://github\.com/([A-Za-z0-9_-]+)/([A-Za-z0-9_.-]+)$') {
        throw 'Informe um repositório no formato https://github.com/dono/repositorio.'
    }
    $dono = $Matches[1]
    $nome = $Matches[2]

    $tag = (Read-Host 'Informe a tag exata de homologação (ex.: v1.0.0-hom)').Trim()
    if ($tag -cnotmatch '^v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)-hom$') {
        throw 'Tag inválida. Use o formato vX.Y.Z-hom.'
    }

    Write-Host "Consultando a pré-release $tag no GitHub..."
    $release = Invoke-RestMethod `
        -Uri "https://api.github.com/repos/$dono/$nome/releases/tags/$tag" `
        -Headers @{ Accept = 'application/vnd.github+json' } `
        -TimeoutSec 30

    if ($release.draft -or -not $release.prerelease -or $release.tag_name -cne $tag) {
        throw 'A release não é a pré-release publicada para a tag de homologação informada. Nenhum pacote foi baixado.'
    }

    $asset = $release.assets |
        Where-Object { $_.name -eq $NomeZip -and $_.state -eq 'uploaded' } |
        Select-Object -First 1

    if (-not $asset) {
        throw "A release $($release.tag_name) não contém $NomeZip."
    }
    if ($asset.digest -notmatch '^sha256:[0-9a-fA-F]{64}$') {
        throw 'O GitHub não informou o SHA-256 do ZIP. A instalação não será iniciada.'
    }
    $shaEsperado = $asset.digest.Substring(7)

    $base = Join-Path $env:ProgramFiles 'InstaladorGLPI'
    New-Item -ItemType Directory -Path $base -Force | Out-Null
    $pasta = Join-Path $base ([guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $pasta | Out-Null
    $zip = Join-Path $pasta $NomeZip
    $extraido = Join-Path $pasta 'pacote'
    $log = Join-Path $pasta 'instalacao.log'

    Write-Host "Baixando $NomeZip da release $($release.tag_name)..."
    Invoke-WebRequest -UseBasicParsing -Uri $asset.browser_download_url -OutFile $zip -TimeoutSec 600

    Write-Host 'Verificando o SHA-256 do pacote...'
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $shaEsperado) {
        throw 'O SHA-256 não confere. A instalação não será iniciada.'
    }

    Write-Host 'Extraindo o pacote...'
    Expand-Archive -LiteralPath $zip -DestinationPath $extraido

    $exe = Get-ChildItem -LiteralPath $extraido -Filter 'InstaladorGLPI.exe' -File -Recurse |
        Select-Object -First 1
    if (-not $exe -or -not (Test-Path -LiteralPath (Join-Path $exe.DirectoryName '_internal') -PathType Container)) {
        throw 'Pacote incompleto: executável ou pasta _internal não encontrado.'
    }

    Write-Host "Iniciando instalação silenciosa em $env:COMPUTERNAME..."
    Write-Host "Log: $log"
    $processo = Start-Process -FilePath $exe.FullName `
        -WorkingDirectory $exe.DirectoryName `
        -ArgumentList "--silent --log-file `"$log`"" `
        -PassThru

    $lidas = 0
    do {
        $terminou = $processo.WaitForExit(1000)
        if (Test-Path -LiteralPath $log -PathType Leaf) {
            $linhas = @(Get-Content -LiteralPath $log -Encoding UTF8)
            $linhas | Select-Object -Skip $lidas
            $lidas = $linhas.Count
        }
    } until ($terminou)

    $codigo = $processo.ExitCode
    # O pacote não é mais necessário; o log permanece na mesma pasta.
    Remove-Item -LiteralPath $zip, $extraido -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "Instalador encerrado. Código de saída: $codigo"
    if ($codigo -eq 0) {
        Write-Host 'Agente instalado ou reconfigurado. Confira no GLPI se o inventário chegou.'
    } elseif ($codigo -eq 5) {
        Write-Warning 'O instalador não conseguiu criar o arquivo de log.'
    } else {
        Write-Warning 'Confira a última etapa exibida antes de tentar novamente.'
    }
}
```

O repositório e o ZIP precisam estar acessíveis publicamente. A verificação SHA-256 confirma que o ZIP corresponde ao publicado, mas não substitui a assinatura do executável.

## 3. Aprove e confira o resultado

1. Quando o PowerShell mostrar **Código de aprovação**, informe-o em **Código exibido no instalador** no GLPI de homologação e clique em **Conferir computador**.
2. Confira o computador, escolha a área e o bloco e clique em **Autorizar instalação** em até **10 minutos**.
3. Confira o log no mesmo PowerShell. Se o código de saída for `0`, confirme em **Ativos > Computadores** se o **horário do último inventário** avançou. O código `0` não confirma que o GLPI recebeu o inventário. Em caso de erro, confira a última etapa registrada antes de tentar novamente.