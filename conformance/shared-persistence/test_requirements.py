"""Offline conformance tests for the headless shared-persistence pilot."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
CLI = HERE.parents[1] / "src/Keelchart.Cli/bin/Release/net10.0/keelchart.dll"


class RequirementsTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        for file in HERE.glob("*.json"):
            shutil.copy(file, self.root)
        self.app = json.loads((self.root / "application.json").read_bytes())
        self.evidence = json.loads((self.root / "build-evidence.json").read_bytes())

    def change(self, name, edit):
        path = self.root / (name + ".json")
        document = json.loads(path.read_bytes())
        edit(document)
        data = json.dumps(document).encode()
        path.write_bytes(data)
        self.app["intent"][name]["sha256"] = hashlib.sha256(data).hexdigest()

    def run_cli(self, command="requirements", error=None):
        request = self.app["intent"] if command == "plan" else self.app
        (self.root / "application.json").write_text(json.dumps(request))
        args = ["dotnet", str(CLI), command, "application.json"]
        if command == "manifest":
            (self.root / "evidence.json").write_text(json.dumps(self.evidence))
            args.append("evidence.json")
        result = subprocess.run(args, cwd=self.root, capture_output=True, timeout=15)
        self.assertNotIn(b"secret-canary", result.stdout + result.stderr)
        if error:
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(result.stdout, b"")
            self.assertEqual(json.loads(result.stderr)["code"], error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

    def override(self, name):
        self.app["overrides"].append(dict(target="server", consumer="example/decisions",
                                          slot="store", connection=name))

    def test_two_consumers_one_pending_binding(self):
        review = self.run_cli()
        self.assertEqual((review["build"], review["deployment"]), ("ready", "pending"))
        self.assertEqual(review["pendingBindings"], ["primary"])
        self.assertEqual(review["planDigest"], self.evidence["planDigest"])
        plan = review["plan"]
        self.assertEqual(plan["overrides"], [])
        self.assertEqual(plan["composition"]["intent"]["settings"], [])
        self.assertEqual([r["consumer"] for r in plan["requirements"]], ["example/decisions", "example/workflows"])
        for slot in plan["requirements"]:
            self.assertEqual((slot["connection"], slot["provider"], slot["source"], slot["stage"]),
                             ("primary", "postgresql", "default", "deployment"))
        self.assertIn("DecisionStore", [f["id"] for f in plan["composition"]["targets"][0]["closure"]])

    def test_explicit_override_reopen_and_reset_preserve_false(self):
        self.app["connections"].append(dict(self.app["connections"][0], id="separate"))
        setting = dict(target="server", setting=dict(feature="DecisionEvaluation",
                                                     name="RetainDetailedTestHistory", value=False))
        self.app["intent"]["settings"] = [setting]
        baseline = self.run_cli()
        self.override("separate")
        review = self.run_cli()
        self.assertEqual(review["pendingBindings"], ["primary", "separate"])
        self.assertEqual([(r["connection"], r["source"]) for r in review["plan"]["requirements"]],
                         [("separate", "explicit"), ("primary", "default")])
        self.assertEqual(review["plan"]["composition"]["intent"]["settings"], [setting])
        self.app = json.loads((self.root / "application.json").read_bytes())
        self.app["overrides"].clear()
        self.assertEqual(self.run_cli(), baseline)
        self.app["intent"]["settings"].clear()
        self.assertEqual(self.run_cli()["plan"]["composition"]["targets"][0]["settings"], [])

    def test_same_choice_is_still_an_override(self):
        self.override("primary")
        self.assertEqual(self.run_cli()["plan"]["requirements"][0]["source"], "explicit")
        self.run_cli("manifest", "stale-plan")

    def test_invalid_assignment_never_falls_back(self):
        self.override("alternate")
        self.run_cli(error="missing-connection")
        for change in (dict(roles=["read"]), dict(type="queue"), dict(provider="sqlite")):
            with self.subTest(change=change):
                self.app["connections"][1:] = [dict(self.app["connections"][0], id="alternate", **change)]
                self.run_cli(error="incompatible-connection")

    def test_dangling_and_duplicate_overrides(self):
        self.override("primary")
        self.override("primary")
        self.run_cli(error="duplicate-override")
        self.app["overrides"].pop()
        self.app["overrides"][0]["slot"] = "missing"
        self.run_cli(error="unknown-override")

    def test_default_must_be_designated_and_compatible(self):
        self.app["defaults"].clear()
        self.run_cli(error="unresolved-slot")
        self.app["defaults"].append(dict(category="persistence", connection="typo"))
        self.run_cli(error="missing-default")
        self.app["defaults"][0]["connection"] = "primary"
        self.app["connections"][0]["provider"] = "sqlite"
        self.run_cli(error="incompatible-connection")
        self.app["defaults"] *= 2
        self.run_cli(error="ambiguous-default")

    def test_transitive_consumer_deduplication(self):
        self.change("catalog", lambda doc: doc["capabilities"][0]["contributions"].append("example/workflows"))
        review = self.run_cli()
        self.assertEqual(len(review["plan"]["requirements"]), 2)
        reasons = review["plan"]["composition"]["reasons"]
        self.assertEqual({r["sourceKind"] for r in reasons if r["id"] == "example/workflows"},
                         {"capability", "contribution"})

    def test_missing_mapping_or_inactive_feature(self):
        self.change("inventory", lambda doc: doc["hosts"][0]["features"][0]["requires"].clear())
        self.run_cli(error="inactive-participant")
        self.change("mappings", lambda doc: doc["rules"][0]["slots"].clear())
        self.run_cli(error="missing-slot-mapping")

    def select_workflows_only(self):
        self.change("catalog", lambda doc: doc["capabilities"].append(
            dict(id="example/workflows-base", title="Run workflows", contributions=["example/workflows"])))
        self.app["intent"]["capabilities"] = ["example/workflows-base"]
        self.assertEqual([r["consumer"] for r in self.run_cli()["plan"]["requirements"]], ["example/workflows"])

    def test_active_store_without_its_contribution(self):
        self.select_workflows_only()
        intent = self.app["intent"]
        # DecisionEvaluation activates DecisionStore through a native dependency.
        for feature in ("DecisionStore", "DecisionEvaluation"):
            for capabilities in (["example/workflows-base"], []):
                with self.subTest(feature=feature, capabilities=capabilities):
                    intent["capabilities"] = capabilities
                    intent["enable"] = [dict(target="server", feature=feature)]
                    self.run_cli(error="unbound-participant")
        self.run_cli("manifest", "unbound-participant")
        intent["capabilities"] = ["example/purchase-approval"]
        self.assertEqual(len(self.run_cli()["plan"]["requirements"]), 2)
        intent.update(capabilities=["example/workflows-base"], enable=[])
        self.change("preset", lambda doc: doc["targets"][0]["enabled"].append("DecisionStore"))
        self.run_cli(error="unbound-participant")

    def test_active_store_on_another_target(self):
        self.select_workflows_only()
        self.change("preset", lambda doc: doc["targets"].append(dict(doc["targets"][0], id="worker")))
        self.assertEqual(len(self.run_cli()["plan"]["requirements"]), 1)
        # A binding on the server does not cover the same feature on the worker.
        for feature in ("DecisionStore", "WorkflowStore"):
            with self.subTest(feature=feature):
                self.app["intent"]["enable"] = [dict(target="worker", feature=feature)]
                self.run_cli(error="unbound-participant")

    def test_mapping_for_an_unknown_target(self):
        self.select_workflows_only()
        self.change("mappings", lambda doc: doc["rules"][0].update(target="sever"))
        self.app["intent"]["enable"] = [dict(target="server", feature="DecisionStore")]
        self.run_cli(error="unbound-participant")

    def test_store_already_bound_by_a_selected_contribution(self):
        self.select_workflows_only()
        self.change("mappings", lambda doc: doc["rules"][0]["slots"][0].update(feature="WorkflowStore", provider="sqlite"))
        self.assertEqual([r["provider"] for r in self.run_cli()["plan"]["requirements"]], ["postgresql"])

    def test_unselected_contribution_needs_its_slot_mapped(self):
        self.select_workflows_only()
        self.change("mappings", lambda doc: doc["rules"][0]["slots"].clear())
        self.run_cli(error="missing-slot-mapping")

    def test_malformed_input_and_tampered_pin(self):
        self.app["connections"][0]["password"] = "secret-canary"
        self.run_cli(error="invalid-input")
        del self.app["connections"][0]["password"]
        self.app["connections"][0]["id"] = "Password=secret-canary"
        self.run_cli(error="invalid-name")
        (self.root / "catalog.json").write_text("{}")
        self.run_cli(error="digest-mismatch")

    def test_legacy_planner_cannot_discard_slots(self):
        self.app["intent"]["schema"] = "keelchart/pilot-1"
        self.run_cli("plan", "unsupported-schema")

    def test_manifest_matches_snapshot_and_rejects_mismatches(self):
        expected = json.loads((HERE / "application-requirements.json").read_bytes())
        self.assertEqual(self.run_cli("manifest"), expected)
        image = self.evidence["targets"][0]
        for targets, code in [
            ([], "target-mismatch"), ([dict(image, id="other")], "target-mismatch"),
            ([image, dict(image, id="extra")], "target-mismatch"),
            ([image, image], "invalid-identity"), ([dict(image, platform="linux/amd64")], "invalid-image"),
            ([dict(image, imageDigest="latest")], "invalid-image")
        ]:
            with self.subTest(targets=targets):
                self.evidence["targets"] = targets
                self.run_cli("manifest", code)

    def test_deterministic_order(self):
        self.app["connections"].append(dict(self.app["connections"][0], id="other"))
        self.app["connections"][0]["roles"].append("read")
        review = self.run_cli()
        self.app["connections"][0]["roles"].reverse()
        self.app["connections"].reverse()
        self.assertEqual(review, self.run_cli())


if __name__ == "__main__":
    unittest.main()
