#ifndef LIZP_BOARD_API_H
#define LIZP_BOARD_API_H

#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/zbus/zbus.h>

#define BOARD_BAUD DT_PROP(DT_CHOSEN(zephyr_console), current_speed)
extern const struct gpio_dt_spec board_pin;
ZBUS_CHAN_DECLARE(event_chan);

#endif
