# Frozen HAL

Hardware layer for Pocket OS. The model builds on top of this and may not change it.

Covers, for both the `board` build and the `qemu` build:
- display
- touch, plus serial tap injection
- audio (ES8311 / I2S) on the board; qemu has no audio
- SD card
- serial console

Before the harness freezes, this HAL gets flashed and checked on the real Freenove board.

Code comes in a later step.
