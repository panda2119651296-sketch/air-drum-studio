idf_component_register(SRCS "main.c" "imu.c" "hit_detector.c" "angle_aim.c" "studio_usb.c"
                       PRIV_REQUIRES esp_driver_i2c esp_driver_gpio esp_timer esp_hw_support)
target_compile_options(${COMPONENT_LIB} PRIVATE -Wall -Wextra -Werror)
