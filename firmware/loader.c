/* V9b lab extension. Only called by the resident main loop with bank 0.
 * V9b's epilogue restores IE, PSW, ACC and DPTR. ROM 42f0 owns R0..R7.
 * All writes are to patch RAM. The caller verifies the exact preimage,
 * staged data and complete CODE readback before enabling any new hook. */
#include "ncm.h"
#include "pl2701.h"

#ifdef __SDCC_mcs51
__sfr __at(0x87) pcon;
__sbit __at(0xaf) interrupts;
#else
extern volatile uint8_t pcon, interrupts;
#endif
static const CODE struct region {
    uint16_t start;
    uint8_t size;
} regions[] = {
#define REGION(name, start, end) {start, (end) - (start)},
#include "regions.def"
#undef REGION
};

void load_region(void) {
    uint8_t id = REG(0x17ef);
    uint8_t saved, count, i;
    volatile XDATA uint8_t *dst;
    if (REG(0x17f0) != 0xc1 || id >= sizeof(regions) / sizeof(regions[0])) {
        REG(0x17f0) = 0xd3;
        return;
    }
    count = regions[id].size;
    dst = XADDR(regions[id].start);
    interrupts = 0;
    saved = pcon;
    pcon = saved | 0x10;
    for (i = 0; i < count; ++i) {
        dst[i] = REG(0x1600 + i);
    }
    pcon = saved;
    REG(0x17f0) = 0xd1;
}
