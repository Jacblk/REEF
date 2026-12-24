"""Check CLI coverage across the local console, service bridge and renderer request sites."""

import argparse
import ast
import inspect
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from reef import brains, members
from reef.core import operator_parser
from tools import reef_desktop_bridge as bridge
from tools import reef_maintenance as maintenance


def inventory():
    direct = next(a.choices for a in operator_parser()._actions if a.dest == "action")
    service = next(a.choices for a in direct["service"]._actions if a.dest == "command")
    requests = json.loads(subprocess.check_output(
        ["node", "scripts/renderer-actions.cjs"], cwd=ROOT / "desktop"))
    if "snapshot_bundle" in requests:
        tree = ast.parse(inspect.getsource(bridge.fetch_snapshot_bundle))
        for call in ast.walk(tree):
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "request" and call.args and isinstance(call.args[0], ast.Constant)):
                requests.setdefault(call.args[0].value, []).append("bridge.fetch_snapshot_bundle")
    standalone = {prefix + "." + name for prefix, module in (("registry", members), ("agent", brains))
                  for argument in module.operator_parser()._actions if argument.dest == "action"
                  for name in argument.choices}
    return set(direct) - {"service"}, standalone, set(service), requests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="Print matching UI sources for each command")
    args = parser.parse_args()
    local, standalone, service, requests = inventory()
    copy = json.loads((ROOT / "desktop/electron/bridgePolicy.json").read_text(encoding="utf-8"))
    expected = bridge.bridge_policy()
    gaps = {
        "Bridge policy": {key for key in copy.keys() | expected.keys() if copy.get(key) != expected.get(key)},
        "Unknown bridge actions": (bridge.CONTROL_ACTIONS | bridge.OBSERVATION_ACTIONS | bridge.SLOW_ACTIONS)
                                  - bridge.ALLOWED_ACTIONS,
        "Linux forms": (local | standalone) - maintenance.COMMANDS.keys(),
        "Unknown forms": maintenance.COMMANDS.keys() - (local | standalone),
        "Bridge": service - bridge.CORE_ALLOWED_ACTIONS,
        "Renderer": service - requests.keys(),
        "Unroutable requests": requests.keys() - bridge.ALLOWED_ACTIONS - {"preview_login_approve"},
    }
    if args.list:
        for action in sorted(local | standalone):
            print(action, "Linux maintenance" if action in maintenance.COMMANDS else "MISSING")
        for action in sorted(service):
            print(action, ", ".join(requests.get(action, ["MISSING"])))
    print(f"{len(local)} Core direct commands, {len(service)} service commands, {len(standalone)} standalone commands")
    for label, missing in gaps.items():
        print(label, len(missing), *sorted(missing))
    return int(any(gaps.values()))


if __name__ == "__main__":
    raise SystemExit(main())
