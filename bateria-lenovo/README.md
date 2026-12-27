# Gerenciador Automático de Bateria Lenovo (`conservation_mode`)

Usa o `conservation_mode` nativo do EC da Lenovo (`ideapad_acpi`) para manter a carga entre **75% e 80%** automaticamente na tomada, com opção manual de **100% uma vez**.

## Comandos (`bateria-modo`)
```bash
bateria-modo        # exibe status atual da bateria e do EC
bateria-modo auto   # automático inteligente (75%–80%)
bateria-modo 100    # libera carga até 100% uma vez (volta ao auto ao desconectar)
bateria-modo 60     # trava no modo conservação clássico (~60%)
```

## Destinos dos arquivos no sistema
- `lenovo-battery-guard.conf` → `/etc/lenovo-battery-guard.conf`
- `lenovo-battery-guard` → `/usr/local/sbin/lenovo-battery-guard`
- `bateria-modo` → `/usr/local/bin/bateria-modo`
- `lenovo-battery-guard.service` e `.timer` → `/etc/systemd/system/`
- `99-lenovo-battery-guard.rules` → `/etc/udev/rules.d/`
- `lenovo-battery-guard.sleep` → `/lib/systemd/system-sleep/lenovo-battery-guard`
