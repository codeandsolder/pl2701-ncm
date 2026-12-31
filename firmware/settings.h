#ifndef PL2701_SETTINGS_H
#define PL2701_SETTINGS_H

/* Each end advertises the same limit. There is no MCU repacking. */
#ifndef NCM_NTB_BYTES
#define NCM_NTB_BYTES 15360
#endif
#ifndef NCM_SEGMENT
#define NCM_SEGMENT 8192
#endif

/* Size the frame limit for the intended host MTU. Linux can queue a
 * leftover frame if it hits the byte limit before the datagram limit.
 * NTB16 needs 12 bytes for NTH, 8 for NDP and 4 for the final null entry.
 * Each frame uses a 4-byte entry, 2 bytes before the Ethernet header and
 * 14 for the header. Only preceding frames need rounding. Linux also
 * checks for a full alignment unit when first allocating the NDP. */
#define NCM_MIN_NTB(segment, frames) (24 + 4 * (frames) + 4 + 2 + (segment))
#define NCM_FRAME_PAD(mtu) ((4 - (mtu) % 4) % 4)
#define NCM_FRAMES_FITTING(bytes, mtu)                                                             \
    ((bytes) < NCM_MIN_NTB((mtu) + 14, 1)                                                          \
         ? 0                                                                                       \
         : ((bytes) - 24 + NCM_FRAME_PAD(mtu)) / (4 + 2 + 14 + (mtu) + NCM_FRAME_PAD(mtu)))
#ifndef NCM_TARGET_MTU
#define NCM_TARGET_MTU 1500
#endif
#if NCM_TARGET_MTU < 1280 || NCM_TARGET_MTU + 14 > NCM_SEGMENT
#error Target MTU outside the supported IP and Ethernet limits
#endif
#ifndef NCM_FRAMES
#if NCM_FRAMES_FITTING(NCM_NTB_BYTES, NCM_TARGET_MTU) > 40
#define NCM_FRAMES 40
#else
#define NCM_FRAMES NCM_FRAMES_FITTING(NCM_NTB_BYTES, NCM_TARGET_MTU)
#endif
#endif

#ifndef PL_PRIMARY_KIB
#define PL_PRIMARY_KIB 8
#endif

#if NCM_FRAMES < 1 || NCM_FRAMES > 40 || NCM_SEGMENT < 1514 || NCM_SEGMENT > 8192
#error Invalid NCM datagram limits
#endif
#if NCM_NTB_BYTES > 65535 || NCM_NTB_BYTES < 2048 ||                                               \
    NCM_NTB_BYTES < NCM_MIN_NTB(NCM_SEGMENT, NCM_FRAMES)
#error NTB must fit a complete datagram, header, NDP, terminator and alignment
#endif
#if PL_PRIMARY_KIB != 8 && PL_PRIMARY_KIB != 4
#error Unsupported primary FIFO size
#endif

#endif
