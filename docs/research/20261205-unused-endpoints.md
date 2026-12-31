# Unused endpoint overhead: live V9b — 2026-12-05

Asus direct 4-1 and hub 6-2.3, both SuperSpeed. Cold reconnect activated
exact programmed V9b. Both overlay padding bytes (159,399) changed and
restored via actual CODE readback. Live loader validated on hardware;
no flash operations during these experiments.

## Controlled configurations

Three 512 MiB/dir fully verified duplex runs per condition, DMA, 64 KiB
URBs, depth8, stock FD31=04. See raw logs and summarize.py/summary.json.

- Stock 11 advertised endpoints, all normal drivers bound: 4.691/4.691/4.681.
- Same descriptors, RNDIS/MSC/HID drivers unbound: 4.565/4.565/4.562.
- Rebound: 4.607/4.602/4.444.
- Four raw endpoints only: 4.697/4.692/4.682.
- Primary raw pair only: 4.667/4.652/4.680.
- Primary raw pair, 14 nonraw hardware slots number/type fields zero:
  4.692/4.678/4.684.
- Stock restored: 4.591/4.689/4.535.
- Final settled after DMA experiment: 4.629/4.617/4.684.

No meaningful gain by removing endpoints or drivers. Run order was
not randomized and unrelated workloads introduce variation, so the
small negative change from unbinding is not necessarily causal.

Raw-only overlay preserves interface numbers: interfaces 0..4 have
vendor class and zero endpoints; interface5 retains exact original raw
descriptor bytes. 0x41 ->115-byte config (four raw), 0x42 ->89-byte
config (primary only). 1088 Ghidra selector/bank/request/length checks.
Both ports returned exact descriptor bytes and Linux cached the reduced
endpoint sets after targeted one-port-at-a-time SS/HS companion
disable/enable cycles. Both remained5000M; no other hub devices disturbed.
Mode 0 and default overlay restored, original251-byte configs compared
exact, original RNDIS/MSC/HID drivers bound. No manual reconnect.

Internal register test: all seven nonraw slots in each FC/FE bank had
+0 endpoint number and +2 type zeroed after preflight exact match.
All 14 verified zero before and after transfer; all original values
restored. Does not prove every associated class/arbiter/DMA resource
was powered down. The secondary raw pair remained internally configured.
Other shared FIFO/DMA registers unchanged. No significant gain.

## Clock and DMA follow-up

Clock overlay applied/restored with no reboot. 64 valid snapshots over
15.913 s: effective Timer0 rate 4,979,792.9 Hz, endpoint timestamp-bracket
bounds 4,979,637.3–4,980,365.7 Hz; effective ISR cadence995.983 Hz.
Median bracket437us; max fit residual6512 ticks. Includes ISR dead time,
not a precision free-running oscillator calibration. Raw CSV and fit JSON
in live-overlay/experiments/clock.

Atomic DMA: MSC interfaces unbound, exact stock route/idle guards.
Source XDATA1000 has7 nonzero bytes. Status D1, last FD54=01, remaining
outer poll counter8; local completion bit set but IN85 timed out with
zero bytes. Registers restored and EP0 responsive. Exact default overlay
restored; MSC rebound. Initial raw regression4.098 overlapped automatic
USB reset and storage enumeration (kernel log), so excluded from settled
comparison. Three later runs confirm recovery.

## Conclusion

Host endpoint contexts and unused nonraw endpoint mappings are not the
dominant bottleneck. Prior packet-credit/turnaround hypothesis remains.
V9b overlay hot-swap and targeted descriptor reenumeration eliminate
manual reconnect for ordinary experiments. Local DMA delivery remains
unproven; need inspect endpoint handoff and DMA completion meaning.
