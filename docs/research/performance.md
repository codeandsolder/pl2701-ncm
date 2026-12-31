# PL2701 throughput and FIFO characterization — 2026-12-03
## Measurements
Asus Ryzen 4900HS, Wyse N4100, both USB SuperSpeed, one physical lane each direction. 512 MiB per lane, asynchronous libusb, repeated deterministic chunk checked byte for byte.
| Mode | Asus to Wyse Gbit/s | Wyse to Asus Gbit/s |
|---|---:|---:|
| 64 KiB x32 | 2.703 | |
| 256 KiB x16 | 2.722 | 1.299 |
| 256 KiB x32 | 2.721 | |
| 1 MiB x8 | 2.730 | |
| Full duplex primary, per-lane active interval | 2.673 | 1.397 |
| U1/U2 disabled on Wyse | 2.726 | 1.300 |
| DMA buffers, Wyse process pinned CPU3 | 2.720 | 1.251 |
| Secondary 256 KiB x16 | 0.695 | |
Equal-length duplex run aggregate over full combined interval 2.793 Gbit/s; faster lane ends first. Do not equate sum of per-lane active rates with measured instantaneous aggregate. DMA test also changed CPU affinity. LPM restored. Mixed native RNDIS plus primary raw forward: raw 2 GiB averaged 1.663 Gbit/s, TCP about 0.59 Gbit/s during stable overlap; TCP shutdown stalled, processes and temporary addresses cleaned. Not a clean aggregate result.
## FIFO capacity
rawbench/fifo-probe.c sends without receiver until 500 ms timeout, then drains exact accepted count with payload check. Both directions and both fill orders: primary OUT08 to peer IN89 4096 bytes; secondary OUT0A to peer IN8B 1024 bytes. No residual payload. Manufacturer brochure depicts separate directional 8 KiB banks each split between two FIFOs with complementary sizes; no cross-direction bank reassignment documented. Observed acceptance capacity is not proof of total SRAM allocation.
## Register and descriptor leads
FD30 likely reset flags (E883, 3F42, 3F56, 48B9, 4964); FD32/33 one-hot command candidates. FD3A-D status/ready candidates. FD34-39 initialized by EE8B, also used in ROM 470B,4733,4746,475A,4770,4795. SuperSpeed link handlers 26F3 and 2AD7 write FD35/36 and FD39 to 0x20 rather than 0x10. Packet-size or threshold interpretation plausible, not verified. FD31 has no direct DPTR immediate references in main ROM or installer patch. Endpoint mapping E939-E9C3 uses FC/FE windows, not proof of allocation register.
Compact descriptor tables in ROM, class initializer 6800 and descriptor-pointer paths to investigate. Raw endpoint entries (19 bytes: 3 x 5-byte speed-specific fields + 4-byte SS companion payload) at 516C,517F,5192,51A5, candidate bMaxBurst fields at 517B,518E,51A1,51B4. Live config reports bMaxBurst=0 for all raw and RNDIS endpoints. Changing advertised maximum alone does not establish hardware support.
## Next experiment
Physically swap ends while keeping Asus and Wyse hosts/ports unchanged; see if asymmetry follows cable side or host. Then test larger primary FIFO within each direction and 4/8-packet bursts only after allocation/threshold registers are identified. No flash modifications in this turn. No actual cross-direction FIFO reassignment or burst modification tested.
Sources: rawbench/asyncbench.c, asyncbench-dma.c, fifo-probe.c, reconstructed ROM and refined.asm. Manufacturer https://www.prolific.com.tw/wp-content/uploads/2025/05/PL2701-Product-Brochure-20141030.pdf

## 2026-12-04 — sequence-checked duplex benchmark
New rawbench/asyncbench-ordered.c checks each submitted transfer's sequence at both ends of the buffer, lane-specific payload and ordered completions, and measures completed bytes in the exact common interval between both lanes' first and last completions. It also permits different total bytes per lane. Both hosts compiled with -std=c17 -O3 -Wall -Wextra -Werror.
256 KiB chunks, 16 outstanding per lane; standalone 512 MiB runs: Asus→Wyse 2.722 Gbit/s, reverse 1.294 Gbit/s. Duplex 512 MiB forward + 256 MiB reverse: common interval Asus 1.469393 s, forward 2.669, reverse 1.460, total 4.129 Gbit/s; Wyse 1.469610 s, same directional rates, total 4.128 Gbit/s. All bytes and sequence markers verified. This supersedes previous unequal-duration aggregate inference; no firmware or register changes.
At 23:29 local, v2 fingerprint still inactive (Asus Bus 004 Device 015, SuperSpeed). No FD31 write attempted. Automated first-stage partition test in ../rom-diagnostic/fifo-lab/v2/partition-sweep.sh; baseline, 05, 03, restored baseline; measures all three lanes in both directions and both orders; requires active v2 and serial/speed checks before changing driver or MMIO. Syntax checked. Live sweep blocked on actual MCU cold boot. Do not treat logical port disable as power removal.
