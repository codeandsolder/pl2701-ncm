#include "ncm.h"

/* Return a speed or carrier notification. Adapter must serialize the two
 * halves of SPEED_CHANGE on the existing eight-byte interrupt endpoint. */
uint8_t ncm_notification(uint8_t speed) {
    static const CODE uint8_t change[] = {
        0xa1, 0x2a, 0, 0, 0, 0, 8, 0,
        0, 0xf9, 0x02, 0x95,  /* nominal 2,500,000,000 bps down */
        0, 0xf9, 0x02, 0x95   /* up */
    };
    uint8_t i;
    for (i = 0; i < sizeof change; i++)
        payload[i] = change[i];
    if (speed)
        return sizeof change;
    payload[1] = payload[6] = 0;
    payload[2] = ncm_link();
    return 8;
}
