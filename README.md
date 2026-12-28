# linux-mint-z400-tools

Coleção de ferramentas próprias, scripts de sistema e otimizações criadas para **Linux Mint 27 (Cinnamon)** rodando em um **Lenovo IdeaPad Z400 Touch** (Intel Core i5-3320M · Intel HD 4000 + NVIDIA GeForce GT 635M).

Consulte o manual enxuto completo com todos os comandos e alterações em **[MANUAL-CONFIGURACOES.md](MANUAL-CONFIGURACOES.md)**.

## Estrutura do Repositório

| Pasta | Linguagem / Stack | Descrição |
| --- | --- | --- |
| [`monitor-recursos/`](monitor-recursos/) | **C (C11)** + `ncursesw` | Monitor ultra-leve (< 1% CPU, ~3 MB RAM) de CPU, RAM, Swap, Discos/I/O, GPUs, Bateria e processos ao vivo |
| [`monitor-rede/`](monitor-rede/) | Python 3 (`psutil`, `rich`) | Monitor de tráfego de rede em tempo real (Mbps, MB/s, sparklines, ping/jitter, Wi-Fi) + Speedtest integrado |
| [`calibrar-tela/`](calibrar-tela/) | Python 3 + GTK 3 + `libXrandr` | Calibrador de saturação (CTM 3×3 em hardware), contraste (Gamma) e temperatura de cor com CLI e app gráfico |
| [`winprint/`](winprint/) | **C (C11)** + GTK 3 + Cairo | Captura de tela super leve (~31 KB) estilo Windows 10 (`Shift + Super + S`), copia PNG para `Ctrl+V` e pergunta antes de salvar |
| [`bateria-lenovo/`](bateria-lenovo/) | Shell + `systemd` + `udev` | Sistema automático 75%–80% usando o `conservation_mode` nativo do EC da Lenovo + comando `bateria-modo` |
| [`moonlight-geforce/`](moonlight-geforce/) | Shell + `.desktop` | Launcher opcional para abrir o Moonlight Flatpak na GPU dedicada GeForce (auto-detecta `nouveau` vs `nvidia`) |
| [`icsee-vms/`](icsee-vms/) | Shell + Wine 10 + `.desktop` | Launcher e configuração do **VMS do iCSee** instalado em prefixo Wine isolado no Disco D (`/mnt/disco-d/Programs/VMS`) |
| [`otimizacoes-sistema/`](otimizacoes-sistema/) | `systemd`, `sysctl`, `modprobe` | Limite térmico da CPU, Wi-Fi power save off, TCP BBR + `fq`, `iwlwifi` TX agg, ZRAM e limite do `journald` |

## Documentação Completa

- **[MANUAL-CONFIGURACOES.md](MANUAL-CONFIGURACOES.md)** — resumo direto de tudo o que foi feito, aplicativos instalados, otimizações do sistema e cola rápida de comandos.
