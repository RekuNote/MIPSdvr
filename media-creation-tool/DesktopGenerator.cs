using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text.Json;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;
using MIPSdvr.Desktop;

namespace MIPSdvrMedia;

public sealed record DesktopGenerationResult(string OutputPath, long Bytes, string Sha256,
    string SourceVhdSha256, string LogoSourcePath, string[] FontSourcePaths);

public static class DesktopGenerator
{
    const string Prefix = "bundle/desktop/";
    static readonly Assembly Self = typeof(DesktopGenerator).Assembly;
    public static bool Available => Self.GetManifestResourceNames().Any(n => n.Replace('\\', '/') == Prefix + "manifest.json");
    sealed record BundleFile(string Path, long Size, string Sha256);
    sealed record Bundle(string Template, BundleFile[] Files);
    [StructLayout(LayoutKind.Sequential)]
    struct HandleInformation
    {
        public uint Attributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME Creation, Access, Write;
        public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }
    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool GetFileInformationByHandle(SafeFileHandle file, out HandleInformation information);
    [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle OpenAttributes(string path, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);
    [DllImport("kernel32.dll", EntryPoint = "GetFinalPathNameByHandleW", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern uint FinalPath(SafeFileHandle file, StringBuilder path, uint length, uint flags);
    internal static string ResolveTargetPath(string path)
    {
        string current = Path.GetFullPath(path); var missing = new Stack<string>();
        while (!File.Exists(current) && !Directory.Exists(current))
        {
            missing.Push(Path.GetFileName(current));
            current = Path.GetDirectoryName(current) ?? throw new IOException("The destination has no accessible parent folder.");
        }
        using var handle = OpenAttributes(current, 0x80, 7, IntPtr.Zero, 3, 0x02000000, IntPtr.Zero);
        if (handle.IsInvalid) throw new IOException("The destination folder identity could not be checked.");
        var buffer = new StringBuilder(32768); uint count = FinalPath(handle, buffer, (uint)buffer.Capacity, 0);
        if (count == 0 || count >= buffer.Capacity) throw new IOException("The destination folder identity could not be resolved.");
        string resolved = buffer.ToString();
        if (resolved.StartsWith(@"\\?\UNC\", StringComparison.OrdinalIgnoreCase)) resolved = @"\\" + resolved[8..];
        else if (resolved.StartsWith(@"\\?\", StringComparison.OrdinalIgnoreCase)) resolved = resolved[4..];
        foreach (string leaf in missing) resolved = Path.Combine(resolved, leaf);
        return Path.GetFullPath(resolved);
    }
    internal static void RequireDifferentFile(FileStream source, string destination)
    {
        if (!File.Exists(destination)) return;
        using var target = new FileStream(destination, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
        if (!GetFileInformationByHandle(source.SafeFileHandle, out var a) || !GetFileInformationByHandle(target.SafeFileHandle, out var b))
            throw new IOException("The Desktop destination identity could not be checked.");
        if (a.Volume == b.Volume && a.IndexHigh == b.IndexHigh && a.IndexLow == b.IndexLow)
            throw new IOException("Save Desktop to a different file from the VHD.");
    }

    internal static void RequireSameFile(FileStream source, string selectedPath)
    {
        using var current = new FileStream(selectedPath, FileMode.Open, FileAccess.Read, FileShare.Read);
        if (!GetFileInformationByHandle(source.SafeFileHandle, out var a) ||
            !GetFileInformationByHandle(current.SafeFileHandle, out var b) ||
            a.Volume != b.Volume || a.IndexHigh != b.IndexHigh || a.IndexLow != b.IndexLow ||
            a.SizeHigh != b.SizeHigh || a.SizeLow != b.SizeLow)
            throw new IOException("The selected Premiere image has changed. Reopen the Media Creation Tool.");
    }

    static Stream Resource(string name)
    {
        string full = name.StartsWith("bundle/", StringComparison.Ordinal) ? name : Prefix + name;
        var key = Self.GetManifestResourceNames().SingleOrDefault(n => n.Replace('\\', '/') == full)
            ?? throw new InvalidDataException("The Desktop generator is missing a bundled component.");
        return Self.GetManifestResourceStream(key) ?? throw new InvalidDataException("The Desktop generator component cannot be read.");
    }
    static bool Safe(string name) => name.Length <= 128 && !name.Contains('\\') && !name.Contains(':') &&
        name.Split('/').All(p => p.Length > 0 && p is not "." and not ".." && p.All(c => char.IsAsciiLetterOrDigit(c) || c is '.' or '-' or '_'));
    static Bundle ReadBundle()
    {
        using var input = Resource("manifest.json");
        if (input.Length > 65536) throw new InvalidDataException("Desktop bundle metadata is too large.");
        using var doc = JsonDocument.Parse(input); var root = doc.RootElement;
        if (root.GetProperty("schema").GetInt32() != 1 || !root.GetProperty("template_logo_free").GetBoolean() ||
            root.GetProperty("template_personalized").GetBoolean() ||
            root.GetProperty("template_font_policy").GetString() != "embedded-prior-helvetica")
            throw new InvalidDataException("Unsupported Desktop generator bundle.");
        var template = root.GetProperty("template").GetString() ?? "";
        var rows = root.GetProperty("files").EnumerateArray().Select(r => new BundleFile(
            r.GetProperty("path").GetString() ?? "", r.GetProperty("size").GetInt64(), r.GetProperty("sha256").GetString() ?? "")).ToArray();
        var expected = new HashSet<string>(["template.exe", "tools/7z.exe", "tools/7z.dll", "tools/License.txt"], StringComparer.Ordinal);
        if (template != "template.exe" || rows.Length != expected.Count || !expected.SetEquals(rows.Select(r => r.Path)) ||
            rows.Select(r => r.Path).Distinct(StringComparer.OrdinalIgnoreCase).Count() != rows.Length ||
            rows.Any(r => !Safe(r.Path) || r.Size is <1 or >134217728 || r.Sha256.Length != 64 || r.Sha256.Any(c => !char.IsAsciiHexDigit(c))) ||
            !rows.Any(r => r.Path == template) || !rows.Any(r => r.Path == "tools/7z.exe") ||
            !rows.Any(r => r.Path == "tools/7z.dll") || !rows.Any(r => r.Path == "tools/License.txt"))
            throw new InvalidDataException("Desktop generator components are incomplete.");
        var embedded = Self.GetManifestResourceNames().Select(n => n.Replace('\\', '/'))
            .Where(n => n.StartsWith(Prefix, StringComparison.Ordinal)).Select(n => n[Prefix.Length..]).ToArray();
        if (!expected.Append("manifest.json").ToHashSet(StringComparer.Ordinal).SetEquals(embedded) || embedded.Length != expected.Count + 1)
            throw new InvalidDataException("Unexpected files are bundled with the Desktop generator.");
        return new(template, rows);
    }
    static void CopyVerified(BundleFile row, string? destination)
    {
        using var input = Resource(row.Path); using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        using var output = destination is null ? Stream.Null : new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        var buffer = new byte[1 << 20]; long size = 0; int count;
        while ((count = input.Read(buffer)) > 0)
        {
            size += count; if (size > row.Size) throw new InvalidDataException("Desktop component length is invalid.");
            hash.AppendData(buffer, 0, count); output.Write(buffer, 0, count);
        }
        if (size != row.Size || !Convert.ToHexString(hash.GetHashAndReset()).Equals(row.Sha256, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("A Desktop generator component failed verification.");
    }
    public static int VerifyBundle(ICollection<string> report)
    {
        var bundle = ReadBundle();
        foreach (var row in bundle.Files) CopyVerified(row, null);
        report.Add($"desktop components ok={bundle.Files.Length} bad=0 template_logo_free=true template_font_policy=embedded-prior-helvetica");
        return bundle.Files.Length;
    }
    static string ExpectedFirmware()
    {
        using var stream = Resource("bundle/payload/build.json"); using var doc = JsonDocument.Parse(stream);
        var hash = doc.RootElement.GetProperty("tivoapp_sha256").GetString() ?? "";
        if (hash.Length != 64 || hash.Any(c => !char.IsAsciiHexDigit(c))) throw new InvalidDataException("The supported Premiere firmware identity is missing.");
        return hash;
    }
    internal static Task<DesktopFirmwareAssets> ReadLogoAsync(string input, IProgress<string>? progress = null,
        CancellationToken cancellation = default) => Task.Run(async () =>
    {
        var bundle = ReadBundle();
        var baseWork = Path.GetFullPath(Path.Combine(Path.GetTempPath(), "MIPSdvr-Startup"));
        var work = Path.Combine(baseWork, Guid.NewGuid().ToString("N")); Directory.CreateDirectory(work);
        try
        {
            foreach (var row in bundle.Files.Where(row => row.Path.StartsWith("tools/", StringComparison.Ordinal)))
            {
                cancellation.ThrowIfCancellationRequested();
                string target = Path.Combine(work, row.Path.Replace('/', Path.DirectorySeparatorChar));
                Directory.CreateDirectory(Path.GetDirectoryName(target)!); CopyVerified(row, target);
            }
            return await VhdAssetExtractor.ExtractLogoAsync(input, ExpectedFirmware(), Path.Combine(work, "tools", "7z.exe"),
                Path.Combine(work, "firmware"), progress, cancellation).ConfigureAwait(false);
        }
        finally
        {
            if (Path.GetDirectoryName(Path.GetFullPath(work)) == baseWork && Guid.TryParseExact(Path.GetFileName(work), "N", out _))
                try { Directory.Delete(work, recursive: true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }, cancellation);

    public static Task<DesktopGenerationResult> GenerateAsync(string vhdPath, string outputPath,
        IProgress<string>? progress = null, CancellationToken cancellation = default, bool replaceExisting = false)
        => GenerateCoreAsync(vhdPath, outputPath, progress, cancellation, replaceExisting, null);

    public static Task<DesktopGenerationResult> GenerateAsync(VhdSelection selected, string outputPath,
        IProgress<string>? progress = null, CancellationToken cancellation = default, bool replaceExisting = false)
        => GenerateCoreAsync(selected.Path, outputPath, progress, cancellation, replaceExisting, selected);

    static Task<DesktopGenerationResult> GenerateCoreAsync(string vhdPath, string outputPath,
        IProgress<string>? progress, CancellationToken cancellation, bool replaceExisting, VhdSelection? selected) => Task.Run(async () =>
    {
        selected?.RequireCurrentSource();
        string input = Path.GetFullPath(vhdPath), output = Path.GetFullPath(outputPath);
        if (!File.Exists(input)) throw new FileNotFoundException("Choose your Premiere VHD first.");
        if (string.Equals(input, output, StringComparison.OrdinalIgnoreCase)) throw new IOException("Save Desktop to a different file from the VHD.");
        // Retain a read-only, non-delete-shared handle until the output commit.
        // This also prevents junction/hard-link aliases from replacing the VHD.
        using var sourceGuard = new FileStream(input, FileMode.Open, FileAccess.Read, FileShare.Read);
        RequireDifferentFile(sourceGuard, output);
        if (File.Exists(output) && !replaceExisting) throw new IOException("The Desktop destination already exists. Choose a new filename.");
        string destination = Path.GetDirectoryName(output) ?? throw new IOException("Choose a Desktop destination folder.");
        Directory.CreateDirectory(destination);
        var bundle = ReadBundle();
        var baseWork = Path.GetFullPath(Path.Combine(Path.GetTempPath(), "MIPSdvr-DesktopGeneration"));
        var work = Path.Combine(baseWork, Guid.NewGuid().ToString("N")); Directory.CreateDirectory(work);
        var pending = Path.Combine(destination, ".desktop-" + Guid.NewGuid().ToString("N") + ".partial");
        try
        {
            progress?.Report("Preparing Desktop generator...");
            foreach (var row in bundle.Files)
            {
                cancellation.ThrowIfCancellationRequested(); var target = Path.Combine(work, row.Path.Replace('/', Path.DirectorySeparatorChar));
                Directory.CreateDirectory(Path.GetDirectoryName(target)!); CopyVerified(row, target);
            }
            var extracted = selected?.Assets ?? await VhdAssetExtractor.ExtractLogoAsync(input, ExpectedFirmware(), Path.Combine(work, "tools", "7z.exe"),
                Path.Combine(work, "firmware"), progress, cancellation).ConfigureAwait(false);
            selected?.RequireCurrentSource();
            cancellation.ThrowIfCancellationRequested(); progress?.Report("Creating OpenTiVo Desktop...");
            var assets = new Dictionary<string, byte[]>(StringComparer.Ordinal) { ["logo.png"] = extracted.Logo };
            var rows = assets.Select(p => new { path = p.Key, size = p.Value.Length, sha256 = Convert.ToHexString(SHA256.HashData(p.Value)).ToLowerInvariant() }).ToArray();
            var manifest = JsonSerializer.SerializeToUtf8Bytes(new { schema = 1, kind = "opentivo-desktop-assets",
                source_vhd_sha256 = extracted.SourceVhdSha256, logo = "logo.png", fonts = Array.Empty<string>(),
                font_family = "Helvetica Neue", font_policy = "embedded-prior-helvetica", files = rows,
                provenance = extracted.Provenance });
            string zipPath = Path.Combine(work, "desktop-assets.zip");
            using (var zip = ZipFile.Open(zipPath, ZipArchiveMode.Create))
            {
                using (var stream = zip.CreateEntry("desktop-assets.json", CompressionLevel.Optimal).Open()) stream.Write(manifest);
                foreach (var (name, bytes) in assets) { using var stream = zip.CreateEntry(name, CompressionLevel.Optimal).Open(); stream.Write(bytes); }
            }
            DesktopAssetPackage.Append(Path.Combine(work, bundle.Template.Replace('/', Path.DirectorySeparatorChar)), zipPath, pending);
            DesktopExecutableIcon.Apply(pending,extracted.Logo);
            _ = DesktopAssetPackage.ReadExecutable(pending) ?? throw new InvalidDataException("The generated Desktop assets could not be verified.");
            cancellation.ThrowIfCancellationRequested();
            using var finished = new FileStream(pending, FileMode.Open, FileAccess.Read, FileShare.Read);
            var digest = Convert.ToHexString(SHA256.HashData(finished)).ToLowerInvariant(); long bytesWritten = finished.Length;
            finished.Dispose(); RequireDifferentFile(sourceGuard, output); File.Move(pending, output, replaceExisting);
            progress?.Report("OpenTiVo Desktop ready.");
            return new DesktopGenerationResult(output, bytesWritten, digest, extracted.SourceVhdSha256,
                extracted.LogoSourcePath, Array.Empty<string>());
        }
        finally
        {
            try { if (File.Exists(pending)) File.Delete(pending); } catch (IOException) { }
            // Only remove this operation's generated GUID directory inside our work root.
            if (Path.GetDirectoryName(Path.GetFullPath(work)) == baseWork && Guid.TryParseExact(Path.GetFileName(work), "N", out _))
                try { Directory.Delete(work, recursive: true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }, cancellation);
}
