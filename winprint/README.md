# WinPrint (Captura de Tela Leve em C + GTK 3)

Ferramenta nativa em **C11 + GTK 3 + Cairo** (~31 KB compilado) inspirada no **`Shift + Win + S`** do Windows 10.

## Recursos
- Congela e escurece a tela com recorte por arraste (dimensões ao vivo em px).
- **`F`** captura tela inteira · **`Esc`** ou **botão direito** cancela.
- Copia imediatamente como `image/png` para a área de transferência (`xclip`) para colar com `Ctrl+V`.
- Abre diálogo leve com miniatura perguntando se deseja salvar em `~/Pictures/PrintScreens/`.

## Compilar e instalar
```bash
sudo apt install -y gcc pkg-config libgtk-3-dev xclip
make
sudo install -m 0755 winprint /usr/local/bin/winprint
```
Configure o atalho global `<Shift><Super>s` apontando para `/usr/local/bin/winprint`.
