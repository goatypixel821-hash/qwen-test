# Pocket OS offline docs

This pack is frozen in the run-box image. There is no web during a scored run.
Search with `docs-search PATTERN`. That command runs ripgrep under `/opt/pocket-os/docs`.

C function signatures live in the headers, not in these narrative pages.
ESP-IDF `.rst` files end with `.. include-build-file::` lines whose generated
API listings are not in the git tree.

## Headers already in the image

- ESP-IDF: `$IDF_PATH/components/`
- LVGL: `/opt/pocket-os/components/lvgl/`
- QEMU RGB panel: `/opt/pocket-os/components/esp_lcd_qemu_rgb/interface/esp_lcd_qemu_rgb.h`

Useful headers:

- `$IDF_PATH/components/esp_lcd/include/esp_lcd_panel_ops.h`
- `$IDF_PATH/components/esp_timer/include/esp_timer.h`
- `$IDF_PATH/components/heap/include/esp_heap_caps.h`
- `$IDF_PATH/components/log/include/esp_log.h`
- `$IDF_PATH/components/esp_wifi/include/esp_wifi.h`
- `$IDF_PATH/components/esp_partition/include/esp_partition.h`
- `$IDF_PATH/components/fatfs/vfs/include/esp_vfs_fat.h`
- `/opt/pocket-os/components/lvgl/lvgl.h`

## Pins

See `PINNED.txt`. The overall pack hash is `pack_sha256` in that file.

## ESP-IDF

| Topic | File |
|---|---|
| LCD / `esp_lcd` | `idf/api-reference/peripherals/lcd/index.rst` |
| SPI LCD | `idf/api-reference/peripherals/lcd/spi_lcd.rst` |
| RGB LCD | `idf/api-reference/peripherals/lcd/rgb_lcd.rst` |
| `esp_timer` | `idf/api-reference/system/esp_timer.rst` |
| FreeRTOS | `idf/api-reference/system/freertos.rst` |
| FreeRTOS in ESP-IDF | `idf/api-reference/system/freertos_idf.rst` |
| FreeRTOS additions | `idf/api-reference/system/freertos_additions.rst` |
| I2S | `idf/api-reference/peripherals/i2s.rst` |
| FATFS | `idf/api-reference/storage/fatfs.rst` |
| SDMMC | `idf/api-reference/storage/sdmmc.rst` |
| VFS | `idf/api-reference/storage/vfs.rst` |
| SDMMC host | `idf/api-reference/peripherals/sdmmc_host.rst` |
| SDSPI host | `idf/api-reference/peripherals/sdspi_host.rst` |
| Partition tables | `idf/api-guides/partition-tables.rst` |
| `esp_partition` API | `idf/api-reference/storage/partition.rst` |
| Wi-Fi API | `idf/api-reference/network/esp_wifi.rst` |
| Wi-Fi driver overview | `idf/api-guides/wifi-driver/overview.rst` |
| Wi-Fi station / scan | `idf/api-guides/wifi-driver/station-scenarios.rst` |
| Heap | `idf/api-reference/system/mem_alloc.rst` |
| Heap debug | `idf/api-reference/system/heap_debug.rst` |
| Logging | `idf/api-reference/system/log.rst` |
| Build system | `idf/api-guides/build-system.rst` |
| Kconfig | `idf/api-guides/kconfig/index.rst` |
| QEMU | `idf/api-guides/tools/qemu.rst` |
| GPIO | `idf/api-reference/peripherals/gpio.rst` |
| SPI master | `idf/api-reference/peripherals/spi_master.rst` |
| I2C | `idf/api-reference/peripherals/i2c.rst` |

## LVGL

| Topic | File |
|---|---|
| Getting started | `lvgl/getting_started/index.md` |
| Learn the basics | `lvgl/getting_started/learn_the_basics.md` |
| Porting | `lvgl/getting_started/porting.md` |
| Display setup | `lvgl/main-modules/display/setup.md` |
| Display refresh | `lvgl/main-modules/display/refreshing.md` |
| Display color format | `lvgl/main-modules/display/color_format.md` |
| Styles | `lvgl/common-widget-features/styles/overview.md` |
| Layouts | `lvgl/common-widget-features/layouts/overview.md` |
| Events | `lvgl/common-widget-features/events.md` |
| Scrolling | `lvgl/common-widget-features/scrolling.md` |
| Image widget (`lv_image`) | `lvgl/widgets/image.md` |
| Images overview | `lvgl/main-modules/images/overview.md` |
| Image decoders | `lvgl/main-modules/images/decoders.md` |
| Tiny JPEG decoder (TJPGD) | `lvgl/libs/image_support/tjpgd.md` |
| File system (`lv_fs`) | `lvgl/main-modules/fs.md` |
| FATFS / POSIX FS drivers | `lvgl/libs/fs_support/fs.md` |
| Timers | `lvgl/main-modules/timer.md` |
| Animations | `lvgl/main-modules/animation.md` |
| Label | `lvgl/widgets/label.md` |
| Button | `lvgl/widgets/button.md` |
| List | `lvgl/widgets/list.md` |
| All packed widgets | `lvgl/widgets/` |
| Configuration | `lvgl/integration/configuration.md` |
| ESP-IDF integration | `lvgl/integration/chip_vendors/espressif/overview.md` |
| Add LVGL to an ESP-IDF project | `lvgl/integration/chip_vendors/espressif/add_lvgl_to_esp32_idf_project.md` |
| FreeRTOS with LVGL | `lvgl/integration/rtos/freertos.md` |
| Log | `lvgl/debugging/log.md` |

## Board

| Topic | File |
|---|---|
| HAL notes | `board/hal-README.md` |
| QEMU RGB panel (`esp_lcd_qemu_rgb` 1.0.2) | `board/esp_lcd_qemu_rgb-README.md` |

The QEMU RGB panel supports RGB565 and ARGB8888 only.

## Examples already in the image

These folders are already in the image. They are not copied into this pack.

- `$IDF_PATH/examples/peripherals/lcd/` — RGB panel, SPI LCD + touch, TJPGD
- `$IDF_PATH/examples/peripherals/i2s/` — I2S playback and record
- `$IDF_PATH/examples/storage/` — SD card, FATFS, partition API
- `$IDF_PATH/examples/wifi/scan/` — Wi-Fi scan
- `/opt/pocket-os/components/lvgl/examples/` — LVGL widget, layout, and porting examples
