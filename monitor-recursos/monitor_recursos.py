#!/usr/bin/env python3
"""Monitor de recursos do sistema para Linux (CPU, RAM, Disco e GPUs)."""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import os
from pathlib import Path
import platform
import re
import select
import shutil
import signal
import subprocess
import sys
import time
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
    print(
        "Erro: biblioteca 'psutil' não encontrada. Instale com: pip install psutil",
        file=sys.stderr,
    )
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
    print(
        "Erro: biblioteca 'rich' não encontrada. Instale com: pip install rich",
        file=sys.stderr,
    )
    sys.exit(1)


SPARK_CHARS = "▁▂▃▄▅▆▇█"
PSEUDO_FS = {
    "autofs",
    "bpf",
    "cgroup",
    "cgroup2",
    "configfs",
    "debugfs",
    "devpts",
    "devtmpfs",
    "efivarfs",
    "fusectl",
    "hugetlbfs",
    "mqueue",
    "nsfs",
    "overlay",
    "proc",
    "pstore",
    "ramfs",
    "rpc_pipefs",
    "securityfs",
    "squashfs",
    "sysfs",
    "tmpfs",
    "tracefs",
}


def format_bytes(num_bytes: float) -> str:
    """Formata bytes em unidade legível (B, KiB, MiB, GiB, TiB)."""
    units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    value = float(max(0.0, num_bytes))
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} PiB"


def format_rate(bytes_per_sec: float) -> str:
    """Formata taxa de transferência em bytes/s."""
    return f"{format_bytes(bytes_per_sec)}/s"


def format_uptime(seconds: float) -> str:
    """Formata tempo ligado de forma compacta."""
    delta = timedelta(seconds=int(max(0, seconds)))
    days = delta.days
    hours, rem = divmod(delta.seconds, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    parts.append(f"{minutes:02d}m")
    if not days:
        parts.append(f"{secs:02d}s")
    return " ".join(parts)


def usage_color(percent: float) -> str:
    """Retorna cor semântica para uma porcentagem de uso."""
    if percent >= 85.0:
        return "bold red"
    if percent >= 65.0:
        return "yellow"
    if percent >= 40.0:
        return "cyan"
    return "green"


def temp_color(temp_c: float) -> str:
    """Retorna cor semântica para temperatura em °C."""
    if temp_c >= 85.0:
        return "bold red"
    if temp_c >= 70.0:
        return "yellow"
    return "green"


def render_bar(percent: float, width: int = 18, color: str | None = None) -> Text:
    """Desenha uma barra de progresso unicode colorida."""
    pct = max(0.0, min(100.0, percent))
    filled = int(round((pct / 100.0) * width))
    empty = max(0, width - filled)
    bar_style = color or usage_color(pct)
    text = Text()
    text.append("█" * filled, style=bar_style)
    text.append("░" * empty, style="bright_black")
    return text


def render_sparkline(values: deque[float], width: int = 24, max_val: float = 100.0) -> Text:
    """Desenha um gráfico sparkline a partir do histórico recente."""
    text = Text()
    data = list(values)[-width:]
    if len(data) < width:
        text.append("·" * (width - len(data)), style="bright_black")
    for val in data:
        ratio = max(0.0, min(1.0, val / max_val if max_val > 0 else 0.0))
        idx = min(len(SPARK_CHARS) - 1, int(ratio * (len(SPARK_CHARS) - 1)))
        text.append(SPARK_CHARS[idx], style=usage_color(ratio * 100.0))
    return text


def read_text_file(path: Path) -> str | None:
    """Lê arquivo de texto sysfs de forma segura."""
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None


def read_int_file(path: Path) -> int | None:
    """Lê inteiro de um arquivo sysfs de forma segura."""
    raw = read_text_file(path)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


@dataclass
class GpuInfo:
    name: str
    vendor: str
    driver: str
    pci_slot: str = ""
    power_state: str = ""
    utilization_pct: float | None = None
    vram_used_mb: float | None = None
    vram_total_mb: float | None = None
    temp_c: float | None = None
    power_w: float | None = None
    power_limit_w: float | None = None
    clock_mhz: int | None = None
    clock_max_mhz: int | None = None
    fan_pct: float | None = None
    source: str = ""


@dataclass
class MonitorState:
    cpu_history: deque[float] = field(default_factory=lambda: deque(maxlen=40))
    ram_history: deque[float] = field(default_factory=lambda: deque(maxlen=40))
    prev_disk_io: dict[str, Any] = field(default_factory=dict)
    prev_disk_time: float = 0.0
    pci_names_cache: dict[str, str] = field(default_factory=dict)
    pci_cache_loaded: bool = False
    sort_by: str = "cpu"
    paused: bool = False


class SystemCollector:
    """Coleta métricas de CPU, RAM, Disco, GPUs e processos no Linux."""

    def __init__(self, state: MonitorState) -> None:
        self.state = state
        # Inicializa contadores diferenciais
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)
        self._init_disk_io()
        self._prime_processes()

    def _init_disk_io(self) -> None:
        try:
            self.state.prev_disk_io = psutil.disk_io_counters(perdisk=True) or {}
        except Exception:
            self.state.prev_disk_io = {}
        self.state.prev_disk_time = time.monotonic()

    def _prime_processes(self) -> None:
        for proc in psutil.process_iter(attrs=["pid"]):
            try:
                proc.cpu_percent(interval=None)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass

    def _load_pci_names(self) -> dict[str, str]:
        if self.state.pci_cache_loaded:
            return self.state.pci_names_cache
        self.state.pci_cache_loaded = True
        if not shutil.which("lspci"):
            return self.state.pci_names_cache
        try:
            out = subprocess.check_output(
                ["lspci", "-D", "-mm"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.5,
            )
            # Exemplo: 0000:01:00.0 "VGA compatible controller" "NVIDIA Corporation" "GF108M [GeForce GT 635M]" ...
            for line in out.splitlines():
                parts = re.findall(r'"([^"]*)"|(\S+)', line)
                tokens = [a or b for a, b in parts]
                if len(tokens) >= 4:
                    slot = tokens[0].lower()
                    vendor = tokens[2]
                    device = tokens[3]
                    # Limpa nomes verbosos
                    vendor_short = (
                        vendor.replace("Corporation", "")
                        .replace("Advanced Micro Devices, Inc. [AMD/ATI]", "AMD")
                        .strip()
                    )
                    self.state.pci_names_cache[slot] = f"{vendor_short} {device}".strip()
        except Exception:
            pass
        return self.state.pci_names_cache

    def collect_header(self) -> dict[str, Any]:
        boot_time = psutil.boot_time()
        uptime_s = max(0.0, time.time() - boot_time)
        try:
            load1, load5, load15 = os.getloadavg()
        except OSError:
            load1 = load5 = load15 = 0.0
        return {
            "hostname": platform.node(),
            "kernel": platform.release(),
            "uptime": format_uptime(uptime_s),
            "load": (load1, load5, load15),
            "now": datetime.now().strftime("%H:%M:%S"),
        }

    def collect_cpu(self) -> dict[str, Any]:
        total = psutil.cpu_percent(interval=None)
        per_core = psutil.cpu_percent(interval=None, percpu=True)
        self.state.cpu_history.append(total)

        freq = psutil.cpu_freq()
        phys_cores = psutil.cpu_count(logical=False) or 0
        logical_cores = psutil.cpu_count(logical=True) or len(per_core)

        cpu_temp = None
        core_temps: list[tuple[str, float]] = []
        try:
            temps = psutil.sensors_temperatures() or {}
            preferred_keys = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")
            for key in preferred_keys:
                entries = temps.get(key)
                if not entries:
                    continue
                for entry in entries:
                    if entry.current is None:
                        continue
                    label = entry.label or key
                    if cpu_temp is None and (
                        "package" in label.lower()
                        or "tctl" in label.lower()
                        or "tdie" in label.lower()
                        or key in ("cpu_thermal", "acpitz")
                    ):
                        cpu_temp = entry.current
                    if "core" in label.lower():
                        core_temps.append((label, entry.current))
                if cpu_temp is not None or core_temps:
                    if cpu_temp is None and core_temps:
                        cpu_temp = max(t for _, t in core_temps)
                    break
        except Exception:
            pass

        return {
            "total": total,
            "per_core": per_core,
            "freq_cur": freq.current if freq else None,
            "freq_max": freq.max if freq and freq.max > 0 else None,
            "phys_cores": phys_cores,
            "logical_cores": logical_cores,
            "temp_c": cpu_temp,
            "core_temps": core_temps,
        }

    def collect_memory(self) -> dict[str, Any]:
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        self.state.ram_history.append(vm.percent)
        return {
            "ram_total": vm.total,
            "ram_used": vm.used,
            "ram_available": vm.available,
            "ram_percent": vm.percent,
            "ram_buffers": getattr(vm, "buffers", 0),
            "ram_cached": getattr(vm, "cached", 0),
            "swap_total": sw.total,
            "swap_used": sw.used,
            "swap_percent": sw.percent,
        }

    @staticmethod
    def _is_physical_disk(name: str, all_names: set[str]) -> bool:
        if re.match(r"^(loop|ram|zram|dm-|sr|fd)", name):
            return False
        # Exclui partições quando o disco pai existe (ex: sda1 se sda existe, nvme0n1p1 se nvme0n1 existe)
        m_nvme = re.match(r"^(nvme\d+n\d+)p\d+$", name)
        if m_nvme and m_nvme.group(1) in all_names:
            return False
        m_mmc = re.match(r"^(mmcblk\d+)p\d+$", name)
        if m_mmc and m_mmc.group(1) in all_names:
            return False
        m_sd = re.match(r"^([svhx]d[a-z]+)\d+$", name)
        if m_sd and m_sd.group(1) in all_names:
            return False
        return True

    def collect_disks(self) -> dict[str, Any]:
        partitions_by_dev: dict[str, tuple[str, str]] = {}
        try:
            for part in psutil.disk_partitions(all=False):
                if part.fstype in PSEUDO_FS or not part.device.startswith("/dev/"):
                    continue
                if "/snap/" in part.mountpoint or part.mountpoint.startswith("/snap"):
                    continue
                dev = part.device
                mp = part.mountpoint
                # Mantém o mountpoint mais representativo por dispositivo (prefere '/' ou o menor caminho)
                if dev not in partitions_by_dev:
                    partitions_by_dev[dev] = (mp, part.fstype)
                else:
                    existing_mp, _ = partitions_by_dev[dev]
                    if mp == "/" or (existing_mp != "/" and len(mp) < len(existing_mp)):
                        partitions_by_dev[dev] = (mp, part.fstype)
        except Exception:
            pass

        partitions: list[dict[str, Any]] = []
        for dev, (mp, fstype) in sorted(
            partitions_by_dev.items(), key=lambda item: (item[1][0] != "/", item[1][0])
        ):
            try:
                usage = psutil.disk_usage(mp)
                partitions.append(
                    {
                        "device": dev.replace("/dev/", ""),
                        "mountpoint": mp,
                        "fstype": fstype,
                        "total": usage.total,
                        "used": usage.used,
                        "free": usage.free,
                        "percent": usage.percent,
                    }
                )
            except OSError:
                continue

        # Fallback: garante ao menos o uso do filesystem atual se nenhum device físico apareceu
        if not partitions:
            try:
                usage = psutil.disk_usage("/")
                partitions.append(
                    {
                        "device": "root",
                        "mountpoint": "/",
                        "fstype": "-",
                        "total": usage.total,
                        "used": usage.used,
                        "free": usage.free,
                        "percent": usage.percent,
                    }
                )
            except OSError:
                pass

        now = time.monotonic()
        elapsed = max(0.05, now - self.state.prev_disk_time)
        try:
            cur_io = psutil.disk_io_counters(perdisk=True) or {}
        except Exception:
            cur_io = {}

        all_names = set(cur_io.keys())
        per_disk_io: list[dict[str, Any]] = []
        total_read_bps = 0.0
        total_write_bps = 0.0

        for name in sorted(all_names):
            if not self._is_physical_disk(name, all_names):
                continue
            cur = cur_io[name]
            prev = self.state.prev_disk_io.get(name)
            if prev is not None:
                read_bps = max(0.0, (cur.read_bytes - prev.read_bytes) / elapsed)
                write_bps = max(0.0, (cur.write_bytes - prev.write_bytes) / elapsed)
            else:
                read_bps = 0.0
                write_bps = 0.0
            total_read_bps += read_bps
            total_write_bps += write_bps
            per_disk_io.append(
                {
                    "name": name,
                    "read_bps": read_bps,
                    "write_bps": write_bps,
                }
            )

        self.state.prev_disk_io = cur_io
        self.state.prev_disk_time = now

        return {
            "partitions": partitions,
            "total_read_bps": total_read_bps,
            "total_write_bps": total_write_bps,
            "per_disk_io": per_disk_io,
        }

    def _collect_nvidia_smi(self) -> list[GpuInfo]:
        if not shutil.which("nvidia-smi"):
            return []
        query = (
            "pci.bus_id,name,utilization.gpu,memory.used,memory.total,"
            "temperature.gpu,power.draw,power.limit,clocks.gr,clocks.max.gr,fan.speed"
        )
        try:
            out = subprocess.check_output(
                ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.5,
            )
        except Exception:
            return []

        gpus: list[GpuInfo] = []
        for line in out.splitlines():
            cols = [c.strip() for c in line.split(",")]
            if len(cols) < 11:
                continue

            def parse_float(val: str) -> float | None:
                try:
                    return float(val)
                except ValueError:
                    return None

            def parse_int(val: str) -> int | None:
                f = parse_float(val)
                return int(round(f)) if f is not None else None

            # Normaliza PCI bus_id: 00000000:01:00.0 -> 0000:01:00.0
            bus_id = cols[0].lower()
            if bus_id.startswith("00000000:"):
                bus_id = bus_id[4:]

            gpus.append(
                GpuInfo(
                    name=cols[1],
                    vendor="NVIDIA",
                    driver="nvidia",
                    pci_slot=bus_id,
                    power_state="D0",
                    utilization_pct=parse_float(cols[2]),
                    vram_used_mb=parse_float(cols[3]),
                    vram_total_mb=parse_float(cols[4]),
                    temp_c=parse_float(cols[5]),
                    power_w=parse_float(cols[6]),
                    power_limit_w=parse_float(cols[7]),
                    clock_mhz=parse_int(cols[8]),
                    clock_max_mhz=parse_int(cols[9]),
                    fan_pct=parse_float(cols[10]),
                    source="nvidia-smi",
                )
            )
        return gpus

    def _collect_drm_gpus(self, skip_slots: set[str]) -> list[GpuInfo]:
        drm_dir = Path("/sys/class/drm")
        if not drm_dir.is_dir():
            return []

        pci_names = self._load_pci_names()
        vendor_map = {
            "0x8086": "Intel",
            "0x10de": "NVIDIA",
            "0x1002": "AMD",
            "0x1022": "AMD",
        }

        gpus: list[GpuInfo] = []
        card_dirs = sorted(
            p for p in drm_dir.iterdir() if re.fullmatch(r"card\d+", p.name)
        )

        for card in card_dirs:
            dev_dir = card / "device"
            if not dev_dir.is_dir():
                continue

            uevent_raw = read_text_file(dev_dir / "uevent") or ""
            uevent: dict[str, str] = {}
            for line in uevent_raw.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    uevent[k.strip()] = v.strip()

            pci_slot = uevent.get("PCI_SLOT_NAME", "").lower()
            if pci_slot and pci_slot in skip_slots:
                continue

            driver = uevent.get("DRIVER", "")
            if not driver and (dev_dir / "driver").is_symlink():
                driver = (dev_dir / "driver").resolve().name

            vendor_hex = (read_text_file(dev_dir / "vendor") or "").lower()
            vendor = vendor_map.get(vendor_hex, vendor_hex or "GPU")
            name = pci_names.get(pci_slot) or f"{vendor} GPU ({card.name})"
            power_state = read_text_file(dev_dir / "power_state") or ""

            is_suspended = power_state.upper().startswith("D3")

            utilization_pct: float | None = None
            vram_used_mb: float | None = None
            vram_total_mb: float | None = None
            temp_c: float | None = None
            power_w: float | None = None
            power_limit_w: float | None = None
            clock_mhz: int | None = None
            clock_max_mhz: int | None = None
            fan_pct: float | None = None

            if not is_suspended:
                # Utilização (amdgpu e outros drivers DRM que expõem gpu_busy_percent)
                busy = read_int_file(dev_dir / "gpu_busy_percent")
                if busy is not None:
                    utilization_pct = float(busy)

                # VRAM (amdgpu)
                vram_used = read_int_file(dev_dir / "mem_info_vram_used")
                vram_total = read_int_file(dev_dir / "mem_info_vram_total")
                if vram_used is not None and vram_total is not None and vram_total > 0:
                    vram_used_mb = vram_used / (1024 * 1024)
                    vram_total_mb = vram_total / (1024 * 1024)

                # Clock Intel (i915 / xe)
                cur_freq = (
                    read_int_file(card / "gt_cur_freq_mhz")
                    or read_int_file(card / "gt/gt0/rps_cur_freq_mhz")
                    or read_int_file(dev_dir / "tile0/gt0/freq0/cur_freq")
                )
                max_freq = (
                    read_int_file(card / "gt_max_freq_mhz")
                    or read_int_file(card / "gt/gt0/rps_max_freq_mhz")
                    or read_int_file(dev_dir / "tile0/gt0/freq0/max_freq")
                )
                if cur_freq is not None:
                    clock_mhz = cur_freq
                if max_freq is not None:
                    clock_max_mhz = max_freq

                # Métricas hwmon (temperatura, energia, ventoinha)
                hwmon_root = dev_dir / "hwmon"
                if hwmon_root.is_dir():
                    for hw in sorted(hwmon_root.glob("hwmon*")):
                        if temp_c is None:
                            t_raw = read_int_file(hw / "temp1_input")
                            if t_raw is not None:
                                temp_c = t_raw / 1000.0
                        if power_w is None:
                            p_raw = read_int_file(hw / "power1_average") or read_int_file(
                                hw / "power1_input"
                            )
                            if p_raw is not None:
                                power_w = p_raw / 1_000_000.0
                        if power_limit_w is None:
                            pl_raw = read_int_file(hw / "power1_cap")
                            if pl_raw is not None:
                                power_limit_w = pl_raw / 1_000_000.0
                        if fan_pct is None:
                            pwm = read_int_file(hw / "pwm1")
                            pwm_max = read_int_file(hw / "pwm1_max") or 255
                            if pwm is not None and pwm_max > 0:
                                fan_pct = (pwm / pwm_max) * 100.0

            gpus.append(
                GpuInfo(
                    name=name,
                    vendor=vendor,
                    driver=driver or "drm",
                    pci_slot=pci_slot,
                    power_state=power_state,
                    utilization_pct=utilization_pct,
                    vram_used_mb=vram_used_mb,
                    vram_total_mb=vram_total_mb,
                    temp_c=temp_c,
                    power_w=power_w,
                    power_limit_w=power_limit_w,
                    clock_mhz=clock_mhz,
                    clock_max_mhz=clock_max_mhz,
                    fan_pct=fan_pct,
                    source=f"sysfs:{card.name}",
                )
            )
        return gpus

    def collect_gpus(self) -> list[GpuInfo]:
        nvidia_gpus = self._collect_nvidia_smi()
        seen_slots = {g.pci_slot for g in nvidia_gpus if g.pci_slot}
        drm_gpus = self._collect_drm_gpus(seen_slots)
        return nvidia_gpus + drm_gpus

    def collect_top_processes(self, limit: int = 6) -> list[dict[str, Any]]:
        procs: list[dict[str, Any]] = []
        for proc in psutil.process_iter(
            attrs=["pid", "name", "cpu_percent", "memory_percent", "memory_info"]
        ):
            try:
                info = proc.info
                mem_info = info.get("memory_info")
                rss = mem_info.rss if mem_info else 0
                procs.append(
                    {
                        "pid": info["pid"],
                        "name": info.get("name") or "?",
                        "cpu": float(info.get("cpu_percent") or 0.0),
                        "ram_pct": float(info.get("memory_percent") or 0.0),
                        "ram_bytes": rss,
                    }
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        if self.state.sort_by == "ram":
            procs.sort(key=lambda p: (p["ram_bytes"], p["cpu"]), reverse=True)
        else:
            procs.sort(key=lambda p: (p["cpu"], p["ram_bytes"]), reverse=True)
        return procs[:limit]

    def collect_all(self, include_procs: bool = True, proc_limit: int = 6) -> dict[str, Any]:
        return {
            "header": self.collect_header(),
            "cpu": self.collect_cpu(),
            "memory": self.collect_memory(),
            "disks": self.collect_disks(),
            "gpus": self.collect_gpus(),
            "processes": self.collect_top_processes(proc_limit) if include_procs else [],
        }


def build_header_panel(header: dict[str, Any], interval: float, paused: bool) -> Panel:
    status_text = (
        Text(" PAUSADO ", style="bold black on yellow")
        if paused
        else Text(" AO VIVO ", style="bold black on green")
    )
    load1, load5, load15 = header["load"]
    left = Text()
    left.append(" Monitor de Recursos Linux ", style="bold cyan")
    left.append("│ ", style="bright_black")
    left.append(f"{header['hostname']}", style="bold white")
    left.append(f" (Kernel {header['kernel']})", style="dim")

    right = Text()
    right.append(f"Uptime: {header['uptime']}  ", style="white")
    right.append(f"Load: {load1:.2f} {load5:.2f} {load15:.2f}  ", style="cyan")
    right.append(f"{header['now']} ", style="dim")
    right.append(f"({interval:.1f}s) ", style="dim")
    right.append_text(status_text)

    grid = Table.grid(expand=True)
    grid.add_column(ratio=1, justify="left")
    grid.add_column(ratio=1, justify="right")
    grid.add_row(left, right)
    return Panel(grid, box=box.ROUNDED, style="cyan", padding=(0, 1))


def build_cpu_panel(cpu: dict[str, Any], history: deque[float]) -> Panel:
    total = cpu["total"]
    content = Table.grid(expand=True, padding=(0, 1))
    content.add_column(ratio=1)

    # Linha principal: uso total + barra + histórico
    top = Table.grid(expand=True)
    top.add_column(justify="left", no_wrap=True)
    top.add_column(justify="left", ratio=1)
    top.add_column(justify="right", no_wrap=True)

    pct_txt = Text(f"Total: {total:5.1f}% ", style=usage_color(total))
    top.add_row(pct_txt, render_bar(total, width=22), render_sparkline(history, width=18))
    content.add_row(top)

    # Metadados: núcleos, frequência, temperatura
    meta = Text()
    meta.append(
        f"Núcleos: {cpu['phys_cores']} físicos / {cpu['logical_cores']} lógicos",
        style="dim",
    )
    if cpu["freq_cur"] is not None:
        freq_str = f"  │  Clock: {cpu['freq_cur']:.0f}"
        if cpu["freq_max"]:
            freq_str += f"/{cpu['freq_max']:.0f}"
        freq_str += " MHz"
        meta.append(freq_str, style="cyan")
    if cpu["temp_c"] is not None:
        meta.append("  │  Temp: ", style="dim")
        meta.append(f"{cpu['temp_c']:.1f}°C", style=temp_color(cpu["temp_c"]))
    content.add_row(meta)
    content.add_row(Text(""))

    # Uso por núcleo (em 2 colunas para ocupar pouco espaço vertical)
    cores: list[float] = cpu["per_core"]
    cols = 2 if len(cores) > 2 else 1
    core_table = Table.grid(expand=True, padding=(0, 1))
    for _ in range(cols):
        core_table.add_column(no_wrap=True)
        core_table.add_column(ratio=1)
        core_table.add_column(justify="right", no_wrap=True)

    rows = (len(cores) + cols - 1) // cols
    for r in range(rows):
        row_cells: list[Any] = []
        for c in range(cols):
            idx = r + c * rows
            if idx < len(cores):
                val = cores[idx]
                row_cells.extend(
                    [
                        Text(f"CPU{idx:<2}", style="bold white"),
                        render_bar(val, width=14),
                        Text(f"{val:5.1f}%", style=usage_color(val)),
                    ]
                )
            else:
                row_cells.extend(["", "", ""])
        core_table.add_row(*row_cells)

    content.add_row(core_table)
    return Panel(content, title="[bold cyan]CPU[/]", box=box.ROUNDED, border_style="cyan")


def build_memory_panel(mem: dict[str, Any], history: deque[float]) -> Panel:
    content = Table.grid(expand=True, padding=(0, 1))
    content.add_column(ratio=1)

    ram_pct = mem["ram_percent"]
    ram_top = Table.grid(expand=True)
    ram_top.add_column(no_wrap=True)
    ram_top.add_column(ratio=1)
    ram_top.add_column(justify="right", no_wrap=True)
    ram_top.add_row(
        Text(f"RAM:  {ram_pct:5.1f}% ", style=usage_color(ram_pct)),
        render_bar(ram_pct, width=22),
        render_sparkline(history, width=18),
    )
    content.add_row(ram_top)

    ram_detail = Text()
    ram_detail.append(
        f"Usada: {format_bytes(mem['ram_used'])} / {format_bytes(mem['ram_total'])}",
        style="white",
    )
    ram_detail.append(f"  │  Disponível: {format_bytes(mem['ram_available'])}", style="green")
    content.add_row(ram_detail)

    cache_detail = Text(
        f"Cache: {format_bytes(mem['ram_cached'])}  │  Buffers: {format_bytes(mem['ram_buffers'])}",
        style="dim",
    )
    content.add_row(cache_detail)
    content.add_row(Text(""))

    # Swap
    if mem["swap_total"] > 0:
        sw_pct = mem["swap_percent"]
        sw_row = Table.grid(expand=True)
        sw_row.add_column(no_wrap=True)
        sw_row.add_column(ratio=1)
        sw_row.add_column(justify="right", no_wrap=True)
        sw_row.add_row(
            Text(f"Swap: {sw_pct:5.1f}% ", style=usage_color(sw_pct)),
            render_bar(sw_pct, width=22),
            Text(
                f"{format_bytes(mem['swap_used'])} / {format_bytes(mem['swap_total'])}",
                style="dim",
            ),
        )
        content.add_row(sw_row)
    else:
        content.add_row(Text("Swap: Desativado", style="dim"))

    return Panel(
        content, title="[bold magenta]Memória RAM & Swap[/]", box=box.ROUNDED, border_style="magenta"
    )


def build_disk_panel(disks: dict[str, Any]) -> Panel:
    content = Table.grid(expand=True, padding=(0, 0))
    content.add_column(ratio=1)

    # Tabela de partições
    part_table = Table(
        box=None,
        expand=True,
        show_header=True,
        header_style="bold dim",
        padding=(0, 1),
    )
    part_table.add_column("Disco", style="bold white", no_wrap=True)
    part_table.add_column("Ponto", style="cyan", overflow="ellipsis", max_width=18)
    part_table.add_column("Uso", no_wrap=True)
    part_table.add_column("Espaço", justify="right", no_wrap=True)

    for p in disks["partitions"][:6]:
        bar = render_bar(p["percent"], width=12)
        bar.append(f" {p['percent']:4.1f}%", style=usage_color(p["percent"]))
        part_table.add_row(
            f"{p['device']} ({p['fstype']})",
            p["mountpoint"],
            bar,
            f"{format_bytes(p['used'])} / {format_bytes(p['total'])}",
        )
    content.add_row(part_table)
    content.add_row(Text(""))

    # Taxa de leitura/escrita em tempo real
    io_summary = Text()
    io_summary.append("I/O Total: ", style="bold white")
    io_summary.append("▼ Leitura ", style="green")
    io_summary.append(format_rate(disks["total_read_bps"]), style="bold green")
    io_summary.append("  │  ", style="bright_black")
    io_summary.append("▲ Escrita ", style="yellow")
    io_summary.append(format_rate(disks["total_write_bps"]), style="bold yellow")
    content.add_row(io_summary)

    active_disks = [
        d for d in disks["per_disk_io"] if d["read_bps"] >= 1024 or d["write_bps"] >= 1024
    ]
    if active_disks:
        detail = Text("Ativos: ", style="dim")
        parts = [
            f"{d['name']} (R:{format_rate(d['read_bps'])} W:{format_rate(d['write_bps'])})"
            for d in active_disks[:3]
        ]
        detail.append(" │ ".join(parts), style="dim")
        content.add_row(detail)

    return Panel(content, title="[bold yellow]Discos & I/O[/]", box=box.ROUNDED, border_style="yellow")


def build_gpu_panel(gpus: list[GpuInfo]) -> Panel:
    if not gpus:
        return Panel(
            Text("Nenhuma GPU detectada em /sys/class/drm ou nvidia-smi.", style="dim"),
            title="[bold green]GPUs[/]",
            box=box.ROUNDED,
            border_style="green",
        )

    blocks: list[Any] = []
    for idx, gpu in enumerate(gpus):
        if idx > 0:
            blocks.append(Text("─" * 44, style="bright_black"))

        title_line = Text()
        title_line.append(f"GPU {idx}: ", style="bold green")
        title_line.append(gpu.name, style="bold white")
        meta_tags = [gpu.driver]
        if gpu.pci_slot:
            meta_tags.append(gpu.pci_slot.removeprefix("0000:"))
        title_line.append(f"  [{' · '.join(meta_tags)}]", style="dim")
        blocks.append(title_line)

        is_suspended = gpu.power_state.upper().startswith("D3")
        if is_suspended:
            status = Text()
            status.append("  Estado: ", style="dim")
            status.append(f"Suspensa ({gpu.power_state}) — economia de energia", style="yellow")
            blocks.append(status)
            continue

        # Utilização da GPU (quando suportado pelo driver)
        if gpu.utilization_pct is not None:
            row = Table.grid(expand=True)
            row.add_column(no_wrap=True)
            row.add_column(ratio=1)
            row.add_row(
                Text(f"  Uso GPU: {gpu.utilization_pct:5.1f}% ", style=usage_color(gpu.utilization_pct)),
                render_bar(gpu.utilization_pct, width=20),
            )
            blocks.append(row)
        elif gpu.clock_mhz is not None and gpu.clock_max_mhz:
            # Ex.: Intel i915 expõe frequência atual/máxima mesmo sem root
            freq_pct = (gpu.clock_mhz / gpu.clock_max_mhz) * 100.0
            row = Table.grid(expand=True)
            row.add_column(no_wrap=True)
            row.add_column(ratio=1)
            row.add_row(
                Text(f"  Clock:   {gpu.clock_mhz:4d}/{gpu.clock_max_mhz} MHz ", style="cyan"),
                render_bar(freq_pct, width=18, color="cyan"),
            )
            blocks.append(row)
        else:
            blocks.append(
                Text(f"  Uso GPU: N/D (não exposto pelo driver {gpu.driver})", style="dim")
            )

        # VRAM (quando disponível)
        if gpu.vram_used_mb is not None and gpu.vram_total_mb:
            vram_pct = (gpu.vram_used_mb / gpu.vram_total_mb) * 100.0
            vrow = Table.grid(expand=True)
            vrow.add_column(no_wrap=True)
            vrow.add_column(ratio=1)
            vrow.add_column(justify="right", no_wrap=True)
            vrow.add_row(
                Text(f"  VRAM:    {vram_pct:5.1f}% ", style=usage_color(vram_pct)),
                render_bar(vram_pct, width=16),
                Text(f" {gpu.vram_used_mb:.0f}/{gpu.vram_total_mb:.0f} MiB", style="dim"),
            )
            blocks.append(vrow)

        # Linha extra: temperatura, energia, clock, ventoinha, estado
        extras: list[Text] = []
        if gpu.temp_c is not None:
            t = Text("Temp: ", style="dim")
            t.append(f"{gpu.temp_c:.1f}°C", style=temp_color(gpu.temp_c))
            extras.append(t)
        if gpu.power_w is not None:
            p_str = f"{gpu.power_w:.1f}W"
            if gpu.power_limit_w:
                p_str += f"/{gpu.power_limit_w:.0f}W"
            t = Text("Energia: ", style="dim")
            t.append(p_str, style="yellow")
            extras.append(t)
        if gpu.utilization_pct is not None and gpu.clock_mhz is not None:
            c_str = f"{gpu.clock_mhz} MHz"
            if gpu.clock_max_mhz:
                c_str += f"/{gpu.clock_max_mhz} MHz"
            t = Text("Clock: ", style="dim")
            t.append(c_str, style="cyan")
            extras.append(t)
        if gpu.fan_pct is not None:
            t = Text("Fan: ", style="dim")
            t.append(f"{gpu.fan_pct:.0f}%", style="white")
            extras.append(t)
        if gpu.power_state and not is_suspended:
            t = Text("Estado: ", style="dim")
            t.append(f"Ativa ({gpu.power_state})", style="green")
            extras.append(t)

        if extras:
            extra_line = Text("  ")
            for i, item in enumerate(extras):
                if i > 0:
                    extra_line.append("  │  ", style="bright_black")
                extra_line.append_text(item)
            blocks.append(extra_line)

    return Panel(Group(*blocks), title="[bold green]GPUs[/]", box=box.ROUNDED, border_style="green")


def build_processes_panel(processes: list[dict[str, Any]], sort_by: str) -> Panel:
    table = Table(
        box=None,
        expand=True,
        show_header=True,
        header_style="bold dim",
        padding=(0, 1),
    )
    table.add_column("PID", justify="right", style="dim", no_wrap=True, width=8)
    table.add_column("Processo", style="bold white", ratio=2, overflow="ellipsis")
    cpu_hdr = "CPU % ▼" if sort_by == "cpu" else "CPU %"
    ram_hdr = "RAM % ▼" if sort_by == "ram" else "RAM %"
    table.add_column(cpu_hdr, justify="right", no_wrap=True, width=10)
    table.add_column(ram_hdr, justify="right", no_wrap=True, width=10)
    table.add_column("RAM (RSS)", justify="right", style="magenta", no_wrap=True, width=12)

    for proc in processes:
        table.add_row(
            str(proc["pid"]),
            proc["name"],
            Text(f"{proc['cpu']:5.1f}%", style=usage_color(min(100.0, proc["cpu"]))),
            Text(f"{proc['ram_pct']:5.1f}%", style=usage_color(proc["ram_pct"])),
            format_bytes(proc["ram_bytes"]),
        )

    sort_label = "CPU" if sort_by == "cpu" else "RAM"
    return Panel(
        table,
        title=f"[bold blue]Top Processos[/] [dim](ordenado por {sort_label})[/]",
        box=box.ROUNDED,
        border_style="blue",
    )


def build_footer(interactive: bool) -> Align:
    if not interactive:
        return Align.center(Text("Snapshot único gerado com --once", style="dim"))
    keys = Text()
    shortcuts = [
        ("q", "Sair"),
        ("p/Espaço", "Pausar"),
        ("s", "Ordenar CPU/RAM"),
        ("+/-", "Intervalo"),
        ("r", "Atualizar"),
    ]
    for idx, (k, desc) in enumerate(shortcuts):
        if idx > 0:
            keys.append("   ")
        keys.append(f"[{k}]", style="bold cyan")
        keys.append(f" {desc}", style="dim")
    return Align.center(keys)


def render_dashboard(
    data: dict[str, Any],
    state: MonitorState,
    interval: float,
    console_width: int,
    show_procs: bool,
    interactive: bool,
) -> Group:
    header = build_header_panel(data["header"], interval, state.paused)
    cpu_panel = build_cpu_panel(data["cpu"], state.cpu_history)
    mem_panel = build_memory_panel(data["memory"], state.ram_history)
    disk_panel = build_disk_panel(data["disks"])
    gpu_panel = build_gpu_panel(data["gpus"])

    elements: list[Any] = [header]

    if console_width >= 100:
        row1 = Table.grid(expand=True, padding=(0, 1))
        row1.add_column(ratio=1)
        row1.add_column(ratio=1)
        row1.add_row(cpu_panel, mem_panel)

        row2 = Table.grid(expand=True, padding=(0, 1))
        row2.add_column(ratio=1)
        row2.add_column(ratio=1)
        row2.add_row(disk_panel, gpu_panel)

        elements.extend([row1, row2])
    else:
        elements.extend([cpu_panel, mem_panel, disk_panel, gpu_panel])

    if show_procs:
        elements.append(build_processes_panel(data["processes"], state.sort_by))

    elements.append(build_footer(interactive))
    return Group(*elements)


def read_key_nonblocking(timeout: float) -> str | None:
    """Aguarda por até `timeout` segundos por uma tecla no stdin (modo cbreak)."""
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
        prog="monitor-recursos",
        description="Monitor de recursos em tempo real para Linux (CPU, RAM, Disco e GPUs).",
    )
    parser.add_argument(
        "-i",
        "--interval",
        type=float,
        default=1.0,
        help="Intervalo de atualização em segundos (padrão: 1.0, mínimo: 0.2).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Exibe um único snapshot dos recursos e encerra.",
    )
    parser.add_argument(
        "--sort",
        choices=("cpu", "ram"),
        default="cpu",
        help="Ordenação inicial da tabela de processos (padrão: cpu).",
    )
    parser.add_argument(
        "--procs",
        type=int,
        default=6,
        help="Quantidade de processos exibidos (padrão: 6).",
    )
    parser.add_argument(
        "--no-procs",
        action="store_true",
        help="Oculta o painel de Top Processos.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    interval = max(0.2, args.interval)
    show_procs = not args.no_procs and args.procs > 0
    console = Console()
    state = MonitorState(sort_by=args.sort)
    collector = SystemCollector(state)

    if args.once:
        # Breve janela para medir delta de CPU e Disk I/O com precisão
        time.sleep(0.35)
        data = collector.collect_all(include_procs=show_procs, proc_limit=args.procs)
        console.print(
            render_dashboard(
                data,
                state,
                interval=interval,
                console_width=console.size.width,
                show_procs=show_procs,
                interactive=False,
            )
        )
        return 0

    stop_requested = False

    def handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    stdin_is_tty = sys.stdin.isatty() and termios is not None and tty is not None
    old_term_settings = None
    if stdin_is_tty:
        try:
            old_term_settings = termios.tcgetattr(sys.stdin.fileno())
            tty.setcbreak(sys.stdin.fileno())
        except Exception:
            old_term_settings = None

    try:
        # Breve aquecimento para a primeira leitura de CPU não vir zerada
        time.sleep(0.25)
        data = collector.collect_all(include_procs=show_procs, proc_limit=args.procs)

        with Live(
            render_dashboard(
                data,
                state,
                interval=interval,
                console_width=console.size.width,
                show_procs=show_procs,
                interactive=stdin_is_tty,
            ),
            console=console,
            screen=True,
            auto_refresh=False,
        ) as live:
            live.refresh()
            next_refresh = time.monotonic() + interval

            while not stop_requested:
                wait_time = max(0.05, min(0.15, next_refresh - time.monotonic()))
                key = read_key_nonblocking(wait_time)

                force_refresh = False
                if key is not None:
                    k = key.lower()
                    if k in ("q", "\x03"):
                        break
                    if k in ("p", " "):
                        state.paused = not state.paused
                        force_refresh = True
                    elif k == "s":
                        state.sort_by = "ram" if state.sort_by == "cpu" else "cpu"
                        if not state.paused:
                            data["processes"] = collector.collect_top_processes(args.procs)
                        force_refresh = True
                    elif k in ("+", "="):
                        interval = min(10.0, round(interval + 0.5, 1))
                        next_refresh = time.monotonic() + interval
                        force_refresh = True
                    elif k in ("-", "_"):
                        interval = max(0.2, round(interval - 0.5, 1))
                        next_refresh = time.monotonic() + interval
                        force_refresh = True
                    elif k == "r":
                        data = collector.collect_all(
                            include_procs=show_procs, proc_limit=args.procs
                        )
                        next_refresh = time.monotonic() + interval
                        force_refresh = True

                now = time.monotonic()
                if not state.paused and now >= next_refresh:
                    data = collector.collect_all(
                        include_procs=show_procs, proc_limit=args.procs
                    )
                    next_refresh = now + interval
                    force_refresh = True

                if force_refresh:
                    live.update(
                        render_dashboard(
                            data,
                            state,
                            interval=interval,
                            console_width=console.size.width,
                            show_procs=show_procs,
                            interactive=stdin_is_tty,
                        ),
                        refresh=True,
                    )
    finally:
        if old_term_settings is not None and termios is not None:
            try:
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, old_term_settings)
            except Exception:
                pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
