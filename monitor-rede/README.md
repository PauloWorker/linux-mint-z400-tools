# Monitor de Velocidade de Internet para Linux

Monitor em tempo real de tráfego de rede (Download/Upload em Mbps e MB/s, sparklines, picos, totais da sessão, ping/jitter ao vivo, status do Wi-Fi) + **teste de velocidade integrado** (Cloudflare Speed).

## Como executar

```bash
# Modo ao vivo no terminal
~/monitor-rede/monitor_rede.py

# Teste completo de velocidade (Download, Upload, Ping, Jitter e DNS)
~/monitor-rede/monitor_rede.py --speedtest

# Snapshot único rápido
~/monitor-rede/monitor_rede.py --once
```

## Atalhos no modo ao vivo
- `t`: disparar um **Teste de Velocidade** sem sair do monitor
- `p` ou `Espaço`: pausar / retomar
- `z`: zerar picos da sessão
- `q` ou `Ctrl+C`: sair
