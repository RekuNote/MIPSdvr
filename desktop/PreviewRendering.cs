using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 // Render this window's real controls and packaged resources without showing a window.
 public void RenderPreviews(string directory)
 {
  if(!preview)throw new InvalidOperationException("Preview rendering requires fixture mode.");
  Directory.CreateDirectory(directory);LoadPreview();var surface=(FrameworkElement)Content;
  var face=new Typeface((FontFamily)FindResource("DesktopFont"),FontStyles.Normal,FontWeights.Normal,FontStretches.Normal);
  if(!face.TryGetGlyphTypeface(out var glyph))throw new InvalidDataException("The Desktop UI font did not resolve.");
  File.WriteAllText(Path.Combine(directory,"render-report.txt"),"Real WPF content rendered offscreen at 1240x800. Preview fixture data only; no device commands. Native OS caption is outside these content snapshots.\nFont: "+glyph.FontUri+"\n");
  void Layout(){surface.DataContext=this;surface.Measure(new Size(1240,800));surface.Arrange(new Rect(0,0,1240,800));surface.UpdateLayout();Dispatcher.Invoke(()=>{},System.Windows.Threading.DispatcherPriority.ContextIdle);surface.UpdateLayout();}
  foreach(var page in new[]{"Now","Guide","Details","Remote","Manage","Messages","Music","Apps","AppAbout","Torrents"})
  {
   if(page=="AppAbout"){SetView("Apps");PreviewAppAbout();}
   else if(page=="Details"){SetView("Now");RenderPreview();detailsOrigin="Now";SetView("Details");}
   else{SetView(page);RenderPreview();}
   Layout();if(page=="Guide"){RenderGuide(guideChannels);Layout();}
   void CheckIcons(DependencyObject parent){if(parent is SvgIcon icon&&icon.Source==null)throw new InvalidDataException("An SVG icon did not render: "+icon.Icon);for(int i=0;i<VisualTreeHelper.GetChildrenCount(parent);i++)CheckIcons(VisualTreeHelper.GetChild(parent,i));}
   CheckIcons(surface);
   var image=new RenderTargetBitmap(1240,800,96,96,PixelFormats.Pbgra32);image.Render(surface);
   var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(image));using var stream=File.Create(Path.Combine(directory,page.ToLowerInvariant()+".png"));encoder.Save(stream);
   if(page=="Torrents")foreach(var tab in new[]{"In progress","Finished"})
   {
    torrentsPage.RenderPreviewTab(tab);Layout();var torrentImage=new RenderTargetBitmap(1240,800,96,96,PixelFormats.Pbgra32);torrentImage.Render(surface);var torrentEncoder=new PngBitmapEncoder();torrentEncoder.Frames.Add(BitmapFrame.Create(torrentImage));using var torrentStream=File.Create(Path.Combine(directory,"torrents-"+tab.ToLowerInvariant().Replace(' ','-')+".png"));torrentEncoder.Save(torrentStream);
   }
  }
  void Dialog(Window window,string name,int width,int height)
  {
   var content=(FrameworkElement)window.Content;window.Content=null;var border=new System.Windows.Controls.Border{Background=window.Background,Child=content};border.Measure(new Size(width,height));border.Arrange(new Rect(0,0,width,height));border.UpdateLayout();Dispatcher.Invoke(()=>{},System.Windows.Threading.DispatcherPriority.ContextIdle);border.UpdateLayout();var image=new RenderTargetBitmap(width,height,96,96,PixelFormats.Pbgra32);image.Render(border);var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(image));using var output=File.Create(Path.Combine(directory,name+".png"));encoder.Save(output);
  }
  Dialog(new InputDialog("Add a device","OpenTiVo IP address or host name",false,"192.0.2.10"),"input-dialog",450,230);
  Dialog(ApkConfirmation(System.Text.Json.JsonSerializer.SerializeToElement(new{name="Example TV",package="com.example.tv",version="1.2.3",can_install=true,message="Compatible with the selected Android runtime."}),new Device{Name="Living Room DVR"}),"apk-confirmation",550,360);
  Dialog(PlayerWindow.CreateLayoutPreview(),"player",960,580);
 }
}
