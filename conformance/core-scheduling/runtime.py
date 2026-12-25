"""Run the pinned Elsa Core smoke helpers against an exact, locally loaded Server manifest."""
import argparse
import importlib.util
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from uuid import uuid4

from evidence import check, encode


def inspect_run(smoke, container, execution, artifact, marker, nodes, kind):
    path = "/runtime/workflows/instances/" + execution
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        status, body, _ = smoke.request(container, path)
        if status == 200:
            details = json.loads(body)
            instance = details["instance"]
            if instance["status"] in ("Completed", "Finished", "Faulted", "Cancelled"):
                break
        time.sleep(.4)
    else:
        raise RuntimeError("No terminal instance for " + execution)
    check(instance["workflowExecutionId"] == execution and instance["artifactId"] == artifact,
          "Unexpected executable or execution")
    check(instance["status"] in ("Completed", "Finished") and instance["runKind"] == kind, "Execution failed")
    check(details["incidents"] == [] and smoke.incident_count(instance) == 0, "Execution has incidents")
    history = smoke.read_json(container, path + "/history?name=ActivityCompleted&limit=100")
    events = {e["executableNodeId"]: e["historyEventId"] for e in history["items"]
              if e.get("name") == "ActivityCompleted" and e.get("authority") == "CommittedTransition"
              and e.get("physicalCommitId")}
    check(set(nodes) <= events.keys(), "Missing committed node completion")
    check(marker in smoke.docker("logs", container).splitlines(), "Output marker missing")
    result = {k: instance[k] for k in ("workflowExecutionId", "artifactId", "definitionId", "runKind",
                                      "startedAt", "completedAt", "status", "incidentCount")}
    result.update(incidents=details["incidents"], committed=events, output=marker)
    print(kind, execution, instance["status"], marker, flush=True)
    return result


def active_archives(value):
    if isinstance(value, dict):
        if value.get("packageId") == "Elsa.Activities.Scheduling" and value.get("discoverable"):
            yield value
        for child in value.values():
            yield from active_archives(child)
    elif isinstance(value, list):
        for child in value:
            yield from active_archives(child)


def exercise(root, tools, stage, variant):
    sys.path.insert(0, str(tools.resolve()))
    import smoke
    builds = json.loads((root / "builds.json").read_bytes())
    image = builds[variant][stage]["targets"]["server"]["manifest"]
    docker = smoke.docker
    check(docker("image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", image)
          == image + " linux/arm64", "Wrong loaded manifest")
    check(not docker("run", "--rm", "--pull", "never", "--network", "none", "--entrypoint", "sh",
                     image, "-c", "find /app/.nuplane -type f -print -quit"), "Pre-populated Nuplane cache")
    password = "Smoke1!" + secrets.token_hex(16)
    settings = dict(FoundationIdentityAspNetCoreIdentityEntityFrameworkCore__SeedAdminPassword=password,
                    FoundationIdentityAspNetCoreIdentityEntityFrameworkCore__IsDevelopmentOrDemo="true",
                    WorkflowsRuntimeArtifactsEntityFrameworkCorePersistence__RecoveryContinuationSigningKey=secrets.token_hex(32),
                    FoundationIdentityOpenIddict__SigningKey=smoke.disposable_signing_key(),
                    FoundationIdentityOpenIddict__EncryptionKey=secrets.token_hex(32))
    with tempfile.TemporaryDirectory() as temp:
        env = Path(temp) / "smoke.env"
        env.touch(mode=0o600)
        env.write_text("".join(f"{smoke.SHELL_FEATURES}{k}={v}\n" for k, v in settings.items()) +
                       "Logging__LogLevel__Microsoft.EntityFrameworkCore.Database.Command=Warning\n")
        container = docker("create", "--pull", "never", "--network", "none", "--env-file", str(env),
                           "-e", "ASPNETCORE_ENVIRONMENT=Development", image)
    result = dict(stage=stage, variant=variant, manifest=image, container=container, emptyCache=True)
    try:
        started = time.monotonic()
        docker("start", container)
        result["readySeconds"], _ = smoke.wait_ready(container, started, 60)
        ordinary = smoke.run_workflow(container, SimpleNamespace(username="admin", password=password,
            variant=smoke.CORE, expect_activity=[], omit_activity=[], expect_trigger=[], omit_trigger=[]))
        result["core"] = ordinary
        print(stage, variant, image, ordinary["workflowStatus"], ordinary["output"], flush=True)
        catalog = smoke.matching_activities(container, "Elsa.Timer")
        path = "/runtime/standalone-trigger-types"
        status, body, _ = smoke.request(container, path)
        result.update(timerDefinitions=len(catalog), triggerCatalogStatus=status)
        state = json.loads(docker("exec", container, "cat", "/app/.nuplane/store-state.json"))
        active = list(active_archives(state))
        if variant == "stock":
            check(not active and not catalog and status == 404, "Stock unexpectedly supports scheduling")
            # Keep the control up across the same periodic Nuplane reconciliation as the candidate.
            time.sleep(max(0, 85 - (time.monotonic() - started)))
            result["afterReconcile"] = smoke.run_workflow(container, SimpleNamespace(
                username="admin", password=password, variant=smoke.CORE, expect_activity=[],
                omit_activity=["Elsa.Timer"], expect_trigger=[], omit_trigger=["timer"]))
        else:
            check(len(catalog) == 1 and status == 200 and "timer" in
                  [t["typeKey"] for t in json.loads(body)["items"]], "Scheduling absent")
            actual, = active
            lock = json.loads((root / "bundles/scheduled/distribution.lock.json").read_bytes())
            pin, = [p for p in lock["targets"][0]["packages"] if p["id"] == "Elsa.Activities.Scheduling"]
            check(actual["version"] == pin["version"] and actual["archiveHash"] == "sha512:" + pin["sha512"],
                  "Active Scheduling archive differs from the lock")
            result["activePackage"] = {k: actual[k] for k in ("packageId", "version", "archiveHash", "discoverable")}
            scheduling(smoke, container, tools, result)
            # Exercise the same shell again after both scheduling paths and the first reconcile.
            result["afterScheduling"] = smoke.run_workflow(container, SimpleNamespace(
                username="admin", password=password, variant=smoke.CORE, expect_activity=["Elsa.Timer"],
                omit_activity=[], expect_trigger=["timer"], omit_trigger=[]))
        result["finalReadiness"] = smoke.wait_ready(container, time.monotonic(), 10)[1]
        logs = subprocess.run(["docker", "logs", container], text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, check=True).stdout
        result["restartRequiredOnReconcile"] = "The active shell requires a host restart before replacement" in logs
        result["analyzerDiscoveryWarning"] = "Failed to load types from assembly Microsoft.EntityFrameworkCore.Analyzers" in logs
        result["failureCategories"] = sorted(set(line for line in logs.splitlines() if line.startswith("fail:")))
    finally:
        docker("rm", "-fv", container)
    return result


def scheduling(smoke, container, tools, result):
    spec = importlib.util.spec_from_file_location("trigger_probe", tools / "essentials-amd64-evidence.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    marker = "keelchart-recurring-" + uuid4().hex
    delivery = probe.prove_trigger(container, "timer", {"interval": "PT15S"}, marker)
    result["delivery"] = delivery
    result["recurring"] = inspect_run(smoke, container, delivery["executionId"], delivery["artifactId"],
                                      marker, [probe.WRITE_LINE_NODE], "PublishedRun")
    marker = "keelchart-fire-now-" + uuid4().hex
    timer = smoke.profile_activity(container, "Elsa.Timer", "authored-timer", {"Interval": "PT15S"})
    output = smoke.profile_activity(container, smoke.WRITE_LINE, "write-line", {"text": marker})
    root = smoke.profile_activity(container, "Elsa.Sequence", "root", structure={
        "kind": "elsa.sequence.structure", "schemaVersion": "1.0.0", "payload": {"activities": [timer, output]}})
    state = dict(rootActivity=root, variables=[], inputs=[], outputs=[])
    draft = smoke.read_json(container, "/design/workflows/definitions/submit", dict(name=marker, state=state))
    snapshot = dict(definitionId=draft["definition"]["id"], snapshotId=str(uuid4()), state=state)
    options = smoke.read_json(container, "/publishing/workflows/drafts/test-run-options", snapshot)
    option, = [o for o in options["options"] if o["driverId"] == "Elsa.Timer" and o["isAvailable"]]
    test = smoke.read_json(container, "/publishing/workflows/drafts/test-runs",
        dict(**snapshot, start=dict(kind="trigger", optionId=option["optionId"], modeId="fire-now")))
    result["fireNow"] = inspect_run(smoke, container, test["workflowExecutionId"], test["artifactId"],
                                    marker, ["authored-timer", "write-line"], "TestRun")
    marker = "keelchart-authored-" + uuid4().hex
    timer = smoke.profile_activity(container, "Elsa.Timer", "authored-timer", {"Interval": "PT15S"})
    output = smoke.profile_activity(container, smoke.WRITE_LINE, "write-line", {"text": marker})
    definition, version = smoke.submit_lean_sequence(container, marker, [timer, output])
    publication = smoke.read_json(container, f"/publishing/workflows/{version}/publish", {})
    deadline = time.monotonic() + 165
    while time.monotonic() < deadline:
        runs = smoke.read_json(container, "/runtime/workflows/instances")
        matches = [r for r in runs if r["definitionId"] == definition and r["artifactId"] == publication["artifactId"]]
        if len(matches) >= 2:
            break
        time.sleep(1)
    else:
        raise RuntimeError("Expected two published Timer instances for " + definition)
    for key, match in zip(("authored", "repeat"), sorted(matches, key=lambda x: x["createdAt"])):
        result[key] = inspect_run(smoke, container, match["workflowExecutionId"], publication["artifactId"],
                                  marker, ["authored-timer", "write-line"], "PublishedRun")
    check(smoke.docker("logs", container).splitlines().count(marker) >= 2, "Missing repeat output")
    check(len({result[k]["workflowExecutionId"] for k in ("authored", "repeat", "recurring", "fireNow")}) == 4,
          "Reused execution ID")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("tools", type=Path)
    parser.add_argument("stage", choices=("fresh", "replay"))
    parser.add_argument("variant", choices=("stock", "scheduled"))
    args = parser.parse_args()
    receipt = exercise(**vars(args))
    (args.root / f"{args.stage}-{args.variant}.json").write_bytes(encode(receipt))
