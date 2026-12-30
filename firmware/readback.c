/* V9b lab only. A 64-byte, read-only view of each patch RAM page.
 * Restrict this operation to the existing 8 KiB patch address space. */
#include "pl2701.h"

uint8_t readback(void) {
    uint8_t i;
    const CODE uint8_t *page;
    if (setup[1] != 0xf6 || setup[2] || setup[3] || setup[4] >= 128 || setup[5] || setup[6] != 64 ||
        setup[7]) {
        return NCM_STALL;
    }
#ifdef __SDCC_mcs51
    page = (const CODE uint8_t *)(0xe000u + (uint16_t)setup[4] * 64u);
#else
    page = XADDR(0xe000u + (uint16_t)setup[4] * 64u);
#endif
    for (i = 0; i < 64; ++i) {
        payload[i] = page[i];
    }
    return 64;
}
