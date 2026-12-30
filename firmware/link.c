/* Called from the main loop, never in an interrupt. */
#include "pl2701.h"

static XDATA uint8_t up;

#ifdef STANDALONE
static uint8_t matched_speed(void) {
    uint8_t a = USB_SPEED(0);
    uint8_t b = USB_SPEED(1);
    if (a != USB_SS && a != USB_HS) {
        bus_event(2);
    }
    if (b != USB_SS && b != USB_HS) {
        bus_event(9);
    }
    /* A 512-byte packet from an HS sender would terminate a SuperSpeed
     * receive transfer in the middle of the NTB. */
    return a == b ? a : 0;
}
#endif

void poll_link(void) {
    uint8_t port;
    uint8_t now;
#ifdef STANDALONE
    uint8_t speed = matched_speed();
    now = speed ? ncm_link() : 0;
#else
    /* A powered but disconnected end has link state 0, without a bus
     * reset event until the next enumeration. Only 2 is SuperSpeed. */
    if ((REG(0xfc01) & 3) != 2) {
        bus_event(2);
    }
    if ((REG(0xfe01) & 3) != 2) {
        bus_event(9);
    }
    now = ncm_link();
#endif
    if (up != now || (now && ncm_activated)) {
        ncm_activated = 0;
        /* Leave no partial transfer for the next peer. Repartition before
         * announcing carrier. FD30 commands self-clear on this silicon. */
        if (now) {
            REG(0xfd31) = 8 - PL_PRIMARY_KIB;
        }
        REG(0xfd30) = 5;
        REG(0xfd30) = 10;
        up = now;
        REG(0x17ea) = now;
        pending[0] = pending[1] = now ? 2 : 1;
    }
    for (port = 0; port < 2; ++port) {
        uint8_t step = pending[port];
        if (!step) {
            continue;
        }
#ifdef STANDALONE
        if (step == 2) {
            ncm_notification(speed == USB_HS ? 2 : 1);
        } else {
            ncm_notification(0);
            payload[2] = now;
        }
#else
        ncm_notification(step >> 1);
#endif
        if (send_irq(port)) {
            pending[port] = step - 1;
        }
    }
}
