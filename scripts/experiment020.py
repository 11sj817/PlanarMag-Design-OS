"""Native source-checkout entry point for planarmag experiment."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from planarmag.cli import main

if __name__ == '__main__':
    raise SystemExit(main(['experiment', *sys.argv[1:]]))
