"""Crash detector and backtrace parser tests. No QEMU."""

from __future__ import annotations

import unittest
from pathlib import Path

from harness.qemu_session import parse_backtrace_pcs, serial_has_crash


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "check9-crash.serial.log"
EXPECTED_PCS = [
    "0x4200911b",
    "0x420091fc",
    "0x42009957",
    "0x42009b2d",
    "0x4200b735",
    "0x4200b79b",
    "0x4200b8c6",
    "0x420199d2",
    "0x42019e55",
    "0x4201ab95",
    "0x4201ac69",
    "0x4201acce",
    "0x42020311",
    "0x420203d3",
    "0x4200864f",
    "0x4205f396",
]


class QemuCrashTests(unittest.TestCase):
    def test_fixture_detects_crash_and_extracts_sixteen_pcs(self) -> None:
        text = FIXTURE.read_text(encoding="utf-8", errors="replace")
        self.assertTrue(serial_has_crash(text))
        pcs = parse_backtrace_pcs(text)
        self.assertEqual(len(pcs), 16)
        self.assertEqual(pcs, EXPECTED_PCS)

    def test_clean_ready_log_is_not_a_crash(self) -> None:
        self.assertFalse(serial_has_crash("HELLO READY\nREADY\nOK pong\n"))
        self.assertEqual(parse_backtrace_pcs("READY\n"), [])


if __name__ == "__main__":
    unittest.main()
