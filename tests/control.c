#include "ncm.h"
#ifndef __SDCC_mcs51
#include <stdio.h>
#endif

#define CHECK(expr)                                                                                \
    do {                                                                                           \
        if (!(expr))                                                                               \
            return __LINE__;                                                                       \
    } while (0)
static XDATA uint8_t seed[6];

_Static_assert(NCM_FRAMES_FITTING(15360, 1500) == 10, "standard MTU");
_Static_assert(NCM_FRAMES_FITTING(15360, 3750) == 4, "four jumbo frames");
_Static_assert(NCM_FRAMES_FITTING(15360, 7500) == 2, "two jumbo frames");
_Static_assert(NCM_FRAMES_FITTING(15360, 1512) == 10 && NCM_FRAMES_FITTING(15360, 1513) == 9,
               "15 KiB with ten frames");
_Static_assert(NCM_FRAMES_FITTING(15360, 3812) == 4 && NCM_FRAMES_FITTING(15360, 3813) == 3,
               "15 KiB with four frames");
_Static_assert(NCM_FRAMES_FITTING(15360, 7648) == 2 && NCM_FRAMES_FITTING(15360, 7649) == 1,
               "15 KiB with two frames");
_Static_assert(NCM_FRAMES_FITTING(61440L, 1500) == 40 && NCM_FRAMES_FITTING(61440L, 8178) == 7,
               "60 KiB limits");
_Static_assert(NCM_FRAMES_FITTING(8225, 8178) == 0 && NCM_FRAMES_FITTING(8226, 8178) == 1,
               "initial NDP reservation");
_Static_assert(NCM_FRAMES_FITTING(3068, 1501) == 1 && NCM_FRAMES_FITTING(3069, 1501) == 2,
               "no trailing alignment required");

#ifndef __SDCC_mcs51
/* Follow cdc_ncm_align_tail one packet at a time. Linux rounds the current
 * length up to the modulus, then adds the remainder even on odd MTUs. */
static unsigned block_size(unsigned frames, unsigned mtu) {
    unsigned length = 12 + 8 + 4 * (frames + 1);
    for (unsigned i = 0; i < frames; i++) {
        while (length % 4) {
            length++;
        }
        length += 2 + 14 + mtu;
    }
    return length + (frames == 1 ? 4 : 0);
}
#endif

static void request(uint8_t type, uint8_t code, uint8_t val, uint8_t iface, uint8_t len) {
    setup[0] = type;
    setup[1] = code;
    setup[2] = val;
    setup[3] = 0;
    setup[4] = iface;
    setup[5] = 0;
    setup[6] = len;
    setup[7] = 0;
}

static int check(void) {
    uint8_t offset = 0, interfaces = 0, endpoints = 0, functions = 0, i;
    const CODE uint8_t *d;
#ifndef __SDCC_mcs51
    for (unsigned mtu = 1280; mtu <= 8178; mtu++) {
        for (unsigned frames = 1; frames <= 40; frames++) {
            unsigned size = block_size(frames, mtu);
            if (size > 65535) {
                break;
            }
            CHECK(NCM_FRAMES_FITTING(size, mtu) == frames);
            CHECK(NCM_FRAMES_FITTING(size - 1, mtu) == frames - 1);
        }
    }
#endif
    CHECK(ncm_config[0] == 9 && ncm_config[1] == 2 && ncm_config[2] == NCM_CONFIG_LEN &&
          !ncm_config[3] && ncm_config[4] == 2 && ncm_config[5] == 1);
    while (offset < NCM_CONFIG_LEN) {
        d = &ncm_config[offset];
        CHECK(d[0] >= 2 && d[0] <= NCM_CONFIG_LEN - offset);
        /* Verify grouping, interface settings and class descriptors, as
         * checked by composite and class drivers before opening the pipes. */
        if (offset == 9) {
            CHECK(d[0] == 8 && d[1] == 11 && !d[2] && d[3] == 2 && d[4] == 2 && d[5] == 13 &&
                  !d[6]);
        }
        if (d[1] == 0x24) {
            CHECK(interfaces == 1 && d[0] >= 3);
            switch (functions++) {
            case 0:
                CHECK(d[0] == 5 && !d[2] && d[3] == 0x20 && d[4] == 1);
                break;
            case 1:
                CHECK(d[0] == 5 && d[2] == 6 && !d[3] && d[4] == 1);
                break;
            case 2:
                CHECK(d[0] == 13 && d[2] == 15 && d[3] == NCM_MAC_INDEX);
                CHECK(d[8] == (NCM_SEGMENT & 255) && d[9] == (NCM_SEGMENT >> 8));
                break;
            case 3:
                CHECK(d[0] == 6 && d[2] == 0x1a && !d[3] && d[4] == 1 && !d[5]);
                break;
            default:
                CHECK(0);
            }
        }
        if (d[1] == 4) {
            CHECK(d[0] == 9 && interfaces < 3);
            if (!interfaces) {
                CHECK(!d[2] && !d[3] && d[4] == 1 && d[5] == 2 && d[6] == 13);
            } else {
                CHECK(d[2] == 1 && d[3] == interfaces - 1 && d[4] == 2 * d[3]);
                CHECK(d[5] == 10 && d[7] == 1);
            }
            interfaces++;
        }
        if (d[1] == 5) {
            CHECK(NCM_CONFIG_LEN - offset >= 13);
            CHECK(d[0] == 7 && d[7] == 6 && d[8] == 0x30 && !d[9] && !d[10]);
            CHECK(d[11] == (endpoints ? 0 : 16) && !d[12]);
            CHECK(interfaces == (endpoints ? 3 : 1));
            CHECK(d[2] == (endpoints == 0 ? 0x81 : endpoints == 1 ? 8 : 0x89));
            CHECK(endpoints ? (d[3] == 2 && !d[4] && d[5] == 4) : (d[3] == 3 && d[4] == 16));
            endpoints++;
        }
        offset += d[0];
    }
    CHECK(offset == NCM_CONFIG_LEN && interfaces == 3 && endpoints == 3 && functions == 4);
    request(0xa1, 0x80, 0, 0, 28);
    CHECK(ncm_control(0, 0) == 28 && payload[0] == 28 && payload[2] == 1);
    CHECK(payload[4] == (NCM_NTB_BYTES & 255) && payload[5] == (NCM_NTB_BYTES >> 8) &&
          payload[26] == NCM_FRAMES);
    for (i = 0; i < 10; i++) {
        CHECK(payload[4 + i] == payload[16 + i]);
    }
    setup[6] = 8;
    CHECK(ncm_control(1, 0) == 8);
    setup[7] = 1;
    CHECK(ncm_control(1, 0) == 28);
    setup[5] = 1;
    CHECK(ncm_control(1, 0) == NCM_STALL);
    request(0xa1, 0x83, 0, 0, 2);
    CHECK(ncm_control(0, 0) == 2 && !payload[0] && !payload[1]);
    request(0x21, 0x84, 0, 0, 0);
    CHECK(ncm_control(0, 0) == 0);
    setup[2] = 1;
    CHECK(ncm_control(0, 0) == NCM_STALL);
    request(0xa1, 0x85, 0, 0, 4);
    CHECK(ncm_control(1, 0) == 4 && payload[1] == (NCM_NTB_BYTES >> 8));
    request(0x21, 0x86, 0, 0, 4);
    CHECK(ncm_control(0, 4) == 0 && ncm_control(0, 3) == NCM_STALL);
    payload[1] ^= 32;
    CHECK(ncm_control(0, 4) == NCM_STALL);
    request(0x21, 0xff, 0, 0, 0);
    CHECK(ncm_control(0, 0) == NCM_STALL);
    ncm_reset(0);
    ncm_reset(1);
    CHECK(!ncm_link());
    request(1, 11, 1, 1, 0);
    CHECK(ncm_control(2, 0) == NCM_STALL);
    CHECK(ncm_control(0, 0) == 0 && !ncm_link());
    CHECK(ncm_control(1, 0) == 0 && ncm_link());
    CHECK(ncm_notification(1) == 16 && payload[1] == 0x2a && payload[6] == 8);
    CHECK(ncm_notification(0) == 8 && !payload[1] && payload[2] && !payload[6]);
    setup[2] = 2;
    CHECK(ncm_control(1, 0) == NCM_STALL && ncm_link());
    ncm_reset(0);
    CHECK(ncm_notification(0) == 8 && !payload[2]);
    request(0x81, 10, 0, 1, 1);
    CHECK(ncm_control(1, 0) == 1 && payload[0] == 1);
    CHECK(ncm_control(0, 0) == 1 && payload[0] == 0);
    for (i = 0; i < 6; i++) {
        seed[i] = 0xff;
    }
    CHECK(ncm_mac_string(0, seed) == 26 && payload[2] == 'F' && payload[4] == 'E' &&
          payload[24] == 'E');
    CHECK(ncm_mac_string(1, seed) == 26 && payload[24] == 'F');
    for (i = 3; i < 26; i += 2) {
        CHECK(!payload[i]);
    }
    return 0;
}

#ifdef __SDCC_mcs51
static volatile __xdata __at(0xfffe) uint8_t test_result;
#endif

int main(void) {
    int result = check();
#ifdef __SDCC_mcs51
    test_result = result ? 1 : 0xa5;
#else
    if (result) {
        fprintf(stderr, "failed at line %d\n", result);
    } else {
        puts("descriptor, control, link and MAC checks passed");
    }
#endif
    return result;
}
