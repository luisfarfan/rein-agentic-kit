"""Angular source impact fixtures run with a locally installed TypeScript compiler."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "rein" / "lib"))

import affected

TYPESCRIPT = os.environ.get("REIN_TYPESCRIPT_FIXTURE", "")
CONFIG = {
    "commands": {"test": "mise run test", "testOne": "mise run test:one -- --include={target}"},
    "gate": {"affected": "angular"},
}
WORKSPACE = {
    "projects": {
        "app": {
            "root": "",
            "sourceRoot": "src",
            "architect": {
                "build": {"builder": "@angular/build:application", "configurations": {"development": {}}},
                "test": {"builder": "@angular/build:unit-test", "options": {"isolate": True}},
            },
        }
    }
}


@unittest.skipUnless(shutil.which("node") and TYPESCRIPT and Path(TYPESCRIPT, "package.json").is_file(),
                     "set REIN_TYPESCRIPT_FIXTURE to an installed TypeScript package")
class AngularSourceImpact(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")
        self.write(".gitignore", "node_modules/\n")
        self.write("angular.json", json.dumps(WORKSPACE))
        self.write("tsconfig.spec.json", json.dumps({
            "compilerOptions": {
                "module": "preserve", "paths": {"@app/*": ["./src/app/*"]},
                "experimentalDecorators": True, "resolveJsonModule": True,
            },
            "include": ["src/**/*.spec.ts"],
        }))
        angular = self.root / "node_modules" / "@angular" / "core"
        angular.mkdir(parents=True)
        os.symlink(Path(TYPESCRIPT).resolve(), self.root / "node_modules" / "typescript")
        (angular / "package.json").write_text('{"name":"@angular/core","types":"index.d.ts"}')
        (angular / "index.d.ts").write_text("export declare function Component(x: any): any;")
        self.write("node_modules/@angular/build/package.json", '{"name":"@angular/build","version":"22.2.4"}')
        self.write("src/app/leaf.ts", "export const message = 'leaf';")
        self.write("src/app/helpers.ts", "export {message} from '@app/leaf';")
        self.write("src/app/display.ts", """
import {Component as CustomComponent} from '@angular/core';
import {message} from './helpers';
@CustomComponent({templateUrl: './display.html', styleUrls: ['./display.css']})
export class Display { value = message; }
""")
        self.write("src/app/display.html", "<span>{{value}}</span>")
        self.write("src/app/display.css", "span {color: blue}")
        self.write("src/app/display.spec.ts", "import {Display} from './display'; export const display = Display;")
        self.write("src/app/other.ts", "export const other = true;")
        self.write("src/app/other.spec.ts", "import {other} from './other'; export const fixture = other;")
        self.write("src/app/no-test.ts", "export const noTest = true;")
        self.commit()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout

    def commit(self):
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "-c", "commit.gpgsign=false",
                 "commit", "-qm", "fixture")

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")

    def plan(self, *paths, base="HEAD"):
        return affected.compute(str(self.root), CONFIG, list(paths), base_ref=base)

    def test_alias_and_transitive_source_select_the_consumer(self):
        self.write("src/app/leaf.ts", "export const message = 'changed';")
        result = self.plan("src/app/leaf.ts")
        self.assertEqual(result["mode"], "run", result)
        self.assertEqual(result["targets"], ["src/app/display.spec.ts"])
        self.assertEqual(result["command"], "mise run test:one -- --include=src/app/display.spec.ts")

    def test_component_template_and_style_select_the_owner(self):
        result = self.plan("src/app/display.html", "src/app/display.css")
        self.assertEqual(result["mode"], "run", result)
        self.assertEqual(result["targets"], ["src/app/display.spec.ts"])

    def test_opaque_test_is_added_without_clearing_the_real_consumer(self):
        self.write("src/app/source-policy.spec.ts",
                   "import {readFileSync} from 'node:fs'; readFileSync(process.argv[0]);")
        result = self.plan("src/app/leaf.ts")
        self.assertEqual(result["mode"], "run", result)
        self.assertEqual(result["targets"], ["src/app/display.spec.ts", "src/app/source-policy.spec.ts"])

    def test_typescript_filesystem_reader_is_opaque(self):
        self.write("src/app/compiler-policy.spec.ts",
                   "import ts from 'typescript'; ts.sys.readFile('src/app/leaf.ts');")
        result = self.plan("src/app/leaf.ts")
        self.assertEqual(result["mode"], "run", result)
        self.assertIn("src/app/compiler-policy.spec.ts", result["targets"])

    def test_literal_translation_module_from_helper_is_a_data_dependency(self):
        self.write("public/i18n/feature/en.json", '{"message":"Hello"}')
        self.write("src/app/dictionary.ts", "export {default as dict} from '../../public/i18n/feature/en.json';")
        self.write("src/app/dictionary.spec.ts", "import {dict} from './dictionary'; export const message = dict.message;")
        result = self.plan("src/app/leaf.ts")
        self.assertEqual(result["mode"], "run", result)
        self.assertEqual(result["targets"], ["src/app/display.spec.ts"])
        self.assertEqual(self.plan("public/i18n/feature/en.json")["mode"], "full")
        self.assertEqual(self.plan("src/app/dictionary.ts")["targets"], ["src/app/dictionary.spec.ts"])

    def test_other_external_inputs_never_become_transparent(self):
        for asset, expression in (
            ("public/fixtures/en.json", "export {default as dict} from PATH;"),
            ("public/i18n/en.json", "export const dict = () => import(PATH);"),
            ("public/i18n/en.json", "export const dict = require(PATH);"),
        ):
            with self.subTest(asset=asset, expression=expression):
                self.write(asset, '{"message":"Hello"}')
                self.write("src/app/dictionary.ts", expression.replace("PATH", json.dumps("../../" + asset)))
                self.write("src/app/dictionary.spec.ts", "import {dict} from './dictionary'; export const fixture = dict;")
                self.assertEqual(self.plan("src/app/leaf.ts")["mode"], "full")

    def test_symlink_or_invalid_translation_falls_back_to_full(self):
        target = self.root / "public/i18n/linked.json"
        self.write("public/i18n/source.json", "{}")
        target.symlink_to("source.json")
        self.write("src/app/dictionary.ts", "export {default as dict} from '../../public/i18n/linked.json';")
        self.write("src/app/dictionary.spec.ts", "import {dict} from './dictionary'; export const fixture = dict;")
        self.assertEqual(self.plan("src/app/leaf.ts")["mode"], "full")
        target.unlink()
        self.write("public/i18n/linked.json", "not json")
        self.assertEqual(self.plan("src/app/leaf.ts")["mode"], "full")

    def test_unisolated_default_fails_safe_even_for_a_spec_only_edit(self):
        workspace = json.loads(json.dumps(WORKSPACE))
        workspace["projects"]["app"]["architect"]["test"].pop("options")
        self.write("angular.json", json.dumps(workspace))
        result = self.plan("src/app/display.spec.ts")
        self.assertEqual(result["mode"], "full", result)
        self.assertIn("file isolation", result["reason"])

    def test_angular_21_accepts_only_static_vitest_file_isolation(self):
        workspace = json.loads(json.dumps(WORKSPACE))
        workspace["projects"]["app"]["architect"]["test"]["options"] = {"runnerConfig": "vitest-isolation.config.mjs"}
        self.write("angular.json", json.dumps(workspace))
        self.write("node_modules/@angular/build/package.json", '{"name":"@angular/build","version":"21.2.22"}')
        self.write("vitest-isolation.config.mjs", "export default { test: { isolate: true } };")
        result = self.plan("src/app/leaf.ts")
        self.assertEqual(result["mode"], "run", result)
        self.write("vitest-isolation.config.mjs", "export default { test: { isolate: process.env.ISOLATION } };")
        self.assertEqual(self.plan("src/app/leaf.ts")["mode"], "full")

    def test_missing_unmapped_and_unknown_base_require_full(self):
        for name in ("src/app/no-test.ts", "src/app/removed.ts", "src/app/routes.ts"):
            with self.subTest(name=name):
                self.assertEqual(self.plan(name)["mode"], "full")
        self.assertEqual(self.plan("src/app/leaf.ts", base="missing-ref")["mode"], "full")

    def test_current_or_removed_provider_requires_full(self):
        name = "src/app/leaf.ts"
        self.write(name, "export const message = { provide: 'token', useValue: 1 };")
        self.assertIn("scope", self.plan(name)["reason"])
        self.commit()
        self.write(name, "export const message = 'leaf';")
        self.assertIn("previous Angular provider", self.plan(name)["reason"])

    def test_dynamic_module_loader_requires_full(self):
        self.write("src/app/helpers.ts", "export const read = (file: string) => import(file);")
        self.assertIn("dynamic dependency", self.plan("src/app/leaf.ts")["reason"])

    def test_shared_setup_and_custom_runner_require_full(self):
        self.write("src/setup.ts", "import './app/helpers';")
        workspace = json.loads(json.dumps(WORKSPACE))
        test = workspace["projects"]["app"]["architect"]["test"]
        test["options"] = {"setupFiles": ["src/setup.ts"], "isolate": True}
        self.write("angular.json", json.dumps(workspace))
        self.assertIn("shared Angular", self.plan("src/app/leaf.ts")["reason"])
        test["options"] = {"runnerConfig": "vitest.setup.ts"}
        self.write("angular.json", json.dumps(workspace))
        self.assertIn("file isolation", self.plan("src/app/leaf.ts")["reason"])

    def test_stylesheet_import_does_not_hide_an_independent_template_consumer(self):
        self.write("src/app/display.css", "@import './shared.css';")
        result = self.plan("src/app/display.html")
        self.assertEqual(result["mode"], "run", result)
        self.assertEqual(result["targets"], ["src/app/display.spec.ts"])

    def test_computed_template_and_style_import_require_full(self):
        self.write("src/app/display.css", "@import './shared.css';")
        self.assertIn("stylesheet topology", self.plan("src/app/display.css")["reason"])
        self.write("src/app/display.ts", """
import {Component} from '@angular/core';
const template = './display.html';
@Component({templateUrl: template})
export class Display {}
""")
        self.assertIn("template", self.plan("src/app/display.html")["reason"])
