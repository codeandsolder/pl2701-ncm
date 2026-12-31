# PL2701 ROM and transport characterization (2026-12-02)

## Identity and memory
ROM strings identify Prolific PL2701 (ULinQ Composite Device 3.0, PL2701 Console Debugger). Physical die markings not inspected. Two matching 64 KiB code captures; original stock patch restored in the reconstructed analysis image, not on hardware. Main firmware appears to occupy 0000-BFFF, secondary separately linked image C000-DFFF, live patch E000-FFFF. Exact banking and hidden secondary-image extent unknown.
- Main Ghidra project: ghidra/juc500-full/Full.
- Secondary 8 KiB window separately imported at logical zero: ghidra/juc500-bootrom/Boot.
- Compiler helpers 394C/397D consume four inline literal bytes, 39C6 consumes inline BE16 target/u8 key tuples and 0000+BE16 default. JucInlineData.java repairs 82 literal and four switch sites, 40 distinct switch targets; 1077 inferred functions. Some function boundaries and decompilation remain incomplete. See refined.asm/c/calls.tsv/functions.tsv.

## Execution and boot
0000 -> 92D2 startup: clears internal RAM and 6 KiB XDATA, sets SP D4, initializes data from B297. B7DD startup, main loop B7F8 calls E02E (RET via E7FE in 2015 patch) and E031 (USB control dispatcher 42F0), then loops. Interrupt wrappers at F55C/F800 call 2416/2800. UART ISR B3A7, timer setup B320. 75CE-76C9 CLI strings indicate register debugger; physical UART unverified.
B92B installs 240-byte ROM default jump table at 81E1-82D0 into E010-E0FF with PCON bit 4 gating code writes. Stock table shares 53 entries with default; 27 patched. BCB6 startup calls B92B,9800,937B,A800. A800 checks storage presence D86 and selects SPI A000 or SD 9BD5 via D0F. Checks header 067B2701 and trailer JUMP, prints PATCH: Load default and reinstalls table on mismatch. No cryptographic check found in that routine; complete recovery and verification chain not established.
C000 reset LJMP 175A points to actual startup at D75A (clears IRAM and 4 KiB XDATA, SP81, jump 17B5). C815 references logical table 081B, physically C81B. C003 jumps to logical 27C0, outside visible 8 KiB. Strong separate linked-image evidence, probable boot/recovery role; bank switch/remaining code not verified.

## Provisional register map
FCxx/FDxx and FExx/FFxx mirrored USB controller windows; FD also contains shared peripherals. FC34/FE34 EP0 state, FC37/FE37 related control, FC01/FE01 link. F000/F200 EP0 data windows. XDATA 0100-0107 setup packet, 084C class setup copy, 0E34-0E3B status response buffer. FD30-39 and FD3C-D probable FIFO routing/allocation/flags, exact fields unverified. EE74 initializes FD34-39 to 01 10 10 01 01 10 and eight endpoint structures. FD60-6B SPI/DMA candidate, FD80-A7 SD block. FD8E interrupt status used in SD/DMA path.
ROM 0800 USB MSC BOT state machine, 1000 SCSI dispatcher, 202B vendor command switch. 3000 CDC/RNDIS control path, 3179-3234 initialization response literals; 9B4E OID set, default 39FE and stock F73C OID query.

## Transport tests
Both ports SuperSpeed, Asus Ryzen 4900HS / Wyse N4100. Prior RNDIS TCP 1.64/1.217 Gbps. Vendor interface 5, OUT08 to peer IN89 and OUT0A to IN8B. All successful raw runs 256 MiB deterministic payload (bytewise verified), steady transfer rate:
| mode | direction | rate Gbit/s |
|---|---|---:|
| sync 1 MiB channel1 | Asus->Wyse | 1.785 |
| sync 1 MiB channel1 | Wyse->Asus | 1.044 |
| sync 64 KiB channel1 | Asus->Wyse | 1.087 |
| sync 1 MiB channel2 | Asus->Wyse | 0.609 |
| async depth8 256 KiB channel1 | Asus->Wyse | 2.724 |
| async depth8 256 KiB channel1 | Wyse->Asus | 1.277 |
| async both channels same direction | Asus->Wyse | 1.484 aggregate |
Dual-channel slowdown one test; likely shared FIFO capacity/arbitration, not yet isolated. Vendor brochure documents two FIFO pairs sharing 8 KiB per direction, plus two 4 KiB DMA FIFOs. 30-60MHz 1T 8032 cannot copy data at this speed.
RNDIS initialization control capture: host MaxTransferSize 2048; device response MaxPacketsPerTransfer 3, MaxTransferSize 16384, alignment exponent 3. Manual libusb negotiation 16384 both ends, packet filter 2D; one synthetic frame 1560 bytes and three-frame aggregate 4680 bytes both received in one identical USB transfer on peer. Thus hardware supports aggregation in practice. Source rawbench/rndis-aggregate.c, rawbench.c, asyncbench.c. Filtered control-only evidence rndis-init-control.pcapng.
Initial attempts using separate parallel tool requests timed out because calls were serialized; 4096 bytes drained before valid tests. Orchestrate simultaneous sender/receiver in one SSH script. RNDIS unbound for raw class experiment, rebound on both hosts and links confirmed UP; no new IP configuration. Executables removed on both hosts. Diagnostic patch remains active; no flash writes in this analysis.

## Next engineering direction
Host-side aggregation and 16 KiB receive size, asynchronous URB queueing; compare reverse direction on a faster peer to isolate xHCI bottleneck. All observed SS endpoint companion descriptors advertise bMaxBurst=0. Investigate actual FIFO size/routing and burst limits before changing descriptors. Do not equate four logical channels with four physical links. No firmware rewrite needed to validate host optimizations.
