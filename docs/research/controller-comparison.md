# Independent-controller benchmark — 2026-12-06

Physical cable remains FE4-1 and FC6-2, both AMD1022:1639.
Recovered previous interrupted control experiment and finished
missing IN8 controls; see ../refill-controls/RESULTS.md.
Initial peer-bench uses private fixture guard, 32 in-band
clock exchanges before/after; separate libusb process each
endpoint, coherent DMA, complete sequence/interior validation.
Pilot passed, initial shell rg pattern error corrected without
rerunning pilot. Main 512MiB/dir256KiB/depth8: A->B2.683,
B->A2.640, duplex5.149/5.139/5.147. Single-process
interleaved5.137/5.147/5.146. Shared-clock bounds include zero.
The portable version has
no private serial or firmware dependency; explicit serial,
active SS interface5 endpoint pair and SS companion validation,
root PCI ID/topology and advertised bMaxBurst logging.
Wrong serial rejected. Seven synthetic analyzer tests pass
including large clock offset and50ppm drift. 4GiB+64MiB
portable peer payload verified; main A->B2.693 B->A2.641,
duplex5.139/5.142/5.139, single process5.139/5.140/5.137.
Calibrated and shared-clock duplex differences <0.001Gbit/s.
No new physical throughput gain. Both peers PASS required,
clock bounds assume short-phase constant offset and affine
drift; corners sensitivity not rigorous interval.
Artifacts capture-local, capture-local-main, capture-public.
A literature search identified XillyUSB independent FPGA/controller timing measurements
https://xillybus.com/tutorials/superspeed-bulk-bandwidth-allocation
and FX3/xHCI docs; no relevant public PL2701 credit register spec.
Intel B150 and ASM3142 near460-475MB/s on different FPGA test,
controller diversity supports comparison, not direct cable prediction.
Both repo main worktrees clean and synchronized, PR6 merged,
no pending PRs. Next different xHCI silicon or physical protocol trace.

Final stock verification: FE4:41 FC6:65, FD31=4, FD34..39=01 20 20 01 01 00, raw idle, exact V9b, final 512MiB/dir5.132Gbit/s verified.
