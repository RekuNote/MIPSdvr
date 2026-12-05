using System.Globalization;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.RegularExpressions;

namespace MIPSdvr.Desktop;

public sealed record RemoteDisplayFrame(long Sequence,double? CapturedAt,byte[] Jpeg);
public sealed record ScheduledDisplayFrame<T>(T Value,double Due);

/// <summary>A short, bounded reserve absorbs LAN jitter while keeping controls responsive.</summary>
public sealed class RemoteDisplayBuffer<T>
{
 public const int FrameRate=30,DefaultPrebufferFrames=6,DefaultMaximumFrames=8;
 public const long MaximumBytes=64L*1024*1024;
 readonly int prebufferFrames,maximumFrames;
 readonly Queue<(T Value,int Bytes)> frames=new();readonly object gate=new();long bytes,dropped;bool playing;double next;
 public RemoteDisplayBuffer(int prebufferFrames=DefaultPrebufferFrames,int maximumFrames=DefaultMaximumFrames)
 {
  if(prebufferFrames<1||maximumFrames<prebufferFrames||maximumFrames>60)throw new ArgumentOutOfRangeException(nameof(prebufferFrames),"Display buffer must contain between one and sixty frames, with its reserve inside its maximum.");
  this.prebufferFrames=prebufferFrames;this.maximumFrames=maximumFrames;
 }
 public int Count{get{lock(gate)return frames.Count;}}
 public bool Buffering{get{lock(gate)return !playing;}}
 public long Dropped{get{lock(gate)return dropped;}}
 public long Bytes{get{lock(gate)return bytes;}}
 public void Reset(){lock(gate){frames.Clear();bytes=0;playing=false;next=0;}}
 public void Add(T value,int size)
 {
  if(size<=0||size>MaximumBytes)throw new InvalidDataException("Remote display frame is too large.");
  lock(gate){frames.Enqueue((value,size));bytes+=size;while(frames.Count>maximumFrames||bytes>MaximumBytes){Drop();dropped++;}}
 }
 void Drop(){bytes-=frames.Dequeue().Bytes;}
 public bool TryTake(double now,out ScheduledDisplayFrame<T>? frame)
 {
  frame=null;if(!double.IsFinite(now))throw new ArgumentOutOfRangeException(nameof(now));
  lock(gate)
  {
   if(!playing)
   {
    if(frames.Count<prebufferFrames)return false;
    // A startup/reconnect burst must not make the first picture needlessly old.
    while(frames.Count>prebufferFrames){Drop();dropped++;}
    playing=true;next=now;
   }
   if(now+1e-7<next)return false;
   if(frames.Count==0){playing=false;return false;}
   // A delayed consumer catches up to the clock instead of displaying a burst.
   long late=(long)Math.Floor(Math.Max(0,(now-next)*FrameRate)+1e-6);
   int skip=(int)Math.Min(late,frames.Count-1);
   for(int i=0;i<skip;i++){Drop();dropped++;}
   var value=frames.Dequeue();bytes-=value.Bytes;
   double due=next+late/((double)FrameRate);next=due+1d/FrameRate;
   frame=new(value.Value,due);return true;
  }
 }
}

/// <summary>A bounded multipart reader; framing never scans arbitrary pixel data.</summary>
public sealed class RemoteDisplayReader
{
 public const int MaximumJpegBytes=2*1024*1024;
 readonly Stream stream;readonly string marker;readonly byte[] storage=new byte[32*1024];int offset,length;long previous=-1;
 public RemoteDisplayReader(Stream stream,string boundary)
 {
  if(!Regex.IsMatch(boundary,@"^[A-Za-z0-9_-]{1,70}$",RegexOptions.CultureInvariant))throw new InvalidDataException("Invalid display stream boundary.");
  this.stream=stream;marker="--"+boundary;
 }
 async ValueTask<int> Byte(CancellationToken token)
 {
  if(offset==length){length=await stream.ReadAsync(storage,token);offset=0;if(length==0)return -1;}
  return storage[offset++];
 }
 async Task<string> Line(CancellationToken token)
 {
  var line=new StringBuilder();
  while(true)
  {
   int value=await Byte(token);if(value<0)throw new EndOfStreamException("Remote display ended.");
   if(value=='\r'){if(await Byte(token)!='\n')throw new InvalidDataException("Invalid display stream headers.");return line.ToString();}
   if(value<' '||value>126||line.Length>=1024)throw new InvalidDataException("Invalid display stream headers.");
   line.Append((char)value);
  }
 }
 async Task Fill(byte[] target,CancellationToken token)
 {
  int at=0;
  while(at<target.Length)
  {
   if(offset<length){int take=Math.Min(length-offset,target.Length-at);Buffer.BlockCopy(storage,offset,target,at,take);offset+=take;at+=take;}
   else{int read=await stream.ReadAsync(target.AsMemory(at),token);if(read==0)throw new EndOfStreamException("Remote display ended during a frame.");at+=read;}
  }
 }
 public async Task<RemoteDisplayFrame> Read(CancellationToken token)
 {
  token.ThrowIfCancellationRequested();
  string boundary=await Line(token);if(boundary.Length==0)boundary=await Line(token);
  if(boundary!=marker)throw new InvalidDataException("Invalid display stream boundary.");
  var headers=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);int total=boundary.Length;
  for(int count=0;;count++)
  {
   string line=await Line(token);total+=line.Length+2;if(total>8192||count>24)throw new InvalidDataException("Display stream headers are too large.");
   if(line.Length==0)break;int split=line.IndexOf(':');
   if(split<=0||!headers.TryAdd(line[..split],line[(split+1)..].Trim()))throw new InvalidDataException("Invalid display stream headers.");
  }
  if(!headers.TryGetValue("Content-Type",out string? mime)||!mime.Equals("image/jpeg",StringComparison.OrdinalIgnoreCase)||
     !headers.TryGetValue("Content-Length",out string? value)||!int.TryParse(value,NumberStyles.None,CultureInfo.InvariantCulture,out int size)||size<12||size>MaximumJpegBytes)
   throw new InvalidDataException("Invalid display frame size or format.");
  if(!headers.TryGetValue("X-Frame-Sequence",out value)||!long.TryParse(value,NumberStyles.None,CultureInfo.InvariantCulture,out long sequence)||sequence<=previous)
   throw new InvalidDataException("Display frames are out of sequence.");
  double? captured=null;
  if(headers.TryGetValue("X-Frame-Monotonic",out value))
  {
   if(!double.TryParse(value,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out double stamp)||!double.IsFinite(stamp)||stamp<0)
    throw new InvalidDataException("Invalid display frame clock.");
   captured=stamp;
  }
  var jpeg=new byte[size];await Fill(jpeg,token);
  if(await Byte(token)!='\r'||await Byte(token)!='\n')throw new InvalidDataException("Invalid display frame ending.");
  ValidateJpeg(jpeg);previous=sequence;return new(sequence,captured,jpeg);
 }
 public static (int Width,int Height) ValidateJpeg(ReadOnlySpan<byte> jpeg)
 {
  if(jpeg.Length<12||jpeg.Length>MaximumJpegBytes||jpeg[0]!=255||jpeg[1]!=216||jpeg[^2]!=255||jpeg[^1]!=217)
   throw new InvalidDataException("Invalid remote display image.");
  int at=2;
  while(at<jpeg.Length-2)
  {
   if(jpeg[at++]!=255)throw new InvalidDataException("Invalid remote display image.");
   while(at<jpeg.Length&&jpeg[at]==255)at++;
   if(at>=jpeg.Length)break;int marker=jpeg[at++];
   if(marker==0||marker==216||marker==217||marker==218)break;
   if(marker==1||marker is>=208 and<=215)continue;
   if(at+2>jpeg.Length)break;int size=jpeg[at]*256+jpeg[at+1];
   if(size<2||at+size>jpeg.Length)break;
   if(marker is>=192 and<=207&&marker is not(196 or 200 or 204))
   {
    if(size<8)break;int height=jpeg[at+3]*256+jpeg[at+4],width=jpeg[at+5]*256+jpeg[at+6];
    if(width is<1 or>1280||height is<1 or>720)break;
    return(width,height);
   }
   at+=size;
  }
  throw new InvalidDataException("Remote display dimensions are unsupported.");
 }
}

public sealed class RemoteDisplayClient : IDisposable
{
 readonly HttpClient http;readonly Uri source;
 public RemoteDisplayClient(Device device):this(device,new SocketsHttpHandler{AllowAutoRedirect=false,UseProxy=false,ConnectTimeout=TimeSpan.FromSeconds(8)}){}
 internal RemoteDisplayClient(Device device,HttpMessageHandler handler)
 {
  if(device.IsNative||!device.Paired)throw new PairingRequiredException("Pair this computer with an OpenTiVo to use Remote Display.");
  source=new Uri(device.BaseUri,"v1/display/stream");
  if(source.Scheme!="http"||source.UserInfo.Length!=0)throw new InvalidDataException("The DVR address is invalid.");
  http=new HttpClient(handler){Timeout=Timeout.InfiniteTimeSpan};http.DefaultRequestHeaders.Authorization=new AuthenticationHeaderValue("Bearer",device.Token);
 }
 public async Task Run(Action<RemoteDisplayFrame> received,CancellationToken token)
 {
  using var open=CancellationTokenSource.CreateLinkedTokenSource(token);open.CancelAfter(TimeSpan.FromSeconds(12));
  using var request=new HttpRequestMessage(HttpMethod.Get,source);
  using var response=await http.SendAsync(request,HttpCompletionOption.ResponseHeadersRead,open.Token);
  if(response.StatusCode==HttpStatusCode.Unauthorized)throw new PairingRequiredException("Pair this computer with the selected OpenTiVo again.");
  if(response.StatusCode==HttpStatusCode.TooManyRequests)throw new HttpRequestException("Remote Display is already open on another computer.");
  if(!response.IsSuccessStatusCode)throw new HttpRequestException(response.StatusCode==HttpStatusCode.NotFound?"Update the OpenTiVo to use Remote Display.":"The DVR display is temporarily unavailable.");
  var type=response.Content.Headers.ContentType;
  string? boundary=type?.Parameters.FirstOrDefault(p=>p.Name.Equals("boundary",StringComparison.OrdinalIgnoreCase))?.Value?.Trim('"');
  if(type?.MediaType?.Equals("multipart/x-mixed-replace",StringComparison.OrdinalIgnoreCase)!=true||boundary==null)
   throw new InvalidDataException("The DVR returned an unsupported display stream.");
  await using var stream=await response.Content.ReadAsStreamAsync(token);var reader=new RemoteDisplayReader(stream,boundary);
  while(true)
  {
   using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(TimeSpan.FromSeconds(5));
   received(await reader.Read(deadline.Token));
  }
 }
 public void Dispose()=>http.Dispose();
}
