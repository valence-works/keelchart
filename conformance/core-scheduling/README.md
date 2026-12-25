# Keelchart · Core + Scheduling

Keelchart turns a pinned preset and a capability selection into a reviewable application plan. This experiment checks one question. Does selecting **Run on a schedule** reproduce the manual **Core + Timer** composition for the Linux ARM64 Server and Elsa Studio pair?

## Run the comparison

Use the .NET 10 SDK and Python 3.9 or later from the repository root. The CLI and verification suite use only standard libraries. The checked-in comparison needs no package feeds, Docker daemon or retained build directories.

```sh
dotnet build Keelchart.slnx -c Release
python3 conformance/core-scheduling/verify.py
python3 conformance/core-scheduling/test_planner.py -v
```

Inspect a complete plan with either intent file.

```sh
dotnet src/Keelchart.Cli/bin/Release/net10.0/keelchart.dll plan conformance/core-scheduling/core.json
dotnet src/Keelchart.Cli/bin/Release/net10.0/keelchart.dll plan conformance/core-scheduling/scheduling.json
```

The CLI reads the four JSON documents beside the intent. Success writes a plan to stdout. Usage errors exit 1. Invalid inputs exit 2 with a diagnostic on stderr and no partial plan. For example, removing `WorkflowsRuntimePreparedStandaloneSourcePump` while selecting Scheduling fails with `required-feature-removed`.

## How to read the plan

The [SDK](../../src/Keelchart/KeelchartPlanner.cs) accepts five UTF-8 snapshots. The [intent](scheduling.json) pins each input by ID, revision and SHA-256 of the file bytes. Changing any document requires an explicit pin update. Preserve LF endings.

| Input | Responsibility |
| --- | --- |
| [Catalog](catalog.json) | Portable capability, recurring starts and Timer contributions, and their required contribution edges |
| [Preset](preset.json) | Stock targets, platform bases, context fingerprints, package sources, pinned archives and explicit shell selections |
| [Mappings](mappings.json) | Separately pinned Elsa rules for this catalog and preset, including a public Boolean setting and a DLL staging request |
| [Inventory](inventory.json) | Available archive and passive manifest facts, including native names, manifest identities, required edges and public Boolean settings |

The output carries normalized intent, selected contributions, target requests and reasons. Follow a feature back through its dependency edges to a contribution or the preset. The two contributions request `Elsa.Activities.Scheduling 4.0.33-preview` once each. The plan retains both reasons and emits one archive. Clearing `capabilities` recomputes from stock while preserving explicit `enable`, `remove` and `settings` edits. Conflicting edits fail.

The experimental `keelchart/pilot-1` reader rejects unknown fields, ambiguous mappings and missing evidence for a required selection. It supports exact pins and sparse Boolean settings. It performs no package resolution, file staging, code activation or secret lookup. NuGet and Rivetline retain their existing resolution, lock and build responsibilities.

## Expected and observed results

Both manual controls matched. Declared counts include explicitly enabled features and their transitive required dependencies. Six stock Studio built-ins are opaque host selections with no inferred edges.

| Target | Archives | Explicit | Declared | Projected context SHA-256 |
| --- | ---: | ---: | ---: | --- |
| Stock Server | 157 | 43 | 45 | `56b6551f2e9ec733254a7db133e04b6cf005a150e7c3369952250b60df6a32ce` |
| Scheduled Server | 158 | 47 | 53 | `3129cd725b0571b43ed9fcaae32256d073f27568a709e476868dff0be2ebd9bf` |
| Elsa Studio in both | 2 | 8 | 8 | `d8ba0ab87bb48fd7b0133eeeeb4541ef15edbcd7c3283139b798e3ee54f3f392` |

Three explicit `false` values become enabled objects for `StandaloneTriggersApi`, `StandaloneScheduleTriggerAuthoring` and `PreparedStandaloneScheduleTriggers`. The plan adds `KernelActivitiesScheduling` and sets `WorkflowsRuntimeKernelOptionalHttpHosting.PreparedStandaloneStarts` to `true` while preserving provider, database path and tenant. Required manifest edges add schedule calculation, recurring triggers, source pump and persistence. No additional connection is needed.

## Evidence and limits

The manual controls come from the [Rivetline ARM64 run](https://github.com/valence-works/rivetline/pull/1#issuecomment-7729509719) at `2552e3e1e8f9d5e9195a181ebe9089e0dbbba78e` with [Elsa Core revision 02d9d48e](https://github.com/elsa-workflows/elsa-foundation/tree/02d9d48e1302bd0b5e5e4b37250c4288d2428c31/docker/profiles/core).

[Evidence capture](evidence.py) takes the stock baseline and a separately supplied Scheduling archive before examining the manual Timer variant. It reads both recipes, distribution locks, receipts, contexts and local package archives. It checks the archive bytes and derives required feature sets independently from `elsa-package.json`. The source identifies the local profile feed relative to its target. The original recipe hash covers the full local path. Upstream registry provenance is outside this evidence.

[The verifier](verify.py) compares both CLI plans with the pinned [manual control](control.json). It checks target identity, platform, base, source, the complete ID/version/SHA-512 inventory, enabled and disabled sets and full declared feature descriptors. A fixture-specific projection applies the plan to the stock shell and file list, regenerates the Nuplane lock and desired profile, and accounts for the staged activity DLL. It computes the [Rivetline context digest](https://github.com/valence-works/rivetline/blob/2552e3e1e8f9d5e9195a181ebe9089e0dbbba78e/src/ValenceWorks.Rivetline/DistributionFiles.cs#L79-L129) over paths, modes and content hashes. The entire Studio target must remain identical.

With the original artifacts still mounted at the paths in the recipes, also verify the snapshots against their sources. Supply the recipe directory, the parent of both build receipt directories and the `elsa.activities.scheduling.4.0.33-preview.nupkg` file.

```sh
python3 conformance/core-scheduling/verify.py \
  --recipes "$RECIPES" --receipts "$RECEIPTS" --archive "$ARCHIVE"
```

The offline comparison establishes equivalence of the planned build inputs for these pins. The stored image digests in the manual control identify historical builds. The [end-to-end proof](END-TO-END.md) records the fresh Keelchart builds, locked replays and workflow executions separately. This experiment makes no changes to Rivetline Studio or Elsa 4 GA gates.
