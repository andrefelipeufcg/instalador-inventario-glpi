# Roteiro de instalação silenciosa do GLPI Agent — Homologação

Use este roteiro em uma máquina de teste autorizada. Ele aceita apenas pré-releases publicadas com tag `vX.Y.Z-hom`. Para produção, use o [roteiro de produção](ROTEIRO-INSTALACAO-SILENCIOSA-PRODUCAO.md).

## 1. Prepare o GLPI de homologação

Abra **Configurar > Instalador do inventário** ou a tela de aprovação da homologação (`https://<endereço-do-glpi>/plugins/instaladorinventarioplugin/aprove`). Peça a um administrador para conferir se **Aceitar solicitações** está ligado e se o bloco de teste está ativo, associado ao cliente OAuth correto e liberado para seu perfil ativo. Não inicie duas instalações no mesmo PC. Se já houver um agente instalado, ele será reconfigurado para o destino aprovado.

## 2. Baixe e execute o script

Baixe o arquivo `instalar-silencioso-windows-homologacao.ps1` da pré-release de homologação, na seção **Assets**. Abra o **PowerShell como administrador** e rode a linha abaixo, substituindo `v1.0.0-hom` pela tag exata da pré-release; ajuste o caminho se o arquivo não estiver em **Downloads**. Sem a tag no comando, o script pergunta.

```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\instalar-silencioso-windows-homologacao.ps1" v1.0.0-hom
```

No **Prompt de Comando (cmd) como administrador**, use:

```bat
powershell -ExecutionPolicy Bypass -File "%USERPROFILE%\Downloads\instalar-silencioso-windows-homologacao.ps1" v1.0.0-hom
```

Se o terminal de administrador foi aberto com outra conta, troque `$env:USERPROFILE` ou `%USERPROFILE%` pelo caminho completo da sua pasta, por exemplo `C:\Users\<usuário>\Downloads`.

**Ou em uma linha, sem baixar o arquivo `.ps1`.** O comando é o mesmo no PowerShell e no Prompt de Comando, sempre como administrador. Substitua `v1.0.0-hom` pela tag exata da pré-release **nos dois lugares**, no endereço e no final (`latest` não funciona aqui, porque não inclui pré-releases):

```powershell
powershell -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create((New-Object Net.WebClient).DownloadString('https://github.com/andrefelipeufcg/instalador-inventario-glpi/releases/download/v1.0.0-hom/instalar-silencioso-windows-homologacao.ps1'))) v1.0.0-hom"
```

O repositório e o ZIP precisam estar acessíveis publicamente. A verificação SHA-256 confirma que o ZIP corresponde ao publicado, mas não substitui a assinatura do executável.

## 3. Aprove e confira o resultado

1. Quando o PowerShell mostrar **Código de aprovação**, informe-o em **Código exibido no instalador** no GLPI de homologação e clique em **Conferir computador**.
2. Confira o computador, escolha a área e o bloco e clique em **Autorizar instalação** em até **10 minutos**.
3. Confira o log no mesmo PowerShell. Se o código de saída for `0`, confirme em **Ativos > Computadores** se o **horário do último inventário** avançou. O código `0` não confirma que o GLPI recebeu o inventário. Em caso de erro, confira a última etapa registrada antes de tentar novamente.