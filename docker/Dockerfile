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
# QEMU Ubuntu libs from ESP-IDF v6.1.1 docs:
#   libgcrypt20 libglib2.0-0 libpixman-1-0 libsdl2-2.0-0 libslirp0
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        xvfb \
        netcat-openbsd \
        libgcrypt20 \
        libglib2.0-0 \
        libpixman-1-0 \
        libsdl2-2.0-0 \
        libslirp0 \
    && rm -rf /var/lib/apt/lists/*

# ESP-IDF v6.1.1 QEMU install command:
#   python $IDF_PATH/tools/idf_tools.py install qemu-xtensa
# qemu-xtensa provides qemu-system-xtensa for ESP32-S3.
# The official image usually already has it; install only if it is missing.
# Source export.sh first: QEMU is not on PATH until ESP-IDF is exported.
RUN bash -lc ' \
    . "$IDF_PATH/export.sh" && \
    if command -v qemu-system-xtensa >/dev/null 2>&1; then \
        echo "qemu-system-xtensa already present"; \
        qemu-system-xtensa --version; \
    else \
        echo "qemu-system-xtensa missing; installing qemu-xtensa"; \
        python "$IDF_PATH/tools/idf_tools.py" --non-interactive install qemu-xtensa; \
        . "$IDF_PATH/export.sh"; \
        qemu-system-xtensa --version; \
    fi'

ENV SDL_VIDEODRIVER=dummy
