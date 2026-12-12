using System.Globalization;
using System.Windows;
using System.Windows.Media;
using System.Windows.Data;

namespace MIPSdvr.Desktop;

public static class DesktopTheme
{
 static readonly Dictionary<Color,SolidColorBrush> brushes=[];
 sealed class PaletteColor : Notify
 {
  Color value;
  public Color Value{get=>value;set=>Set(ref this.value,value);}
 }
 static readonly Dictionary<Color,PaletteColor> sources=[];
 static string[] colorKeys=[];
 static ResourceDictionary[] palettes=[];
 static bool applied;
 static ImageSource? originalLogo,warmLogo;
 public static string Current{get;private set;}="blue";
 public static string Normalize(string? value)=>value=="wine_red"?"wine_red":"blue";
 public static Color Parse(string value)=>(Color)ColorConverter.ConvertFromString(value);
 public static Color Resolve(Color blue,string? theme)
 {
  if(Normalize(theme)!="wine_red")return blue;
  string rgb=$"{blue.R:X2}{blue.G:X2}{blue.B:X2}";
  string? exact=rgb switch{
   "073A75"=>"361925","06182A" or "07182A"=>"1C0D13","040E1A"=>"10070B",
   "159DF9"=>"EC1C24","0058CE"=>"8D0010","0072E8"=>"B40A1C",
   "345775" or "44607C" or "42617C"=>"AD7895","EAF1FC"=>"F7EAF0","9CB0CB"=>"C8A9B9",_=>null};
  if(exact!=null){var value=Parse("#"+exact);value.A=blue.A;return value;}
  int max=Math.Max(blue.R,Math.Max(blue.G,blue.B)),min=Math.Min(blue.R,Math.Min(blue.G,blue.B));
  if(blue.B<=blue.R||max-min<12)return blue;
  double light=(max+min)/510d;
  if(light>.59)return Color.FromArgb(blue.A,(byte)Math.Min(255,max+6),(byte)Math.Clamp(max*.80,0,255),(byte)Math.Clamp(max*.90,0,255));
  if(max>145&&max-min>90)return Color.FromArgb(blue.A,(byte)Math.Clamp(max*.93,0,255),(byte)Math.Clamp(max*.11,0,255),(byte)Math.Clamp(max*.16,0,255));
  if(max>=94&&min>=35)return Color.FromArgb(blue.A,(byte)Math.Clamp(max*1.30,0,255),(byte)Math.Clamp(max*.91,0,255),(byte)Math.Clamp(max*1.12,0,255));
  return Color.FromArgb(blue.A,(byte)Math.Clamp(max*.51,0,255),(byte)Math.Clamp(max*.24,0,255),(byte)Math.Clamp(max*.35,0,255));
 }
 public static SolidColorBrush Brush(Color blue)
 {
  if(!brushes.TryGetValue(blue,out var brush))
  {
   var source=new PaletteColor{Value=Resolve(blue,Current)};sources[blue]=source;
   brush=new SolidColorBrush();BindingOperations.SetBinding(brush,SolidColorBrush.ColorProperty,new Binding(nameof(PaletteColor.Value)){Source=source});brushes[blue]=brush;
  }
  return brush;
 }
 public static SolidColorBrush For(string blue,string? theme)=>new(Resolve(Parse(blue),theme));
 public static void CaptureLogo(ResourceDictionary resources)
 {
  originalLogo=resources["DesktopLogo"] as ImageSource;warmLogo=null;ApplyLogo(resources);
 }
 static void ApplyLogo(ResourceDictionary resources)
 {
  if(originalLogo==null)return;
  if(Current!="wine_red"){resources["DesktopLogo"]=originalLogo;return;}
  if(warmLogo==null)
  {
   double width=originalLogo.Width,height=originalLogo.Height;
   if(!double.IsFinite(width)||!double.IsFinite(height)||width<=0||height<=0)return;
   var drawing=new DrawingGroup{OpacityMask=new ImageBrush(originalLogo){Stretch=Stretch.Fill}};
   drawing.Children.Add(new GeometryDrawing(new SolidColorBrush(Parse("#E9B8B4")),null,new RectangleGeometry(new Rect(0,0,width,height))));
   var image=new DrawingImage(drawing);if(image.CanFreeze)image.Freeze();warmLogo=image;
  }
  resources["DesktopLogo"]=warmLogo;
 }
 public static void Initialize(ResourceDictionary resources)
 {
  palettes=resources.MergedDictionaries.Where(dictionary=>dictionary.Keys.Cast<object>().OfType<string>().Any(key=>key.StartsWith("ThemeColor",StringComparison.Ordinal))).ToArray();
  colorKeys=palettes.SelectMany(dictionary=>dictionary.Keys.Cast<object>()).OfType<string>().Where(key=>key.StartsWith("ThemeColor",StringComparison.Ordinal)).Distinct().ToArray();
  resources["TextBrush"]=Brush(Parse("#EAF1FC"));resources["MutedBrush"]=Brush(Parse("#9CB0CB"));resources["LineBrush"]=Brush(Parse("#28415E"));
  Apply("blue");
 }
 public static void Apply(string? value)
 {
  string requested=Normalize(value);if(applied&&Current==requested)return;
  Current=requested;applied=true;var resources=Application.Current?.Resources;
  if(resources!=null)foreach(var key in colorKeys)
  {
   var color=Resolve(Parse("#"+key[10..]),Current);resources[key]=color;
   var brushKey="ThemeBrush"+key[10..];var brush=new SolidColorBrush(color);resources[brushKey]=brush;
   foreach(var palette in palettes)if(palette.Contains(key)){palette[key]=color;palette[brushKey]=brush;}
  }
  foreach(var pair in sources)pair.Value.Value=Resolve(pair.Key,Current);
  if(resources!=null)ApplyLogo(resources);
 }
}
