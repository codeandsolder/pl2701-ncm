/* PL2701 42f0 serializes the two EP0 paths and gathers OUT data first. */
#include "pl2701.h"

enum { ROM_REQUEST = 254 };

uint8_t handle_setup(uint8_t port) {
    uint8_t i;
    if (setup[0] == 0x80 && setup[1] == 6) {
        return get_descriptor(port);
    }
#ifndef STANDALONE
    if (setup[0] == 0xc0) {
        return readback();
    }
#endif
    if (setup[0] == 0x21 || setup[0] == 0xa1 || (setup[0] == 1 && setup[1] == 11) ||
        (setup[0] == 0x81 && setup[1] == 10)) {
        uint8_t out_len = 0;
        if (setup[0] == 0x21 && setup[6]) {
            if (setup[6] != 4 || setup[7]) {
                return NCM_STALL;
            }
            for (i = 0; i < 4; ++i) {
                payload[i] = REG((port ? 0x0267 : 0x0168) + i);
            }
            out_len = 4;
        }
        return ncm_control(port, out_len);
    }
    if (setup[0] == 0 && setup[1] == 9) {
        bus_event(port ? 9 : 2);
    }
    /* Never delegate legacy interface descriptors, class or vendor commands.
     * The private lab channel is intercepted by the V9b shim before entry. */
    if ((setup[0] & 0x60) || setup[1] == 6) {
        return NCM_STALL;
    }
    return ROM_REQUEST;
}
