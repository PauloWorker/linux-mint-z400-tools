# Monitor de Recursos para Linux

Monitor de recursos em tempo real no terminal para acompanhar **CPU**, **Memória RAM & Swap**, **Discos & I/O**, **GPUs** (Intel, AMD e NVIDIA) e **Top Processos**.

## Como executar

Execute diretamente pelo script:

```bash
~/monitor-recursos/monitor_recursos.py
```

Opcionalmente, crie um atalho em `~/.local/bin` para executar de qualquer diretório como `monitor-recursos`:

```bash
mkdir -p ~/.local/bin
ln -sf ~/monitor-recursos/monitor_recursos.py ~/.local/bin/monitor-recursos
monitor-recursos
```

## Opções de linha de comando

| Opção | Descrição |
| --- | --- |
| `-i`, `--interval SEGUNDOS` | Define o intervalo de atualização (padrão: `1.0`, mínimo: `0.2`). |
| `--once` | Exibe um único snapshot dos recursos e encerra. |
| `--sort cpu\|ram` | Ordenação inicial da tabela de processos (padrão: `cpu`). |
| `--procs N` | Quantidade de processos exibidos (padrão: `6`). |
| `--no-procs` | Oculta o painel de Top Processos. |

## Atalhos no modo interativo

- `q` ou `Ctrl+C`: Sair
- `p` ou `Espaço`: Pausar / Retomar
- `s`: Alternar ordenação de processos entre **CPU** e **RAM**
- `+` / `-`: Aumentar / Diminuir intervalo de atualização
- `r`: Atualizar imediatamente

## Suporte a GPUs

- **NVIDIA (driver proprietário)**: usa `nvidia-smi` (uso %, VRAM, temperatura, energia, clock e ventoinha).
- **AMD (`amdgpu`)**: lê métricas via `/sys/class/drm` e `hwmon` (uso %, VRAM, temperatura, energia e ventoinha).
- **Intel (`i915` / `xe`)**: lê clock atual/máximo, estado de energia e sensores via `/sys/class/drm`.
- **NVIDIA open-source (`nouveau`)**: exibe modelo, estado de energia (inclusive quando em economia `D3cold` no Optimus) e sensores `hwmon` quando ativa.
