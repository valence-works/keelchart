using System.Text.Json;
using ValenceWorks.Keelchart;

if (args is not (["plan" or "requirements", _] or ["manifest", _, _]))
{
    Console.Error.WriteLine("Usage: keelchart plan <intent.json> | requirements <application.json> | manifest <application.json> <evidence.json>");
    return 1;
}

try
{
    var path = args[1];
    var directory = Path.GetDirectoryName(Path.GetFullPath(path))!;
    byte[] Read(string name) => File.ReadAllBytes(Path.Combine(directory, name + ".json"));
    var input = File.ReadAllBytes(path);
    var catalog = Read("catalog");
    var preset = Read("preset");
    var mappings = Read("mappings");
    var inventory = Read("inventory");
    object plan;
    if (args[0] == "plan")
        plan = KeelchartPlanner.Plan(input, catalog, preset, mappings, inventory);
    else
    {
        var review = KeelchartPlanner.Review(input, catalog, preset, mappings, inventory);
        plan = args[0] == "manifest" ? KeelchartPlanner.Manifest(review, File.ReadAllBytes(args[2])) : review;
    }
    Console.WriteLine(JsonSerializer.Serialize(plan, new JsonSerializerOptions(JsonSerializerDefaults.Web)
    {
        WriteIndented = true
    }));
    return 0;
}
catch (PlanException error)
{
    return Fail(error.Code, error.Message);
}
catch (Exception error) when (error is IOException or UnauthorizedAccessException or ArgumentException)
{
    return Fail("input-error", "Cannot read the supplied input, adjacent documents or build evidence.");
}

static int Fail(string code, string message)
{
    Console.Error.WriteLine(JsonSerializer.Serialize(new { code, message }));
    return 2;
}
