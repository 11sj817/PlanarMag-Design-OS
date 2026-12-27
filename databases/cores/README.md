# Cores database (empty seed)

No core geometry/material records have been promoted into this directory in V0.1.

Rules for populating:
- Each record needs source (manufacturer datasheet + revision/date/page), units, geometry parameters (`Ae`, `le`, `Ve`, `Wa`/winding window, dimensions), material grade, gap/al value and `Provenance`.
- Separate `MANUFACTURER_CONFIRMED` catalog values from `PAPER_SIMULATION`/`FITTED`/`PENDING` values.
- Do not copy numerical values from memory. Attach the datasheet reference/hash.
