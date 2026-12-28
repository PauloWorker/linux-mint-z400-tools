# Manual do Sistema — Lenovo IdeaPad Z400 Touch (Linux Mint 27)

Resumo enxuto de **todos os programas criados**, **comandos úteis** e **configurações/otimizações aplicadas** no seu notebook.

---

## 1. Programas Criados para Você

### A) Monitor de Recursos (CPU, RAM, Disco, GPUs e Processos)
- **Onde está**: `~/monitor-recursos/monitor_recursos.py`
- **Atalho na Área de Trabalho**: `monitor-recursos.desktop`
- **Comandos**:
  - `~/monitor-recursos/monitor_recursos.py` — abre o monitor ao vivo no terminal
  - `~/monitor-recursos/monitor_recursos.py --once` — exibe um snapshot rápido e encerra
  - `~/monitor-recursos/monitor_recursos.py -i 0.5` — atualiza a cada 0,5 segundo
  - `~/monitor-recursos/monitor_recursos.py --sort ram` — ordena processos por RAM
  - **Atalhos ao vivo**: `q` sair · `p`/`Espaço` pausar · `s` alternar CPU/RAM · `+`/`-` intervalo · `r` atualizar

### B) Monitor de Velocidade de Internet & Speedtest
- **Onde está**: `~/monitor-rede/monitor_rede.py` (comando global: `monitor-rede`)
- **Comandos**:
  - `monitor-rede` — abre o monitor de tráfego (Download/Upload, ping, jitter e Wi-Fi) ao vivo
  - `monitor-rede --speedtest` — roda teste completo (Download, Upload, Ping, Jitter, DNS e roteador)
  - `monitor-rede --once` — exibe snapshot único da rede e encerra
  - **Atalhos ao vivo**: `t` rodar speedtest · `p` pausar · `z` zerar picos · `q` sair

### C) Calibração de Tela em Hardware (Cores, Contraste e Saturação — 0% CPU)
- **Onde está**: `~/calibrar-tela/calibrar_tela.py` (CLI) e `~/calibrar-tela/calibrar_tela_gui.py` (App gráfico GTK 3)
- **Atalho**: fixado na **barra de tarefas** (*Calibração de Tela*) e salvo para iniciar automaticamente no login (`~/.config/autostart/calibrar-tela.desktop`)
- **Comandos**:
  - `calibrar-tela-gui` — abre a janela com controles deslizantes ao vivo e faixa de cores
  - `calibrar-tela equilibrado` — perfil atual (+20% saturação, contraste suave, branco menos frio)
  - `calibrar-tela vibrante` — perfil para jogos/Moonlight (+32% saturação, pretos mais fundos)
  - `calibrar-tela cinema` — perfil para vídeos (+24% saturação, branco mais quente)
  - `calibrar-tela conforto` — perfil de leitura (redução de luz azul)
  - `calibrar-tela padrao` — volta 100% ao padrão de fábrica
  - `calibrar-tela status` — mostra perfil salvo e matriz CTM ativa no hardware
  - `calibrar-tela --sat 1.25 --gamma 0.91 --warm 0.05` — ajuste fino manual

### D) Gerenciador Automático de Bateria Lenovo (`conservation_mode` 75%–80%)
- **Onde está**: `/usr/local/sbin/lenovo-battery-guard` + `/usr/local/bin/bateria-modo` + `/etc/lenovo-battery-guard.conf`
- **Como funciona**: carrega até **80%** na tomada e ativa o `conservation_mode` nativo da Lenovo para pausar a carga (evitando desgaste em 100%); abaixo de **75%** libera a carga novamente.
- **Comandos**:
  - `bateria-modo` — mostra carga atual, estado da tomada, EC da Lenovo e modo ativo
  - `bateria-modo auto` — modo automático inteligente 75%–80% *(ativo por padrão)*
  - `bateria-modo 100` — libera carga até **100% uma vez** (volta ao automático ao tirar da tomada)
  - `bateria-modo 60` — trava no modo conservação clássico da Lenovo (~60% na tomada)
  - `journalctl -t lenovo-battery-guard` — mostra histórico de trocas automáticas

### E) Moonlight com GeForce Opcional
- **Onde está**: `~/.local/bin/moonlight-geforce`
- **Atalhos na Área de Trabalho**:
  - `moonlight.desktop` — abre na **Intel HD 4000** (padrão; botão direito traz opção *Abrir com GeForce GT 635M*)
  - `moonlight-geforce.desktop` — abre direto na **NVIDIA GeForce GT 635M** (`DRI_PRIME=pci-0000_01_00_0`)
- **Comando**:
  - `moonlight-geforce` — abre o Moonlight usando a GeForce pelo terminal

### F) WinPrint — Captura de Tela Leve em C (estilo Windows 10)
- **Onde está**: `~/winprint/winprint.c` + `~/winprint/Makefile` (binário nativo de **31 KB** em `/usr/local/bin/winprint`)
- **Atalho global**: **`Shift + Tecla Windows (Super) + S`**
- **Como funciona**: congela e escurece a tela, recorta a área arrastando o mouse (ou **`F`** para tela inteira; **`Esc`** / botão direito cancela), copia imediatamente como **`image/png`** para colar com **`Ctrl+V`** em qualquer app e pergunta com miniatura se deseja salvar em `~/Pictures/PrintScreens/Print_AAAA-MM-DD_HH-MM-SS.png`.
- **Comandos**:
  - `winprint` — abre a seleção de captura de tela pelo terminal
  - `make -C ~/winprint` — recompila o binário C caso altere o código-fonte

### G) Controle Automático do Cooler Lenovo (`lenovo-fan-guard` em C)
- **Onde está**: `/usr/local/sbin/lenovo-fan-guard` (~15 KB, código em `~/linux-mint-z400-tools/cooler-lenovo/`) + `/usr/local/bin/cooler-modo`
- **Como funciona**: monitora o clock/temperatura a cada 2s; ao bater **~2,6 GHz (≥ 2,5 GHz)** ou **≥ 74°C**, ativa o modo de resfriamento reforçado do EC da Lenovo (`fan_mode=4`); quando esfria (< 2,2 GHz e < 66°C por 15s), volta para `fan_mode=1` (padrão). *(O Z400 não expõe PWM em % exata; `fan_mode=4` é o perfil forte nativo.)*
- **Comandos**:
  - `cooler-modo` — mostra status do serviço, modo EC, clock e temperatura
  - `cooler-modo auto` — modo automático (padrão ativo)
  - `cooler-modo forte` / `padrao` / `silencioso` — força manualmente `fan_mode` 4, 1 ou 0
  - `journalctl -t lenovo-fan-guard` — histórico das trocas do cooler

---

## 2. Aplicativos Instalados

| Programa | Como abrir / Comando | Para que serve |
| --- | --- | --- |
| **7-Zip + RAR** | `7z` (e integrado ao gerenciador de arquivos) | Compactar e extrair `.7z`, `.zip`, `.rar`, etc. |
| **Celeste** | Atalho `celeste.desktop` / Menu (Flatpak) | Sincronizar pastas do **Google Drive** no Linux |
| **Moonlight** | Atalhos `moonlight.desktop` / `moonlight-geforce.desktop` | Streaming de jogos/PC remoto (Sunshine/GameStream) |
| **Codex CLI** | `codex` ou atalho `codex-cli.desktop` | Agente de código oficial da OpenAI no terminal |
| **Codex Web App** | Atalho `codex-webapp.desktop` / Menu | Abre `chatgpt.com/codex` em janela dedicada |
| **Tailscale** | `sudo tailscale up` / `tailscale status` | Rede privada VPN mesh para acessar seus dispositivos |
| **steam-devices** | Automático (`udev`) | Permissões `hidraw` para controles (PS4/PS5/Xbox) no Linux/Flatpak |
| **smartmontools** | `sudo smartctl -H /dev/sda` | Consultar saúde SMART do SSD e HD |
| **systemd-zram-generator** | Automático (`swapon --show`) | Swap compactada em RAM (ZRAM) |
| **libgtk-3-dev + xclip** | Dependências do `winprint` | Compilação C/GTK 3 e persistência de imagens PNG no `Ctrl+V` |

---

## 3. Alterações e Otimizações Aplicadas no Sistema

### Segurança / Admin
- **`sudo` sem senha**: criado `/etc/sudoers.d/paulo-nopasswd`.
  - *Reverter*: `sudo rm /etc/sudoers.d/paulo-nopasswd`

### Controle PS4 via Bluetooth no Moonlight
- **`/etc/bluetooth/input.conf`**: ativado `ClassicBondedOnly=false` (corrigiu o bloqueio *Rejected connection from !bonded device* do BlueZ).
- **Controle confiável (`Trusted`)** + pacote **`steam-devices`** instalado para liberar `/dev/input/js0` e `/dev/hidraw*` dentro do Moonlight Flatpak.

### DISCO D (`/dev/sdb1`, 298 GB) & Steam
- Formatado de `vfat` (FAT32) para **`ext4`** (rótulo `DISCO D`, suporte a arquivos > 4 GB e Proton).
- Montagem automática no boot em **`/mnt/disco-d`** via `/etc/fstab`.
- Pasta `/mnt/disco-d/Games` configurada como biblioteca padrão na **Steam** (também recriada `Downloads D`).

### Redução de Temperatura da CPU (97°C → ~61–68°C)
- Perfil trocado de `performance` para **`power-saver`** (`powerprofilesctl`).
- **Turbo Boost desativado** (`no_turbo=1`) e **clock máximo em 2,6 GHz** (sobe dinamicamente de 1,2 GHz até 2,6 GHz sob carga pesada) via `/usr/local/sbin/apply-cpu-thermal-limit.sh`, serviço `cpu-thermal-limit.service` e hook `/lib/systemd/system-sleep/cpu-thermal-limit`.
  - *Reverter*: `sudo systemctl disable --now cpu-thermal-limit.service`

### Controle de Brilho da Tela (Backlight Lenovo)
- Adicionado **`acpi_backlight=vendor`** em `/etc/default/grub` (backup em `/etc/default/grub.bak`) + `sudo update-grub`, ativando `/sys/class/backlight/ideapad`.

### Otimizações de Rede & Internet
- **Wi-Fi Power Save desativado**: `/etc/NetworkManager/conf.d/zz-wifi-powersave-off.conf` (`wifi.powersave = 2`).
- **TCP BBR + `fq` + buffers TCP**: `/etc/sysctl.d/99-network-speed.conf` e `/etc/modules-load.d/bbr.conf`.
- **Agregação TX do Wi-Fi Intel (`iwlwifi`)**: `/etc/modprobe.d/iwlwifi-speed.conf` (`11n_disable=8`, ativo após reiniciar).
- **DNS rápido (Cloudflare + Google)**: `1.1.1.1`, `8.8.8.8`, `1.0.0.1` + IPv6 na conexão Wi-Fi principal.

### Atalho Global de Print (`Shift + Super + S`) no Cinnamon
- Removido conflito do atalho `keyOpen` (`<Shift><Super>s`) do applet de som em `~/.config/cinnamon/spices/sound@cinnamon.org/11.json`.
- Configurado atalho personalizado `custom0` (`<Shift><Super>s` → `/usr/local/bin/winprint`) via `gsettings`.

### Otimizações de RAM, SSD, Logs e Boot
- **ZRAM ativo (3,8 GiB, prioridade 100)**: `/etc/systemd/zram-generator.conf` + `/etc/sysctl.d/99-zram-ssd.conf` (`vm.swappiness=30`, `vm.page-cluster=0`).
- **TRIM automático do SSD**: `fstrim.timer` confirmado ativo.
- **Cache do APT limpo** (~558 MB liberados) e **logs `journald` limitados a 100 MB** (`/etc/systemd/journald.conf.d/size-limit.conf`).
- **Serviços inúteis desativados**: `NetworkManager-wait-online`, `gpu-manager`, `ModemManager`, `lvm2-monitor`, `openvpn`, `ubuntu-drivers`, `fwupd` + `fwupd-refresh.timer`, `sysstat` (+ timers) e `rsyslog`.
- **Autostarts inúteis desativados** em `~/.config/autostart/`: `nvidia-prime`, `wacom`, `smartcard`, `mintwelcome`, `warpinator` e `mintreport`.

---

## 4. Cola Rápida de Comandos

| Comando | Para que serve |
| --- | --- |
| `~/monitor-recursos/monitor_recursos.py` | Ver uso de CPU, RAM, Disco, GPUs e processos ao vivo |
| `monitor-rede` | Ver velocidade de internet, ping e sinal Wi-Fi ao vivo |
| `monitor-rede --speedtest` | Testar velocidade real (Download, Upload, Ping e DNS) |
| `calibrar-tela-gui` | Abrir janela gráfica para ajustar cores, contraste e saturação |
| `calibrar-tela equilibrado` / `vibrante` / `padrao` | Trocar perfil de cor da tela rapidamente pelo terminal |
| `bateria-modo` | Ver status da bateria e do modo automático Lenovo (75%–80%) |
| `bateria-modo 100` | Liberar carga até 100% uma vez (volta ao auto ao desplugar) |
| `bateria-modo auto` / `60` | Voltar ao modo automático (80%) ou conservação fixa (60%) |
| `cooler-modo` | Ver status do controle automático do cooler Lenovo |
| `cooler-modo auto` / `forte` / `padrao` | Alternar política do cooler (automático ~2,6 GHz, forte ou padrão) |
| `moonlight-geforce` | Abrir o Moonlight usando a GPU GeForce GT 635M |
| `winprint` *(ou `Shift+Win+S`)* | Capturar área da tela, copiar para `Ctrl+V` e perguntar se salva em `~/Pictures/PrintScreens` |
| `sensors` | Conferir rapidamente as temperaturas da CPU e GPU |
| `powerprofilesctl get` / `set balanced` | Ver ou trocar o perfil de energia do sistema |
| `sudo tailscale up` / `tailscale status` | Conectar ou verificar status da VPN Tailscale |
| `codex` | Abrir o OpenAI Codex CLI no terminal |
| `sudo smartctl -H /dev/sda` | Checar saúde SMART do SSD (`/dev/sdb` para o DISCO D) |
