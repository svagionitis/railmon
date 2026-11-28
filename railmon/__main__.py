"""Module entrypoint enabling `python -m railmon`."""

import sys

from railmon.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
