using System.Buffers.Binary;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using MIPSdvr.Desktop;

static class DesktopAssetTests
{
 public static int Run(string temporary)
 {
  int passed=0;void Check(bool condition,string label){if(!condition)throw new Exception(label);passed++;Console.WriteLine("PASS "+label);}
  void Reject(Action action,string label){try{action();}catch(Exception error)when(error is InvalidDataException or IOException or ArgumentException){Check(true,label);return;}throw new Exception("Expected asset rejection: "+label);}
  var zip=Package();var parsed=DesktopAssetPackage.ValidateZip(zip);Check(parsed.Files.Count==2&&parsed.Fonts.SequenceEqual(new[]{"fonts/regular.ttf"})&&parsed.SourceVhdSha256==new string('a',64),"Desktop package checks provenance and exact file set");
  var logoOnly=DesktopAssetPackage.ValidateZip(Package(logoOnly:true));Check(logoOnly.Files.Count==1&&logoOnly.Fonts.Length==0&&logoOnly.FontPolicy==DesktopAssetPackage.EmbeddedFontPolicy,"logo-only personalization explicitly selects the embedded previous Helvetica pair");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(logoOnly:true,manifest:root=>root.Remove("font_policy"))),"empty font list requires the explicit embedded-font policy");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(logoOnly:true,manifest:root=>root["font_policy"]="unknown")),"unknown Desktop font policies are rejected");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(manifest:root=>root["font_policy"]=DesktopAssetPackage.EmbeddedFontPolicy)),"embedded-font packages cannot silently introduce VHD fonts");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(logoOnly:true,extra:"fonts/unlisted.ttf")),"logo-only packages reject an unlisted font payload");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(manifest:root=>root["source_vhd_sha256"]="invalid")),"Desktop rejects malformed VHD provenance");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(manifest:root=>root["schema"]=2)),"Desktop rejects unknown package schema");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(manifest:root=>root["fonts"]=new JsonArray())),"Desktop requires a VHD font");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(manifest:root=>root["files"]![0]!["sha256"]=new string('0',64))),"Desktop rejects altered asset checksum");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(manifest:root=>root["files"]![0]!["size"]=1)),"Desktop rejects mismatched asset length");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(extra:"../outside.png")),"Desktop rejects traversal before any extraction");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(extra:"unlisted.png")),"Desktop rejects unlisted package files");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(extra:"LOGO.PNG")),"Desktop rejects case-colliding Windows paths");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(extra:"fonts/AUX.ttf")),"Desktop rejects reserved Windows device paths");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(extra:"fonts./regular.ttf")),"Desktop rejects Windows trailing-dot path aliases");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(symlink:true)),"Desktop rejects ZIP symlink entries");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(font:new byte[12])),"Desktop rejects non-font payloads");
  Reject(()=>DesktopAssetPackage.ValidateZip(Package(logo:new byte[33])),"Desktop rejects non-PNG logos");
  var large=Png();BinaryPrimitives.WriteUInt32BigEndian(large.AsSpan(16,4),5000);Reject(()=>DesktopAssetPackage.ValidateZip(Package(logo:large)),"Desktop bounds image dimensions before decoding");
  var template=Path.Combine(temporary,"asset-free-template.exe");File.WriteAllBytes(template,Encoding.ASCII.GetBytes("MZ source fixture, not an executable"));Check(DesktopAssetPackage.ReadExecutable(template)==null,"asset-free template contains no personalization");
  var assetZip=Path.Combine(temporary,"desktop-assets.zip");File.WriteAllBytes(assetZip,zip);var output=Path.Combine(temporary,"personalized.exe");DesktopAssetPackage.Append(template,assetZip,output);var personalized=DesktopAssetPackage.ReadExecutable(output)!;
  Check(personalized.ZipSha256==Convert.ToHexString(SHA256.HashData(zip)).ToLowerInvariant(),"Desktop appended payload round trips with the exact ZIP checksum");
  var logoZip=Path.Combine(temporary,"logo-only.zip");File.WriteAllBytes(logoZip,Package(logoOnly:true));var logoOutput=Path.Combine(temporary,"logo-personalized.exe");DesktopAssetPackage.Append(template,logoZip,logoOutput);Check(DesktopAssetPackage.ReadExecutable(logoOutput)!.FontPolicy==DesktopAssetPackage.EmbeddedFontPolicy,"logo-only font policy survives the actual executable footer round trip");
  Reject(()=>DesktopAssetPackage.Append(output,assetZip,Path.Combine(temporary,"twice.exe")),"Desktop rejects an already personalized template");
  var prior=File.ReadAllBytes(output);Reject(()=>DesktopAssetPackage.Append(template,assetZip,output),"Desktop generation never overwrites an existing output");Check(File.ReadAllBytes(output).SequenceEqual(prior),"rejected output collision preserves existing bytes");
  var corrupted=(byte[])prior.Clone();corrupted[^1]^=1;var corruptPath=Path.Combine(temporary,"corrupt-footer.exe");File.WriteAllBytes(corruptPath,corrupted);Reject(()=>DesktopAssetPackage.ReadExecutable(corruptPath),"Desktop verifies footer checksum before parsing assets");
  corrupted=(byte[])prior.Clone();BinaryPrimitives.WriteUInt64LittleEndian(corrupted.AsSpan(corrupted.Length-40,8),ulong.MaxValue);File.WriteAllBytes(corruptPath,corrupted);Reject(()=>DesktopAssetPackage.ReadExecutable(corruptPath),"Desktop bounds footer length before allocation");
  return passed;
 }
 static byte[] Png(){var bytes=new byte[33];new byte[]{137,80,78,71,13,10,26,10}.CopyTo(bytes,0);BinaryPrimitives.WriteUInt32BigEndian(bytes.AsSpan(8,4),13);"IHDR"u8.CopyTo(bytes.AsSpan(12));BinaryPrimitives.WriteUInt32BigEndian(bytes.AsSpan(16,4),1);BinaryPrimitives.WriteUInt32BigEndian(bytes.AsSpan(20,4),1);return bytes;}
 static byte[] Package(byte[]? logo=null,byte[]? font=null,Action<JsonObject>? manifest=null,string? extra=null,bool symlink=false,bool logoOnly=false)
 {
  var assets=new Dictionary<string,byte[]>{{"logo.png",logo??Png()},{"fonts/regular.ttf",font??new byte[]{0,1,0,0,0,0,0,0,0,0,0,0}}};
  if(logoOnly)assets.Remove("fonts/regular.ttf");
  var root=new JsonObject{["schema"]=1,["kind"]="opentivo-desktop-assets",["source_vhd_sha256"]=new string('a',64),["logo"]="logo.png",["fonts"]=logoOnly?new JsonArray():new JsonArray("fonts/regular.ttf"),["files"]=new JsonArray(assets.Select(pair=>(JsonNode)new JsonObject{["path"]=pair.Key,["size"]=pair.Value.Length,["sha256"]=Convert.ToHexString(SHA256.HashData(pair.Value))}).ToArray())};if(logoOnly)root["font_policy"]=DesktopAssetPackage.EmbeddedFontPolicy;manifest?.Invoke(root);
  using var output=new MemoryStream();using(var archive=new ZipArchive(output,ZipArchiveMode.Create,true))
  {
   void Entry(string name,byte[] bytes){var entry=archive.CreateEntry(name);if(symlink&&name=="logo.png")entry.ExternalAttributes=unchecked((int)0xa1ff0000);using var stream=entry.Open();stream.Write(bytes);}
   Entry("desktop-assets.json",Encoding.UTF8.GetBytes(root.ToJsonString()));foreach(var pair in assets)Entry(pair.Key,pair.Value);if(extra!=null)Entry(extra,new byte[]{1});
  }
  return output.ToArray();
 }
}
