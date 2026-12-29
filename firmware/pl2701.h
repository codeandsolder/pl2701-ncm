#ifndef PL2701_ADAPTER_H
#define PL2701_ADAPTER_H

#include "ncm.h"
#define REG(a) (*(volatile XDATA uint8_t *)(a))

void load_region(void);
uint8_t get_descriptor(uint8_t port);
uint8_t handle_setup(uint8_t port);
void bus_event(uint8_t event);
void poll_link(void);
uint8_t send_irq(uint8_t port);

#endif
