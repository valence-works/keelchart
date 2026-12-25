using System.Security.Cryptography;
using System.Text.Json;

namespace ValenceWorks.Keelchart;

// Pilot. The catalog describes a need, the host mapping fixes its implementation.
public sealed record RequirementSlot(string Id, string Category, string Type, string Role);
public sealed record SlotMapping(string Slot, string Feature, string Provider);
public sealed record LogicalConnection(string Id, string Type, string Provider, string[] Roles);
public sealed record ConnectionDefault(string Category, string Connection);
public sealed record ConnectionOverride(string Target, string Consumer, string Slot, string Connection);
public sealed record ApplicationIntent(string Application, Intent Intent, LogicalConnection[] Connections,
    ConnectionDefault[] Defaults, ConnectionOverride[] Overrides);
public sealed record Requirement(string Target, string Consumer, string Slot, string Category, string Type,
    string Provider, string Role, string Connection, string Source, string Stage = "deployment");
public sealed record ApplicationPlan(string Application, CompositionPlan Composition, LogicalConnection[] Connections,
    ConnectionDefault[] Defaults, ConnectionOverride[] Overrides, Requirement[] Requirements);
public sealed record RequirementsReview(string PlanDigest, ApplicationPlan Plan, string Build,
    string Deployment, string[] PendingBindings);

// Supplied by a producer that has verified its receipt. No registry or Docker access here.
public sealed record ImageTarget(string Id, string Platform, string ImageDigest);
public sealed record BuildEvidence(string PlanDigest, ImageTarget[] Targets);
public sealed record RequirementsManifest(string Schema, string Application, string PlanDigest, Pin Mapping,
    ImageTarget[] Targets, LogicalConnection[] Connections, Requirement[] Requirements);

public static partial class KeelchartPlanner
{
    public static RequirementsReview Review(ReadOnlySpan<byte> application, ReadOnlySpan<byte> catalog,
        ReadOnlySpan<byte> preset, ReadOnlySpan<byte> mappings, ReadOnlySpan<byte> inventory)
    {
        var input = PlanReader.Read<ApplicationIntent>(application);
        var intent = input.Intent;
        if (intent.Schema != "keelchart/connections-1")
            throw new PlanException("unsupported-schema", "Expected keelchart/connections-1.");
        var declarations = PlanReader.Pinned<Catalog>(catalog, intent.Catalog);
        var rules = PlanReader.Pinned<Mappings>(mappings, intent.Mappings);
        var composition = Expand(intent, declarations, PlanReader.Pinned<Preset>(preset, intent.Preset), rules,
            PlanReader.Pinned<Inventory>(inventory, intent.Inventory));

        CheckNames(input.Application);
        var connections = Index(input.Connections, c => c.Id);
        foreach (var connection in input.Connections)
        {
            CheckNames(connection.Id, connection.Type, connection.Provider);
            CheckNames(connection.Roles);
        }
        var defaults = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var designation in input.Defaults)
        {
            CheckNames(designation.Category, designation.Connection);
            if (!defaults.TryAdd(designation.Category, designation.Connection))
                throw new PlanException("ambiguous-default", $"Multiple defaults for '{designation.Category}'.");
            if (!connections.ContainsKey(designation.Connection))
                throw new PlanException("missing-default", $"Unknown default for '{designation.Category}'.");
        }

        var edits = new Dictionary<(string Target, string Consumer, string Slot), string>();
        foreach (var edit in input.Overrides)
        {
            CheckNames(edit.Target, edit.Consumer, edit.Slot, edit.Connection);
            if (!edits.TryAdd((edit.Target, edit.Consumer, edit.Slot), edit.Connection))
                throw new PlanException("duplicate-override", "Only one override per consumer slot is allowed.");
        }

        var requirements = ResolveSlots(composition, declarations, rules, connections, defaults, edits);
        var plan = new ApplicationPlan(input.Application, composition,
            input.Connections.OrderBy(c => c.Id, StringComparer.Ordinal)
                .Select(c => c with { Roles = Sorted(c.Roles) }).ToArray(),
            input.Defaults.OrderBy(d => d.Category, StringComparer.Ordinal).ToArray(),
            input.Overrides.OrderBy(e => e.Target, StringComparer.Ordinal).ThenBy(e => e.Consumer, StringComparer.Ordinal)
                .ThenBy(e => e.Slot, StringComparer.Ordinal).ToArray(), requirements);
        return new(Digest(plan), plan, "ready", "pending", Sorted(requirements.Select(r => r.Connection)));
    }

    private static Requirement[] ResolveSlots(CompositionPlan composition, Catalog declarations, Mappings rules,
        Dictionary<string, LogicalConnection> connections, Dictionary<string, string> defaults,
        Dictionary<(string Target, string Consumer, string Slot), string> edits)
    {
        var requirements = new List<Requirement>();
        var byConsumer = rules.Rules.ToLookup(r => r.Contribution);
        var consumers = Index(declarations.Contributions, c => c.Id);
        foreach (var id in composition.Contributions)
        {
            var slots = Index(consumers[id].Slots ?? [], s => s.Id);
            var enrolled = new HashSet<string>();
            foreach (var rule in byConsumer[id].OrderBy(r => r.Target, StringComparer.Ordinal))
            {
                var target = composition.Targets.Single(t => t.Id == rule.Target);
                var mapped = Index(rule.Slots ?? [], m => m.Slot);
                foreach (var mapping in mapped.Values.OrderBy(m => m.Slot, StringComparer.Ordinal))
                {
                    var slot = Require(slots, mapping.Slot, "unknown-slot");
                    CheckNames(rule.Target, id, slot.Id, slot.Type, slot.Role, slot.Category, mapping.Provider);
                    if (!target.Closure.Any(f => f.Id == mapping.Feature))
                        throw new PlanException("inactive-participant", $"Inactive participant for '{id}/{slot.Id}'.");
                    enrolled.Add(slot.Id);

                    // Resolve logical intent only. Authorization and secret availability are deployment facts.
                    var assigned = edits.Remove((target.Id, id, slot.Id), out var choice);
                    var name = assigned ? choice : defaults.GetValueOrDefault(slot.Category);
                    if (name == null)
                        throw new PlanException("unresolved-slot", $"Designate a default or assign '{id}/{slot.Id}'.");
                    if (!connections.TryGetValue(name, out var connection))
                        throw new PlanException("missing-connection", $"Unknown assignment for '{id}/{slot.Id}'.");
                    if (connection.Type != slot.Type || connection.Provider != mapping.Provider ||
                        !connection.Roles.Contains(slot.Role))
                        throw new PlanException("incompatible-connection",
                            $"'{id}/{slot.Id}' requires {slot.Type}, {mapping.Provider}, {slot.Role}.");
                    requirements.Add(new(target.Id, id, slot.Id, slot.Category, slot.Type, mapping.Provider,
                        slot.Role, name, assigned ? "explicit" : "default"));
                }
            }
            if (enrolled.Count != slots.Count)
                throw new PlanException("missing-slot-mapping", $"Missing host mapping for a slot on '{id}'.");
        }
        if (edits.Count != 0)
            throw new PlanException("unknown-override", "An override targets an inactive or unknown slot.");

        // A direct feature choice or a native dependency can activate a store without selecting its contribution.
        var selected = composition.Contributions.ToHashSet(StringComparer.Ordinal);
        foreach (var rule in rules.Rules.Where(r => !selected.Contains(r.Contribution)))
        {
            var target = composition.Targets.FirstOrDefault(t => t.Id == rule.Target);
            var active = rule.Slots?.FirstOrDefault(m => target?.Closure.Any(f => f.Id == m.Feature) == true);
            if (active != null)
                throw new PlanException("unbound-participant",
                    $"'{active.Feature}' on '{rule.Target}' needs a connection for '{rule.Contribution}/{active.Slot}'. " +
                    $"Select a capability that includes {rule.Contribution}, or remove the feature that requires it.");
        }
        if (requirements.Count == 0)
            throw new PlanException("empty-requirements", "Select at least one mapped connection requirement.");

        return requirements.ToArray();
    }

    public static RequirementsManifest Manifest(RequirementsReview review, ReadOnlySpan<byte> evidence)
    {
        var receipt = PlanReader.Read<BuildEvidence>(evidence);
        var plan = review.Plan;
        if (review.PlanDigest != receipt.PlanDigest || review.PlanDigest != Digest(plan))
            throw new PlanException("stale-plan", "Build evidence does not match the reviewed application plan.");
        var images = Index(receipt.Targets, i => i.Id);
        if (images.Count != plan.Composition.Targets.Length)
            throw new PlanException("target-mismatch", "Supply exactly the reviewed image targets.");
        foreach (var target in plan.Composition.Targets)
        {
            var image = Require(images, target.Id, "target-mismatch");
            if (target.Platform != image.Platform || !image.ImageDigest.StartsWith("sha256:", StringComparison.Ordinal)
                || !IsDigest(image.ImageDigest[7..]))
                throw new PlanException("invalid-image", $"Check the platform and manifest digest for '{target.Id}'.");
        }
        return new("acs/application-requirements/pilot-1", plan.Application, review.PlanDigest,
            plan.Composition.Intent.Mappings, receipt.Targets.OrderBy(i => i.Id, StringComparer.Ordinal).ToArray(),
            plan.Connections, plan.Requirements);
    }

    private static string Digest(ApplicationPlan plan) => "sha256:" + Convert.ToHexStringLower(
        SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(plan, JsonSerializerOptions.Web)));

    private static void CheckNames(params string[] names)
    {
        if (names.Length == 0 || names.Any(n => n.Length == 0 ||
            n.Any(c => !char.IsAsciiLetterOrDigit(c) && c is not ('-' or '_' or '.' or '/'))))
            throw new PlanException("invalid-name", "Expected nonempty identifiers without connection values.");
    }
}
