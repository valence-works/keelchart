using System.Reflection;
using System.Security.Cryptography;
using System.IO.Compression;
using System.Runtime.Loader;
using System.Text.Json;
using CShells;
using CShells.Configuration;
using CShells.Features;
using Elsa.Persistence.EntityFramework.ResourceResolution;
using Microsoft.Extensions.Configuration;

// Inspect the pinned image without starting the web host or connecting to a database.
var assemblies = new List<Assembly>();
var load = AssemblyLoadContext.Default;
var directory = Directory.CreateDirectory("/tmp/enrollment").FullName;
var packages = Directory.GetFiles("/app/profile/packages", "*.nupkg");
foreach (var file in packages)
{
    using var package = ZipFile.OpenRead(file);
    foreach (var tfm in new[] { "net10.0", "net9.0", "net8.0", "netstandard2.1", "netstandard2.0" })
    {
        var entries = package.Entries.Where(e => e.FullName == $"lib/{tfm}/{e.Name}" &&
            e.Name.EndsWith(".dll", StringComparison.Ordinal)).ToArray();
        if (entries.Length == 0) continue;
        foreach (var entry in entries)
            if (!File.Exists("/app/" + entry.Name))
                entry.ExtractToFile(Path.Combine(directory, entry.Name));
        break;
    }
}
load.Resolving += (_, name) => File.Exists($"{directory}/{name.Name}.dll")
    ? load.LoadFromAssemblyPath($"{directory}/{name.Name}.dll") : null;
foreach (var path in new[] { "/app", directory })
    foreach (var file in Directory.EnumerateFiles(path, "Elsa.*.dll"))
        assemblies.Add(load.LoadFromAssemblyPath(file));

var config = new ConfigurationBuilder().AddJsonFile("/app/profile/shells.json")
    .AddEnvironmentVariables().Build();
var features = FeatureDiscovery.DiscoverFeatures(assemblies).ToDictionary(f => f.Id, StringComparer.OrdinalIgnoreCase);
var builder = new ShellBuilder("default");
builder.FromConfiguration(config.GetSection("CShells:Shells:default"));
var settings = builder.Build();
var active = new FeatureDependencyResolver().GetOrderedFeatures(settings.EnabledFeatures, features);
var prepared = EfPersistencePreparation.Prepare(settings, features, config, assemblies);
static string Digest(string file) => Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(file)));
Console.WriteLine(JsonSerializer.Serialize(new {
    hostDigest = Digest("/app/Elsa.Foundation.Host.dll"),
    lockDigest = Digest("/app/profile/nuplane.lock.json"),
    shellDigest = Digest("/app/profile/shells.json"),
    packageCount = packages.Length,
    decisionPackages = packages.Where(file => Path.GetFileName(file).StartsWith("elsa.decisions.", StringComparison.Ordinal))
        .Order(StringComparer.Ordinal).ToDictionary(file => Path.GetFileName(file), Digest),
    enabled = settings.EnabledFeatures.Order(StringComparer.Ordinal),
    closure = active.Order(StringComparer.Ordinal).Select(id => new { id, requires = features[id].Dependencies }),
    prepared.Participants, prepared.RefusalCodes, prepared.UnresolvedCodes,
    patch = prepared.Patch.ConfigurationData.Where(x => x.Key.EndsWith(":ConnectionName") || x.Key.EndsWith(":Provider"))
        .ToDictionary(x => x.Key, x => x.Value)
}, JsonSerializerOptions.Web));
