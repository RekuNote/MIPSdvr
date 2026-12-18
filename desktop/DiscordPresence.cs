using System.Buffers.Binary;
using System.Collections.Concurrent;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace MIPSdvr.Desktop;

public sealed class DiscordSharingSettings
{
 public const string DefaultApplicationId="1578219480553619577";
 public bool Enabled{get;set;}=true;
 public string ApplicationId{get;set;}=DefaultApplicationId;
 public static bool ValidApplicationId(string? value)=>value!=null&&Regex.IsMatch(value,"^[0-9]{17,20}$",RegexOptions.CultureInvariant)&&ulong.TryParse(value,out var id)&&id>0;
}
public sealed record DiscordActivity(string Details,string State)
{
 public long? StartTimestamp{get;init;}
 public string LargeImage{get;init;}="";
 public string LargeText{get;init;}="";
 public string SmallImage{get;init;}="";
 public string SmallText{get;init;}="";
 public object Payload()
 {
  var value=new Dictionary<string,object>{["type"]=3,["details"]=Details,["state"]=State,["instance"]=false};
  if(StartTimestamp is long start)value["timestamps"]=new{start};
  if(LargeImage.Length>0||SmallImage.Length>0)
  {
   var assets=new Dictionary<string,string>();
   if(LargeImage.Length>0){assets["large_image"]=LargeImage;assets["large_text"]=LargeText;}
   if(SmallImage.Length>0){assets["small_image"]=SmallImage;assets["small_text"]=SmallText;}
   value["assets"]=assets;
  }
  return value;
 }
 public bool EquivalentTo(DiscordActivity? other)=>other!=null&&Details==other.Details&&State==other.State&&LargeImage==other.LargeImage&&LargeText==other.LargeText&&SmallImage==other.SmallImage&&SmallText==other.SmallText&&
  (StartTimestamp==other.StartTimestamp||StartTimestamp is long first&&other.StartTimestamp is long second&&Math.Abs(first-second)<=2);
 static string PublicImage(string value,bool channel=false)
 {
  if(value.Length>2048||!Uri.TryCreate(value,UriKind.Absolute,out var uri)||uri.Scheme!="https"||uri.Port!=443||uri.UserInfo.Length>0||uri.Query.Length>0||uri.Fragment.Length>0)return "";
  if(channel)return uri.Host=="reximemo.net"&&Regex.IsMatch(uri.AbsolutePath,"^/channellogos/logos/[0-9a-f]{64}\\.png$",RegexOptions.CultureInvariant)?value:"";
  return new[]{"image.tmdb.org","artworks.thetvdb.com","www.thetvdb.com","thetvdb.com","images.thetvdb.com"}.Contains(uri.Host,StringComparer.OrdinalIgnoreCase)?value:"";
 }
 public static string Clean(string value,int maximum=108)
 {
  if(value.Contains("://",StringComparison.Ordinal)||value.Contains("Bearer ",StringComparison.OrdinalIgnoreCase)||value.Contains("api_key=",StringComparison.OrdinalIgnoreCase)||value.Contains("access_token",StringComparison.OrdinalIgnoreCase))return "Programme";
  var text=Regex.Replace(new string(value.Where(ch=>!char.IsControl(ch)).ToArray()),"\\s+"," ").Trim();
  var output=new StringBuilder();int bytes=0;foreach(var rune in text.EnumerateRunes()){if(bytes+rune.Utf8SequenceLength>maximum)break;bytes+=rune.Utf8SequenceLength;output.Append(rune.ToString());}return output.ToString();
 }
 public static DiscordActivity? From(JsonElement status,DateTimeOffset? observed=null)
 {
  if(J.D(status,"schema")!=1)return null;var watching=J.P(status,"watching");
  string title=J.P(watching,"active").ValueKind==JsonValueKind.True?Clean(J.S(watching,"title")):"";
  var recordings=J.Items(status,"recordings").Where(item=>J.P(item,"active").ValueKind==JsonValueKind.True).Select(item=>Clean(J.S(item,"title"))).Where(name=>name.Length>0).Distinct(StringComparer.Ordinal).ToArray();
  string recording=recordings.Length==0?"":Clean(string.Join(", ",recordings.Take(2))+(recordings.Length>2?$" (+{recordings.Length-2})":""),112);
  if(title.Length>0)
  {
   bool paused=J.P(watching,"paused").ValueKind==JsonValueKind.True;
   bool live=J.S(watching,"kind")=="LIVE_TV";
   var field=J.P(watching,live?"elapsed_seconds":"position_seconds");
   double? seconds=field.ValueKind==JsonValueKind.Number&&field.TryGetDouble(out var number)&&double.IsFinite(number)&&number>=0&&number<=365*86400?number:null;
   string state=recording.Length>0?"Recording: "+recording:"On OpenTiVo";
   // Discord cannot freeze an elapsed timestamp. Paused media shows its exact
   // sampled position as text and resumes the animated clock only on Play.
   if(paused&&seconds is double at)
   {
    var span=TimeSpan.FromSeconds(at);string position=span.TotalHours>=1?$"{(int)span.TotalHours}:{span.Minutes:00}:{span.Seconds:00}":$"{(int)span.TotalMinutes}:{span.Seconds:00}";
    state=Clean("Paused at "+position+(recording.Length>0?" · Recording: "+recording:""),120);
   }
   long? start=!paused&&seconds is double elapsed?(observed??DateTimeOffset.UtcNow).ToUnixTimeSeconds()-(long)elapsed:null;
   string logo=J.S(watching,"channel_identifier").Length>0?PublicImage(J.S(watching,"channel_logo_url"),true):"";
   string artwork=PublicImage(J.S(watching,"programme_art_url"));
   string episode="";
   if(J.P(watching,"episode_number").ValueKind==JsonValueKind.Number&&J.P(watching,"episode_number").TryGetInt32(out int ep)&&ep>=0&&ep<=10000)
   {
    episode=J.P(watching,"season").ValueKind==JsonValueKind.Number&&J.P(watching,"season").TryGetInt32(out int season)&&season>=0&&season<=10000?$" · S{season} E{ep}":$" · Episode {ep}";
   }
   // Discord adds the Watching verb when it displays this activity's details.
   return new(Clean((paused?"Paused: ":"")+title+episode,120),state){StartTimestamp=start>0?start:null,
    LargeImage=artwork,LargeText=title,
    SmallImage=logo,SmallText=Clean(J.S(watching,"channel_logo_text").Length>0?J.S(watching,"channel_logo_text"):J.S(watching,"channel"))};
  }
  return recording.Length>0?new("Recording: "+recording,recordings.Length==1?"Recording on OpenTiVo":$"{recordings.Length} programmes recording"):null;
 }
}

/// <summary>Local IPC only. Implements Discord's documented RPC framing without OAuth or an SDK.</summary>
public sealed class DiscordRpcSession : IAsyncDisposable
{
 readonly Stream stream;readonly CancellationTokenSource stop=new();readonly SemaphoreSlim writes=new(1);readonly ConcurrentDictionary<string,TaskCompletionSource> replies=new();readonly TaskCompletionSource ready=new(TaskCreationOptions.RunContinuationsAsynchronously);readonly Task reader;readonly object pongLock=new();Task pong=Task.CompletedTask;
 public Task Completion=>reader;
 internal string? Failure{get;private set;}
 DiscordRpcSession(Stream stream){this.stream=stream;reader=ReadLoop();}
 public static async Task<DiscordRpcSession> Connect(Stream stream,string applicationId,CancellationToken token)
 {
  if(!DiscordSharingSettings.ValidApplicationId(applicationId)){stream.Dispose();throw new ArgumentException("Enter a valid Discord application ID.");}
  var session=new DiscordRpcSession(stream);try{await session.Write(0,JsonSerializer.SerializeToUtf8Bytes(new{v=1,client_id=applicationId}),token);await session.ready.Task.WaitAsync(TimeSpan.FromSeconds(5),token);return session;}catch{await session.DisposeAsync();throw;}
 }
 public static async Task<DiscordRpcSession> ConnectLocal(string applicationId,CancellationToken token)
 {
  for(int index=0;index<10;index++)
  {
   var pipe=new NamedPipeClientStream(".","discord-ipc-"+index,PipeDirection.InOut,PipeOptions.Asynchronous);
   try{await pipe.ConnectAsync(200,token);return await Connect(pipe,applicationId,token);}catch(Exception error)when(error is IOException or TimeoutException){pipe.Dispose();}
  }
  throw new IOException("Discord is not available on this computer.");
 }
 public async Task Set(DiscordActivity? activity,CancellationToken token)
 {
  string nonce=Guid.NewGuid().ToString("N");var completion=new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);replies[nonce]=completion;
  try{await Write(1,JsonSerializer.SerializeToUtf8Bytes(new{cmd="SET_ACTIVITY",args=new{pid=Environment.ProcessId,activity=activity?.Payload()},nonce}),token);await completion.Task.WaitAsync(TimeSpan.FromSeconds(3),token);Task pending;lock(pongLock)pending=pong;await pending.WaitAsync(token);}finally{replies.TryRemove(nonce,out _);}
 }
 async Task Write(int opcode,byte[] body,CancellationToken token)
 {
  if(body.Length>65536)throw new InvalidDataException("Discord frame exceeds its limit.");await writes.WaitAsync(token);
  try{token.ThrowIfCancellationRequested();var frame=new byte[8+body.Length];BinaryPrimitives.WriteInt32LittleEndian(frame,opcode);BinaryPrimitives.WriteInt32LittleEndian(frame.AsSpan(4),body.Length);body.CopyTo(frame,8);using var deadline=CancellationTokenSource.CreateLinkedTokenSource(stop.Token);deadline.CancelAfter(TimeSpan.FromSeconds(2));await stream.WriteAsync(frame,deadline.Token);}finally{writes.Release();}
 }
 async Task ReadLoop()
 {
  try
  {
   while(!stop.IsCancellationRequested)
   {
    var header=new byte[8];await stream.ReadExactlyAsync(header,stop.Token);int opcode=BinaryPrimitives.ReadInt32LittleEndian(header),size=BinaryPrimitives.ReadInt32LittleEndian(header.AsSpan(4));if(size<0||size>65536)throw new InvalidDataException("Discord frame exceeds its limit.");var body=new byte[size];await stream.ReadExactlyAsync(body,stop.Token);
    // Discord may send another ping while a SET_ACTIVITY command is in
    // flight. Queue the pong behind the current frame instead of blocking the
    // reader while SET_ACTIVITY owns the write gate; Set waits for the queued
    // pong after its acknowledgement.
    if(opcode==3){lock(pongLock){var previous=pong;pong=QueuePong(previous,body);}continue;}if(opcode==2)throw new IOException("Discord closed the connection.");if(opcode==4)continue;if(opcode!=1)throw new InvalidDataException("Discord returned an unexpected opcode.");
    using var document=JsonDocument.Parse(body);var frame=document.RootElement;string evt=J.S(frame,"evt"),nonce=J.S(frame,"nonce");
    if(evt=="READY")ready.TrySetResult();
    if(evt=="CURRENT_USER_UPDATE")throw new IOException("Discord account changed.");
    if(replies.TryGetValue(nonce,out var reply)){if(evt=="ERROR")reply.TrySetException(new InvalidDataException("Discord rejected the presence command."));else reply.TrySetResult();}
   }
  }
  catch(Exception error)when(error is IOException or OperationCanceledException or JsonException or InvalidDataException or ObjectDisposedException){Failure=error.GetType().Name;ready.TrySetException(new IOException("Discord connection is unavailable."));foreach(var reply in replies.Values)reply.TrySetException(new IOException("Discord connection is unavailable."));}
 }
 async Task QueuePong(Task previous,byte[] body){try{await previous.ConfigureAwait(false);}catch(Exception error)when(error is not OutOfMemoryException){}await SendPong(body).ConfigureAwait(false);}
 async Task SendPong(byte[] body){try{await Write(4,body,stop.Token);}catch(Exception error)when(error is not OutOfMemoryException){stop.Cancel();}}
 public async ValueTask DisposeAsync(){stop.Cancel();stream.Dispose();await reader;stop.Dispose();writes.Dispose();}
}

public sealed class DiscordPresenceRunner
{
 readonly Func<CancellationToken,Task<DiscordActivity?>> fetch;readonly Func<CancellationToken,Task<DiscordRpcSession>> connect;readonly TimeSpan poll,minimumUpdate,reconnect;readonly Action<string>? report;
 public DiscordPresenceRunner(Func<CancellationToken,Task<DiscordActivity?>> fetch,Func<CancellationToken,Task<DiscordRpcSession>> connect,TimeSpan? poll=null,TimeSpan? minimumUpdate=null,TimeSpan? reconnect=null,Action<string>? report=null){this.fetch=fetch;this.connect=connect;this.poll=poll??TimeSpan.FromSeconds(5);this.minimumUpdate=minimumUpdate??TimeSpan.FromSeconds(15);this.reconnect=reconnect??TimeSpan.FromSeconds(10);this.report=report;}
 public async Task Run(CancellationToken token)
 {
  DiscordRpcSession? session=null;DiscordActivity? sent=null;DateTimeOffset last=DateTimeOffset.MinValue;
  try
  {
   while(!token.IsCancellationRequested)
   {
    DiscordActivity? activity=null;try{activity=await fetch(token);}catch(Exception error)when(error is not OutOfMemoryException){}
    if(token.IsCancellationRequested)break;
    if(session?.Completion.IsCompleted==true){report?.Invoke("session-ended-"+session.Failure);await session.DisposeAsync();session=null;sent=null;}
    if(activity==null){if(session!=null){try{report?.Invoke("clearing");await session.Set(null,token);report?.Invoke("cleared");}catch(Exception error)when(error is IOException or TimeoutException or InvalidDataException){report?.Invoke("clear-"+error.GetType().Name);}await session.DisposeAsync();session=null;sent=null;}}
    else
    {
     try
     {
      if(session==null){session=await connect(token);sent=null;last=DateTimeOffset.MinValue;}
      if(!activity.EquivalentTo(sent)&&DateTimeOffset.UtcNow-last>=minimumUpdate)
      {
       if(sent?.LargeImage.Length>0&&activity.LargeImage.Length==0){await session.Set(null,token);sent=null;}
       await session.Set(activity,token);sent=activity;last=DateTimeOffset.UtcNow;
      }
     }
     catch(Exception error)when(error is IOException or TimeoutException or InvalidDataException){report?.Invoke("retry-"+error.GetType().Name);if(session!=null){await session.DisposeAsync();session=null;}sent=null;await Task.Delay(reconnect,token);}
    }
    await Task.Delay(poll,token);
   }
  }
  catch(OperationCanceledException)when(token.IsCancellationRequested){}
  catch(Exception error)when(error is not OutOfMemoryException){report?.Invoke("ended-"+error.GetType().Name);}
  finally{if(session!=null){try{report?.Invoke("shutdown-clearing");using var timeout=new CancellationTokenSource(TimeSpan.FromSeconds(1));await session.Set(null,timeout.Token);report?.Invoke("shutdown-cleared");}catch(Exception error)when(error is IOException or TimeoutException or InvalidDataException or OperationCanceledException){report?.Invoke("shutdown-"+error.GetType().Name);}await session.DisposeAsync();}}
 }
}

public sealed class DiscordPresenceController : IAsyncDisposable
{
 sealed record Configuration(bool Enabled,string ApplicationId,string Id,string Address,int Port,string? Token);
 readonly SemaphoreSlim changes=new(1);readonly object sync=new();CancellationTokenSource? running;Task? worker;int epoch;Configuration? latest;
 readonly Func<Device,CancellationToken,Task<DiscordActivity?>> fetch;readonly Func<string,CancellationToken,Task<DiscordRpcSession>> connect;
 public DiscordPresenceController(Func<Device,CancellationToken,Task<DiscordActivity?>>? fetch=null,Func<string,CancellationToken,Task<DiscordRpcSession>>? connect=null){this.fetch=fetch??Fetch;this.connect=connect??DiscordRpcSession.ConnectLocal;}
 static async Task<DiscordActivity?> Fetch(Device device,CancellationToken cancel){using var timeout=CancellationTokenSource.CreateLinkedTokenSource(cancel);timeout.CancelAfter(TimeSpan.FromSeconds(8));using var api=new DeviceApi(device);return DiscordActivity.From(await api.Get("v1/activity",timeout.Token));}
 public async Task Configure(bool enabled,string applicationId,Device? target)
 {
  var configuration=new Configuration(enabled&&DiscordSharingSettings.ValidApplicationId(applicationId)&&target!=null&&!target.IsNative&&target.Paired,applicationId,target?.Id??"",target?.Address??"",target?.Port??11440,target?.Token);
  int mine;lock(sync){if(configuration==latest)return;latest=configuration;mine=++epoch;}await changes.WaitAsync();try
  {
   if(mine!=epoch)return;running?.Cancel();if(worker!=null)await worker;running?.Dispose();running=null;worker=null;
   if(mine!=epoch||!configuration.Enabled)return;
   var device=new Device{Id=configuration.Id,Address=configuration.Address,Port=configuration.Port,Token=configuration.Token};running=new();var token=running.Token;
   worker=new DiscordPresenceRunner(cancel=>fetch(device,cancel),cancel=>connect(configuration.ApplicationId,cancel)).Run(token);
  }finally{changes.Release();}
 }
 public async ValueTask DisposeAsync()=>await Configure(false,"",null);
}
