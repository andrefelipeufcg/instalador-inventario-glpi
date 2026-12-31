# Instalador de inventário GLPI

Instalador do GLPI Agent para Windows x64 e Linux, com aprovação no GLPI. Cada instalação é autorizada por um técnico no plugin **Instalador do inventário** ([instalador-inventario-plugin](https://github.com/andrefelipeufcg/instalador-inventario-plugin)), que define o bloco ou setor do computador. Depois da aprovação, o instalador instala ou reconfigura o agente, envia o primeiro inventário e deixa o serviço em execução.

As seções abaixo tratam do Windows, salvo indicação. No Linux, o fluxo e a aprovação são os mesmos; as diferenças estão em [Instalar no Linux](#instalar-no-linux).

## Como funciona

1. O técnico executa `InstaladorGLPI<tag>.exe` como administrador no computador a inventariar.
2. O instalador registra uma solicitação no GLPI com o nome e o UUID do computador e exibe um código de aprovação no formato `XXXXX-XXXXX`.
3. No GLPI, um técnico autorizado informa o código, confere o computador, escolhe a área e o bloco e autoriza a instalação.
4. O instalador recebe a configuração do bloco e:
   - confere o SHA-256 e a assinatura digital (TECLIB SAS) do MSI incluído no pacote;
   - instala o GLPI Agent 1.21 x64 como serviço, se ele ainda não estiver instalado. Se já estiver, mantém a instalação e atualiza só a configuração;
   - para o serviço, grava a configuração do agente (servidor de inventário, etiqueta do bloco e cliente OAuth do bloco) e confere o que foi gravado;
   - executa um inventário imediato completo, com limite de 5 minutos, e inicia o serviço para os inventários agendados. Ao final, apaga o estado do último inventário do agente (`last_state.json`), para que o primeiro inventário agendado também seja completo, mesmo se o imediato for interrompido.

O agente envia o inventário ao GLPI por HTTPS, com verificação do certificado, e não abre porta de escuta no computador. Só uma instalação por vez é aceita em cada computador.

## Requisitos

- Windows x64 e uma conta de administrador.
- Pacote completo (`InstaladorGLPI<tag>.exe` e a pasta `_internal`) extraído em `C:\Program Files\InstaladorGLPI` (recomendado) ou em outra pasta que só administradores ou a própria conta que executa o instalador possam alterar. Em outra pasta, o instalador não continua.
- Acesso HTTPS do computador ao GLPI do ambiente do pacote (rede institucional ou VPN).
- No plugin do GLPI: **Aceitar solicitações** ligado, bloco de destino ativo e associado a um cliente OAuth, e perfil do técnico liberado para o bloco.
- Se o GLPI Agent já estiver instalado: versão oficial x64, com o serviço na conta LocalSystem. Com outra conta de serviço, o instalador para e pede apoio à Infra.

## Instalar com a janela

1. Baixe `InstaladorGLPI-Windows-x64-<tag>.zip` da [release mais recente](https://github.com/andrefelipeufcg/instalador-inventario-glpi/releases/latest) e extraia **a pasta inteira** em `C:\Program Files\InstaladorGLPI`. O ZIP e o executável levam a tag da release no nome: na `v1.0.0`, são `InstaladorGLPI-Windows-x64-v1.0.0.zip` e `InstaladorGLPIv1.0.0.exe`; tags terminadas em `-hom` são de homologação.
2. Execute `InstaladorGLPI<tag>.exe`, autorize a elevação do Windows e clique em **Instalar ou reconfigurar agente**.
3. Escolha onde vai aprovar:
   - **Opção 1, neste dispositivo:** o botão abre a tela de aprovação do GLPI no navegador padrão, com o código já preenchido. Ao terminar, clique em **Sair** no GLPI.
   - **Opção 2, em outro dispositivo:** no celular ou notebook, entre no GLPI, acesse **Configurar > Instalador do inventário** e informe o código. O botão **Copiar código** copia o código.
4. Aprove dentro da validade da solicitação: 10 minutos por padrão, ajustável no plugin.
5. Acompanhe as etapas no log da janela. O botão **Copiar log** copia o conteúdo. Ao final, confira o resultado no GLPI.

## Instalar sem janela

```powershell
InstaladorGLPI<tag>.exe --silent --log-file <caminho-do-log>
```

O código de aprovação aparece no log. O caminho do log deve ser absoluto, a pasta deve existir e o arquivo ainda não deve existir. Sem `--log-file`, o log é criado na pasta temporária da conta que executa o instalador.

Roteiros prontos:
- [Produção](windows/ROTEIRO-INSTALACAO-SILENCIOSA-PRODUCAO.md): baixa a release **Latest**, confere o SHA-256 do ZIP e executa.
- [Homologação](windows/ROTEIRO-INSTALACAO-SILENCIOSA-HOMOLOGACAO.md): usa a tag exata `vX.Y.Z-hom`, informada no comando ou quando o script pergunta.
- [Instalador já baixado](windows/ROTEIRO-INSTALACAO-SILENCIOSA-INSTALADOR-BAIXADO.md): usa o script `_internal\instalar-silencioso.ps1` do pacote.
- [Remota e em lote](windows/ROTEIRO-INSTALACAO-REMOTA.md): Intune, GPO, WinRM e outras ferramentas de gestão.

Quando o GLPI recusa temporariamente novas solicitações (por exemplo, por limite de solicitações da mesma rede), o instalador aguarda e tenta de novo até três vezes. Enquanto aguarda a aprovação, ele tolera erros temporários do servidor por até 5 minutos.

## Instalar no Linux

Um único pacote, usado no terminal, atende servidores e desktops:

- **Sistemas:** Debian 11+, Ubuntu 20.04+ e RHEL, Rocky, AlmaLinux ou Oracle Linux 8+, com systemd e Python 3 (no RHEL 8 e derivados, o `platform-python` do sistema já basta). Em outros sistemas, o instalador avisa e sai antes de pedir autorização.
- **Pacote:** `InstaladorGLPI-Linux-<tag>.tar.gz`, com o instalador oficial do GLPI Agent 1.21 e o endereço do GLPI do ambiente.

```bash
sudo mkdir -p /opt/InstaladorGLPI
sudo tar -xzf InstaladorGLPI-Linux-<tag>.tar.gz -C /opt/InstaladorGLPI --no-same-owner
sudo /opt/InstaladorGLPI/InstaladorGLPI-Linux-<tag>/instalador.sh
```

O terminal mostra o código de aprovação. Em qualquer dispositivo, entre no GLPI, acesse **Configurar > Instalador do inventário** e informe o código. A configuração fica em `/etc/glpi-agent/conf.d/99-instalador-glpi.cfg`, que só o root lê; o `agent.cfg` e os outros arquivos não são alterados. Se algo falhar antes de o serviço ficar ativo, a configuração anterior e o estado do serviço são restaurados.

| Opção | Uso |
| --- | --- |
| `--silent` | Não faz perguntas. |
| `--log-file <arquivo>` | Grava as mensagens também em um arquivo novo, que só o root lê. |
| `--permitir-repositorios` | Em RHEL e derivados, permite ativar os repositórios EPEL e CRB/PowerTools, usados pelo instalador oficial. Sem a opção, o modo interativo pergunta e o modo `--silent` para antes da autorização. |
| `--aplicar-configuracao` | Reaplica as permissões e confere a configuração, sem contatar o GLPI. |

O [roteiro do Linux](linux/ROTEIRO-INSTALACAO.md) cobre os scripts silenciosos, SSH, Ansible e solução de problemas.

## GLPI Agent Monitor

O instalador do Windows não instala o GLPI Agent Monitor, o ícone do agente na bandeja. O Monitor roda com a conta do usuário, que não pode ler a configuração protegida do agente, e mostraria "Erro ao carregar as configurações do GLPI Agent" (0x00000002) a cada logon. Ele também depende do servidor HTTP local do agente, que o instalador mantém desligado.

Em computadores instalados por versões anteriores, que incluíam o Monitor, execute o instalador de novo ou o modo `--aplicar-configuracao`. Os dois encerram o Monitor, removem o executável, o atalho e a inicialização automática e gravam `AgentMonitor=0`, a opção que o MSI relê ao atualizar o agente. Se um **reparo** do MSI trouxer o Monitor de volta, execute `--aplicar-configuracao` novamente.

## Atualizar o GLPI Agent

Ao atualizar o GLPI Agent pelo MSI, execute na mesma rotina, como administrador:

```powershell
InstaladorGLPI<tag>.exe --aplicar-configuracao --log-file <caminho-do-log>
```

Esse modo não contata o GLPI e mantém a configuração do agente.

## Trocar o cliente OAuth de um bloco

1. Crie um cliente OAuth novo no GLPI e associe-o ao bloco no plugin.
2. Execute o instalador novamente em cada computador do bloco, com nova aprovação. Os computadores já configurados continuam com o cliente anterior até serem reinstalados.
3. Confirme os envios e só então apague o cliente anterior. A partir daí, os computadores não reinstalados deixam de enviar inventário.

## Códigos de saída

Os códigos são os mesmos no Windows e no Linux, exceto os indicados.

| Código | Significado |
| --- | --- |
| `0` | Instalação, reconfiguração ou aplicação da configuração concluída. Confira o inventário no GLPI. |
| `1` | Parâmetros inválidos na linha de comando. |
| `2` | O instalador não foi executado como administrador ou root. |
| `3` | Falha na preparação ou na autorização: pacote incompleto, conexão com o GLPI ou solicitação expirada. No Linux, também sistema não suportado, repositórios não autorizados, `apt` em uso por outro programa ou outra execução em andamento. |
| `4` | Falha ao instalar ou configurar o agente. Consulte a última etapa do log. |
| `5` | Não foi possível criar o arquivo de log. |
| `6` | O pacote não está em uma pasta que só administradores, ou o root, possam alterar. |
| `7` | Com `--aplicar-configuracao`: o GLPI Agent não está instalado. |
| `8` | Com `--aplicar-configuracao`: a configuração não foi confirmada. O comando pode ser repetido. |
| `9` | Só no Linux: agente configurado e serviço ativo, mas o inventário imediato não foi confirmado. O serviço tentará novamente. |
| `130` | Só no Linux: execução interrompida (Ctrl+C ou encerramento). |

## Conferir o resultado

- Em **Ativos > Computadores**, confira se o **horário do último inventário** avançou e se a entidade e a localização estão corretas. O código `0` indica que o instalador terminou, não que o GLPI recebeu o inventário.
- Se a rede estava indisponível, o inventário imediato não foi confirmado ou passou de 5 minutos, o serviço envia um inventário completo no próximo ciclo. Aguarde esse envio antes de pedir outra autorização.
- A pasta `C:\Program Files\InstaladorGLPI-Dados` guarda uma cópia do MSI usada pelo Windows em reparos do agente. Apague-a somente depois de desinstalar o agente.

## Gerar uma release

O workflow [`release.yml`](.github/workflows/release.yml) roda os testes no Windows e no Linux, baixa os instaladores oficiais do GLPI Agent 1.21, confere o SHA-256 fixado em [`build.ps1`](windows/build.ps1) e em [`build.sh`](linux/build.sh), gera os dois pacotes e os publica na mesma release, com os scripts silenciosos do ambiente.

1. Em **Settings > Secrets and variables > Actions > Variables**, defina `PROVISIONING_URL_PROD` e `PROVISIONING_URL_HOM` com a URL HTTPS do plugin em cada ambiente, terminando em `/plugins/instaladorinventarioplugin`.
2. Envie uma tag:

| Tag | Variável | Publicação |
| --- | --- | --- |
| `vX.Y.Z` | `PROVISIONING_URL_PROD` | Release estável, marcada como **Latest**, com `instalar-silencioso-windows-producao.ps1` e `instalar-silencioso-linux-producao.sh` |
| `vX.Y.Z-hom` | `PROVISIONING_URL_HOM` | Pré-release, com `instalar-silencioso-windows-homologacao.ps1` e `instalar-silencioso-linux-homologacao.sh` |

No projeto, a pasta indica o sistema; na release, que não tem pastas, ele entra no nome. Por exemplo, `linux/instalar-silencioso-producao.sh` é publicado como `instalar-silencioso-linux-producao.sh`.

A tag entra no nome dos pacotes (`InstaladorGLPI-Windows-x64-<tag>.zip` e `InstaladorGLPI-Linux-<tag>.tar.gz`) e do executável (`InstaladorGLPI<tag>.exe`). No Windows, também aparece no título da janela e em **Propriedades > Detalhes** do executável: **Versão do produto** mostra a tag; **Versão do arquivo** só aceita números (`1.0.0.0` na `v1.0.0`).

**Actions > Instalador > Run workflow** gera os pacotes de homologação como artefatos, sem publicar release, com `hom-` e o início do commit no lugar da tag. O endereço do GLPI fica gravado em cada pacote: mudar a variável não altera pacotes já publicados.

Para usar outra versão do GLPI Agent, atualize a versão e o SHA-256 oficial em `windows/build.ps1` e `linux/build.sh`, homologue e gere uma nova release. As Actions do workflow são fixadas por SHA de commit, com a versão em comentário. O executável gerado ainda não tem assinatura institucional.

**Build local** (PowerShell, Python 3.13 x64):

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r windows\requirements.txt
$env:Path = (Resolve-Path .venv\Scripts).Path + ';' + $env:Path
$env:INSTALADOR_VERSAO = 'vX.Y.Z-hom'
.\windows\build.ps1 -Portal https://SEU-GLPI/plugins/instaladorinventarioplugin
Compress-Archive dist\InstaladorGLPI\* "InstaladorGLPI-Windows-x64-$env:INSTALADOR_VERSAO.zip" -Force
```

**Build local do Linux** (bash, com `curl` e `tar`):

```bash
INSTALADOR_VERSAO=vX.Y.Z-hom PROVISIONING_URL=https://SEU-GLPI/plugins/instaladorinventarioplugin bash linux/build.sh
```

## Desenvolvimento

- Pastas: `windows/` e `linux/` têm o código, os scripts e os roteiros de cada sistema. O `pairing.py`, na raiz, é usado pelos dois.
- Testes: execute `python -m unittest discover -s tests -v` no Windows (com `windows/requirements.txt` na venv) e no Linux (Python 3.11 ou mais novo, sem dependências). Cada sistema pula os testes do outro.
- O código do Linux precisa continuar compatível com o Python 3.6, usado pelo RHEL 8.
- `.\windows\build.ps1 -Portal <url> -PrepareOnly` prepara o MSI e as configurações sem gerar o executável, para rodar o código com `$env:PYTHONPATH = '.'; python windows\main.py`.
