using System.Text.Json;
using ACadSharp.IO;

if (args.Length != 3 || args[0] != "convert")
{
    Console.Error.WriteLine("Usage: PaftaDwgReader convert <input.dwg> <output.dxf>");
    return 64;
}

var notices = new List<ReaderNotice>();
void Notify(object? sender, NotificationEventArgs e)
{
    var type = e.NotificationType.ToString();
    var message = e.Message;
    notices.Add(new ReaderNotice(type, message));
}

try
{
    var input = Path.GetFullPath(args[1]);
    var output = Path.GetFullPath(args[2]);
    if (!File.Exists(input))
        throw new FileNotFoundException("DWG input does not exist", input);
    if (StringComparer.Ordinal.Equals(input, output))
        throw new InvalidOperationException("Input and output paths must differ");

    var document = DwgReader.Read(input, Notify);
    if (notices.Any(IsBlockingNotice))
    {
        WriteResult(new("reader_error", document.Header.Version.ToString(),
            Convert.ToInt32(document.Header.InsUnits),
            Convert.ToInt32(document.Header.MeasurementUnits), document.Entities.Count,
            document.Layers.Count, document.BlockRecords.Count, notices));
        return 2;
    }

    Directory.CreateDirectory(Path.GetDirectoryName(output)!);
    DxfWriter.Write(output, document, false, null, Notify);
    if (!File.Exists(output) || new FileInfo(output).Length == 0)
        throw new IOException("ACadSharp produced no DXF output");

    WriteResult(new("converted", document.Header.Version.ToString(),
        Convert.ToInt32(document.Header.InsUnits),
        Convert.ToInt32(document.Header.MeasurementUnits), document.Entities.Count,
        document.Layers.Count, document.BlockRecords.Count, notices));
    return notices.Any(IsBlockingNotice) ? 3 : 0;
}
catch (Exception ex)
{
    WriteResult(new("failed", null, null, null, null, null, null, notices,
        $"{ex.GetType().Name}: {ex.Message}"));
    return 1;
}

static bool IsBlockingNotice(ReaderNotice notice)
{
    if (notice.Type.Equals("Error", StringComparison.OrdinalIgnoreCase))
        return true;
    if (notice.Type.Equals("NotImplemented", StringComparison.OrdinalIgnoreCase))
    {
        // These are non-geometric annotation/style metadata. Other
        // unimplemented records require explicit review.
        return !(notice.Message.Contains("DimensionAssociation", StringComparison.OrdinalIgnoreCase)
            || notice.Message.Contains("VisualStyle", StringComparison.OrdinalIgnoreCase));
    }
    return notice.Message.Contains("UnknownEntity", StringComparison.OrdinalIgnoreCase)
        || notice.Message.Contains("Entity not implemented", StringComparison.OrdinalIgnoreCase)
        || notice.Message.Contains("Could not read", StringComparison.OrdinalIgnoreCase)
        || notice.Message.Contains("Failed to parse", StringComparison.OrdinalIgnoreCase);
}

static void WriteResult(ReaderResult result) =>
    Console.WriteLine(JsonSerializer.Serialize(result, new JsonSerializerOptions(JsonSerializerDefaults.Web)));

sealed record ReaderNotice(string Type, string Message);
sealed record ReaderResult(
    string Status,
    string? DwgVersion,
    int? Insunits,
    int? Measurement,
    int? EntityCount,
    int? LayerCount,
    int? BlockCount,
    IReadOnlyList<ReaderNotice> Notices,
    string? Error = null);
