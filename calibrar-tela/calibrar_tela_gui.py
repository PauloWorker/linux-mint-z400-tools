#!/usr/bin/env python3
"""Interface gráfica GTK 3 para calibração em hardware (CTM + Gamma) da tela."""

from __future__ import annotations

import os
from pathlib import Path
import sys

# Garante acesso ao módulo calibrar_tela na mesma pasta
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import calibrar_tela as ct

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk


def config_to_ui_values(cfg: dict) -> tuple[float, float, float]:
    """Converte config (saturation, gamma, rgb_gain) em (sat_pct, contrast_pct, warm_pct)."""
    sat_pct = float(cfg.get("saturation", 1.0)) * 100.0
    gamma = cfg.get("gamma", (1.0, 1.0, 1.0))
    # Usa média de R/G como base do contraste (gamma < 1 = mais contraste)
    g_base = (float(gamma[0]) + float(gamma[1])) / 2.0
    contrast_pct = (1.0 - g_base) * 100.0
    rgb_gain = cfg.get("rgb_gain", (1.0, 1.0, 1.0))
    warm_pct = max(0.0, (1.0 - float(rgb_gain[2])) * 100.0)
    return sat_pct, contrast_pct, warm_pct


def ui_values_to_hw(
    sat_pct: float, contrast_pct: float, warm_pct: float
) -> tuple[float, tuple[float, float, float], tuple[float, float, float]]:
    """Converte sliders da UI para (saturation, gamma_rgb, rgb_gain)."""
    sat = max(0.5, min(1.8, sat_pct / 100.0))
    g_base = max(0.75, min(1.25, 1.0 - (contrast_pct / 100.0)))
    warm = max(0.0, min(0.20, warm_pct / 100.0))
    # Leve ajuste proporcional no azul da gama e no ganho RGB para branco mais natural
    g_blue = max(0.72, g_base - warm * 0.40)
    gamma_rgb = (round(g_base, 3), round(g_base, 3), round(g_blue, 3))
    rgb_gain = (1.0, round(1.0 - warm * 0.25, 3), round(1.0 - warm, 3))
    return round(sat, 3), gamma_rgb, rgb_gain


class ColorPreviewArea(Gtk.DrawingArea):
    """Faixa de teste de cores, tons de pele e escala de cinza para avaliar ao vivo."""

    def __init__(self) -> None:
        super().__init__()
        self.set_size_request(-1, 56)
        self.connect("draw", self._on_draw)

    def _on_draw(self, _widget: Gtk.Widget, cr) -> bool:
        alloc = self.get_allocation()
        w, h = alloc.width, alloc.height
        half_h = h / 2.0

        # Linha superior: cores puras + tons de pele + pastéis
        colors = [
            (0.90, 0.15, 0.15),  # Vermelho
            (0.95, 0.55, 0.12),  # Laranja
            (0.95, 0.85, 0.15),  # Amarelo
            (0.18, 0.78, 0.25),  # Verde
            (0.12, 0.78, 0.85),  # Ciano
            (0.16, 0.42, 0.92),  # Azul
            (0.68, 0.25, 0.88),  # Roxo
            (0.88, 0.68, 0.55),  # Tom de pele claro
            (0.65, 0.43, 0.30),  # Tom de pele médio
            (0.38, 0.23, 0.16),  # Tom de pele escuro
        ]
        cw = w / len(colors)
        for i, (r, g, b) in enumerate(colors):
            cr.set_source_rgb(r, g, b)
            cr.rectangle(i * cw, 0, cw + 1, half_h)
            cr.fill()

        # Linha inferior: escala de 10 níveis de preto ao branco (avaliar contraste/gama)
        steps = 10
        sw = w / steps
        for i in range(steps):
            v = i / (steps - 1)
            cr.set_source_rgb(v, v, v)
            cr.rectangle(i * sw, half_h, sw + 1, half_h)
            cr.fill()

        # Borda sutil
        cr.set_source_rgba(0.5, 0.5, 0.5, 0.5)
        cr.set_line_width(1.0)
        cr.rectangle(0.5, 0.5, w - 1, h - 1)
        cr.stroke()
        return False


class CalibrarTelaWindow(Gtk.Window):
    def __init__(self) -> None:
        super().__init__(title="Calibração de Tela — Cores & Contraste")
        self.set_default_size(520, -1)
        self.set_resizable(False)
        self.set_border_width(14)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_name("preferences-desktop-display")

        self.output = ct.DEFAULT_OUTPUT
        self._updating_ui = False
        self._apply_timeout_id: int | None = None
        self._active_preset = "equilibrado"

        cfg = ct.load_config() or ct.PRESETS["equilibrado"]
        self._active_preset = cfg.get("preset", "equilibrado")
        self.output = cfg.get("output", ct.DEFAULT_OUTPUT)
        init_sat, init_contrast, init_warm = config_to_ui_values(cfg)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add(root)

        # Cabeçalho
        title_lbl = Gtk.Label()
        title_lbl.set_markup(
            "<span size='large' weight='bold'>Calibração de Tela em Hardware</span>\n"
            f"<span size='small' alpha='70%'>Saída {self.output} · Intel HD 4000 (CTM 3×3 + Gamma · 0% CPU)</span>"
        )
        title_lbl.set_xalign(0.0)
        root.pack_start(title_lbl, False, False, 0)

        # Perfis prontos
        presets_frame = Gtk.Frame(label=" Perfis Prontos ")
        presets_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        presets_box.set_border_width(8)
        presets_box.set_homogeneous(True)
        presets_frame.add(presets_box)

        preset_labels = [
            ("padrao", "Padrão"),
            ("equilibrado", "Equilibrado"),
            ("vibrante", "Vibrante"),
            ("cinema", "Cinema"),
            ("conforto", "Conforto"),
        ]
        self._preset_buttons: dict[str, Gtk.Button] = {}
        for key, label in preset_labels:
            btn = Gtk.Button(label=label)
            btn.set_tooltip_text(ct.PRESETS[key]["desc"])
            btn.connect("clicked", self._on_preset_clicked, key)
            presets_box.pack_start(btn, True, True, 0)
            self._preset_buttons[key] = btn
        root.pack_start(presets_frame, False, False, 0)

        # Sliders ao vivo
        sliders_frame = Gtk.Frame(label=" Ajuste Fino (Ao Vivo) ")
        grid = Gtk.Grid(column_spacing=10, row_spacing=10)
        grid.set_border_width(10)
        sliders_frame.add(grid)

        # 1. Saturação
        self.sat_val_lbl = Gtk.Label(xalign=1.0)
        self.sat_scale = self._make_scale(50.0, 180.0, 1.0, init_sat, [100.0, 120.0, 132.0])
        self._add_slider_row(grid, 0, "Saturação (Cores)", self.sat_scale, self.sat_val_lbl)

        # 2. Contraste / Gamma
        self.con_val_lbl = Gtk.Label(xalign=1.0)
        self.con_scale = self._make_scale(-20.0, 25.0, 1.0, init_contrast, [0.0, 7.0, 11.0])
        self._add_slider_row(grid, 1, "Contraste (Pretos)", self.con_scale, self.con_val_lbl)

        # 3. Temperatura / Calor (redução de azul)
        self.warm_val_lbl = Gtk.Label(xalign=1.0)
        self.warm_scale = self._make_scale(0.0, 20.0, 1.0, init_warm, [0.0, 4.0, 11.0])
        self._add_slider_row(grid, 2, "Calor (Menos Azul)", self.warm_scale, self.warm_val_lbl)

        root.pack_start(sliders_frame, False, False, 0)

        # Faixa visual de teste de cores e escala de cinza
        preview_frame = Gtk.Frame(label=" Referência Visual (Cores, Tons de Pele e Escala de Cinza) ")
        preview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        preview_box.set_border_width(8)
        preview_box.pack_start(ColorPreviewArea(), True, True, 0)
        preview_frame.add(preview_box)
        root.pack_start(preview_frame, False, False, 0)

        # Barra de status
        self.status_lbl = Gtk.Label(xalign=0.0)
        self.status_lbl.set_line_wrap(True)
        root.pack_start(self.status_lbl, False, False, 0)

        # Botões de ação
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        reset_btn = Gtk.Button(label="Padrão de Fábrica")
        reset_btn.connect("clicked", self._on_preset_clicked, "padrao")
        btn_box.pack_start(reset_btn, False, False, 0)

        revert_btn = Gtk.Button(label="Restaurar Salvo")
        revert_btn.connect("clicked", self._on_revert_clicked)
        btn_box.pack_start(revert_btn, False, False, 0)

        save_btn = Gtk.Button(label="Salvar como Padrão")
        save_btn.get_style_context().add_class("suggested-action")
        save_btn.connect("clicked", self._on_save_clicked)
        btn_box.pack_end(save_btn, False, False, 0)

        close_btn = Gtk.Button(label="Fechar")
        close_btn.connect("clicked", lambda _w: self.close())
        btn_box.pack_end(close_btn, False, False, 0)

        root.pack_start(btn_box, False, False, 0)

        self._refresh_labels()
        self._set_status(f"Perfil atual carregado: {self._active_preset}")
        self.connect("destroy", Gtk.main_quit)

    def _make_scale(
        self, low: float, high: float, step: float, value: float, marks: list[float]
    ) -> Gtk.Scale:
        adj = Gtk.Adjustment(value=value, lower=low, upper=high, step_increment=step, page_increment=5.0)
        scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adj)
        scale.set_draw_value(False)
        scale.set_hexpand(True)
        scale.set_digits(0)
        for m in marks:
            scale.add_mark(m, Gtk.PositionType.BOTTOM, None)
        scale.connect("value-changed", self._on_slider_changed)
        return scale

    def _add_slider_row(
        self, grid: Gtk.Grid, row: int, title: str, scale: Gtk.Scale, val_lbl: Gtk.Label
    ) -> None:
        lbl = Gtk.Label(label=title, xalign=0.0)
        lbl.set_size_request(145, -1)
        val_lbl.set_size_request(115, -1)
        grid.attach(lbl, 0, row, 1, 1)
        grid.attach(scale, 1, row, 1, 1)
        grid.attach(val_lbl, 2, row, 1, 1)

    def _refresh_labels(self) -> None:
        sat_pct = self.sat_scale.get_value()
        con_pct = self.con_scale.get_value()
        warm_pct = self.warm_scale.get_value()
        _, gamma_rgb, _ = ui_values_to_hw(sat_pct, con_pct, warm_pct)
        self.sat_val_lbl.set_text(f"{sat_pct:.0f}% ({sat_pct - 100:+.0f}%)")
        self.con_val_lbl.set_text(f"{con_pct:+.0f}% (γ {gamma_rgb[0]:.2f})")
        self.warm_val_lbl.set_text(f"{warm_pct:.0f}%")

    def _set_status(self, message: str, ok: bool = True) -> None:
        color = "#4ea8de" if ok else "#e63946"
        self.status_lbl.set_markup(f"<span size='small' foreground='{color}'>{GLib.markup_escape_text(message)}</span>")

    def _schedule_apply(self) -> None:
        if self._apply_timeout_id is not None:
            GLib.source_remove(self._apply_timeout_id)
        # Debounce curto (35 ms) para arrastar suave sem travar o X11
        self._apply_timeout_id = GLib.timeout_add(35, self._apply_now)

    def _apply_now(self) -> bool:
        self._apply_timeout_id = None
        sat, gamma_rgb, rgb_gain = ui_values_to_hw(
            self.sat_scale.get_value(),
            self.con_scale.get_value(),
            self.warm_scale.get_value(),
        )
        try:
            ct.apply_calibration(self.output, sat, gamma_rgb, rgb_gain)
            self._set_status(
                f"Aplicado ao vivo ({self._active_preset}) — clique em 'Salvar como Padrão' para manter ao reiniciar."
            )
        except Exception as exc:
            self._set_status(f"Erro ao aplicar calibração: {exc}", ok=False)
        return False

    def _on_slider_changed(self, _scale: Gtk.Scale) -> None:
        if self._updating_ui:
            return
        self._active_preset = "personalizado"
        self._refresh_labels()
        self._schedule_apply()

    def _on_preset_clicked(self, _btn: Gtk.Button, key: str) -> None:
        preset = ct.PRESETS[key]
        sat_pct, con_pct, warm_pct = config_to_ui_values(preset)
        self._updating_ui = True
        try:
            self.sat_scale.set_value(sat_pct)
            self.con_scale.set_value(con_pct)
            self.warm_scale.set_value(warm_pct)
        finally:
            self._updating_ui = False

        self._active_preset = key
        self._refresh_labels()
        try:
            ct.apply_calibration(
                self.output,
                float(preset["saturation"]),
                tuple(preset["gamma"]),
                tuple(preset["rgb_gain"]),
            )
            self._set_status(
                f"Perfil '{key}' aplicado ao vivo — clique em 'Salvar como Padrão' para gravar no boot."
            )
        except Exception as exc:
            self._set_status(f"Erro ao aplicar perfil '{key}': {exc}", ok=False)

    def _on_revert_clicked(self, _btn: Gtk.Button) -> None:
        cfg = ct.load_config() or ct.PRESETS["padrao"]
        sat_pct, con_pct, warm_pct = config_to_ui_values(cfg)
        self._updating_ui = True
        try:
            self.sat_scale.set_value(sat_pct)
            self.con_scale.set_value(con_pct)
            self.warm_scale.set_value(warm_pct)
        finally:
            self._updating_ui = False

        self._active_preset = cfg.get("preset", "padrao")
        self._refresh_labels()
        try:
            ct.apply_calibration(
                self.output,
                float(cfg["saturation"]),
                tuple(cfg["gamma"]),
                tuple(cfg["rgb_gain"]),
            )
            self._set_status(f"Restaurado para o perfil salvo: {self._active_preset}")
        except Exception as exc:
            self._set_status(f"Erro ao restaurar: {exc}", ok=False)

    def _on_save_clicked(self, _btn: Gtk.Button) -> None:
        if self._active_preset in ct.PRESETS:
            p = ct.PRESETS[self._active_preset]
            sat = float(p["saturation"])
            gamma_rgb = tuple(p["gamma"])
            rgb_gain = tuple(p["rgb_gain"])
        else:
            sat, gamma_rgb, rgb_gain = ui_values_to_hw(
                self.sat_scale.get_value(),
                self.con_scale.get_value(),
                self.warm_scale.get_value(),
            )
        try:
            ct.apply_calibration(self.output, sat, gamma_rgb, rgb_gain)
            ct.save_config(
                {
                    "preset": self._active_preset,
                    "output": self.output,
                    "saturation": sat,
                    "gamma": list(gamma_rgb),
                    "rgb_gain": list(rgb_gain),
                }
            )
            self._set_status(
                f"Salvo! O perfil '{self._active_preset}' será aplicado automaticamente ao ligar o notebook."
            )
        except Exception as exc:
            self._set_status(f"Erro ao salvar: {exc}", ok=False)


def main() -> int:
    os.environ.setdefault("DISPLAY", ":0")
    win = CalibrarTelaWindow()
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
