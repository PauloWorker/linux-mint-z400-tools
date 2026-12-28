# linux-mint-z400-tools

Coleção de ferramentas próprias, scripts de sistema e otimizações criadas para **Linux Mint 27 (Cinnamon)** rodando em um **Lenovo IdeaPad Z400 Touch** (Intel Core i5-3320M · Intel HD 4000 + NVIDIA GeForce GT 635M).

Consulte o manual enxuto completo com todos os comandos e alterações em **[MANUAL-CONFIGURACOES.md](MANUAL-CONFIGURACOES.md)**.

## Estrutura do Repositório

| Pasta | Linguagem / Stack | Descrição |
| --- | --- | --- |
| [`monitor-recursos/`](monitor-recursos/) | Python 3 (`psutil`, `rich`) | Monitor de CPU, RAM, Swap, Discos/I/O, GPUs (`i915`/`nouveau`/`nvidia-smi`) e processos ao vivo no terminal |
| [`monitor-rede/`](monitor-rede/) | Python 3 (`psutil`, `rich`) | Monitor de tráfego de rede em tempo real (Mbps, MB/s, sparklines, ping/jitter, Wi-Fi) + Speedtest integrado |
| [`calibrar-tela/`](calibrar-tela/) | Python 3 + GTK 3 + `libXrandr` | Calibrador de saturação (CTM 3×3 em hardware), contraste (Gamma) e temperatura de cor com CLI e app gráfico |
| [`winprint/`](winprint/) | **C (C11)** + GTK 3 + Cairo | Captura de tela super leve (~31 KB) estilo Windows 10 (`Shift + Super + S`), copia PNG para `Ctrl+V` e pergunta antes de salvar |
| [`bateria-lenovo/`](bateria-lenovo/) | Shell + `systemd` + `udev` | Sistema automático 75%–80% usando o `conservation_mode` nativo do EC da Lenovo + comando `bateria-modo` |
| [`cooler-lenovo/`](cooler-lenovo/) | **C (C11)** + `systemd` | Daemon leve (`lenovo-fan-guard`) que ativa resfriamento reforçado (`fan_mode=4`) apenas quando a CPU atinge ≥ 75°C + `cooler-modo` |
| [`moonlight-geforce/`](moonlight-geforce/) | Shell + `.desktop` | Launcher opcional para abrir o Moonlight Flatpak na GPU dedicada GeForce (auto-detecta `nouveau` vs `nvidia`) |
| [`otimizacoes-sistema/`](otimizacoes-sistema/) | `systemd`, `sysctl`, `modprobe` | Limite térmico da CPU, Wi-Fi power save off, TCP BBR + `fq`, `iwlwifi` TX agg, ZRAM e limite do `journald` |

## Documentação Completa

- **[MANUAL-CONFIGURACOES.md](MANUAL-CONFIGURACOES.md)** — resumo direto de tudo o que foi feito, aplicativos instalados, otimizações do sistema e cola rápida de comandos.
