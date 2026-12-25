"""Replay the ACS revoked-connection case through the requirements planner."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
CLI = HERE.parents[1] / "src/Keelchart.Cli/bin/Release/net10.0/keelchart.dll"
FIXTURE = json.loads((HERE / "revoked-binding.json").read_bytes())
SLOTS = [tuple(key.split("#")) for key in FIXTURE["slots"]]


def documents(native, provider):
    """Describe the fixture's three consumers on one synthetic host."""
    revision = {"revision": "1"}
    need = dict(FIXTURE["requirement"], category="persistence")
    features = [native[key] for key in FIXTURE["slots"]]
    return {
        "catalog": dict(revision, id="example/catalog",
                        capabilities=[dict(id="example/app", title="App", contributions=[c for c, _ in SLOTS])],
                        contributions=[dict(revision, id=c, requires=[], slots=[dict(need, id=s)]) for c, s in SLOTS]),
        "preset": dict(revision, id="example/preset", targets=[dict(
            id="server", host="example/host", platform="linux/arm64", baseImage="synthetic-base",
            contextSha256="a" * 64, packageSource="synthetic-feed", packages=[], enabled=[], disabled=[])]),
        "mappings": dict(revision, id="example/mappings", catalogId="example/catalog", catalogRevision="1",
                         presetId="example/preset", presetRevision="1", rules=[
                             dict(contribution=c, target="server", host="example/host", packages=[], features=[f],
                                  settings=[], assets=[], slots=[dict(slot=s, feature=f, provider=provider)])
                             for (c, s), f in zip(SLOTS, features)]),
        "inventory": dict(revision, id="example/inventory", hosts=[dict(id="example/host", available=[], features=[
            dict(id=f, manifestId=None, packageId=None, requires=[], publicBooleanSettings=["enabled"])
            for f in features])]),
    }


class RevocationTests(unittest.TestCase):
    @contextmanager
    def host(self, name):
        native = FIXTURE["native"][name]
        with self.subTest(host=name), tempfile.TemporaryDirectory() as scratch:
            self.root = Path(scratch)
            pins = {}
            for kind, document in documents(native["map"], native["provider"]).items():
                data = json.dumps(document).encode()
                (self.root / f"{kind}.json").write_bytes(data)
                pins[kind] = dict(id=document["id"], revision="1", sha256=hashlib.sha256(data).hexdigest())
            setting = dict(feature=native["map"][FIXTURE["slots"][0]], name="enabled",
                           value=FIXTURE["settings"]["enabled"])
            self.app = dict(
                application="example/app",
                intent=dict(pins, schema="keelchart/connections-1", capabilities=["example/app"],
                            enable=[], remove=[], settings=[dict(target="server", setting=setting)]),
                connections=[dict(id=c, type=FIXTURE["requirement"]["type"], provider=native["provider"],
                                  roles=[FIXTURE["requirement"]["role"]]) for c in FIXTURE["connections"]],
                defaults=[dict(category="persistence", connection=FIXTURE["default"])],
                overrides=[dict(zip(("consumer", "slot"), key.split("#")), target="server", connection=connection)
                           for key, connection in FIXTURE["initialBindings"].items()])
            yield

    def run_cli(self):
        (self.root / "application.json").write_text(json.dumps(self.app))
        return subprocess.run(["dotnet", str(CLI), "requirements", "application.json"],
                              cwd=self.root, capture_output=True, timeout=15)

    def assert_decisions(self, step):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = json.loads(result.stdout)["plan"]
        decisions = {f"{r['consumer']}#{r['slot']}": f"{r['connection']}/{r['source']}" for r in plan["requirements"]}
        self.assertEqual(decisions, dict(zip(FIXTURE["slots"], step["expect"])))
        self.assertEqual(plan["composition"]["intent"]["settings"], self.app["intent"]["settings"])
        return result.stdout

    def assert_refused(self, code):
        overrides = self.app["overrides"]
        # The planner stops at the first slot it refuses, so also try each assignment on its own.
        for kept in [overrides, *([o] for o in overrides)]:
            self.app["overrides"] = kept
            result = self.run_cli()
            self.assertEqual((result.returncode, result.stdout), (2, b""), result.stderr)
            error = json.loads(result.stderr)
            self.assertEqual(error["code"], code)
            self.assertTrue(any(f"'{o['consumer']}/{o['slot']}'" in error["message"] for o in kept), error)
        self.app["overrides"] = overrides

    def test_revoked_connection_never_falls_back_until_reset(self):
        review, revoke, reset = FIXTURE["steps"]
        for name in FIXTURE["native"]:
            with self.host(name):
                reviewed = self.assert_decisions(review)
                connections = self.app["connections"]
                self.app["connections"] = [c for c in connections if c["id"] != revoke["connection"]]
                self.assert_refused("missing-connection")
                # Restoring the connection restores the review, so the refusal changed nothing.
                self.app["connections"], withdrawn = connections, self.app["connections"]
                self.assertEqual(self.assert_decisions(review), reviewed)
                self.app["connections"] = withdrawn
                self.app["overrides"] = [o for o in self.app["overrides"]
                                         if f"{o['consumer']}#{o['slot']}" not in reset["remove"]]
                self.assert_decisions(reset)

    def test_lost_role_never_falls_back(self):
        for name in FIXTURE["native"]:
            with self.host(name):
                telemetry = next(c for c in self.app["connections"] if c["id"] == "telemetry")
                telemetry["roles"] = ["ro"]
                self.assert_refused("incompatible-connection")


if __name__ == "__main__":
    unittest.main()
