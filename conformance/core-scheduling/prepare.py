"""Materialize the two reviewed Keelchart plans using only stock Core and the add-on archive."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

from evidence import check, context_hash, encode, sha, tree
from verify import read_control, compare, plan, server_content


def prepare(stock_recipe, bases, addon, output):
    control = read_control()
    raw = stock_recipe.read_bytes()
    check(sha(raw) == control["stock"]["recipe"], "Unexpected stock recipe")
    stock = json.loads(raw)
    output.mkdir()
    for variant, name in (("stock", "core"), ("scheduled", "scheduling")):
        proposal = plan(name)
        compare(proposal, control, variant)
        folder = output / variant
        folder.mkdir()
        (folder / "plan.json").write_bytes(encode(proposal))
        recipe = dict(schemaVersion=1, source=stock["source"], targets=[])
        for target, original in zip(proposal["targets"], stock["targets"]):
            key = target["id"]
            check(key == original["name"], "Target order mismatch")
            context = folder / key
            baseline = stock_recipe.parent / original["context"]
            check(context_hash(tree(baseline)) == "sha256:" + target["baselineContextSha256"],
                  "Stock context drift")
            shutil.copytree(baseline, context)
            layout = folder / "bases" / key
            shutil.copytree(bases / key, layout)
            feed = folder / "archives" / key / target["packageSource"]
            feed.mkdir(parents=True)
            selected = {}
            for package in target["packages"]:
                filename = (package["id"] + "." + package["version"] + ".nupkg").lower()
                source = Path(original["packageFeed"]) / filename
                if package["id"] == "Elsa.Activities.Scheduling":
                    source = addon
                dest = feed / filename
                shutil.copyfile(source, dest)
                digest = base64.b64encode(hashlib.sha512(dest.read_bytes()).digest()).decode()
                check(digest == package["sha512"], "Archive drift in " + filename)
                selected[package["id"]] = dest
            if key == "server":
                shell = json.loads((context / "shells.json").read_bytes())
                for path, data in server_content(target, shell).items():
                    (context / path).write_bytes(data)
                for asset in target["assets"]:
                    with zipfile.ZipFile(selected[asset["packageId"]]) as archive:
                        data = archive.read(asset["entry"])
                    check(sha(data) == asset["sha256"], "Activity DLL drift")
                    dest = context / asset["destination"]
                    with dest.open("xb") as file:
                        file.write(data)
                    dest.chmod(0o644)
            check(context_hash(tree(context)) == control[variant]["targets"][key]["contextSha256"],
                  "Materialized context differs from manual control")
            inventory = Path(original["packageInventory"]).relative_to(baseline)
            recipe["targets"].append(dict(name=key, platform=target["platform"], baseImage=target["baseImage"],
                baseLayout=str(layout.relative_to(folder)), context=key, allowPrerelease=True,
                packageFeed=str(feed.relative_to(folder)), packageInventory=str(Path(key) / inventory)))
        (folder / "recipe.json").write_bytes(encode(recipe))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("stock_recipe", "bases", "addon", "output"):
        parser.add_argument(arg, type=Path)
    prepare(**vars(parser.parse_args()))
