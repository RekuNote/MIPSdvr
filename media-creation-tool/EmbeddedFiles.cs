using System.IO;
using System.Reflection;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;
namespace MIPSdvrMedia;

/// <summary>
/// The installer and payload folders are embedded in this executable as
/// resources named "bundle/installer/..." and "bundle/payload/...". They are
/// unpacked once per build, only when an installer USB is created, into
/// %LOCALAPPDATA%\MIPSdvr\MediaCreationTool\&lt;build id&gt;. Create-Usb.ps1 still
/// verifies every payload file against payload\SHA256SUMS before writing.
/// </summary>
static class EmbeddedFiles
{
    const string Prefix = "bundle/";
    static readonly Assembly Self = typeof(EmbeddedFiles).Assembly;

    static string Normal(string name) => name.Replace('\\', '/');

    public static bool Available =>
        Self.GetManifestResourceNames().Any(n => Normal(n) == Prefix + "payload/build.json");

    public static Task<string> EnsureAsync(IProgress<string> progress) => Task.Run(() => Extract(progress));

    public static void ExportUpdate(string destination)
    {
        // Export signed software only, directly from resources. Desktop updates
        // do not need the installer RAM image, Premiere VHD or an unpack cache.
        var resources = Self.GetManifestResourceNames().ToDictionary(Normal, n => n, StringComparer.Ordinal);
        Stream Resource(string relative) => Self.GetManifestResourceStream(resources[Prefix + "payload/" + relative])
            ?? throw new InvalidDataException("Missing update resource.");
        byte[] Small(string relative, int limit)
        {
            using var stream = Resource(relative);
            if (stream.Length > limit) throw new InvalidDataException("Update metadata is too large.");
            using var memory = new MemoryStream(); stream.CopyTo(memory); return memory.ToArray();
        }
        var manifest = Small("update-release.json", 512 * 1024);
        var signature = Small("update-release.sig", 4096);
        using var document = JsonDocument.Parse(manifest);
        var release = document.RootElement;
        if (release.GetProperty("schema").GetInt32() != 1 || release.GetProperty("architecture").GetString() != "x86_64")
            throw new InvalidDataException("Unsupported update format.");
        var rows = release.GetProperty("files").EnumerateArray().ToArray();
        if (rows.Length < 3 || rows.Length > 4096) throw new InvalidDataException("Invalid update file list.");
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase); long total = 0;
        foreach (var row in rows)
        {
            var name = row.GetProperty("path").GetString() ?? "";
            var size = row.GetProperty("size").GetInt64();
            var digest = row.GetProperty("sha256").GetString() ?? "";
            var parts = name.Split('/');
            if (name.Contains('\\') || name.Contains(':') || parts.Any(p => p is "" or "." or "..") || !seen.Add(name) ||
                !(name is "application.tar.gz" or "version.json" or "firmware-manifest.json" ||
                  parts.Length > 1 && parts[0] is "adapters" or "toolchain") ||
                size < 0 || size > int.MaxValue || digest.Length != 64 || digest.Any(c => !char.IsAsciiHexDigit(c)))
                throw new InvalidDataException("Unsafe update file record.");
            total = checked(total + size);
        }
        if (total > 3L * 1024 * 1024 * 1024 || !new[] { "application.tar.gz", "version.json", "firmware-manifest.json" }.All(seen.Contains))
            throw new InvalidDataException("Update is incomplete or too large.");
        var target = Path.GetFullPath(destination);
        Directory.CreateDirectory(Path.GetDirectoryName(target)!);
        if (File.Exists(target)) throw new IOException("The update export already exists.");
        var pending = target + ".partial-" + Guid.NewGuid().ToString("N");
        try
        {
            using (var output = new FileStream(pending, FileMode.CreateNew, FileAccess.Write, FileShare.None, 1 << 20))
            {
                using (var zip = new ZipArchive(output, ZipArchiveMode.Create, leaveOpen: true))
                {
                    foreach (var (name, bytes) in new[] { ("update-release.json", manifest), ("update-release.sig", signature) })
                    { using var entry = zip.CreateEntry(name, CompressionLevel.Fastest).Open(); entry.Write(bytes); }
                    var buffer = new byte[1 << 20];
                    foreach (var row in rows)
                    {
                        var name = row.GetProperty("path").GetString()!;
                        using var input = Resource(name);
                        using var entry = zip.CreateEntry(name, CompressionLevel.Fastest).Open();
                        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
                        long count = 0; int read;
                        while ((read = input.Read(buffer)) > 0)
                        { count += read; hash.AppendData(buffer, 0, read); entry.Write(buffer, 0, read); }
                        if (count != row.GetProperty("size").GetInt64() ||
                            !Convert.ToHexString(hash.GetHashAndReset()).Equals(row.GetProperty("sha256").GetString(), StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException("The embedded update file failed its checksum.");
                    }
                }
                output.Flush(flushToDisk: true);
            }
            File.Move(pending, target, overwrite: false);
        }
        catch { try { File.Delete(pending); } catch { } throw; }
    }

    static string Extract(IProgress<string> progress)
    {
        // MIPSDVR_EXTRACT_DIR (with the legacy alias) selects another drive when the
        // system drive is short of space (about 2 GB is needed).
        var overrideDir = Environment.GetEnvironmentVariable("MIPSDVR_EXTRACT_DIR") ?? Environment.GetEnvironmentVariable("OPENTIVO_EXTRACT_DIR");
        var baseDir = !string.IsNullOrWhiteSpace(overrideDir)
            ? Path.GetFullPath(overrideDir)
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "MIPSdvr", "MediaCreationTool");
        var root = Path.Combine(baseDir, Self.ManifestModule.ModuleVersionId.ToString("N"));
        if (File.Exists(Path.Combine(root, ".complete"))) return root;
        Directory.CreateDirectory(baseDir);
        var partial = root + ".partial-" + Guid.NewGuid().ToString("N");
        var names = Self.GetManifestResourceNames().Where(n => Normal(n).StartsWith(Prefix, StringComparison.Ordinal)).ToArray();
        var fullPartial = Path.GetFullPath(partial) + Path.DirectorySeparatorChar;
        try
        {
            for (var i = 0; i < names.Length; i++)
            {
                var relative = Normal(names[i])[Prefix.Length..];
                var target = Path.GetFullPath(Path.Combine(partial, relative.Replace('/', Path.DirectorySeparatorChar)));
                if (!target.StartsWith(fullPartial, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("Invalid embedded file name: " + relative);
                progress.Report($"Unpacking installer files… {i + 1} of {names.Length}");
                Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                using var source = Self.GetManifestResourceStream(names[i]) ?? throw new InvalidDataException("Missing embedded file: " + relative);
                using var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None, 1 << 20);
                source.CopyTo(output, 1 << 20);
            }
            File.WriteAllText(Path.Combine(partial, ".complete"), names.Length.ToString());
            if (Directory.Exists(root)) Directory.Delete(root, true);
            Directory.Move(partial, root);
        }
        catch
        {
            try { if (Directory.Exists(partial)) Directory.Delete(partial, true); } catch (IOException) { }
            throw;
        }
        // Keep only this build's copy.
        foreach (var old in Directory.GetDirectories(baseDir))
        {
            if (string.Equals(old, root, StringComparison.OrdinalIgnoreCase)) continue;
            try { Directory.Delete(old, true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
        return root;
    }
}
