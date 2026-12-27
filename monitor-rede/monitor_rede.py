#!/usr/bin/env python3
"""Monitor de velocidade de internet e teste de conexão em tempo real para Linux."""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
import re
import select
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any

try:
    import termios
    import tty
except ImportError:  # pragma: no cover
    termios = None
    tty = None

try:
    import psutil
except ImportError:
    print("Erro: biblioteca 'psutil' não encontrada.", file=sys.stderr)
    sys.exit(1)

try:
    from rich import box
    from rich.align import Align
    from rich.console import Console, Group
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
except ImportError:
    print("Erro: biblioteca 'rich' não encontrada.", file=sys.stderr)
    sys.exit(1)


SPARK_CHARS = "▁▂▃▄▅▆▇█"
DEFAULT_PING_HOST = "1.1.1.1"


def format_bytes(num_bytes: float) -> str:
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    val = float(max(0.0, num_bytes))
    for unit in units:
        if val < 1024.0 or unit == units[-1]:
            return f"{int(val)} {unit}" if unit == "B" else f"{val:.2f} {unit}"
        val /= 1024.0
    return f"{val:.2f} TiB"


def format_speed_mbps(bytes_per_sec: float) -> str:
    mbps = max(0.0, bytes_per_sec) * 8.0 / 1_000_000.0
    if mbps >= 100.0:
        return f"{mbps:6.1f} Mbps"
    if mbps >= 1.0:
        return f"{mbps:6.2f} Mbps"
    kbps = max(0.0, bytes_per_sec) * 8.0 / 1_000.0
    return f"{kbps:6.1f} Kbps"


def format_speed_bytes(bytes_per_sec: float) -> str:
    val = float(max(0.0, bytes_per_sec))
    if val >= 1024 * 1024:
        return f"{val / (1024 * 1024):.2f} MB/s"
    if val >= 1024:
        return f"{val / 1024:.1f} KB/s"
    return f"{int(val)} B/s"


def render_sparkline(values: deque[float], width: int = 28, style: str = "cyan") -> Text:
    text = Text()
    data = list(values)[-width:]
    max_val = max(data) if data else 0.0
    max_scale = max(max_val, 12_500.0)  # mínimo de 100 Kbps para não exagerar ruído
    if len(data) < width:
        text.append("·" * (width - len(data)), style="bright_black")
    for val in data:
        ratio = max(0.0, min(1.0, val / max_scale))
        idx = min(len(SPARK_CHARS) - 1, int(ratio * (len(SPARK_CHARS) - 1)))
        text.append(SPARK_CHARS[idx], style=style)
    return text


def get_default_route_info() -> tuple[str | None, str | None]:
    """Retorna (interface_padrao, gateway_ip) via `ip route`."""
    if not shutil.which("ip"):
        return None, None
    try:
        out = subprocess.check_output(
            ["ip", "-4", "route", "show", "default"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.5,
        )
        for line in out.splitlines():
            parts = line.split()
            gw = None
            dev = None
            if "via" in parts:
                idx = parts.index("via")
                if idx + 1 < len(parts):
                    gw = parts[idx + 1]
            if "dev" in parts:
                idx = parts.index("dev")
                if idx + 1 < len(parts):
                    dev = parts[idx + 1]
            if dev:
                return dev, gw
    except Exception:
        pass
    return None, None


def get_wifi_details(iface: str) -> dict[str, Any]:
    """Lê SSID, frequência, sinal (dBm), bitrate e power_save via `iw`."""
    info: dict[str, Any] = {}
    if not shutil.which("iw"):
        return info
    try:
        out = subprocess.check_output(
            ["iw", "dev", iface, "link"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.5,
        )
        if "Not connected." in out:
            return info
        for line in out.splitlines():
            s = line.strip()
            if s.startswith("SSID:"):
                info["ssid"] = s.split(":", 1)[1].strip()
            elif s.startswith("freq:"):
                info["freq_mhz"] = s.split(":", 1)[1].strip()
            elif s.startswith("signal:"):
                info["signal"] = s.split(":", 1)[1].strip()
            elif s.startswith("rx bitrate:"):
                info["rx_bitrate"] = s.split(":", 1)[1].strip()
            elif s.startswith("tx bitrate:"):
                info["tx_bitrate"] = s.split(":", 1)[1].strip()
    except Exception:
        pass
    try:
        ps_out = subprocess.check_output(
            ["iw", "dev", iface, "get", "power_save"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1.0,
        )
        if ":" in ps_out:
            info["power_save"] = ps_out.split(":", 1)[1].strip()
    except Exception:
        pass
    return info


def get_interface_ipv4(iface: str) -> str:
    addrs = psutil.net_if_addrs().get(iface, [])
    for a in addrs:
        if a.family == socket.AF_INET:
            return a.address
    return "-"


def ping_once(host: str, timeout_s: float = 1.5) -> float | None:
    """Executa 1 pacote ICMP ping e retorna latência em ms, ou None se falhar."""
    if not shutil.which("ping"):
        return None
    try:
        out = subprocess.check_output(
            ["ping", "-n", "-c", "1", "-W", str(max(1, int(round(timeout_s)))), host],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout_s + 1.0,
        )
        m = re.search(r"time[=<]([0-9.]+)\s*ms", out)
        if m:
            return float(m.group(1))
    except Exception:
        pass
    return None


def ping_batch(host: str, count: int = 10, interval: float = 0.2) -> dict[str, Any]:
    """Mede latência média, mínima, máxima, jitter e perda de pacotes."""
    result: dict[str, Any] = {
        "host": host,
        "sent": count,
        "received": 0,
        "loss_pct": 100.0,
        "min_ms": None,
        "avg_ms": None,
        "max_ms": None,
        "jitter_ms": None,
    }
    if not shutil.which("ping"):
        return result
    try:
        proc = subprocess.run(
            ["ping", "-n", "-c", str(count), "-i", str(interval), "-W", "2", host],
            capture_output=True,
            text=True,
            timeout=max(5.0, count * interval + 4.0),
        )
        rtts = [float(m) for m in re.findall(r"time[=<]([0-9.]+)\s*ms", proc.stdout)]
        result["received"] = len(rtts)
        result["loss_pct"] = max(0.0, (1.0 - len(rtts) / count) * 100.0)
        if rtts:
            result["min_ms"] = min(rtts)
            result["avg_ms"] = statistics.mean(rtts)
            result["max_ms"] = max(rtts)
            if len(rtts) >= 2:
                diffs = [abs(rtts[i] - rtts[i - 1]) for i in range(1, len(rtts))]
                result["jitter_ms"] = statistics.mean(diffs)
            else:
                result["jitter_ms"] = 0.0
    except Exception:
        pass
    return result


def measure_dns_ms(domain: str = "cloudflare.com") -> float | None:
    t0 = time.monotonic()
    try:
        socket.getaddrinfo(domain, 443)
        return (time.monotonic() - t0) * 1000.0
    except Exception:
        return None


def run_speedtest(
    download_bytes: int = 25_000_000,
    upload_bytes: int = 10_000_000,
    ping_host: str = DEFAULT_PING_HOST,
) -> dict[str, Any]:
    """Executa teste completo de conectividade (Ping, Jitter, DNS, Download e Upload)."""
    iface, gw = get_default_route_info()
    res: dict[str, Any] = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "iface": iface or "-",
        "gateway": gw or "-",
        "local_ip": get_interface_ipv4(iface) if iface else "-",
        "wifi": get_wifi_details(iface) if iface else {},
        "gw_ping": ping_batch(gw, count=6, interval=0.2) if gw else None,
        "inet_ping": ping_batch(ping_host, count=10, interval=0.2),
        "dns_ms": measure_dns_ms("cloudflare.com"),
        "public_ip": None,
        "isp_city": None,
        "download_mbps": None,
        "upload_mbps": None,
        "error": None,
    }

    headers = {"User-Agent": "monitor-rede-linux/1.0"}

    # Metadados públicos (IP / cidade / servidor Cloudflare)
    try:
        req = urllib.request.Request("https://speed.cloudflare.com/meta", headers=headers)
        with urllib.request.urlopen(req, timeout=6) as resp:
            meta = json.loads(resp.read().decode("utf-8", errors="ignore"))
            res["public_ip"] = meta.get("clientIp")
            city = meta.get("city") or ""
            region = meta.get("region") or ""
            org = meta.get("asOrganization") or ""
            parts = [p for p in (org, f"{city}/{region}".strip("/")) if p]
            res["isp_city"] = " · ".join(parts) if parts else None
    except Exception:
        pass

    # Download (Cloudflare Speed)
    try:
        url_dl = f"https://speed.cloudflare.com/__down?bytes={download_bytes}"
        req = urllib.request.Request(url_dl, headers=headers)
        total_read = 0
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=25) as resp:
            while True:
                chunk = resp.read(262_144)
                if not chunk:
                    break
                total_read += len(chunk)
        elapsed = max(0.05, time.monotonic() - t0)
        if total_read > 0:
            res["download_mbps"] = (total_read * 8.0) / (elapsed * 1_000_000.0)
    except Exception as exc:
        res["error"] = f"Falha no teste de download: {exc}"

    # Upload (Cloudflare Speed)
    try:
        payload = os.urandom(262_144) * (upload_bytes // 262_144)
        url_ul = "https://speed.cloudflare.com/__up"
        req = urllib.request.Request(
            url_ul,
            data=payload,
            method="POST",
            headers={**headers, "Content-Type": "application/octet-stream"},
        )
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=25) as resp:
            resp.read()
        elapsed = max(0.05, time.monotonic() - t0)
        res["upload_mbps"] = (len(payload) * 8.0) / (elapsed * 1_000_000.0)
    except Exception as exc:
        if not res["error"]:
            res["error"] = f"Falha no teste de upload: {exc}"

    return res


@dataclass
class PingTracker:
    host: str
    gw_host: str | None = None
    history_ms: deque[float] = field(default_factory=lambda: deque(maxlen=30))
    gw_history_ms: deque[float] = field(default_factory=lambda: deque(maxlen=30))
    sent: int = 0
    lost: int = 0
    last_ms: float | None = None
    last_gw_ms: float | None = None
    _stop: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def start(self) -> None:
        t = threading.Thread(target=self._loop, daemon=True)
        t.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            rtt = ping_once(self.host, timeout_s=1.2)
            gw_rtt = ping_once(self.gw_host, timeout_s=1.0) if self.gw_host else None
            with self._lock:
                self.sent += 1
                self.last_ms = rtt
                if rtt is None:
                    self.lost += 1
                else:
                    self.history_ms.append(rtt)
                self.last_gw_ms = gw_rtt
                if gw_rtt is not None:
                    self.gw_history_ms.append(gw_rtt)
            self._stop.wait(1.5)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            hist = list(self.history_ms)
            gw_hist = list(self.gw_history_ms)
            loss_pct = (self.lost / self.sent * 100.0) if self.sent > 0 else 0.0
            jitter = None
            if len(hist) >= 2:
                jitter = statistics.mean(abs(hist[i] - hist[i - 1]) for i in range(1, len(hist)))
            return {
                "host": self.host,
                "gw_host": self.gw_host,
                "last_ms": self.last_ms,
                "avg_ms": statistics.mean(hist) if hist else None,
                "jitter_ms": jitter,
                "loss_pct": loss_pct,
                "last_gw_ms": self.last_gw_ms,
                "avg_gw_ms": statistics.mean(gw_hist) if gw_hist else None,
            }


@dataclass
class NetState:
    iface: str
    gateway: str | None
    rx_history: deque[float] = field(default_factory=lambda: deque(maxlen=40))
    tx_history: deque[float] = field(default_factory=lambda: deque(maxlen=40))
    peak_rx_bps: float = 0.0
    peak_tx_bps: float = 0.0
    start_rx_bytes: int = 0
    start_tx_bytes: int = 0
    prev_rx_bytes: int = 0
    prev_tx_bytes: int = 0
    prev_time: float = 0.0
    paused: bool = False
    speedtest_running: bool = False
    last_speedtest: dict[str, Any] | None = None


def pick_interface(requested: str | None) -> tuple[str, str | None]:
    default_if, gw = get_default_route_info()
    if requested:
        return requested, gw if requested == default_if else None
    if default_if:
        return default_if, gw
    stats = psutil.net_if_stats()
    for name, st in stats.items():
        if name != "lo" and st.isup:
            return name, None
    return "lo", None


def ping_style(ms: float | None) -> str:
    if ms is None:
        return "bold red"
    if ms >= 100.0:
        return "bold red"
    if ms >= 45.0:
        return "yellow"
    return "green"


def render_speedtest_panel(st: dict[str, Any]) -> Panel:
    grid = Table.grid(expand=True, padding=(0, 2))
    grid.add_column(ratio=1)
    grid.add_column(ratio=1)

    dl = f"{st['download_mbps']:.2f} Mbps" if st["download_mbps"] is not None else "Indisponível"
    ul = f"{st['upload_mbps']:.2f} Mbps" if st["upload_mbps"] is not None else "Indisponível"

    left = Table.grid(padding=(0, 1))
    left.add_column(style="bold dim", no_wrap=True)
    left.add_column()
    left.add_row("Download:", Text(dl, style="bold green" if st["download_mbps"] else "red"))
    left.add_row("Upload:", Text(ul, style="bold cyan" if st["upload_mbps"] else "red"))
    if st.get("dns_ms") is not None:
        left.add_row("DNS:", Text(f"{st['dns_ms']:.1f} ms", style=ping_style(st["dns_ms"])))
    if st.get("public_ip"):
        left.add_row("IP Público:", Text(st["public_ip"], style="white"))
    if st.get("isp_city"):
        left.add_row("Provedor:", Text(st["isp_city"], style="dim"))

    right = Table.grid(padding=(0, 1))
    right.add_column(style="bold dim", no_wrap=True)
    right.add_column()

    ipg = st.get("inet_ping") or {}
    if ipg.get("avg_ms") is not None:
        right.add_row(
            f"Ping ({ipg['host']}):",
            Text(
                f"{ipg['avg_ms']:.1f} ms (min {ipg['min_ms']:.1f} / max {ipg['max_ms']:.1f})",
                style=ping_style(ipg["avg_ms"]),
            ),
        )
        right.add_row(
            "Jitter / Perda:",
            Text(
                f"{ipg['jitter_ms']:.2f} ms  │  {ipg['loss_pct']:.0f}% perda",
                style="green" if ipg["loss_pct"] == 0 else "bold red",
            ),
        )
    else:
        right.add_row("Ping Internet:", Text("Sem resposta", style="bold red"))

    gw = st.get("gw_ping")
    if gw and gw.get("avg_ms") is not None:
        right.add_row(
            f"Roteador ({gw['host']}):",
            Text(
                f"{gw['avg_ms']:.1f} ms (jitter {gw['jitter_ms']:.2f} ms, perda {gw['loss_pct']:.0f}%)",
                style=ping_style(gw["avg_ms"]),
            ),
        )

    wifi = st.get("wifi") or {}
    if wifi.get("ssid"):
        w_txt = f"{wifi['ssid']} · {wifi.get('signal', '?')} · RX {wifi.get('rx_bitrate', '?')}"
        right.add_row("Wi-Fi:", Text(w_txt, style="cyan"))

    grid.add_row(left, right)
    rows: list[Any] = [grid]
    if st.get("error"):
        rows.append(Text(f"Aviso: {st['error']}", style="yellow"))

    title = f"[bold green]Teste de Velocidade[/] [dim]({st['timestamp']} · {st['iface']})[/]"
    return Panel(Group(*rows), title=title, box=box.ROUNDED, border_style="green")


def render_live_dashboard(
    state: NetState,
    rx_bps: float,
    tx_bps: float,
    cur_counters: Any,
    ping_snap: dict[str, Any],
    interval: float,
    interactive: bool,
) -> Group:
    wifi = get_wifi_details(state.iface)
    local_ip = get_interface_ipv4(state.iface)
    if_stat = psutil.net_if_stats().get(state.iface)
    link_speed = f"{if_stat.speed} Mbps" if if_stat and if_stat.speed > 0 else "N/D"

    status_badge = (
        Text(" PAUSADO ", style="bold black on yellow")
        if state.paused
        else (
            Text(" TESTANDO... ", style="bold black on cyan")
            if state.speedtest_running
            else Text(" AO VIVO ", style="bold black on green")
        )
    )

    hdr = Table.grid(expand=True)
    hdr.add_column(ratio=1, justify="left")
    hdr.add_column(ratio=1, justify="right")
    left_hdr = Text()
    left_hdr.append(" Monitor de Velocidade de Internet ", style="bold cyan")
    left_hdr.append("│ ", style="bright_black")
    left_hdr.append(f"{state.iface} ", style="bold white")
    left_hdr.append(f"({local_ip})", style="dim")

    right_hdr = Text()
    if wifi.get("ssid"):
        right_hdr.append(f"Wi-Fi: {wifi['ssid']} ({wifi.get('signal', '?')})  ", style="cyan")
    elif state.gateway:
        right_hdr.append(f"Gateway: {state.gateway}  ", style="dim")
    right_hdr.append(f"{datetime.now().strftime('%H:%M:%S')} ({interval:.1f}s) ", style="dim")
    right_hdr.append_text(status_badge)
    hdr.add_row(left_hdr, right_hdr)
    header_panel = Panel(hdr, box=box.ROUNDED, style="cyan", padding=(0, 1))

    # Painel de Velocidade em Tempo Real
    speed_tbl = Table.grid(expand=True, padding=(0, 1))
    speed_tbl.add_column(no_wrap=True)
    speed_tbl.add_column(no_wrap=True)
    speed_tbl.add_column(no_wrap=True)
    speed_tbl.add_column(ratio=1, justify="right")

    speed_tbl.add_row(
        Text("▼ Download ", style="bold green"),
        Text(format_speed_mbps(rx_bps), style="bold green"),
        Text(f"({format_speed_bytes(rx_bps)})", style="dim"),
        render_sparkline(state.rx_history, width=32, style="green"),
    )
    speed_tbl.add_row(
        Text("▲ Upload   ", style="bold magenta"),
        Text(format_speed_mbps(tx_bps), style="bold magenta"),
        Text(f"({format_speed_bytes(tx_bps)})", style="dim"),
        render_sparkline(state.tx_history, width=32, style="magenta"),
    )

    sess_rx = max(0, cur_counters.bytes_recv - state.start_rx_bytes) if cur_counters else 0
    sess_tx = max(0, cur_counters.bytes_sent - state.start_tx_bytes) if cur_counters else 0
    peaks = Text()
    peaks.append(f"Pico DL: {format_speed_mbps(state.peak_rx_bps).strip()}  │  ", style="green")
    peaks.append(f"Pico UL: {format_speed_mbps(state.peak_tx_bps).strip()}  │  ", style="magenta")
    peaks.append(f"Sessão: ▼ {format_bytes(sess_rx)}  ▲ {format_bytes(sess_tx)}", style="dim")

    speed_panel = Panel(
        Group(speed_tbl, Text(""), peaks),
        title="[bold cyan]Tráfego em Tempo Real[/]",
        box=box.ROUNDED,
        border_style="cyan",
    )

    # Painel de Latência & Link
    lat_tbl = Table.grid(expand=True, padding=(0, 1))
    lat_tbl.add_column(ratio=1)
    lat_tbl.add_column(ratio=1)

    p_col = Table.grid(padding=(0, 1))
    p_col.add_column(style="bold dim", no_wrap=True)
    p_col.add_column()
    last_ms = ping_snap["last_ms"]
    avg_ms = ping_snap["avg_ms"]
    jit = ping_snap["jitter_ms"]
    p_col.add_row(
        f"Ping ({ping_snap['host']}):",
        Text(
            f"{last_ms:.1f} ms" if last_ms is not None else "Sem resposta",
            style=ping_style(last_ms),
        ),
    )
    p_col.add_row(
        "Média / Jitter:",
        Text(
            f"{avg_ms:.1f} ms / {jit:.2f} ms" if avg_ms is not None and jit is not None else "-",
            style=ping_style(avg_ms),
        ),
    )
    p_col.add_row(
        "Perda de pacotes:",
        Text(
            f"{ping_snap['loss_pct']:.1f}%",
            style="green" if ping_snap["loss_pct"] == 0 else "bold red",
        ),
    )
    if ping_snap["gw_host"]:
        g_ms = ping_snap["last_gw_ms"]
        p_col.add_row(
            f"Roteador ({ping_snap['gw_host']}):",
            Text(f"{g_ms:.1f} ms" if g_ms is not None else "-", style=ping_style(g_ms)),
        )

    l_col = Table.grid(padding=(0, 1))
    l_col.add_column(style="bold dim", no_wrap=True)
    l_col.add_column()
    if wifi.get("ssid"):
        l_col.add_row("Wi-Fi SSID:", Text(wifi["ssid"], style="bold white"))
        l_col.add_row("Sinal / Freq:", Text(f"{wifi.get('signal', '?')} · {wifi.get('freq_mhz', '?')} MHz", style="cyan"))
        l_col.add_row("Link RX / TX:", Text(f"{wifi.get('rx_bitrate', '?')}", style="white"))
        l_col.add_row("Power Save:", Text(wifi.get("power_save", "?"), style="green" if wifi.get("power_save") == "off" else "yellow"))
    else:
        l_col.add_row("Interface:", Text(f"{state.iface} ({link_speed})", style="white"))
        l_col.add_row("Gateway:", Text(state.gateway or "-", style="dim"))
    if cur_counters:
        errs = cur_counters.errin + cur_counters.errout
        drops = cur_counters.dropin + cur_counters.dropout
        l_col.add_row(
            "Erros / Drops:",
            Text(f"{errs} erros · {drops} drops", style="green" if errs == 0 else "yellow"),
        )

    lat_tbl.add_row(p_col, l_col)
    lat_panel = Panel(
        lat_tbl,
        title="[bold yellow]Latência, Estabilidade & Interface[/]",
        box=box.ROUNDED,
        border_style="yellow",
    )

    elements: list[Any] = [header_panel, speed_panel, lat_panel]
    if state.last_speedtest is not None:
        elements.append(render_speedtest_panel(state.last_speedtest))

    if interactive:
        keys = Text()
        for idx, (k, desc) in enumerate(
            [("q", "Sair"), ("t", "Teste de Velocidade"), ("p", "Pausar"), ("z", "Zerar picos")]
        ):
            if idx > 0:
                keys.append("   ")
            keys.append(f"[{k}]", style="bold cyan")
            keys.append(f" {desc}", style="dim")
        elements.append(Align.center(keys))

    return Group(*elements)


def read_key_nonblocking(timeout: float) -> str | None:
    if not sys.stdin.isatty():
        time.sleep(timeout)
        return None
    ready, _, _ = select.select([sys.stdin], [], [], max(0.0, timeout))
    if ready:
        try:
            return sys.stdin.read(1)
        except OSError:
            return None
    return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="monitor-rede",
        description="Monitor de velocidade de internet e teste de conexão para Linux.",
    )
    parser.add_argument(
        "-i", "--interval", type=float, default=1.0, help="Intervalo de atualização em segundos (padrão: 1.0)."
    )
    parser.add_argument(
        "-d", "--iface", type=str, default=None, help="Interface de rede específica (ex: wlp3s0, enp2s0)."
    )
    parser.add_argument(
        "--ping-host", type=str, default=DEFAULT_PING_HOST, help="Host para medir latência (padrão: 1.1.1.1)."
    )
    parser.add_argument(
        "--speedtest", action="store_true", help="Executa um teste completo de velocidade (Download/Upload/Ping) e sai."
    )
    parser.add_argument(
        "--once", action="store_true", help="Exibe um único snapshot do tráfego e latência e sai."
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    console = Console()

    if args.speedtest:
        with console.status("[bold cyan]Testando sua internet (Ping, DNS, Download e Upload)...[/]"):
            st = run_speedtest(ping_host=args.ping_host)
        console.print(render_speedtest_panel(st))
        return 0

    iface, gw = pick_interface(args.iface)
    counters_map = psutil.net_io_counters(pernic=True)
    init_c = counters_map.get(iface)
    now = time.monotonic()

    state = NetState(
        iface=iface,
        gateway=gw,
        start_rx_bytes=init_c.bytes_recv if init_c else 0,
        start_tx_bytes=init_c.bytes_sent if init_c else 0,
        prev_rx_bytes=init_c.bytes_recv if init_c else 0,
        prev_tx_bytes=init_c.bytes_sent if init_c else 0,
        prev_time=now,
    )

    if args.once:
        time.sleep(0.5)
        cur_c = psutil.net_io_counters(pernic=True).get(iface)
        elapsed = max(0.05, time.monotonic() - state.prev_time)
        rx_bps = max(0.0, (cur_c.bytes_recv - state.prev_rx_bytes) / elapsed) if cur_c else 0.0
        tx_bps = max(0.0, (cur_c.bytes_sent - state.prev_tx_bytes) / elapsed) if cur_c else 0.0
        state.rx_history.append(rx_bps)
        state.tx_history.append(tx_bps)
        state.peak_rx_bps = rx_bps
        state.peak_tx_bps = tx_bps
        rtt = ping_once(args.ping_host, timeout_s=1.2)
        gw_rtt = ping_once(gw, timeout_s=1.0) if gw else None
        ping_snap = {
            "host": args.ping_host,
            "gw_host": gw,
            "last_ms": rtt,
            "avg_ms": rtt,
            "jitter_ms": 0.0 if rtt is not None else None,
            "loss_pct": 0.0 if rtt is not None else 100.0,
            "last_gw_ms": gw_rtt,
            "avg_gw_ms": gw_rtt,
        }
        console.print(
            render_live_dashboard(state, rx_bps, tx_bps, cur_c, ping_snap, args.interval, interactive=False)
        )
        return 0

    interval = max(0.2, args.interval)
    stop_requested = False

    def handle_sig(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    ping_tracker = PingTracker(host=args.ping_host, gw_host=gw)
    ping_tracker.start()

    stdin_is_tty = sys.stdin.isatty() and termios is not None and tty is not None
    old_term = None
    if stdin_is_tty:
        try:
            old_term = termios.tcgetattr(sys.stdin.fileno())
            tty.setcbreak(sys.stdin.fileno())
        except Exception:
            old_term = None

    def launch_bg_speedtest() -> None:
        if state.speedtest_running:
            return
        state.speedtest_running = True

        def worker() -> None:
            try:
                state.last_speedtest = run_speedtest(ping_host=args.ping_host)
            finally:
                state.speedtest_running = False

        threading.Thread(target=worker, daemon=True).start()

    try:
        rx_bps = 0.0
        tx_bps = 0.0
        cur_c = init_c

        with Live(
            render_live_dashboard(
                state, rx_bps, tx_bps, cur_c, ping_tracker.snapshot(), interval, interactive=stdin_is_tty
            ),
            console=console,
            screen=True,
            auto_refresh=False,
        ) as live:
            live.refresh()
            next_tick = time.monotonic() + interval

            while not stop_requested:
                wait_s = max(0.05, min(0.15, next_tick - time.monotonic()))
                key = read_key_nonblocking(wait_s)
                refresh = False

                if key is not None:
                    k = key.lower()
                    if k in ("q", "\x03"):
                        break
                    if k in ("p", " "):
                        state.paused = not state.paused
                        refresh = True
                    elif k == "t":
                        launch_bg_speedtest()
                        refresh = True
                    elif k == "z":
                        state.peak_rx_bps = 0.0
                        state.peak_tx_bps = 0.0
                        refresh = True

                t_now = time.monotonic()
                if not state.paused and t_now >= next_tick:
                    cur_c = psutil.net_io_counters(pernic=True).get(iface)
                    elapsed = max(0.05, t_now - state.prev_time)
                    if cur_c:
                        rx_bps = max(0.0, (cur_c.bytes_recv - state.prev_rx_bytes) / elapsed)
                        tx_bps = max(0.0, (cur_c.bytes_sent - state.prev_tx_bytes) / elapsed)
                        state.prev_rx_bytes = cur_c.bytes_recv
                        state.prev_tx_bytes = cur_c.bytes_sent
                    state.prev_time = t_now
                    state.rx_history.append(rx_bps)
                    state.tx_history.append(tx_bps)
                    state.peak_rx_bps = max(state.peak_rx_bps, rx_bps)
                    state.peak_tx_bps = max(state.peak_tx_bps, tx_bps)
                    next_tick = t_now + interval
                    refresh = True

                if refresh:
                    live.update(
                        render_live_dashboard(
                            state,
                            rx_bps,
                            tx_bps,
                            cur_c,
                            ping_tracker.snapshot(),
                            interval,
                            interactive=stdin_is_tty,
                        ),
                        refresh=True,
                    )
    finally:
        ping_tracker.stop()
        if old_term is not None and termios is not None:
            try:
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, old_term)
            except Exception:
                pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
