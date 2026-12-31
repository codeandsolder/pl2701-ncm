# V7 full-range burst laboratory
Programmed and full NOR verified; V6 remains active until cold reconnect.
See ../../captures/20261205-oneway/RESULTS.md for measurements, hashes, tests and next commands.
Generator build.py, manifest, exact pre/post sector files, verified Ghidra image and logs, restricted mmio-fullburst.c and nor-apply-fullburst.c retained. Selector17F0=40, packed17F1=OUT|(IN<<4). Set packed byte before enable; clear enable before packed byte. Trace selectors unchanged. No legacy V6 burst encodings. Firmware update already complete, do not flash again.
