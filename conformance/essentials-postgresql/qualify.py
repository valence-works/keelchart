"""Disposable, network-isolated ARM64 Essentials + Decisions qualification."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
import uuid

from projection import CONTROL, DECISIONS, KERNEL, RESOURCE, check, project

HERE = Path(__file__).resolve().parent
PG = "postgres@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73"
PREFIX = "CShells__Shells__default__Features__"
IDENTITY = PREFIX + "FoundationIdentity"
BINDING = "CShells__Shells__default__Configuration__Elsa__Persistence__Bindings__" + DECISIONS
run = "acs-pg-" + uuid.uuid4().hex[:12]
pg, host = run + "-pg", run + "-host"


def docker(*args, env=None, data=None, required=True):
    result = subprocess.run(["docker", *args], input=data, capture_output=True, text=True,
                            env={**os.environ, **(env or {})}, timeout=90)
    if result.returncode:
        if required:
            raise RuntimeError(f"Docker {args[0]} failed: {result.stderr[:220]}")
        return ""
    return result.stdout.strip()


def launch(name, image, env, *args):
    return docker("run", "-d", "--pull=never", "--network", run, "--name", name,
                  *args, *(arg for key in env for arg in ("-e", key)), image, env=env)


def sql(query, database="approval"):
    return docker("exec", "-i", pg, "psql", "-XAt", "-v", "ON_ERROR_STOP=1",
                  "-U", "postgres", "-d", database, data=query)


def start_pg():
    password = secrets.token_hex(24)
    launch(pg, PG, {"POSTGRES_DB": "approval", "POSTGRES_PASSWORD": password},
           "--tmpfs", "/var/lib/postgresql/data")
    for _ in range(60):
        if "accepting" in docker("exec", pg, "pg_isready", "-h", "127.0.0.1", required=False):
            return f"Host={pg};Port=5432;Database=approval;Username=postgres;Password={password}"
        time.sleep(0.5)
    raise RuntimeError("PostgreSQL unavailable")


def start_host(profile, connection, patch=None, separate=None, *, invalid=False):
    password = "Aa9!" + secrets.token_hex(24)
    key = subprocess.check_output(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                                   "rsa_keygen_bits:2048"], stderr=subprocess.DEVNULL)
    der = subprocess.check_output(["openssl", "pkcs8", "-topk8", "-nocrypt", "-outform", "DER"], input=key)
    env = {
        "ASPNETCORE_ENVIRONMENT": "Development", "DOTNET_ENVIRONMENT": "Development",
        "Elsa__Authentication__Enabled": "true", "Elsa__Identity__OpenIddict__EntityFrameworkCore__Enabled": "true",
        "ConnectionStrings__Elsa": "Data Source=/app/data/auxiliary.db",
        "ConnectionStrings__Shared": connection,
        "Elsa__Persistence__EntityFramework__Migrate__Policy": "AutoMigrate",
        "Elsa__Persistence__EntityFramework__Migrate__GuardFeatureActivation": "true",
        IDENTITY + "OpenIddict__IsDevelopmentOrDemo": "false",
        IDENTITY + "OpenIddict__ConnectionString": "Data Source=/app/data/identity.db",
        IDENTITY + "OpenIddict__AutoMigrate": "true",
        IDENTITY + "OpenIddict__SigningKey": base64.b64encode(der).decode(),
        IDENTITY + "OpenIddict__EncryptionKey": base64.b64encode(secrets.token_bytes(32)).decode(),
        IDENTITY + "AspNetCoreIdentityEntityFrameworkCore__SeedAdminUserName": "admin",
        IDENTITY + "AspNetCoreIdentityEntityFrameworkCore__SeedAdminEmail": "fixture@local.invalid",
        IDENTITY + "AspNetCoreIdentityEntityFrameworkCore__SeedAdminPassword": password,
    }
    if patch is None:
        env.update(RESOURCE)
        if separate:
            env["Elsa__Persistence__Resources__secondary__Provider"] = "PostgreSql"
            env["Elsa__Persistence__Resources__secondary__ConnectionName"] = "Separate"
            env[BINDING] = "secondary"
            env["ConnectionStrings__Separate"] = separate
    else:
        env.update({PREFIX + key.replace(":", "__"): value for key, value in patch.items()})
        env[PREFIX + DECISIONS + "__Provider"] = "PostgreSql"
        env[PREFIX + DECISIONS + "__ConnectionName"] = "Separate" if separate else "Shared"
        if separate:
            env["ConnectionStrings__Separate"] = separate
        # The kernel uses the runtime artifacts connection when no separate value is set.
        env[PREFIX + KERNEL + "__Provider"] = "PostgreSql"
        env[PREFIX + KERNEL + "__SqlitePath"] = ""
    if invalid:
        env[BINDING] = "unknown"
    launch(host, profile["imageIndex"], env, "-v", "/app/data")
    check(docker("inspect", "-f", "{{.ImageManifestDescriptor.Digest}}", host) == profile["imageManifest"], "Wrong image")
    if invalid:
        for _ in range(60):
            if "resource-not-found" in docker("logs", host):
                check(sql("select count(*) from pg_tables where schemaname='public'") == "0",
                      "Invalid binding touched the default database")
                docker("rm", "-f", "-v", host)
                print("Unknown Decisions resource refused before migration", flush=True)
                return
            time.sleep(0.5)
        raise RuntimeError("Missing native refusal for an unknown resource")
    wait_ready()
    return password


def wait_ready():
    for _ in range(100):
        if docker("exec", host, "curl", "-fsS", "--max-time", "2", "http://localhost:8080/health/ready", required=False):
            return
        if docker("inspect", "-f", "{{.State.Running}}", host) != "true":
            break
        time.sleep(0.6)
    raise RuntimeError("Host did not become ready")


def api(path, body=None, accept=(200, 201)):
    args = ["exec", "-i", host, "curl", "-sS", "--max-time", "45", "-w", "\n%{http_code}",
            "-c", "/tmp/acs-cookies", "-b", "/tmp/acs-cookies", "http://localhost:8080" + path]
    if body is not None:
        args += ["-H", "Content-Type: application/json", "--data-binary", "@-"]
    raw = docker(*args, data=json.dumps(body) if body is not None else None)
    payload, _, code = raw.rpartition("\n")
    check(int(code) in accept, f"{path} returned {code}")
    return json.loads(payload) if payload else None


def catalog(activity):
    name = "/design/activities/definitions?search=" + activity
    items = api(name)["items"]
    return next(row["definition"]["headVersionId"] for row in items
                if row["definition"]["activityTypeKey"] == activity)


def literal(key, value):
    return {"referenceKey": key, "value": {"expressionType": "Literal", "value": value}}


def execute(name, root, outputs):
    state = {"variables": [], "inputs": [], "outputs": outputs, "rootActivity": root}
    submitted = api("/design/workflows/definitions/submit", {"name": name, "state": state})
    version = submitted["version"]["id"]
    publication = api(f"/publishing/workflows/{version}/publish", {})
    artifact = publication["artifactId"]
    command = api(f"/runtime/workflows/executables/{artifact}/execute",
                  {"sourceReferenceId": publication["sourceReferenceId"]}, (200, 201, 202))
    execution = command["workflowExecutionId"]
    for _ in range(75):
        details = api("/runtime/workflows/instances/" + execution, accept=(200, 404))
        if details and details.get("instance", {}).get("status") in ("Completed", "Finished"):
            check(details["instance"]["incidentCount"] == 0, "Workflow incident")
            return {"version": version, "artifact": artifact, "execution": execution,
                    "status": details["instance"]["status"], "incidents": 0}, details
        time.sleep(0.4)
    raise RuntimeError("Workflow did not complete")


def exercise():
    marker = "approval-" + uuid.uuid4().hex
    write, _ = execute("Write Line", {
        "nodeId": "write-line", "activityVersionId": catalog("Elsa.Activities.Primitives.Activities.WriteLine"),
        "inputs": [literal("text", marker)], "outputs": []}, [])
    check(marker in docker("logs", host), "Write Line marker missing")
    xml = (HERE / "approval.dmn").read_bytes()
    check(hashlib.sha256(xml).hexdigest() == "73e5c01cf30a653f45a4f4638846797730c5d0cb027b6220586eca5a4da28b1c",
          "Approval table changed")
    asset = api("/decisions", {"operationId": str(uuid.uuid4()), "name": "Purchase Approval",
                              "xml": xml.decode(), "isSensitive": False})
    path = "/decisions/" + asset["id"]
    decision = api(path + "/publish", {"operationId": str(uuid.uuid4()), "expectedRevision": asset["revision"]})
    readback = api(path + "/versions/" + decision["id"])
    check(readback["contentHash"] == decision["contentHash"], "Decision readback mismatch")
    version = catalog("Elsa.Decisions.Workflows.Runtime.Activities.EvaluateDecision")
    contract = api("/design/activities/versions/" + version)
    contract = contract.get("state", contract)
    contract = contract.get("contract", contract.get("definition", contract))
    props = {arg["name"].lower(): arg["referenceKey"] for arg in contract.get("inputs", [])}
    typed = (contract.get("result") or {}).get("type") or {"alias": "Elsa.Decisions.Core.DecisionEvaluation",
                                                           "collectionKind": "Single"}
    evaluate = {"nodeId": "evaluate", "activityVersionId": version, "outputs": [], "inputs": [
        literal(props.get("decision", "decision"), asset["id"] + "@" + decision["id"]),
        literal(props.get("inputs", "inputs"), {"value": {"kind": "number", "value": "500"}})]}
    output = {"nodeId": "record", "activityVersionId": "elsa.intrinsic.set-output@1", "outputs": [],
              "intrinsic": {"kind": "setOutput", "valueType": typed},
              "inputs": [literal("name", "approval"), {"referenceKey": "value", "value": {
                  "expressionType": "ActivityResult", "value": {"producerNodeId": "evaluate",
                  "projectionKey": "$result", "producerScopeId": "root", "isOptional": False}}}]}
    workflow, details = execute("Purchase Approval", {
        "nodeId": "root", "activityVersionId": catalog("Elsa.Activities.Sequence.Activities.Sequence"),
        "inputs": [], "outputs": [], "structure": {"kind": "elsa.sequence.structure", "schemaVersion": "1.0.0",
        "payload": {"activities": [evaluate, output], "variables": []}}}, [
        {"referenceKey": "approval", "name": "approval", "type": typed, "displayName": "Approval", "isNullable": False}])
    result = details["outputs"]["approval"]["value"]
    check(result["result"]["value"] == "Automatic", "Wrong decision")
    check(result["contentHash"] == decision["contentHash"], "Execution used different content")
    return {"writeLine": write, "approval": workflow, "asset": asset["id"], "version": decision["id"],
            "contentHash": decision["contentHash"], "input": 500, "result": "Automatic"}


def login(password):
    response = api("/_elsa/identity/login", {"username": "admin", "password": password})
    check(response["status"] == "authenticated", "Login failed")


def verify_rows(record, primary, decisions):
    versions = set(sql('select "Id" from elsa_workflow_definition_versions;', primary).splitlines())
    artifacts = set(sql('select "ArtifactId" from elsa_runtime_workflow_executable;', primary).splitlines())
    actors = set(sql('select "Reference" from "FoundationActorList";', primary).splitlines())
    for key in ["writeLine", "approval"]:
        workflow = record[key]
        check(workflow["version"] in versions, "Workflow version absent in PostgreSQL")
        encoded = base64.b64encode(workflow["artifact"].encode("utf-16le")).decode()
        check(encoded in artifacts, "Published artifact absent in PostgreSQL")
        check(workflow["execution"] in actors, "Execution absent in PostgreSQL kernel")
    outputs = sql('select "Reference" from "FoundationWorkflowTerminalOutputs";', primary)
    check(record["approval"]["execution"] in outputs.splitlines(), "No persisted approval output")
    rows = sql("""select "Id", "OwnerId", "Json"::jsonb->'artifact'->>'contentHash'
                  from elsa_decisions where "Kind"='version';""", decisions)
    check(rows == "|".join([record["version"], record["asset"], record["contentHash"]]),
          "Decision version or content differs in PostgreSQL")
    if primary != decisions:
        check(sql("select to_regclass('public.elsa_decisions') is null", primary) == "t" and
              sql("select to_regclass('public.elsa_workflow_definition_versions') is null", decisions) == "t",
              "Store isolation failed")
    counts = {}
    for name in ["Decisions", "WorkflowsDesign", "Runtime", "ActivitiesDesign", "PublishingSnapshotReview"]:
        db = decisions if name == "Decisions" else primary
        counts[name] = int(sql(f'select count(*) from "__EFMigrationsHistory_Elsa{name}";', db))
        check(counts[name] > 0, "Missing migrations for " + name)
    return counts


def verify_readback(record):
    stored = api(f"/decisions/{record['asset']}/versions/{record['version']}")
    check(stored["contentHash"] == record["contentHash"], "Decision missing after restart")
    for key in ["writeLine", "approval"]:
        details = api("/runtime/workflows/instances/" + record[key]["execution"])
        check(details["instance"]["status"] == record[key]["status"], "Execution missing after restart")
    result = details["outputs"]["approval"]["value"]
    check(result["result"]["value"] == record["result"] and result["contentHash"] == record["contentHash"],
          "Lost approval output")


def qualify(profile, connection, patch, manifest):
    assignments = {r["consumer"]: (r["connection"], r["source"]) for r in manifest["requirements"]
                   if r["provider"] == "postgresql" and r["role"] == "read-write" and r["slot"] == "store"}
    check(len(manifest["requirements"]) == 2 and assignments["example/workflows"] == ("primary", "default"),
          "Unexpected workflow store")
    decision = assignments["example/decisions"]
    check(decision in [("primary", "default"), ("secondary", "explicit")], "Unexpected Decisions store")
    split = decision[0] == "secondary"
    check(connection, "Missing shared PostgreSQL binding")
    primary, decisions = ("workflows", "decisions") if split else ("approval", "approval")
    if split:
        sql("create database workflows; create database decisions;")
    shared = connection.replace("Database=approval", "Database=" + primary)
    separate = connection.replace("Database=approval", "Database=decisions") if split else None
    login(start_host(profile, shared, patch, separate))
    record = exercise()
    record["migrationCounts"] = verify_rows(record, primary, decisions)
    docker("rm", "-f", "-v", host)
    print(f"Verified PostgreSQL stores {primary} and {decisions}", flush=True)
    if not split:
        # Force a new writable layer, fresh identity database and new anonymous data volume.
        login(start_host(profile, shared, patch))
        verify_readback(record)
        verify_rows(record, primary, decisions)
        record["freshContainerReadback"] = True
        docker("rm", "-f", "-v", host)
        print("Read back both executions and published decision on a fresh host", flush=True)
    return dict(planDigest=manifest["planDigest"], assignments=assignments, workflowsDatabase=primary,
                decisionsDatabase=decisions, **record)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", type=Path, help="Local Phase 5.3 image descriptor")
    parser.add_argument("receipt", type=Path, nargs="?")
    args = parser.parse_args()
    profile = json.loads(args.native.read_bytes()) if args.native else CONTROL
    if args.native:
        fields = set(CONTROL) | {"baseImageIndex", "hostSha256", "decisionsSha256", "elsaChange"}
        check(fields <= profile.keys() and profile["baseImageIndex"] == CONTROL["imageIndex"],
              "Unexpected native image descriptor")
        profile = {key: profile[key] for key in sorted(fields)}
    docker("network", "create", "--internal", run)
    try:
        connection = start_pg()
        facts, patch, (shared, split) = project(docker, connection, profile)
        print("Keelchart matched the image graph. EF preparation verified.", flush=True)
        if args.native:
            check(patch is None, "Native host must prepare its own resource settings")
            start_host(profile, connection, invalid=True)
        else:
            login(start_host(profile, connection))
            exercise()
            tables = sql("select count(*) from pg_tables where schemaname='public';")
            check(tables == "0", "Root-only behavior changed. Recheck native enrollment.")
            docker("rm", "-f", "-v", host)
            print("Root default alone left PostgreSQL empty", flush=True)
        receipt = dict(**facts, postgresImage=PG, postgresVersion=sql("show server_version"),
                       kernelProvider="PostgreSql",
                       mapping=shared["mapping"], shared=qualify(profile, connection, patch, shared),
                       override=qualify(profile, connection, patch, split))
        check(receipt["shared"]["decisionsDatabase"] == "approval" and
              receipt["override"]["decisionsDatabase"] == "decisions", "Expected both layouts")
        if args.native:
            receipt["sharedResource"] = RESOURCE
            receipt["invalidOverrideRefusal"] = "resource-not-found"
        else:
            receipt["rootOnlyPublicTables"] = int(tables)
        if args.receipt:
            args.receipt.write_text(json.dumps(receipt, indent=2) + "\n")
        print("Shared and explicit PostgreSQL assignments passed")
    finally:
        for name in [host, pg]:
            docker("rm", "-f", "-v", name, required=False)
        docker("network", "rm", run)


if __name__ == "__main__":
    main()
