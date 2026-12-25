# Keelchart

Keelchart is a .NET library and command-line planner for modular applications. Select capabilities on a preset and inspect which features, packages and settings each host needs. For applications with logical connections, review which consumers share a resource and which need a separate binding.

Keelchart implements an experimental subset of the [Application Capability Specification draft](https://github.com/valence-works/application-capability-spec/blob/incubation/normative-draft/spec/draft.md). [Rivetline](https://github.com/valence-works/rivetline) can turn a reviewed composition into OCI images. The deployment system supplies actual endpoints and credentials.

## Try it locally

Install the .NET 10 SDK. The sample inputs are included and the planner works offline.

```sh
dotnet build Keelchart.slnx -c Release
cli=src/Keelchart.Cli/bin/Release/net10.0/keelchart.dll
dotnet "$cli" plan conformance/core-scheduling/scheduling.json
```

Compare that result with `core.json` in the same folder. The CLI verifies the pinned catalog, preset, mappings and inventory alongside the intent. The [Core and Scheduling walkthrough](conformance/core-scheduling/README.md) shows how the Backend and Studio plans differ.

## Review logical connections

```sh
pilot=conformance/shared-persistence
dotnet "$cli" requirements "$pilot/application.json"
dotnet "$cli" manifest "$pilot/application.json" "$pilot/build-evidence.json"
```

The [shared persistence example](conformance/shared-persistence/README.md) models two consumers using one logical PostgreSQL connection. Its evidence is synthetic. A deployment needs a binding for the connection. For an integration with additional prerequisites, see [Essentials and Decisions](conformance/essentials-postgresql/README.md).

## Install as a tool

No version is published yet. Pack the tool from a clone and install it from that folder.

```sh
dotnet pack src/Keelchart.Cli -c Release -o artifacts
dotnet tool install ValenceWorks.Keelchart.Cli --prerelease --tool-path .tools --source "$PWD/artifacts"
.tools/keelchart requirements conformance/shared-persistence/application.json
```

## Verify a change

Run with Python 3.10 or later after building the solution.

```sh
python3 -B conformance/core-scheduling/verify.py
python3 -B conformance/core-scheduling/test_planner.py
python3 -B conformance/shared-persistence/test_requirements.py
```

## Status and license

This public preview started from the Keelchart implementation and conformance fixtures in the ACS working tree at `50a83ea677c8bed477feb7ed907128d5aabf9824`. The wire formats are experimental. The archived results describe specific prior runs. No packages or images are published by these checks.

[MIT license](LICENSE) © 2026 Valence Works.
