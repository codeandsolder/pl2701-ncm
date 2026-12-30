/* ROM callback. Events 2 and 9 are the two USB controller resets. */
#include "pl2701.h"

XDATA uint8_t pending[2];

void bus_event(uint8_t event) {
    if (event == 2) {
        pending[0] = 0;
        ncm_reset(0);
    } else if (event == 9) {
        pending[1] = 0;
        ncm_reset(1);
    }
}
