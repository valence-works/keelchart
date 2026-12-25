// Optional downstream compatibility check. Uses synthetic assignments and the pinned ACS resolver.
using ApplicationCapabilities.Reference;
using System.Text.Json;
using var doc = JsonDocument.Parse(File.ReadAllBytes(args[0]));
var slots = doc.RootElement.GetProperty("requirements").EnumerateArray().ToArray();
if (slots.Length != 2) throw new Exception("Expected two slots");
foreach (var scope in new[] {"development", "staging"})
{
    var store = new Connection(scope + "-db", scope, "relational", "postgresql",
        ["read-write"], "1", "available", true, true);
    var approved = new Dictionary<string,Connection> { ["primary"] = store };
    foreach (var r in slots)
    {
        string Get(string field) => r.GetProperty(field).GetString()!;
        var slot = new Slot(Get("consumer"), Get("slot"), Get("type"), Get("provider"), Get("role"));
        // The application's default is already resolved. The operator assigns a physical ID here.
        string id = approved[Get("connection")].Id;
        Result Check(Connection c) => BindingResolver.Resolve(scope, slot, id, [], [c]);
        if (Check(store).ConnectionId != store.Id || !Check(store).ReferenceResolved ||
            Check(store with { State = "revoked" }).Status != "revoked" ||
            Check(store with { Roles = ["read"] }).Status != "incompatible" ||
            Check(store with { Scope = "unrelated" }).Status != "refused" ||
            Check(store with { ReferenceAvailable = false }).Status != "missing-reference")
            throw new Exception("Resolver disagreement");
        Console.WriteLine($"{scope} {slot.Consumer}/{slot.Id} -> {id} and four refusal controls passed");
    }
}
