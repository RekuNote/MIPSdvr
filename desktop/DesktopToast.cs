using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace MIPSdvr.Desktop;

sealed class DesktopToast : Window
{
 readonly DispatcherTimer expires=new(){Interval=TimeSpan.FromSeconds(8)};
 readonly CancellationTokenSource artworkRequest=new();readonly Image artwork=new(){Stretch=Stretch.Uniform};readonly Border artworkFrame;
 readonly DesktopNotice notice;bool closed,artworkPending;
 readonly Border dismiss;
 [DllImport("user32.dll",EntryPoint="GetWindowLongPtrW")]static extern IntPtr GetStyle(IntPtr window,int index);
 [DllImport("user32.dll",EntryPoint="SetWindowLongPtrW")]static extern IntPtr SetStyle(IntPtr window,int index,IntPtr value);
 public DesktopToast(DesktopNotice notice,string device,string theme)
 {
  this.notice=notice;Width=440;MinHeight=notice.Completed?0:158;SizeToContent=SizeToContent.Height;WindowStyle=WindowStyle.None;ResizeMode=ResizeMode.NoResize;
  AllowsTransparency=true;Background=Brushes.Transparent;ShowInTaskbar=false;ShowActivated=false;Topmost=true;Focusable=false;
  FontFamily=(FontFamily)Application.Current.FindResource("DesktopFont");Foreground=DesktopTheme.For("#EAF1FC",theme);
  var panel=new StackPanel();
  panel.Children.Add(new TextBlock{Text=notice.Title,FontWeight=FontWeights.Bold,FontSize=15,TextWrapping=TextWrapping.Wrap,Margin=new(0,0,30,0)});
  panel.Children.Add(new TextBlock{Text=notice.Body,FontSize=14,TextWrapping=TextWrapping.Wrap,Margin=new(0,8,0,7)});
  panel.Children.Add(new TextBlock{Text=DesktopNotificationTracker.Clean(device),FontSize=11,Foreground=DesktopTheme.For("#9CB0CB",theme)});
  var layout=new Grid();artworkFrame=new Border{Child=artwork,ClipToBounds=true,CornerRadius=new(6),Visibility=Visibility.Collapsed};
  if(notice.Completed)
  {
   layout.RowDefinitions.Add(new(){Height=GridLength.Auto});layout.RowDefinitions.Add(new(){Height=GridLength.Auto});
   artworkFrame.Height=200;artworkFrame.Margin=new(0,0,0,13);Grid.SetRow(panel,1);
  }
  else
  {
   layout.ColumnDefinitions.Add(new(){Width=new(1,GridUnitType.Star)});layout.ColumnDefinitions.Add(new(){Width=GridLength.Auto});
   artworkFrame.Width=104;artworkFrame.Height=100;artworkFrame.Margin=new(15,0,0,0);artworkFrame.VerticalAlignment=VerticalAlignment.Bottom;Grid.SetColumn(artworkFrame,1);
  }
  layout.Children.Add(panel);layout.Children.Add(artworkFrame);if(notice.Artwork!=null)SetArtwork(notice.Artwork);
  var card=new Border{MinHeight=notice.Completed?0:158,CornerRadius=new(10),BorderThickness=new(1),BorderBrush=DesktopTheme.For("#345775",theme),Padding=new(17,16,17,15),Child=layout};
  card.Background=new LinearGradientBrush(DesktopTheme.Resolve(DesktopTheme.Parse("#0C223B"),theme),DesktopTheme.Resolve(DesktopTheme.Parse("#07182A"),theme),90);
  var outer=new Grid();outer.Children.Add(card);
  dismiss=new Border{Width=32,Height=32,HorizontalAlignment=HorizontalAlignment.Right,VerticalAlignment=VerticalAlignment.Top,Margin=new(8),Background=Brushes.Transparent,Cursor=Cursors.Hand,ToolTip="Dismiss notification",Child=new TextBlock{Text="×",FontSize=23,Foreground=Brushes.White,HorizontalAlignment=HorizontalAlignment.Center,VerticalAlignment=VerticalAlignment.Center}};
  dismiss.MouseLeftButtonUp+=(_,e)=>{e.Handled=true;Close();};Panel.SetZIndex(dismiss,100);outer.Children.Add(dismiss);
  Content=outer;SourceInitialized+=(_,_)=>{var handle=new WindowInteropHelper(this).Handle;SetStyle(handle,-20,new IntPtr(GetStyle(handle,-20).ToInt64()|0x08000080));HwndSource.FromHwnd(handle)?.AddHook(NoActivation);};
  expires.Tick+=(_,_)=>Close();Loaded+=(_,_)=>{if(!artworkPending)expires.Start();};Closed+=(_,_)=>{closed=true;expires.Stop();artworkRequest.Cancel();artworkRequest.Dispose();};
 }
 internal void VerifyDismissOverlay()
 {
  var surface=(FrameworkElement)Content;var bounds=dismiss.TransformToAncestor(surface).TransformBounds(new Rect(dismiss.RenderSize));
  if(Math.Abs(bounds.Right-(surface.ActualWidth-8))>.1||Math.Abs(bounds.Top-8)>.1||bounds.Width!=32||bounds.Height!=32)throw new InvalidDataException("Notification dismiss control is not at the whole-card top-right.");
  DependencyObject? hit=VisualTreeHelper.HitTest(surface,new Point(bounds.X+16,bounds.Y+16))?.VisualHit;
  while(hit!=null&&hit!=dismiss)hit=VisualTreeHelper.GetParent(hit);
  if(hit!=dismiss)throw new InvalidDataException("Notification artwork covered the dismiss hit area.");
  if(!notice.Completed&&artworkFrame.Visibility==Visibility.Visible)
  {
   var image=artworkFrame.TransformToAncestor(surface).TransformBounds(new Rect(artworkFrame.RenderSize));
   if(image.IntersectsWith(bounds)||Math.Abs(image.Bottom-(surface.ActualHeight-16))>.1)throw new InvalidDataException("Started thumbnail overlaps dismiss or is not bottom aligned.");
  }
  dismiss.RaiseEvent(new MouseButtonEventArgs(Mouse.PrimaryDevice,Environment.TickCount,MouseButton.Left){RoutedEvent=UIElement.MouseLeftButtonUpEvent});
  if(!closed)throw new InvalidDataException("Notification dismiss did not close its window.");
 }
 void SetArtwork(ImageSource image){artwork.Source=image;artworkFrame.Visibility=Visibility.Visible;}
 public async Task LoadArtwork(Device? source)
 {
  if(notice.Artwork!=null||source==null||source.IsNative||!source.Paired||string.IsNullOrEmpty(notice.ImageUrl))return;
  artworkPending=true;expires.Stop();
  try
  {
   artworkRequest.CancelAfter(TimeSpan.FromSeconds(22));using var api=new DeviceApi(source);var bytes=await api.Art(notice.ImageUrl,artworkRequest.Token,TimeSpan.FromSeconds(22));
   if(closed)return;using var stream=new MemoryStream(bytes);var image=new BitmapImage();image.BeginInit();image.CacheOption=BitmapCacheOption.OnLoad;image.DecodePixelWidth=notice.Completed?816:224;image.StreamSource=stream;image.EndInit();image.Freeze();SetArtwork(image);
  }
  catch(Exception error)when(error is not OutOfMemoryException){}
  finally{artworkPending=false;if(!closed){expires.Stop();expires.Start();}}
 }
 static IntPtr NoActivation(IntPtr window,int message,IntPtr wParam,IntPtr lParam,ref bool handled)
 {
  if(message==0x21){handled=true;return new IntPtr(3);}return IntPtr.Zero;
 }
}

sealed class DesktopToastStack
{
 readonly List<DesktopToast> windows=[];readonly Window owner;
 public DesktopToastStack(Window owner)=>this.owner=owner;
 public void Show(DesktopNotice notice,string device,string theme,Device? source=null)
 {
  if(windows.Count>=3)windows[0].Close();
  var toast=new DesktopToast(notice,device,theme);windows.Add(toast);toast.Closed+=(_,_)=>{windows.Remove(toast);Arrange();};
  toast.Loaded+=(_,_)=>Arrange();toast.SizeChanged+=(_,_)=>Arrange();toast.Show();Arrange();_=toast.LoadArtwork(source);
 }
 void Arrange()
 {
  if(windows.Count==0)return;
  var handle=new WindowInteropHelper(owner).Handle;var area=System.Windows.Forms.Screen.FromHandle(handle).WorkingArea;
  var transform=PresentationSource.FromVisual(owner)?.CompositionTarget?.TransformFromDevice??Matrix.Identity;
  var bottom=transform.Transform(new Point(area.Right,area.Bottom));double y=bottom.Y-16;
  double available=area.Height*transform.M22-32;
  while(windows.Count>1&&windows.Sum(window=>(window.ActualHeight>0?window.ActualHeight:140)+10)>available)windows[0].Close();
  for(int index=windows.Count-1;index>=0;index--){var window=windows[index];y-=window.ActualHeight>0?window.ActualHeight:130;window.Left=bottom.X-window.Width-16;window.Top=y;y-=10;}
 }
 public void Close(){foreach(var window in windows.ToArray())window.Close();}
}
