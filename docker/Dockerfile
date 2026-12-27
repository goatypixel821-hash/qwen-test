# Pocket OS run-box toolchain image.
# Base is espressif/idf v6.1.1, pinned by the linux/amd64 digest in DECISIONS.md.
# No llama.cpp / CUDA in this step.

FROM espressif/idf@sha256:e5b767c64fdfdf427aa14cc7aaa15d24caf2f22c78241c5a3ed18150cfa7f05c

LABEL org.opencontainers.image.source="https://github.com/goatypixel821-hash/qwen-test"
LABEL org.opencontainers.image.description="Pocket OS harness toolchain: ESP-IDF 6.1.1, QEMU, ffmpeg. No model server yet."

# ffmpeg: screenshot conversion and later timelapse.
# wget/unzip: vendor component archives at image build time.
# xvfb + SDL dummy: headless QEMU graphics. The virtual panel hangs if nothing
# consumes frames, so a display backend must exist even with no real window.
# netcat: later QEMU monitor socket for screendump.
# ripgrep: offline docs-pack search.
# QEMU Ubuntu libs from ESP-IDF v6.1.1 docs:
#   libgcrypt20 libglib2.0-0 libpixman-1-0 libsdl2-2.0-0 libslirp0
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        wget \
        unzip \
        xvfb \
        netcat-openbsd \
        procps \
        ripgrep \
        curl \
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

# Vendored UI components. Firmware builds must not download these.
# LVGL 9.6.1 commit a57f5f6880774798fed780267f0c7f7ed28e4973
# espressif/esp_lcd_qemu_rgb 1.0.2
ENV POCKET_OS_COMPONENT_DIR=/opt/pocket-os/components
RUN mkdir -p "$POCKET_OS_COMPONENT_DIR" /tmp/vendor \
    && wget -q -O /tmp/vendor/lvgl.tar.gz \
        "https://github.com/lvgl/lvgl/archive/a57f5f6880774798fed780267f0c7f7ed28e4973.tar.gz" \
    && echo "60fae160c1b4495e49631d4bfee25f9b76eaf36c1e0a6f377ff838dda75b792e  /tmp/vendor/lvgl.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/vendor/lvgl.tar.gz -C /tmp/vendor \
    && mv /tmp/vendor/lvgl-a57f5f6880774798fed780267f0c7f7ed28e4973 "$POCKET_OS_COMPONENT_DIR/lvgl" \
    && wget -q -O /tmp/vendor/esp_lcd_qemu_rgb.zip \
        "https://components-file.espressif.com/components/espressif/esp_lcd_qemu_rgb/1.0.2/espressif__esp_lcd_qemu_rgb-v1.0.2.zip" \
    && echo "1a2b7b04ddebfc13fa605379488553d35b734063bc2f6b15b86ec5b53bbeca93  /tmp/vendor/esp_lcd_qemu_rgb.zip" | sha256sum -c - \
    && mkdir -p "$POCKET_OS_COMPONENT_DIR/esp_lcd_qemu_rgb" \
    && unzip -q /tmp/vendor/esp_lcd_qemu_rgb.zip -d "$POCKET_OS_COMPONENT_DIR/esp_lcd_qemu_rgb" \
    && test -f "$POCKET_OS_COMPONENT_DIR/lvgl/lvgl.h" \
    && test -f "$POCKET_OS_COMPONENT_DIR/lvgl/idf_component.yml" \
    && test -f "$POCKET_OS_COMPONENT_DIR/esp_lcd_qemu_rgb/idf_component.yml" \
    && test -f "$POCKET_OS_COMPONENT_DIR/esp_lcd_qemu_rgb/interface/esp_lcd_qemu_rgb.h" \
    && printf '%s\n' \
        'lvgl version=9.6.1 commit=a57f5f6880774798fed780267f0c7f7ed28e4973 sha256=60fae160c1b4495e49631d4bfee25f9b76eaf36c1e0a6f377ff838dda75b792e' \
        'esp_lcd_qemu_rgb version=1.0.2 sha256=1a2b7b04ddebfc13fa605379488553d35b734063bc2f6b15b86ec5b53bbeca93' \
        > "$POCKET_OS_COMPONENT_DIR/VENDORED.txt" \
    && rm -rf /tmp/vendor

# Frozen offline docs pack. Sources come from the pinned trees already in
# this image. Example folders stay in place; the pack only records their paths.
ENV POCKET_OS_DOCS=/opt/pocket-os/docs
COPY docs-pack /opt/pocket-os/docs-src
COPY hal/README.md /opt/pocket-os/hal-README.md
RUN python3 /opt/pocket-os/docs-src/build_docs_pack.py \
    && cp /opt/pocket-os/docs-src/docs-search /usr/local/bin/docs-search \
    && chmod 755 /usr/local/bin/docs-search \
        /opt/pocket-os/docs-src/docs-search \
        /opt/pocket-os/docs-src/check_docs_pack.sh \
        /opt/pocket-os/docs-src/build_docs_pack.py \
    && test -f /opt/pocket-os/docs/INDEX.md \
    && test -f /opt/pocket-os/docs/PINNED.txt \
    && test -d "$IDF_PATH/examples/peripherals/lcd" \
    && test -d "$IDF_PATH/examples/peripherals/i2s" \
    && test -d "$IDF_PATH/examples/storage" \
    && test -d "$IDF_PATH/examples/wifi/scan" \
    && test -d /opt/pocket-os/components/lvgl/examples

# Unprivileged user for anything that runs workspace code.
# Harness orchestrator stays root. runs/ and task tests stay root-owned.
RUN useradd --create-home --shell /bin/bash pocket \
    && mkdir -p /opt/pocket-os/workspace /opt/pocket-os/runs /home/pocket \
    && chown root:root /opt/pocket-os/runs /opt/pocket-os \
    && chmod 755 /opt/pocket-os/runs

# Run logger. Later harness pieces import this from the image.
# Run folders stay on a mounted runs/ volume and are never baked in.
COPY harness /opt/pocket-os/harness
COPY specs /opt/pocket-os/specs
COPY templates /opt/pocket-os/templates
COPY hal /opt/pocket-os/hal
ENV PYTHONPATH=/opt/pocket-os
RUN test -f /opt/pocket-os/harness/logger.py \
    && test -f /opt/pocket-os/harness/schema.sql \
    && test -f /opt/pocket-os/harness/export_runs.py \
    && test -f /opt/pocket-os/harness/qemu_session.py \
    && test -f /opt/pocket-os/harness/task_runner.py \
    && test -f /opt/pocket-os/harness/tools.py \
    && test -f /opt/pocket-os/harness/agent_loop.py \
    && test -f /opt/pocket-os/harness/model.py \
    && test -f /opt/pocket-os/harness/prompt.py \
    && test -f /opt/pocket-os/specs/tasks.json \
    && test -f /opt/pocket-os/templates/qemu-hello/main/main.c \
    && python3 -c "import harness.logger, harness.export_runs, harness.qemu_session, harness.task_runner, harness.tools, harness.script_model, harness.sandbox, harness.agent_loop, harness.model, harness.prompt" \
    && chown -R root:root /opt/pocket-os/harness /opt/pocket-os/specs /opt/pocket-os/templates /opt/pocket-os/hal \
    && chmod -R a-w /opt/pocket-os/harness /opt/pocket-os/specs /opt/pocket-os/templates /opt/pocket-os/hal \
    && chmod -R a+rX /opt/pocket-os/harness /opt/pocket-os/specs /opt/pocket-os/templates /opt/pocket-os/hal

ENV SDL_VIDEODRIVER=dummy
ENV IDF_COMPONENT_MANAGER=0
