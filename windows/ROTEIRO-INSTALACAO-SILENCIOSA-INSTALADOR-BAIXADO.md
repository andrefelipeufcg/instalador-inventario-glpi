# Roteiro de instalação silenciosa com o instalador já baixado

Use este roteiro quando o ZIP do instalador já foi baixado da página de releases e extraído no PC. O pacote traz o script `_internal\instalar-silencioso.ps1`, que executa o instalador sem janela. O ambiente (produção ou homologação) é o da release baixada: a release estável **Latest** aponta para produção, e as pré-releases `vX.Y.Z-hom` apontam para homologação. Para baixar e executar em um só passo, use o roteiro de [produção](ROTEIRO-INSTALACAO-SILENCIOSA-PRODUCAO.md) ou o de [homologação](ROTEIRO-INSTALACAO-SILENCIOSA-HOMOLOGACAO.md).

## 1. Prepare o GLPI

Siga o passo 1 do roteiro do ambiente correspondente: **Aceitar solicitações** ligado, bloco de destino ativo, associado ao cliente OAuth correto e liberado para o seu perfil ativo. Não inicie duas instalações no mesmo PC. Se já houver um agente instalado, ele será reconfigurado para o destino aprovado.

## 2. Baixe, confira e extraia

1. Na página da release, baixe `InstaladorGLPI-Windows-x64-<tag>.zip`.
2. No PowerShell, confira o SHA-256 com o valor exibido ao lado do arquivo na página da release e desbloqueie o ZIP:

   ```powershell
   Get-FileHash "$env:USERPROFILE\Downloads\InstaladorGLPI-Windows-x64-<tag>.zip" -Algorithm SHA256
   Unblock-File "$env:USERPROFILE\Downloads\InstaladorGLPI-Windows-x64-<tag>.zip"
   ```

   No **Prompt de Comando (cmd)**, use:

   ```bat
   certutil -hashfile "%USERPROFILE%\Downloads\InstaladorGLPI-Windows-x64-<tag>.zip" SHA256
   powershell -NoProfile -Command "Unblock-File -LiteralPath '%USERPROFILE%\Downloads\InstaladorGLPI-Windows-x64-<tag>.zip'"
   ```

   Se o SHA-256 for diferente, não continue.
3. Clique com o botão direito no ZIP, escolha **Extrair tudo** e mantenha a pasta sugerida (`Downloads\InstaladorGLPI-Windows-x64-<tag>`).

## 3. Execute o script

Abra o **PowerShell como administrador** e rode a linha abaixo; ajuste o caminho se o pacote foi extraído em outra pasta.

```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\InstaladorGLPI-Windows-x64-<tag>\_internal\instalar-silencioso.ps1"
```

No **Prompt de Comando (cmd) como administrador**, use:

```bat
powershell -ExecutionPolicy Bypass -File "%USERPROFILE%\Downloads\InstaladorGLPI-Windows-x64-<tag>\_internal\instalar-silencioso.ps1"
```

Se o terminal de administrador foi aberto com outra conta, troque `$env:USERPROFILE` ou `%USERPROFILE%` pelo caminho completo da sua pasta, por exemplo `C:\Users\<usuário>\Downloads`.

O script copia o pacote para `C:\Program Files\InstaladorGLPI\<data-hora>` (o instalador só é executado de uma pasta que apenas administradores podem alterar), inicia a instalação silenciosa e mostra o log no terminal. O log fica em `C:\Program Files\InstaladorGLPI\instalacao-<data-hora>.log`. Se o pacote já estiver dentro de `C:\Program Files`, ele é executado no próprio local. Extraia cada versão em uma pasta nova: com duas versões na mesma pasta, o script para com código `3`.

## 4. Aprove e confira o resultado

1. Quando o PowerShell mostrar **Código de aprovação**, informe-o em **Código exibido no instalador** no GLPI do ambiente e clique em **Conferir computador**.
2. Confira o computador, escolha a área e o bloco e clique em **Autorizar instalação** em até **10 minutos**.
3. Volte ao mesmo PowerShell. Ele mostra as etapas e o código de saída.
4. Se o código for `0`, confira em **Ativos > Computadores** se o **horário do último inventário** avançou. O código `0` confirma que a rotina do instalador terminou, não que o GLPI recebeu o inventário. Para os demais códigos, consulte a tabela do [roteiro remoto](ROTEIRO-INSTALACAO-REMOTA.md) e a última etapa registrada antes de tentar novamente.
