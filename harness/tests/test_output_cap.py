"""Head+tail output cap tests. No QEMU, no build."""

from __future__ import annotations

import unittest

from harness.sandbox import HEAD_CAP, OUTPUT_CAP, TAIL_CAP, cap_output


class OutputCapTests(unittest.TestCase):
    def test_short_output_is_unchanged(self) -> None:
        raw = b"hello build\n"
        text, truncated = cap_output(raw)
        self.assertFalse(truncated)
        self.assertEqual(text, "hello build\n")
        self.assertNotIn("bytes cut", text)

    def test_long_output_keeps_head_and_tail(self) -> None:
        head = b"A" * HEAD_CAP
        middle = b"M" * 1000
        tail = b"Z" * TAIL_CAP
        raw = head + middle + tail
        text, truncated = cap_output(raw)
        self.assertTrue(truncated)
        self.assertTrue(text.startswith("A" * HEAD_CAP))
        self.assertTrue(text.endswith("Z" * TAIL_CAP))
        self.assertIn(f"... [{len(middle)} bytes cut] ...", text)
        self.assertNotIn("M", text)
        self.assertEqual(HEAD_CAP + TAIL_CAP, OUTPUT_CAP)

    def test_error_at_end_is_kept(self) -> None:
        raw = (b"progress line\n" * 8000) + b"error: ld returned 1 exit status\n"
        self.assertGreater(len(raw), OUTPUT_CAP)
        text, truncated = cap_output(raw)
        self.assertTrue(truncated)
        self.assertIn("error: ld returned 1 exit status", text)
        self.assertIn("bytes cut", text)


if __name__ == "__main__":
    unittest.main()
