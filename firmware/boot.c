/* Optional boot entry, run after the ROM has zeroed XDATA. The RAM
 * installer supplies the same bytes from the host without calling this. */
#include "pl2701.h"

void provision(void) {
#ifdef __SDCC_mcs51
    const CODE uint8_t *seed = (const CODE uint8_t *)0xfff4;
#else
    const uint8_t *seed = XADDR(0xfff4);
#endif
    uint8_t i;
    for (i = 0; i < 6; ++i) {
        REG(0x17e0 + i) = seed[i];
    }
}

#ifdef STANDALONE
/* The USB ISR sets bit 1 in its event byte, then calls ROM 45DC with
 * R6:R7 selecting the controller. 45DC clears the whole event byte.
 * Preserve just the two reset flags. Discard stale EP0 events. The volatile
 * scratch is private to this ISR and leaves the incoming registers intact. */
#ifdef __SDCC_mcs51
static volatile __data __at(0x20) uint8_t events[2];
#define RESET_CONTROLLER() ((void (*)(void))0x45dc)()
#else
extern volatile uint8_t events[2];
void model_reset_controller(void);
#define RESET_CONTROLLER() model_reset_controller()
#endif

void reset_controller(void) {
    static volatile XDATA uint8_t left, right;
    left = events[0] & 2;
    right = events[1] & 2;
    RESET_CONTROLLER();
    events[0] |= left;
    events[1] |= right;
}
#endif
