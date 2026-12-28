# Monitor de Recursos para Linux (C Nativo + ncursesw)

Monitor em tempo real **ultra-leve em C11 + `ncursesw`** (lê diretamente `/proc` e `/sys`, sem subprocessos no loop — **< 1% CPU e ~2–3 MB de RAM**).

Monitora **CPU** (total, por núcleo, clock e temperatura), **RAM & Swap**, **Discos & I/O**, **GPUs** (Intel/AMD/NVIDIA DRM), **Bateria** e **Top Processos**.

## Compilar e executar

```bash
make
sudo install -m 0755 monitor-recursos /usr/local/bin/monitor-recursos
monitor-recursos
```

## Opções
- `-i`, `--interval SEG`: intervalo de atualização em segundos (padrão: `1.5`, mínimo: `0.5`)
- `--once`: imprime snapshot único e sai
- `--sort cpu|ram`: ordenação inicial dos processos
- `--no-procs`: oculta a tabela de processos

## Atalhos no modo ao vivo
- `q` / `Ctrl+C`: sair
- `p` / `Espaço`: pausar / retomar
- `s`: alternar ordenação (**CPU** / **RAM**)
- `t`: mostrar / ocultar tabela de processos
- `+` / `-`: aumentar / diminuir intervalo
- `r`: atualizar imediatamente
