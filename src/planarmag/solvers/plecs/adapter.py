"""PLECS system-simulation adapter: environment probe and file inspection only."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any


def probe_plecs_environment() -> dict[str, Any]:
    roots = [Path(r"D:\PLECS"), Path(r"C:\Program Files\PLECS"), Path(r"C:\Program Files\Plexim")]
    exes: list[str] = []
    for root in roots:
        if not root.exists():
            continue
        for name in ("PLECS.exe", "PLECS_server.exe"):
            cand = root / name
            if cand.exists():
                exes.append(str(cand))
    example_dir = Path(r"D:\PLECS\examples")
    return {
        "capability": "M09_PLECS",
        "status": "INSTALLED_UNVERIFIED_AUTOMATION" if exes else "NOT_FOUND",
        "live_simulation_executed": False,
        "executables": exes,
        "examples_dir_exists": example_dir.exists(),
        "documented_in_pm_dos": (
            "No verified non-interactive PLECS batch invocation is established in V0.1. "
            "The native sibling LLC16K.plecs project exists, but launching it is outside V0.1 automation."
        ),
        "contract": {
            "inputs": ["OperatingPoint", "Lm", "Lr", "Cr", "turns_ratio", "parasitic_R_ac"],
            "outputs": ["phase_current_waveforms", "i_rms_by_winding", "harmonics", "P_loss", "ZVS_margin"],
            "gate": "A PLECS waveform may be used by the data factory only after a run manifest "
            "(model hash, solver settings, stop time, version, log hash) is stored.",
        },
    }


def inspect_plecs_header(path: str | Path) -> dict[str, Any]:
    """Read the top-level header of a native .plecs text model (no execution)."""
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    info: dict[str, Any] = {"path": str(p), "exists": p.exists(), "size_bytes": p.stat().st_size}
    for key in ("Name", "Version", "CircuitModel", "StartTime", "TimeSpan", "Timeout", "Solver", "MaxStep", "InitStep", "FixedStep"):
        m = re.search(rf"^\s*{key}\s+\"([^\"]*)\"", text, flags=re.MULTILINE)
        if m:
            info[key] = m.group(1)
    info["model_hash_sha256"] = _sha256(p)
    info["executed"] = False
    return info


def _sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
