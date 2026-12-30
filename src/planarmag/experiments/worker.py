"""One native call in an owned directory. Publish the exit record after releasing the solver."""
from __future__ import annotations

import os
import sys
import time
import traceback
from pathlib import Path

from planarmag.experiments.campaign import ROOT, fingerprint, identity
from planarmag.experiments.terminal_checks import read
from planarmag.solvers.maxwell.terminal import save, solve


def main(folder, project):
    job = read(folder/'job.json')
    started = time.monotonic()
    code = 1
    try:
        case, spec = job['case'], job['spec']
        if job != identity(spec, case, project):
            raise ValueError('input changed before launch')
        if case.get('backend') == 'plecs':
            sys.path.insert(0,str(ROOT/'scripts'))
            from planarmag.solvers.plecs.hot_window import acquire
            acquire(folder,spec,project)
        elif case.get('backend')=='spps':
            from planarmag.solvers.maxwell.spps import solve_winding
            solve_winding(folder,spec,case)
        elif spec.get('rim', {}).get('selection') == 'transition_bands':
            from planarmag.solvers.maxwell.transition_bands import solve_bands
            solve_bands(folder, spec, case)
        elif 'rim' in spec:
            from planarmag.solvers.maxwell.rim import solve_rim
            solve_rim(folder, spec, case)
        elif not case['hz']:
            from planarmag.solvers.maxwell.conduction import solve_dc
            solve_dc(folder,spec,case)
        else:
            solve(folder)
        if job != identity(spec, case, project):
            raise ValueError('input changed during solve')
        code = 0
    except Exception:
        traceback.print_exc()
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        save(folder/'exit.json', {'key':fingerprint(job),'pid':os.getpid(),'code':code,
                                  'elapsed_s':time.monotonic()-started})
    return code


if __name__ == '__main__':
    raise SystemExit(main(Path(sys.argv[1]).resolve(),Path(sys.argv[2]) if len(sys.argv)>2 else None))
