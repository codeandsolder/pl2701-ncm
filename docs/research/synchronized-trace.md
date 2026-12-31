# Synchronized forwarding FIFO trace and isolated-packet controls — 2026-12-05

## Current interpretation (supersedes initial four-engine interpretation)
**FC87 and FE47 are two high-byte views of the forward FIFO remaining count; FE87 and FC47 are the reverse pair.** OUT registers carry extra flags (mask low five bits for count). This is supported by isolated packets with no destination receive queued, not just correlation during saturation. Do not treat the OUT count as a measurement of physical USB ingress. The two IN counters, associated with different directional FIFOs, do support overlapping active serialization at ~500 MB/s each; the four-count trace is not four independent physical packet engines. Neither cut-through vs store-and-forward nor exact ACK/credit timing is established by these registers.

## Synchronized traces
Two six-read variants (sync alternating FC/FE banks, inout alternating IN/OUT on one bank) and two eight-read variants (four and four-reverse, two passes of all four high counts). Read-only MMIO; timer bracket; exact default descriptor hook retained. All four pass 2040 mocked selector/register bank/latch checks. The compact Rn scratch approach was replaced by direct scratch addressing after Ghidra direct IRAM/Rn alias mismatch. Eight live campaigns, 512 captures each, 64 GiB verified raw payload, every traffic trace inside common RX window.
- Alternating sample interval ~200 ns; same-bank difference ~400 ns, low byte decrement 200 bytes. IN-IN paired full-slope observations: stock 889/4608 and 937/4608; hub-IN burst8 1307/4608 and 1297/4608.
- IN-IN high-count sandwich active overlap stock 18.12/17.32% versus independent 17.50/17.97%; burst8 29.32/27.71% versus 18.55/17.54%.
- Same-controller IN/OUT high-count active overlap stock 19.27/18.69% vs independent 19.21/18.74%; burst8 27.35/29.39% vs 16.35/17.89%. This compares the two directional forwarding FIFO views, not physical ingress/egress.
- Four-count strict-decrease witness stock 102/4864 for each order; burst8 169/4864 and 76/4864. Same-direction mirrored cross-port count activity strongly correlated (3.2–4.2x product of marginal strict-decrease probabilities). **This is now explained by mirrored FIFO counters.** Opposite-direction overlap is valid evidence of concurrent directional drain, not four-way serialization. Do not infer physical burst sizes.
- Stock duplex 4.610–4.662 Gbit/s during traces; burst8 4.493–4.661; forward unidirectional ~2.4→2.69 Gbit/s. No aggregate gain established.

## Isolated single packet
Two source-triggered read-only variants (forward/reverse), 2048-poll wait bound, 48 six-read groups after source count first differs from 20. Both pass 2052 mocked cases including first/last poll and timeout. Combined emulator invocation reached timeout after both PASS outputs; projects removed. Host claims both raw interface5, verifies known fixture and exact overlay, sends a single distinct 1024-byte packet, verifies every byte, validates idle before and after each trial. Independent async control and bulk submission. Early arm delay can miss source activity and return D2; not a payload failure.

| Condition | Forward captured/trials | Reverse captured/trials | Counter result |
|---|---:|---:|---|
| Receive preposted | 18/64 | 16/64 | all captured drain; 14/18 and 10/16 show paired partial counts |
| RX submitted 1 ms after TX | 64/64 | 64/64 | all captured stay source 24, destination 04 |
| RX delayed and OUT/control/trace completion explicitly verified before IN submission | 63/64 | 64/64 | all 127 captured stay source 24, destination 04 |

384 packets verified. Delayed RX confirmed source TX callback and trace completion before any receive submission, minimum observed TX completion-to-IN submission separation 577.736 us forward / 166.624 us reverse (scheduler delays vary); all full capture windows median 110.848 us. This falsifies treating OUT high/low count as physical ingress serializer progress. When destination IN is withheld, a successfully accepted source packet remains visible as 1024 bytes in both paired register views. With preposted destination, they descend together. Do not claim cut-through or measure independent receive timing from this mirrored count.

## Bank discovery and final regression
identify-banks.c discovers the two matching SuperSpeed devices, checks exact fixture and original overlay, claims interface5, sends one packet with no RX submitted, identifies OUT/IN mirror snapshot, then drains and verifies and checks idle. OUT slot +2 is 1e, IN +2 is 16. Initial guard wrongly expected 16 for OUT and stopped before sending; corrected and verified.
Current FC = hub 6:24 path 6-2.3 xHCI 04:00.4; FE = direct 4:6 path 4-1 xHCI 04:00.3. run-baseline.sh discovers both without hardcoded USB addresses or port paths, checks stock descriptors and bound RNDIS/MSC, tests FE→FC and reverse 512 MiB each, then three 512 MiB/dir duplex tests and verifies mirrored counts/idle again. Results 2.416/2.419 Gbit/s one-way; duplex 4.687/4.687/4.688 Gbit/s. All verified. Both links 5000M, default exact overlay, both descriptors OUT/IN bMaxBurst0, ordinary bindings. No NOR writes. No physical reconnect required.
Next: direct/direct on independent xHCI functions (if physically accessible; currently usb4 and usb6 each advertise two SS root ports, 4-1 occupied and 6-2 hub). Use new discovery tool to remap physical ends after moving cable. This isolates hub/scheduler effects; independent USB wire analyzer or new physical ingress-specific observable is needed to resolve ACK timing.
