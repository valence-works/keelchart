# Two consumers, one logical PostgreSQL connection

Select purchase approval. The Decisions contribution requires Workflows. Each declares a relational read/write store in the [catalog](catalog.json). The [mapping](mappings.json) fixes PostgreSQL and identifies the native features, including DecisionStore enabled through a dependency. The [application](application.json) designates `primary` once for persistence. Neither consumer needs an authored override.

Run from the repository root with .NET 10 and Python 3.

```sh
dotnet build Keelchart.slnx -c Release
cli=src/Keelchart.Cli/bin/Release/net10.0/keelchart.dll
pilot=conformance/shared-persistence
dotnet "$cli" requirements "$pilot/application.json"
dotnet "$cli" manifest "$pilot/application.json" "$pilot/build-evidence.json"
python3 -B "$pilot/test_requirements.py" -v
python3 -B conformance/core-scheduling/test_planner.py -v
```

The first command after setup reports `build: ready`, `deployment: pending` and one pending binding, `primary`. The two entries in `plan.requirements` show their consumer, role and source. Build readiness covers the supplied declarations only. This synthetic host has no packages, database, image or verified runtime enrollment.

## Try an exception

Copy this directory to a scratch location. In the copy of `application.json`, add a second entry to `connections` with the same type, provider and roles as `primary` and ID `separate`. Set `overrides` to the following array.

```json
[
  { "target": "server", "consumer": "example/decisions", "slot": "store", "connection": "separate" }
]
```

Run `requirements` on the copy. Decisions now reports `explicit` and Workflows still reports `default`. Change the alternate to read-only and the review fails. Reset by removing only the override and reviewing again. The same applies to the pilot's public Boolean settings in `intent.settings`, where explicit false survives and removal restores inheritance.

## Evidence boundary

The experimental `keelchart/connections-1` format uses one application scope, one default per category and explicit target/consumer/slot assignments. Unknown fields, missing participants, active stores without a connection, competing defaults, invalid exceptions and incompatible types, roles or providers fail with exit 2. A physical assignment is a deployment prerequisite. The planner never infers it from an available store. It recognises a store only by the feature named in a slot mapping, so map every feature that opens its own connection. The rules for each contribution must together map all the slots it declares, including contributions you did not select. The existing `plan` command rejects slot-bearing declarations to prevent silent loss.

The second command recomputes the plan, checks its digest, exact target set, platforms and OCI digest syntax against [synthetic evidence](build-evidence.json), and writes [the example manifest](application-requirements.json) to stdout. Changes to authored assignments require fresh review even when the effective connection stays the same. A real producer must verify its receipt and association with the reviewed plan before supplying this evidence. The plan digest is SHA-256 over compact web-default System.Text.Json bytes of the normalized application plan. No secret, endpoint or environment assignment belongs in these inputs.

## Optional ACS resolver check

With the [preview core](https://github.com/valence-works/application-capability-spec/pull/12) commit available locally, pass the generated manifest to its unchanged resolver. This separate consumer supplies synthetic Development and Staging assignments. It checks both consumers in each scope and refuses revoked, read-only, out-of-scope and missing-reference cases. It performs no deployment.

```sh
scratch=$(mktemp -d)
dotnet new console -f net10.0 --no-restore -o "$scratch"
git show a49e0a28c09112b83b28ea35f6c91875e5afe970:reference/BindingPolicy/BindingResolver.cs > "$scratch/BindingResolver.cs"
cp "$pilot/CheckBindings.cs" "$scratch/Program.cs"
dotnet "$cli" manifest "$pilot/application.json" "$pilot/build-evidence.json" > "$scratch/manifest.json"
dotnet run --project "$scratch" -- "$scratch/manifest.json"
```
