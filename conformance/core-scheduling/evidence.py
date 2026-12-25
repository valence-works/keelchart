"""Read the two historical Rivetline builds independently of the catalog, mapping and planner."""
import base64
import hashlib
import json
from pathlib import Path
import struct
import zipfile


RECEIPTS = {
    "elsa-core": "d0ec583bd6d3498ddba0d9d3841ac3bfab6e89a8ad32f406a7d8d596da8c552d",
    "elsa-core-plus-timer": "ab462e290ed0bee32f2456962f35e42c27bfe5b80415e302aaee6c22e0821699",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return (json.dumps(obj, indent=2) + "\n").encode()


def tree(path):
    result = {}
    for item in [path, *path.rglob("*")]:
        check(not item.is_symlink(), "Unexpected context link")
        name = item.relative_to(path).as_posix()
        result[name] = [item.stat().st_mode & 0o777, None if item.is_dir() else sha(item.read_bytes())]
    return result


def context_hash(entries):
    # Rivetline DistributionFiles.SnapshotAsync at 2552e3e1. Pre-order, ordinal file names.
    digest = hashlib.sha256()
    for path in sorted(entries, key=lambda x: () if x == "." else Path(x).parts):
        mode, content = entries[path]
        fields = ["file" if content else "directory", "." if path == "." else "./" + path, str(mode)]
        if content:
            fields.append("sha256:" + content)
        for field in fields:
            raw = field.encode()
            digest.update(struct.pack(">I", len(raw)) + raw)
    return "sha256:" + digest.hexdigest()


def package_hash(packages):
    normalized = sorted((p["id"], p["version"], p["sha512"]) for p in packages)
    return sha(encode(normalized))


def archive_facts(archive, package):
    check(base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode() == package["sha512"],
          "Archive SHA-512 mismatch for " + package["id"])
    with zipfile.ZipFile(archive) as z:
        if "elsa-package.json" not in z.namelist():
            return []
        manifest = json.loads(z.read("elsa-package.json"))
    check(manifest["package"]["id"] == package["id"] and manifest["package"]["version"] == package["version"],
          "Unexpected package manifest identity")
    return [dict(id=f["extensions"]["cshellsFeatureName"], manifestId=f["id"], packageId=package["id"],
                 requires=sorted(d["featureId"] for d in f["dependencies"] if not d["optional"]),
                 publicBooleanSettings=sorted(s["name"] for s in f["settings"]
                                              if s["jsonType"] == "boolean" and not s["secret"]
                                              and not s["extensions"].get("sensitive")))
            for f in manifest["features"]]


def native_closure(enabled, descriptors):
    # Independent fixed point using the actual archive manifests, never the Keelchart rules.
    names = set(enabled)
    while True:
        expanded = names.union(*(descriptors[k]["requires"] for k in names))
        if expanded == names:
            return sorted(names)
        names = expanded


def inspect_build(recipes, receipts, name):
    receipt_path = receipts / name / "build-receipt.json"
    check(sha(receipt_path.read_bytes()) == RECEIPTS[name], "Wrong reference receipt for " + name)
    receipt = json.loads(receipt_path.read_bytes())
    recipe_bytes = (recipes / (name + ".recipe.json")).read_bytes()
    lock_bytes = (recipes / (name + ".lock.json")).read_bytes()
    recipe, lock = json.loads(recipe_bytes), json.loads(lock_bytes)
    check("sha256:" + sha(recipe_bytes) == receipt["recipeSha256"] == lock["recipeSha256"], "Recipe drift")
    check("sha256:" + sha(lock_bytes) == receipt["lockSha256"], "Distribution lock drift")
    check(recipe["source"] == receipt["source"], "Unexpected producer")
    result = {}
    check(all(len(doc["targets"]) == 2 for doc in (recipe, lock, receipt)), "Expected exactly two targets")
    for target, locked, built in zip(recipe["targets"], lock["targets"], receipt["targets"]):
        key = target["name"]
        for field in ("name", "platform", "baseImage"):
            check(target[field] == locked[field] == built[field], "Target mismatch in " + field)
        check(locked["packages"] == built["packages"], "Receipt inventory mismatch")
        context = recipes / target["context"]
        files = tree(context)
        check(context_hash(files) == locked["contextSha256"], "Context mismatch in " + key)
        shell = json.loads((context / "shells.json").read_bytes())
        features = next(iter(shell["CShells"]["Shells"].values()))["Features"]
        enabled = sorted(k for k, v in features.items() if v is not False)
        disabled = sorted(k for k, v in features.items() if v is False)
        feed = Path(target["packageFeed"])
        # Normalize the machine-specific prefix of the retained local feed.
        source = "/".join(feed.parts[-2:])
        check(Path(target["packageInventory"]) == context / feed.parent.name / "nuplane.lock.json",
              "Unexpected profile inventory")
        packages = locked["packages"]
        descriptors = {}
        for package in packages:
            archive = feed / (package["id"] + "." + package["version"] + ".nupkg").lower()
            for desc in archive_facts(archive, package):
                check(desc["id"] not in descriptors, "Duplicate native feature")
                descriptors[desc["id"]] = desc
        if key == "studio":
            # The stock frontend also selects built-ins outside the two package manifests.
            for feature in set(enabled) - descriptors.keys():
                descriptors[feature] = dict(id=feature, manifestId=None, packageId=None,
                                            requires=[], publicBooleanSettings=[])
        if key == "server" and name == "elsa-core-plus-timer":
            with zipfile.ZipFile(feed / "elsa.activities.scheduling.4.0.33-preview.nupkg") as z:
                dll = z.read("lib/net10.0/Elsa.Activities.Scheduling.dll")
            check(sha(dll) == files["app/profile-activities/Elsa.Activities.Scheduling.dll"][1],
                  "The staged activity differs from its archive")
        closure = native_closure(enabled, descriptors)
        result[key] = dict(
            host="pilot.elsa/core-" + key, packages=packages, shell=shell, files=files,
            enabled=enabled, disabled=disabled, descriptors=descriptors,
            control=dict(host="pilot.elsa/core-" + key, packageSource=source,
                         platform=locked["platform"], baseImage=locked["baseImage"],
                         contextSha256=locked["contextSha256"], packageCount=len(packages),
                         inventorySha256=package_hash(packages), enabled=enabled, disabled=disabled,
                         closure=closure, descriptorsSha256=sha(encode([descriptors[k] for k in closure])),
                         manifest=built["imageManifestDigest"]))
    check(set(result) == {"server", "studio"}, "Expected a Core pair")
    return recipe["source"]["revision"], result, dict(recipe=sha(recipe_bytes), lock=sha(lock_bytes),
        receipt=RECEIPTS[name], targets={k: v["control"] for k, v in result.items()})


def capture_inputs(revision, stock, archive):
    # The candidate is a separately supplied published archive. Its availability and descriptors
    # do not come from a diff against the manually enabled distribution.
    addon = dict(id="Elsa.Activities.Scheduling", version="4.0.33-preview",
                 sha512=base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode())
    addon_features = archive_facts(archive, addon)
    targets, hosts = [], []
    for key, base in stock.items():
        targets.append(dict(id=key, host=base["host"], platform=base["control"]["platform"],
                            baseImage=base["control"]["baseImage"], contextSha256=context_hash(base["files"])[7:],
                            packageSource=base["control"]["packageSource"], packages=base["packages"],
                            enabled=base["enabled"], disabled=base["disabled"]))
        features = list(base["descriptors"].values())
        if key == "server":
            features.extend(addon_features)
        hosts.append(dict(id=base["host"], available=[addon] if key == "server" else [],
                          features=sorted(features, key=lambda f: f["id"])))
    return {
        "preset": dict(id="pilot.elsa/core", revision=revision, targets=targets),
        "inventory": dict(id="pilot.elsa/manifests", revision=revision, hosts=hosts),
    }


def capture(recipes, receipts, archive):
    revision, stock, plain = inspect_build(recipes, receipts, "elsa-core")
    inputs = capture_inputs(revision, stock, archive)
    other, timer, scheduled = inspect_build(recipes, receipts, "elsa-core-plus-timer")
    check(revision == other, "Core revisions differ")
    check(stock["studio"] == timer["studio"], "Manual Studio targets differ")
    inputs["control"] = dict(stock=plain, scheduled=scheduled,
                             stockFiles={k: v["files"] for k, v in stock.items()},
                             stockShell=stock["server"]["shell"])
    return inputs
