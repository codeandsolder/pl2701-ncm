# V9 volatile descriptor-hook loader candidate
NOT FLASHED. V8 still running and recovered after Asus reboot.
Goal: avoid NOR writes and cold boot between descriptor-hook experiments.
V9 replaces the V8 ISO helper with a resident guard and commit routine;
V7 full-range bulk descriptor controls and V5 eleven trace modes retained.
This is a fixed 160-byte patch aperture, not a general MCU reset or arbitrary
whole-image loader. Additional regions require explicit design.
- 17F0=50 stages, 51 requests commit, 52 success, 53 failed.
- 1600..16FF XDATA stage page; first160 bytes copied to CODE F200..F29F.
  This overlaps old trace samples, so stage and trace operations serialized.
- E0CA points to resident guard at EFFE. During loader states50..53,
  or if internal latch17F2 nonzero, bypass hook to stock EP0 sender7EFD.
- Main-loop dispatcher checks51, masks interrupts, sets failure latch,
  preserves PCON, maps code writes using PCON bit4, copies exactly160 bytes,
  restores PCON, verifies all160 with MOVC, clears latch only on success.
  IE/ACC/PSW/DPTR/B restored. Host write gate cannot access latch17F2.
  On failure keep descriptor hook bypassed. Host reads back CODE before
  clearing selector. On cold boot normal RAM initialization clears latch.
- Ghidra: 4096 descriptor cases,16 write boundaries,1020 ordinary
  selector/bank trace cases including44 full captures,16 bounded copy
  cases (success, first/middle/last mismatches x4 banks). 5148 total.
  The emulator models CODE and EXTMEM separately, not PL2701 PCON aliasing:
  checks exact MOVX destination bytes, guards, masking, state transitions,
  and MOVC comparison; DOES NOT prove actual hardware code-RAM writes.
- probe-loader.c compiled with strict warnings. Initial hardware proof:
  exact V9 fingerprint, exact known 160-byte hook preimage, stage and
  readback, commit only an inert final padding byte 00->5A, MOVC verify,
  restore original via same loader. No flash/MCU restart between commits.
  Failure leaves hook disabled; do not clear selector blindly.
- Candidate NOR image full SHA256 and changed sector counts in manifest.
  Exact V8 prior sectors retained. No flash writer prepared or executed.
  First activation still requires a genuine cold boot unless a real
  internal reset is found. V8 remains available as known-good rollback.
