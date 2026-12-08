#!/usr/bin/env python3
"""What REIN 3.0's task-level test selector picks for an Angular-shaped repo (read-only probe of lib/affected.py).

Builds a throwaway repo shaped like PROXIMA's Angular apps (`ng test`, sibling *.spec.ts, a service used by a
component the service's own spec does not cover, templateUrl/styleUrl resources) and asks `affected.compute`
what runs for typical changes: undeclared (what 3.0 detects) and with a declared template.
Usage: angular_probe.py REIN_LIB WORKDIR
"""
import json
import os
import subprocess
import sys

lib, work = sys.argv[1:3]
sys.dont_write_bytecode = True
sys.path.insert(0, lib)
import affected  # noqa: E402

root = os.path.join(work, "ng-fixture")
files = {
    "package.json": json.dumps({"name": "ng-fixture", "scripts": {"test": "ng test --watch=false"},
                                "devDependencies": {"@angular/cli": "21.0.0"}}),
    "src/app/price.service.ts": "export class PriceService { total(n: number) { return n * 2; } }\n",
    "src/app/price.service.spec.ts": "import {PriceService} from './price.service';\n",
    "src/app/cart.component.ts": "import {PriceService} from './price.service';\n@Component({templateUrl: './cart.component.html', styleUrl: './cart.component.scss'})\nexport class CartComponent {}\n",
    "src/app/cart.component.html": "<p>{{ total }}</p>\n",
    "src/app/cart.component.scss": "p { color: red; }\n",
    "src/app/cart.component.spec.ts": "import {CartComponent} from './cart.component';\n",
    "src/app/util.ts": "export const x = 1;\n",
    "public/i18n/es.json": "{}\n",
}
os.makedirs(root, exist_ok=True)
for name, text in files.items():
    path = os.path.join(root, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
subprocess.run(["git", "init", "-q", root], check=True)


def show(label, resolved, changed):
    result = affected.compute(root, resolved, changed)
    print(f"{label:58} mode={result['mode']:5} strategy={result['strategy'][:46]!r}")
    print(f"{'':58} targets={result['targets']} {('reason: ' + result['reason']) if result['reason'] else ''}")


detected = {"commands": {"test": "pnpm test", "testOne": "npx ng test --watch=false --include={target}"}, "packageManager": "pnpm",
            "language": "node"}
declared_tests = {**detected, "gate": {"affected": "npx ng test --watch=false --include {tests}"}}
declared_files = {**detected, "gate": {"affected": "npx ng test --watch=false --include {files}"}}
bare = {"commands": {"test": "pnpm test"}, "packageManager": "pnpm", "language": "node"}
print("strategy chosen with nothing declared, test = `pnpm test` (package script `ng test`) and detected testOne:",
      affected.strategy(detected, root))
print("strategy chosen with nothing declared and no testOne:", affected.strategy(bare, root))
print()
cases = [("edit a service (its spec exists; cart.component imports it)", ["src/app/price.service.ts"]),
         ("edit a component template (html resource)", ["src/app/cart.component.html"]),
         ("edit a component stylesheet (scss resource)", ["src/app/cart.component.scss"]),
         ("edit a source with no sibling spec", ["src/app/util.ts"]),
         ("edit a translation JSON", ["public/i18n/es.json"])]
for title, resolved in (("DETECTED (nothing declared)", detected), ("DECLARED gate.affected with {tests}", declared_tests),
                        ("DECLARED gate.affected with {files}", declared_files), ("NO testOne, nothing declared", bare)):
    print("==", title)
    for label, changed in cases:
        show(label, resolved, changed)
    print()
