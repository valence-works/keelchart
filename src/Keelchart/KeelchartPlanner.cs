namespace ValenceWorks.Keelchart;

public static partial class KeelchartPlanner
{
    /// <summary>Plan from UTF-8 snapshots, verifying every document against the caller's intent.</summary>
    public static CompositionPlan Plan(ReadOnlySpan<byte> intent, ReadOnlySpan<byte> catalog,
        ReadOnlySpan<byte> preset, ReadOnlySpan<byte> mappings, ReadOnlySpan<byte> inventory)
    {
        var request = PlanReader.Read<Intent>(intent);
        if (request.Schema != "keelchart/pilot-1")
            throw new PlanException("unsupported-schema", "Expected keelchart/pilot-1.");
        var declarations = PlanReader.Pinned<Catalog>(catalog, request.Catalog);
        var rules = PlanReader.Pinned<Mappings>(mappings, request.Mappings);
        if (declarations.Contributions.Any(c => c.Slots != null) || rules.Rules.Any(r => r.Slots != null))
            throw new PlanException("unsupported-schema", "Use the requirements planner for connection slots.");
        return Expand(request, declarations, PlanReader.Pinned<Preset>(preset, request.Preset), rules,
            PlanReader.Pinned<Inventory>(inventory, request.Inventory));
    }

    private static CompositionPlan Expand(Intent intent, Catalog catalog, Preset preset, Mappings mappings, Inventory inventory)
    {
        if (mappings.CatalogId != catalog.Id || mappings.CatalogRevision != catalog.Revision ||
            mappings.PresetId != preset.Id || mappings.PresetRevision != preset.Revision)
            throw new PlanException("incompatible-mapping", "Mapping requires a different catalog or preset revision.");

        var capabilities = Index(catalog.Capabilities, x => x.Id);
        var contributions = Index(catalog.Contributions, x => x.Id);
        var targets = Index(preset.Targets, x => x.Id);
        var hosts = Index(inventory.Hosts, x => x.Id);
        if (targets.Count == 0)
            throw new PlanException("empty-preset", "The preset must identify at least one target.");
        foreach (var target in intent.Enable.Concat(intent.Remove).Select(x => x.Target).Concat(intent.Settings.Select(x => x.Target)))
            Require(targets, target, "unknown-target");

        var reasons = new HashSet<Reason>();
        var pending = new Queue<string>();
        var selected = new SortedSet<string>(StringComparer.Ordinal);
        void Include(string id, string kind, string source)
        {
            reasons.Add(new("contribution", id, kind, source));
            if (selected.Add(id)) pending.Enqueue(id);
        }

        var requested = Sorted(intent.Capabilities);
        foreach (var id in requested)
        {
            var capability = Require(capabilities, id, "unknown-capability");
            if (capability.Contributions.Length == 0)
                throw new PlanException("empty-capability", $"'{id}' has no contributions.");
            foreach (var member in capability.Contributions)
                Include(member, "capability", id);
        }

        // Visit each node once, retaining incoming edges even for shared and cyclic dependencies.
        while (pending.TryDequeue(out var id))
        {
            var contribution = Require(contributions, id, "unknown-contribution");
            if (string.IsNullOrWhiteSpace(contribution.Revision))
                throw new PlanException("missing-revision", $"Contribution '{id}' has no revision.");
            foreach (var dependency in contribution.Requires)
                Include(dependency, "contribution", id);
        }

        var rules = mappings.Rules.ToLookup(x => x.Contribution, StringComparer.Ordinal);
        var perTarget = new Dictionary<string, List<Rule>>(StringComparer.Ordinal);
        foreach (var id in selected)
        {
            if (!rules.Contains(id))
                throw new PlanException("missing-mapping", $"No mapping for contribution '{id}'.");
            foreach (var rule in rules[id].OrderBy(x => x.Target, StringComparer.Ordinal))
            {
                if (rule.Features.Length + rule.Packages.Length + rule.Settings.Length + rule.Assets.Length == 0)
                    throw new PlanException("empty-mapping", $"No native requests for '{id}'.");
                if (Require(targets, rule.Target, "unknown-target").Host != rule.Host)
                    throw new PlanException("incompatible-host", $"Wrong host for '{id}' on '{rule.Target}'.");
                if (!perTarget.TryGetValue(rule.Target, out var list)) perTarget[rule.Target] = list = [];
                if (list.Any(r => r.Contribution == id))
                    throw new PlanException("ambiguous-mapping", $"Multiple mappings for '{id}' on '{rule.Target}'.");
                list.Add(rule);
            }
        }

        var plans = targets.Values.OrderBy(t => t.Id, StringComparer.Ordinal).Select(t =>
            PlanTarget(t, Require(hosts, t.Host, "unknown-host"), perTarget.GetValueOrDefault(t.Id) ?? [],
                intent, reasons)).ToArray();
        var normalized = intent with
        {
            Capabilities = requested,
            Enable = intent.Enable.Distinct().OrderBy(x => x.Target, StringComparer.Ordinal)
                .ThenBy(x => x.Feature, StringComparer.Ordinal).ToArray(),
            Remove = intent.Remove.Distinct().OrderBy(x => x.Target, StringComparer.Ordinal)
                .ThenBy(x => x.Feature, StringComparer.Ordinal).ToArray(),
            Settings = intent.Settings.Distinct().OrderBy(x => x.Target, StringComparer.Ordinal)
                .ThenBy(x => x.Setting.Feature, StringComparer.Ordinal)
                .ThenBy(x => x.Setting.Name, StringComparer.Ordinal).ToArray()
        };
        return new(normalized, selected.ToArray(), plans, reasons
            .OrderBy(x => x.Target, StringComparer.Ordinal).ThenBy(x => x.Kind, StringComparer.Ordinal)
            .ThenBy(x => x.Id, StringComparer.Ordinal).ThenBy(x => x.SourceKind, StringComparer.Ordinal)
            .ThenBy(x => x.Source, StringComparer.Ordinal).ToArray());
    }

    private static TargetPlan PlanTarget(Target target, Host host, List<Rule> rules, Intent intent, HashSet<Reason> reasons)
    {
        var available = Index(host.Available, p => p.Id, StringComparer.OrdinalIgnoreCase);
        var descriptors = Index(host.Features, d => d.Id);
        var packages = new Dictionary<string, Package>(StringComparer.OrdinalIgnoreCase);
        var enabled = new HashSet<string>(target.Enabled, StringComparer.Ordinal);
        var disabled = new HashSet<string>(target.Disabled, StringComparer.Ordinal);
        var removed = intent.Remove.Where(x => x.Target == target.Id).Select(x => x.Feature).ToHashSet(StringComparer.Ordinal);
        var settings = new Dictionary<(string Feature, string Name), Setting>();
        var assets = new SortedDictionary<string, Asset>(StringComparer.Ordinal);
        if (enabled.Overlaps(disabled))
            throw new PlanException("feature-conflict", $"Contradictory baseline on '{target.Id}'.");
        if (!IsDigest(target.ContextSha256) || string.IsNullOrWhiteSpace(target.BaseImage) ||
            string.IsNullOrWhiteSpace(target.Platform) || string.IsNullOrWhiteSpace(target.PackageSource))
            throw new PlanException("invalid-baseline", $"Incomplete target '{target.Id}'.");

        void AddPackage(Package package, string kind, string source)
        {
            if (packages.TryGetValue(package.Id, out var other) && other != package)
                throw new PlanException("package-conflict", $"Inconsistent package pins for '{package.Id}'.");
            Span<byte> hash = stackalloc byte[64];
            if (string.IsNullOrWhiteSpace(package.Id) || string.IsNullOrWhiteSpace(package.Version) ||
                !Convert.TryFromBase64String(package.Sha512, hash, out var size) || size != 64)
                throw new PlanException("invalid-package", "Package identity, version and SHA-512 are required.");
            packages[package.Id] = package;
            reasons.Add(new("package", package.Id, kind, source, target.Id));
        }

        void Set(Setting value, string kind, string source)
        {
            var key = (value.Feature, value.Name);
            if (settings.TryGetValue(key, out var previous) && previous != value)
                throw new PlanException("setting-conflict", $"Conflicting values for '{key}'.");
            settings[key] = value;
            reasons.Add(new("setting", value.Feature + "/" + value.Name, kind, source, target.Id));
        }

        foreach (var package in target.Packages) AddPackage(package, "preset", intent.Preset.Id);
        foreach (var feature in enabled)
            reasons.Add(new("feature", feature, "preset", intent.Preset.Id, target.Id));
        foreach (var edit in intent.Enable.Where(x => x.Target == target.Id))
        {
            if (removed.Contains(edit.Feature))
                throw new PlanException("feature-conflict", $"Contradictory edits for '{edit.Feature}'.");
            enabled.Add(edit.Feature);
            disabled.Remove(edit.Feature);
            reasons.Add(new("feature", edit.Feature, "intent", target.Id, target.Id));
        }
        foreach (var rule in rules)
        {
            foreach (var package in rule.Packages)
            {
                if (!packages.ContainsKey(package.Id) && Require(available, package.Id, "missing-package") != package)
                    throw new PlanException("package-mismatch", $"Inventory disagrees with '{package.Id}'.");
                AddPackage(package, "contribution", rule.Contribution);
            }
            foreach (var feature in rule.Features)
            {
                if (removed.Contains(feature))
                    throw new PlanException("required-feature-removed", $"'{feature}' is required by '{rule.Contribution}'.");
                enabled.Add(feature);
                disabled.Remove(feature);
                reasons.Add(new("feature", feature, "contribution", rule.Contribution, target.Id));
            }
            foreach (var value in rule.Settings) Set(value, "contribution", rule.Contribution);
            foreach (var asset in rule.Assets)
            {
                if (!IsDigest(asset.Sha256) || !Relative(asset.Entry) || !Relative(asset.Destination))
                    throw new PlanException("invalid-asset", "An asset needs relative paths and a SHA-256 digest.");
                if (assets.TryGetValue(asset.Destination, out var existing) && existing != asset)
                    throw new PlanException("asset-conflict", $"Conflicting asset '{asset.Destination}'.");
                assets[asset.Destination] = asset;
                reasons.Add(new("asset", asset.Destination, "contribution", rule.Contribution, target.Id));
            }
        }
        foreach (var asset in assets.Values) Require(packages, asset.PackageId, "missing-asset-package");
        foreach (var feature in removed)
        {
            Require(descriptors, feature, "unknown-feature");
            enabled.Remove(feature);
            disabled.Add(feature);
            reasons.Add(new("removal", feature, "intent", target.Id, target.Id));
        }
        foreach (var edit in intent.Settings.Where(x => x.Target == target.Id))
            Set(edit.Setting, "intent", target.Id);

        var closure = new SortedDictionary<string, Descriptor>(StringComparer.Ordinal);
        var pending = new Queue<string>(Sorted(enabled));
        while (pending.TryDequeue(out var id))
        {
            if (closure.ContainsKey(id)) continue;
            var descriptor = Require(descriptors, id, "unknown-feature");
            if ((descriptor.ManifestId is null) != (descriptor.PackageId is null))
                throw new PlanException("invalid-descriptor", $"Incomplete feature identity for '{id}'.");
            if (descriptor.PackageId is { } owner) Require(packages, owner, "missing-feature-package");
            closure.Add(id, descriptor with { Requires = Sorted(descriptor.Requires),
                PublicBooleanSettings = Sorted(descriptor.PublicBooleanSettings) });
            foreach (var dependency in Sorted(descriptor.Requires))
            {
                if (disabled.Contains(dependency))
                    throw new PlanException("required-feature-removed", $"'{dependency}' is required by '{id}'.");
                reasons.Add(new("feature", dependency, "feature", id, target.Id));
                pending.Enqueue(dependency);
            }
        }
        foreach (var value in settings.Values)
        {
            var descriptor = Require(closure, value.Feature, "inactive-setting");
            if (!descriptor.PublicBooleanSettings.Contains(value.Name, StringComparer.Ordinal))
                throw new PlanException("unsupported-setting", $"No public Boolean setting '{value.Name}' on '{value.Feature}'.");
        }

        return new(target.Id, target.Host, target.Platform, target.BaseImage, target.ContextSha256, target.PackageSource,
            packages.Values.OrderBy(p => p.Id, StringComparer.Ordinal).ToArray(), Sorted(enabled), Sorted(disabled),
            closure.Values.ToArray(), settings.Values.OrderBy(x => x.Feature, StringComparer.Ordinal)
                .ThenBy(x => x.Name, StringComparer.Ordinal).ToArray(), assets.Values.ToArray());
    }

    private static bool Relative(string path) => !path.Contains('\\') && !path.Contains(':') &&
        path.Split('/').All(p => p is not ("" or "." or ".."));

    private static bool IsDigest(string text) => text.Length == 64 && text.All(char.IsAsciiHexDigitLower);

    private static string[] Sorted(IEnumerable<string> values) =>
        values.Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal).ToArray();

    private static Dictionary<string, T> Index<T>(T[] items, Func<T, string> key, StringComparer? comparer = null)
    {
        var result = new Dictionary<string, T>(comparer ?? StringComparer.Ordinal);
        foreach (var item in items)
            if (string.IsNullOrWhiteSpace(key(item)) || !result.TryAdd(key(item), item))
                throw new PlanException("invalid-identity", $"Missing or duplicate {typeof(T).Name} identity.");
        return result;
    }

    private static T Require<T>(IDictionary<string, T> items, string id, string code) =>
        items.TryGetValue(id, out var value) ? value : throw new PlanException(code, $"Unresolved reference '{id}'.");
}
