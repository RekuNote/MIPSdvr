using System.Buffers.Binary;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using MIPSdvrMedia;

static class Program
{
    const int VirtualBytes = 262144, Block = 65536, Bitmap = 512, Data0 = 2048, Data1 = Data0 + Bitmap + Block;
    const string SupportedSha = VhdAssetExtractor.SupportedFirmwareSha256;
    static int checks;

    static async Task Main(string[] args)
    {
        if (args.Length == 2 && args[0] == "--inspect-root")
        {
            using var input = new FileStream(args[1], FileMode.Open, FileAccess.Read, FileShare.Read);
            string hash = Convert.ToHexString(await SHA256.HashDataAsync(input)).ToLowerInvariant();
            var reader = new VhdAssetExtractor.VhdReader(input); var root = reader.FindRoot();
            var header = new byte[119]; reader.Read(root.Offset, header);
            Console.WriteLine(JsonSerializer.Serialize(new { source_vhd_sha256 = hash, root_partition = root.Index,
                root_offset_bytes = root.Offset, root_partition_bytes = root.Length,
                root_copy_bytes = VhdAssetExtractor.SquashFsCopyLength(header, root.Length),
                superblock_magic = Encoding.ASCII.GetString(header, 0, 4),
                major = BinaryPrimitives.ReadUInt16BigEndian(header.AsSpan(28)),
                minor = BinaryPrimitives.ReadUInt16BigEndian(header.AsSpan(30)) }));
            return;
        }
        if (args.Length == 4 && args[0] is "--actual" or "--actual-logo")
        {
            var result = args[0] == "--actual-logo"
                ? await VhdAssetExtractor.ExtractLogoAsync(args[1], SupportedSha, args[2], args[3], new Progress<string>(Console.Error.WriteLine))
                : await VhdAssetExtractor.ExtractAsync(args[1], SupportedSha, args[2], args[3], new Progress<string>(Console.Error.WriteLine));
            using var after = File.OpenRead(args[1]);
            string afterHash = Convert.ToHexString(await SHA256.HashDataAsync(after)).ToLowerInvariant();
            if (afterHash != result.SourceVhdSha256) throw new InvalidDataException("The input VHD changed during the actual extraction check.");
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                status = "PASS actual supplied VHD extraction",
                source_vhd_sha256 = result.SourceVhdSha256,
                source_after_sha256 = afterHash,
                source_unchanged = true,
                physical_source_bytes = after.Length,
                logo = new { source = result.LogoSourcePath, bytes = result.Logo.Length,
                    sha256 = Hash(result.Logo), width = Be32(result.Logo, 16), height = Be32(result.Logo, 20) },
                fonts = result.Fonts.Select(font => new { file = font.FileName, source = font.SourcePath,
                    bytes = font.Bytes.Length, family = font.Family, style = font.Style, weight = font.Weight, sha256 = Hash(font.Bytes) }),
                provenance = result.Provenance
            }, new JsonSerializerOptions { WriteIndented = true }));
            return;
        }
        if (args.Length != 0) throw new ArgumentException("Unknown VHD test mode.");
        string directory = Path.Combine(Path.GetTempPath(), "mipsdvr-vhd-tests-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(directory);
        var paths = new List<string>();
        void With(byte[] bytes, Action<VhdAssetExtractor.VhdReader, string> action)
        {
            string path = Path.Combine(directory, Guid.NewGuid().ToString("N") + ".vhd"); paths.Add(path);
            File.WriteAllBytes(path, bytes);
            var before = Hash(bytes);
            using (var input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
                action(new VhdAssetExtractor.VhdReader(input), path);
            Assert(before == Hash(File.ReadAllBytes(path)), "Input bytes remain unchanged");
        }
        void Reject(byte[] bytes, string message)
        {
            string path = Path.Combine(directory, Guid.NewGuid().ToString("N") + ".vhd"); paths.Add(path);
            File.WriteAllBytes(path, bytes);
            using var input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
            Throws<InvalidDataException>(() => _ = new VhdAssetExtractor.VhdReader(input), message);
        }
        try
        {
            With(Dynamic(), (reader, path) =>
            {
                Assert(reader.Kind == 3 && reader.VirtualLength == VirtualBytes, "Dynamic VHD footer/header and BAT");
                var root = reader.FindRoot();
                Assert(root.Index == 4 && root.Offset == 128 * 512 && root.Length == 8192, "APM Root 1 selection and bounded root length");
                var block = new byte[2000]; reader.Read(root.Offset + 100, block);
                Assert(block.All(b => b == 0x6d), "Dynamic reads cross sector boundaries without expanding the disk");
                var zero = new byte[5000]; Array.Fill(zero, (byte)0xcc); reader.Read(2L * Block + 17, zero);
                Assert(zero.All(b => b == 0), "Unallocated VHD blocks read as zero");
                Throws<InvalidDataException>(() => reader.Read(VirtualBytes - 1, new byte[2]), "Virtual read end bound");
                Throws<InvalidDataException>(() => reader.Read(-1, new byte[1]), "Virtual read negative bound");
                Throws<IOException>(() => { using var writer = File.Open(path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite); }, "Input sharing refuses writers while open");
            });
            With(Dynamic(partial: true), (reader, _) =>
            {
                var block = new byte[1500]; reader.Read(128 * 512L + 100, block);
                Assert(block[..412].All(b => b == 0x6d) && block[412..924].All(b => b == 0) && block[924..].All(b => b == 0x6d),
                    "Partial VHD bitmap preserves zero sectors and resumes populated sectors");
            });
            With(Fixed(), (reader, _) =>
            {
                Assert(reader.Kind == 2, "Fixed VHD footer");
                var root = reader.FindRoot(); var bytes = new byte[4]; reader.Read(root.Offset, bytes);
                Assert(bytes.SequenceEqual("sqsh"u8.ToArray()), "Fixed VHD maps original SquashFS bytes directly");
            });
            var personal = Fixed(); personal[^444] = 0x79; personal[17] = 0x36;
            Checksum(personal.AsSpan(personal.Length - 512), 64);
            With(personal, (reader, _) => Assert(reader.FindRoot().Index == 4,
                "Personal disk/footer metadata need not match a published whole-file hash"));
            var alternate = Fixed(); Encoding.ASCII.GetBytes("Root 2").CopyTo(alternate, 4 * 512 + 16);
            With(alternate, (reader, _) => Assert(reader.FindRoots().Count == 1,
                "Supported firmware can reside in the alternate root bank"));
            var damaged = Dynamic(); damaged[^512] ^= 1; Reject(damaged, "Bad footer cookie rejected");
            damaged = Dynamic(); damaged[^20] ^= 1; Reject(damaged, "Bad footer checksum rejected");
            damaged = Dynamic(); damaged[512 + 100] ^= 1; Reject(damaged, "Bad dynamic header checksum rejected");
            damaged = Dynamic(); Put32(damaged, 1536, uint.MaxValue - 1); Reject(damaged, "BAT block outside physical file rejected");
            damaged = Dynamic(); Put32(damaged, damaged.Length - 512 + 60, 4); Checksum(damaged.AsSpan(damaged.Length - 512), 64); Reject(damaged, "Differencing VHD rejected");
            damaged = Fixed(); Put64(damaged, damaged.Length - 512 + 48, VirtualBytes + 512); Checksum(damaged.AsSpan(damaged.Length - 512), 64); Reject(damaged, "Inconsistent fixed length rejected");
            With(Dynamic(badMap: true), (reader, _) => Throws<InvalidDataException>(() => reader.FindRoot(), "Out-of-disk partition rejected before root copy"));
            var validListing = string.Join("\n\n", VhdAssetExtractor.AssetPaths.Select(path => "Path = " + path + "\nSize = 100\nFolder = -"));
            Assert(VhdAssetExtractor.ParseListing(validListing).Count == 2, "Exact logo and non-condensed Light-face archive whitelist");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ParseListing(validListing + "\n\nPath = ../escape\nSize = 1"), "Unexpected/traversal resource rejected");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ParseListing(validListing + "\n\n" + validListing), "Duplicate resource rejected");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ParseListing(validListing.Replace("Size = 100", "Size = 99999999")), "Oversized resource rejected");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ParseListing(validListing.Replace("Folder = -", "Folder = +")), "Directory resource rejected");
            string logoListing = "Path = " + VhdAssetExtractor.LogoPath + "\nSize = 100\nFolder = -";
            Assert(VhdAssetExtractor.ParseListing(logoListing, [VhdAssetExtractor.LogoPath]).Count == 1, "Logo-only archive whitelist requests no font");
            string firmwareListing = "Path = " + VhdAssetExtractor.FirmwarePath + "\nSize = 45032732\nFolder = -";
            Assert(VhdAssetExtractor.ParseListing(firmwareListing, [VhdAssetExtractor.FirmwarePath]).Count == 1,
                "Original tivoapp has a separate bounded executable size limit");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ValidateFirmware("another firmware"u8.ToArray()),
                "Wrong firmware remains rejected independently of its disk container");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ParseListing(validListing, [VhdAssetExtractor.LogoPath]), "Logo-only extraction rejects unexpected fonts");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ParseListing(logoListing, ["../escape"]), "Custom whitelist cannot authorize a foreign resource");
            foreach (bool big in new[] { true, false })
            {
                foreach (int major in new[] { 3, 4 })
                    Assert(VhdAssetExtractor.SquashFsCopyLength(Superblock(big, major), 8192) == 4096,
                        "Validated SquashFS" + major + (big ? " big" : " little") + "-endian bytes_used trims padding");
            }
            var badSuperblock = Superblock(true); Put64(badSuperblock, 63, 8193);
            Throws<InvalidDataException>(() => VhdAssetExtractor.SquashFsCopyLength(badSuperblock, 8192), "Filesystem length beyond partition rejected");
            badSuperblock = Superblock(true); Put64(badSuperblock, 63, 118);
            Throws<InvalidDataException>(() => VhdAssetExtractor.SquashFsCopyLength(badSuperblock, 8192), "Filesystem length shorter than v3 header rejected");
            badSuperblock = Superblock(true); Put64(badSuperblock, 87, 4096);
            Throws<InvalidDataException>(() => VhdAssetExtractor.SquashFsCopyLength(badSuperblock, 8192), "Out-of-filesystem inode table rejected");
            badSuperblock = Superblock(true); Put32(badSuperblock, 51, 32768);
            Throws<InvalidDataException>(() => VhdAssetExtractor.SquashFsCopyLength(badSuperblock, 8192), "Inconsistent SquashFS block geometry rejected");
            badSuperblock = Superblock(true); Put64(badSuperblock, 71, 4095);
            Throws<InvalidDataException>(() => VhdAssetExtractor.SquashFsCopyLength(badSuperblock, 8192), "Truncated UID table rejected");
            Throws<InvalidDataException>(() => VhdAssetExtractor.SquashFsCopyLength(Superblock(true)[..96], 8192), "Truncated v3 superblock rejected");
            badSuperblock = Superblock(true); BinaryPrimitives.WriteUInt16BigEndian(badSuperblock.AsSpan(28), 7);
            Assert(VhdAssetExtractor.SquashFsCopyLength(badSuperblock, 8192) == 8192, "Unknown superblock revision retains bounded full partition instead of guessed trimming");
            var font = VhdAssetExtractor.ReadFont("fonts/test.ttf", FakeFont());
            Assert(font.Family == "Test Family" && font.Style == "Regular" && font.Weight == 400, "Bounded SFNT family metadata");
            var light = new DesktopFirmwareFont("light.ttf", [], "Helvetica Neue LT Pro", "45 Light", 300, VhdAssetExtractor.LightFontPath);
            VhdAssetExtractor.ValidateDesktopLight(light);
            Assert(true, "Only the genuine non-condensed Helvetica Neue Light face is selected");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ValidateDesktopLight(light with { Family = "HelveticaNeue LT 57 Cn" }), "Condensed family cannot masquerade as the non-condensed Light face");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ValidateDesktopLight(light with { Weight = 700 }), "No condensed or external bold substitute is accepted");
            Throws<InvalidDataException>(() => VhdAssetExtractor.ValidateDesktopLight(light with { SourcePath = "external/font.ttf" }), "Font source remains the exact VHD resource path");
            var malformedFont = FakeFont(); Put32(malformedFont, 20, uint.MaxValue);
            Throws<InvalidDataException>(() => VhdAssetExtractor.ReadFont("fonts/test.ttf", malformedFont), "Out-of-file SFNT table rejected");
            string wrongImage = Path.Combine(directory, "wrong.vhd"); paths.Add(wrongImage);
            var noFilesystem = Dynamic(); noFilesystem[Data1 + Bitmap] = 0;
            File.WriteAllBytes(wrongImage, noFilesystem);
            string unused = Path.Combine(directory, "must-not-be-created");
            await ThrowsAsync<InvalidDataException>(() => VhdAssetExtractor.ExtractAsync(wrongImage, SupportedSha, Environment.ProcessPath!, unused), "Malformed filesystem rejected before work-directory writes/helper launch");
            Assert(!Directory.Exists(unused), "Rejected VHD leaves no output directory");
            await ThrowsAsync<InvalidDataException>(() => VhdAssetExtractor.ExtractLogoAsync(wrongImage, SupportedSha, Environment.ProcessPath!, unused), "Logo-only path still validates the filesystem before helper launch");
            Assert(!Directory.Exists(unused), "Rejected logo-only input leaves no output directory");
            using var cancel = new CancellationTokenSource(); cancel.Cancel();
            await ThrowsAsync<OperationCanceledException>(() => VhdAssetExtractor.ExtractAsync(wrongImage, SupportedSha, Environment.ProcessPath!, unused, cancellation: cancel.Token), "Cancellation before source read has no output mutation");
            Assert(!Directory.Exists(unused), "Cancelled VHD leaves no output directory");
            Console.WriteLine($"{checks} checks passed. No firmware assets, OS, device or input image was changed.");
        }
        finally
        {
            foreach (string path in paths) File.Delete(path);
            Directory.Delete(directory, recursive: false);
        }
    }

    static byte[] Dynamic(bool partial = false, bool badMap = false)
    {
        var bytes = new byte[Data1 + Bitmap + Block + 512];
        var virtualDisk = VirtualDisk(badMap);
        Footer(bytes.AsSpan(bytes.Length - 512), 3, VirtualBytes, 512);
        bytes.AsSpan(bytes.Length - 512).CopyTo(bytes);
        "cxsparse"u8.CopyTo(bytes.AsSpan(512)); Put64(bytes, 512 + 8, ulong.MaxValue); Put64(bytes, 512 + 16, 1536);
        Put32(bytes, 512 + 24, 0x10000); Put32(bytes, 512 + 28, 4); Put32(bytes, 512 + 32, Block); Checksum(bytes.AsSpan(512, 1024), 36);
        Put32(bytes, 1536, Data0 / 512); Put32(bytes, 1540, Data1 / 512); Put32(bytes, 1544, uint.MaxValue); Put32(bytes, 1548, uint.MaxValue);
        bytes.AsSpan(Data0, Bitmap).Fill(0xff); bytes.AsSpan(Data1, Bitmap).Fill(0xff);
        if (partial) bytes[Data1] &= 0xbf;
        virtualDisk.AsSpan(0, Block).CopyTo(bytes.AsSpan(Data0 + Bitmap));
        virtualDisk.AsSpan(Block, Block).CopyTo(bytes.AsSpan(Data1 + Bitmap));
        return bytes;
    }
    static byte[] Superblock(bool big, int major = 3)
    {
        var bytes = new byte[119]; Encoding.ASCII.GetBytes(big ? "sqsh" : "hsqs").CopyTo(bytes, 0);
        void U16(int offset, ushort value) { if (big) BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(offset), value); else BinaryPrimitives.WriteUInt16LittleEndian(bytes.AsSpan(offset), value); }
        void U32(int offset, uint value) { if (big) BinaryPrimitives.WriteUInt32BigEndian(bytes.AsSpan(offset), value); else BinaryPrimitives.WriteUInt32LittleEndian(bytes.AsSpan(offset), value); }
        void U64(int offset, ulong value) { if (big) BinaryPrimitives.WriteUInt64BigEndian(bytes.AsSpan(offset), value); else BinaryPrimitives.WriteUInt64LittleEndian(bytes.AsSpan(offset), value); }
        U32(4, 1); U16(28, (ushort)major); U16(30, 0);
        if (major == 3)
        {
            U16(34, 16); bytes[37] = 1; U32(51, 65536); U32(55, 1);
            U64(63, 4096); U64(71, 4092); U64(87, 200); U64(95, 400); U64(103, 800); U64(111, ulong.MaxValue);
        }
        else
        {
            U32(12, 65536); U32(16, 1); U16(22, 16); U16(26, 1);
            U64(40, 4096); U64(48, 4092); U64(56, ulong.MaxValue); U64(64, 200); U64(72, 400); U64(80, 800); U64(88, ulong.MaxValue);
        }
        return bytes;
    }
    static byte[] Fixed()
    {
        var bytes = new byte[VirtualBytes + 512]; VirtualDisk().CopyTo(bytes, 0); Footer(bytes.AsSpan(VirtualBytes), 2, VirtualBytes, ulong.MaxValue); return bytes;
    }
    static byte[] VirtualDisk(bool badMap = false)
    {
        var bytes = new byte[VirtualBytes];
        for (int i = 1; i <= 4; i++)
        {
            int offset = i * 512; bytes[offset] = (byte)'P'; bytes[offset + 1] = (byte)'M'; Put32(bytes, offset + 4, 4);
            Put32(bytes, offset + 8, i == 4 ? 128u : (uint)i); Put32(bytes, offset + 12, i == 4 ? (badMap ? uint.MaxValue : 16u) : 1u);
            Encoding.ASCII.GetBytes(i == 4 ? "Root 1" : "Fixture").CopyTo(bytes, offset + 16);
            Encoding.ASCII.GetBytes(i == 4 ? "Ext2" : "Image").CopyTo(bytes, offset + 48);
        }
        bytes.AsSpan(128 * 512, Block).Fill(0x6d); "sqsh"u8.CopyTo(bytes.AsSpan(128 * 512)); return bytes;
    }
    static void Footer(Span<byte> footer, uint kind, ulong length, ulong header)
    {
        "conectix"u8.CopyTo(footer); BinaryPrimitives.WriteUInt32BigEndian(footer[8..], 2); BinaryPrimitives.WriteUInt32BigEndian(footer[12..], 0x10000);
        BinaryPrimitives.WriteUInt64BigEndian(footer[16..], header); BinaryPrimitives.WriteUInt64BigEndian(footer[40..], length);
        BinaryPrimitives.WriteUInt64BigEndian(footer[48..], length); BinaryPrimitives.WriteUInt32BigEndian(footer[60..], kind); Checksum(footer, 64);
    }
    static byte[] FakeFont()
    {
        var family = Encoding.BigEndianUnicode.GetBytes("Test Family"); var style = Encoding.BigEndianUnicode.GetBytes("Regular");
        int namesLength = 30 + family.Length + style.Length; var bytes = new byte[28 + namesLength];
        Put32(bytes, 0, 0x10000); BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(4), 1); "name"u8.CopyTo(bytes.AsSpan(12)); Put32(bytes, 20, 28); Put32(bytes, 24, (uint)namesLength);
        BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(30), 2); BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(32), 30);
        for (int i = 0; i < 2; i++)
        {
            int at = 34 + i * 12; BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(at), 3); BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(at + 2), 1);
            BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(at + 4), 1033); BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(at + 6), (ushort)(i + 1));
            BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(at + 8), (ushort)(i == 0 ? family.Length : style.Length)); BinaryPrimitives.WriteUInt16BigEndian(bytes.AsSpan(at + 10), (ushort)(i == 0 ? 0 : family.Length));
        }
        family.CopyTo(bytes, 58); style.CopyTo(bytes, 58 + family.Length); return bytes;
    }
    static void Checksum(Span<byte> data, int offset)
    {
        data.Slice(offset, 4).Clear(); uint sum = 0; foreach (byte value in data) sum += value; BinaryPrimitives.WriteUInt32BigEndian(data[offset..], ~sum);
    }
    static uint Be32(byte[] bytes, int offset) => BinaryPrimitives.ReadUInt32BigEndian(bytes.AsSpan(offset));
    static void Put32(byte[] bytes, int offset, uint value) => BinaryPrimitives.WriteUInt32BigEndian(bytes.AsSpan(offset), value);
    static void Put64(byte[] bytes, int offset, ulong value) => BinaryPrimitives.WriteUInt64BigEndian(bytes.AsSpan(offset), value);
    static string Hash(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();
    static void Assert(bool condition, string label) { if (!condition) throw new Exception(label); checks++; Console.WriteLine("PASS " + label); }
    static void Throws<T>(Action action, string label) where T : Exception { try { action(); } catch (T) { Assert(true, label); return; } throw new Exception(label + " did not reject"); }
    static async Task ThrowsAsync<T>(Func<Task> action, string label) where T : Exception { try { await action(); } catch (T) { Assert(true, label); return; } throw new Exception(label + " did not reject"); }
}
