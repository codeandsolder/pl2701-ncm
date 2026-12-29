/* Eight-byte interrupt IN 81, physical slot 11 on both controllers.
 * Bounded local DMA adapted from the observed ECBB register sequence.
 * The bulk path is independent of this engine. */
#include "pl2701.h"

uint8_t send_irq(uint8_t port) {
    volatile XDATA uint8_t *slot = (volatile XDATA uint8_t *)(port ? 0xfe88 : 0xfc88);
    volatile XDATA uint8_t *src = (volatile XDATA uint8_t *)(port ? 0x1400 : 0x1000);
    uint8_t i;
    if (slot[6] || REG(0xfd53) || slot[1])
        return 0;
    for (i = 0; i < 8; ++i)
        src[i] = payload[i];
    REG(0xfd50) = port ? 0x50 : 0x40;
    slot[1] = 4;
    REG(0xfd51) = 8;
    REG(0xfd52) = 0;
    REG(0xfd43) = 3;
    REG(0xfd54) = 1;
    REG(0xfd53) = port ? 1 : 5;
    i = 255;
    while (!(REG(0xfd54) & 1) && --i) {}
    REG(0xfd54) = 1;
    REG(0xfd53) = 0;
    slot[1] = 0;
    if (!i) {
        REG(0x17ec)++;
        return 0;
    }
    REG(0x17e8 + port)++;
    return 1;
}
