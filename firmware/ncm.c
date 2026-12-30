#include "ncm.h"

#define LE16(n) ((n) & 255), ((n) >> 8)

/* SuperSpeed only. Keep the existing notification and primary FIFO addresses.
 * String 4 must be a distinct 12-digit Ethernet address on each end. */
// clang-format off
const CODE uint8_t ncm_config[NCM_CONFIG_LEN] = {
    9, 2, NCM_CONFIG_LEN, 0, 2, 1, 0, 0x80, 12,
    8, 11, 0, 2, 2, 0x0d, 0, 0,             /* IAD */
    9, 4, 0, 0, 1, 2, 0x0d, 0, 0,           /* control */
    5, 0x24, 0, 0x20, 1,                    /* CDC 1.20 */
    5, 0x24, 6, 0, 1,                       /* union */
    13, 0x24, 0x0f, NCM_MAC_INDEX, 0, 0, 0, 0, LE16(NCM_SEGMENT), 0, 0, 0,
    6, 0x24, 0x1a, 0, 1, 0,                 /* NCM 1.0, no optional controls */
    7, 5, 0x81, 3, 16, 0, 6,
    6, 0x30, 0, 0, 16, 0,
    9, 4, 1, 0, 0, 0x0a, 0, 1, 0,           /* data disabled */
    9, 4, 1, 1, 2, 0x0a, 0, 1, 0,           /* data enabled */
    7, 5, 0x08, 2, 0, 4, 0,
    6, 0x30, 0, 0, 0, 0,
    7, 5, 0x89, 2, 0, 4, 0,
    6, 0x30, 0, 0, 0, 0
};

/* Fixed symmetric NTB16 profile. Each host transmits exactly what
 * the other receives. No room to repack NTBs inside the MCU. */
const CODE uint8_t params[] = {
    28, 0, 1, 0,
    LE16(NCM_NTB_BYTES), 0, 0, 4, 0, 0, 0, 4, 0, 0, 0,
    LE16(NCM_NTB_BYTES), 0, 0, 4, 0, 0, 0, 4, 0, NCM_FRAMES, 0
};

// clang-format on
#ifdef PL2701
__xdata __at(0x0100) uint8_t setup[8];
#else
XDATA uint8_t setup[8];
#endif
XDATA uint8_t payload[NCM_CONFIG_LEN];
static XDATA uint8_t alt[2];
XDATA uint8_t ncm_activated;

/* Call on disconnect, reset or configuration change, including at startup. */
void ncm_reset(uint8_t port) {
    if (port < 2) {
        alt[port] = 0;
    }
}

uint8_t ncm_link(void) {
    return alt[0] & alt[1];
}

uint8_t ncm_reply_length(uint8_t available) {
    uint8_t requested = setup[6];
    return setup[7] == 0 && requested < available ? requested : available;
}

uint8_t ncm_control(uint8_t port, uint8_t out_len) {
    uint8_t i;
    if (port > 1 || setup[5] || setup[3]) {
        return NCM_STALL;
    }

    /* Standard GET/SET_INTERFACE. Hardware endpoint enable and flush are
     * the adapter's responsibility. The control interface has only alt 0. */
    if (setup[0] == 0x81 || setup[0] == 0x01) {
        if (out_len || setup[4] > 1 || setup[7]) {
            return NCM_STALL;
        }
        if (setup[0] == 0x81 && setup[1] == 10 && !setup[2] && setup[6] == 1) {
            payload[0] = setup[4] ? alt[port] : 0;
            return 1;
        }
        if (setup[0] == 0x01 && setup[1] == 11 && !setup[6] && setup[2] <= setup[4]) {
            if (setup[4]) {
                alt[port] = setup[2];
                /* An entire close/open sequence can occur between polls. */
                ncm_activated = setup[2];
            }
            return 0;
        }
        return NCM_STALL;
    }

    if (setup[4] || setup[2]) {
        return NCM_STALL;
    }
    if (setup[0] == 0xa1 && !out_len) {
        switch (setup[1]) {
        case 0x80: /* GET_NTB_PARAMETERS */
            for (i = 0; i < sizeof params; i++) {
                payload[i] = params[i];
            }
            return ncm_reply_length(sizeof params);
        case 0x83: /* GET_NTB_FORMAT */
            payload[0] = payload[1] = 0;
            return ncm_reply_length(2);
        case 0x85: /* GET_NTB_INPUT_SIZE */
            for (i = 0; i < 4; i++) {
                payload[i] = params[i + 4];
            }
            return ncm_reply_length(4);
        }
    }
    if (setup[0] == 0x21 && !setup[7]) {
        if (setup[1] == 0x84 && !out_len && !setup[6]) { /* SET_NTB_FORMAT, NTB16 */
            return 0;
        }
        if (setup[1] == 0x86 && out_len == 4 && setup[6] == 4) {
            for (i = 0; i < 4; i++) {
                if (payload[i] != params[i + 4]) {
                    return NCM_STALL;
                }
            }
            return 0;
        }
    }
    return NCM_STALL;
}

/* The adapter supplies a stable per-cable seed, separate from payload[].
 * Use a locally administered unicast pair, differing in the last bit. */
uint8_t ncm_mac_string(uint8_t port, const XDATA uint8_t *base) {
    static const CODE uint8_t hex[] = "0123456789ABCDEF";
    uint8_t i, b;
    if (port > 1) {
        return NCM_STALL;
    }
    payload[0] = 26;
    payload[1] = 3;
    for (i = 0; i < 6; i++) {
        b = base[i];
        if (!i) {
            b = (b & 0xfc) | 2;
        }
        if (i == 5) {
            b = (b & 0xfe) | port;
        }
        payload[2 + 4 * i] = hex[b >> 4];
        payload[3 + 4 * i] = 0;
        payload[4 + 4 * i] = hex[b & 15];
        payload[5 + 4 * i] = 0;
    }
    return 26;
}
