using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Xml.Linq;

namespace MIPSdvr.Desktop;
/// <summary>Render the app's small, trusted SVG path assets as native WPF vectors.</summary>
public sealed class SvgIcon : Image
{
 public static readonly DependencyProperty IconProperty=DependencyProperty.Register(nameof(Icon),typeof(string),typeof(SvgIcon),new PropertyMetadata("",Reload));
 public static readonly DependencyProperty TintProperty=DependencyProperty.Register(nameof(Tint),typeof(Brush),typeof(SvgIcon),new PropertyMetadata(Brushes.White,Reload));
 public string Icon{get=>(string)GetValue(IconProperty);set=>SetValue(IconProperty,value);}public Brush Tint{get=>(Brush)GetValue(TintProperty);set=>SetValue(TintProperty,value);}
 public SvgIcon(){Width=18;Height=18;Stretch=Stretch.Uniform;SnapsToDevicePixels=true;}
 static void Reload(DependencyObject o,DependencyPropertyChangedEventArgs e)=>((SvgIcon)o).Load();
 void Load(){if(!System.Text.RegularExpressions.Regex.IsMatch(Icon,"^[a-z-]+$"))return;try{var resource=Application.GetResourceStream(new Uri("pack://application:,,,/assets/icons/"+Icon+".svg"));if(resource==null)return;using var stream=resource.Stream;var root=XDocument.Load(stream).Root!;var group=new DrawingGroup();group.Children.Add(new GeometryDrawing(Brushes.Transparent,null,new RectangleGeometry(new Rect(0,0,24,24))));var thickness=Number(root,"stroke-width",1.7);var pen=new Pen(Tint,thickness){StartLineCap=PenLineCap.Round,EndLineCap=PenLineCap.Round,LineJoin=PenLineJoin.Round};foreach(var el in root.Elements()){Geometry? geometry=el.Name.LocalName switch{"path"=>Geometry.Parse((string?)el.Attribute("d")??""),"rect"=>new RectangleGeometry(new Rect(Number(el,"x"),Number(el,"y"),Number(el,"width"),Number(el,"height")),Number(el,"rx"),Number(el,"rx")),"circle"=>new EllipseGeometry(new Point(Number(el,"cx"),Number(el,"cy")),Number(el,"r"),Number(el,"r")),"line"=>new LineGeometry(new Point(Number(el,"x1"),Number(el,"y1")),new Point(Number(el,"x2"),Number(el,"y2"))),_=>null};if(geometry==null)continue;var fill=(string?)el.Attribute("fill")??(string?)root.Attribute("fill")??"none";group.Children.Add(new GeometryDrawing(fill=="none"?null:Tint,pen,geometry));}if(Tint.IsFrozen&&group.CanFreeze)group.Freeze();Source=new DrawingImage(group);}catch(Exception e)when(e is IOException or FormatException or System.Xml.XmlException){}}
 static double Number(XElement e,string name,double fallback=0)=>double.TryParse((string?)e.Attribute(name),NumberStyles.Float,CultureInfo.InvariantCulture,out var result)?result:fallback;
}
