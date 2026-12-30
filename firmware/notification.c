#include "ncm.h"

/* Send the whole speed notification in one interrupt transfer. */
uint8_t ncm_notification(uint8_t speed) {
    // clang-format off
    static const CODE uint8_t change[] = {
        0xa1, 0x2a, 0, 0, 0, 0, 8, 0,
        0, 0xf9, 0x02, 0x95,  /* nominal 2,500,000,000 bps down */
        0, 0xf9, 0x02, 0x95   /* up */
    };
    // clang-format on
    uint8_t i;
    for (i = 0; i < sizeof change; i++) {
        payload[i] = change[i];
    }
#ifdef STANDALONE
    if (speed == 2) {
        /* Nominal HS duplex hint of 200,000,000 bps each way. */
        payload[9] = payload[13] = 0xc2;
        payload[10] = payload[14] = 0xeb;
        payload[11] = payload[15] = 0x0b;
    }
#endif
    if (speed) {
        return sizeof change;
    }
    payload[1] = payload[6] = 0;
    payload[2] = ncm_link();
    return 8;
}
