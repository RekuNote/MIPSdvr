using System.Text.Json;
using System.Windows;
using System.Windows.Threading;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 readonly Dictionary<string,DesktopNotificationTracker> notificationTrackers=[];
 readonly Dictionary<string,string> notificationThemes=[];
 DesktopToastStack? notificationWindows;DispatcherTimer? notificationPoll;bool notificationLoading;
 string notificationSource="";
 void InitializeDesktopNotifications()
 {
  NotificationsToggle.IsChecked=settings.NotificationsEnabled;notificationWindows=new(this);
  torrentsPage.DownloadStarted+=(item,target)=>ShowDesktopNotice(new("download-start",item.Id.Length>0?item.Id:item.Key,"Download started",item.Title,item.ArtUrl),target.DisplayName,null,target);
  if(preview)return;
  notificationPoll=new DispatcherTimer{Interval=TimeSpan.FromSeconds(15)};
  notificationPoll.Tick+=async(_,_)=>await RefreshDesktopStatus();Loaded+=async(_,_)=>{notificationPoll.Start();await RefreshDesktopStatus();};
  Closed+=(_,_)=>{notificationPoll.Stop();notificationWindows.Close();};
 }
 async Task RefreshDesktopStatus()
 {
  var target=device;if(preview||target==null||target.IsNative||!target.Paired||notificationLoading)return;
  if(notificationSource!=target.Id)
  {
   notificationSource=target.Id;DesktopTheme.Apply("blue");
   if(notificationTrackers.TryGetValue(target.Id,out var previous))previous.Reconnect();
  }
  if(!notificationTrackers.TryGetValue(target.Id,out var tracker))notificationTrackers[target.Id]=tracker=new();
  notificationLoading=true;
  using var deadline=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);deadline.CancelAfter(TimeSpan.FromSeconds(12));
  try
  {
   using var api=new DeviceApi(target);var state=await api.Get("v1/status",deadline.Token);
   if(device!=target)return;string theme=DesktopTheme.Normalize(J.S(state,"ui_theme"));notificationThemes[target.Id]=theme;DesktopTheme.Apply(theme);
   if(!settings.NotificationsEnabled){tracker.Reconnect();return;}
   if(tracker.Battery(J.P(state,"battery")) is DesktopNotice battery)ShowDesktopNotice(battery,target.DisplayName,theme,target);
   foreach(var notice in tracker.Recordings(J.P(state,"recordings")))ShowDesktopNotice(notice,target.DisplayName,theme,target);
   if(target.Supports("torrents"))
   {
    var status=await api.Get("v1/torrents/status",deadline.Token);if(device!=target)return;
    if(J.P(status,"enabled").ValueKind==JsonValueKind.True&&J.P(status,"ready").ValueKind==JsonValueKind.True)
    {
     var finished=await api.Get("v1/torrents/finished",deadline.Token);if(device!=target)return;
     foreach(var notice in tracker.Torrents(finished))ShowDesktopNotice(notice,target.DisplayName,theme,target);
    }
   }
  }
  catch(Exception error)when(error is not OutOfMemoryException){tracker.Reconnect();}
  finally{notificationLoading=false;}
 }
 void ShowDesktopNotice(DesktopNotice notice,string source,string? theme=null,Device? origin=null)
 {
  if(preview||!settings.NotificationsEnabled)return;
  if(origin==device&&notice.Kind!="recording-start"&&string.IsNullOrEmpty(notice.ArtUrl))
  {
   var matches=items.Where(item=>item.Title==notice.Body||item.Episode==notice.Body).Where(item=>!string.IsNullOrEmpty(item.ArtUrl)).ToArray();
   if(matches.Length==1)notice=notice with{ArtUrl=matches[0].ArtUrl,Artwork=HeroItem?.Id==matches[0].Id?HeroArt.Source:null};
  }
  if(theme==null&&origin!=null&&notificationThemes.TryGetValue(origin.Id,out var rememberedTheme))theme=rememberedTheme;
  notificationWindows?.Show(notice with{Body=DesktopNotificationTracker.Clean(notice.Body)},source,DesktopTheme.Normalize(theme??DesktopTheme.Current),origin);
 }
 void NotificationsClick(object sender,RoutedEventArgs e)
 {
  if(preview){NotificationsToggle.IsChecked=settings.NotificationsEnabled;return;}
  bool before=settings.NotificationsEnabled;
  try{settings.NotificationsEnabled=NotificationsToggle.IsChecked==true;settings.Save();foreach(var tracker in notificationTrackers.Values)tracker.Reconnect();if(!settings.NotificationsEnabled)notificationWindows?.Close();}
  catch(Exception error)when(error is IOException or UnauthorizedAccessException){settings.NotificationsEnabled=before;NotificationsToggle.IsChecked=before;Error(error);}
 }
 public void RenderThemePreviews(string directory)
 {
  if(!preview)throw new InvalidOperationException();Directory.CreateDirectory(directory);LoadPreview();
  var sourceLogo=(ImageSource)FindResource("DesktopLogo");
  void Render(FrameworkElement surface,string file,int width,int height)
  {
   surface.Measure(new Size(width,height));surface.Arrange(new Rect(0,0,width,height));surface.UpdateLayout();Dispatcher.Invoke(()=>{},DispatcherPriority.ContextIdle);surface.UpdateLayout();
   var image=new RenderTargetBitmap(width,height,96,96,PixelFormats.Pbgra32);image.Render(surface);var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(image));using var stream=File.Create(Path.Combine(directory,file));encoder.Save(stream);
  }
  foreach(var theme in new[]{"blue","wine_red"})
  {
   foreach(var page in new[]{"Manage","Guide"}){SetView(page);RenderPreview();DesktopTheme.Apply(theme);Render((FrameworkElement)Content,theme+"-"+page.ToLowerInvariant()+".png",1240,800);}
   var drawing=new DrawingVisual();using(var context=drawing.RenderOpen())
   {
    context.DrawRectangle(new LinearGradientBrush(Colors.DarkSlateBlue,Colors.SteelBlue,30),null,new Rect(0,0,320,240));
    context.DrawEllipse(new SolidColorBrush(Color.FromRgb(221,161,74)),null,new Point(238,70),45,45);
    context.DrawText(new FormattedText("PROGRAMME\nPREVIEW",System.Globalization.CultureInfo.InvariantCulture,FlowDirection.LeftToRight,new Typeface(FontFamily,FontStyles.Normal,FontWeights.Bold,FontStretches.Normal),25,Brushes.White,1),new Point(23,145));
   }
   var sample=new RenderTargetBitmap(320,240,96,96,PixelFormats.Pbgra32);sample.Render(drawing);sample.Freeze();
   foreach(var kind in new[]{"recording-saved","recording-start","download-start","download-finished"})
   {
    var toast=new DesktopToast(new(kind,"fixture",kind is "recording-saved"?"Recording saved":kind is "recording-start"?"Recording started":kind is "download-start"?"Download started":"Download finished","A programme with a longer title — Season 3, Episode 16"){Artwork=sample},"Living Room",theme);
    var content=(FrameworkElement)toast.Content;content.Measure(new Size(440,double.PositiveInfinity));
    Render(content,theme+"-toast-"+kind+".png",440,(int)Math.Ceiling(content.DesiredSize.Height));toast.VerifyDismissOverlay();toast.Content=null;
   }
  }
  var warmLogo=(ImageSource)FindResource("DesktopLogo");
  if(sourceLogo.Width!=warmLogo.Width||sourceLogo.Height!=warmLogo.Height)throw new InvalidDataException("Wine logo dimensions changed.");
  DesktopTheme.Apply("blue");if(!ReferenceEquals(sourceLogo,FindResource("DesktopLogo")))throw new InvalidDataException("The original Blue logo was not restored.");
 }
}
