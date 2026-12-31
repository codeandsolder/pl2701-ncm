# Packet engine, aggregation, and physical loopback — 2026-12-05 local
## Scope and hardware
Both cable ends on Asus, AMD Renoir/Cezanne xHCI 1022:1639 PCI 04:00.3, originally bus004 device27 (port1, MAC suffix01) and device28 (port2, suffix00), both 5000M. V3 diagnostic active, no NOR writes in this turn. All results synthetic and byte/sequence verified except explicitly failed tests. 16MiB shared usbfs memory.
## Raw transfer-size sweep
256KiB depth32 per host exhausted shared usbfs memory, canceled, verified both raw FIFOs drained; no result for that case. Smaller transfer tests depth32:
| URB bytes | receiver Gbit/s |
|---:|---:|
|1024|1.582|
|2048|1.905|
|4096|2.245|
|8192|2.448|
|16384|2.593|
|32768|2.662|
|65536|2.685|
|131072|2.697|
16MiB total for <=4096, 128MiB for larger. Subsequent 512MiB depth16 256KiB URBs primary 2.689/2.661, secondary 0.835/0.834. Same direction primary+secondary concurrent (512+128MiB, depth8 each): 1.909+0.395=2.304 Gbit/s common 2.246s. Mixed directions primary forward+secondary reverse 2.460+0.665=3.125. Secondary full-duplex total 1.452. No advantage over primary alone.
## RNDIS aggregation
New rawbench/rndis-loop.c opens both specific device addresses, temporarily detach both rndis_host drivers; claims 0/1 on both, negotiates INIT and packet filter; queues both directions of data transfer (one sending endpoint and one receiving), generates valid RNDIS message headers, sequence marker in Ethernet payload, verifies entire received byte stream. Advertised max packets3, max transfer16384, alignment exponent3. Actual hardware passes much larger groups (not standards-conforming negotiated limits, deliberate bench only).
980-byte Ethernet frame, 1024-byte message, depth16, total batch*4096 messages:
| messages/host transfer | USB Gbit/s | Ethernet frame Gbit/s |
|---:|---:|---:|
|3|1.994|1.908|
|8|2.251|2.154|
|16|2.587|2.476|
|32|2.663|2.548|
|64|2.684|2.569|
|128|2.693|2.577|
|256|2.696|2.580|
Last 1,048,576 messages/1GiB, all verified. Earlier depth32 test with final batch of 2 aligned messages in otherwise 3-message groups timed out (RX got partial 2048), because no ZLP on exact packet multiple; revised tool requires total divisible by batch.
1514-byte Ethernet frame, 1560-byte RNDIS message, 196608 messages / 306708480 USB bytes constant total, depth16:
| batch | USB Gbit/s | Ethernet frame Gbit/s |
|---:|---:|---:|
|1|1.473|1.429|
|3|2.178|2.114|
|16|2.618|2.541|
|128|2.703|2.624|
|3 repeat|2.188|2.124|
128 batch ~199680-byte host transfer. Other 262144-message run 2.705/2.625. Earlier first depth32 runs 1/3 messages 0.515/1.070 USB Gbit/s, not directly comparable; later controlled same-size repeat is preferred. Stock Linux rndis_host does not automatically implement this aggregation. Do not claim TCP/IP throughput was measured. Raw+RNDIS same direction concurrently (raw1GiB, RNDIS196608x1560 bytes, timestamped receivers): common overlap 2.020870s 1.211+1.213=2.424 Gbit/s; worse than either primary path alone. All payload checks passed. Both RNDIS drivers restored.
## Register calibration and live sampling
rawbench/fifo-occupancy.c fills one packet at a time (1KiB) and drains byte-checked; sample status. Tx port1 (controller FE window) corresponds FD3F bit2 full, peer FC87; tx port2 corresponds FD3E bit2 full, peer FE87. +7 bit5 set on idle IN; on OUT bit6 appears at full FIFO. FD3C/D fluctuate other flags, not simple counts. FD3E/F zero until full, then bit2 for primary.
Three independent 2GiB forward runs depth16 256KiB, 4s repeated EP0 sampling: FD38 13223 samples, FD3F 04=409 (3.09%), 00=12813, 20=1. Receiver throughput2.673. FC80 13282 samples, FC87 00=2258 01=2245 02=2186 03=2199 04=4213 06=1 07=5 20=175. Partial 00..03=8888/13282=66.92%, complete nominal04=31.72%, idle20=1.32%; other 6 samples likely non-atomic status snapshots. Receiver throughput2.689. FC86 increments in multiples of four during streaming. FE40 13012 samples, FE47 20/21/22/23/24=2435/2076/2196/2175/3752, 64=365, others rare; rate2.685. EP0 sampling 3.25-3.32k samples/s, little perturbation.
Mixed-speed exact packet tests rawbench/packet-boundaries.c: lengths1,17,64,127,255,256,511,512,513,768,1023,1024,1025,1536,2048 all verified both directions. +6 low byte, +7 low 3 bits high byte reflect first source packet byte count (capped at 1024 SS or 512 HS), not total FIFO occupancy. Receiver retains original source packet size even when target physical link splits packet. At 2.689Gbit/s, equivalent 1024B packet interval3.047us vs 2.048us payload at4Gbit/s after 8b/10b; ~1us extra includes protocol overhead and internal scheduling. Register histograms consistent with this, not proof of actual on-wire transactions or causal mechanism.
## Speed switch and remaining state
Disabled Asus cable port2 SS companion to observe normal HS config. FC42 1e->1c, FC82 16->14; bit1 tracks SS. FE unchanged. FD35/36 remained20 in this specific transition. FC32 04->03. Logical re-enable failed to recover SS, both-port re-enumeration with SS first also failed. USB2 companion 3-2 now device21 480M, USB3 port4-1 device29 5000M, both drivers bound. xHCI debugfs port06 RxDetect no CCS/PED. All four cable port disable values restored zero. No reset of whole PCI function (other peripherals attached).
Official SDK Source/pl2701.h documents speed request 40 F2 7B06 wIndex0200 HS /0300 SS. ROM patch e100 checks high index and e602 selects control c6 for 0300. New rawbench/switch-speed.c opens exact bus/address and serial. Sent 0300 to HS end, returned success; FC00=c6 (FE00=c6), still HS; targeted logical port cycle after request still HS. Physical cold reconnect needed. No persistent flash change.
## Unified host benchmark
New rawbench/bridge-loop.c selects BUS:ADDR for each port, arbitrary 1-4 simultaneous directional flows A/B:channel1/2:BYTES, shared event loop, RX posted before TX, full sequence and payload checks, RX-only common-overlap measurement, explicit copy or libusb_dev_mem_alloc DMA (no silent fallback), explicit SS or mixed speed, conservative usbfs buffer check. Tested mixed link only; full SS tests after reconnect. HS->SS every source 512-byte packet appears as short SS packet; first fixed-size receiver rejected length512, drain-device.c cleared 2048 synthetic bytes. Fixed verifier accumulates variable-length URBs into logical chunks, checks both sequence markers and interior, cancels remaining receives at exact stream end. 32MiB each, 64KiB x8: SS->HS 0.360; HS->SS copy0.235 and DMA0.235 (65536 RX URBs exactly512B each); full-duplex copy0.355 and DMA0.353 aggregate. All corrected runs verified. Example after SS restored: ./bridge-loop 4:ADDR1 4:ADDR2 262144 8 dma ss A:1:536870912 B:1:536870912. For separate controllers use different buses.
## Newer vendor patch comparison
Imported 2022 patch into Ghidra juc500-2022/Patch as isolated E000 image; vendor-2022/patch.c.asm and INIT-COMPARISON.txt. Old e800->new e3db endpoint reset/routing 0.989 normalized similarity (8 extra NOPs are Ghidra interpreting inline constant data); F400->EE08 mode config normalized identical. Old EE74->new E675 cold init 0.9255 similarity; FD34..39 writes and FD31=04 unchanged; changes elsewhere to pointers/constants likely class/descriptor initialization, not established performance feature. Never flash this unverified variant.
## Next
Physically unplug both cable ends simultaneously and reconnect. If convenient move port2 to a socket on other xHCI controller (verify via sysfs/lspci); no need to if inconvenient. Run single-process raw copy/DMA baseline and duplex on same and independent controllers; characterize real protocol/engine gap via hardware counters or more direct timed sampling. RNDIS aggregation is a real host-side optimization, not a way to exceed raw ceiling. All compiled benchmark executables removed. Source and evidence retained under project.
