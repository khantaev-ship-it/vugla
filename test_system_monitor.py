"""Автоматические тесты для модулей виджета Windows 11."""

import datetime
import os
import struct
import sys
import time
import unittest
from unittest import mock

from system_monitor import (
    SystemMonitor,
    calculate_cpu_percent,
    parse_lhm_cpu_temp,
    parse_wmi_ram_info,
    read_cpu_name,
)
from tray_icon import build_tray_ico_bytes
from widget import (
    APP_NAME,
    APP_VERSION,
    THEMES,
    TRANSLATIONS,
    format_date_short,
    format_date_short_ru,
    format_vram_gb,
    resolve_app_paths,
    rounded_rect_points,
)


class TestSystemMonitor(unittest.TestCase):
    def test_calculate_cpu_percent_idle_and_busy(self) -> None:
        # 50% нагрузки: total = 100 + 100 = 200, idle = 100 -> busy = 100 -> 50%
        pct = calculate_cpu_percent((0, 0, 0), (100, 100, 100))
        self.assertAlmostEqual(pct, 50.0, places=2)

        # 0% нагрузки: всё время kernel ушло в idle
        pct_zero = calculate_cpu_percent((100, 100, 50), (200, 200, 50))
        self.assertAlmostEqual(pct_zero, 0.0, places=2)

        # 100% нагрузки: idle не изменился
        pct_full = calculate_cpu_percent((50, 100, 50), (50, 200, 100))
        self.assertAlmostEqual(pct_full, 100.0, places=2)

        # Защита от нулевой или отрицательной дельты
        self.assertEqual(calculate_cpu_percent((10, 10, 10), (10, 10, 10)), 0.0)

    def test_parse_lhm_cpu_temp_prefers_package(self) -> None:
        sample = {
            "Text": "DESKTOP-PC",
            "Children": [
                {
                    "Text": "AMD Ryzen 7 5800X",
                    "ImageURL": "images_icon/cpu.png",
                    "Children": [
                        {
                            "Text": "Temperatures",
                            "Children": [
                                {"Text": "Core (Tctl/Tdie)", "Value": "61,5 °C"},
                                {"Text": "Core #1", "Value": "55,0 °C"},
                            ],
                        }
                    ],
                },
                {
                    "Text": "NVIDIA GeForce RTX 4060 Ti",
                    "ImageURL": "images_icon/nvidia.png",
                    "Children": [
                        {
                            "Text": "Temperatures",
                            "Children": [{"Text": "GPU Core", "Value": "40,0 °C"}],
                        }
                    ],
                },
            ],
        }
        temp = parse_lhm_cpu_temp(sample)
        self.assertIsNotNone(temp)
        self.assertAlmostEqual(temp, 61.5, places=1)

    def test_live_system_monitor_reads_ram_cpu_and_gpu(self) -> None:
        monitor = SystemMonitor()
        try:
            time.sleep(0.05)
            stats = monitor.read()
            self.assertGreaterEqual(stats.cpu_percent, 0.0)
            self.assertLessEqual(stats.cpu_percent, 100.0)
            self.assertGreater(stats.ram_total_gb, 1.0)
            self.assertGreater(stats.ram_used_gb, 0.0)
            self.assertGreaterEqual(stats.ram_percent, 0.0)
            self.assertLessEqual(stats.ram_percent, 100.0)

            # На системе с NVIDIA GPU должны читаться VRAM и температура.
            if stats.gpu_vram_total_mb is not None:
                self.assertGreater(stats.gpu_vram_total_mb, 512.0)
                self.assertGreaterEqual(stats.gpu_vram_percent or 0.0, 0.0)
                self.assertLessEqual(stats.gpu_vram_percent or 0.0, 100.0)

            self.assertTrue(len(stats.cpu_name) > 0)
            self.assertGreaterEqual(len(stats.disks), 1)
            self.assertEqual(stats.disks[0].drive, "C:")
            self.assertGreater(stats.disks[0].total_gb, 1.0)
        finally:
            monitor.close()

    def test_cpu_name_and_wmi_ram_formatting(self) -> None:
        self.assertTrue(len(read_cpu_name()) > 0)
        rows = [
            {
                "Manufacturer": "Kingston",
                "PartNumber": "KF560C36-32",
                "ConfiguredClockSpeed": 6000,
                "SMBIOSMemoryType": 34,
            }
        ]
        self.assertEqual(parse_wmi_ram_info(rows, 64.0), "DDR5 · 6000 МГц · Kingston · 64 ГБ")
        self.assertEqual(parse_wmi_ram_info([], 64.0), "Оперативная память (64 ГБ)")

    def test_build_tray_ico_bytes_valid_header(self) -> None:
        data = build_tray_ico_bytes(32)
        reserved, img_type, count = struct.unpack("<HHH", data[:6])
        self.assertEqual(reserved, 0)
        self.assertEqual(img_type, 1)
        self.assertEqual(count, 1)
        self.assertGreater(len(data), 4096)

    def test_compact_date_and_vram_formatting(self) -> None:
        dt = datetime.datetime(2026, 12, 14, 13, 47)
        self.assertEqual(format_date_short_ru(dt), "Пон, 14 дек")
        self.assertEqual(format_date_short(dt, "en"), "Mon, 14 Dec")
        self.assertEqual(format_date_short(dt, "sr"), "Pon, 14 dec")
        self.assertEqual(format_vram_gb(10650.0), "10,4 gb")
        self.assertEqual(format_vram_gb(None), "н/д")

    def test_themes_and_translations_complete(self) -> None:
        self.assertEqual(set(THEMES.keys()), {"blue", "red", "green"})
        self.assertEqual(set(TRANSLATIONS.keys()), {"ru", "en", "sr"})
        ru_keys = set(TRANSLATIONS["ru"].keys())
        for lang_code, tr in TRANSLATIONS.items():
            self.assertEqual(set(tr.keys()), ru_keys, msg=f"Missing keys for {lang_code}")

    def test_rounded_rect_points_clamps_radius(self) -> None:
        pts = rounded_rect_points(1, 1, 101, 51, 10)
        self.assertEqual(len(pts), 40)
        self.assertEqual(pts[0], 11.0)
        self.assertEqual(pts[1], 1.0)
        self.assertEqual(rounded_rect_points(10, 10, 5, 5, 4), [0.0] * 6)

    def test_app_branding_and_version(self) -> None:
        self.assertEqual(APP_NAME, "vugla")
        self.assertEqual(APP_VERSION, "1.0.0 beta")

    def test_resolve_app_paths_frozen_and_source(self) -> None:
        bundle, data = resolve_app_paths()
        self.assertEqual(bundle, data)
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(
            sys, "_MEIPASS", r"C:\Temp\_MEI123", create=True
        ), mock.patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Users\Test\AppData\Local"}):
            f_bundle, f_data = resolve_app_paths()
            self.assertEqual(f_bundle, r"C:\Temp\_MEI123")
            self.assertEqual(f_data, os.path.join(r"C:\Users\Test\AppData\Local", "vugla"))


if __name__ == "__main__":
    unittest.main()
