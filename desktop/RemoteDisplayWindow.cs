using System.Collections.Concurrent;
using System.Diagnostics;
using System.Net.Http;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace MIPSdvr.Desktop;

/// <summary>Buffered presentation of actual DVR pixels, independent of its television.</summary>
public sealed class RemoteDisplayWindow : Window
{
 readonly Device device;readonly Func<string,Task>? remote;readonly CancellationTokenSource stop=new();
 sealed record ReceivedFrame(RemoteDisplayFrame Frame,double ReceivedAt);
 readonly RemoteDisplayBuffer<ReceivedFrame> buffer=new();
 sealed record DecodedFrame(BitmapSource Pixels,int Generation,double ReceivedAt);
 readonly ConcurrentQueue<ScheduledDisplayFrame<DecodedFrame>> prepared=new();
 readonly Image picture=new(){Stretch=Stretch.Uniform};
 readonly TextBlock status=new(){Text="Connecting to the DVR…",VerticalAlignment=VerticalAlignment.Center,TextWrapping=TextWrapping.Wrap};
 readonly TextBlock rate=new(){Text="30 fps target · 200 ms buffer · display only",VerticalAlignment=VerticalAlignment.Center};
 readonly SemaphoreSlim remoteGate=new(1);RemoteDisplayClient? client;bool started,closed,fullScreen;WindowState previousState;WindowStyle previousStyle;
 long presented;double reportAt,clientDelaySum;volatile string connection="Connecting to the DVR…";volatile bool connected;int generation;
 static double Now=>Stopwatch.GetTimestamp()/(double)Stopwatch.Frequency;
 public RemoteDisplayWindow(Device device,Func<string,Task>? sendRemote=null)
 {
  this.device=device;remote=sendRemote;Style=(Style)Application.Current.FindResource(typeof(Window));
  Title="Remote Display — "+device.DisplayName+" — OpenTiVo Desktop";Width=1120;Height=720;MinWidth=560;MinHeight=360;
  WindowStartupLocation=WindowStartupLocation.CenterOwner;
  var layout=new Grid();layout.RowDefinitions.Add(new(){Height=new(1,GridUnitType.Star)});layout.RowDefinitions.Add(new(){Height=GridLength.Auto});
  var screen=new Border{Background=Brushes.Black,Child=picture};layout.Children.Add(screen);
  var footer=new DockPanel{Margin=new(12,9,12,9),LastChildFill=true};Grid.SetRow(footer,1);
  var full=new Button{Content="Full screen",Margin=new(12,0,0,0),Padding=new(12,6,12,6),ToolTip="F11 · Escape leaves full screen"};full.Click+=(_,_)=>ToggleFullScreen();DockPanel.SetDock(full,Dock.Right);footer.Children.Add(full);
  var text=new StackPanel();text.Children.Add(status);rate.FontSize=12;rate.Opacity=.7;rate.Margin=new(0,4,0,0);text.Children.Add(rate);footer.Children.Add(text);layout.Children.Add(footer);Content=layout;
  Loaded+=(_,_)=>Start();Closed+=(_,_)=>Stop();PreviewKeyDown+=RemoteKeyDown;
 }
 void Start()
 {
  if(started)return;started=true;reportAt=Now;CompositionTarget.Rendering+=Render;
  _=Task.Run(Receive);_=Task.Run(Decode);
 }
 async Task Receive()
 {
  try
  {
   while(!stop.IsCancellationRequested)
   {
    Interlocked.Increment(ref generation);buffer.Reset();while(prepared.TryDequeue(out _)){};connected=false;connection="Connecting to the DVR…";
    try
    {
     using var capture=new RemoteDisplayClient(device);client=capture;
     await capture.Run(frame=>{buffer.Add(new(frame,Now),frame.Jpeg.Length);connected=true;connection="Buffering display…";},stop.Token);
    }
    catch(PairingRequiredException error){connection=error.Message;return;}
    catch(Exception error)when(error is HttpRequestException or IOException or OperationCanceledException or ObjectDisposedException)
    {if(stop.IsCancellationRequested)return;connection=error is HttpRequestException?error.Message:"Display connection interrupted — reconnecting…";}
    finally{client=null;connected=false;Interlocked.Increment(ref generation);buffer.Reset();while(prepared.TryDequeue(out _)){};}
    await Task.Delay(TimeSpan.FromSeconds(3),stop.Token);
   }
  }
  catch(OperationCanceledException){}
 }
 async Task Decode()
 {
  try
  {
   while(!stop.IsCancellationRequested)
   {
    int current=Volatile.Read(ref generation);
    if(prepared.Count<2&&buffer.TryTake(Now+1d/RemoteDisplayBuffer<ReceivedFrame>.FrameRate,out var frame))
    {
     try
     {
      using var encoded=new MemoryStream(frame!.Value.Frame.Jpeg,false);var bitmap=new BitmapImage();bitmap.BeginInit();bitmap.CacheOption=BitmapCacheOption.OnLoad;bitmap.StreamSource=encoded;bitmap.EndInit();
      if(bitmap.PixelWidth is<1 or>1280||bitmap.PixelHeight is<1 or>720)throw new InvalidDataException("Unsupported display image size.");
      bitmap.Freeze();if(current==Volatile.Read(ref generation))prepared.Enqueue(new(new(bitmap,current,frame.Value.ReceivedAt),frame.Due));
     }
     catch(Exception error)when(error is NotSupportedException or FileFormatException or InvalidDataException or ArgumentException)
     {connection="The DVR returned an unreadable display frame.";}
    }
    else await Task.Delay(3,stop.Token);
   }
  }
  catch(OperationCanceledException){}
 }
 void Render(object? sender,EventArgs e)
 {
  if(closed)return;double now=Now;DecodedFrame? newest=null;
  while(prepared.TryPeek(out var frame)&&frame.Due<=now){if(prepared.TryDequeue(out var ready)&&ready.Value.Generation==Volatile.Read(ref generation))newest=ready.Value;}
  if(newest!=null){picture.Source=newest.Pixels;presented++;clientDelaySum+=Math.Max(0,now-newest.ReceivedAt);status.Text="Showing "+device.DisplayName;}
  else if(buffer.Buffering&&prepared.IsEmpty)status.Text=connection;
  if(now-reportAt>=2)
  {
   double fps=presented/(now-reportAt);rate.Text=(connected&&presented>0?$"{fps:0.#} fps displayed · {clientDelaySum*1000/presented:0} ms client buffer · ":"30 fps target · 200 ms buffer · ")+"display only";
   presented=0;clientDelaySum=0;reportAt=now;
  }
 }
 void Stop()
 {
  if(closed)return;closed=true;CompositionTarget.Rendering-=Render;stop.Cancel();client?.Dispose();buffer.Reset();while(prepared.TryDequeue(out _)){};picture.Source=null;
 }
 void ToggleFullScreen()
 {
  if(!fullScreen){previousState=WindowState;previousStyle=WindowStyle;WindowStyle=WindowStyle.None;WindowState=WindowState.Maximized;fullScreen=true;}
  else{WindowStyle=previousStyle;WindowState=previousState;fullScreen=false;}
 }
 async void RemoteKeyDown(object sender,KeyEventArgs e)
 {
  if(e.Key==Key.F11){e.Handled=true;ToggleFullScreen();return;}
  if(e.Key==Key.Escape&&fullScreen){e.Handled=true;ToggleFullScreen();return;}
  if(remote==null||Keyboard.Modifiers!=ModifierKeys.None)return;
  string? key=e.Key switch{Key.Up=>"UP",Key.Down=>"DOWN",Key.Left=>"LEFT",Key.Right=>"RIGHT",Key.Enter=>"SELECT",Key.Escape=>"EXIT",Key.T=>"TIVO",Key.M=>"NOWSHOWING",Key.G=>"GUIDE",Key.I=>"INFO",Key.L=>"LIVETV",Key.P=>"PLAY",Key.Space=>"PAUSE",Key.X=>"FPSTOP",Key.F=>"FORWARD",Key.V=>"REVERSE",Key.S=>"REPLAY",Key.N=>"ADVANCE",Key.PageUp=>"CHANNELUP",Key.PageDown=>"CHANNELDOWN",_=>null};
  if(e.Key>=Key.D0&&e.Key<=Key.D9)key="NUM"+(e.Key-Key.D0);if(e.Key>=Key.NumPad0&&e.Key<=Key.NumPad9)key="NUM"+(e.Key-Key.NumPad0);
  if(key==null)return;e.Handled=true;if(!await remoteGate.WaitAsync(0))return;
  try{if(!closed)await remote(key);}
  catch(Exception error)when(error is IOException or HttpRequestException or OperationCanceledException){if(!closed)status.Text="Remote command could not be sent. Check the DVR connection.";}
  finally{remoteGate.Release();}
 }
}
