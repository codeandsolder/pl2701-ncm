#ifndef PL2701_SETTINGS_H
#define PL2701_SETTINGS_H

/* Each end advertises the same limit. There is no MCU repacking. */
#ifndef NCM_NTB_BYTES
#define NCM_NTB_BYTES 15360
#endif
#ifndef NCM_FRAMES
/* End the block by frame count before it runs out of bytes at MTU 1500.
 * Linux can otherwise leave an extra pending frame when its USB queue stops. */
#define NCM_FRAMES 10
#endif
#ifndef NCM_SEGMENT
#define NCM_SEGMENT 8192
#endif
#ifndef PL_PRIMARY_KIB
#define PL_PRIMARY_KIB 8
#endif

#if NCM_FRAMES < 1 || NCM_FRAMES > 40 || NCM_SEGMENT < 1514 || NCM_SEGMENT > 8192
#error Invalid NCM datagram limits
#endif
#if NCM_NTB_BYTES > 65535 || NCM_NTB_BYTES < 2048 ||                                               \
    NCM_NTB_BYTES < (NCM_SEGMENT + 28 + 4 * NCM_FRAMES)
#error NTB must fit a complete datagram, header, NDP, terminator and alignment
#endif
#if PL_PRIMARY_KIB != 8 && PL_PRIMARY_KIB != 4
#error Unsupported primary FIFO size
#endif

#endif
