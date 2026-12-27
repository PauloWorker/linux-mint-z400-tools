# Moonlight com GeForce Opcional

Script wrapper e lançadores `.desktop` para executar o **Moonlight (Flatpak)** opcionalmente na GPU dedicada **NVIDIA GeForce GT 635M** (`0000:01:00.0`).

- Detecta automaticamente o driver carregado: usa `DRI_PRIME=pci-0000_01_00_0` no `nouveau` e `__NV_PRIME_RENDER_OFFLOAD=1` caso o driver proprietário `nvidia` esteja ativo.
- `moonlight-geforce` → `/home/paulo/.local/bin/moonlight-geforce`
- `moonlight-geforce.desktop` → `~/.local/share/applications/` e `~/Desktop/`
- `moonlight.desktop` → atalho padrão Intel com ação de menu de contexto *Abrir com GeForce GT 635M*.
