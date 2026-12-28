# VMS do iCSee no Linux (via Wine 10 no Disco D)

O **iCSee VMS** (`V2.0.28.1`) não tem versão nativa para Linux, então foi instalado em um prefixo Wine isolado dentro de **`/mnt/disco-d/Programs/VMS/prefix`** (no Disco D).

## Correções aplicadas para exibir vídeo das câmeras
- **UFW**: liberado tráfego da rede local (`192.168.100.0/24`) para permitir descoberta ONVIF (`3702`), descoberta Xiongmai (`34569`) e streams locais.
- **Shim X11 em C (`vms_x11fix.c` → `/mnt/disco-d/Programs/VMS/libvms_x11fix.so`)**:
  - A `H264Play.dll` tenta inicializar DirectDraw e cai automaticamente para `GDIRender` (`StretchDIBits`/`StretchBlt`), desenhando o vídeo 1080p corretamente no buffer `MIT-SHM` da janela.
  - No Wine 10, o driver `winex11` deixa um recorte (`XSetClipRectangles`) preso no `GC` da janela durante o `XShmPutImage`, escondendo os quadros de vídeo por trás do fundo cinza mesmo com `renderer=no3d`.
  - O shim leve carregado via `LD_PRELOAD` (apenas no `icsee-vms`) limpa o *clip mask* do `GC` antes de `XShmPutImage`, exibindo o vídeo ao vivo sempre que o VMS é aberto, sem afetar o recorte interno de janelas Qt/Win32.

## Como compilar o shim (se precisar)
```bash
gcc -O2 -shared -fPIC vms_x11fix.c -o /mnt/disco-d/Programs/VMS/libvms_x11fix.so -ldl
```

## Como executar
- Pelo atalho **`VMS (iCSee)`** na Área de Trabalho / Menu
- No terminal:
  - `icsee-vms` (padrão com correção X11 `LD_PRELOAD` + Wine `no3d`)
  - `icsee-vms --gl` (força OpenGL caso queira testar câmeras VR/fisheye)
