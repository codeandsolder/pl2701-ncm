#include "pl2701.h"

#ifdef STANDALONE
/* Only for this existing 0711:7500 device. Give each end a stable serial
 * derived from its MAC. There are no configuration strings in SPI. */
// clang-format off
static const CODE uint8_t device[] = {
    18, 1, 0, 3, 0xef, 2, 1, 9, 0x11, 0x07, 0, 0x75, 0, 1, 0, 2, 3, 1
};
static const CODE uint8_t languages[] = {4, 3, 9, 4};
static const CODE uint8_t qualifier[] = {10, 6, 0, 2, 0xef, 2, 1, 64, 1, 0};
static const CODE uint8_t product[] = {
    22, 3, 'P', 0, 'L', 0, '2', 0, '7', 0, '0', 0, '1', 0, ' ', 0, 'N', 0, 'C', 0, 'M', 0
};
// clang-format on

/* Preserve the same interfaces at USB 2 speeds. Omit the SuperSpeed
 * companions. OTHER_SPEED_CONFIGURATION describes the other USB 2 speed. */
static uint8_t usb2_config(uint8_t high) {
    uint8_t src = 0, dst = 0;
    while (src < NCM_CONFIG_LEN) {
        uint8_t i;
        uint8_t count = ncm_config[src];
        uint8_t kind = ncm_config[src + 1];
        if (kind != 0x30) {
            for (i = 0; i < count; ++i) {
                payload[dst + i] = ncm_config[src + i];
            }
            if (kind == 5 && payload[dst + 3] == 2) {
                payload[dst + 4] = high ? 0 : 64;
                payload[dst + 5] = high ? 2 : 0;
            } else if (kind == 0x24 && payload[dst + 2] == 0x0f) {
                /* Limit USB 2 to MTU 1500 so ten frames always fit the NTB. */
                payload[dst + 8] = 0xea;
                payload[dst + 9] = 5;
            }
            dst += count;
        }
        src += count;
    }
    payload[1] = setup[3];
    payload[2] = dst;
    payload[8] = 48; /* 96 mA in 2 mA units */
    return dst;
}

/* The 94-byte USB 2 configuration is the only multi-packet reply.
 * Like the mask ROM, write 64 bytes to the controller's FIFO window.
 * Let 7EFD send just the final packet so it never waits for a refill. */
static uint8_t usb2_send(uint8_t port, uint8_t len) {
    volatile XDATA uint8_t *fifo = XADDR(port ? 0xf200 : 0xf000);
    uint8_t i;
    if (len <= 64) {
        return len;
    }
    for (i = 0; i < 64; ++i) {
        fifo[i] = payload[i];
    }
    if (!wait_ep0(port)) {
        return NCM_STALL;
    }
    len -= 64;
    for (i = 0; i < len; ++i) {
        payload[i] = payload[64 + i];
    }
    return len;
}
#endif

uint8_t get_descriptor(uint8_t port) {
    uint8_t i;
    uint8_t len;
#ifdef STANDALONE
    uint8_t speed = USB_SPEED(port);
    if (speed > USB_SS) {
        return NCM_STALL;
    }
    if (speed <= USB_HS && !setup[2]) {
        if (setup[3] == 2 || setup[3] == 7) {
            if (setup[3] == 7) {
                speed ^= 1;
            }
            len = usb2_config(speed);
            return usb2_send(port, ncm_reply_length(len));
        }
        if (setup[3] == 6) {
            len = sizeof qualifier;
            for (i = 0; i < len; ++i) {
                payload[i] = qualifier[i];
            }
            return ncm_reply_length(len);
        }
    }
#endif
    if (setup[3] == 2 && !setup[2]) {
        /* One SuperSpeed packet. A reset can clear the ROM speed bit
         * before 7EFD checks it, sending a long reply into its USB 2
         * refill wait. Fill the FIFO here and pass only completion to
         * the ROM. No other SuperSpeed reply exceeds 64 bytes. */
        volatile XDATA uint8_t *fifo = XADDR(port ? 0xf200 : 0xf000);
        len = ncm_reply_length(NCM_CONFIG_LEN);
        for (i = 0; i < len; ++i) {
            fifo[i] = ncm_config[i];
        }
        return 0;
    } else if (setup[3] == 3 && setup[2] == NCM_MAC_INDEX) {
        len = ncm_mac_string(port, XADDR(0x17e0));
#ifdef STANDALONE
    } else if (setup[3] == 1 && !setup[2]) {
        len = sizeof device;
        for (i = 0; i < len; ++i) {
            payload[i] = device[i];
        }
        if (!(speed & USB_SS)) {
            payload[3] = 2;
            payload[7] = 64;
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
    } else if (speed == USB_SS && setup[3] == 15 && !setup[2]) {
        return 254; /* PL2701 BOS in mask ROM */
#else
    } else if (setup[3] == 1 || (setup[3] == 3 && setup[2] < NCM_MAC_INDEX) || setup[3] == 15) {
        return 254; /* device, ordinary strings and BOS */
#endif
    } else {
        return NCM_STALL;
    }
    return ncm_reply_length(len);
}
