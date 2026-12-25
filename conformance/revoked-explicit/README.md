# A revoked connection never falls back to the default

Three consumers need a relational store. One inherits the default connection, `primary`. Two are explicitly assigned to `telemetry`. When `telemetry` goes away, those two must fail in place, even though `primary` would work. Only deliberately removing the two assignments may move them to `primary`.

[`revoked-binding.json`](revoked-binding.json) is the unchanged fixture from the [ACS incubation work](https://github.com/valence-works/application-capability-spec/tree/9330ed6990f65b62cf8a174b93cf84b30a737b8e/conformance/revoked-explicit). It contains no Keelchart types, so other implementations can use it too. The test replays its three steps for both sets of native feature names in the fixture.

```sh
dotnet build Keelchart.slnx -c Release
python3 -B conformance/revoked-explicit/test_revocation.py
```

## What this covers

Keelchart plans logical connections and has no revoked state. Whether a real connection is still authorized is checked at deployment. The test represents revocation as `telemetry` no longer being in the application's list of connections, and separately as `telemetry` losing its write role.

Keelchart refuses the whole plan at the first failing slot. The fixture's per-slot results for the revoke step, including the unaffected `primary/default` slot, are therefore not compared. The test refuses both assignments together, then each one alone. The fixture's `scope` is not used, because scopes belong to deployment. Its `batch` and `extension` settings are not used either, because Keelchart supports only Boolean settings.

The original ACS branch also has a Python resolver and a SQLite worker that check the deployment side. They were not moved, so that Keelchart keeps a single resolver.
