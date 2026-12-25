# Essentials + Decisions on PostgreSQL

## Phase 5.3 · Native enrollment

[The native run](native-receipt.json) uses the same [Phase 5.1 application and catalog](../shared-persistence/README.md) with one deployment declaration.

```json
{
  "Elsa": {
    "Persistence": {
      "DefaultResource": "primary",
      "Resources": {
        "primary": { "Provider": "PostgreSql", "ConnectionName": "Shared" }
      }
    }
  }
}
```

Deployment supplies the value of `ConnectionStrings:Shared`. Foundation Host runs its own EF preparation. All six participating features, including Decisions, inherit `primary`. The external probe checks enrollment independently. Its patch is discarded. The fixed PostgreSQL kernel profile uses the runtime artifacts connection. Identity and auxiliary SQLite stores remain outside this test.

The same image runs three cases. An unknown Decisions binding must return `resource-not-found` before any public tables appear. The shared run verifies PostgreSQL rows and recovers both executions and the published decision in a fresh container. The final run adds `secondary` and sets only `CShells:Shells:default:Configuration:Elsa:Persistence:Bindings:DecisionsEntityFrameworkCore` to that resource. It checks the workflow and decision stores in separate databases.

### Repeat the native run

Use the [prerequisites below](#repeat-the-check), including the private control image and PostgreSQL image. From the repository root, point `ELSA` at a local Elsa Foundation checkout containing the commit named in [build-native.sh](build-native.sh).

```sh
dotnet build Keelchart.slnx -c Release
pilot=conformance/essentials-postgresql
work=$(mktemp -d)
bash "$pilot/build-native.sh" "$ELSA" "$work/image.json"
python3 -B "$pilot/qualify.py" --native "$work/image.json" "$work/receipt.json"
```

The build applies just the host and Decisions changes to the control's historical source revisions. It replaces the host assembly and one locally packed Decisions archive, updates the offline lock and desired package list, and replaces the baked SQLite kernel selection with PostgreSQL. The other 198 archives come from the control. New builds can have different digests. The generated receipt can also serve as the image descriptor while the exact image is available locally.

This is an isolated Linux ARM64 compatibility test. The historical host restore reports NU1903 for `Microsoft.Bcl.Cryptography` 10.0.2. Keep the image local to this test. No package or image publication is required.

## Phase 5.2 · Original image control

Phase 5.2 qualifies the existing [Packboat #55 ARM64 image](https://github.com/valence-works/packboat/issues/55#issuecomment-7435582163) with the [Phase 5.1 application and catalog](../shared-persistence/README.md). [The recorded run](receipt.json) passed with explicit host configuration on PostgreSQL 17.12. **Automatic shared persistence is incomplete in this image.**

| Run | Observed result |
| --- | --- |
| Root default only | Write Line and Purchase Approval both succeeded. PostgreSQL had zero public tables. |
| Shared `primary` | Both consumers used the same database. A fresh host with a new data volume could read both executions, the decision version and the approval output. |
| Explicit Decisions override | Workflows stayed on `primary`. Decisions used `secondary`. Each database lacked the other store's principal table. |

## Why the mapping matters

[The probe](Enrollment.cs) uses the image's own CShells discovery and `EfPersistencePreparation.Prepare` in a separate container. Five active EF features select the root default. The [pinned Decisions feature](https://github.com/elsa-workflows/elsa-foundation/blob/5f45a3b687874c9137742f8633c30649106824a8/extensions/Decisions/src/Persistence/EntityFrameworkCore/DecisionsEntityFrameworkCoreFeature.cs) supports a named connection but lacks `EfPersistenceResourceParticipant`. The control also shows that this host does not apply the prepared settings from the root configuration alone.

[The fixture](qualify.py) applies the five prepared provider and connection name pairs, projects Decisions explicitly, sets the kernel provider to `PostgreSql` and clears the baked `SqlitePath`. The kernel uses the runtime artifacts connection. Identity and unrelated auxiliary settings still use disposable SQLite. The native run above exercises both changes.

[The mapping](mappings.json) treats packages as baked. [The review](projection.py) reconstructs the trial's 68 original selections by removing its two Decisions additions, then compares Keelchart's 70 selections and 81 expanded features against the pinned image. It checks the baked lock and shell hashes and produces a temporary application requirements manifest for each layout. This is a retrospective comparison with a prebuilt image. The original build did not attest these new plans.

## Repeat the check

Use .NET 10, Python 3, OpenSSL and Docker with Linux ARM64 support and local bind mounts. Load the reviewed private archive if the image is absent. Its SHA-256 is `40a5f9c2a3fec548cc53f3d31eeba5e2c645cb1fd8aa7a0c5d3f5a609ddd0d53`. The archive and credentials are excluded from this repository.

```sh
# From the repository root, with the reviewed image already loaded
docker pull postgres@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73
dotnet build Keelchart.slnx -c Release
python3 -B conformance/essentials-postgresql/qualify.py
```

Append a file path to write a new receipt. The runner creates an internal network, temporary database storage and disposable sign-in credentials. It publishes no ports. It runs migrations, signs in, publishes [the approval table](https://github.com/elsa-workflows/elsa-foundation/blob/5f45a3b687874c9137742f8633c30649106824a8/specs/1195-business-decisions/evidence/interop/matrix/approval.dmn), and requires two completed workflows with zero incidents, a unique Write Line log marker and `500 → Automatic`. It matches the decision version, owner and content hash, workflow versions, executable IDs, kernel execution references and terminal output reference against SQL rows. Run IDs change each time. The override uses new empty databases and performs no data migration.
