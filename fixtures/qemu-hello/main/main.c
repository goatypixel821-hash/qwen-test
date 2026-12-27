/*
 * qemu-hello: smallest LVGL fixture for the ESP32-S3 QEMU virtual panel.
 * Builds the screen first, forces one refresh, then prints HELLO READY.
 * The LVGL task starts only after that, so two tasks never touch LVGL at once
 * during startup.
 */

#include <stdio.h>
#include <assert.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_timer.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_qemu_rgb.h"
#include "esp_heap_caps.h"
#include "lvgl.h"

#define LCD_H_RES 240
#define LCD_V_RES 320
#define DRAW_BUF_LINES 20
#define LVGL_TICK_MS 2

static void lvgl_flush_cb(lv_display_t *disp, const lv_area_t *area, uint8_t *px_map)
{
    esp_lcd_panel_handle_t panel = lv_display_get_user_data(disp);
    esp_lcd_panel_draw_bitmap(panel, area->x1, area->y1, area->x2 + 1, area->y2 + 1, px_map);
    lv_display_flush_ready(disp);
}

static void lvgl_tick_cb(void *arg)
{
    (void)arg;
    lv_tick_inc(LVGL_TICK_MS);
}

static void lvgl_task(void *arg)
{
    (void)arg;
    while (1) {
        uint32_t delay_ms = lv_timer_handler();
        if (delay_ms < 1) {
            delay_ms = 1;
        } else if (delay_ms > 500) {
            delay_ms = 500;
        }
        vTaskDelay(pdMS_TO_TICKS(delay_ms));
    }
}

void app_main(void)
{
    esp_lcd_panel_handle_t panel = NULL;
    esp_lcd_rgb_qemu_config_t panel_config = {
        .width = LCD_H_RES,
        .height = LCD_V_RES,
        .bpp = RGB_QEMU_BPP_16,
    };
    ESP_ERROR_CHECK(esp_lcd_new_rgb_qemu(&panel_config, &panel));
    ESP_ERROR_CHECK(esp_lcd_panel_reset(panel));
    ESP_ERROR_CHECK(esp_lcd_panel_init(panel));

    lv_init();

    lv_display_t *disp = lv_display_create(LCD_H_RES, LCD_V_RES);
    size_t buf_size = LCD_H_RES * DRAW_BUF_LINES * sizeof(lv_color16_t);
    void *buf1 = heap_caps_malloc(buf_size, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    assert(buf1);
    lv_display_set_buffers(disp, buf1, NULL, buf_size, LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_user_data(disp, panel);
    lv_display_set_color_format(disp, LV_COLOR_FORMAT_RGB565);
    lv_display_set_flush_cb(disp, lvgl_flush_cb);

    const esp_timer_create_args_t tick_args = {
        .callback = &lvgl_tick_cb,
        .name = "lvgl_tick",
    };
    esp_timer_handle_t tick = NULL;
    ESP_ERROR_CHECK(esp_timer_create(&tick_args, &tick));
    ESP_ERROR_CHECK(esp_timer_start_periodic(tick, LVGL_TICK_MS * 1000));

    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_hex(0x102040), 0);

    lv_obj_t *label = lv_label_create(scr);
    lv_label_set_text(label, "Pocket OS");
    lv_obj_set_style_text_color(label, lv_color_white(), 0);
    lv_obj_align(label, LV_ALIGN_TOP_MID, 0, 24);

    lv_obj_t *box = lv_obj_create(scr);
    lv_obj_set_size(box, 120, 80);
    lv_obj_align(box, LV_ALIGN_CENTER, 0, 20);
    lv_obj_set_style_bg_color(box, lv_color_hex(0xE04020), 0);
    lv_obj_set_style_border_width(box, 0, 0);

    lv_refr_now(disp);

    printf("HELLO READY\n");
    fflush(stdout);

    xTaskCreate(lvgl_task, "lvgl", 4096, NULL, 2, NULL);
}
