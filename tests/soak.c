/* Emulator only. Run after ROM startup with its timer active. No external
 * commands are sent. The test data is in simulated memory above board RAM. */
#include <stdint.h>

#ifdef __SDCC_mcs51
static volatile __data __at(0x20) uint8_t flags[4];
static volatile __xdata __at(0x1800) uint8_t rounds;
static volatile __xdata __at(0x1801) uint16_t address;
static volatile __xdata __at(0x18ff) uint8_t result;
static volatile __xdata __at(0xf000) uint8_t left[8];
static volatile __xdata __at(0xf200) uint8_t right[8];
static volatile __xdata __at(0xfc34) uint8_t left_status;
static volatile __xdata __at(0xfe34) uint8_t right_status;
static volatile __xdata __at(0x17f0) uint8_t state[3];
static volatile __xdata __at(0xfd2f) uint8_t left_group;
static volatile __xdata __at(0xff2f) uint8_t right_group;
static volatile __xdata __at(0xfc0a) uint8_t left_event;
static volatile __xdata __at(0xfe0a) uint8_t right_event;
static volatile __xdata __at(0xfc37) uint8_t left_setup;
static volatile __xdata __at(0xfe37) uint8_t right_setup;
__sfr __at(0x88) timer_control;
__sfr __at(0xa8) irq_enable;

typedef void (*callback)(void);
void soak(void);

void soak(void) {
    uint8_t i;
    const __code uint8_t *src;
    left_group = right_group = 0;
    left_event = right_event = 9;
    left_setup = right_setup = 0x80;
    timer_control |= 5;
    irq_enable |= 0x85;
    while (rounds) {
        address = 0xe000;
        do {
            left[0] = right[0] = 0xc0;
            left[1] = right[1] = 0xf7;
            left[2] = right[2] = 6;
            left[3] = right[3] = 0x7b;
            left[4] = (uint8_t)address;
            left[5] = (uint8_t)(address >> 8);
            right[4] = (uint8_t)(address ^ 0xf8);
            right[5] = (uint8_t)((address >> 8) ^ 0x1f);
            left[6] = right[6] = 8;
            left[7] = right[7] = 0;
            left_status = right_status = 0;
            /* Signal the two USB interrupts together. They share register
             * bank 1 with the timer and must return to the same main loop. */
            timer_control |= 0x0a;
            i = 20;
            while (((flags[0] & flags[1]) != 8) && --i) {
            }
            if (!i || (flags[2] & flags[3] & 0x90) != 0x90) {
                result = 4;
                return;
            }
            ((callback)0xe02e)();
            ((callback)0xe031)();
            if (left_status != 0x21 || right_status != 0x21 || state[0] || state[1] || state[2]) {
                result = 1;
                return;
            }
            src = (const __code uint8_t *)address;
            for (i = 0; i < 8; ++i) {
                if (left[i] != src[i]) {
                    result = 2;
                    return;
                }
            }
            src = (const __code uint8_t *)(address ^ 0x1ff8);
            for (i = 0; i < 8; ++i) {
                if (right[i] != src[i]) {
                    result = 3;
                    return;
                }
            }
            address += 8;
        } while (address);
        --rounds;
    }
    result = 0xa5;
}
#endif
