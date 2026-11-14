"""Entry point for the standalone Windows workbench and its analysis workers."""
import sys

if sys.argv[1:2] == ["--layoutcheck-worker"]:
    from density.precision import run_worker_files
    if len(sys.argv) != 4:
        sys.exit(2)
    sys.exit(run_worker_files(sys.argv[2], sys.argv[3]))

from editor import main

main()
