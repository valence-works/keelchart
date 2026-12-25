#!/usr/bin/env bash
# Build the two changed components against the Phase 5.2 source baselines.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
checkout=${1:?Pass the Elsa Foundation checkout containing the native enrollment commit}
descriptor=${2:?Pass an output path for the image descriptor}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
change=e86858b3a40f285457f69eb868292ce07aca5bb9
host=server/apps/Elsa.Foundation.Host
decisions=extensions/Decisions/src/Persistence/EntityFrameworkCore

build_component() (
    dir="$work/$1"
    mkdir "$dir"
    git -C "$checkout" archive "$1" -- '*.props' '*.targets' NuGet.config global.json .editorconfig \
        essentials/build essentials/src "$host" extensions/Decisions/src | tar -xf - -C "$dir"
    git -C "$checkout" diff "$change^" "$change" -- "$2/" | (cd "$dir" && git apply -)
    cd "$dir"
    project=$2
    command=$3
    shift 3
    dotnet "$command" "$project" "$@" -c Release -p:RestoreLockedMode=true -m:4
)

build_component fefd8d8089cd97a017ffaf44d22137ab04bd6e71 "$host" build
build_component 5f45a3b687874c9137742f8633c30649106824a8 "$decisions" pack -p:Version=4.0.6-native.1 -o "$work"
python3 -B "$here/native_image.py" "$work" "$descriptor" "$change"
