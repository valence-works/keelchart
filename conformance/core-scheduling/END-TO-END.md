# Keelchart end-to-end proof · 18 December 2026

**Passed on Linux ARM64.** Keelchart selected stock Elsa Core and Core with Run on a schedule. Both plans produced fresh Server and Elsa Studio images through Rivetline. Separate locked builds preserved the reviewed inputs. Both scheduled Server images executed recurring starts and authored Timers.

## What ran

- Keelchart [5d380627](https://github.com/valence-works/application-capability-spec/commit/5d3806272b350c6496d818215aed2dcc133915c2) supplied the CLI and the two pinned intents.
- The [fixture adapter](prepare.py) copied the stock contexts, applied the planned Server edits, extracted the requested DLL from the verified add-on, and staged exactly the planned archives. It checked the resulting files against the manual controls before invoking Rivetline. The manual Timer recipe and context were excluded from generation.
- [Rivetline 2552e3e1](https://github.com/valence-works/rivetline/commit/2552e3e1e8f9d5e9195a181ebe9089e0dbbba78e) used its baked-inventory mode. The local CLI package SHA-256 was `b1aa93d98ed42ecba8a186fb76842c5e6751f2d7b4e4b7f58695dd71bd129ebb`. The image source was [Elsa 02d9d48e](https://github.com/elsa-workflows/elsa-foundation/commit/02d9d48e1302bd0b5e5e4b37250c4288d2428c31).
- Two [network-isolated BuildKit workers](results/arm64/builder-networks.txt) started with independent caches. The replay used a relocated copy with relative paths, the original lock, both OCI bases, both target contexts and the local package archives. Rivetline reads those bundled archives even with `--locked`. No upstream feed was required. The retained Server base directory had lost its blobs. Its original index, ARM64 manifest, config and layers were recovered from a local BuildKit content store and verified by digest. Only ARM64 was qualified.
- Both lock files stayed byte-identical. Withholding Scheduling from the replay bundle [failed package verification](results/arm64/missing-archive.log) before any success receipt. Restoring it allowed the replay to finish.

[Build evidence](results/arm64/builds.json) records the exact plan, recipe, lock, receipt, package inventory, context, platform base, manifest, config and OCI archive hashes. Each stage preserved the same Studio manifest and blobs across both variants. The export timestamp in `index.json` changed the outer tar hash. The two workers produced different image digests, so the probes used each Server manifest independently.

| Server | Fresh manifest prefix | Replay manifest prefix | Runtime evidence |
| --- | --- | --- | --- |
| Stock Core | `25d7bfdf7f6d` | `1ce849878d74` | [Fresh](results/arm64/fresh-stock.json) · [Replay](results/arm64/replay-stock.json) |
| Core + Scheduling | `84f71e98b6ad` | `af5a30e54d38` | [Fresh](results/arm64/fresh-scheduled.json) · [Replay](results/arm64/replay-scheduled.json) |

## What the runtime proved

Each Server started with an empty Nuplane cache and disposable identity settings in a new container without network access. The protected API challenged anonymous access, sign-in succeeded and a published JavaScript workflow computed 42. Stock had no Timer and returned HTTP 404 for the standalone trigger catalog. On the scheduled images the activated Scheduling package matched the lock by version and SHA-512.

1. A standalone 15-second recurring trigger delivered an occurrence to a subscribed publication. Its delivery ID, occurrence ID, accepted revision, workflow execution and committed output are recorded together.
2. An authored `Elsa.Timer` followed by WriteLine completed a draft `fire-now` test. A separate published workflow started automatically twice at the authored `PT15S` setting. The two distinct executions of each publication committed both nodes and emitted the expected marker twice. The measured gaps were about 17 and 16 seconds. This checks recurrence without promising exact timing.

All eight scheduling executions completed with distinct IDs. Each instance returned an empty incidents array. The kernel's aggregate incident count was null. The smoke tests also inspected committed history and actual log output.

**Host observation.** On all four Servers, Nuplane reconciliation attempted a shell replacement that `WorkflowsRuntimeKernelOptionalHttpHosting` refused because replacement requires a restart. Generation 1 remained active. Another ordinary workflow completed on each Server, and the published Timers continued firing. Both stock and scheduled logs also reported a type discovery warning for the EF Core analyzer assembly. These findings are recorded separately from workflow incidents. Live shell replacement remains unqualified.

## Repeat the proof

From the repository root, build `Keelchart.slnx` in Release. Use the original stock recipe with its mounted contexts and package feeds, the verified Scheduling archive, and a directory containing the pinned `server` and `studio` OCI base layouts. Set `TOOLS` to [Elsa smoke helpers at b86c7efa](https://github.com/elsa-workflows/elsa-foundation/tree/b86c7efa87b5b64737a5c7cf910bc39674c7edc0/tools/docker-profiles). Use the pinned Rivetline CLI, two fresh Docker Buildx builders with `--driver docker-container --driver-opt network=none`, Docker with a manifest-aware image store, and OpenSSL.

```sh
set -eu
proof="$PWD/conformance/core-scheduling"
work=$(mktemp -d)
python3 "$proof/prepare.py" "$STOCK_RECIPE" "$BASES" "$ARCHIVE" "$work/inputs"
cd "$work"
for variant in stock scheduled; do
  BUILDX_BUILDER="$FRESH_BUILDER" rivetline build \
    --recipe "inputs/$variant/recipe.json" --output "fresh/$variant"
done
cp -R inputs bundles
mv inputs original-inputs
for variant in stock scheduled; do
  lock="bundles/$variant/distribution.lock.json"
  cp "fresh/$variant/distribution.lock.json" "$lock"
  BUILDX_BUILDER="$REPLAY_BUILDER" rivetline build --locked --lock "$lock" \
    --recipe "bundles/$variant/recipe.json" --output "replay/$variant"
  cmp "$lock" "fresh/$variant/distribution.lock.json"
done
python3 "$proof/check_builds.py" . "$TOOLS"
for stage in fresh replay; do
  for variant in stock scheduled; do
    docker load -i "$stage/$variant/server.oci.tar"
    python3 "$proof/runtime.py" . "$TOOLS" "$stage" "$variant"
  done
done
```

The local evidence bundle retains the generated inputs, lock files, receipts, helpers, CLI package and all eight OCI archives. Only compact results are committed. The offline test checks recorded evidence against current plans. It does not execute Docker. This exercise covers the headless path only. Rivetline Studio, native AMD64, live replacement and release qualification are outside its scope.
