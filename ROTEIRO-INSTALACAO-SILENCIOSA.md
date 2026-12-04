# Roteiro de instalação silenciosa do GLPI Agent

Este roteiro baixa a release marcada como **Latest** no GitHub, verifica o ZIP, extrai o pacote e executa o instalador sem janela. O log aparece no mesmo PowerShell. A aprovação continua sendo feita no GLPI.

## 1. Prepare o GLPI

1. Abra **Configurar > Instalador do inventário** (ou procure o atalho em outro menu, se **Configurar** não estiver disponível). Também é possível abrir diretamente a [tela de aprovação da homologação](https://centraldeservicos.hom.sti.ufcg.edu.br/plugins/instaladorinventarioplugin/aprove).
2. Peça a um administrador para conferir se **Aceitar solicitações** está ligado e se o bloco de teste está ativo, associado ao cliente OAuth correto e liberado para o seu perfil ativo. Para aprovar pelo código, o técnico não precisa de acesso à administração nem de ver **Instalações pendentes**.
3. Deixe a tela de aprovação aberta. Se já houver outra instalação em andamento, não inicie uma segunda.

Não é necessário desinstalar o agente. Se ele já estiver instalado, o teste vai reconfigurá-lo para o destino que você aprovar. Use uma máquina de teste se não quiser mudar a configuração atual.

## 2. Baixe, extraia e execute

Abra o **PowerShell como administrador** e cole o bloco inteiro. Não precisa navegar até uma pasta específica. Se o repositório mudar, ajuste `$Repositorio` na primeira linha.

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

    Write-Host 'Consultando a release mais recente no GitHub...'
    $release = Invoke-RestMethod `
        -Uri "https://api.github.com/repos/$dono/$nome/releases/latest" `
        -Headers @{ Accept = 'application/vnd.github+json' } `
        -TimeoutSec 30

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

    $pasta = Join-Path $env:TEMP "GLPI-$([guid]::NewGuid().ToString('N'))"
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

A release precisa oferecer suporte a `--log-file`, disponível desde a `hom8`. O roteiro consulta o GitHub sem autenticação, portanto o repositório e o ZIP precisam estar acessíveis publicamente. A comparação do SHA-256 verifica se o ZIP baixado corresponde ao publicado, mas não substitui a assinatura do executável.

## 3. Aprove e confira o resultado

1. Quando o PowerShell mostrar **Código de aprovação**, informe o código em **Código exibido no instalador** e clique em **Conferir computador**. Se estiver usando uma versão antiga que não mostra o código (como a `hom8`), a aprovação silenciosa depende de um operador com acesso à fila **Instalações pendentes**.
2. Confira o computador, escolha a área e o bloco e clique em **Autorizar instalação**. Faça a aprovação em até **10 minutos** após o envio da solicitação.
3. Volte ao mesmo PowerShell. Ele mostra as etapas e o código de saída. O log fica no caminho indicado no terminal.
4. Se o código for `0`, confira em **Ativos > Computadores** no GLPI se o **horário do último inventário** avançou. O código `0` confirma que a rotina do instalador terminou, não que o GLPI recebeu o inventário. Se o código for diferente de `0`, confira a última etapa registrada antes de tentar novamente.