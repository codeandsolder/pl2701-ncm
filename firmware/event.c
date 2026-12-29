/* ROM callback. Events 2 and 9 are the two USB controller resets. */
#include "pl2701.h"

XDATA uint8_t pending[2];

void bus_event(uint8_t event) {
    uint8_t port;
    if (event != 2 && event != 9) {
        return;
    }
    port = (event == 9);
    ncm_reset(port);
    pending[port] = 0;
}
