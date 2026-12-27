# Calibrar Tela (CTM 3×3 + Gamma em Hardware)

Ajusta **saturação (Digital Vibrance Rec.709)**, **contraste (Gamma)** e **balanço de branco** diretamente no hardware da GPU Intel (`libXrandr` / DRM CTM 3×3, **0% CPU**).

## Uso
```bash
# Interface gráfica (GTK 3)
python3 calibrar_tela_gui.py

# Linha de comando
python3 calibrar_tela.py equilibrado   # vibrante | cinema | conforto | padrao | status
python3 calibrar_tela.py --sat 1.25 --gamma 0.91 --warm 0.05
```

## Instalação do atalho e autostart
- Copie `calibrar-tela-gui.desktop` para `~/.local/share/applications/`.
- Copie `calibrar-tela-autostart.desktop` para `~/.config/autostart/calibrar-tela.desktop`.
