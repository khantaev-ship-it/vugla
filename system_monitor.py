"""Модуль сбора системных метрик для Windows 11 (CPU, RAM, GPU VRAM, температура)."""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import winreg
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any


CREATE_NO_WINDOW = 0x08000000
DRIVE_FIXED = 3

# Пороги отрицательного кэша: дорогие внешние источники (nvidia-smi, PowerShell+WMI)
# не должны опрашиваться каждую секунду, если их нет в системе.
GPU_SMI_TTL = 5.0
GPU_SMI_MAX_FAILURES = 3
WMI_MAX_FAILURES = 2
DISK_TTL = 5.0

# Префикс резервного названия RAM: виджет сверяется с ним, чтобы подставить
# локализованный ярлык. Держим константой, а не «магической» строкой в двух местах.
RAM_FALLBACK_PREFIX = "Оперативная память ("

_SMBIOS_MEM_TYPES = {
    20: "DDR",
    21: "DDR2",
    24: "DDR3",
    26: "DDR4",
    34: "DDR5",
}


@dataclass
class DiskInfo:
    """Состояние логического диска."""

    drive: str
    label: str
    used_gb: float
    total_gb: float
    percent: float


@dataclass
class SystemStats:
    """Снимок текущих показателей системы."""

    cpu_percent: float
    ram_percent: float
    ram_used_gb: float
    ram_total_gb: float
    cpu_name: str = "Процессор (CPU)"
    ram_name: str = "Оперативная память (RAM)"
    cpu_temp_c: float | None = None
    cpu_temp_source: str | None = None
    gpu_name: str | None = None
    gpu_util_percent: float | None = None
    gpu_vram_used_mb: float | None = None
    gpu_vram_total_mb: float | None = None
    gpu_vram_percent: float | None = None
    gpu_temp_c: float | None = None
    disks: list[DiskInfo] = field(default_factory=list)


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _NvmlMemory(ctypes.Structure):
    _fields_ = [
        ("total", ctypes.c_uint64),
        ("free", ctypes.c_uint64),
        ("used", ctypes.c_uint64),
    ]


class _NvmlUtilization(ctypes.Structure):
    _fields_ = [
        ("gpu", ctypes.c_uint),
        ("memory", ctypes.c_uint),
    ]


def _filetime_to_int(ft: _FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def calculate_cpu_percent(
    prev_times: tuple[int, int, int],
    curr_times: tuple[int, int, int],
) -> float:
    """Вычисляет процент загрузки CPU по двум замерам (idle, kernel, user)."""
    prev_idle, prev_kernel, prev_user = prev_times
    curr_idle, curr_kernel, curr_user = curr_times

    idle_delta = curr_idle - prev_idle
    kernel_delta = curr_kernel - prev_kernel
    user_delta = curr_user - prev_user

    # В Win32 GetSystemTimes время kernel включает время idle.
    total_delta = kernel_delta + user_delta
    if total_delta <= 0:
        return 0.0

    busy_delta = total_delta - idle_delta
    percent = (busy_delta / total_delta) * 100.0
    return max(0.0, min(100.0, percent))


def _parse_temperature_value(raw: str) -> float | None:
    """Извлекает числовое значение температуры из строки вида '54,0 °C' или '54.5 C'."""
    if not raw:
        return None
    cleaned = raw.replace(",", ".").strip()
    num_chars: list[str] = []
    for ch in cleaned:
        if ch.isdigit() or ch in ".-":
            num_chars.append(ch)
        elif num_chars:
            break
    if not num_chars:
        return None
    try:
        value = float("".join(num_chars))
    except ValueError:
        return None
    if -20.0 <= value <= 150.0:
        return value
    return None


def parse_lhm_cpu_temp(data: dict[str, Any]) -> float | None:
    """Ищет температуру CPU в JSON-дереве LibreHardwareMonitor / OpenHardwareMonitor."""
    candidates: list[tuple[int, float]] = []

    def walk(node: dict[str, Any], in_cpu: bool = False, in_temps: bool = False) -> None:
        text = str(node.get("Text", ""))
        lower = text.lower()
        image = str(node.get("ImageURL", "")).lower()

        is_cpu_node = in_cpu or ("cpu" in image) or any(
            brand in lower for brand in ("intel core", "amd ryzen", "processor", "cpu")
        )
        is_temp_group = in_temps or (lower == "temperatures")

        value_str = str(node.get("Value", ""))
        if is_cpu_node and is_temp_group and value_str:
            temp = _parse_temperature_value(value_str)
            if temp is not None:
                if "package" in lower or "tctl/tdie" in lower:
                    candidates.append((0, temp))
                elif "core" in lower or "cpu" in lower:
                    candidates.append((1, temp))
                else:
                    candidates.append((2, temp))

        for child in node.get("Children", []) or []:
            if isinstance(child, dict):
                walk(child, is_cpu_node, is_temp_group)

    walk(data)
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    best_priority = candidates[0][0]
    best_values = [val for prio, val in candidates if prio == best_priority]
    return sum(best_values) / len(best_values)


def read_cpu_name() -> str:
    """Читает подробное название процессора из реестра Windows."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        ) as key:
            name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            cleaned = " ".join(str(name).split())
            if cleaned:
                return cleaned
    except OSError:
        pass
    return "Процессор (CPU)"


def parse_wmi_ram_info(rows: list[dict[str, Any]], total_gb: float) -> str:
    """Форматирует подробное описание RAM из записей Win32_PhysicalMemory."""
    if not rows:
        return f"{RAM_FALLBACK_PREFIX}{total_gb:.0f} ГБ)"

    mem_types: list[str] = []
    speeds: list[int] = []
    manufacturers: list[str] = []
    parts: list[str] = []

    for row in rows:
        mtype = row.get("SMBIOSMemoryType")
        if isinstance(mtype, int) and mtype in _SMBIOS_MEM_TYPES:
            mem_types.append(_SMBIOS_MEM_TYPES[mtype])
        speed = row.get("ConfiguredClockSpeed") or row.get("Speed")
        if isinstance(speed, int) and speed > 0:
            speeds.append(speed)
        mfg = str(row.get("Manufacturer") or "").strip()
        if mfg and mfg.lower() not in ("unknown", "undefined"):
            manufacturers.append(mfg)
        part = str(row.get("PartNumber") or "").strip()
        if part and part.lower() not in ("unknown", "undefined"):
            parts.append(part)

    tokens: list[str] = []
    if mem_types:
        tokens.append(mem_types[0])
    if speeds:
        tokens.append(f"{max(speeds)} МГц")
    if manufacturers:
        tokens.append(manufacturers[0])
    elif parts:
        tokens.append(parts[0])
    tokens.append(f"{total_gb:.0f} ГБ")
    return " · ".join(tokens)


class _NvmlReader:
    """Чтение метрик NVIDIA GPU через системную библиотеку nvml.dll."""

    def __init__(self) -> None:
        self._lib: ctypes.WinDLL | None = None
        self._handle: ctypes.c_void_p | None = None
        self._name: str | None = None
        self._init_nvml()

    def _init_nvml(self) -> None:
        nvml_path = r"C:\Windows\System32\nvml.dll"
        if not os.path.exists(nvml_path):
            return
        try:
            lib = ctypes.WinDLL(nvml_path)
            if lib.nvmlInit_v2() != 0:
                return
            handle = ctypes.c_void_p()
            if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(handle)) != 0:
                # NVML уже инициализирован: иначе останется висеть до выхода процесса.
                try:
                    lib.nvmlShutdown()
                except OSError:
                    pass
                return
            name_buf = ctypes.create_string_buffer(96)
            gpu_name = "NVIDIA GPU"
            if lib.nvmlDeviceGetName(handle, name_buf, len(name_buf)) == 0:
                gpu_name = name_buf.value.decode("utf-8", errors="replace")
            self._lib = lib
            self._handle = handle
            self._name = gpu_name
        except OSError:
            self._lib = None
            self._handle = None

    @property
    def available(self) -> bool:
        return self._lib is not None and self._handle is not None

    def read(self) -> dict[str, Any] | None:
        if not self.available or self._lib is None or self._handle is None:
            return None
        mem = _NvmlMemory()
        if self._lib.nvmlDeviceGetMemoryInfo(self._handle, ctypes.byref(mem)) != 0:
            return None

        util = _NvmlUtilization()
        gpu_util: float | None = None
        if self._lib.nvmlDeviceGetUtilizationRates(self._handle, ctypes.byref(util)) == 0:
            gpu_util = float(util.gpu)

        temp = ctypes.c_uint()
        gpu_temp: float | None = None
        if self._lib.nvmlDeviceGetTemperature(self._handle, 0, ctypes.byref(temp)) == 0:
            gpu_temp = float(temp.value)

        total_mb = mem.total / (1024 ** 2)
        used_mb = mem.used / (1024 ** 2)
        vram_pct = (used_mb / total_mb * 100.0) if total_mb > 0 else 0.0
        return {
            "gpu_name": self._name,
            "gpu_util_percent": gpu_util,
            "gpu_vram_used_mb": used_mb,
            "gpu_vram_total_mb": total_mb,
            "gpu_vram_percent": vram_pct,
            "gpu_temp_c": gpu_temp,
        }

    def shutdown(self) -> None:
        if self._lib is not None:
            try:
                self._lib.nvmlShutdown()
            except OSError:
                pass
            self._lib = None
            self._handle = None


class SystemMonitor:
    """Читает текущую загрузку CPU, RAM, видеопамяти GPU и доступные термодатчики."""

    def __init__(self, lhm_url: str = "http://127.0.0.1:8085/data.json") -> None:
        self._kernel32 = ctypes.windll.kernel32
        self._prev_cpu_times = self._read_cpu_times()
        self._nvml = _NvmlReader()
        self._lhm_url = lhm_url
        self._last_temp_check = 0.0
        self._cached_cpu_temp: tuple[float | None, str | None] = (None, None)
        self._wmi_blocked = False
        self._wmi_failures = 0
        self._cpu_name = read_cpu_name()
        _, _, total_ram_gb = self._read_ram()
        self._ram_name = f"{RAM_FALLBACK_PREFIX}{total_ram_gb:.0f} ГБ)"
        self._last_disk_check = 0.0
        self._cached_disks: list[DiskInfo] = []
        self._disks_cached = False
        self._last_smi_check = 0.0
        self._cached_smi_gpu: dict[str, Any] | None = None
        self._smi_failures = 0
        threading.Thread(
            target=self._probe_ram_name_async, args=(total_ram_gb,), daemon=True
        ).start()

    def _probe_ram_name_async(self, total_gb: float) -> None:
        try:
            cmd = (
                "Get-CimInstance Win32_PhysicalMemory -ErrorAction Stop | "
                "Select-Object Manufacturer,PartNumber,Speed,ConfiguredClockSpeed,SMBIOSMemoryType | "
                "ConvertTo-Json -Compress"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd],
                capture_output=True,
                text=True,
                timeout=2.0,
                creationflags=CREATE_NO_WINDOW,
            )
            if res.returncode != 0 or not res.stdout.strip():
                return
            parsed = json.loads(res.stdout)
            rows = parsed if isinstance(parsed, list) else [parsed]
            self._ram_name = parse_wmi_ram_info(rows, total_gb)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    def _read_disks(self) -> list[DiskInfo]:
        now = time.monotonic()
        if self._disks_cached and now - self._last_disk_check < DISK_TTL:
            return self._cached_disks
        self._last_disk_check = now

        mask = self._kernel32.GetLogicalDrives()
        disks: list[DiskInfo] = []
        label_buf = ctypes.create_unicode_buffer(128)
        for idx in range(26):
            if not (mask & (1 << idx)):
                continue
            root_path = f"{chr(65 + idx)}:\\"
            if self._kernel32.GetDriveTypeW(root_path) != DRIVE_FIXED:
                continue
            try:
                usage = shutil.disk_usage(root_path)
            except OSError:
                continue
            label = ""
            if self._kernel32.GetVolumeInformationW(
                root_path, label_buf, len(label_buf), None, None, None, None, 0
            ):
                label = label_buf.value.strip()
            total_gb = usage.total / (1024 ** 3)
            used_gb = usage.used / (1024 ** 3)
            percent = (usage.used / usage.total * 100.0) if usage.total > 0 else 0.0
            disks.append(
                DiskInfo(
                    drive=root_path[:2],
                    label=label,
                    used_gb=used_gb,
                    total_gb=total_gb,
                    percent=percent,
                )
            )
        self._cached_disks = disks
        self._disks_cached = True
        return disks

    def _read_cpu_times(self) -> tuple[int, int, int]:
        idle = _FILETIME()
        kernel = _FILETIME()
        user = _FILETIME()
        if not self._kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
        ):
            return (0, 0, 0)
        return (
            _filetime_to_int(idle),
            _filetime_to_int(kernel),
            _filetime_to_int(user),
        )

    def _read_ram(self) -> tuple[float, float, float]:
        mem = _MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not self._kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            return (0.0, 0.0, 0.0)
        total_gb = mem.ullTotalPhys / (1024 ** 3)
        avail_gb = mem.ullAvailPhys / (1024 ** 3)
        used_gb = max(0.0, total_gb - avail_gb)
        percent = (used_gb / total_gb * 100.0) if total_gb > 0 else float(mem.dwMemoryLoad)
        return (percent, used_gb, total_gb)

    def _read_gpu_via_smi(self) -> dict[str, Any] | None:
        # Запуск nvidia-smi стоит сотни миллисекунд, поэтому результат кэшируется,
        # а после серии неудач источник считается недоступным полностью.
        if self._smi_failures >= GPU_SMI_MAX_FAILURES:
            return self._cached_smi_gpu
        now = time.monotonic()
        if (
            self._cached_smi_gpu is not None
            and now - self._last_smi_check < GPU_SMI_TTL
        ):
            return self._cached_smi_gpu
        self._last_smi_check = now
        try:
            res = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=1.0,
                creationflags=CREATE_NO_WINDOW,
            )
            if res.returncode != 0 or not res.stdout.strip():
                self._smi_failures += 1
                return self._cached_smi_gpu
            parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
            if len(parts) < 5:
                self._smi_failures += 1
                return self._cached_smi_gpu
            used_mb = float(parts[2])
            total_mb = float(parts[3])
            self._smi_failures = 0
            self._cached_smi_gpu = {
                "gpu_name": parts[0],
                "gpu_util_percent": float(parts[1]),
                "gpu_vram_used_mb": used_mb,
                "gpu_vram_total_mb": total_mb,
                "gpu_vram_percent": (used_mb / total_mb * 100.0) if total_mb > 0 else 0.0,
                "gpu_temp_c": float(parts[4]),
            }
            return self._cached_smi_gpu
        except (OSError, ValueError, subprocess.SubprocessError):
            self._smi_failures += 1
            return self._cached_smi_gpu

    def _read_cpu_temp_lhm(self) -> float | None:
        try:
            with urllib.request.urlopen(self._lhm_url, timeout=0.15) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            if isinstance(payload, dict):
                return parse_lhm_cpu_temp(payload)
        except (OSError, ValueError, urllib.error.URLError):
            return None
        return None

    def _read_cpu_temp_wmi(self) -> float | None:
        if self._wmi_blocked:
            return None
        try:
            cmd = (
                "Get-CimInstance -Namespace root/wmi "
                "-ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | "
                "Select-Object -ExpandProperty CurrentTemperature"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd],
                capture_output=True,
                text=True,
                timeout=1.5,
                creationflags=CREATE_NO_WINDOW,
            )
            if res.returncode != 0:
                self._wmi_blocked = True
                return None
            temps: list[float] = []
            for line in res.stdout.splitlines():
                line = line.strip()
                if line.isdigit():
                    celsius = (int(line) / 10.0) - 273.15
                    if 0.0 < celsius < 130.0:
                        temps.append(celsius)
            if temps:
                self._wmi_failures = 0
                return max(temps)
            # Датчик есть, но значений не отдаёт: иначе PowerShell запускался бы вечно.
            self._wmi_failures += 1
            if self._wmi_failures >= WMI_MAX_FAILURES:
                self._wmi_blocked = True
            return None
        except (OSError, ValueError, subprocess.SubprocessError):
            self._wmi_blocked = True
            return None

    def _read_cpu_temp(self) -> tuple[float | None, str | None]:
        now = time.monotonic()
        if now - self._last_temp_check < 3.0:
            return self._cached_cpu_temp
        self._last_temp_check = now

        lhm_temp = self._read_cpu_temp_lhm()
        if lhm_temp is not None:
            self._cached_cpu_temp = (lhm_temp, "LHM")
            return self._cached_cpu_temp

        wmi_temp = self._read_cpu_temp_wmi()
        if wmi_temp is not None:
            self._cached_cpu_temp = (wmi_temp, "WMI")
            return self._cached_cpu_temp

        self._cached_cpu_temp = (None, None)
        return self._cached_cpu_temp

    def read(self) -> SystemStats:
        """Возвращает свежий снимок всех метрик системы."""
        curr_cpu = self._read_cpu_times()
        cpu_pct = calculate_cpu_percent(self._prev_cpu_times, curr_cpu)
        self._prev_cpu_times = curr_cpu

        ram_pct, ram_used, ram_total = self._read_ram()
        cpu_temp, cpu_temp_src = self._read_cpu_temp()
        disks = self._read_disks()

        gpu_data = self._nvml.read() if self._nvml.available else self._read_gpu_via_smi()
        if gpu_data is None:
            return SystemStats(
                cpu_percent=cpu_pct,
                ram_percent=ram_pct,
                ram_used_gb=ram_used,
                ram_total_gb=ram_total,
                cpu_name=self._cpu_name,
                ram_name=self._ram_name,
                cpu_temp_c=cpu_temp,
                cpu_temp_source=cpu_temp_src,
                disks=disks,
            )

        return SystemStats(
            cpu_percent=cpu_pct,
            ram_percent=ram_pct,
            ram_used_gb=ram_used,
            ram_total_gb=ram_total,
            cpu_name=self._cpu_name,
            ram_name=self._ram_name,
            cpu_temp_c=cpu_temp,
            cpu_temp_source=cpu_temp_src,
            gpu_name=gpu_data["gpu_name"],
            gpu_util_percent=gpu_data["gpu_util_percent"],
            gpu_vram_used_mb=gpu_data["gpu_vram_used_mb"],
            gpu_vram_total_mb=gpu_data["gpu_vram_total_mb"],
            gpu_vram_percent=gpu_data["gpu_vram_percent"],
            gpu_temp_c=gpu_data["gpu_temp_c"],
            disks=disks,
        )

    def close(self) -> None:
        self._nvml.shutdown()
