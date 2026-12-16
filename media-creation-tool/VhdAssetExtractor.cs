using System.Buffers.Binary;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Windows.Media.Imaging;

namespace MIPSdvrMedia;

public sealed record DesktopFirmwareFont(string FileName, byte[] Bytes, string Family, string Style, int Weight, string SourcePath);
public sealed record DesktopFirmwareAssets(byte[] Logo, string LogoSourcePath, IReadOnlyList<DesktopFirmwareFont> Fonts,
    string SourceVhdSha256, IReadOnlyDictionary<string, string> Provenance);

/// <summary>Read the validated VHD logo, with an optional legacy VHD font selection.</summary>
public static class VhdAssetExtractor
{
    public const string LogoPath = "tvlib/assets/com/tivo/applib/ResAppLibImages/applib/images/hydra/hydra_image_tivo_logo_menu_atmospheric.png";
    public const string LightFontPath = "tvlib/font/haxe/HelveticaNeueLTPro-Lt-45-1.11.ttf";
    public const string FirmwarePath = "tvbin/tivoapp";
    public const string SupportedFirmwareSha256 = "4a75a9460de6d37cb0d41a0d30fc16c84250662b24b92f1844418a03c1764482";
    static readonly IReadOnlyDictionary<string, string> ResourceHashes = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        [LogoPath] = "9fd89290b4c703463eb0a06ce88e48d0875e26426aa71b78c5301c8e2947596f",
        [LightFontPath] = "ca4e493513f369e0e96318ab6796df96970425bbb8b6af339699ea7d24eefb85"
    };
    internal static readonly string[] AssetPaths = [LogoPath, LightFontPath];
    const int MaxAssetBytes = 4 * 1024 * 1024;
    const long MaxRootBytes = 512L * 1024 * 1024;

    public static Task<DesktopFirmwareAssets> ExtractAsync(string vhdPath, string expectedFirmwareSha,
        string sevenZipPath, string workDir, IProgress<string>? progress = null, CancellationToken cancellation = default) =>
        ExtractCoreAsync(vhdPath, expectedFirmwareSha, sevenZipPath, workDir, true, progress, cancellation);

    public static Task<DesktopFirmwareAssets> ExtractLogoAsync(string vhdPath, string expectedFirmwareSha,
        string sevenZipPath, string workDir, IProgress<string>? progress = null, CancellationToken cancellation = default) =>
        ExtractCoreAsync(vhdPath, expectedFirmwareSha, sevenZipPath, workDir, false, progress, cancellation);

    static async Task<DesktopFirmwareAssets> ExtractCoreAsync(string vhdPath, string expectedFirmwareSha,
        string sevenZipPath, string workDir, bool includeFonts, IProgress<string>? progress, CancellationToken cancellation)
    {
        if (!SupportedFirmwareSha256.Equals(expectedFirmwareSha, StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("The supported Premiere firmware identity is invalid.", nameof(expectedFirmwareSha));
        if (!File.Exists(sevenZipPath)) throw new FileNotFoundException("The bundled archive reader is unavailable.", sevenZipPath);
        // FileShare.Read also prevents a new Windows writer/deleter from opening
        // this file while its checksum and all subsequent reads use this handle.
        await using var input = new FileStream(vhdPath, FileMode.Open, FileAccess.Read, FileShare.Read,
            1024 * 1024, FileOptions.Asynchronous | FileOptions.RandomAccess);
        if (input.Length < 2048 || input.Length > 4L * 1024 * 1024 * 1024 * 1024 + 512)
            throw new InvalidDataException("The selected VHD has an unsupported physical size.");
        progress?.Report("Checking the supplied Premiere image…");
        // This digest identifies this owner's disk for subsequent copy checks.
        // Firmware compatibility is established inside its root filesystem.
        var actualHash = await SHA256.HashDataAsync(input, cancellation);
        var sourceHash = Convert.ToHexString(actualHash).ToLowerInvariant();
        var reader = new VhdReader(input);
        var errors = new List<string>();
        foreach (var root in reader.FindRoots())
        {
            try
            {
                return await ExtractRootAsync(reader, root, sourceHash, sevenZipPath, workDir, includeFonts, progress, cancellation);
            }
            catch (InvalidDataException error) { errors.Add($"Root partition {root.Index}: {error.Message}"); }
        }
        throw new InvalidDataException("No supported Premiere 20.7.4d.RC15 firmware was found. " + string.Join(" ", errors));
    }

    static async Task<DesktopFirmwareAssets> ExtractRootAsync(VhdReader reader, RootPartition root, string sourceHash,
        string sevenZipPath, string workDir, bool includeFonts, IProgress<string>? progress, CancellationToken cancellation)
    {
        var superblock = new byte[(int)Math.Min(119, root.Length)]; reader.Read(root.Offset, superblock);
        long copyLength = SquashFsCopyLength(superblock, root.Length);
        string[] requestedPaths = includeFonts ? [FirmwarePath, .. AssetPaths] : [FirmwarePath, LogoPath];
        var scratchParent = Path.GetFullPath(workDir);
        Directory.CreateDirectory(scratchParent);
        if ((File.GetAttributes(scratchParent) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("The image working folder cannot be a link.");
        var scratch = Path.Combine(scratchParent, "vhd-assets-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(scratch);
        var image = Path.Combine(scratch, "root.squashfs");
        try
        {
            progress?.Report("Reading the image’s resources…");
            await using (var output = new FileStream(image, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                1024 * 1024, FileOptions.Asynchronous))
            {
                var chunk = new byte[1024 * 1024];
                for (long position = 0; position < copyLength; position += chunk.Length)
                {
                    cancellation.ThrowIfCancellationRequested();
                    int count = (int)Math.Min(chunk.Length, copyLength - position);
                    reader.Read(root.Offset + position, chunk.AsSpan(0, count));
                    await output.WriteAsync(chunk.AsMemory(0, count), cancellation);
                }
                await output.FlushAsync(cancellation);
            }
            // The application verifies its bundled 7-Zip helpers through the
            // embedded-resource manifest before supplying this executable path.
            var listing = await Run7ZipAsync(sevenZipPath,
                ["l", "-slt", "-ba", "-spd", "-bd", "--", image, .. requestedPaths], 1024 * 1024, cancellation);
            var sizes = ParseListing(Encoding.UTF8.GetString(listing), requestedPaths);
            var assets = new Dictionary<string, byte[]>(StringComparer.Ordinal);
            foreach (var path in requestedPaths)
            {
                var bytes = await Run7ZipAsync(sevenZipPath,
                    ["x", "-so", "-y", "-spd", "-bd", "-bsp0", "--", image, path], AssetLimit(path), cancellation);
                if (bytes.LongLength != sizes[path]) throw new InvalidDataException("An extracted Desktop resource has an unexpected length.");
                assets.Add(path, bytes);
            }
            ValidateFirmware(assets[FirmwarePath]);
            foreach (var path in requestedPaths.Where(path => path != FirmwarePath))
                if (!Hash(assets[path]).Equals(ResourceHashes[path], StringComparison.Ordinal))
                    throw new InvalidDataException($"The supported firmware resource differs: {path}.");
            ValidateLogo(assets[LogoPath]);
            var fonts = new List<DesktopFirmwareFont>();
            if (includeFonts)
            {
                var light = ReadFont(LightFontPath, assets[LightFontPath]);
                ValidateDesktopLight(light); fonts.Add(light);
            }
            var provenance = new Dictionary<string, string>(StringComparer.Ordinal)
            {
                ["source_vhd_sha256"] = sourceHash,
                ["source_vhd_bytes"] = reader.PhysicalLength.ToString(CultureInfo.InvariantCulture),
                ["tivoapp_sha256"] = Hash(assets[FirmwarePath]),
                ["root_partition"] = root.Index.ToString(CultureInfo.InvariantCulture),
                ["root_offset_bytes"] = root.Offset.ToString(CultureInfo.InvariantCulture),
                ["root_size_bytes"] = root.Length.ToString(CultureInfo.InvariantCulture),
                ["root_copy_bytes"] = copyLength.ToString(CultureInfo.InvariantCulture),
                ["logo_source_path"] = LogoPath,
                ["logo_sha256"] = Convert.ToHexString(SHA256.HashData(assets[LogoPath])).ToLowerInvariant(),
                ["font_policy"] = includeFonts ? "One genuine VHD Helvetica Neue Light face; no condensed or external bold font is supplied."
                                               : "Logo-only extraction; no VHD font is requested or supplied."
            };
            if (includeFonts)
            {
                var light = fonts[0];
                provenance["primary_font_source_path"] = LightFontPath;
                provenance["primary_font_sha256"] = Convert.ToHexString(SHA256.HashData(light.Bytes)).ToLowerInvariant();
                provenance["primary_font_family"] = light.Family;
                provenance["primary_font_style"] = light.Style;
                provenance["primary_font_weight"] = light.Weight.ToString(CultureInfo.InvariantCulture);
                provenance["primary_font_width"] = "non-condensed";
            }
            return new DesktopFirmwareAssets(assets[LogoPath], LogoPath, fonts.AsReadOnly(), sourceHash, provenance);
        }
        finally
        {
            // Delete only this newly created file and then the empty owned
            // directory. No recursive deletion or operation on the input VHD.
            try { File.Delete(image); } catch (IOException) { }
            try { Directory.Delete(scratch, recursive: false); } catch (IOException) { }
        }
    }

    static string Hash(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();
    static int AssetLimit(string path) => path == FirmwarePath ? 64 * 1024 * 1024 : MaxAssetBytes;
    internal static void ValidateFirmware(byte[] bytes)
    {
        if (!Hash(bytes).Equals(SupportedFirmwareSha256, StringComparison.Ordinal))
            throw new InvalidDataException("The image must contain the supported Premiere 20.7.4d.RC15 tvbin/tivoapp; its firmware checksum differs.");
    }

    internal static void ValidateDesktopLight(DesktopFirmwareFont font)
    {
        // The image also contains Helvetica Neue Condensed faces whose OS/2
        // width class misleadingly says "normal". Check the actual face names,
        // not width class alone, and never substitute an unrelated font.
        if (font.SourcePath != LightFontPath || font.Weight != 300 ||
            font.Family != "Helvetica Neue LT Pro" || font.Style != "45 Light")
            throw new InvalidDataException("The VHD does not contain the expected non-condensed Helvetica Neue Light face.");
    }

    internal static Dictionary<string, long> ParseListing(string listing, IReadOnlyList<string>? expectedPaths = null)
    {
        expectedPaths ??= AssetPaths;
        if (expectedPaths.Count < 1 || expectedPaths.Distinct(StringComparer.Ordinal).Count() != expectedPaths.Count ||
            expectedPaths.Any(path => path != FirmwarePath && !AssetPaths.Contains(path, StringComparer.Ordinal)))
            throw new InvalidDataException("The requested VHD resources are unsupported.");
        var result = new Dictionary<string, long>(StringComparer.Ordinal);
        foreach (var block in listing.Replace("\r\n", "\n").Split("\n\n", StringSplitOptions.RemoveEmptyEntries))
        {
            var fields = new Dictionary<string, string>(StringComparer.Ordinal);
            foreach (var line in block.Split('\n', StringSplitOptions.RemoveEmptyEntries))
            {
                int separator = line.IndexOf(" = ", StringComparison.Ordinal);
                if (separator < 1) continue;
                if (!fields.TryAdd(line[..separator], line[(separator + 3)..]))
                    throw new InvalidDataException("The archive reader returned duplicate resource metadata.");
            }
            if (!fields.TryGetValue("Path", out var path)) continue;
            path = path.Replace('\\', '/');
            if (!expectedPaths.Contains(path, StringComparer.Ordinal) || fields.GetValueOrDefault("Folder") == "+" ||
                fields.GetValueOrDefault("Attributes", "").StartsWith('D') ||
                !long.TryParse(fields.GetValueOrDefault("Size"), NumberStyles.None, CultureInfo.InvariantCulture, out long size) ||
                size <= 0 || size > AssetLimit(path) || !result.TryAdd(path, size))
                throw new InvalidDataException("The VHD resource listing is incomplete or unsafe.");
        }
        if (result.Count != expectedPaths.Count) throw new InvalidDataException("The requested logo or font resources were not found in the VHD.");
        return result;
    }

    internal static long SquashFsCopyLength(byte[] header, long partitionLength)
    {
        // Packed v3 layout: upstream squashfs-tools/squashfs_compat.h (the
        // 64-bit bytes_used starts at byte63). v4 uses the standard96-byte
        // superblock. Unknown revisions retain the bounded full partition;
        // never interpret their bytes_used field using a guessed layout.
        if (header.Length < 96 || partitionLength < header.Length || partitionLength > MaxRootBytes)
            throw new InvalidDataException("The SquashFS superblock is truncated.");
        bool big = header.AsSpan(0, 4).SequenceEqual("sqsh"u8);
        if (!big && !header.AsSpan(0, 4).SequenceEqual("hsqs"u8))
            throw new InvalidDataException("The firmware partition has an invalid SquashFS signature.");
        ushort U16(int offset) => big ? BinaryPrimitives.ReadUInt16BigEndian(header.AsSpan(offset))
                                     : BinaryPrimitives.ReadUInt16LittleEndian(header.AsSpan(offset));
        uint U32(int offset) => big ? BinaryPrimitives.ReadUInt32BigEndian(header.AsSpan(offset))
                                   : BinaryPrimitives.ReadUInt32LittleEndian(header.AsSpan(offset));
        ulong U64(int offset) => big ? BinaryPrimitives.ReadUInt64BigEndian(header.AsSpan(offset))
                                    : BinaryPrimitives.ReadUInt64LittleEndian(header.AsSpan(offset));
        int major = U16(28), minor = U16(30);
        if (!(major == 3 && minor is 0 or 1 || major == 4 && minor == 0)) return partitionLength;
        if (major == 3 && header.Length < 119)
            throw new InvalidDataException("The SquashFS v3 superblock is truncated.");
        int minimum = major == 3 ? 119 : 96;
        ulong used = U64(major == 3 ? 63 : 40);
        if (used < (ulong)minimum || used > (ulong)partitionLength)
            throw new InvalidDataException("The SquashFS filesystem length exceeds its partition.");
        uint blockSize = U32(major == 3 ? 51 : 12);
        int blockLog = U16(major == 3 ? 34 : 22);
        if (blockLog is < 12 or > 20 || blockSize != 1u << blockLog || U32(4) == 0)
            throw new InvalidDataException("The SquashFS block geometry is invalid.");
        void Table(int offset, bool required)
        {
            ulong start = U64(offset);
            if (!required && (start == 0 || start == ulong.MaxValue)) return;
            if (start < (ulong)minimum || start >= used)
                throw new InvalidDataException("A SquashFS table points outside its filesystem.");
        }
        Table(major == 3 ? 87 : 64, true); Table(major == 3 ? 95 : 72, true);
        Table(major == 3 ? 103 : 80, U32(major == 3 ? 55 : 16) != 0);
        Table(major == 3 ? 111 : 88, false);
        if (major == 3)
        {
            Table(71, header[37] != 0); Table(79, header[38] != 0);
            if (header[37] != 0 && (ulong)header[37] * 4 > used - U64(71) ||
                header[38] != 0 && (ulong)header[38] * 4 > used - U64(79))
                throw new InvalidDataException("The SquashFS identity table exceeds its filesystem.");
        }
        else { Table(48, true); Table(56, false); }
        return (long)used;
    }

    static async Task<byte[]> Run7ZipAsync(string executable, IReadOnlyList<string> arguments, int limit, CancellationToken cancellation)
    {
        var info = new ProcessStartInfo(executable)
        {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
            RedirectStandardError = true, WorkingDirectory = Path.GetDirectoryName(Path.GetFullPath(executable))!
        };
        foreach (var argument in arguments) info.ArgumentList.Add(argument);
        using var process = new Process { StartInfo = info };
        if (!process.Start()) throw new IOException("The bundled archive reader could not start.");
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        timeout.CancelAfter(TimeSpan.FromSeconds(90));
        async Task<byte[]> ReadBounded(Stream stream, int maximum)
        {
            try
            {
                using var buffer = new MemoryStream();
                var bytes = new byte[64 * 1024];
                while (true)
                {
                    int count = await stream.ReadAsync(bytes, timeout.Token);
                    if (count == 0) return buffer.ToArray();
                    if (buffer.Length + count > maximum) throw new InvalidDataException("The archive reader exceeded its output limit.");
                    buffer.Write(bytes, 0, count);
                }
            }
            catch
            {
                try { process.Kill(entireProcessTree: true); } catch (InvalidOperationException) { }
                throw;
            }
        }
        var stdout = ReadBounded(process.StandardOutput.BaseStream, limit);
        var stderr = ReadBounded(process.StandardError.BaseStream, 128 * 1024);
        try
        {
            await Task.WhenAll(stdout, stderr, process.WaitForExitAsync(timeout.Token));
            if (process.ExitCode != 0) throw new InvalidDataException("The supplied VHD’s resource filesystem could not be read.");
            return await stdout;
        }
        catch (OperationCanceledException) when (!cancellation.IsCancellationRequested)
        {
            throw new TimeoutException("Reading the VHD’s Desktop resources timed out.");
        }
        finally
        {
            if (!process.HasExited)
            {
                try { process.Kill(entireProcessTree: true); } catch (InvalidOperationException) { }
            }
        }
    }

    static void ValidateLogo(byte[] bytes)
    {
        if (bytes.Length < 24 || !bytes.AsSpan(0, 8).SequenceEqual(new byte[] { 137, 80, 78, 71, 13, 10, 26, 10 }))
            throw new InvalidDataException("The VHD logo is not a PNG image.");
        uint width = BinaryPrimitives.ReadUInt32BigEndian(bytes.AsSpan(16));
        uint height = BinaryPrimitives.ReadUInt32BigEndian(bytes.AsSpan(20));
        if (width == 0 || height == 0 || width > 2048 || height > 2048)
            throw new InvalidDataException("The VHD logo has unsupported dimensions.");
        using var stream = new MemoryStream(bytes, writable: false);
        var decoder = new PngBitmapDecoder(stream, BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
        if (decoder.Frames.Count != 1 || decoder.Frames[0].PixelWidth != width || decoder.Frames[0].PixelHeight != height)
            throw new InvalidDataException("The VHD logo could not be decoded safely.");
    }

    internal static DesktopFirmwareFont ReadFont(string path, byte[] bytes)
    {
        if (bytes.Length < 12 || bytes.Length > MaxAssetBytes) throw new InvalidDataException("Invalid VHD font size.");
        uint magic = BinaryPrimitives.ReadUInt32BigEndian(bytes);
        if (magic != 0x00010000 && magic != 0x4f54544f) throw new InvalidDataException("The VHD font is not an SFNT font.");
        int count = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(4));
        if (count < 1 || count > 256 || 12L + 16L * count > bytes.Length) throw new InvalidDataException("Invalid VHD font directory.");
        var tables = new Dictionary<string, (int Offset, int Length)>(StringComparer.Ordinal);
        for (int i = 0; i < count; i++)
        {
            int at = 12 + i * 16;
            var tag = Encoding.ASCII.GetString(bytes, at, 4);
            uint offset = BinaryPrimitives.ReadUInt32BigEndian(bytes.AsSpan(at + 8));
            uint length = BinaryPrimitives.ReadUInt32BigEndian(bytes.AsSpan(at + 12));
            if (offset > bytes.Length || length > bytes.Length - offset || !tables.TryAdd(tag, ((int)offset, (int)length)))
                throw new InvalidDataException("Invalid VHD font table bounds.");
        }
        if (!tables.TryGetValue("name", out var names) || names.Length < 6) throw new InvalidDataException("The VHD font has no family metadata.");
        int entries = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(names.Offset + 2));
        int strings = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(names.Offset + 4));
        if (6L + entries * 12L > names.Length || strings > names.Length) throw new InvalidDataException("Invalid VHD font names.");
        var values = new Dictionary<int, string>();
        for (int i = 0; i < entries; i++)
        {
            int at = names.Offset + 6 + i * 12;
            int platform = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(at));
            int language = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(at + 4));
            int key = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(at + 6));
            int length = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(at + 8));
            int offset = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(at + 10));
            if (strings + (long)offset + length > names.Length) throw new InvalidDataException("Invalid VHD font string bounds.");
            if (platform is not (0 or 3) || language is not (0 or 1033) || key is not (1 or 2 or 16 or 17)) continue;
            if (length % 2 != 0) throw new InvalidDataException("Invalid VHD font Unicode string.");
            var value = Encoding.BigEndianUnicode.GetString(bytes, names.Offset + strings + offset, length);
            if (value.Length is < 1 or > 256 || value.Any(char.IsControl)) throw new InvalidDataException("Invalid VHD font family name.");
            values.TryAdd(key, value);
        }
        // Actual WPF private-family enumeration exposes the typographic family
        // (name ID 16) for this face; the legacy ID 1 names its Light subfamily.
        string family = values.GetValueOrDefault(16) ?? values.GetValueOrDefault(1) ?? throw new InvalidDataException("The VHD font has no readable family name.");
        string style = values.GetValueOrDefault(17) ?? values.GetValueOrDefault(2) ?? "Regular";
        int weight = tables.TryGetValue("OS/2", out var os2) && os2.Length >= 6 ? BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(os2.Offset + 4)) : 400;
        if (weight is < 1 or > 1000) throw new InvalidDataException("Invalid VHD font weight.");
        return new DesktopFirmwareFont(Path.GetFileName(path), bytes, family, style, weight, path);
    }

    internal sealed record RootPartition(int Index, long Offset, long Length);

    internal sealed class VhdReader
    {
        readonly FileStream file;
        readonly uint[]? allocation;
        readonly int blockSize, bitmapSize;
        readonly Dictionary<int, byte[]> bitmaps = new();
        internal long VirtualLength { get; }
        internal long PhysicalLength => file.Length;
        internal uint Kind { get; }
        long PhysicalLimit => file.Length - 512;

        internal VhdReader(FileStream input)
        {
            file = input;
            var footer = ReadPhysical(file.Length - 512, 512);
            if (!footer.AsSpan(0, 8).SequenceEqual("conectix"u8) || !Checksum(footer, 64) || Be32(footer, 12) != 0x00010000)
                throw new InvalidDataException("Invalid VHD footer.");
            ulong length = Be64(footer, 48);
            if (length == 0 || length > 4UL * 1024 * 1024 * 1024 * 1024 || length % 512 != 0)
                throw new InvalidDataException("Unsupported VHD virtual size.");
            VirtualLength = (long)length;
            Kind = Be32(footer, 60);
            if (Kind == 2)
            {
                if (VirtualLength != PhysicalLimit) throw new InvalidDataException("The fixed VHD size is inconsistent.");
                return;
            }
            if (Kind != 3) throw new InvalidDataException("Only fixed and dynamic VHD images are supported; differencing images are not accepted.");
            ulong headerOffset = Be64(footer, 16);
            if (headerOffset > (ulong)PhysicalLimit || headerOffset % 512 != 0) throw new InvalidDataException("Invalid VHD header location.");
            var header = ReadPhysical((long)headerOffset, 1024);
            if (!header.AsSpan(0, 8).SequenceEqual("cxsparse"u8) || !Checksum(header, 36) || Be32(header, 24) != 0x00010000)
                throw new InvalidDataException("Invalid dynamic VHD header.");
            ulong tableOffset = Be64(header, 16);
            uint entries = Be32(header, 28), size = Be32(header, 32);
            if (size < 512 || size > 64 * 1024 * 1024 || (size & (size - 1)) != 0 ||
                entries == 0 || entries > 1024 * 1024 || (length + size - 1) / size > entries ||
                tableOffset % 512 != 0 || tableOffset > (ulong)PhysicalLimit || entries * 4UL > (ulong)PhysicalLimit - tableOffset)
                throw new InvalidDataException("Invalid dynamic VHD block table.");
            blockSize = (int)size;
            bitmapSize = (int)(((size / 512UL + 7) / 8 + 511) / 512 * 512);
            var table = ReadPhysical((long)tableOffset, checked((int)entries * 4));
            allocation = new uint[entries];
            for (int i = 0; i < allocation.Length; i++)
            {
                uint sector = Be32(table, i * 4);
                allocation[i] = sector;
                if (sector != uint.MaxValue && ((ulong)sector * 512 > (ulong)PhysicalLimit ||
                    (ulong)bitmapSize + size > (ulong)PhysicalLimit - (ulong)sector * 512))
                    throw new InvalidDataException("A dynamic VHD block points outside the image.");
            }
        }

        internal RootPartition FindRoot() => FindRoots()[0];

        internal IReadOnlyList<RootPartition> FindRoots()
        {
            var first = new byte[512]; Read(512, first);
            if (first[0] != 'P' || first[1] != 'M') throw new InvalidDataException("The VHD has no supported Apple partition map.");
            uint count = Be32(first, 4);
            if (count < 1 || count > 128) throw new InvalidDataException("Invalid VHD partition count.");
            var roots = new List<RootPartition>();
            var names = new HashSet<string>(StringComparer.Ordinal);
            for (int i = 1; i <= count; i++)
            {
                var entry = new byte[512]; Read(i * 512L, entry);
                if (entry[0] != 'P' || entry[1] != 'M' || Be32(entry, 4) != count) throw new InvalidDataException("Invalid VHD partition entry.");
                long offset = Be32(entry, 8) * 512L, length = Be32(entry, 12) * 512L;
                if (offset > VirtualLength || length > VirtualLength - offset) throw new InvalidDataException("A VHD partition points outside the virtual disk.");
                string name = Encoding.ASCII.GetString(entry, 16, 32).Split('\0')[0];
                string type = Encoding.ASCII.GetString(entry, 48, 32).Split('\0')[0];
                if (name is not ("Root 1" or "Root 2") || type != "Ext2") continue;
                if (!names.Add(name) || length < 96 || length > MaxRootBytes) throw new InvalidDataException("Unsupported VHD firmware partition size.");
                var magic = new byte[4]; Read(offset, magic);
                if (!magic.AsSpan().SequenceEqual("sqsh"u8) && !magic.AsSpan().SequenceEqual("hsqs"u8))
                    continue; // The alternate software bank may be empty or use another filesystem.
                var candidate = new RootPartition(i, offset, length);
                if (name == "Root 1") roots.Insert(0, candidate); else roots.Add(candidate);
            }
            if (roots.Count == 0) throw new InvalidDataException("The VHD’s SquashFS firmware root partition was not found.");
            return roots;
        }

        internal void Read(long offset, Span<byte> destination)
        {
            if (offset < 0 || offset > VirtualLength || destination.Length > VirtualLength - offset)
                throw new InvalidDataException("A VHD read exceeds the virtual disk bounds.");
            while (!destination.IsEmpty)
            {
                if (Kind == 2) { ReadPhysical(offset, destination); return; }
                int index = (int)(offset / blockSize), within = (int)(offset % blockSize);
                int length = Math.Min(destination.Length, blockSize - within);
                uint sector = allocation![index];
                var target = destination[..length];
                if (sector == uint.MaxValue) target.Clear();
                else
                {
                    if (!bitmaps.TryGetValue(index, out var bitmap))
                    {
                        if (bitmaps.Count >= 32) bitmaps.Clear();
                        bitmap = ReadPhysical(sector * 512L, bitmapSize); bitmaps.Add(index, bitmap);
                    }
                    int position = 0;
                    while (position < length)
                    {
                        int sectorIndex = (within + position) / 512;
                        bool present = (bitmap[sectorIndex / 8] & (0x80 >> (sectorIndex % 8))) != 0;
                        int run = Math.Min(length - position, 512 - (within + position) % 512);
                        while (position + run < length && (within + position + run) % 512 == 0)
                        {
                            int next = (within + position + run) / 512;
                            if (((bitmap[next / 8] & (0x80 >> (next % 8))) != 0) != present) break;
                            run += Math.Min(512, length - position - run);
                        }
                        if (present) ReadPhysical(sector * 512L + bitmapSize + within + position, target.Slice(position, run));
                        else target.Slice(position, run).Clear();
                        position += run;
                    }
                }
                offset += length; destination = destination[length..];
            }
        }

        byte[] ReadPhysical(long offset, int length)
        {
            var data = new byte[length]; ReadPhysical(offset, data); return data;
        }
        void ReadPhysical(long offset, Span<byte> data)
        {
            if (offset < 0 || offset > file.Length || data.Length > file.Length - offset)
                throw new InvalidDataException("A VHD read exceeds the physical image bounds.");
            file.Position = offset; file.ReadExactly(data);
        }
        static uint Be32(byte[] data, int offset) => BinaryPrimitives.ReadUInt32BigEndian(data.AsSpan(offset));
        static ulong Be64(byte[] data, int offset) => BinaryPrimitives.ReadUInt64BigEndian(data.AsSpan(offset));
        static bool Checksum(byte[] bytes, int checksumOffset)
        {
            uint expected = Be32(bytes, checksumOffset), sum = 0;
            for (int i = 0; i < bytes.Length; i++) if (i < checksumOffset || i >= checksumOffset + 4) sum += bytes[i];
            return ~sum == expected;
        }
    }
}
