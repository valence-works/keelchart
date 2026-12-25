using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace ValenceWorks.Keelchart;

/// <summary>Strict, side-effect-free reader for the private pilot format.</summary>
internal static class PlanReader
{
    private static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        AllowDuplicateProperties = false,
        RespectNullableAnnotations = true,
        RespectRequiredConstructorParameters = true,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow
    };

    internal static T Pinned<T>(ReadOnlySpan<byte> bytes, Pin pin) where T : IRevision
    {
        if (Convert.ToHexStringLower(SHA256.HashData(bytes)) != pin.Sha256)
            throw new PlanException("digest-mismatch", $"The {typeof(T).Name} bytes have changed. Review the pin.");
        var value = Read<T>(bytes);
        if (string.IsNullOrWhiteSpace(pin.Id) || string.IsNullOrWhiteSpace(pin.Revision) ||
            pin.Id != value.Id || pin.Revision != value.Revision)
            throw new PlanException("revision-mismatch", $"Unexpected {typeof(T).Name} identity or revision.");
        return value;
    }

    internal static T Read<T>(ReadOnlySpan<byte> bytes)
    {
        try
        {
            // System.Text.Json enforces nullability on properties, but not array elements.
            var reader = new Utf8JsonReader(bytes);
            JsonTokenType previous = JsonTokenType.None;
            while (reader.Read())
            {
                if (reader.TokenType == JsonTokenType.Null && previous != JsonTokenType.PropertyName)
                    throw new JsonException();
                previous = reader.TokenType;
            }
            return JsonSerializer.Deserialize<T>(bytes, Options) ?? throw new JsonException();
        }
        catch (JsonException)
        {
            throw new PlanException("invalid-input", $"Malformed or unsupported {typeof(T).Name} document.");
        }
    }
}
