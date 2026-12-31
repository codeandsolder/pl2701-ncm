# Design and test boundaries

The target is one PL2701 with two independent USB device controllers and one shared 8051. The Linux hosts do the Ethernet framing. The on-chip data path forwards a USB transfer to the opposite end. The MCU handles setup packets, alternate settings, reset and carrier. It never touches a TCP payload. A 5 Gbit/s Gen 1 link in each direction leaves 8 Gbit/s combined after 8b/10b coding, before USB framing and controller gaps. Earlier raw tests with these host controllers peaked near 5.32 Gbit/s aggregate.

## What is replaced

The chip exposes a 48 KiB main mask ROM, another 8 KiB bank window with uncertain purpose, and 8 KiB patch RAM at E000–FFFF. The stock SPI image places its patch at offset 0200. Its much larger virtual disk is independent of the executable patch. All addresses below are hexadecimal and specific to the captured mask ROM.

The ROM reset path clears XDATA, installs 80 default long jumps, loads any SPI patch, checks the header and trailer, then calls initialization hooks at B7E0. The main loop at B7F8 calls E02E and E031. The ROM implements the USB controller setup, interrupt handling, standard requests and control endpoint I/O.

| ROM slot | Use |
|---|---|
| E010, E013 | USB interrupt handlers. V9b retains its existing wrappers. The standalone model goes straight to the mask ROM. |
| E028 | In startup simulations, copy the per-cable six-byte seed from FFF4 to XDATA 17E0. Live installation stages it from the host. |
| E02E | Existing V9b resident loader in the lab. Default ROM return in the standalone model. |
| E031 | Poll carrier and service pending interrupts, then jump to ROM 42F0 for both controllers. |
| E067 | Handle network setup. Hand remaining standard requests back to the original USB stack. |
| E076 | Handle port resets, skipping the factory class dispatch. |
| E0E5 | In standalone mode save the reset event bits around the ROM controller initialization call. The default routine clears the port's entire event byte. V9b already preserves the reset events. |

In the standalone model E01F, E022, E025 and E0A3 skip legacy class registration. [standalone.py](../tools/standalone.py) builds the jump table from ROM entry addresses, with no executable bytes from either existing external patch. The first 16 bytes, jump table and four-byte trailer account for 260 bytes of the 8 KiB. An additional six bytes hold the seed. The standalone build currently has no update mechanism. It must remain a simulation experiment until device initialization, a programming path and independent recovery have been tested.

The lab build changes only [named CODE regions](../firmware/regions.def) and V9b's mutable F200–F38F overlay. The loader masks interrupts and temporarily sets PCON.4 to copy staged bytes to patch RAM. Its region table is checked against the host at link time. Each replacement is at most 255 bytes. Dispatch is quiesced before repurposing the legacy class code. The loader retains V9b's original EP0 diagnostics. These operations are specific to the lab image and unsuitable for untrusted hosts.

The current lab build also handles a read-only 64-byte page request for the active patch. The host checks the setup gate and the verifier through V9b before using this faster path, including before and after a port cycle. The original preimage, staging and recovery checks continue to use V9b. Each full check of the new active image takes 128 page requests plus four identification reads per end, compared with 1,024 small reads. Both ports still verify the complete 8 KiB. No page request is present in the standalone variant.

On compatible profile switches, the host reads the current staging buffer and writes only the differing bytes. It verifies all staged bytes and the old and new CODE region as usual. In the SDCC 4.6 build the parameter table sits in a 187-byte region. A repeat switch with the preceding region still in scratch takes 24 extra reads and just one or three data writes instead of 187. Initial installation and restoration always stage every byte.

## C, memory and calling conventions

SDCC uses large-model storage so additional variables go into XDATA. [link.py](../tools/link.py) rejects unexpected sections, internal RAM or bit allocations outside register bank 0, overlap with the ROM gates, and XDATA extending beyond 17DF. It packs sections into the allowed regions, verifies the IHX checksums and checks the linked symbol addresses. The actual firmware has no C runtime startup.

| SDCC 4.6.0 #16555 | Linked CODE incl. constants | XDATA allocated by linker |
|---|---:|---:|
| Measured lab revision, `bench-irq8` | 2,116 B | 134 B |
| Current lab revision | 2,240 B | 133 B |
| Standalone model, including USB 2 descriptors | 3,039 B | 145 B |

Lab sizes exclude the three new three-byte jumps. The standalone count excludes the boot metadata and jump table. Sizes also exclude fixed-address scratch, hardware buffers and ROM stack usage. In the Ubuntu 24.04 SDCC 4.2 build the current lab and standalone code use 2,380 and 3,224 bytes respectively.

[abi.asm](../firmware/abi.asm) is a small shim, 86 bytes in the lab and 62 bytes standalone. R4 carries the ROM's controller offset (0 for FC, 2 for FE). R7 carries the event. SDCC takes a byte in DPL. The ROM send routine at 7EFD takes a port in R3, a length in R4:R5 and an XDATA address in R6:R7. STALL goes to 67E7. In the lab only, the V9b diagnostic request takes a direct branch before any C code. The remaining firmware is C.

| XDATA | Purpose |
|---|---|
| 0100–0107 | ROM's serialized setup packet. Four-byte OUT data starts at 0168 or 0267. |
| 1000, 1400 | Notification DMA source buffers. |
| 1600–16FE | Staged patch region. Initial V9b overlay installation temporarily uses 1600–178F before new hooks are enabled. |
| 1700–17DF | Control reply buffer, state and SDCC scratch. |
| 17E0–17E5 | Seed for two stable locally administered unicast MACs. |
| 17E8–17EC | Interrupt counts, carrier and DMA timeout counter. |
| 17EF–17F2 | Region index, V9b selector, auxiliary byte and latch. |
| F000, F200 | EP0 controller FIFO windows in XDATA. These are separate from patch CODE. |
| FCxx, FExx | Device controller register banks. FDxx and FFxx also contain shared and controller-specific registers. |

## Network behavior

The mask ROM can spin forever on bit 5 of FC37 or FE37 between packets of a USB 2 descriptor. For the only multi-packet reply the standalone code now fills the first 64 bytes directly, waits at most 16,384 status reads and lets the ROM send the remaining 1–30 bytes. If the first completion never arrives, it stalls that request so the main loop can service both ports.

A controller reset can clear the ROM's saved SuperSpeed flag between preparing a 112-byte configuration and calling 7EFD. Both variants write this single SuperSpeed packet directly into F000 or F200 and pass a zero length to 7EFD for the final command. This keeps the ROM out of the USB 2 continuation loop even if a reset intervenes. The simulator tests the entire sequence on both ports.

- Configuration 1 contains a CDC-NCM communications interface and a data interface with alt 0 and alt 1. Bulk OUT 08 arrives as IN 89 at the peer. Interrupt IN 81 reports speed and carrier. The nominal speed of 2.5 Gbit/s in each direction is a link hint.
- The default uses NTB16, no CRC or optional controls, equal receive and transmit maxima, four-byte alignment, 15,360-byte blocks and up to 10 frames. Requests for an incompatible receive limit stall. The firmware cannot repack a block to fit a smaller peer. Use identical MTUs on both hosts.
- The [build settings](../firmware/settings.h) compute the number of untagged frames that fit the target MTU. Linux reserves 24 bytes for NTH16, the NDP16 header and the terminator. For each frame allow a four-byte table entry plus the IP packet, a 14-byte Ethernet header and two alignment bytes, rounding up to a multiple of four. Ten full frames at MTU 1500 need 15,224 bytes. Allow 15,112 bytes for four at MTU 3750 and 15,064 for two at MTU 7500. All three fit 15 KiB. Ending the block at the frame limit avoids leaving the next frame pending when the Linux USB queue stops. See the [queue test](../RESULTS.md#linux-transmit-queue-stress-test).
- At the same frame counts, the largest untagged MTUs that fit are 1512, 3812 and 7648. They use 15,344, 15,352 and 15,360 bytes respectively before optional padding. Adding one byte to any of these MTUs costs one frame per block. Linux reserves the whole pointer table even when fewer frames fit. The last frame needs no trailing alignment. When allocating the table Linux checks for four extra bytes beyond the first frame and its two alignment bytes. For a single 8,192-byte Ethernet frame the minimum is 8,226 bytes.
- The native C test checks each transition from one through 40 frames that fits NTB16, for every MTU from 1280 through 8178. It compares the build formula with a separate frame-by-frame calculation at the exact boundary and one byte short.
- `NCM_TARGET_MTU` selects the frame count at compile time. The descriptor still allows 8,192-byte Ethernet frames. Hosts that increase MTU above the target can hit the byte limit first. Both hosts must use the same MTU. The one-frame build and the 12-frame stress comparison override the calculated count explicitly.
- Both interfaces must be at alt 1 and the speed fields must match for carrier. The RAM build accepts SuperSpeed only. On a transition the firmware resets both FIFO directions and selects the measured primary allocation. On reset or physical speed loss it clears the affected alternate setting. DMA work for the interrupt endpoint is bounded and retried on later iterations.
- ROM code can process several requests between link polls. The firmware remembers activation of the data interface until it has flushed the FIFOs and scheduled fresh speed and carrier notifications. This covers a complete close and reopen between two polls.
- The standalone version also accepts two High Speed ports. Its 94-byte [USB 2 configuration](https://eater.net/downloads/usb_20.pdf#page=292) omits companion descriptors, uses 512-byte bulk packets and caps MTU at 1500. EP0 sends the configuration in two packets of 64 and 30 bytes. The simulated driver checks a nominal 200 Mbit/s hint. This is not a measured rate. Mixed speeds stay down because a 512-byte packet would terminate a SuperSpeed receive prematurely. The chip also reports zero in the speed field when a port disconnects, so the model keeps Full Speed carrier down.
- The MAC seed is the first six bytes of SHA-256 of the USB serial in ASCII. The lab loader uses the pinned serial hash. The standalone packer reads the serial string from the board header. Synthetic tests use a fixed seed. The firmware sets the locally administered bit, clears the multicast bit and assigns the last bit to the controller number.

## Verification levels

1. Native tests exercise the common C code with an XDATA model, including stalled DMA, delayed notifications, invalid setup packets, reset and bounded patch writes. The Python loader tests interrupt install and recovery at transaction boundaries.
2. uCsim executes the actual SDCC-linked instructions. Basic tests inspect ROM handoff registers, notification DMA lengths and staging boundaries. The physical mapping of PCON.4 is outside this simulator.
3. `rom-sim` adds the owner's mask ROM. It runs reset, default gates, timer initialization, controller setup, SPI detection, patch loading, post-load validation, initialization and the main loop. The simulator models the SD presence pin and the SPI controller's data and completion registers. With `TEST_BOARD` the ROM reads the original settings and the two 18-entry PHY tables from the saved board header. The test checks the SPI command, source, destination and length, supplies the 8 KiB DMA result and resumes execution. The PHY, DMA, FIFO state and link speed are memory models. Only the V9b tests include its patch. USB setup and OUT events use simulated external interrupts.
4. `rom-sim` also interrupts each end during a configuration reply, exercises an immediate data-interface reopen, and mixes 8- and 64-byte diagnostic reads before the previous callback returns. `rom-soak` inserts an emulator-only C harness into the unused bank window. It raises simultaneous USB interrupts, verifies 8 bytes of CODE on each port per iteration and checks the return status, selector, stack and carrier. The two ports traverse the patch in opposite orders. No commands go to the physical device.
5. The QEMU tests run stock Linux `cdc_ncm` in a diskless guest, using USB/IP only inside that guest. The usual driver handles both ports and generates actual NCM blocks. The harness checks the block headers, per-frame offsets and lengths, alignment, overlaps and negotiated limits before forwarding. The basic guests supply ROM standard replies in Python. `vm-test-rom` executes the standalone build with the captured mask ROM and models control-transfer boundaries. Timing comparisons measure the Linux driver and simulated link. The physical USB PHY, xHCI scheduler and FIFO service times are absent.
6. [Physical measurements](../RESULTS.md) use the actual hardware. The test guest cannot establish long-term reliability or performance on a real cable.

## Interoperability references

The configuration uses [USB CDC NCM](https://www.usb.org/sites/default/files/NCM11.pdf) in NTB16 mode. [Linux cdc_ncm](https://codebrowser.dev/linux/linux/drivers/net/usb/cdc_ncm.c.html) handles small blocks with a timer and accepts a split speed notification. The [Microsoft sample driver](https://github.com/microsoft/NCM-Driver-for-Windows/blob/48d93213022dce92d518adc60c91fbbb0beab498/host/device.cpp#L766-L806) reads the speed fields from a single notification buffer. Sending all 16 bytes in one interrupt transfer also avoids relying on Linux's split-packet handling. Windows binding remains untested.

See the [PL2701 product brief](https://www.prolific.com.tw/wp-content/uploads/2025/05/PL2701-Product-Brochure-20141030.pdf), [USB 3.2 signaling description](https://fabiensanglard.net/usbcheat/usb3.2.pdf#page=79) and [Linux USB/IP protocol](https://docs.kernel.org/usb/usbip_protocol.html) for background.
