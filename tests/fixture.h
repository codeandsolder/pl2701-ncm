/* Only the original idle SS V9b fixture, no driver detachment or vendor writes. */
#ifndef WIRE_FIXTURE_H
#define WIRE_FIXTURE_H

#include <errno.h>
#include <libusb-1.0/libusb.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { OVERLAY_BYTES = 400 };
struct lab {
    libusb_context *ctx;
    libusb_device_handle *h;
};

static unsigned lab_number(const char *text, unsigned max) {
    char *end;
    errno = 0;
    unsigned long value = strtoul(text, &end, 10);
    if (errno || text == end || *end != '\0' || value > max || value == 0) {
        fprintf(stderr, "bad bus or address %s\n", text);
        exit(2);
    }
    return (unsigned)value;
}

static int lab_load_file(const char *path, uint8_t *overlay) {
    FILE *input = fopen(path, "rb");
    if (input == NULL) {
        perror(path);
        return -1;
    }
    size_t n = fread(overlay, 1, OVERLAY_BYTES, input);
    int ok = n == OVERLAY_BYTES && fgetc(input) == EOF && !ferror(input);
    return fclose(input) == 0 && ok ? 0 : -1;
}

static int lab_read8(struct lab *l, uint16_t addr, uint8_t *bytes, int data) {
    int got = libusb_control_transfer(l->h, 0xc0, 0xf7, 0x7b06, addr, bytes,
                                      (uint16_t)(data ? 9 : 8), 1000);
    return got == 8 ? 0 : -1;
}

static int lab_verify(struct lab *l, const uint8_t *overlay) {
    uint8_t b[9];
    if (lab_read8(l, 0xe02e, b, 0) || memcmp(b, "\x02\xf3\x90", 3) || lab_read8(l, 0xeffe, b, 0) ||
        memcmp(b, "\xc0\xe0\xc0\xd0\xc0\x82\xc0\x83", 8) || lab_read8(l, 0x17f0, b, 1) || b[0] ||
        b[1] || b[2]) {
        return -1;
    }
    for (unsigned i = 0; i < OVERLAY_BYTES; i += 8) {
        if (lab_read8(l, (uint16_t)(0xf200 + i), b, 0) || memcmp(b, overlay + i, 8)) {
            return -1;
        }
    }
    return 0;
}

static int lab_open(struct lab *l, unsigned bus, unsigned address, const char *expected) {
    libusb_device **list = NULL;
    int result = -1;
    if (libusb_init(&l->ctx)) {
        return -1;
    }
    ssize_t count = libusb_get_device_list(l->ctx, &list);
    if (count < 0) {
        return -1;
    }
    for (ssize_t i = 0; i < count; ++i) {
        libusb_device *dev = list[i];
        struct libusb_device_descriptor d;
        if (libusb_get_bus_number(dev) != bus || libusb_get_device_address(dev) != address ||
            libusb_get_device_descriptor(dev, &d) || d.idVendor != 0x0711 ||
            d.idProduct != 0x7500 || libusb_get_device_speed(dev) != LIBUSB_SPEED_SUPER ||
            libusb_open(dev, &l->h)) {
            continue;
        }
        uint8_t serial[256] = {0};
        if (libusb_get_string_descriptor_ascii(l->h, d.iSerialNumber, serial, sizeof serial) ==
                16 &&
            memcmp(serial, expected, 16) == 0) {
            result = 0;
        }
        break;
    }
    libusb_free_device_list(list, 1);
    return result;
}

static void lab_close(struct lab *l) {
    if (l->h != NULL) {
        libusb_close(l->h);
    }
    if (l->ctx != NULL) {
        libusb_exit(l->ctx);
    }
}
#endif
