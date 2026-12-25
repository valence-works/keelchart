"""Cross-check a pinned, precomposed Essentials image against the portable pilot."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent / "shared-persistence"
CLI = HERE.parents[1] / "src/Keelchart.Cli/bin/Release/net10.0/keelchart.dll"
IMAGE = "sha256:5a7e8ce6ee3b678df5401d02622adeb9eb59fb277c2b96108cf647c5023ce952"
MANIFEST = "sha256:78cce14b60913142e613985a5e17a247830f6f5438cee9f7921b9aaad525944f"
LOCK = "446fc17f910bb5d4e06c5b426da88dc829f3f56203d983d7827577df387acbaf"
SHELL = "88673ec5499fd6e653e846f245862a377b69c7131b756f858793edcd4092c2fc"
CONTROL = dict(imageIndex=IMAGE, imageManifest=MANIFEST, lockSha256=LOCK, shellSha256=SHELL)
DECISIONS = "DecisionsEntityFrameworkCore"
KERNEL = "WorkflowsRuntimeKernelHosting"
RESOURCE = {
    "Elsa__Persistence__DefaultResource": "primary",
    "Elsa__Persistence__Resources__primary__Provider": "PostgreSql",
    "Elsa__Persistence__Resources__primary__ConnectionName": "Shared",
}


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def enrollment(docker, directory, connection, profile):
    source = docker("create", "--pull=never", "--network", "none", profile["imageIndex"])
    try:
        check(docker("inspect", "-f", "{{.ImageManifestDescriptor.Digest}}", source) == profile["imageManifest"], "Wrong image")
        for lib in ["CShells", "CShells.Abstractions", "Elsa.Persistence.EntityFramework"]:
            docker("cp", f"{source}:/app/{lib}.dll", str(directory))
    finally:
        docker("rm", "-v", source)
    subprocess.run(["dotnet", "build", str(HERE / "Enrollment.csproj"), "-c", "Release",
                    "-p:ImageRoot=" + str(directory), "-o", str(directory / "probe"), "-v:q"], check=True)
    env = {**RESOURCE, "ConnectionStrings__Shared": connection}
    output = docker("run", "--pull=never", "--rm", "--network", "none", "--mount",
                    f"type=bind,src={directory}/probe,dst=/probe,readonly",
                    *(arg for key in env for arg in ("-e", key)), "--entrypoint", "dotnet", profile["imageIndex"],
                    "exec", "--depsfile", "/app/Elsa.Foundation.Host.deps.json",
                    "--runtimeconfig", "/app/Elsa.Foundation.Host.runtimeconfig.json",
                    "/probe/Enrollment.dll", env=env)
    facts = json.loads(output)
    check(not facts["refusalCodes"] and not facts["unresolvedCodes"], "EF preparation incomplete")
    check(facts["lockDigest"] == profile["lockSha256"] and facts["shellDigest"] == profile["shellSha256"],
          "Changed image profile")
    check(facts["packageCount"] == 199 and len(facts["decisionPackages"]) == 7, "Unexpected package set")
    return facts


def review(directory, facts, split, profile):
    manifest_id = profile["imageManifest"]
    mapping = (HERE / "mappings.json").read_bytes()
    if profile != CONTROL:
        doc = json.loads(mapping)
        doc.update(revision="2", presetRevision=manifest_id[7:])
        mapping = json.dumps(doc, sort_keys=True).encode()
    # Preinstalled packages are covered by the immutable manifest and baked Nuplane lock.
    # Subtract the trial's two explicit additions to reproduce the original 68 selections.
    baseline = sorted(set(facts["enabled"]) - {DECISIONS, "ActorDecisionsWorkflows"})
    preset = dict(id="trial.elsa/essentials", revision=manifest_id[7:], targets=[
        dict(id="server", host="elsa/essentials", platform="linux/arm64", baseImage=manifest_id,
             contextSha256=profile["shellSha256"], packageSource="baked", packages=[], enabled=baseline, disabled=[])])
    descriptors = [dict(id=f["id"], requires=sorted(f["requires"]), packageId=None, manifestId=None,
                        publicBooleanSettings=[]) for f in facts["closure"]]
    inventory = dict(id="trial.elsa/features", revision=profile["lockSha256"],
                     hosts=[dict(id="elsa/essentials", available=[], features=descriptors)])
    app = json.loads((SHARED / "application.json").read_bytes())
    for name, raw in [("catalog", (SHARED / "catalog.json").read_bytes()),
                      ("mappings", mapping),
                      ("inventory", json.dumps(inventory, sort_keys=True).encode()),
                      ("preset", json.dumps(preset, sort_keys=True).encode())]:
        doc = json.loads(raw)
        (directory / (name + ".json")).write_bytes(raw)
        app["intent"][name] = dict(id=doc["id"], revision=doc["revision"], sha256=hashlib.sha256(raw).hexdigest())
    if split:
        app["connections"].append(dict(app["connections"][0], id="secondary"))
        app["overrides"].append(dict(target="server", consumer="example/decisions", slot="store", connection="secondary"))
    path = directory / "application.json"
    path.write_text(json.dumps(app))
    review = json.loads(subprocess.check_output(["dotnet", CLI, "requirements", path]))
    target, = review["plan"]["composition"]["targets"]
    check(target["enabled"] == facts["enabled"] and target["closure"] == descriptors,
          "Keelchart disagrees with the image's manually selected features or dependency closure")
    evidence = dict(planDigest=review["planDigest"], targets=[
        dict(id="server", platform="linux/arm64", imageDigest=manifest_id)])
    receipt = directory / "evidence.json"
    receipt.write_text(json.dumps(evidence))
    manifest = json.loads(subprocess.check_output(["dotnet", CLI, "manifest", path, receipt]))
    check(manifest["requirements"] == review["plan"]["requirements"], "Manifest differs from review")
    return manifest


def project(docker, connection, profile):
    native = profile != CONTROL
    with tempfile.TemporaryDirectory() as work:
        facts = enrollment(docker, Path(work), connection, profile)
        plans = [review(Path(work), facts, split, profile) for split in (False, True)]
    enrolled = sorted(p["featureId"] for p in facts["participants"])
    rules = json.loads((HERE / "mappings.json").read_bytes())["rules"]
    workflow = next(r for r in rules if r["contribution"] == "example/workflows")
    participants = set(workflow["features"]) - {KERNEL}
    if native:
        participants.add(DECISIONS)
        check(profile["decisionsSha256"] in facts["decisionPackages"].values() and
              facts["hostDigest"] == profile["hostSha256"], "Unexpected native binaries")
    check(enrolled == sorted(participants), "Requalify changed native enrollment")
    check(all(p["resourceName"] == "primary" and p["selectionKind"] == "RootDefault"
              for p in facts["participants"]), "Unexpected default provenance")
    expected = {f"{feature}:{key}": value for feature in enrolled
                for key, value in [("Provider", "PostgreSql"), ("ConnectionName", "Shared")]}
    check(facts["patch"] == expected, "Unexpected EF projection")
    return {**profile, "bakedPackages": facts["packageCount"],
            "explicitFeatures": len(facts["enabled"]), "expandedFeatures": len(facts["closure"]),
            "nativeParticipants": enrolled, "explicitMapping": None if native else DECISIONS,
            "decisionPackages": facts["decisionPackages"]}, None if native else facts["patch"], plans
