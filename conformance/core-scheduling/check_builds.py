"""Verify both Rivetline builds and their locked replays against the original plans."""
import argparse
import json
from pathlib import Path
import sys
import tarfile

from evidence import check, context_hash, encode, package_hash, sha, tree
from verify import read_control, plan


def digest(path):
    return "sha256:" + sha(path.read_bytes())


def check_builds(root, tools):
    sys.path.insert(0, str(tools.resolve()))
    import oci_layout

    control = read_control()
    summary = {}
    for variant, name in (("stock", "core"), ("scheduled", "scheduling")):
        inputs = root / "bundles" / variant
        recipe = json.loads((inputs / "recipe.json").read_bytes())
        proposal = plan(name)
        check((inputs / "plan.json").read_bytes() == encode(proposal), "Planner output changed")
        fresh_lock = root / "fresh" / variant / "distribution.lock.json"
        check(fresh_lock.read_bytes() == (inputs / "distribution.lock.json").read_bytes(), "Lock changed")
        lock = json.loads(fresh_lock.read_bytes())
        check(lock["recipeSha256"] == digest(inputs / "recipe.json"), "Recipe changed")
        check(recipe["source"]["revision"] == proposal["intent"]["preset"]["revision"], "Source drift")
        summary[variant] = result = dict(plan=digest(inputs / "plan.json"), recipe=lock["recipeSha256"],
                                          lock=digest(fresh_lock), source=recipe["source"])
        for stage in ("fresh", "replay"):
            out = root / stage / variant
            receipt = json.loads((out / "build-receipt.json").read_bytes())
            check(receipt["source"] == recipe["source"] and receipt["recipeSha256"] == result["recipe"]
                  and receipt["lockSha256"] == result["lock"], "Receipt does not bind inputs")
            check(all(len(x["targets"]) == 2 for x in (recipe, lock, receipt)), "Incomplete pair")
            result[stage] = record = dict(receipt=digest(out / "build-receipt.json"),
                builderVersion=receipt["builderVersion"], toolchain=receipt["toolchain"], targets={})
            for target, spec, pin, image in zip(proposal["targets"], recipe["targets"], lock["targets"], receipt["targets"]):
                key = target["id"]
                expected = control[variant]["targets"][key]
                check(key == spec["name"] == pin["name"] == image["name"], "Target mismatch")
                for field in ("baseImage", "platform"):
                    check(target[field] == spec[field] == pin[field] == image[field], field + " mismatch")
                check(context_hash(tree(inputs / spec["context"])) == pin["contextSha256"] == expected["contextSha256"],
                      "Context drift")
                check(pin["packages"] == image["packages"] and package_hash(pin["packages"]) ==
                      package_hash(target["packages"]) == expected["inventorySha256"], "Inventory drift")
                base = inputs / spec["baseLayout"] / "blobs/sha256" / spec["baseImage"].split("@sha256:")[1]
                check(digest(base) == spec["baseImage"].split("@")[1], "Base index drift")
                child, = [m for m in json.loads(base.read_bytes())["manifests"]
                          if m["platform"]["os"] + "/" + m["platform"]["architecture"] == spec["platform"]]
                check(child["digest"] == image["basePlatformDigest"], "Base platform drift")
                archive = out / image["archive"]
                actual = oci_layout.describe(archive)
                with tarfile.open(archive) as tar:
                    for member in tar:
                        if member.isfile() and member.name.startswith("blobs/sha256/"):
                            check(sha(tar.extractfile(member).read()) == Path(member.name).name, "OCI blob drift")
                check(actual["platform"] == pin["platform"] and actual["config"] == image["configDigest"]
                      and actual["manifest"] == image["imageManifestDigest"]
                      and "sha256:" + actual["archiveSha256"] == image["archiveSha256"], "OCI mismatch")
                record["targets"][key] = dict(manifest=actual["manifest"], config=actual["config"],
                    archive=image["archiveSha256"], platform=actual["platform"], base=child["digest"],
                    context=pin["contextSha256"], inventory="sha256:" + package_hash(pin["packages"]),
                    count=len(pin["packages"]))
                print(variant, stage, key, actual["manifest"])
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("tools", type=Path)
    args = parser.parse_args()
    (args.root / "builds.json").write_bytes(encode(check_builds(args.root, args.tools)))
