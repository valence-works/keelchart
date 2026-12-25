"""Black-box CLI tests. Each case uses disposable inputs and no reference build directories."""
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from evidence import encode, sha
from verify import CLI, HERE, compare, plan, verify


class PlannerTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.intent = self.read("scheduling")
        self.documents = {k: self.read(k) for k in ("preset", "catalog", "mappings", "inventory")}
        self.rules = self.documents["mappings"]["rules"]
        self.server = self.documents["inventory"]["hosts"][0]

    def read(self, name):
        return json.loads((HERE / (name + ".json")).read_bytes())

    def invoke(self, error=None, tamper=None):
        for key, document in self.documents.items():
            raw = encode(document)
            self.intent[key]["sha256"] = sha(raw)
            (self.directory / (key + ".json")).write_bytes(raw + (b" " if key == tamper else b""))
        path = self.directory / "request.json"
        path.write_bytes(encode(self.intent))
        result = subprocess.run(["dotnet", str(CLI), "plan", str(path)], cwd=self.directory,
                                capture_output=True, timeout=15)
        if error:
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(result.stdout, b"")
            self.assertEqual(json.loads(result.stderr)["code"], error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

    def test_equivalence(self):
        verify()

    def test_recorded_arm64_runs_match_the_reviewed_plans(self):
        # Offline consistency check only. Run runtime.py for live execution evidence.
        folder = HERE / "results/arm64"
        builds = json.loads((folder / "builds.json").read_bytes())
        executions = set()
        for variant, name in (("stock", "core"), ("scheduled", "scheduling")):
            build = builds[variant]
            self.assertEqual(build["plan"], "sha256:" + sha(encode(plan(name))))
            for stage in ("fresh", "replay"):
                record = json.loads((folder / f"{stage}-{variant}.json").read_bytes())
                targets = build[stage]["targets"]
                self.assertEqual(record["manifest"], targets["server"]["manifest"])
                # OCI export timestamps can change the outer tar without changing the Studio image.
                for field in ("manifest", "config", "base", "platform", "context", "inventory", "count"):
                    self.assertEqual(targets["studio"][field], builds["stock"][stage]["targets"]["studio"][field])
                for key, target in targets.items():
                    expected = self.read("control")[variant]["targets"][key]
                    self.assertEqual(target["inventory"], "sha256:" + expected["inventorySha256"])
                    self.assertEqual(target["context"], expected["contextSha256"])
                self.assertEqual(record["core"]["workflowStatus"], "Completed")
                self.assertEqual(record["finalReadiness"]["status"], "ready")
                if variant == "stock":
                    self.assertEqual((record["timerDefinitions"], record["triggerCatalogStatus"]), (0, 404))
                    self.assertEqual(record["afterReconcile"]["workflowStatus"], "Completed")
                    continue
                self.assertEqual(record["afterScheduling"]["workflowStatus"], "Completed")
                self.assertEqual(record["delivery"]["executionId"], record["recurring"]["workflowExecutionId"])
                self.assertEqual(record["authored"]["artifactId"], record["repeat"]["artifactId"])
                for key in ("recurring", "fireNow", "authored", "repeat"):
                    run = record[key]
                    self.assertEqual(run["status"], "Completed")
                    self.assertEqual(run["incidents"], [])
                    self.assertEqual(run["runKind"], "TestRun" if key == "fireNow" else "PublishedRun")
                    self.assertIn("write-line", run["committed"])
                    if key != "recurring":
                        self.assertIn("authored-timer", run["committed"])
                    executions.add(run["workflowExecutionId"])
        self.assertEqual(len(executions), 8)

    def test_repeated_and_reordered_selection(self):
        original = self.invoke()
        self.intent["capabilities"] *= 2
        self.assertEqual(self.invoke(), original)
        self.rules.reverse()
        self.server["features"].reverse()
        self.documents["preset"]["targets"].reverse()
        reordered = self.invoke()
        # The changed files have distinct provenance. All derived outputs must agree.
        for key in ("targets", "reasons", "contributions"):
            self.assertEqual(reordered[key], original[key])

    def test_reset_restores_stock(self):
        self.intent["capabilities"].clear()
        result = self.invoke()
        self.assertEqual(result["targets"], plan("core")["targets"])
        self.assertEqual(result["contributions"], [])

    def test_reset_preserves_explicit_native_edits(self):
        edit = dict(target="server", feature="StandaloneTriggersApi")
        self.intent["enable"] = [edit]
        self.intent["capabilities"].clear()
        result = self.invoke()["targets"][0]
        self.assertIn(edit["feature"], result["enabled"])
        self.assertNotIn(edit["feature"], result["disabled"])
        self.intent["remove"] = [edit]
        self.invoke("feature-conflict")

    def test_broken_pins(self):
        for key in self.documents:
            with self.subTest(key=key):
                self.invoke("digest-mismatch", tamper=key)
        self.intent["catalog"]["revision"] = "2"
        self.invoke("revision-mismatch")

    def test_unknown_reference(self):
        self.intent["capabilities"] = ["missing"]
        self.invoke("unknown-capability")

    def test_missing_mapping(self):
        self.rules.pop()
        self.invoke("missing-mapping")

    def test_ambiguous_mapping(self):
        self.rules.append(copy.deepcopy(self.rules[0]))
        self.invoke("ambiguous-mapping")

    def test_incompatible_host(self):
        self.rules[0]["target"] = "studio"
        self.invoke("incompatible-host")

    def test_no_fallback_to_older_package(self):
        self.server["available"][0]["version"] = "4.0.32-preview"
        self.invoke("package-mismatch")
        self.server["available"].clear()
        self.invoke("missing-package")

    def test_conflicting_pins(self):
        self.rules[1]["packages"][0]["version"] = "4.0.32-preview"
        self.invoke("package-conflict")

    def test_removal_of_requested_or_transitive_feature(self):
        for feature in ["KernelActivitiesScheduling", "WorkflowsRuntimePreparedStandaloneSourcePump"]:
            with self.subTest(feature=feature):
                self.intent["remove"] = [{"target": "server", "feature": feature}]
                self.invoke("required-feature-removed")

    def test_missing_native_evidence(self):
        self.server["features"] = [f for f in self.server["features"]
                                   if f["id"] != "WorkflowsRuntimeScheduleCalculation"]
        self.invoke("unknown-feature")

    def test_setting_conflict_and_explicit_false(self):
        setting = dict(self.rules[0]["settings"][0], value=False)
        self.intent["settings"] = [dict(target="server", setting=setting)]
        self.invoke("setting-conflict")
        self.intent["capabilities"].clear()
        self.assertEqual(self.invoke()["targets"][0]["settings"], [setting])
        setting["name"] = "NotInPublicMetadata"
        self.invoke("unsupported-setting")

    def test_no_silent_schema_fallback(self):
        self.intent["schema"] = "future"
        self.invoke("unsupported-schema")
        self.intent["schema"] = "keelchart/pilot-1"
        self.intent["capabilities"] = [None]
        self.invoke("invalid-input")
        self.intent["capabilities"] = []
        self.intent["unknown"] = True
        self.invoke("invalid-input")

    def test_wrong_activity_destination(self):
        self.rules[1]["assets"][0]["destination"] = "../outside"
        self.invoke("invalid-asset")

    def test_oracle_detects_drift_even_when_counts_match(self):
        control = self.read("control")
        for field in ("settings", "assets", "packages", "closure"):
            with self.subTest(field=field):
                candidate = self.invoke()
                item = candidate["targets"][0][field][0]
                if field == "settings":
                    item["value"] = False
                elif field == "closure":
                    item["manifestId"] = "different"
                else:
                    item["sha256" if field == "assets" else "sha512"] = "changed"
                with self.assertRaises(ValueError):
                    compare(candidate, control, "scheduled")

    def test_unrelated_host_and_cyclic_contributions(self):
        # No Elsa IDs or packages. The second contribution is reachable only through requires.
        self.intent["capabilities"] = ["demo/export"]
        catalog = self.documents["catalog"]
        catalog["capabilities"] = [dict(id="demo/export", title="Export", contributions=["demo/write"])]
        catalog["contributions"] = [dict(id="demo/write", revision="1", requires=["demo/store"]),
                                    dict(id="demo/store", revision="1", requires=["demo/write"])]
        host = dict(id="demo/worker", available=[], features=[
            dict(id=k, manifestId=None, packageId=None, requires=[], publicBooleanSettings=[])
            for k in ("writer", "sink")])
        self.documents["inventory"]["hosts"] = [host]
        self.documents["preset"]["targets"] = [dict(id="worker", host=host["id"], platform="any",
            baseImage="host@v1", packageSource="embedded", contextSha256="a"*64, packages=[], enabled=[], disabled=[])]
        self.rules[:] = [dict(contribution=c, target="worker", host=host["id"], packages=[],
                              features=[f], settings=[], assets=[])
                         for c, f in [("demo/write", "writer"), ("demo/store", "sink")]]
        result = self.invoke()
        self.assertEqual(result["targets"][0]["enabled"], ["sink", "writer"])
        self.assertEqual(result["contributions"], ["demo/store", "demo/write"])
        self.assertEqual(len([r for r in result["reasons"] if r["id"] == "demo/write"]), 2)


if __name__ == "__main__":
    unittest.main()
