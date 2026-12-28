# VMS do iCSee no Linux (via Wine 10 no Disco D)

O **iCSee VMS** (`V2.0.28.1`) não tem versão nativa para Linux, então foi instalado em um prefixo Wine isolado dentro de **`/mnt/disco-d/Programs/VMS/prefix`** (no Disco D).

## Correções aplicadas para exibir vídeo das câmeras
- **UFW**: liberado tráfego da rede local (`192.168.100.0/24`) para permitir descoberta ONVIF (`3702`), descoberta Xiongmai (`34569`) e streams locais.
- **Wine Direct3D / DirectDraw**: desativado Vulkan incompleto do Ivy Bridge (`VK_ICD_FILENAMES=/dev/null`), forçado `renderer=gl` (OpenGL 4.2 completo) e `d3dx9_43=n,b` (DLL nativa empacotada no VMS).

## Como executar
- Pelo atalho **`VMS (iCSee)`** na Área de Trabalho / Menu
- No terminal:
  - `icsee-vms` (padrão OpenGL)
  - `icsee-vms --gdi` (alternativa DirectDraw GDI se a tela do vídeo ficar preta no OpenGL)
  - `icsee-vms --gl` (volta ao padrão OpenGL)
