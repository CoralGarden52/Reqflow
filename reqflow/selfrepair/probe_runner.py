"""Standalone trusted probe bootstrap, executed with Python -I in a sandbox.

Probe scripts are operator-owned files outside the repair checkout. They expose
check(evidence); True is success, AssertionError is a reproduced contract failure.
All other failures (including import/timeout/configuration) are infrastructure errors.
"""
import importlib
import json
import os
import runpy
import sys
from pathlib import Path


def main():
    root, script, evidence_path, report_path = map(Path, sys.argv[1:5])
    root = root.resolve()
    sys.path.insert(0, str(root))
    os.chdir(root)
    outcome = {"status": "error", "origin": None}
    try:
        # find_dotenv() walks source parents, so a nested worktree could discover
        # the main checkout's .env even with link=[]. Disable dotenv before any
        # candidate imports, including on older python-dotenv releases.
        import dotenv

        os.environ["PYTHON_DOTENV_DISABLED"] = "1"
        def no_dotenv(*args, **kwargs):
            return False

        dotenv.load_dotenv = no_dotenv
        dotenv.main.load_dotenv = no_dotenv
        package = importlib.import_module("reqflow")
        origin = Path(package.__file__).resolve()
        if not origin.is_relative_to(root):
            raise RuntimeError("candidate imported from the wrong checkout: " + str(origin))
        outcome["origin"] = str(origin)
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        if str(script) == "health":
            result = True
        else:
            result = runpy.run_path(str(script))["check"](evidence)
        if result is not True:
            raise RuntimeError("probe must return True after its assertions")
        for name, module in list(sys.modules.items()):
            path = getattr(module, "__file__", None)
            if name.startswith("reqflow.") and path and not Path(path).resolve().is_relative_to(root):
                raise RuntimeError("mixed source versions: " + name)
        outcome["status"] = "passed"
    except AssertionError as exc:
        outcome.update(status="assertion_failed", error=str(exc))
    except Exception as exc:
        outcome["error"] = f"{type(exc).__name__}: {exc}"
    # A baseline assertion is meaningful only when it ran against the requested
    # source too. Do not let a failing probe bypass submodule origin checks.
    for name, module in list(sys.modules.items()):
        path = getattr(module, "__file__", None)
        if name.startswith("reqflow.") and path and not Path(path).resolve().is_relative_to(root):
            outcome.update(status="error", error="mixed source versions: " + name)
    Path(report_path).write_text(json.dumps(outcome, ensure_ascii=False), encoding="utf-8")
    return 0 if outcome["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
