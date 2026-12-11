# Instalador de inventário GLPI da UFCG

Instalador Windows x64 com autorização pelo Google Workspace. O GitHub Actions gera um ZIP para todos os setores. A cada instalação, um técnico aprova a máquina e escolhe o setor no portal da instituição. O servidor entrega ao computador somente a credencial de inventário correspondente. O agente continua funcionando após o técnico sair.

## 1. Testar o encaminhamento hoje, antes de configurar o portal

1. Na **homologação** do GLPI 11, habilite inventário com autenticação OAuth. Em **Configurar → Clientes OAuth**, crie um cliente para cada bloco físico atendido pelo STI e um por setor com gestão própria. Para o teste abaixo, use três pares distintos, com concessão **Client Credentials** e escopo **inventory**. Guarde os pares no cofre da equipe no momento da criação.
2. Com a equipe do GLPI, crie as entidades, localizações e regras para os destinos da tabela. Escolham onde representar o setor, por exemplo um grupo ou um cadastro patrimonial associado. Um nome de cliente OAuth não atribui entidade automaticamente. Usem a etiqueta de inventário nas regras disponíveis na versão instalada e validem os resultados com o simulador do GLPI.
3. Em cada uma das três VMs Windows x64, use Python 3.13 x64 e uma cópia do código. Em um PowerShell administrativo, na raiz do repositório, execute:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-windows.txt
.\build.ps1 -Portal https://piloto.example.invalid -PrepareOnly
.\.venv\Scripts\python.exe pilot.py
```

O modo de piloto prepara o MSI verificado e lê o par de teste no terminal. O secret é digitado em campo oculto. O endereço fictício acima é somente para preparar os arquivos desta modalidade. O script de piloto não é distribuído no ZIP. A máquina deve alcançar o GLPI de homologação.

| Máquina | Par OAuth | Etiqueta | Resultado a conferir |
| --- | --- | --- | --- |
| A | STI do bloco AA | STI-AA | Entidade STI, localização bloco AA |
| B | STI do bloco AB | STI-AB | Entidade STI, localização bloco AB |
| C | CFP de teste | CFP | Entidade CFP |

Use máquinas distintas na **primeira importação**. Se possível, A e B devem estar na mesma sub-rede. Confira horário do envio, entidade, setor, localização e visibilidade com os perfis das duas equipes. Repita em uma máquina já inventariada e confira se o mesmo ativo foi atualizado. Transferência de ativos existentes tem regras próprias. Uma TAG é um dado declarado pela máquina e não constitui prova de identidade para isolamento de segurança entre entidades.

## 2. Preparar o portal interno

Defina com a Infra um nome HTTPS, o domínio oficial das contas Google dos técnicos e a URL HTTPS do inventário. Os nomes `example.invalid` são exemplos. Configure primeiro para homologação.

1. No Google Cloud/Google Auth Platform da instituição, registre uma aplicação **Web** para login Google, com os escopos de identidade `openid email`. Configure o público institucional e o URI de redirecionamento **exato** `https://NOME-DO-PORTAL/callback`. Separe o client ID e o client secret **deste aplicativo Google** dos pares **do GLPI Agent**.
2. No servidor do portal, use um checkout do projeto e Docker Compose. Prepare os arquivos privados abaixo. O diretório `private/` está ignorado pelo Git. Use arquivos montados pelo cofre institucional ou instale-os protegidos no servidor. Somente o serviço e a equipe administradora precisam lê-los.
3. Execute os comandos abaixo **no Linux do servidor**, a partir do repositório. A imagem roda com UID 10001. A equipe que administra o host pode usar outro mecanismo de ACL equivalente.

```sh
umask 077
mkdir -p private/secrets
cp portal/settings.example.env private/settings.env
cp portal/policy.example.json private/policy.json
openssl rand -hex 32 > private/secrets/session-key
```

| Arquivo | Preenchimento |
| --- | --- |
| `private/settings.env` | Origem HTTPS do portal, client ID do aplicativo Google, domínio Workspace e URL HTTPS do inventário. |
| `private/secrets/google-client-secret` | Secret do aplicativo Google, em uma linha. |
| `private/secrets/*.json` | Um arquivo por cliente GLPI, por exemplo `sti-aa.json`, `sti-ab.json` e `cfp.json`. Formato `{"client_id":"VALOR_DO_GRUPO","client_secret":"SECRET_DO_GRUPO"}`. |
| `private/policy.json` | Em `destinations.STI.blocks`, cada etiqueta de bloco aponta para sua própria credencial. Setores como CH, CES e CFP têm uma entrada direta. Em `technicians`, liste as etiquetas finais autorizadas para cada pessoa, como `STI-AA` ou `CFP`. |

Ao migrar uma política existente, cadastre os novos pares e ajuste as permissões e regras do GLPI antes de reconfigurar os agentes. Destinos antigos em formato direto continuam aceitos. A seleção no portal e a entrega da nova credencial ocorrem na próxima autorização de cada máquina.

```sh
sudo chgrp -R 10001 private
sudo chmod 750 private private/secrets
sudo chmod 640 private/policy.json private/secrets/*
docker compose --env-file private/settings.env up -d --build
```

4. No proxy reverso da Infra, publique a **origem HTTPS** definida em `PROVISIONING_URL`, preserve o cabeçalho `Host` e encaminhe as requisições para `http://127.0.0.1:8080` no host Docker. Permita acesso tanto do PC a inventariar quanto do navegador do técnico, via rede institucional ou VPN conforme a política local. Autorize saída HTTPS do portal para login Google. Limite requisições por origem no proxy, especialmente criação de solicitações e consulta de códigos. Configure logs para omitir corpos, cabeçalhos de autorização e parâmetros de retorno do OAuth.
5. Peça ao técnico para entrar no portal com a conta institucional. No primeiro acesso sem destinos, a página mostra o identificador estável **sub** da conta. Confira a identidade com a equipe e substitua o identificador fictício no `policy.json`. O servidor relê a política ao consultar, aprovar e entregar a configuração. O domínio institucional sozinho não concede permissão. Faça o mesmo para o técnico do CFP.
6. Teste HTTPS e o login com uma conta autorizada, uma conta institucional sem permissão e uma conta pessoal. A primeira deve ver o formulário de código. A segunda deve ver apenas o próprio identificador. A terceira deve ter o acesso recusado.

O SQLite em `portal_state` guarda solicitações temporárias. O código mostrado ao técnico vence em dez minutos. O computador mantém em memória uma segunda chave aleatória privada, e o banco armazena o hash dessa chave. A autorização só pode ser consumida uma vez. Se a conexão cair durante a entrega, comece outra solicitação. A implantação fornecida usa uma instância do portal e um volume SQLite local.

### Teste local do portal, sem Google nem servidor

`portal/dev_local.py` sobe o portal em `https://localhost:8443` com certificado autoassinado e login simulado. Use somente na máquina do desenvolvedor. As credenciais em `private-dev/` são fictícias. Para testar contra o GLPI de homologação, troque os arquivos `private-dev/secrets/*.json` e passe `--glpi-server`.

```powershell
.\.venv\Scripts\python.exe portal\dev_local.py
```

Abra `https://localhost:8443/dev-login/dev-sti` (ou `dev-cfp`, `dev-ch`, `dev-ces`) para entrar como técnico. Em outro PowerShell **administrativo**, aponte o instalador para o portal local e confie no certificado apenas nessa sessão:

```powershell
.\build.ps1 -Portal https://localhost:8443 -PrepareOnly
$env:SSL_CERT_FILE = "$PWD\private-dev\localhost.crt"
.\.venv\Scripts\python.exe main.py
```

Clique em instalar. A janela oferece dois caminhos: **Abrir o portal neste computador** (link já com o código) ou, em outro dispositivo, abrir o endereço do portal e colar o código com o botão **Copiar código**. Para o primeiro caminho no teste local, entre antes em `https://localhost:8443/dev-login/dev-sti` no navegador padrão e mantenha-o aberto, porque o login Google não existe no portal de teste. Depois do teste, refaça o `build.ps1` com o endereço real antes de gerar o EXE. `--reset` recria `private-dev/`.

## 3. Gerar e distribuir o instalador pelo GitHub

1. Suba o código revisado para o repositório GitHub, **incluindo** `.gitignore` e `.github/workflows/release.yml`. Confira com `git status --short` e `git check-ignore configsCentros.json` antes do commit. O JSON local legado não participa do build.
2. Em **Settings → Secrets and variables → Actions → Variables**, crie as variáveis de repositório `PROVISIONING_URL_PROD` e `PROVISIONING_URL_HOM`. Em cada uma, use a URL HTTPS pública do plugin no ambiente correspondente, terminando em `/plugins/instaladorinventarioplugin`, sem `/aprove`.
3. Depois que o workflow estiver no branch padrão, **Actions → Instalador Windows → Run workflow** gera um artefato de homologação sem publicar uma release. Para publicar, envie uma das tags abaixo para um commit que já contenha o workflow atualizado:

| Tag | Variável de URL | Publicação |
| --- | --- | --- |
| `v1.0.0` | `PROVISIONING_URL_PROD` | Release estável, marcada como **Latest** |
| `v1.0.0-hom` | `PROVISIONING_URL_HOM` | Pré-release, acessada pela tag exata |

O build falha se a tag não seguir `vX.Y.Z` ou `vX.Y.Z-hom`, ou se a variável do ambiente estiver vazia ou não contiver uma URL HTTPS válida. Mudar a variável não altera pacotes já publicados. Consulte o roteiro silencioso de [produção](ROTEIRO-INSTALACAO-SILENCIOSA-PRODUCAO.md), que baixa a **Latest** sem pedir entrada, ou o de [homologação](ROTEIRO-INSTALACAO-SILENCIOSA-HOMOLOGACAO.md), que pede a tag exata. Com o ZIP já baixado e extraído, use o [roteiro do instalador baixado](ROTEIRO-INSTALACAO-SILENCIOSA-INSTALADOR-BAIXADO.md). O [roteiro remoto](ROTEIRO-INSTALACAO-REMOTA.md) cobre os dois ambientes.

4. Acesse **Releases** e baixe o arquivo **InstaladorGLPI-Windows-x64.zip** na lista de assets. Em repositório privado, conceda leitura aos técnicos ou disponibilize o mesmo ZIP no portal de distribuição institucional. A conta GitHub controla o download e a conta Google autoriza a instalação. [Releases deste projeto](https://github.com/andrefelipeufcg/instalador-inventario-glpi/releases)

As Actions do workflow são fixadas por SHA de commit, com a versão em comentário. Para atualizar uma delas, confira a release no repositório oficial, obtenha o SHA com `gh api repos/<dono>/<action>/commits/<tag> --jq .sha` e revise o diff entre as versões ([GitHub: uso seguro](https://docs.github.com/en/actions/reference/security/secure-use#using-third-party-actions)).

O workflow baixa o MSI oficial **1.21 x64**, verifica seu SHA-256 fixado em `build.ps1` e inclui apenas esse MSI como arquivo de dados do projeto. A origem do portal, o nome do MSI e o hash entram no código compilado. A lista do PyInstaller é explícita. Para aprovar outra versão, atualize a versão e o hash oficial, homologue e gere nova release. O MSI é assinado pela TECLIB SAS. O EXE gerado pelo projeto ainda não possui assinatura institucional.

**Build local em PowerShell** com Python 3.13 x64:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-windows.txt
$env:Path = (Resolve-Path .venv\Scripts).Path + ';' + $env:Path
.\build.ps1 -Portal https://SEU-PORTAL
Compress-Archive dist\InstaladorGLPI\* InstaladorGLPI-Windows-x64.zip -Force
```

## 4. O que o técnico faz no dia a dia

1. Baixe o ZIP oficial, confira a origem e extraia **a pasta inteira** em `C:\Program Files\InstaladorGLPI` (ou em outra pasta que só administradores possam alterar) no PC do setor.
2. Execute `InstaladorGLPI.exe` e autorize a elevação do Windows. Clique em **Instalar ou reconfigurar agente**.
3. No celular ou notebook do técnico (ou, no próprio PC, pelo botão que abre o navegador padrão; ao terminar, clique em **Sair** no portal), abra o endereço institucional conhecido do portal, faça login com Google e informe o código exibido no PC. Confira código e nome do computador antes de escolher o destino.
4. Selecione o setor e aprove. O PC recebe somente o servidor, a etiqueta e o par daquela unidade por HTTPS. O código do técnico e o identificador privado da máquina têm funções distintas.
5. Aguarde a instalação. O EXE verifica o hash e a assinatura do MSI, instala o serviço quando ausente, interrompe o serviço para aplicar a configuração e grava o par e a etiqueta em uma transação do Registro x64. A chave nativa fica com acesso para SYSTEM e Administradores, e a configuração é conferida antes de concluir. O segredo permanece legível pelas identidades privilegiadas que precisam usá-lo. O programa evita passá-lo na linha de comando do MSI. Ele solicita o primeiro inventário e inicia o serviço para os próximos. Uma cópia do MSI fica em `C:\Program Files\InstaladorGLPI-Dados` para reparos pelo Windows Installer; apague a pasta somente depois de desinstalar o agente.
6. Confira a chegada no GLPI pelo horário e identificador do ativo. Serviço iniciado e inventário recebido são verificações diferentes. Se a rede estava indisponível, acompanhe a próxima comunicação do agente.

**Máquinas já instaladas e troca de credenciais.** O botão reconfigura o serviço existente. Use com o agente oficial Windows x64 compatível com OAuth, instalado como LocalSystem. Para padronizar a versão de um agente preexistente, use o MSI homologado pelo procedimento de atualização da Infra. Para trocar as credenciais de um bloco, crie um cliente OAuth novo no GLPI, associe-o ao bloco no plugin e execute o instalador novamente em cada PC do bloco, com nova aprovação. Os PCs já configurados mantêm as credenciais anteriores até serem reinstalados. Confirme os envios e só então apague o cliente anterior; a partir daí, os PCs não reinstalados deixam de enviar inventário.

**Onde as credenciais ficam.** O instalador recebe o par por HTTPS, sem seguir redirecionamentos, mantém em memória e grava só na chave `HKLM\SOFTWARE\GLPI-Agent`, com acesso para SYSTEM e Administradores. Não vai para arquivos, argumentos de processo nem para o log do instalador. O GLPI Agent precisa ler o valor em texto, portanto qualquer administrador local do PC também consegue lê-lo, e o par é o mesmo em todos os PCs do bloco: restrinja os IPs do cliente OAuth e troque as credenciais quando um PC for descartado ou mudar de responsável. A desinstalação do agente remove a chave. Ao atualizar o GLPI Agent pelo MSI, execute na mesma rotina `InstaladorGLPI.exe --aplicar-configuracao --log-file <caminho-do-log>` como administrador (código `0`; `7` se o agente não estiver instalado; `8` se a configuração não for confirmada, caso em que as credenciais são mantidas e o comando pode ser repetido). Esse modo não contata o portal nem troca as credenciais, só reaplica a configuração. O GLPI Agent Monitor (opcional no MSI) mostra a configuração apenas para administradores.

## Verificação de desenvolvimento

Em Windows, instale `requirements-windows.txt` e `portal/requirements.txt` na venv e execute `python -m unittest discover -s tests -v`. Os testes do portal usam credenciais e sessões fictícias. Homologue o retorno real do Google, as regras e a visibilidade no GLPI em máquinas descartáveis antes de publicar para produção.
