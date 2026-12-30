#ifndef PL2701_NCM_H
#define PL2701_NCM_H
#include <stdint.h>
#include "settings.h"

#ifdef __SDCC_mcs51
#define XDATA __xdata
#define CODE __code
#else
#define XDATA
#define CODE
#endif

enum { NCM_CONFIG_LEN = 112, NCM_STALL = 255, NCM_MAC_INDEX = 4 };
extern const CODE uint8_t ncm_config[NCM_CONFIG_LEN];

/* Serialized EP0 scratch, shared between both ports. The USB adapter supplies
 * the setup packet plus actual OUT bytes and consumes the reply before reuse.
 * Return byte count, zero for ACK or NCM_STALL. */
#ifdef PL2701
extern __xdata __at(0x0100) uint8_t setup[8];
#else
extern XDATA uint8_t setup[8];
#endif
extern XDATA uint8_t payload[NCM_CONFIG_LEN];
extern XDATA uint8_t ncm_activated;
uint8_t ncm_reply_length(uint8_t available);
uint8_t ncm_control(uint8_t port, uint8_t out_len);
void ncm_reset(uint8_t port);
uint8_t ncm_link(void);
uint8_t ncm_mac_string(uint8_t port, const XDATA uint8_t *base);
uint8_t ncm_notification(uint8_t speed);

#endif
