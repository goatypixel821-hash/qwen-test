idf_component_register(
    SRCS "main.c"
    INCLUDE_DIRS "."
    REQUIRES lvgl esp_lcd esp_lcd_qemu_rgb esp_timer esp_driver_uart
)
