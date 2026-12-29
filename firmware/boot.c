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
