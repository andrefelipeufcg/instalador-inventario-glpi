# Roteiro de instalação silenciosa do GLPI Agent — Produção

Este roteiro baixa automaticamente a release estável marcada como **Latest**, verifica o ZIP e executa o instalador sem janela. Não é preciso digitar uma opção nem uma tag no PowerShell. A aprovação individual continua sendo feita no GLPI de produção. Para testes, use o [roteiro de homologação](ROTEIRO-INSTALACAO-SILENCIOSA-HOMOLOGACAO.md).

## 1. Prepare o GLPI

1. Abra **Configurar > Instalador do inventário** no GLPI de produção. Se **Configurar** não estiver disponível, procure o atalho em outro menu.
2. Peça a um administrador para conferir se **Aceitar solicitações** está ligado e se o bloco de destino está ativo, associado ao cliente OAuth correto e liberado para o seu perfil ativo. Para aprovar pelo código, o técnico não precisa de acesso à administração nem de ver **Instalações pendentes**.
3. Deixe a tela de aprovação aberta. Se já houver outra instalação em andamento, não inicie uma segunda.

Não é necessário desinstalar o agente. Se ele já estiver instalado, a rotina vai reconfigurá-lo para o destino que você aprovar.

## 2. Baixe e execute o script

Baixe o arquivo `instalar-silencioso-windows-producao.ps1` da release **Latest**, na seção **Assets**. Abra o **PowerShell como administrador** e rode a linha abaixo; ajuste o caminho se o arquivo não estiver em **Downloads**. Se o repositório mudar, ajuste `$Repositorio` na primeira linha do script.

```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\instalar-silencioso-windows-producao.ps1"
```

No **Prompt de Comando (cmd) como administrador**, use:

```bat
powershell -ExecutionPolicy Bypass -File "%USERPROFILE%\Downloads\instalar-silencioso-windows-producao.ps1"
```

Se o terminal de administrador foi aberto com outra conta, troque `$env:USERPROFILE` ou `%USERPROFILE%` pelo caminho completo da sua pasta, por exemplo `C:\Users\<usuário>\Downloads`.

**Ou em uma linha, sem baixar o arquivo `.ps1`.** O comando é o mesmo no PowerShell e no Prompt de Comando, sempre como administrador:

```powershell
powershell -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create((New-Object Net.WebClient).DownloadString('https://github.com/andrefelipeufcg/instalador-inventario-glpi/releases/latest/download/instalar-silencioso-windows-producao.ps1')))"
```

Se uma antiga tag `v0.0.0-teste-hom...` estiver marcada como **Latest**, o roteiro interrompe a execução. O repositório e o ZIP precisam estar acessíveis publicamente. A comparação do SHA-256 verifica se o ZIP baixado corresponde ao publicado, mas não substitui a assinatura do executável.

## 3. Aprove e confira o resultado

1. Quando o PowerShell mostrar **Código de aprovação**, informe o código em **Código exibido no instalador** no GLPI de produção e clique em **Conferir computador**.
2. Confira o computador, escolha a área e o bloco e clique em **Autorizar instalação**. Faça a aprovação em até **10 minutos** após o envio da solicitação.
3. Volte ao mesmo PowerShell. Ele mostra as etapas e o código de saída. O log fica no caminho indicado no terminal.
4. Se o código for `0`, confira em **Ativos > Computadores** no GLPI se o **horário do último inventário** avançou. O código `0` confirma que a rotina do instalador terminou, não que o GLPI recebeu o inventário. Se o código for diferente de `0`, confira a última etapa registrada antes de tentar novamente.