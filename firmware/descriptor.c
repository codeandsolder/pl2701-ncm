#include "pl2701.h"

uint8_t get_descriptor(uint8_t port) {
    uint8_t i;
    uint8_t len;
        if (setup[3] == 2 && !setup[2]) {
            for (i = 0; i < NCM_CONFIG_LEN; ++i)
                payload[i] = ncm_config[i];
            len = NCM_CONFIG_LEN;
        } else if (setup[3] == 3 && setup[2] == NCM_MAC_INDEX) {
            len = ncm_mac_string(port, (const XDATA uint8_t *)0x17e0);
        } else if (setup[3] == 1 || (setup[3] == 3 && setup[2] < NCM_MAC_INDEX) ||
                   setup[3] == 15) {
            return 254; /* device, ordinary strings and BOS */
        } else {
            return NCM_STALL;
        }
        return !setup[7] && setup[6] < len ? setup[6] : len;
}
