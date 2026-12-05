using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace MIPSdvr.Desktop;

/// <summary>A one-item, random-path loopback proxy keeps the device bearer out of player URLs.</summary>
public sealed class PlaybackProxy : IAsyncDisposable
{
 readonly TcpListener listener=new(IPAddress.Loopback,0);readonly CancellationTokenSource stop=new();readonly HttpClient http;readonly Uri source;readonly SemaphoreSlim clients=new(4);readonly string path="/"+Convert.ToHexString(RandomNumberGenerator.GetBytes(24))+"/video.mp4";
 int disposed;public Uri Url{get;}
 public PlaybackProxy(Device device,string stream)
 {
  using var validate=new DeviceApi(device);source=validate.Resolve(stream);http=new HttpClient(new HttpClientHandler{AllowAutoRedirect=false,UseProxy=false}){Timeout=Timeout.InfiniteTimeSpan};http.DefaultRequestHeaders.Authorization=new("Bearer",device.Token);listener.Start();Url=new($"http://127.0.0.1:{((IPEndPoint)listener.LocalEndpoint).Port}{path}");_=Accept();
 }
 async Task Accept(){try{while(!stop.IsCancellationRequested){var tcp=await listener.AcceptTcpClientAsync(stop.Token);if(!await clients.WaitAsync(0,stop.Token)){tcp.Dispose();continue;}_=Serve(tcp);}}catch(OperationCanceledException){}catch(SocketException){}catch(ObjectDisposedException){}}
 async Task Serve(TcpClient client)
 {
  using(client)try
  {
   await using var stream=client.GetStream();using var reader=new StreamReader(stream,Encoding.ASCII,false,1024,true);using var timeout=CancellationTokenSource.CreateLinkedTokenSource(stop.Token);timeout.CancelAfter(TimeSpan.FromSeconds(20));var first=await reader.ReadLineAsync(timeout.Token);if(first==null)return;var parts=first.Split(' ');if(parts.Length!=3||parts[1]!=path||parts[0] is not("GET" or "HEAD")){await Write(stream,"HTTP/1.1 404 Not Found\r\nConnection: close\r\nContent-Length: 0\r\n\r\n",stop.Token);return;}
   string? range=null;int bytes=first.Length;for(int n=0;n<64;n++){var line=await reader.ReadLineAsync(timeout.Token);if(string.IsNullOrEmpty(line))break;bytes+=line.Length;if(bytes>8192)return;if(line.StartsWith("Range:",StringComparison.OrdinalIgnoreCase)){var value=line[6..].Trim();if(Regex.IsMatch(value,@"^bytes=\d*-\d*$")&&value.Length<100)range=value;}}
   using var request=new HttpRequestMessage(parts[0]=="HEAD"?HttpMethod.Head:HttpMethod.Get,source);if(range!=null)request.Headers.Range=RangeHeaderValue.Parse(range);using var response=await http.SendAsync(request,HttpCompletionOption.ResponseHeadersRead,stop.Token);
   var header=new StringBuilder($"HTTP/1.1 {(int)response.StatusCode} {response.ReasonPhrase}\r\nConnection: close\r\n");foreach(var name in new[]{"Content-Type","Content-Length","Content-Range","Accept-Ranges"}){if(response.Content.Headers.TryGetValues(name,out var values)||response.Headers.TryGetValues(name,out values))header.Append(name).Append(": ").Append(string.Join(", ",values).Replace("\r","").Replace("\n","")).Append("\r\n");}header.Append("\r\n");await Write(stream,header.ToString(),stop.Token);if(parts[0]!="HEAD")await response.Content.CopyToAsync(stream,stop.Token);
  }
  catch(Exception e)when(e is IOException or HttpRequestException or OperationCanceledException or SocketException or ObjectDisposedException){}
  finally{clients.Release();}
 }
 static Task Write(Stream stream,string value,CancellationToken token)=>stream.WriteAsync(Encoding.ASCII.GetBytes(value),token).AsTask();
 public ValueTask DisposeAsync(){if(Interlocked.Exchange(ref disposed,1)!=0)return ValueTask.CompletedTask;stop.Cancel();listener.Stop();http.Dispose();stop.Dispose();return ValueTask.CompletedTask;}
}

public sealed class PlayerWindow : Window
{
 readonly MediaElement media=new(){LoadedBehavior=MediaState.Manual,UnloadedBehavior=MediaState.Manual,Stretch=Stretch.Uniform};readonly Slider seek=new(){Minimum=0,IsEnabled=false,Margin=new(12,0,12,0),VerticalAlignment=VerticalAlignment.Center};readonly TextBlock clock=new(){Text="0:00",VerticalAlignment=VerticalAlignment.Center};readonly TextBlock status=new(){Text="Opening stream…",TextWrapping=TextWrapping.Wrap,Margin=new(12,6,12,9),FontSize=12};readonly DispatcherTimer timer=new(){Interval=TimeSpan.FromMilliseconds(350)};readonly PlaybackProxy? proxy;bool playing=true,seeking;
 PlayerWindow(MediaItem item,PlaybackProxy? proxy,Uri? localSource=null,bool preview=false)
 {
  Style=(Style)Application.Current.FindResource(typeof(Window));this.proxy=proxy;if(preview)status.Text="Player controls preview · no stream is open.";Title=item.Title+" — OpenTiVo Desktop";Width=960;Height=620;MinWidth=600;MinHeight=400;WindowStartupLocation=WindowStartupLocation.CenterOwner;var grid=new Grid();grid.RowDefinitions.Add(new(){Height=new(1,GridUnitType.Star)});grid.RowDefinitions.Add(new(){Height=GridLength.Auto});grid.RowDefinitions.Add(new(){Height=GridLength.Auto});var video=new Border{Background=Brushes.Black,Child=media};grid.Children.Add(video);
  var controls=new DockPanel{Margin=new(12,10,12,2)};Grid.SetRow(controls,1);var play=new Button{Content="Play",MinWidth=75,Margin=new(0,0,7,0)};play.Click+=(_,_)=>{media.Play();playing=true;};DockPanel.SetDock(play,Dock.Left);controls.Children.Add(play);var pause=new Button{Content="Pause",MinWidth=75};pause.Click+=(_,_)=>{media.Pause();playing=false;};DockPanel.SetDock(pause,Dock.Left);controls.Children.Add(pause);DockPanel.SetDock(clock,Dock.Right);controls.Children.Add(clock);controls.Children.Add(seek);grid.Children.Add(controls);Grid.SetRow(status,2);grid.Children.Add(status);Content=grid;
  ToolTipService.SetShowOnDisabled(seek,true);seek.ToolTip="Play a transferred recording or local file to seek through it.";
  media.MediaOpened+=(_,_)=>{status.Text=item.Title;if(media.NaturalDuration.HasTimeSpan){seek.Maximum=media.NaturalDuration.TimeSpan.TotalSeconds;seek.IsEnabled=true;seek.ToolTip="Seek through this recording";}media.Play();};media.MediaFailed+=(_,e)=>{playing=false;status.Text="Windows could not play this stream with its installed codecs. You can transfer the recording from Now Playing instead.";};media.MediaEnded+=(_,_)=>{playing=false;status.Text="Playback finished.";};
  seek.PreviewMouseLeftButtonDown+=(_,_)=>seeking=true;seek.PreviewMouseLeftButtonUp+=(_,_)=>{if(seek.IsEnabled)media.Position=TimeSpan.FromSeconds(seek.Value);seeking=false;};
  seek.LostMouseCapture+=(_,_)=>seeking=false;
  timer.Tick+=(_,_)=>{if(!seeking&&seek.IsEnabled)seek.Value=media.Position.TotalSeconds;var duration=media.NaturalDuration.HasTimeSpan?media.NaturalDuration.TimeSpan:item.DurationSeconds>0?TimeSpan.FromSeconds(item.DurationSeconds):TimeSpan.Zero;clock.Text=Format(media.Position)+(duration>TimeSpan.Zero?" / "+Format(duration):"");};
  Loaded+=(_,_)=>{if(preview){status.Text="Player controls preview · no stream is open.";return;}media.Source=localSource??proxy!.Url;media.Play();timer.Start();};Closed+=async(_,_)=>{timer.Stop();media.Stop();media.Source=null;if(proxy!=null)await proxy.DisposeAsync();};PreviewKeyDown+=(_,e)=>{if(e.Key==Key.Space){if(playing)media.Pause();else media.Play();playing=!playing;e.Handled=true;}else if(e.Key==Key.Escape)Close();else if(seek.IsEnabled&&e.Key is Key.Left or Key.Right){var delta=e.Key==Key.Right?10:-10;media.Position=TimeSpan.FromSeconds(Math.Clamp(media.Position.TotalSeconds+delta,0,seek.Maximum));e.Handled=true;}};
 }
 internal static PlayerWindow CreateLayoutPreview()=>new(new(){Title="Player controls preview"},null,preview:true);
 public static PlayerWindow CreateLocal(string file){if(!File.Exists(file))throw new FileNotFoundException("The media file no longer exists.");return new PlayerWindow(new(){Title=Path.GetFileNameWithoutExtension(file)},null,new Uri(file));}
 static string Format(TimeSpan time)=>time.TotalHours>=1?$"{(int)time.TotalHours}:{time.Minutes:00}:{time.Seconds:00}":$"{time.Minutes}:{time.Seconds:00}";
 public static Task<PlayerWindow> Create(Device device,MediaItem item,CancellationToken token){token.ThrowIfCancellationRequested();if(item.StreamUrl is not{Length:>0})throw new InvalidOperationException("This item has no playable stream.");return Task.FromResult(new PlayerWindow(item,new PlaybackProxy(device,item.StreamUrl)));}
}
