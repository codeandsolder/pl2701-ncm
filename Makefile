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

.PHONY: vm-test vm-test-standalone vm-test-rom vm-test-hs vm-test-tuning
vm-test: image
	python3 -B tests/vm.py "$(SIM)"

TUNING_ORDER ?= default
TUNING_PROFILE ?= .
vm-test-tuning: $(if $(filter .,$(TUNING_PROFILE)),image,build/$(TUNING_PROFILE)/active.ihx)
	TEST_TUNING="$(TUNING_ORDER)" python3 -B tests/vm.py "$(SIM)" "$(TUNING_PROFILE)"

vm-test-standalone: standalone
	python3 -B tests/vm.py "$(SIM)" standalone

vm-test-hs: standalone
	TEST_HS=1 python3 -B tests/vm.py "$(SIM)" standalone $(if $(V9B),"$(abspath $(V9B))")

VARIANTS = large jumbo latency mtu3750 mtu7500
MTU_QUEUE_TESTS = vm-test-queues-mtu3750 vm-test-queues-mtu7500
.PHONY: $(addsuffix -sim,$(VARIANTS)) $(addprefix vm-test-,$(VARIANTS))
.PHONY: vm-test-queues vm-test-queues-jumbo vm-test-queues-fit $(MTU_QUEUE_TESTS)
$(addsuffix -sim,$(VARIANTS)): %-sim: build/%/active.ihx
	cd build/$* && python3 -B ../../tools/sim.py "$(SIM)"

PATCH_INPUTS = Makefile firmware/abi.asm firmware/regions.def firmware/*.c firmware/*.h tools/link.py tools/image.py
build/large/active.ihx: PROFILE = -DNCM_NTB_BYTES=61440
build/jumbo/active.ihx: PROFILE = -DNCM_NTB_BYTES=61440 -DNCM_TARGET_MTU=8178
build/latency/active.ihx: PROFILE = -DNCM_FRAMES=1
build/mtu3750/active.ihx: PROFILE = -DNCM_TARGET_MTU=3750
build/mtu7500/active.ihx: PROFILE = -DNCM_TARGET_MTU=7500
build/twelve/active.ihx: PROFILE = -DNCM_FRAMES=12
build/standalone/active.ihx: PROFILE = --standalone
$(addsuffix /active.ihx,$(addprefix build/,$(VARIANTS) twelve standalone)): $(PATCH_INPUTS) | build
	mkdir -p $(@D)
	cd $(@D) && python3 -B ../../tools/link.py "$(SDCC)" "$(AS51)" $(SDCCFLAGS) $(PROFILE)

vm-test-large vm-test-jumbo vm-test-mtu3750 vm-test-mtu7500: vm-test-%: %-sim
	python3 -B tests/vm.py "$(SIM)" $*

vm-test-latency: image latency-sim
	TEST_TIMERS=1 python3 -B tests/vm.py "$(SIM)"
	cp build/guest.log build/timers-10.log
	TEST_TIMERS=1 python3 -B tests/vm.py "$(SIM)" latency
	cp build/guest.log build/timers-1.log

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

vm-test-queues-mtu3750: FIT = 4
vm-test-queues-mtu7500: FIT = 2
$(MTU_QUEUE_TESTS): vm-test-queues-mtu%: image build/mtu%/active.ihx
	TEST_QUEUES=$* python3 -B tests/vm.py "$(SIM)"
	cp build/guest.log build/queue-$*-10.log
	TEST_QUEUES=$* python3 -B tests/vm.py "$(SIM)" mtu$*
	cp build/guest.log build/queue-$*-$(FIT).log
	python3 -B tools/report.py --queues build/queue-$*-10.log build/queue-$*-$(FIT).log

vm-test-queues-fit: image build/mtu3750/active.ihx build/mtu7500/active.ihx
	TEST_QUEUES=1512 python3 -B tests/vm.py "$(SIM)"
	cp build/guest.log build/queue-1512-10.log
	TEST_QUEUES=3812 python3 -B tests/vm.py "$(SIM)"
	cp build/guest.log build/queue-3812-10.log
	TEST_QUEUES=3812 python3 -B tests/vm.py "$(SIM)" mtu3750
	cp build/guest.log build/queue-3812-4.log
	TEST_QUEUES=7648 python3 -B tests/vm.py "$(SIM)"
	cp build/guest.log build/queue-7648-10.log
	TEST_QUEUES=7648 python3 -B tests/vm.py "$(SIM)" mtu7500
	cp build/guest.log build/queue-7648-2.log
	python3 -B tools/report.py --queues build/queue-1512-10.log build/queue-3812-10.log \
		build/queue-3812-4.log build/queue-7648-10.log build/queue-7648-2.log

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

.PHONY: image adapter-sim loader-test bench-test
image: build/active.ihx

build/active.ihx: $(PATCH_INPUTS) | build
	cd build && python3 -B ../tools/link.py "$(SDCC)" "$(AS51)" $(SDCCFLAGS)

adapter-sim: image
	cd build && python3 -B ../tools/sim.py "$(SIM)"

loader-test: image standalone
	PYTHONPATH=tools python3 -B tests/host.py

bench-test:
	PYTHONPATH=tools python3 -B tests/performance.py

.PHONY: standalone standalone-sim rom-sim rom-sim-profiles
standalone: build/standalone/active.ihx

standalone-sim: standalone
	cd build/standalone && python3 -B ../../tools/sim.py "$(SIM)" --standalone

rom-sim-profiles: $(addsuffix /active.ihx,$(addprefix build/,$(VARIANTS)))
rom-sim-profiles rom-sim: image standalone
	@test -n "$(V9B)" || { echo "Provide V9B=/path/to/lab-code.bin"; exit 2; }
	cd build && python3 -B ../tools/rom_sim.py "$(SIM)" "$(abspath $(V9B))" $(if $(filter rom-sim-profiles,$@),$(VARIANTS))

.PHONY: rom-soak
ROUNDS ?= 64
rom-soak: image
	@test -n "$(V9B)" || { echo "Provide V9B=/path/to/lab-code.bin"; exit 2; }
	cd build && $(SDCC) -mmcs51 --model-large $(SDCCFLAGS) -c ../tests/soak.c
	cd build && $(SDCC) -mmcs51 --model-large $(SDCCFLAGS) --nostdlib --code-loc 0xc000 --xram-loc 0x1820 -o soak.ihx soak.rel
	cd build && python3 -B ../tools/soak.py "$(SIM)" "$(abspath $(V9B))" "$(ROUNDS)"
