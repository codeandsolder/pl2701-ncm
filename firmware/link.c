/* Called from the main loop, never in an interrupt. */
#include "pl2701.h"

static XDATA uint8_t pending[2], up;

void bus_event(uint8_t event) {
    uint8_t port;
    if (event != 2 && event != 9)
        return;
    port = (event == 9);
    ncm_reset(port);
    pending[port] = 0;
}

void poll_link(void) {
    uint8_t port, i;
    uint8_t now;
    /* A powered but disconnected end has link state 0, without a bus
     * reset event until the next enumeration. Only 2 is SuperSpeed. */
    if ((REG(0xfc01) & 3) != 2)
        bus_event(2);
    if ((REG(0xfe01) & 3) != 2)
        bus_event(9);
    now = ncm_link();
    if (up != now) {
        /* Leave no partial transfer for the next peer. Repartition before
         * announcing carrier. FD30 commands self-clear on this silicon. */
        if (now)
            REG(0xfd31) = 8 - PL_PRIMARY_KIB;
        REG(0xfd30) = 5;
        REG(0xfd30) = 10;
        up = now;
        REG(0x17ea) = now;
        pending[0] = pending[1] = now ? 3 : 1;
    }
    for (port = 0; port < 2; ++port) {
        uint8_t step = pending[port];
        if (!step)
            continue;
        ncm_notification(step >> 1);
        if (step == 2)
            for (i = 0; i < 8; ++i)
                payload[i] = payload[i+8];
        if (send_irq(port))
            pending[port] = step - 1;
    }
}
