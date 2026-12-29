#include "pl2701.h"

#ifdef STANDALONE
/* Only for this existing 0711:7500 device. Give each end a stable serial
 * derived from its MAC. There are no configuration strings in SPI. */
// clang-format off
static const CODE uint8_t device[] = {
    18, 1, 0, 3, 0xef, 2, 1, 9, 0x11, 0x07, 0, 0x75, 0, 1, 0, 2, 3, 1
};
static const CODE uint8_t languages[] = {4, 3, 9, 4};
static const CODE uint8_t product[] = {
    22, 3, 'P', 0, 'L', 0, '2', 0, '7', 0, '0', 0, '1', 0, ' ', 0, 'N', 0, 'C', 0, 'M', 0
};
// clang-format on
#endif

uint8_t get_descriptor(uint8_t port) {
    uint8_t i;
    uint8_t len;
    if (setup[3] == 2 && !setup[2]) {
        for (i = 0; i < NCM_CONFIG_LEN; ++i) {
            payload[i] = ncm_config[i];
        }
        len = NCM_CONFIG_LEN;
    } else if (setup[3] == 3 && setup[2] == NCM_MAC_INDEX) {
        len = ncm_mac_string(port, XADDR(0x17e0));
#ifdef STANDALONE
    } else if (setup[3] == 1 && !setup[2]) {
        len = sizeof device;
        for (i = 0; i < len; ++i) {
            payload[i] = device[i];
        }
    } else if (setup[3] == 3 && !setup[2]) {
        len = sizeof languages;
        for (i = 0; i < len; ++i) {
            payload[i] = languages[i];
        }
    } else if (setup[3] == 3 && setup[2] == 2) {
        len = sizeof product;
        for (i = 0; i < len; ++i) {
            payload[i] = product[i];
        }
    } else if (setup[3] == 3 && setup[2] == 3) {
        len = ncm_mac_string(port, XADDR(0x17e0));
    } else if (setup[3] == 15 && !setup[2]) {
        return 254; /* PL2701 BOS in mask ROM */
#else
    } else if (setup[3] == 1 || (setup[3] == 3 && setup[2] < NCM_MAC_INDEX) || setup[3] == 15) {
        return 254; /* device, ordinary strings and BOS */
#endif
    } else {
        return NCM_STALL;
    }
    return !setup[7] && setup[6] < len ? setup[6] : len;
}
