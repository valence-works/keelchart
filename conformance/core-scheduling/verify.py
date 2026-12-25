"""Compare the CLI's plans with independently captured manual Rivetline inputs. No build effects."""
import argparse
import copy
import json
from pathlib import Path
import subprocess

from evidence import capture, check, context_hash, encode, package_hash, sha


HERE = Path(__file__).resolve().parent
CLI = HERE.parents[1] / "src/Keelchart.Cli/bin/Release/net10.0/keelchart.dll"
EPOCH = "1970-01-01T00:00:00Z"


def plan(name):
    command = ["dotnet", str(CLI), "plan", str(HERE / (name + ".json"))]
    return json.loads(subprocess.check_output(command))


def server_content(target, shell):
    # This fixture-specific projection is deliberately outside Keelchart. Resolve all edits from
    # the proposed plan and stock bytes, without reading Timer files or its expected context hash.
    features = shell["CShells"]["Shells"]["default"]["Features"]
    for key in target["disabled"]:
        features[key] = False
    for key in target["enabled"]:
        if key not in features or features[key] is False:
            features[key] = {}
    for setting in target["settings"]:
        features[setting["feature"]][setting["name"]] = setting["value"]

    packages = sorted(target["packages"], key=lambda p: p["id"].lower() + "/")
    lock = dict(schemaVersion="2.0", generatedAt=EPOCH, packages=[
        dict(id=p["id"], version=p["version"], feed="profile-packages",
             hash="sha512:" + p["sha512"], timestamp=EPOCH) for p in packages])
    desired = dict(schemaVersion="1.0", generatedAtUtc=EPOCH, packages=[
        dict(id=p["id"], version=p["version"], sourceHint="profile-packages") for p in packages])
    return {"shells.json": encode(shell), "app/nuplane.lock.json": encode(lock),
            "app/profile-desired.json": encode(desired)}


def compare(plan, control, variant):
    expected = control[variant]["targets"]
    check([t["id"] for t in plan["targets"]] == sorted(expected), "Wrong target set")
    check(plan["closureEvidence"] == "declared", "Unexpected evidence claim")
    for target in plan["targets"]:
        name = target["id"]
        ref = expected[name]
        for field in ("host", "packageSource", "platform", "baseImage", "enabled", "disabled"):
            check(target[field] == ref[field], f"{name} {field} mismatch")
        packages = target["packages"]
        check(len(packages) == ref["packageCount"] and package_hash(packages) == ref["inventorySha256"],
              f"{name} package ID/version/SHA-512 mismatch")
        check([d["id"] for d in target["closure"]] == ref["closure"], f"{name} native closure mismatch")
        check(sha(encode(target["closure"])) == ref["descriptorsSha256"], f"{name} descriptor mismatch")
        files = copy.deepcopy(control["stockFiles"][name])
        check("sha256:" + target["baselineContextSha256"] == context_hash(files), f"{name} baseline changed")
        if name == "server":
            for path, data in server_content(target, copy.deepcopy(control["stockShell"])).items():
                files[path][1] = sha(data)
            for asset in target["assets"]:
                files[asset["destination"]] = [0o644, asset["sha256"]]
        else:
            check(not target["settings"] and not target["assets"], "Unexpected Studio edits")
        check(context_hash(files) == ref["contextSha256"], f"{name} projected context mismatch")
        print(f'{variant} {name}: {len(packages)} archives, {len(target["enabled"])} explicit, '
              f'{len(ref["closure"])} declared, context {ref["contextSha256"]}')


def read_control():
    raw = (HERE / "control.json").read_bytes()
    check(sha(raw) == "36470a7f9aab8a237c8730559fa710c0a7d5f3c8b66765b8ac4013afc530c6dd", "Control drift")
    return json.loads(raw)


def verify(recipes=None, receipts=None, archive=None):
    control = read_control()
    if recipes:
        for key, observed in capture(recipes, receipts, archive).items():
            check(encode(observed) == (HERE / (key + ".json")).read_bytes(), f"Reference drift in {key}")
        print("Original receipts, recipes, locks, contexts, archive bytes and manifest snapshots verified.")
    stock, scheduled = plan("core"), plan("scheduling")
    compare(stock, control, "stock")
    compare(scheduled, control, "scheduled")
    check(stock["targets"][1] == scheduled["targets"][1], "Studio changed")
    reasons = {r["source"] for r in scheduled["reasons"] if r["kind"] == "package"
               and r["id"] == "Elsa.Activities.Scheduling" and r["target"] == "server"}
    check(reasons == {"example.scheduling/recurring-starts", "example.scheduling/timer-activity"},
          "Missing package provenance")
    check(scheduled["targets"][0]["assets"] == [dict(
        packageId="Elsa.Activities.Scheduling", entry="lib/net10.0/Elsa.Activities.Scheduling.dll",
        destination="app/profile-activities/Elsa.Activities.Scheduling.dll",
        sha256="7f0186101477fd1b3d1ee7c1d72afa920f2386bef828d6fca75a11d4ecb1b26a")],
        "Wrong activity staging request")
    print("PASS: both compositions match the manual controls. No images built or executed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipes", type=Path)
    parser.add_argument("--receipts", type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    if len({bool(args.recipes), bool(args.receipts), bool(args.archive)}) != 1:
        parser.error("Supply --recipes, --receipts and --archive together")
    verify(args.recipes, args.receipts, args.archive)
