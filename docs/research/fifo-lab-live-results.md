# Live FIFO laboratory findings — 2026-12-04
## Hardware observations
v1 boot successful, both links SuperSpeed. Initial control serial query briefly failed (subsequent retry succeeded). Baseline FD30..FD3F: 00 04 00 00 01 20 20 01 01 00 3f 3f f6 fe 00 00 (FD3C/D fluctuate).
- FD35 20->10: 4096/1024-byte vendor capacity unchanged in both directions. 256 MiB verified raw throughput 2.738/1.305 Gbit/s.
- FD36 20->10: 2.740/1.292 Gbit/s.
- FD34, FD37, FD38 separately 01->02: capacity unchanged both directions.
- FD35, FD36 separately 20->40: forward capacity unchanged.
- FD39 00->20 did not latch, immediate and subsequent readback 00. No conclusion whether command or read-only register.
All tested settings restored. No throughput gain outside run-to-run variance.
## Physical FIFO topology
rawbench/fifo-three.c negotiated RNDIS 16 KiB RX, initialized both endpoints, filled all three simultaneously in 1024-byte transfers without receiving, then drained exact accepted packet count and verified bytes. Both directions, both orders raw-first/network-first: primary raw 4 packets, secondary raw 1 packet, RNDIS 4 packets. 9 KiB simultaneously per direction. Strong candidate interpretation: primary raw and RNDIS are 4/4 split of documented 8 KiB pass-through bank, secondary uses separate resource. Not proof of physical SRAM size.
FD31 reads 04 at idle and full; no direct firmware reference found, plausible reset-default 4KiB split. FD3C/FD3E change with Wyse->Asus occupancy, FD3D/FD3F with Asus->Wyse: full raw lanes FD3C/D value F2 on corresponding side vs F6/FE idle, FD3E/F 04 vs 00. FC40/FE40 and FC70/FE70 register +7 changes 20->64 on transmitting side when full; peer FC80/FE80 +7 becomes 04. Endpoint windows mirror sides; actual burst/partition control not verified.
## v2 instrumentation and hardware state
New patch at E2E5-E337, 83-byte routine, changes 76 bytes at NOR 04E5-0537 relative to v1. Allows MMIO writes FC00-FFFF; host tool permits FD31, FD34-39, FC/FE:40-AF only, with expected value and readback. Read mode unchanged. Write mode wLength=1, wValue 7B00|value, wIndex full address. v2 Ghidra verification 276 cases passed.
Flashed first block only; original v1 block hash e53776025bccc64cafab878966f5d2acb0b6f5b174c993fac8d06301f2eacbbe, v2 block 064abd897c35a3f0c26dbd07cd723446685e5f36cca7a116df685991db7da606. Full post-write NOR verified SHA256 354ded2b236b1b5b67c154440e56fe900e5af1e5bfda7be3754bb568c17737ac. Remote cable-port disable on Asus usb4-port1 and USB2 peer usb3-port1, Wyse usb2-port6 and USB2 peer usb1-port2, disconnected both hosts then reenabled; v1 still active, so VBUS was not removed. All four disable values restored 0. Both storage interfaces unbound to read flash; RNDIS bound again. Need physical cold cycle.
v2 source, image, manifest, rollback tool under fifo-lab/v2; Ghidra project ghidra/juc500-fifo-lab-v2/Lab, script scripts/JucFifoLabV2Verify.java. Benchmark executables removed both hosts.
## Next
After physical cold boot confirm v2 signature, capture FD31 baseline. Try 05 then 03 with no traffic and measure 3-channel fill/drain both directions, restore 04 after each. If capacity changes, determine encoding and test full directional bank split 0/8 or 8/0, then evaluate upper bits for independent direction allocation. Disable RNDIS drivers before tests. Test throughput and burst behavior only after confirming allocation. If FD31 does not latch or capacity unchanged, analyze endpoint configuration and additional registers; avoid assuming the interpretation. No cross-direction SRAM remap yet.
