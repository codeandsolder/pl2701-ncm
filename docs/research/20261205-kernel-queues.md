# Independent kernel USB queues — 2026-12-05

Asus; PL2701 0711:7500, both SuperSpeed, direct 4-1 and hub 6-2.3.
Firmware V8 active, stock FIFO allocation.
Payload endpoints 08/89, eight 64 KiB URBs. Metadata 0A/8B, eight 4 KiB URBs.
C kernel module and test tools built through managed sccache, W=1.

- Payload-only 256 MiB each direction: 4.679 Gbit/s.
- Metadata-only 64 MiB each direction: 1.582 Gbit/s.
- Odd tails 1 MiB + 137 bytes each, reads of 4093 bytes: exact.
- All four flows verified: 1 GiB per payload flow, 256 MiB per metadata flow.
  Common interval 3.823674 s; aggregate 3.222 Gbit/s, payload 2.131,
  metadata 1.090. Saturated second queue is not useful for payload striping.
- Loaded metadata echo, 2 GiB verified per payload direction:
  100/998/4428/5145 exchanges per second, payload
  4.655/4.651/4.624/4.627 Gbit/s. Echo is 64 bytes.
  Loaded p50 166.83/161.21/172.84/194.62 us; p95 271.18/240.89/254.80/259.06 us.
  All recorded loaded echoes are inside the common payload interval.
  64-byte metadata record per 64 KiB payload at 2.3 Gbit/s requires
  about 4387 exchanges/s. Dedicated queue meets this rate in this test.
  No hard real-time claim (millisecond-scale outliers).
- Both queues on both ends passed unbind/rebind lifecycle tests.
  After rebind 256 MiB per direction: 4.675 Gbit/s.
- Actual USB device reset on idle direct end: both pending readers returned
  EPIPE; old operations failed, fresh opens succeeded. Subsequent 256 MiB
  per direction: 4.627 Gbit/s. Both ends still running V8 (no MCU NOR reload).
- Last raw libusb regression with module unloaded, eight 64 KiB DMA URBs:
  4.564 Gbit/s, 256 MiB verified per direction; ordinary RNDIS/MSC bound.

Raw log/CSV data retained here. Run uv run --no-project python summarize.py
for a reproducible summary; percentiles use lower order statistic.
