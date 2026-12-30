"""Request an expired PM020 solve to stop through its existing, project-bound COM object."""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from pathlib import Path


def load(path):
    return json.loads(path.read_text(encoding='utf8'))


def stop_if_owned(desktop, stage, pid):
    # Never dispatch an application by name. The solver may be busy or already be exporting.
    if desktop.GetProcessID() != pid or list(desktop.GetProjectList()) != ['Coupon']:
        return 'unmatched session'
    project = desktop.GetActiveProject()
    if project.GetName() != 'Coupon' or Path(project.GetPath()).resolve() != stage:
        return 'unmatched project'
    if (not desktop.AreThereSimulationsRunning() or (stage / 'solve.json').exists()
            or (stage / 'exit.json').exists() or not (stage / 'Coupon.aedt.lock').is_file()):
        return 'no active solve'
    return str(desktop.StopSimulations(False))


def request_stop(stage, key):
    job = load(stage / 'job.json')
    signature = hashlib.sha256(json.dumps(job, sort_keys=True, allow_nan=False).encode()).hexdigest()
    if signature != key or 'rim' not in job['spec'] or not (stage / 'readback.json').is_file():
        return 'missing ownership evidence'
    if time.time() - (stage / 'job.json').stat().st_mtime < job['spec']['budget']['case_s']:
        return 'budget not expired'
    rb = load(stage / 'readback.json')
    pid = rb['pid']
    version = job['spec']['solver']['aedt']
    if not isinstance(pid, int) or pid <= 0 or rb['aedt'] != version or rb['solution_type'] != 'AC Magnetic':
        return 'unmatched native readback'
    import pythoncom
    from win32com.client import Dispatch

    context = pythoncom.CreateBindCtx(0)
    table = pythoncom.GetRunningObjectTable()
    pattern = rf'ElectronicsDesktop\.{re.escape(version)}(?:\.\d+)?:{pid}$'
    for moniker in table.EnumRunning():
        if re.fullmatch(pattern, moniker.GetDisplayName(context, moniker)):
            existing = table.GetObject(moniker).QueryInterface(pythoncom.IID_IDispatch)
            return stop_if_owned(Dispatch(existing), stage, pid)
    return 'owned COM object unavailable'


if __name__ == '__main__':
    print(request_stop(Path(sys.argv[1]).resolve(), sys.argv[2]))
