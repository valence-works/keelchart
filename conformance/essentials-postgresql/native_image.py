"""Layer the pilot host and a locally packed Decisions provider over the Phase 5.2 control."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

from projection import IMAGE, LOCK, SHELL, KERNEL, check

work = Path(sys.argv[1])
context = work / "context"
profile = context / "profile"
packages = profile / "packages"
packages.mkdir(parents=True, exist_ok=True)
package_id = "Elsa.Decisions.Persistence.EntityFrameworkCore"
version = "4.0.6-native.1"
archive = work / f"{package_id}.{version}.nupkg"
host = next(work.glob("fefd*/server/apps/Elsa.Foundation.Host/bin/Release/net10.0/Elsa.Foundation.Host.dll"))
shutil.copy(host, context)
shutil.copy(archive, packages / archive.name.lower())


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


source = docker("create", "--pull=never", IMAGE)
try:
    for name in ["shells.json", "profile-desired.json", "nuplane.lock.json"]:
        docker("cp", f"{source}:/app/profile/{name}", str(profile))
finally:
    docker("rm", "-v", source)
shell = profile / "shells.json"
lock = profile / "nuplane.lock.json"
check(digest(shell) == SHELL and digest(lock) == LOCK, "Unexpected base profile")
for path in [profile / "profile-desired.json", lock]:
    data = json.loads(path.read_bytes())
    entry, = [p for p in data["packages"] if p["id"] == package_id]
    check(entry["version"] == "4.0.6-preview", "Unexpected Decisions version")
    entry["version"] = version
    if path == lock:
        entry["hash"] = "sha512:" + base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode()
    path.write_text(json.dumps(data, indent=2))

# This fixed-provider profile replaces the prior image's explicit SQLite kernel selection.
data = json.loads(shell.read_bytes())
kernel = data["CShells"]["Shells"]["default"]["Features"][KERNEL]
kernel["Provider"] = "PostgreSql"
del kernel["SqlitePath"]
shell.write_text(json.dumps(data, indent=2))
tag = "keelchart-native-" + uuid.uuid4().hex[:12]
(context / "Dockerfile").write_text(f"""FROM {tag}:control
USER root
RUN rm /app/profile/packages/elsa.decisions.persistence.entityframeworkcore.4.0.6-preview.nupkg
COPY Elsa.Foundation.Host.dll /app/
COPY profile/ /app/profile/
USER 1654
""")
docker("tag", IMAGE, tag + ":control")
try:
    docker("build", "--network=none", "--pull=false", "--platform=linux/arm64", "-t", tag, str(context))
finally:
    docker("image", "rm", tag + ":control")
image = docker("image", "inspect", "-f", "{{.Id}}", tag)
source = docker("create", "--pull=never", image)
try:
    manifest = docker("inspect", "-f", "{{.ImageManifestDescriptor.Digest}}", source)
finally:
    docker("rm", "-v", source)
info = dict(imageIndex=image, imageManifest=manifest, lockSha256=digest(lock), shellSha256=digest(shell),
            hostSha256=digest(host), decisionsSha256=digest(archive), baseImageIndex=IMAGE,
            elsaChange=sys.argv[3])
Path(sys.argv[2]).write_text(json.dumps(info, indent=2) + "\n")
print(tag, manifest)
