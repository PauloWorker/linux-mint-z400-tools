#!/usr/bin/env python3
"""Calibrador de cores, contraste e saturação em hardware (CTM + Gamma) para LVDS-1."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any


CONFIG_PATH = Path.home() / ".config" / "calibrar-tela.json"
DEFAULT_OUTPUT = "LVDS-1"

# Pesos de luminância Rec.709 (mantêm cinzas e brancos neutros ao ajustar saturação)
RW, GW, BW = 0.2126, 0.7152, 0.0722

PRESETS: dict[str, dict[str, Any]] = {
    "padrao": {
        "desc": "Padrão de fábrica (sem alteração — CTM identidade, gama 1.0)",
        "saturation": 1.00,
        "gamma": (1.00, 1.00, 1.00),
        "rgb_gain": (1.00, 1.00, 1.00),
    },
    "equilibrado": {
        "desc": "Equilibrado para TN 64.8% sRGB (saturação +20%, contraste suave, branco menos frio)",
        "saturation": 1.20,
        "gamma": (0.93, 0.93, 0.91),
        "rgb_gain": (1.00, 0.99, 0.96),
    },
    "vibrante": {
        "desc": "Vibrante / Jogos & Moonlight (saturação +32%, pretos mais fundos)",
        "saturation": 1.32,
        "gamma": (0.89, 0.89, 0.88),
        "rgb_gain": (1.00, 0.99, 0.97),
    },
    "cinema": {
        "desc": "Cinema / Vídeos (saturação +24%, contraste acentuado e branco D65 quente)",
        "saturation": 1.24,
        "gamma": (0.90, 0.90, 0.87),
        "rgb_gain": (1.00, 0.98, 0.94),
    },
    "conforto": {
        "desc": "Conforto / Leitura (saturação +15%, redução de luz azul)",
        "saturation": 1.15,
        "gamma": (0.95, 0.94, 0.88),
        "rgb_gain": (1.00, 0.97, 0.89),
    },
}


def float_to_drm_s31_32_pair(val: float) -> tuple[int, int]:
    """Converte float para formato sign-magnitude S31.32 do DRM (low32, high32)."""
    sign_bit = (1 << 63) if val < 0.0 else 0
    magnitude = int(round(abs(val) * (1 << 32)))
    raw = sign_bit | (magnitude & ((1 << 63) - 1))
    low = raw & 0xFFFFFFFF
    high = (raw >> 32) & 0xFFFFFFFF
    return low, high


def build_ctm_matrix(saturation: float, rgb_gain: tuple[float, float, float]) -> list[float]:
    """Gera matriz 3x3 (9 floats) combinando saturação Rec.709 e ganho RGB."""
    s = max(0.0, min(2.0, saturation))
    rg, gg, bg = rgb_gain
    sr = (1.0 - s) * RW
    sg = (1.0 - s) * GW
    sb = (1.0 - s) * BW
    return [
        (sr + s) * rg, sg * rg,       sb * rg,
        sr * gg,       (sg + s) * gg, sb * gg,
        sr * bg,       sg * bg,       (sb + s) * bg,
    ]


class _XRRScreenResources(ctypes.Structure):
    _fields_ = [
        ("timestamp", ctypes.c_ulong),
        ("configTimestamp", ctypes.c_ulong),
        ("ncrtc", ctypes.c_int),
        ("crtcs", ctypes.POINTER(ctypes.c_ulong)),
        ("noutput", ctypes.c_int),
        ("outputs", ctypes.POINTER(ctypes.c_ulong)),
        ("nmode", ctypes.c_int),
        ("modes", ctypes.c_void_p),
    ]


class _XRROutputInfo(ctypes.Structure):
    _fields_ = [
        ("timestamp", ctypes.c_ulong),
        ("crtc", ctypes.c_ulong),
        ("name", ctypes.c_char_p),
        ("nameLen", ctypes.c_int),
        ("mm_width", ctypes.c_ulong),
        ("mm_height", ctypes.c_ulong),
        ("connection", ctypes.c_ushort),
        ("subpixel_order", ctypes.c_ushort),
        ("ncrtc", ctypes.c_int),
        ("crtcs", ctypes.POINTER(ctypes.c_ulong)),
        ("nclone", ctypes.c_int),
        ("clones", ctypes.POINTER(ctypes.c_ulong)),
        ("nmode", ctypes.c_int),
        ("npreferred", ctypes.c_int),
        ("modes", ctypes.POINTER(ctypes.c_ulong)),
    ]


def _set_ctm_xrandr_xlib(display_name: str, output_name: str, matrix: list[float]) -> None:
    """Escreve a matriz CTM 3x3 diretamente via libXrandr (XA_INTEGER, format=32, nitems=18)."""
    x11 = ctypes.CDLL("libX11.so.6")
    xr = ctypes.CDLL("libXrandr.so.2")

    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XInternAtom.restype = ctypes.c_ulong

    xr.XRRGetScreenResourcesCurrent.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    xr.XRRGetScreenResourcesCurrent.restype = ctypes.POINTER(_XRRScreenResources)
    xr.XRRFreeScreenResources.argtypes = [ctypes.POINTER(_XRRScreenResources)]
    xr.XRRGetOutputInfo.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_XRRScreenResources),
        ctypes.c_ulong,
    ]
    xr.XRRGetOutputInfo.restype = ctypes.POINTER(_XRROutputInfo)
    xr.XRRFreeOutputInfo.argtypes = [ctypes.POINTER(_XRROutputInfo)]
    xr.XRRChangeOutputProperty.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_int,
    ]

    dpy = x11.XOpenDisplay(display_name.encode("utf-8"))
    if not dpy:
        raise RuntimeError(f"Não foi possível abrir o display X11 '{display_name}'.")

    try:
        root = x11.XDefaultRootWindow(dpy)
        atom_ctm = x11.XInternAtom(dpy, b"CTM", 0)
        xa_integer = 19  # XA_INTEGER
        prop_mode_replace = 0

        res = xr.XRRGetScreenResourcesCurrent(dpy, root)
        if not res:
            raise RuntimeError("XRRGetScreenResourcesCurrent falhou.")

        target_out = None
        try:
            for i in range(res.contents.noutput):
                out_id = res.contents.outputs[i]
                info = xr.XRRGetOutputInfo(dpy, res, out_id)
                if not info:
                    continue
                try:
                    name = (info.contents.name or b"").decode("utf-8", errors="ignore")
                    if name == output_name:
                        target_out = out_id
                        break
                finally:
                    xr.XRRFreeOutputInfo(info)
        finally:
            xr.XRRFreeScreenResources(res)

        if target_out is None:
            raise RuntimeError(f"Saída de vídeo '{output_name}' não encontrada no XRandR.")

        # Em Xlib 64-bit, format=32 usa array de c_ulong (cada elemento armazena 32 bits úteis)
        buf = (ctypes.c_ulong * 18)()
        for idx, val in enumerate(matrix):
            low, high = float_to_drm_s31_32_pair(val)
            buf[idx * 2] = low
            buf[idx * 2 + 1] = high

        xr.XRRChangeOutputProperty(
            dpy,
            target_out,
            atom_ctm,
            xa_integer,
            32,
            prop_mode_replace,
            ctypes.byref(buf),
            18,
        )
        x11.XSync(dpy, 0)
    finally:
        x11.XCloseDisplay(dpy)


def apply_calibration(
    output: str,
    saturation: float,
    gamma: tuple[float, float, float],
    rgb_gain: tuple[float, float, float],
) -> None:
    env = os.environ.copy()
    display = env.setdefault("DISPLAY", ":0")

    matrix = build_ctm_matrix(saturation, rgb_gain)
    _set_ctm_xrandr_xlib(display, output, matrix)

    gr, gg, gb = gamma
    gamma_str = f"{gr:.3f}:{gg:.3f}:{gb:.3f}"
    subprocess.run(
        ["xrandr", "--output", output, "--gamma", gamma_str],
        check=True,
        env=env,
    )


def save_config(data: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def load_config() -> dict[str, Any] | None:
    if not CONFIG_PATH.is_file():
        return None
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def show_status(output: str) -> None:
    cfg = load_config()
    if cfg:
        print(f"Perfil salvo: {cfg.get('preset', 'personalizado')}")
        print(f"  Saída:      {cfg.get('output', output)}")
        print(f"  Saturação:  {cfg['saturation']:.2f} ({(cfg['saturation']-1)*100:+.0f}%)")
        print(f"  Gamma RGB:  {cfg['gamma'][0]:.2f} : {cfg['gamma'][1]:.2f} : {cfg['gamma'][2]:.2f}")
        print(f"  Ganho RGB:  {cfg['rgb_gain'][0]:.2f} : {cfg['rgb_gain'][1]:.2f} : {cfg['rgb_gain'][2]:.2f}")
    else:
        print("Nenhum perfil salvo ainda (usando padrão do sistema).")

    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    try:
        out = subprocess.check_output(["xrandr", "--verbose"], text=True, env=env)
        lines = out.splitlines()
        in_out = False
        print(f"\nEstado atual no xrandr ({output}):")
        for i, line in enumerate(lines):
            if line.startswith(f"{output} "):
                in_out = True
                continue
            if in_out and line and not line[0].isspace():
                break
            if in_out and ("Gamma:" in line or "CTM:" in line):
                print(" ", line.strip())
                if "CTM:" in line:
                    for j in range(1, 3):
                        if i + j < len(lines):
                            print("   ", lines[i + j].strip())
    except Exception as exc:
        print(f"Não foi possível consultar xrandr: {exc}", file=sys.stderr)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="calibrar-tela",
        description="Ajusta saturação (CTM 3x3 em hardware), contraste (Gamma) e balanço de branco da tela.",
    )
    parser.add_argument(
        "preset",
        nargs="?",
        choices=tuple(PRESETS.keys()) + ("status", "listar"),
        help="Perfil a aplicar: equilibrado, vibrante, cinema, conforto, padrao, status ou listar.",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        help=f"Saída xrandr (padrão: {DEFAULT_OUTPUT}).",
    )
    parser.add_argument(
        "--sat",
        type=float,
        default=None,
        help="Saturação personalizada (ex: 1.0 = padrão, 1.25 = +25%%).",
    )
    parser.add_argument(
        "--gamma",
        type=float,
        default=None,
        help="Gama personalizada para contraste (ex: 0.92 = mais contraste, 1.0 = padrão).",
    )
    parser.add_argument(
        "--warm",
        type=float,
        default=None,
        help="Redução de azul no branco (0.0 a 0.20, ex: 0.05 = leve aquecimento).",
    )
    parser.add_argument(
        "--apply-saved",
        action="store_true",
        help="Reaplica o último perfil salvo (usado na inicialização do sistema).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if args.apply_saved:
        cfg = load_config()
        if not cfg:
            return 0
        apply_calibration(
            cfg.get("output", args.output),
            float(cfg["saturation"]),
            tuple(cfg["gamma"]),
            tuple(cfg["rgb_gain"]),
        )
        return 0

    if args.preset == "listar":
        print("Perfis disponíveis:\n")
        for name, p in PRESETS.items():
            print(f"  {name:12s} — {p['desc']}")
        return 0

    if args.preset in (None, "status") and args.sat is None and args.gamma is None and args.warm is None:
        show_status(args.output)
        return 0

    if args.preset and args.preset in PRESETS:
        p = PRESETS[args.preset]
        preset_name = args.preset
        sat = float(p["saturation"])
        gamma = tuple(p["gamma"])
        rgb_gain = tuple(p["rgb_gain"])
    else:
        base = load_config() or PRESETS["equilibrado"]
        preset_name = "personalizado"
        sat = float(base["saturation"])
        gamma = tuple(base["gamma"])
        rgb_gain = tuple(base["rgb_gain"])

    if args.sat is not None:
        sat = max(0.5, min(1.8, args.sat))
        preset_name = "personalizado"
    if args.gamma is not None:
        g = max(0.70, min(1.30, args.gamma))
        gamma = (g, g, g)
        preset_name = "personalizado"
    if args.warm is not None:
        w = max(0.0, min(0.20, args.warm))
        rgb_gain = (1.0, round(1.0 - w * 0.25, 3), round(1.0 - w, 3))
        preset_name = "personalizado"

    apply_calibration(args.output, sat, gamma, rgb_gain)
    save_config(
        {
            "preset": preset_name,
            "output": args.output,
            "saturation": sat,
            "gamma": list(gamma),
            "rgb_gain": list(rgb_gain),
        }
    )
    print(f"Perfil '{preset_name}' aplicado com sucesso em {args.output}!")
    show_status(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
