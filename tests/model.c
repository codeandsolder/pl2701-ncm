/* XDATA backing for native adapter tests. */
#include "pl2701.h"

uint8_t xram[65536];
volatile uint8_t pcon, interrupts;
uint8_t dma_ready = 1;

#ifdef STANDALONE
volatile uint8_t events[2];
uint8_t controller;
void model_reset_controller(void);

void model_reset_controller(void) {
    events[controller] = 0;
}
#endif

volatile uint8_t *register_address(int addr) {
    if (addr == 0xfd54 && xram[0xfd53]) {
        xram[0xfd54] = dma_ready;
    }
    return &xram[addr];
}
