CFLAGS ?= -std=c17 -O2 -Wall -Wextra -Werror
# Linking includes post-link checks. Do not retain a failed target if SDCC
# emitted an IHX before one of those checks failed.
.DELETE_ON_ERROR:

SDCCFLAGS ?= --std-c11 --Werror
ifneq ($(TEST_BOARD),)
override TEST_BOARD := $(abspath $(TEST_BOARD))
export TEST_BOARD
endif
LOCAL := $(abspath build/compiler/usr/bin)
SDCC ?= $(if $(wildcard $(LOCAL)/sdcc),$(LOCAL)/sdcc,sdcc)
SIM ?= $(if $(wildcard $(LOCAL)/s51),$(LOCAL)/s51,s51)
AS51 ?= $(if $(wildcard $(LOCAL)/sdas8051),$(LOCAL)/sdas8051,sdas8051)
MCU := $(SDCC) -mmcs51 --model-small $(SDCCFLAGS) --opt-code-size -I../firmware

.PHONY: test size sim wire
test: build/test build/adapter build/adapter-standalone
	./build/test
	./build/adapter
	./build/adapter-standalone

build:
	mkdir -p $@

build/test: tests/control.c firmware/ncm.c firmware/notification.c firmware/ncm.h firmware/settings.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -Ifirmware tests/control.c firmware/ncm.c firmware/notification.c $(LDFLAGS) -o $@

MODEL = tests/model.c $(wildcard firmware/*.c)
build/adapter: tests/adapter.c $(MODEL) firmware/*.h firmware/regions.def | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -Ifirmware tests/adapter.c $(MODEL) $(LDFLAGS) -o $@

build/adapter-standalone: tests/adapter.c $(MODEL) firmware/*.h firmware/regions.def | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -DSTANDALONE -Ifirmware tests/adapter.c $(filter-out firmware/loader.c firmware/readback.c,$(MODEL)) $(LDFLAGS) -o $@

.PHONY: vm-test vm-test-standalone vm-test-rom vm-test-hs
vm-test: image
	python3 -B tests/vm.py "$(SIM)"

vm-test-standalone: standalone
	python3 -B tests/vm.py "$(SIM)" standalone

vm-test-hs: standalone
	TEST_HS=1 python3 -B tests/vm.py "$(SIM)" standalone $(if $(V9B),"$(abspath $(V9B))")

.PHONY: large-sim jumbo-sim vm-test-large vm-test-jumbo vm-test-queues vm-test-queues-jumbo
large-sim: build/large/active.ihx
	cd build/large && python3 -B ../../tools/sim.py "$(SIM)"

jumbo-sim: build/jumbo/active.ihx
	cd build/jumbo && python3 -B ../../tools/sim.py "$(SIM)"

PATCH_INPUTS = Makefile firmware/abi.asm firmware/regions.def firmware/*.c firmware/*.h tools/link.py tools/image.py
build/large/active.ihx: PROFILE = -DNCM_NTB_BYTES=61440 -DNCM_FRAMES=40
build/jumbo/active.ihx: PROFILE = -DNCM_NTB_BYTES=61440 -DNCM_FRAMES=7
build/twelve/active.ihx: PROFILE = -DNCM_FRAMES=12
build/standalone/active.ihx: PROFILE = --standalone
build/large/active.ihx build/jumbo/active.ihx build/twelve/active.ihx build/standalone/active.ihx: $(PATCH_INPUTS) | build
	mkdir -p $(@D)
	cd $(@D) && python3 -B ../../tools/link.py "$(SDCC)" "$(AS51)" $(SDCCFLAGS) $(PROFILE)

vm-test-large: large-sim
	python3 -B tests/vm.py "$(SIM)" large

vm-test-jumbo: jumbo-sim
	python3 -B tests/vm.py "$(SIM)" jumbo

vm-test-queues: image build/twelve/active.ihx
	TEST_QUEUES=1 python3 -B tests/vm.py "$(SIM)" twelve
	cp build/guest.log build/queue-12.log
	TEST_QUEUES=1 python3 -B tests/vm.py "$(SIM)"
	cp build/guest.log build/queue-10.log
	python3 -B tools/report.py --queues build/queue-12.log build/queue-10.log

vm-test-queues-jumbo: build/large/active.ihx build/jumbo/active.ihx
	TEST_QUEUES=1 python3 -B tests/vm.py "$(SIM)" large
	cp build/guest.log build/queue-40.log
	TEST_QUEUES=1 python3 -B tests/vm.py "$(SIM)" jumbo
	cp build/guest.log build/queue-7.log
	python3 -B tools/report.py --queues build/queue-40.log build/queue-7.log

vm-test-rom: standalone
	@test -n "$(V9B)" || { echo "Provide V9B=/path/to/lab-code.bin"; exit 2; }
	python3 -B tests/vm.py "$(SIM)" standalone "$(abspath $(V9B))"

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
	$(CC) $(CPPFLAGS) $(CFLAGS) tests/wire.c $(LDFLAGS) -o build/wire -lusb-1.0 -pthread

.PHONY: image adapter-sim loader-test
image: build/active.ihx

build/active.ihx: $(PATCH_INPUTS) | build
	cd build && python3 -B ../tools/link.py "$(SDCC)" "$(AS51)" $(SDCCFLAGS)

adapter-sim: image
	cd build && python3 -B ../tools/sim.py "$(SIM)"

loader-test: image standalone
	PYTHONPATH=tools python3 -B tests/host.py

.PHONY: standalone standalone-sim rom-sim
standalone: build/standalone/active.ihx

standalone-sim: standalone
	cd build/standalone && python3 -B ../../tools/sim.py "$(SIM)" --standalone

rom-sim: image standalone
	@test -n "$(V9B)" || { echo "Provide V9B=/path/to/lab-code.bin"; exit 2; }
	cd build && python3 -B ../tools/rom_sim.py "$(SIM)" "$(abspath $(V9B))"

.PHONY: rom-soak
ROUNDS ?= 64
rom-soak: image
	@test -n "$(V9B)" || { echo "Provide V9B=/path/to/lab-code.bin"; exit 2; }
	cd build && $(SDCC) -mmcs51 --model-large $(SDCCFLAGS) -c ../tests/soak.c
	cd build && $(SDCC) -mmcs51 --model-large $(SDCCFLAGS) --nostdlib --code-loc 0xc000 --xram-loc 0x1820 -o soak.ihx soak.rel
	cd build && python3 -B ../tools/soak.py "$(SIM)" "$(abspath $(V9B))" "$(ROUNDS)"
