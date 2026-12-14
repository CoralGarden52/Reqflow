"""Fresh process entry; this file runs independently of candidate imports."""
import sys

sys.path.insert(0, sys.argv[1])
from reqflow.selfrepair.worker import main

if __name__ == "__main__":
    main()
