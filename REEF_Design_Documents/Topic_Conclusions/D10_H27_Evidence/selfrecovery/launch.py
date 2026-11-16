import os, subprocess, sys
from pathlib import Path
here = Path(__file__).resolve().parent
cut = sys.argv[1]
log = open(here / "accept.log", "wb")
proc = subprocess.Popen([sys.executable, "-B", "service.py", "accept", "--cut", cut],
                        cwd=str(here), stdout=log, stderr=subprocess.STDOUT,
                        stdin=subprocess.DEVNULL, start_new_session=True)
(here / "pid.txt").write_text(str(proc.pid) + "\n")
