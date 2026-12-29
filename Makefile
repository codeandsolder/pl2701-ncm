CFLAGS ?= -std=c17 -O2 -Wall -Wextra -Werror
SDCCFLAGS ?= --std-c11 --Werror
LOCAL := $(abspath build/compiler/usr/bin)
SDCC ?= $(if $(wildcard $(LOCAL)/sdcc),$(LOCAL)/sdcc,sdcc)
SIM ?= $(if $(wildcard $(LOCAL)/s51),$(LOCAL)/s51,s51)
AS51 ?= $(if $(wildcard $(LOCAL)/sdas8051),$(LOCAL)/sdas8051,sdas8051)
MCU := $(SDCC) -mmcs51 --model-small $(SDCCFLAGS) --opt-code-size -I../firmware

.PHONY: test size sim wire
test: build/test
	./build/test

build:
	mkdir -p $@

build/test: tests/control.c firmware/ncm.c firmware/notification.c firmware/ncm.h firmware/settings.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -Ifirmware tests/control.c firmware/ncm.c firmware/notification.c $(LDFLAGS) -o $@

build/ncm.rel: firmware/ncm.h firmware/settings.h firmware/ncm.c | build
	cd build && $(MCU) -c ../firmware/ncm.c

build/notification.rel: firmware/ncm.h firmware/settings.h firmware/notification.c | build
	cd build && $(MCU) -c ../firmware/notification.c

size: build/ncm.rel build/notification.rel
	cd build && $(MCU) ../tests/size.c ncm.rel notification.rel
	grep -E '^(A (DSEG|XSEG|CSEG|CONST) )' build/ncm.rel
	grep -E '(EXTERNAL RAM|ROM/EPROM)' build/size.mem

sim: build/ncm.rel build/notification.rel
	cd build && $(MCU) ../tests/control.c ncm.rel notification.rel
	printf "break xram w 0xfffe\nrun\ndump xram 0xfffe 0xfffe\nquit\n" | timeout 5 $(SIM) -q -t 52 -c - build/control.ihx > build/sim.log
	grep -E '^0xfffe[[:space:]]+a5[[:space:]]' build/sim.log

wire: | build
	$(CC) $(CPPFLAGS) $(CFLAGS)  tests/wire.c $(LDFLAGS) -o build/wire -lusb-1.0 -pthread

.PHONY: image adapter-sim
image: build/active.ihx

build/active.ihx: Makefile firmware/abi.asm firmware/regions.def firmware/*.c firmware/*.h tools/link.py tools/image.py | build
	cd build && python3 -B ../tools/link.py "$(SDCC)" "$(AS51)" $(SDCCFLAGS)

adapter-sim: image
	cd build && python3 -B ../tools/sim.py "$(SIM)"
