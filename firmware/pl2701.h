#ifndef PL2701_ADAPTER_H
#define PL2701_ADAPTER_H

#include "ncm.h"
#ifdef __SDCC_mcs51
#define XADDR(a) ((XDATA uint8_t *)(a))
#define REG(a) (*(volatile XDATA uint8_t *)(a))
#else
/* Native unit tests use the same source with an emulated XDATA space. */
extern uint8_t xram[65536];
volatile uint8_t *register_address(int addr);
#define XADDR(a) (&xram[(a)])
#define REG(a) (*register_address(a))
#endif

extern XDATA uint8_t pending[2];

#ifdef STANDALONE
/* Low bits of FC01/FE01 in the mask ROM's controller speed checks.
 * Zero also occurs on unplug, so do not claim carrier at full speed. */
enum { USB_HS = 1, USB_SS = 2 };
#define USB_SPEED(port) ((uint8_t)(REG((port) ? 0xfe01 : 0xfc01) & 3))
#endif

void load_region(void);
uint8_t readback(void);
void provision(void);
#ifdef STANDALONE
void reset_controller(void);
uint8_t wait_ep0(uint8_t port);
#endif
uint8_t get_descriptor(uint8_t port);
uint8_t handle_setup(uint8_t port);
void bus_event(uint8_t event);
void poll_link(void);
uint8_t send_irq(uint8_t port);

#endif
