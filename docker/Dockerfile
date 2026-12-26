# Pocket OS run-box toolchain image.
# Base is espressif/idf v6.1.1, pinned by the linux/amd64 digest in DECISIONS.md.
# No llama.cpp / CUDA in this step.

FROM espressif/idf@sha256:e5b767c64fdfdf427aa14cc7aaa15d24caf2f22c78241c5a3ed18150cfa7f05c

LABEL org.opencontainers.image.source="https://github.com/goatypixel821-hash/qwen-test"
LABEL org.opencontainers.image.description="Pocket OS harness toolchain: ESP-IDF 6.1.1, QEMU, ffmpeg. No model server yet."

# ffmpeg: screenshot conversion and later timelapse.
# xvfb + SDL dummy: headless QEMU graphics. The virtual panel hangs if nothing
# consumes frames, so a display backend must exist even with no real window.
# netcat: later QEMU monitor socket for screendump.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        xvfb \
        libsdl2-2.0-0 \
        netcat-openbsd \
    && rm -rf /var/lib/apt/lists/*

ENV SDL_VIDEODRIVER=dummy
