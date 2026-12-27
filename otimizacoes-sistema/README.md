# Otimizações de Sistema (Linux Mint 27 · Lenovo Z400)

Arquivos de configuração aplicados para estabilidade térmica, rede, ZRAM e redução de escritas no SSD:

| Arquivo | Destino no Sistema | Função |
| --- | --- | --- |
| `apply-cpu-thermal-limit.sh` | `/usr/local/sbin/` | Desativa Turbo Boost (`no_turbo=1`) e limita clock máximo a 2,6 GHz |
| `cpu-thermal-limit.service` | `/etc/systemd/system/` | Aplica o limite térmico automaticamente no boot |
| `cpu-thermal-limit.sleep` | `/lib/systemd/system-sleep/cpu-thermal-limit` | Reaplica o limite térmico após suspensão |
| `zz-wifi-powersave-off.conf` | `/etc/NetworkManager/conf.d/` | Desativa Wi-Fi Power Save (menor jitter/latência) |
| `99-network-speed.conf` | `/etc/sysctl.d/` | Ativa TCP BBR + `fq` + buffers TCP otimizados |
| `bbr.conf` | `/etc/modules-load.d/` | Carrega módulo `tcp_bbr` no boot |
| `iwlwifi-speed.conf` | `/etc/modprobe.d/` | Ativa TX AMPDU aggregation (`11n_disable=8`) no `iwlwifi` |
| `zram-generator.conf` | `/etc/systemd/` | Configura ZRAM swap (até 4 GiB, prioridade 100) |
| `99-zram-ssd.conf` | `/etc/sysctl.d/` | Ajusta `vm.swappiness=30` e `vm.page-cluster=0` |
| `size-limit.conf` | `/etc/systemd/journald.conf.d/` | Limita logs do `journald` a 100 MB / 1 mês |

*(Observação: arquivos sensíveis como `sudoers` ou credenciais não são versionados neste repositório público.)*
