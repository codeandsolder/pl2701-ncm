/* Local two-ended V9b fixture only. No driver detach or firmware changes. */
#define _POSIX_C_SOURCE 200809L
#include "fixture.h"
#include <pthread.h>
#include <stdbool.h>

enum { NTB = 16384, TIMEOUT = 1500, REPEATS = 32 };
struct sample {
    int size;
    bool zlp;
};
static const struct sample samples[] = {{90, 0},   {1023, 0},  {1025, 0}, {1536, 0}, {4097, 0},
                                        {8193, 0}, {16383, 0}, {NTB, 0},  {NTB, 0},  {1024, 1},
                                        {2048, 1}, {8192, 1},  {91, 0}};
enum { CASES = sizeof(samples) / sizeof(*samples) };
static unsigned char tx[CASES * REPEATS][NTB];

static void le16(unsigned char *p, int v) {
    if (v < 0 || v > UINT16_MAX) {
        abort();
    }
    p[0] = (uint8_t)(v & 255);
    p[1] = (uint8_t)(v >> 8);
}

/* NTH16 and one NDP16, no CRC. Align the payload after the Ethernet header. */
static void fill(unsigned char *b, int size, int seq) {
    int frames = (size + 1499) / 1500;
    int pos = 24 + 4 * frames + 2;
    memset(b, 0, (size_t)size);
    memcpy(b, "NCMH", 4);
    le16(b + 4, 12);
    le16(b + 6, seq);
    le16(b + 8, size);
    le16(b + 10, 12);
    memcpy(b + 12, "NCM0", 4);
    le16(b + 16, 12 + 4 * frames);
    for (int i = 0; i < frames; i++) {
        int len = (size - pos) / (frames - i);
        if (len < 60 || len > 1514) {
            abort();
        }
        le16(b + 20 + 4 * i, pos);
        le16(b + 22 + 4 * i, len);
        b[pos] = b[pos + 6] = 2;
        b[pos + 5] = 1;
        b[pos + 11] = 2;
        b[pos + 12] = 0x88;
        b[pos + 13] = 0xb5;
        for (int j = 14; j < len; j++) {
            b[pos + j] = (uint8_t)((seq * 17 + j * 31 + i) ^ (j >> 8));
        }
        pos += (len + 3) & ~3;
    }
}

static int idle(struct lab *l) {
    unsigned char b[9];
    for (int i = 0; i < 4; i++) {
        uint16_t addr = (uint16_t)((i < 2 ? 0xfc00 : 0xfe00) + (i % 2 ? 0x80 : 0x40));
        if (lab_read8(l, addr, b, 1) || b[0] != (i % 2 ? 9 : 8) || b[1] ||
            b[2] != (i % 2 ? 0x16 : 0x1e) || b[6] || b[7] != 0x20) {
            fprintf(stderr, "unexpected raw configuration or non-idle at %04x\n", addr);
            return -1;
        }
    }
    return 0;
}

static void *send_blocks(void *arg) {
    libusb_device_handle *h = arg;
    for (int i = 0; i < CASES * REPEATS; i++) {
        struct sample s = samples[i % CASES];
        int n = 0;
        int rc = libusb_bulk_transfer(h, 8, tx[i], s.size, &n, TIMEOUT);
        if (rc || n != s.size) {
            fprintf(stderr, "OUT %d status %d length %d\n", i, rc, n);
            return arg;
        }
        if (s.zlp && (libusb_bulk_transfer(h, 8, tx[i], 0, &n, TIMEOUT) || n)) {
            fprintf(stderr, "ZLP failed at %d\n", i);
            return arg;
        }
    }
    return NULL;
}

static int run(struct lab *src, struct lab *dst, int side) {
    unsigned char rx[NTB];
    pthread_t sender;
    void *result;
    int bad = 0, received = 0;
    for (int i = 0; i < CASES * REPEATS; i++) {
        fill(tx[i], samples[i % CASES].size, side * CASES * REPEATS + i);
    }
    if (pthread_create(&sender, NULL, send_blocks, src->h)) {
        return 1;
    }
    for (int i = 0; i < CASES * REPEATS; i++) {
        int n = 0;
        int rc = libusb_bulk_transfer(dst->h, 0x89, rx, sizeof rx, &n, TIMEOUT);
        if (rc || n != samples[i % CASES].size || memcmp(rx, tx[i], (size_t)n)) {
            fprintf(stderr, "IN %d expected %d status %d length %d\n", i, samples[i % CASES].size,
                    rc, n);
            bad = 1;
            break;
        }
        received += n;
    }
    if (pthread_join(sender, &result) || result || bad || idle(src)) {
        return 1;
    }
    printf("%d -> %d: %d blocks, %d bytes, %d explicit ZLPs verified\n", side, 1 - side,
           CASES * REPEATS, received, 3 * REPEATS);
    return 0;
}

int main(int argc, char **argv) {
    struct lab ends[2] = {{0}};
    unsigned char original[OVERLAY_BYTES];
    int claimed[2] = {0}, rc = 1;
    if (argc != 7 || strlen(argv[6]) != 16 || lab_load_file(argv[1], original)) {
        fprintf(stderr, "usage: wire overlay.bin BUS DEV BUS DEV SERIAL\n");
        return 2;
    }
    for (int i = 0; i < 2; i++) {
        if (lab_open(&ends[i], lab_number(argv[2 + i * 2], 255), lab_number(argv[3 + i * 2], 127),
                     argv[6]) ||
            lab_verify(&ends[i], original) || libusb_kernel_driver_active(ends[i].h, 5) != 0 ||
            libusb_claim_interface(ends[i].h, 5)) {
            goto done;
        }
        claimed[i] = 1;
    }
    if (idle(ends) || run(ends, ends + 1, 0) || run(ends + 1, ends, 1)) {
        goto done;
    }
    for (int i = 0; i < 2; i++) {
        if (lab_verify(&ends[i], original) || idle(&ends[i])) {
            goto done;
        }
    }
    rc = 0;
done:
    for (int i = 0; i < 2; i++) {
        if (claimed[i] && libusb_release_interface(ends[i].h, 5)) {
            rc = 1;
        }
        lab_close(&ends[i]);
    }
    return rc;
}
