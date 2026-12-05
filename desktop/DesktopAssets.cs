using System.Resources;
using System.Security.Cryptography;
using System.Text.Json;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace MIPSdvr.Desktop;

public static class DesktopAssets
{
 static readonly Dictionary<string,string> PriorFonts=new(StringComparer.OrdinalIgnoreCase){
  ["assets/fonts/helveticaneue-roman.otf"]="cff37b09f737496760ef2752edb9a9e44f12f0741890bfdb8a03dd38efce1350",
  ["assets/fonts/helveticaneuebold.ttf"]="bf5f69e35e6c7c7aa5fa53521fc06b6eb78d86692dc5975be789344438ee7e85"};
 public static bool Personalized{get;private set;}
 public static string? PackageHash{get;private set;}
 public static string? SourceVhdHash{get;private set;}
 public static string? LoadedFontFile{get;private set;}
 public static string? LoadedBoldFontFile{get;private set;}
 public static int LoadedFontWeight{get;private set;}
 public static bool BoldSimulated{get;private set;}
 public static string? LoadedFontFamily{get;private set;}
 public static string? LoadedFontUri{get;private set;}
 public static string? LoadedBoldFontUri{get;private set;}
 public static string? LoadedFontStyleSimulations{get;private set;}
 static List<string> ResourceNames()
 {
  var assembly=typeof(DesktopAssets).Assembly;var names=new List<string>();foreach(var resource in assembly.GetManifestResourceNames().Where(name=>name.EndsWith(".g.resources",StringComparison.Ordinal))){using var stream=assembly.GetManifestResourceStream(resource)!;using var reader=new ResourceReader(stream);foreach(System.Collections.DictionaryEntry item in reader)names.Add(item.Key.ToString()!);}return names;
 }
 static FontFamily? BundledFont()
 {
  var names=ResourceNames();if(!PriorFonts.Keys.All(key=>names.Contains(key,StringComparer.OrdinalIgnoreCase)))return null;
  foreach(var pair in PriorFonts){var resource=Application.GetResourceStream(new Uri("pack://application:,,,/"+pair.Key))??throw new InvalidDataException("The previous Desktop font resource is unavailable.");using var stream=resource.Stream;if(!Convert.ToHexString(SHA256.HashData(stream)).Equals(pair.Value,StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("The previous Desktop font resource failed its checksum.");}
  var family=new FontFamily(new Uri("pack://application:,,,/"),"./assets/fonts/#Helvetica Neue");
  var normal=new Typeface(family,FontStyles.Normal,FontWeights.Normal,FontStretches.Normal);var bold=new Typeface(family,FontStyles.Normal,FontWeights.Bold,FontStretches.Normal);
  if(!normal.TryGetGlyphTypeface(out var glyph))throw new InvalidDataException("The previous Desktop Roman face did not resolve.");
  if(!glyph.FontUri.ToString().EndsWith("/HelveticaNeue-Roman.otf",StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("The previous Desktop Roman resource did not resolve: "+glyph.FontUri);
  if(!bold.TryGetGlyphTypeface(out var emphasis)||!emphasis.FontUri.ToString().EndsWith("/HelveticaNeueBold.ttf",StringComparison.OrdinalIgnoreCase)||emphasis.Weight.ToOpenTypeWeight()!=700)throw new InvalidDataException("The previous Desktop Bold face did not resolve.");
  LoadedFontFile="HelveticaNeue-Roman.otf";LoadedBoldFontFile="HelveticaNeueBold.ttf";LoadedFontWeight=glyph.Weight.ToOpenTypeWeight();BoldSimulated=bold.IsBoldSimulated;LoadedFontFamily=family.FamilyNames.Values.FirstOrDefault()??"Helvetica Neue";LoadedFontUri=glyph.FontUri.ToString();LoadedBoldFontUri=emphasis.FontUri.ToString();LoadedFontStyleSimulations=glyph.StyleSimulations.ToString();return family;
 }
 public static void Load(ResourceDictionary resources,bool allowUnpersonalized=false)
 {
  var family=BundledFont();if(family!=null)resources["DesktopFont"]=family;else if(!allowUnpersonalized)throw new InvalidDataException("Build the Desktop template with its documented previous Helvetica Neue font inputs before generating a personal executable.");
  var contents=DesktopAssetPackage.ReadExecutable(Environment.ProcessPath??throw new InvalidDataException("Desktop executable path is unavailable."));
  if(contents==null){if(!allowUnpersonalized)throw new InvalidDataException("Generate OpenTiVo Desktop with the MIPSdvr Media Creation Tool after selecting your supported TiVo VHD.");return;}
  if(contents.FontPolicy!=DesktopAssetPackage.EmbeddedFontPolicy||contents.Fonts.Length!=0)throw new InvalidDataException("Generate a current logo-only Desktop package with the MIPSdvr Media Creation Tool.");
  var cache=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"MIPSdvr","GeneratedDesktopAssets",contents.ZipSha256);
  Directory.CreateDirectory(cache);if((File.GetAttributes(cache)&FileAttributes.ReparsePoint)!=0)throw new InvalidDataException("Desktop asset cache cannot be a reparse point.");
  var path=Path.GetFullPath(Path.Combine(cache,contents.Logo.Replace('/',Path.DirectorySeparatorChar)));if(!path.StartsWith(cache+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("Desktop asset cache path is invalid.");
  var parent=Path.GetDirectoryName(path)!;Directory.CreateDirectory(parent);for(var current=parent;current.Length>=cache.Length;current=Path.GetDirectoryName(current)!){if((File.GetAttributes(current)&FileAttributes.ReparsePoint)!=0)throw new InvalidDataException("Desktop asset cache cannot contain reparse points.");if(current==cache)break;}
  if(File.Exists(path)&&(File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0)throw new InvalidDataException("Desktop asset file cannot be a reparse point.");
  var bytes=contents.Files[contents.Logo];bool present=File.Exists(path)&&new FileInfo(path).Length==bytes.Length&&CryptographicOperations.FixedTimeEquals(SHA256.HashData(File.ReadAllBytes(path)),SHA256.HashData(bytes));
  if(!present){var temporary=path+"."+Guid.NewGuid().ToString("N")+".new";try{File.WriteAllBytes(temporary,bytes);File.Move(temporary,path,true);}finally{if(File.Exists(temporary))File.Delete(temporary);}}
  var logo=new BitmapImage();logo.BeginInit();logo.CacheOption=BitmapCacheOption.OnLoad;logo.UriSource=new Uri(path);logo.EndInit();logo.Freeze();
  var drawing=new DrawingGroup{OpacityMask=new ImageBrush(logo){Stretch=Stretch.Fill}};drawing.Children.Add(new GeometryDrawing(Brushes.White,null,new RectangleGeometry(new Rect(0,0,logo.PixelWidth,logo.PixelHeight))));var displayLogo=new DrawingImage(drawing);displayLogo.Freeze();
  resources["DesktopLogo"]=displayLogo;Personalized=true;PackageHash=contents.ZipSha256;SourceVhdHash=contents.SourceVhdSha256;
 }
 public static void VerifyTemplate(string output)
 {
  var names=ResourceNames();var fonts=names.Where(name=>name.EndsWith(".ttf",StringComparison.OrdinalIgnoreCase)||name.EndsWith(".otf",StringComparison.OrdinalIgnoreCase)).ToHashSet(StringComparer.OrdinalIgnoreCase);
  if(names.Any(name=>name.EndsWith(".png",StringComparison.OrdinalIgnoreCase)||name.EndsWith(".jpg",StringComparison.OrdinalIgnoreCase))||!fonts.SetEquals(PriorFonts.Keys)||BundledFont()==null)throw new InvalidDataException("Desktop template must contain only its exact prior Helvetica pair and no raster resources.");
  if(DesktopAssetPackage.ReadExecutable(Environment.ProcessPath!)!=null)throw new InvalidDataException("Desktop template is already personalized.");
  File.WriteAllText(output,JsonSerializer.Serialize(new{schema=1,tivo_asset_free=true,logo_free=true,font_free=false,personalized=false,embedded_prior_font_count=2,font_policy=DesktopAssetPackage.EmbeddedFontPolicy,resource_entries=names.Count,font_family=LoadedFontFamily,font_uri=LoadedFontUri,bold_font_uri=LoadedBoldFontUri,font_weight=LoadedFontWeight,style_simulations=LoadedFontStyleSimulations,bold_simulated=BoldSimulated},new JsonSerializerOptions{WriteIndented=true}));
 }
 public static void VerifyPersonalization(string output)=>File.WriteAllText(output,JsonSerializer.Serialize(new{schema=1,personalized=Personalized,source_vhd_sha256=SourceVhdHash,package_sha256=PackageHash,font_file=LoadedFontFile,bold_font_file=LoadedBoldFontFile,font_family=LoadedFontFamily,font_uri=LoadedFontUri,bold_font_uri=LoadedBoldFontUri,font_weight=LoadedFontWeight,bold_simulated=BoldSimulated,font_policy=DesktopAssetPackage.EmbeddedFontPolicy,fonts_from_vhd=false},new JsonSerializerOptions{WriteIndented=true}));
}
