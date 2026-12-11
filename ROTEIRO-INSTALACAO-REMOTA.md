# Roteiro: instalação silenciosa local, remota e em lote

Use este roteiro em produção ou homologação, apenas em computadores que você está autorizado a administrar. O instalador roda no PC a inventariar; o plugin do GLPI do mesmo ambiente aprova a solicitação. **O GLPI não copia o pacote nem inicia o executável remotamente.**

## 1. Escolha o ambiente e prepare o GLPI

| Ambiente | Pacote | Onde aprovar |
| --- | --- | --- |
| Produção | Release estável `vX.Y.Z`; o [roteiro de produção](ROTEIRO-INSTALACAO-SILENCIOSA-PRODUCAO.md) baixa a **Latest** sem pedir entrada | **Instalador do inventário** no GLPI de produção |
| Homologação | Pré-release `vX.Y.Z-hom`; o [roteiro de homologação](ROTEIRO-INSTALACAO-SILENCIOSA-HOMOLOGACAO.md) pede a tag exata | **Instalador do inventário** ou [tela de aprovação da homologação](https://centraldeservicos.hom.sti.ufcg.edu.br/plugins/instaladorinventarioplugin/aprove) |

1. Peça a um administrador do ambiente escolhido para confirmar que **Aceitar solicitações** está ligado e que seu perfil ativo está liberado para o bloco de destino. Aprovar pelo código não exige permissão de configuração; ver a fila exige.
2. Para distribuição remota, fixe a versão do ambiente que foi validada no piloto e mantenha a pasta `_internal` junto do executável. Não combine o ZIP de um ambiente com a tela de aprovação do outro. Não distribua credenciais OAuth junto com o pacote.
3. Confirme que o PC de destino alcança o GLPI do ambiente escolhido. Se o cliente OAuth tem restrição de IP, considere o IP visto pelo GLPI, que pode ser o de um NAT ou proxy.

Se o agente já estiver instalado, ele será reconfigurado para o bloco aprovado. Não inicie duas instalações no mesmo PC.

## 2. Escolha como iniciar

| Situação | Opção | Onde acompanhar |
| --- | --- | --- |
| Teste no seu próprio Windows | PowerShell local como administrador | No próprio terminal, com log ao vivo |
| Outro PC sem distribuição centralizada | Técnico inicia no PC de destino; você aprova do seu navegador | PowerShell do PC de destino e GLPI |
| PC inscrito no Intune | Aplicativo Win32 obrigatório em contexto Sistema | Intune, log do PC e GLPI |
| PC gerenciado por Active Directory | GPO com script de inicialização para o instalador da UFCG | Console da Infra, log do PC e GLPI |
| PC com PowerShell Remoting institucional já disponível | Sessão autorizada de WinRM, primeiro em um único PC | Sessão da Infra, log do PC e GLPI |
| PC sob outra ferramenta institucional de gestão | Distribuição de aplicativo ou tarefa gerenciada | Console da ferramenta, log do PC e GLPI |

### Teste local ou iniciado por um técnico

No PC que será inventariado, siga o roteiro silencioso do ambiente escolhido na tabela. Ele baixa a release, verifica o ZIP e mostra o log no mesmo PowerShell. Você pode aprovar pelo navegador de outro computador usando o código mostrado no log.

### Intune ou outra ferramenta de gestão

1. Empacote a versão aprovada, incluindo o executável e `_internal`. No Intune, use o formato de aplicativo Win32 (`.intunewin`).
2. Mantenha o pacote em uma pasta que só administradores possam alterar, como `C:\Program Files\InstaladorGLPI`. Configure a rotina para executar `InstaladorGLPI<tag>.exe --silent --log-file <caminho-do-log>` em contexto **Sistema** ou outro contexto administrativo aprovado. Use um caminho absoluto em uma pasta protegida, com nome de log único por execução. A pasta deve existir e o **arquivo** ainda não deve existir.
3. O lançador usado pela ferramenta deve aguardar o instalador e devolver seu código de saída. Use um prazo que comporte a validade da solicitação configurada no GLPI (padrão: 10 minutos), as novas tentativas quando o portal recusa temporariamente (até três, de poucos minutos cada) e o tempo de instalação e da tentativa de inventário. Não conte apenas com a presença do serviço: ele pode já estar instalado com configuração anterior.
4. Atribua o pacote inicialmente a um grupo de teste com **um PC**. Depois que ele receber a política, acompanhe o log do computador ou, se tiver acesso, a fila do GLPI. Confira no console se a execução terminou e no GLPI se o inventário chegou.

### Active Directory / GPO

A Infra pode usar uma GPO de computador, limitada a uma UO ou grupo de teste. Para manter o pareamento da UFCG, a ação deve executar o **pacote da UFCG** em modo silencioso, por exemplo por um script de inicialização gerenciado que copie o pacote para `C:\Program Files\InstaladorGLPI` e o execute a partir dessa pasta. Use um compartilhamento autorizado e somente leitura para os computadores que recebem o pacote; registre o resultado localmente e planeje o prazo de execução para não prender a inicialização do Windows enquanto se aguarda aprovação.

Publique no compartilhamento o **ZIP** da release, não a pasta extraída, e grave no próprio script o SHA-256 aprovado. O script copia o ZIP para o disco local, confere, extrai e executa:

```powershell
$ErrorActionPreference = 'Stop'
$origem = '\\servidor\compartilhamento\InstaladorGLPI-Windows-x64-<tag>.zip'
$sha256 = '<SHA-256 do ZIP aprovado no piloto>'

$base = Join-Path $env:ProgramFiles 'InstaladorGLPI'
New-Item -ItemType Directory -Path $base -Force | Out-Null
$pasta = Join-Path $base ([guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $pasta | Out-Null
$zip = Join-Path $pasta 'pacote.zip'
Copy-Item -LiteralPath $origem -Destination $zip
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $sha256) { throw 'ZIP diferente do aprovado.' }
Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $pasta 'pacote')
$exe = Join-Path $pasta 'pacote\InstaladorGLPI<tag>.exe'
$log = Join-Path $pasta 'instalacao.log'
$processo = Start-Process -FilePath $exe -ArgumentList "--silent --log-file `"$log`"" -PassThru -Wait
Remove-Item -LiteralPath $zip, (Join-Path $pasta 'pacote') -Recurse -Force
exit $processo.ExitCode
```

Se a rotina só aceitar comandos do **Prompt de Comando (cmd)**, salve o bloco acima como arquivo `.ps1` e chame-o com:

```bat
powershell -ExecutionPolicy Bypass -File "<caminho-do-script>.ps1"
```

Uma GPO de distribuição que instala **só o MSI oficial** é uma alternativa para instalar o serviço, mas não cria solicitação no plugin nem aplica automaticamente a configuração autorizada. Não é um substituto para este roteiro.

Ao **atualizar** com o MSI oficial um agente já configurado (por GPO, Intune ou outro meio), execute na mesma rotina, logo depois, `InstaladorGLPI<tag>.exe --aplicar-configuracao --log-file <caminho-do-log>` a partir da pasta protegida do pacote. Esse modo não contata o portal e mantém a configuração.

### PowerShell Remoting (WinRM)

Use esta opção apenas se a Infra já oferece o acesso remoto institucional e concedeu autorização administrativa para o PC de teste. Na sessão autorizada, copie o pacote inteiro para uma pasta nova em `C:\Program Files\InstaladorGLPI`, criada pela própria sessão administrativa, inicie o executável a partir dela em modo silencioso e aguarde o resultado sem encerrar a sessão durante a instalação. O caminho do executável e do log é **do computador remoto**, não o da sua máquina. Não é necessário mudar políticas de acesso remoto ou expor o WinRM à internet para este piloto.

Sem um canal de gestão aprovado ou acesso remoto já autorizado, use a opção iniciada pelo técnico no próprio PC. Copiar o pacote, sozinho, não o executa.

## 3. Aprove uma solicitação de cada vez

1. Quando o log mostrar **Código de aprovação**, informe-o no GLPI do mesmo ambiente do pacote.
2. Clique em **Conferir computador** e confirme que é a máquina em que você iniciou a instalação. Se houver solicitações duplicadas ou inesperadas, não aprove até esclarecer a origem.
3. Escolha a área e o bloco, depois clique em **Autorizar instalação**. Faça isso dentro da validade configurada no GLPI (padrão: **10 minutos**) a partir da criação da solicitação.
4. A fila mostra o que aguarda aprovação. A saída da fila não significa que o agente instalou nem que o inventário chegou.

## 4. Confira a execução e amplie o piloto

| Código | O que conferir |
| --- | --- |
| `0` | A instalação ou reconfiguração terminou. Confira o último inventário no GLPI. |
| `2` | Faltaram privilégios administrativos. |
| `3` | Confira o pacote completo, a conexão com o portal e o prazo da autorização. |
| `4` | Consulte a última etapa do log para identificar a falha de instalação ou configuração. |
| `5` | Confira se a pasta do log existe, se há permissão de escrita e se o arquivo já existe. |
| `6` | Extraia o pacote em `C:\Program Files\InstaladorGLPI` ou em outra pasta que só administradores possam alterar. |
| `7` | Com `--aplicar-configuracao`: o GLPI Agent x64 não está instalado neste PC. |
| `8` | Com `--aplicar-configuracao`: a configuração não foi confirmada. As credenciais foram mantidas; execute de novo e, se repetir, consulte a última etapa do log. |

Em **Ativos > Computadores**, confirme se o **horário do último inventário** avançou, principalmente se o PC já estava cadastrado. Se o log do agente indicar `401` ao solicitar o token OAuth, confirme o cliente do bloco e a restrição de IP antes de reinstalar.

Depois de validar um PC, distribua para **pequenas ondas** de computadores gerenciados. A distribuição pode ser em lote, mas **a aprovação continua individual**. Vários PCs podem compartilhar o mesmo IP visto pelo portal: antes de um lote grande, peça ao administrador para conferir os limites e a validade na configuração do plugin (padrão: 20 novas solicitações a cada 10 minutos por endereço). Quando um limite é atingido, o instalador espera e tenta de novo até três vezes, registrando o motivo no log. Máquinas desligadas ou sem rede só recebem a política quando voltarem a se comunicar com o canal de gestão.

## Referências

- [GLPI Agent: instalador Windows](https://glpi-agent.readthedocs.io/en/latest/installation/windows-command-line.html)
- [Microsoft Intune: distribuição de aplicativos Win32](https://learn.microsoft.com/en-us/intune/intune-service/apps/apps-win32-add)
- [Microsoft: distribuição de software por GPO](https://learn.microsoft.com/en-us/troubleshoot/windows-server/group-policy/use-group-policy-to-install-software)
- [Microsoft: PowerShell Remoting](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_remote)