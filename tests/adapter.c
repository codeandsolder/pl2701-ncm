/* Run the adapter code against XDATA with a controllable DMA completion. */
#include "pl2701.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

#ifndef STANDALONE
extern volatile uint8_t pcon, interrupts;
#endif
extern uint8_t dma_ready;

static void test_setup(void) {
    memset(setup, 0, 8);
    setup[0] = 0x80;
    setup[1] = 6;
    setup[3] = 2;
    for (uint8_t port = 0; port < 2; ++port) {
        uint8_t *fifo = XADDR(port ? 0xf200 : 0xf000);
        for (unsigned length = 0; length <= 256; ++length) {
            size_t n = length < NCM_CONFIG_LEN ? length : NCM_CONFIG_LEN;
            setup[6] = (uint8_t)length;
            setup[7] = (uint8_t)(length >> 8);
            memset(fifo, 0x55, NCM_CONFIG_LEN + 1);
            assert(handle_setup(port) == 0);
            assert(!memcmp(fifo, ncm_config, n) && fifo[n] == 0x55);
        }
    }
    setup[6] = 255;
    setup[7] = 0;
    setup[2] = 1;
    assert(handle_setup(0) == NCM_STALL);
    setup[2] = NCM_MAC_INDEX;
    setup[3] = 3;
    memset(XADDR(0xfff4), 0x33, 6);
    provision();
    assert(!memcmp(XADDR(0x17e0), XADDR(0xfff4), 6));
    assert(handle_setup(1) == 26 && payload[2] == '3' && payload[4] == '2' && payload[24] == '3');
    setup[6] = 1;
    assert(handle_setup(0) == 1);
    setup[0] = 0xc0;
    assert(handle_setup(1) == NCM_STALL);

    for (uint8_t side = 0; side < 2; side++) {
        memset(setup, 0, 8);
        setup[0] = 0xa1;
        setup[1] = 0x85;
        setup[6] = 4;
        assert(handle_setup(side) == 4);
        setup[0] = 0x21;
        setup[1] = 0x86;
        uint8_t *in = XADDR(side ? 0x267 : 0x168);
        memcpy(in, payload, 4);
        assert(handle_setup(side) == 0);
        in[3] = 1;
        assert(handle_setup(side) == NCM_STALL);
        setup[6] = 3;
        assert(handle_setup(side) == NCM_STALL);
        setup[6] = 4;
        setup[7] = 1;
        assert(handle_setup(side) == NCM_STALL);
    }
}

static void test_carrier(void) {
    const uint8_t open[] = {1, 11, 1, 0, 1, 0, 0, 0};
    memcpy(setup, open, sizeof open);
    xram[0xfc01] = xram[0xfe01] = 0x82;
    assert(handle_setup(0) == 0);
    poll_link();
    assert(!ncm_link() && !xram[0x17ea]);
    assert(handle_setup(1) == 0);
    bus_event(0);
    assert(ncm_link());
    xram[0xfd53] = 1; /* DMA in use */
    poll_link();
    assert(xram[0x17ea] && pending[0] == 2 && pending[1] == 2);
    assert(xram[0xfd31] == 8 - PL_PRIMARY_KIB);
    xram[0xfd53] = 0;
    xram[0xfc8e] = 1; /* stale packet */
    xram[0xfe89] = 4;
    poll_link();
    assert(pending[0] == 2 && pending[1] == 2);
    xram[0xfc8e] = xram[0xfe89] = 0;
    dma_ready = 0;
    poll_link();
    assert(xram[0x17ec] == 2 && !xram[0xfd53] && !xram[0xfc89] && !xram[0xfe89]);
    assert(pending[0] == 2 && pending[1] == 2);
    dma_ready = 1;
    poll_link();
    assert(xram[0x1001] == 0x2a && xram[0x1401] == 0x2a);
    assert(xram[0x100b] == 0x95 && xram[0x140b] == 0x95 && xram[0xfd51] == 16);
    poll_link();
    assert(xram[0xfd51] == 8);
    assert(xram[0x1002] == 1 && xram[0x1402] == 1 && !pending[0] && !pending[1]);
    for (uint8_t side = 0; side < 2; side++) {
        /* The ROM can process more than one request between link polls.
         * Reopening the interface must flush queued data and notify again. */
        for (uint8_t reset = 0; reset < 2; ++reset) {
            uint8_t before = xram[0x17e8 + side];
            xram[0xfd30] = 0;
            if (reset) {
                bus_event(side ? 9 : 2);
            } else {
                setup[2] = 0;
                assert(!handle_setup(side));
            }
            assert(!ncm_link());
            setup[2] = 1;
            assert(!handle_setup(side) && ncm_link());
            poll_link();
            assert(xram[0xfd30] == 10 && xram[0xfd51] == 16);
            poll_link();
            poll_link();
            assert(xram[0x17e8 + side] == before + 2 && xram[0xfd51] == 8);
        }
        uint8_t *status = XADDR(side ? 0xfe01 : 0xfc01);
        *status = 0x80;
        poll_link();
        assert(!ncm_link() && !xram[0x17ea] && !xram[0x1002] && !xram[0x1402]);
        *status = 0x82;
        poll_link();
        assert(!ncm_link());
        assert(handle_setup(side) == 0 && ncm_link());
        poll_link();
        poll_link();
        poll_link();
    }
    setup[0] = 0;
    setup[1] = 9;
    setup[4] = 0;
    assert(handle_setup(0) == 254 && !ncm_link());
}

#ifdef STANDALONE
extern volatile uint8_t events[2];
extern uint8_t controller;

static void test_board(void) {
    memset(setup, 0, 8);
    setup[0] = 0x80;
    setup[1] = 6;
    setup[3] = 1;
    setup[6] = 255;
    assert(handle_setup(0) == 18 && payload[7] == 9 && payload[17] == 1);
    assert(payload[14] == 0 && payload[15] == 2 && payload[16] == 3);
    setup[3] = 3;
    assert(handle_setup(1) == 4 && payload[2] == 9 && payload[3] == 4);
    setup[2] = 1;
    assert(handle_setup(1) == NCM_STALL);
    setup[2] = 2;
    assert(handle_setup(1) == 22 && payload[0] == 22 && payload[2] == 'P');
    setup[2] = 3;
    assert(handle_setup(0) == 26 && payload[24] == '2');
    assert(handle_setup(1) == 26 && payload[24] == '3');
    setup[2] = 0;
    setup[3] = 15;
    assert(handle_setup(1) == 254);
    setup[0] = 0xc0;
    setup[1] = 0xf7;
    assert(handle_setup(1) == NCM_STALL);
    const uint8_t page[] = {0xc0, 0xf6, 0, 0, 0, 0, 64, 0};
    memcpy(setup, page, sizeof page);
    assert(handle_setup(1) == NCM_STALL);
    for (controller = 0; controller < 2; ++controller) {
        events[0] = events[1] = 0x8a;
        reset_controller();
        assert(events[controller] == 2 && events[1 - controller] == 0x8a);
    }
}

static void test_usb2(void) {
    const uint8_t open[] = {1, 11, 1, 0, 1, 0, 0, 0};
    const uint8_t speed[] = {0, 0xc2, 0xeb, 0x0b, 0, 0xc2, 0xeb, 0x0b};
    const uint8_t get[] = {0x80, 6, 0, 1, 0, 0, 255, 0};
    bus_event(2);
    bus_event(9);
    poll_link();
    for (uint8_t high = 0; high < 2; ++high) {
        xram[0xfc01] = (uint8_t)(0x80 + high);
        memcpy(setup, get, sizeof get);
        assert(handle_setup(0) == 18 && payload[3] == 2 && payload[7] == 64);
        assert(handle_setup(1) == 18 && payload[3] == 3 && payload[7] == 9);
        setup[3] = 15;
        assert(handle_setup(0) == NCM_STALL);
        setup[3] = 6;
        assert(handle_setup(0) == 10 && payload[1] == 6 && payload[7] == 64);
        for (uint8_t other = 0; other < 2; ++other) {
            uint8_t bulk = 0;
            uint8_t config[94];
            setup[3] = other ? 7 : 2;
            setup[6] = 255;
            xram[0xfc37] = 0x80;
            assert(handle_setup(0) == NCM_STALL);
            xram[0xfc37] = 0x20;
            assert(handle_setup(0) == 30);
            memcpy(config, XADDR(0xf000), 64);
            memcpy(config + 64, payload, 30);
            assert(config[1] == setup[3] && config[2] == 94 && config[8] == 48);
            assert(config[44] + 256 * config[45] == 1514);
            for (unsigned pos = 0; pos < sizeof config; pos += config[pos]) {
                const uint8_t *d = &config[pos];
                assert(d[0] >= 2 && pos + d[0] <= sizeof config && d[1] != 0x30);
                if (d[1] == 5 && d[3] == 2) {
                    ++bulk;
                    assert(d[4] + 256 * d[5] == (high != other ? 512 : 64));
                }
            }
            assert(bulk == 2);
            for (uint8_t n = 0; n < 96; ++n) {
                setup[6] = n;
                xram[0xfc37] = n <= 64 ? 0 : 0x20;
                size_t size = n < sizeof config ? n : sizeof config;
                size_t prefix = size > 64 ? 64 : 0;
                assert(handle_setup(0) == size - prefix);
                assert(!memcmp(config, XADDR(0xf000), prefix));
                assert(!memcmp(config + prefix, payload, size - prefix));
            }
        }
    }

    memcpy(setup, open, sizeof open);
    assert(!handle_setup(0) && !handle_setup(1));
    poll_link();
    assert(!xram[0x17ea]); /* mixed HS/SS */
    bus_event(9);
    xram[0xfe01] = 0x81;
    poll_link();
    assert(!xram[0x17ea] && !handle_setup(1));
    poll_link();
    assert(xram[0x17ea] && !memcmp(XADDR(0x1008), speed, sizeof speed));
    poll_link();
    assert(xram[0x1002] == 1 && xram[0x1402] == 1);
    xram[0xfc01] = 0x82;
    poll_link();
    assert(!xram[0x17ea] && !xram[0x1002] && !xram[0x1402]);
    xram[0xfc01] = 0x80;
    poll_link();
    assert(!ncm_link());
}
#else
static void test_readback(void) {
    const uint8_t page[] = {0xc0, 0xf6, 0, 0, 0, 0, 64, 0};
    memcpy(setup, page, sizeof page);
    for (unsigned i = 0; i < 8192; ++i) {
        xram[0xe000 + i] = (uint8_t)(i ^ (i >> 5));
    }
    for (unsigned i = 0; i < 128; ++i) {
        setup[4] = (uint8_t)i;
        assert(handle_setup(i & 1u) == 64);
        assert(!memcmp(payload, XADDR(0xe000 + 64 * i), 64));
    }
    for (unsigned i = 0; i < 8; ++i) {
        memcpy(setup, page, sizeof page);
        setup[i] ^= 0x80;
        assert(handle_setup(0) == NCM_STALL);
    }
}

static void test_loader(void) {
    static const struct {
        unsigned start;
        unsigned stop;
    } slots[] = {
#define REGION(name, start, end) {start, end},
#include "regions.def"
#undef REGION
    };
    memset(XADDR(0x1600), 0x69, 255);
    for (uint8_t i = 0; i < sizeof slots / sizeof slots[0]; i++) {
        unsigned start = slots[i].start;
        unsigned size = slots[i].stop - start;
        memset(XADDR(start - 1), 0x55, size + 2);
        xram[0x17ef] = i;
        xram[0x17f0] = 0xc1;
        pcon = 0x45;
        interrupts = 1;
        load_region();
        assert(!interrupts && pcon == 0x45 && xram[0x17f0] == 0xd1);
        assert(xram[start - 1] == 0x55 && xram[start + size] == 0x55);
        assert(!memcmp(XADDR(start), XADDR(0x1600), size));
    }
    interrupts = 1;
    xram[0x17ef] = 255;
    xram[0x17f0] = 0xc1;
    load_region();
    assert(interrupts && xram[0x17f0] == 0xd3);
    xram[0x17ef] = xram[0x17f0] = 0;
    load_region();
    assert(interrupts && xram[0x17f0] == 0xd3);
}
#endif

int main(void) {
    xram[0xfc01] = xram[0xfe01] = 0x82;
    test_setup();
    test_carrier();
#ifdef STANDALONE
    test_board();
    test_usb2();
    puts("standalone descriptors, carrier and DMA recovery checks passed");
#else
    test_readback();
    test_loader();
    puts("adapter control, carrier, DMA recovery and staging checks passed");
#endif
    return 0;
}
