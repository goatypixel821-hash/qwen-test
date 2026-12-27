/*
 * qemu-hello: smallest LVGL fixture for the ESP32-S3 QEMU virtual panel.
 * Builds the screen first, forces one refresh, then prints HELLO READY
 * and READY. A UART0 reader accepts ping and tap. The LVGL task starts
 * only after the first frame, so two tasks never touch LVGL at once
 * during startup.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_timer.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_qemu_rgb.h"
#include "esp_heap_caps.h"
#include "driver/uart.h"
#include "lvgl.h"

#define LCD_H_RES 240
#define LCD_V_RES 320
#define DRAW_BUF_LINES 20
#define LVGL_TICK_MS 2
#define UART_PORT UART_NUM_0
#define UART_BUF 1024
#define TAP_PRESS_READS 3
#define BUTTON_X 120
#define BUTTON_Y 280

static lv_obj_t *s_button;
static lv_point_t s_tap_pt;
static int s_press_reads_left;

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

static void pointer_read_cb(lv_indev_t *indev, lv_indev_data_t *data)
{
    (void)indev;
    data->point = s_tap_pt;
    if (s_press_reads_left > 0) {
        data->state = LV_INDEV_STATE_PRESSED;
        s_press_reads_left--;
    } else {
        data->state = LV_INDEV_STATE_RELEASED;
    }
}

static void disable_button_motion(lv_obj_t *btn)
{
    lv_style_selector_t states[] = {
        0,
        LV_STATE_PRESSED,
        LV_STATE_CHECKED,
        LV_STATE_PRESSED | LV_STATE_CHECKED,
        LV_STATE_FOCUSED,
        LV_STATE_FOCUS_KEY,
    };
    for (size_t i = 0; i < sizeof(states) / sizeof(states[0]); i++) {
        lv_obj_set_style_anim_duration(btn, 0, states[i]);
        lv_obj_set_style_transition(btn, NULL, states[i]);
    }
}

static void button_event_cb(lv_event_t *event)
{
    if (lv_event_get_code(event) != LV_EVENT_CLICKED) {
        return;
    }
    lv_obj_set_style_bg_color(s_button, lv_color_hex(0x2060E0), 0);
    lv_obj_set_style_bg_color(s_button, lv_color_hex(0x2060E0), LV_STATE_PRESSED);
    printf("TAPPED\n");
    fflush(stdout);
}

static void queue_tap(int x, int y)
{
    lv_lock();
    s_tap_pt.x = x;
    s_tap_pt.y = y;
    s_press_reads_left = TAP_PRESS_READS;
    lv_unlock();
}

static void handle_line(char *line)
{
    if (strcmp(line, "ping") == 0) {
        printf("OK pong\n");
        fflush(stdout);
        return;
    }
    int x = 0;
    int y = 0;
    if (sscanf(line, "tap %d %d", &x, &y) == 2) {
        queue_tap(x, y);
        printf("OK tap %d %d\n", x, y);
        fflush(stdout);
        return;
    }
    printf("ERR unknown\n");
    fflush(stdout);
}

static void uart_reader_task(void *arg)
{
    (void)arg;
    uart_config_t cfg = {
        .baud_rate = 115200,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    ESP_ERROR_CHECK(uart_driver_install(UART_PORT, UART_BUF * 2, 0, 0, NULL, 0));
    ESP_ERROR_CHECK(uart_param_config(UART_PORT, &cfg));

    char line[64];
    size_t used = 0;
    uint8_t byte = 0;
    while (1) {
        int n = uart_read_bytes(UART_PORT, &byte, 1, pdMS_TO_TICKS(50));
        if (n <= 0) {
            continue;
        }
        if (byte == '\r') {
            continue;
        }
        if (byte == '\n') {
            line[used] = '\0';
            if (used > 0) {
                handle_line(line);
            }
            used = 0;
            continue;
        }
        if (used + 1 < sizeof(line)) {
            line[used++] = (char)byte;
        } else {
            used = 0;
            printf("ERR unknown\n");
            fflush(stdout);
        }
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

    s_button = lv_button_create(scr);
    lv_obj_set_size(s_button, 80, 36);
    lv_obj_align(s_button, LV_ALIGN_TOP_MID, 0, BUTTON_Y - 18);
    lv_obj_set_style_bg_color(s_button, lv_color_hex(0x20A040), 0);
    lv_obj_set_style_bg_color(s_button, lv_color_hex(0x20A040), LV_STATE_PRESSED);
    lv_obj_set_style_border_width(s_button, 0, 0);
    disable_button_motion(s_button);
    lv_obj_add_event_cb(s_button, button_event_cb, LV_EVENT_CLICKED, NULL);

    lv_indev_t *indev = lv_indev_create();
    lv_indev_set_type(indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(indev, pointer_read_cb);
    lv_indev_set_display(indev, disp);

    lv_refr_now(disp);

    printf("HELLO READY\n");
    printf("READY\n");
    fflush(stdout);

    xTaskCreate(lvgl_task, "lvgl", 4096, NULL, 2, NULL);
    xTaskCreate(uart_reader_task, "uart_reader", 4096, NULL, 3, NULL);
}
