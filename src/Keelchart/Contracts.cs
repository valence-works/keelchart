namespace ValenceWorks.Keelchart;

// Private pilot contract. All references are local to an exact, pinned document.
public sealed record Pin(string Id, string Revision, string Sha256);
public sealed record Intent(string Schema, Pin Catalog, Pin Preset, Pin Mappings, Pin Inventory,
    string[] Capabilities, FeatureEdit[] Enable, FeatureEdit[] Remove, Override[] Settings);
public sealed record FeatureEdit(string Target, string Feature);
public sealed record Override(string Target, Setting Setting);

public interface IRevision
{
    string Id { get; }
    string Revision { get; }
}

public sealed record Catalog(string Id, string Revision, Capability[] Capabilities,
    Contribution[] Contributions) : IRevision;
public sealed record Capability(string Id, string Title, string[] Contributions);
public sealed record Contribution(string Id, string Revision, string[] Requires, RequirementSlot[]? Slots = null);

public sealed record Preset(string Id, string Revision, Target[] Targets) : IRevision;
public sealed record Target(string Id, string Host, string Platform, string BaseImage,
    string ContextSha256, string PackageSource, Package[] Packages, string[] Enabled, string[] Disabled);
public sealed record Package(string Id, string Version, string Sha512);

// Passive host facts. Null package and manifest IDs together identify host-owned units.
public sealed record Inventory(string Id, string Revision, Host[] Hosts) : IRevision;
public sealed record Host(string Id, Package[] Available, Descriptor[] Features);
public sealed record Descriptor(string Id, string? ManifestId, string? PackageId,
    string[] Requires, string[] PublicBooleanSettings);

public sealed record Mappings(string Id, string Revision, string CatalogId, string CatalogRevision,
    string PresetId, string PresetRevision, Rule[] Rules) : IRevision;
public sealed record Rule(string Contribution, string Target, string Host, Package[] Packages,
    string[] Features, Setting[] Settings, Asset[] Assets, SlotMapping[]? Slots = null);
public sealed record Setting(string Feature, string Name, bool Value);
public sealed record Asset(string PackageId, string Entry, string Destination, string Sha256);

// The host owns projection. No package acquisition, file operations or runtime claims here.
public sealed record CompositionPlan(Intent Intent, string[] Contributions, TargetPlan[] Targets,
    Reason[] Reasons, string ClosureEvidence = "declared");
public sealed record TargetPlan(string Id, string Host, string Platform, string BaseImage,
    string BaselineContextSha256, string PackageSource, Package[] Packages, string[] Enabled, string[] Disabled,
    Descriptor[] Closure, Setting[] Settings, Asset[] Assets);
public sealed record Reason(string Kind, string Id, string SourceKind, string Source, string? Target = null);
public sealed class PlanException(string code, string message) : Exception(message)
{
    public string Code { get; } = code;
}
