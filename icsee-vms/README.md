# VMS do iCSee no Linux (via Wine 10 no Disco D)

O **iCSee VMS** (`V2.0.28.1`) não tem versão nativa para Linux, então foi instalado em um prefixo Wine isolado dentro de **`/mnt/disco-d/Programs/VMS/prefix`** (no Disco D).

## Correções aplicadas para exibir vídeo das câmeras
- **UFW**: liberado tráfego da rede local (`192.168.100.0/24`) para permitir descoberta ONVIF (`3702`), descoberta Xiongmai (`34569`) e streams locais.
- **Wine 10 `renderer=no3d` (correção definitiva da tela cinza no vídeo)**:
  - A `H264Play.dll` tenta inicializar DirectDraw (`DDOffscreenRender`) e cai automaticamente para `GDIRender` (`StretchDIBits`/`StretchBlt`).
  - No Wine 10, `wined3d` não reconhece `renderer=gdi` (apenas `no3d`, `gl` e `vulkan`) e caía de volta em `gl`, criando uma superfície GLX que recortava (*clipping mask*) a área do vídeo no GC X11 da janela do VMS — ocultando os quadros que o `GDIRender` já estava desenhando no buffer `MIT-SHM`.
  - Com `HKCU\Software\Wine\Direct3D\renderer = no3d`, o `wined3d` não recorta o GC X11 e o vídeo aparece normalmente.

## Como executar
- Pelo atalho **`VMS (iCSee)`** na Área de Trabalho / Menu
- No terminal:
  - `icsee-vms` (padrão `no3d` — vídeo funcionando via GDI sem recorte X11)
  - `icsee-vms --gl` (força OpenGL caso queira testar câmeras VR/fisheye)
