# Roteiro: GLPI Agent no Linux

Use este roteiro apenas em computadores que você está autorizado a administrar. O instalador roda no computador a inventariar, e a solicitação é aprovada no GLPI do mesmo ambiente do pacote.

## 1. Antes de começar

- **Sistema:** Debian 11+, Ubuntu 20.04+ ou RHEL, Rocky, AlmaLinux e Oracle Linux 8+, com systemd.
- **Acesso:** root ou `sudo`, HTTPS até o GLPI e acesso aos repositórios de pacotes do sistema.
- **Python 3:** já vem nesses sistemas. Em uma instalação mínima sem ele, use `sudo apt-get install python3` no Debian e no Ubuntu.
- **Nome do computador:** o GLPI recebe o nome curto (`servidor-01`, não `servidor-01.setor.exemplo.edu.br`). Corrija-o antes com `hostnamectl`, se necessário.
- **Agente por Snap, AppImage ou cron:** remova-o antes. Com o pacote `.deb` ou `.rpm` já instalado, a versão é mantida e só a configuração muda.
- **No GLPI:** **Aceitar solicitações** ligado, bloco de destino ativo e associado a um cliente OAuth, e seu perfil liberado para o bloco.

### Repositórios extras em RHEL e derivados

O instalador oficial do agente precisa de pacotes dos repositórios EPEL e CRB (PowerTools na versão 8, CodeReady Builder no RHEL e no Oracle Linux) e os ativa quando faltam. Eles continuam ativos depois da instalação.

- No modo interativo, o instalador lista os que faltam e pede confirmação.
- No modo `--silent`, ele para com código `3`, antes da autorização. Combine com a Infra e use `--permitir-repositorios`, ou ative os repositórios antes.

No RHEL, o sistema precisa estar registrado (`subscription-manager`).

## 2. Instalar em um computador

Baixe `InstaladorGLPI-Linux-<tag>.tar.gz` da release e extraia em uma pasta que só o root possa alterar. Em `/tmp` ou na pasta do usuário, o instalador para com código `6`.

```bash
sudo mkdir -p /opt/InstaladorGLPI
sudo tar -xzf InstaladorGLPI-Linux-<tag>.tar.gz -C /opt/InstaladorGLPI --no-same-owner
sudo /opt/InstaladorGLPI/InstaladorGLPI-Linux-<tag>/instalador.sh
```

1. Em qualquer dispositivo, entre no GLPI, acesse **Configurar > Instalador do inventário** e informe o código exibido.
2. Confira o nome do computador, escolha a área e o bloco e clique em **Autorizar instalação** dentro da validade (padrão: 10 minutos).
3. Acompanhe até a linha `Instalador encerrado (código 0)`. O inventário imediato pode levar até 5 minutos.

## 3. Instalar com os scripts silenciosos

Os scripts consultam a release no GitHub, conferem o SHA-256 do pacote antes de extrair, executam o instalador sem perguntas e devolvem o código de saída dele. O log fica em `/opt/InstaladorGLPI/<pasta>/instalacao.log`. O repositório precisa estar acessível publicamente.

**Produção** (usa a release **Latest**):

```bash
curl -fsSLO https://github.com/andrefelipeufcg/instalador-inventario-glpi/releases/latest/download/instalar-silencioso-linux-producao.sh
sudo bash instalar-silencioso-linux-producao.sh
```

Ou em uma linha, sem salvar o script:

```bash
curl -fsSL https://github.com/andrefelipeufcg/instalador-inventario-glpi/releases/latest/download/instalar-silencioso-linux-producao.sh | sudo bash
```

**Homologação** (baixe o script da pré-release e substitua `v1.0.0-hom` pela tag exata; sem a tag, o script pergunta):

```bash
sudo bash instalar-silencioso-linux-homologacao.sh v1.0.0-hom
```

Ou em uma linha. Substitua `v1.0.0-hom` pela tag exata da pré-release **nos dois lugares**, no endereço e no final (`latest` não funciona aqui, porque não inclui pré-releases):

```bash
curl -fsSL https://github.com/andrefelipeufcg/instalador-inventario-glpi/releases/download/v1.0.0-hom/instalar-silencioso-linux-homologacao.sh | sudo bash -s -- v1.0.0-hom
```

Quando for necessário, acrescente `--permitir-repositorios` ao final do comando. Na instalação de produção em uma linha, termine com `| sudo bash -s -- --permitir-repositorios`.

## 4. SSH e lote

Pelo SSH, use `-t` para acompanhar o código de aprovação:

```bash
scp instalar-silencioso-linux-producao.sh servidor-01:
ssh -t servidor-01 'sudo bash instalar-silencioso-linux-producao.sh'
```

Se a conexão cair, o instalador para e restaura a configuração anterior; a instalação de pacotes em andamento termina antes. Para não depender da conexão, use `tmux` ou `screen`.

Cada computador gera uma solicitação, e cada uma precisa ser aprovada. Comece com **um** computador e depois use lotes pequenos. Exemplo com Ansible, com o pacote e o SHA-256 aprovados no piloto:

```yaml
- hosts: piloto
  become: true
  serial: 5
  vars:
    tag: v1.0.0
    pasta: /opt/InstaladorGLPI
  tasks:
    - name: Criar a pasta do instalador
      ansible.builtin.file: {path: "{{ pasta }}", state: directory, owner: root, group: root, mode: "0755"}
    - name: Baixar e conferir o pacote
      ansible.builtin.get_url:
        url: "https://github.com/andrefelipeufcg/instalador-inventario-glpi/releases/download/{{ tag }}/InstaladorGLPI-Linux-{{ tag }}.tar.gz"
        dest: "{{ pasta }}/InstaladorGLPI-Linux-{{ tag }}.tar.gz"
        checksum: "sha256:<SHA-256 do pacote aprovado no piloto>"
        mode: "0644"
    - name: Extrair
      ansible.builtin.unarchive:
        src: "{{ pasta }}/InstaladorGLPI-Linux-{{ tag }}.tar.gz"
        dest: "{{ pasta }}"
        remote_src: true
        owner: root
        group: root
    - name: Instalar e aguardar a aprovação
      ansible.builtin.command:
        cmd: "{{ pasta }}/InstaladorGLPI-Linux-{{ tag }}/instalador.sh --silent"
      async: 3600
      poll: 15
      register: instalacao
      failed_when: instalacao.rc not in [0, 9]
```

O Ansible só mostra a saída no fim da tarefa. Enquanto ela roda, aprove pela fila do **Instalador do inventário** no GLPI, conferindo o nome de cada computador. Ver a fila exige permissão de configuração do plugin.

## 5. Conferir o resultado

```bash
systemctl status glpi-agent
sudo journalctl -u glpi-agent -n 50
sudo /opt/InstaladorGLPI/InstaladorGLPI-Linux-<tag>/instalador.sh --aplicar-configuracao
```

Em **Ativos > Computadores**, confira se o horário do último inventário avançou e se a entidade e a localização estão corretas. O código `0` indica que o agente enviou o inventário sem registrar erro; a confirmação final é no GLPI.

O `--aplicar-configuracao` reaplica as permissões e confere os valores que o agente realmente usa. Execute-o depois de atualizar o agente ou de mudar arquivos em `/etc/glpi-agent`.

### Permissões

| Caminho | Conteúdo | Permissão |
| --- | --- | --- |
| `/etc/glpi-agent/conf.d/99-instalador-glpi.cfg` | Servidor, etiqueta e credencial do bloco | `root:root`, `0600` |
| Log de `--log-file` | Etapas, sem credenciais | `0600` |
| Pasta do pacote | Instalador | Escrita só do root, até a raiz |

O arquivo `99-instalador-glpi.cfg` é lido por último e substituído a cada execução. Outros ajustes do agente, como `proxy`, devem ficar em um arquivo separado em `/etc/glpi-agent/conf.d/`.

## 6. Solução de problemas

Os [códigos de saída](../README.md#códigos-de-saída) estão no README.

| Situação | O que fazer |
| --- | --- |
| Código `3`, sistema não suportado ou sem systemd | O instalador não atende este sistema. Nenhuma solicitação foi criada. |
| Código `3`, repositórios não autorizados | Veja [Repositórios extras](#repositórios-extras-em-rhel-e-derivados). |
| Código `3`, falha de conexão | Confira DNS, VPN e acesso HTTPS ao GLPI. Para usar proxy na autorização e nos pacotes, passe `https_proxy` ao comando: `sudo https_proxy=http://proxy:3128 .../instalador.sh`. O agente não usa essa variável; configure `proxy` em `conf.d`. |
| Código `3`, a conexão não abre no próprio servidor do GLPI | Veja [Instalar no próprio servidor do GLPI](#instalar-no-próprio-servidor-do-glpi). |
| Código `3`, `apt` em uso por outro programa | O instalador espera até 300 segundos antes de pedir a autorização. Veja o que está em execução com `ps -eo pid,tty,etime,args \| grep -E '[a]pt\|[d]pkg'`. Uma atualização pode estar parada em uma pergunta de outro terminal: responda a ela, sem encerrar o processo nem apagar a trava. |
| Código `4`, instalação de pacotes | As últimas linhas do `apt` ou do `dnf` aparecem na saída. Corrija os repositórios do sistema e execute novamente. Cada execução pede uma nova aprovação. |
| Código `4` ou `8`, valores diferentes dos esperados | Outro arquivo em `/etc/glpi-agent` sobrepõe os parâmetros citados. Procure com `sudo grep -rn '<parâmetro>' /etc/glpi-agent`. |
| Aviso de opções do serviço | O serviço define `OPTIONS`, que vale mais que os arquivos. Confira com `systemctl cat glpi-agent`. |
| Código `6` | Extraia o pacote como root em `/opt/InstaladorGLPI`. |
| Código `9` | O serviço está ativo, mas o inventário imediato falhou. Para ver o motivo: `sudo glpi-agent --force --full --logger=stderr 2>&1 \| grep -E 'error\|warning'`. Se for `403 Forbidden`, confira se o inventário está habilitado no GLPI e se o servidor web restringe `/front/inventory.php` ou `/api.php/token` por IP. Corrigida a causa, não é preciso nova aprovação: execute `sudo glpi-agent --force --full`. |

### Instalar no próprio servidor do GLPI

Quando o GLPI fica atrás de um proxy ou NAT, o servidor pode não alcançar o próprio endereço público. Compare o acesso normal com o acesso direto pelo IP interno:

```bash
curl -sS -m 10 -o /dev/null -w '%{http_code}\n' https://<endereço-do-glpi>/
curl -sS -m 10 -o /dev/null -w '%{http_code}\n' --resolve <endereço-do-glpi>:443:<IP-interno> https://<endereço-do-glpi>/
```

Se só o segundo responder, sem erro de certificado, combine com a Infra a linha abaixo no `/etc/hosts` do servidor e execute o instalador novamente. Mantenha a linha: o agente usa o mesmo endereço em todos os inventários.

```text
<IP-interno>  <endereço-do-glpi>
```

Se o segundo mostrar erro de certificado, o certificado válido está só no proxy. Há duas soluções; nenhuma desliga a verificação do certificado:

1. **Pela rede (preferível):** a Infra libera o acesso HTTPS do servidor ao endereço público do GLPI. Nada muda no servidor.
2. **No próprio servidor:** o Apache atende o endereço do GLPI também em `127.0.0.1`, com um certificado local em que só este servidor confia. O acesso dos usuários, pelo proxy, não muda.

Para a segunda solução, no Debian e no Ubuntu, como root:

```bash
H=<endereço-do-glpi>
apache2ctl -S                                      # mostra o arquivo do site na porta 443
SITE=/etc/apache2/sites-available/<arquivo-do-site>.conf

openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 -subj "/CN=$H" \
  -addext "subjectAltName=DNS:$H" -addext 'basicConstraints=critical,CA:FALSE' \
  -keyout /etc/ssl/private/glpi-local.key -out /usr/local/share/ca-certificates/glpi-local.crt
chmod 600 /etc/ssl/private/glpi-local.key
update-ca-certificates
cp "$SITE" /etc/apache2/sites-available/glpi-local.conf
```

Em `glpi-local.conf`, deixe só o bloco da porta 443 e altere três linhas:

```apache
<VirtualHost 127.0.0.1:443>
    SSLCertificateFile /usr/local/share/ca-certificates/glpi-local.crt
    SSLCertificateKeyFile /etc/ssl/private/glpi-local.key
```

Remova também `SSLCertificateChainFile`, se existir. Se o site restringe por IP o `/front/inventory.php` ou o `/api.php/token`, inclua o próprio servidor nos dois blocos, só em `glpi-local.conf`. Sem isso, o Apache responde 403 e o instalador termina com código `9`:

```apache
<Location "/front/inventory.php">
    Require ip 127.0.0.1
    # mantenha as linhas Require ip que já existem
</Location>
<Location "/api.php/token">
    Require ip 127.0.0.1
    # mantenha as linhas Require ip que já existem
</Location>
```

Depois ative e confira. O último comando deve mostrar um código como `200` ou `302`, sem erro de certificado:

```bash
a2ensite glpi-local
apache2ctl configtest && systemctl reload apache2
curl -sS -m 10 -o /dev/null -w '%{http_code}\n' --resolve "$H:443:127.0.0.1" "https://$H/"
```

Só então acrescente a linha ao `/etc/hosts` e execute o instalador:

```bash
echo "127.0.0.1  $H" >> /etc/hosts
```

O GLPI verá este servidor com o IP `127.0.0.1` nesta solução. Se o cliente OAuth do bloco tem restrição de IP, inclua o endereço de origem correspondente à solução escolhida. Para desfazer a segunda, remova a linha do `/etc/hosts`, execute `a2dissite glpi-local`, recarregue o Apache, apague os dois arquivos do certificado e execute `update-ca-certificates --fresh`.

## 7. Remover

```bash
sudo systemctl disable --now glpi-agent
sudo apt-get purge glpi-agent    # no RHEL e derivados: sudo dnf remove glpi-agent
sudo rm -f /etc/glpi-agent/conf.d/99-instalador-glpi.cfg
```

Remover o pacote não apaga o arquivo `99-instalador-glpi.cfg`, que contém a credencial do bloco.
