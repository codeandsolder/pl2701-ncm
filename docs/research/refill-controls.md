# Previously exercised FIFO controls, direct/direct — 2026-12-06

8KiB per direction, RNDIS detached, 256KiB TD depth8, one
64MiB/dir pilot plus two512MiB/dir runs per completed case.
Exact original overlay and six-byte control preimage verified.
|Register|Stock duplex Gbit/s|IN8 duplex Gbit/s|
|---|---|---|
|baseline|5.303/5.303|4.519/4.520|
|FD34 01->02|5.304/5.304|4.519/4.520|
|FD37 01->02|5.303/5.303|4.521/4.520|
|FD38 01->02|5.305/5.304|4.520/4.520|
|FD35 20->40|5.304/5.295|not tested|
|FD36 20->40|pilot5.300, long transfer interrupted|not tested|
IN8 repeat4.520/4.520, stock repeat5.291/5.293. No gain.
FD36 long test B1 TX seq1051 libusb status5 with actual length
262144. Cause not isolated. Initial recovery expected FD31=0
but observed FD31=4 (reason unknown); FD36 remained40.
Read-only inspect.c both bank views verified FD30..37
00 04 00 00 01 20 40 01; FC80 and FE40 full4KiB mirrored
head, reverse empty. recover-observed.c restores FD36=20
and resets only synthetic raw FIFOs via FD30 05/0A; all idle,
FD31=4, RNDIS rebound. Exact V9b and stock 5.146 verified.
Remaining IN8 tests only FD34/37/38 (no repeat FD36/35).
All completed data verified. Raw logs controls.log and
in8-controls.log. Do not retry size field changes without
new register evidence. Final partition4, descriptor0/0,
endpoint08/89, both normal drivers bound.
