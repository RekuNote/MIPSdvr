using System.Buffers.Binary;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace MIPSdvr.Desktop;

/// <summary>Bounded user-VHD asset package appended to the asset-free Desktop template.</summary>
public static class DesktopAssetPackage
{
 public const int FooterSize=56;
 public const int MaximumZipBytes=16*1024*1024;
 public const string EmbeddedFontPolicy="embedded-prior-helvetica";
 static readonly byte[] Magic=Encoding.ASCII.GetBytes("MIPSDVR-DESK-V1\0");
 public sealed record Contents(string SourceVhdSha256,string Logo,string[] Fonts,string? FontFamily,string ZipSha256,IReadOnlyDictionary<string,byte[]> Files){public string FontPolicy{get;init;}="vhd-fonts";}
 static bool HashText(string value)=>Regex.IsMatch(value,"^[0-9a-fA-F]{64}$",RegexOptions.CultureInvariant);
 static bool SafeName(string value)=>value.Length<=128&&Regex.IsMatch(value,"^[A-Za-z0-9][A-Za-z0-9_.-]*(/[A-Za-z0-9][A-Za-z0-9_.-]*)*$",RegexOptions.CultureInvariant)&&!value.Split('/').Any(x=>x is "." or ".."||x.EndsWith('.')||Regex.IsMatch(x.Split('.')[0],"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$",RegexOptions.IgnoreCase|RegexOptions.CultureInvariant));
 static string String(JsonElement item,string field)=>item.TryGetProperty(field,out var value)&&value.ValueKind==JsonValueKind.String?value.GetString()!:throw new InvalidDataException("Desktop asset manifest is missing "+field+".");
 static int Integer(JsonElement item,string field)=>item.TryGetProperty(field,out var value)&&value.TryGetInt32(out var number)?number:throw new InvalidDataException("Desktop asset manifest has an invalid "+field+".");
 public static Contents ValidateZip(byte[] zipBytes)
 {
  if(zipBytes.Length<22||zipBytes.Length>MaximumZipBytes)throw new InvalidDataException("Desktop asset package has an invalid length.");
  using var input=new MemoryStream(zipBytes,false);using var zip=new ZipArchive(input,ZipArchiveMode.Read);
  if(zip.Entries.Count is <2 or >8)throw new InvalidDataException("Desktop asset package has an invalid entry count.");
  var entries=new Dictionary<string,ZipArchiveEntry>(StringComparer.OrdinalIgnoreCase);long expanded=0;
  foreach(var entry in zip.Entries)
  {
   int kind=(entry.ExternalAttributes>>16)&0xf000;
   if(!SafeName(entry.FullName)||!entries.TryAdd(entry.FullName,entry)||kind is not(0 or 0x8000)||entry.Length<1||entry.Length>8*1024*1024)throw new InvalidDataException("Desktop asset package has an unsafe entry.");
   expanded+=entry.Length;if(expanded>24*1024*1024)throw new InvalidDataException("Desktop asset package expands beyond its limit.");
  }
  if(!entries.TryGetValue("desktop-assets.json",out var manifest)||manifest.FullName!="desktop-assets.json"||manifest.Length>65536)throw new InvalidDataException("Desktop asset manifest is missing or too large.");
  using var doc=JsonDocument.Parse(Read(manifest));var root=doc.RootElement;
  if(Integer(root,"schema")!=1||String(root,"kind")!="opentivo-desktop-assets")throw new InvalidDataException("Desktop asset manifest has an unsupported format.");
  string source=String(root,"source_vhd_sha256"),logo=String(root,"logo");if(!HashText(source)||!SafeName(logo)||!logo.EndsWith(".png",StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("Desktop asset provenance or logo is invalid.");
  if(!root.TryGetProperty("fonts",out var fontList)||fontList.ValueKind!=JsonValueKind.Array)throw new InvalidDataException("Desktop asset fonts are missing.");
  var fonts=fontList.EnumerateArray().Select(value=>value.ValueKind==JsonValueKind.String?value.GetString()!:"").ToArray();
  string policy=root.TryGetProperty("font_policy",out var policyValue)?String(root,"font_policy"):"vhd-fonts";
  if(policy is not("vhd-fonts" or EmbeddedFontPolicy)||fonts.Length>4||fonts.Any(name=>!SafeName(name)||!(name.EndsWith(".ttf",StringComparison.OrdinalIgnoreCase)||name.EndsWith(".otf",StringComparison.OrdinalIgnoreCase)))||policy==EmbeddedFontPolicy&&fonts.Length!=0||policy=="vhd-fonts"&&fonts.Length==0)throw new InvalidDataException("Desktop asset fonts are invalid.");
  var required=fonts.Append(logo).ToHashSet(StringComparer.OrdinalIgnoreCase);if(required.Count!=fonts.Length+1)throw new InvalidDataException("Desktop asset paths are duplicated.");
  if(!root.TryGetProperty("files",out var fileList)||fileList.ValueKind!=JsonValueKind.Array||fileList.GetArrayLength()!=required.Count||entries.Count!=required.Count+1)throw new InvalidDataException("Desktop asset file list is incomplete.");
  var files=new Dictionary<string,byte[]>(StringComparer.OrdinalIgnoreCase);
  foreach(var row in fileList.EnumerateArray())
  {
   var name=String(row,"path");var hash=String(row,"sha256");int size=Integer(row,"size");
   if(!required.Contains(name)||!HashText(hash)||!entries.TryGetValue(name,out var entry)||entry.FullName!=name||entry.Length!=size||files.ContainsKey(name))throw new InvalidDataException("Desktop asset file list does not match its archive.");
   var body=Read(entry);if(!Convert.ToHexString(SHA256.HashData(body)).Equals(hash,StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("Desktop asset checksum failed.");files.Add(name,body);
  }
  if(!files.Keys.ToHashSet(StringComparer.OrdinalIgnoreCase).SetEquals(required))throw new InvalidDataException("Desktop assets are incomplete.");
  var png=files[logo];if(png.Length<33||!png.AsSpan(0,8).SequenceEqual(new byte[]{137,80,78,71,13,10,26,10})||!png.AsSpan(12,4).SequenceEqual("IHDR"u8))throw new InvalidDataException("Desktop logo is not a PNG image.");
  uint width=BinaryPrimitives.ReadUInt32BigEndian(png.AsSpan(16,4)),height=BinaryPrimitives.ReadUInt32BigEndian(png.AsSpan(20,4));if(width is <1 or >4096||height is <1 or >4096)throw new InvalidDataException("Desktop logo dimensions are outside the supported range.");
  foreach(var font in fonts){var body=files[font];if(body.Length<12||!(body.AsSpan(0,4).SequenceEqual(new byte[]{0,1,0,0})||body.AsSpan(0,4).SequenceEqual("OTTO"u8)))throw new InvalidDataException("Desktop font is not a supported sfnt file.");}
  string? family=null;if(root.TryGetProperty("font_family",out var familyValue)){if(familyValue.ValueKind!=JsonValueKind.String||(family=familyValue.GetString()) is null||family.Length is <1 or >128||family.Any(char.IsControl))throw new InvalidDataException("Desktop font family is invalid.");}
  return new(source.ToLowerInvariant(),logo,fonts,family,Convert.ToHexString(SHA256.HashData(zipBytes)).ToLowerInvariant(),files){FontPolicy=policy};
 }
 static byte[] Read(ZipArchiveEntry entry)
 {
  using var input=entry.Open();using var output=new MemoryStream((int)entry.Length);var buffer=new byte[32768];int count;
  while((count=input.Read(buffer))>0){if(output.Length+count>entry.Length)throw new InvalidDataException("Desktop asset length does not match its ZIP header.");output.Write(buffer,0,count);}
  if(output.Length!=entry.Length)throw new InvalidDataException("Desktop asset was truncated.");return output.ToArray();
 }
 public static Contents? ReadExecutable(string executable)
 {
  using var input=new FileStream(executable,FileMode.Open,FileAccess.Read,FileShare.Read);
  if(input.Length<FooterSize)return null;input.Seek(-FooterSize,SeekOrigin.End);var footer=new byte[FooterSize];input.ReadExactly(footer);
  if(!footer.AsSpan(0,Magic.Length).SequenceEqual(Magic))return null;
  ulong size=BinaryPrimitives.ReadUInt64LittleEndian(footer.AsSpan(16,8));if(size<22||size>MaximumZipBytes||(ulong)input.Length<size+FooterSize+1)throw new InvalidDataException("Desktop personalization footer has an invalid length.");
  input.Seek(-(long)size-FooterSize,SeekOrigin.End);var zip=new byte[(int)size];input.ReadExactly(zip);if(!CryptographicOperations.FixedTimeEquals(SHA256.HashData(zip),footer.AsSpan(24,32)))throw new InvalidDataException("Desktop personalization checksum failed.");
  return ValidateZip(zip);
 }
 public static void Append(string template,string assetZip,string output)
 {
  if(ReadExecutable(template)!=null)throw new InvalidDataException("Desktop input is already personalized.");
  var info=new FileInfo(assetZip);if(info.Length>MaximumZipBytes)throw new InvalidDataException("Desktop asset package is too large.");var zip=File.ReadAllBytes(assetZip);_=ValidateZip(zip);
  using var source=new FileStream(template,FileMode.Open,FileAccess.Read,FileShare.Read);FileStream? destination=null;
  try{destination=new FileStream(output,FileMode.CreateNew,FileAccess.Write,FileShare.None);source.CopyTo(destination);destination.Write(zip);destination.Write(Magic);Span<byte> size=stackalloc byte[8];BinaryPrimitives.WriteUInt64LittleEndian(size,(ulong)zip.Length);destination.Write(size);destination.Write(SHA256.HashData(zip));destination.Flush(true);}
  catch{destination?.Dispose();if(destination!=null)File.Delete(output);throw;}finally{destination?.Dispose();}
 }
}
