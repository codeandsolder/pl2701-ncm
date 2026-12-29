/* Standalone link for resource accounting only. Never load onto hardware. */
#include "ncm.h"
void main(void) {
    ncm_reset(0);
    ncm_reset(1);
    for (;;) {
    }
}
