# Keelchart

Keelchart plans modular applications from pinned declarations. It works offline and needs the .NET 10 runtime.

```sh
keelchart plan intent.json
keelchart requirements application.json
keelchart manifest application.json evidence.json
```

Each command reads `catalog.json`, `preset.json`, `mappings.json` and `inventory.json` from the folder that contains the first file. Results go to stdout. A rejected plan exits with code 2 and writes a JSON error to stderr.

- `plan` lists the features, packages and settings that each host needs.
- `requirements` adds the logical connections that each consumer uses.
- `manifest` binds a reviewed plan to built images. The evidence file supplies the plan digest and the platform and manifest digest of each image.

This is a preview. The file formats are experimental and can change between versions. See the [examples](https://github.com/valence-works/keelchart/tree/main/conformance).
