import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def pytest_collection_finish(session):
    # Télémétrie d'éval : no-op hors harnais (ALCOVE_EVAL_LOG absent).
    log = os.environ.get("ALCOVE_EVAL_LOG")
    if not log:
        return
    files = sorted({Path(str(i.fspath)).name for i in session.items})
    with open(log, "a") as fh:
        fh.write(json.dumps({"files": files, "items": len(session.items)}) + "\n")
