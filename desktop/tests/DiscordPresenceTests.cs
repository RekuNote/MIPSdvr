using System.Buffers.Binary;
using System.Collections.Concurrent;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using MIPSdvr.Desktop;

static class DiscordPresenceTests
{
 public static async Task<int> Run()
 {
  int passed=0;void Check(bool condition,string label){if(!condition)throw new Exception(label);passed++;Console.WriteLine("PASS "+label);}
  static JsonElement Json(string text)=>JsonDocument.Parse(text).RootElement.Clone();
  Check(DiscordSharingSettings.ValidApplicationId(DiscordSharingSettings.DefaultApplicationId)&&!DiscordSharingSettings.ValidApplicationId("token"),"Discord uses a public application ID rather than an account token");
  Check(DiscordActivity.From(Json("{\"schema\":1,\"watching\":{\"active\":false},\"recordings\":[]}"))==null,"idle DVR clears Discord rather than inventing a programme");
  Check(DiscordActivity.From(Json("{\"schema\":1,\"watching\":{\"active\":false,\"title\":\"Stale title\"},\"recordings\":[{\"active\":false,\"title\":\"Saved recording\"}]}"))==null,"inactive titles and saved library entries are never shared");
  var simultaneous=DiscordActivity.From(Json("{\"schema\":1,\"watching\":{\"active\":true,\"title\":\"EastEnders\"},\"recordings\":[{\"active\":true,\"title\":\"News\"},{\"active\":true,\"title\":\"Film\"}]}"))!;
  Check(simultaneous.Details=="Watching: EastEnders"&&simultaneous.State=="Recording: News, Film","watching and simultaneous recording titles occupy separate presence lines");
  var recording=DiscordActivity.From(Json("{\"schema\":1,\"watching\":{\"active\":false},\"recordings\":[{\"active\":true,\"title\":\"News\"}]}"))!;Check(recording.Details=="Recording: News","recording-only activity contains the actual recording title");
  Check(DiscordActivity.From(Json("{\"schema\":1,\"watching\":{\"active\":true,\"paused\":true,\"title\":\"Film\"}}"))!.Details=="Paused: Film","paused playback is not described as advancing playback");
  Check(DiscordActivity.Clean("https://server.invalid/stream?api_key=private")=="Programme"&&DiscordActivity.Clean("Bearer private")=="Programme","presence suppresses URL and credential-shaped title strings");
  Check(DiscordActivity.Clean(new string('x',500)).Length==108&&Encoding.UTF8.GetByteCount(DiscordActivity.Clean(string.Concat(Enumerable.Repeat("😀",100))))<=108&&!DiscordActivity.Clean("A\r\nB").Contains('\n'),"presence text is bounded including Unicode and stripped of control characters");
  await using(var server=new FakeDiscord())
  {
   await using var session=await server.Connect();await session.Set(simultaneous,CancellationToken.None);
   Check(server.HandshakeValid,"fake local IPC receives the documented version/client-ID handshake");
   Check(server.PongSeen,"Discord PING receives a matching PONG while commands are pending");
   var payload=server.Activities.Single();Check(J.D(payload,"type")==3&&J.S(payload,"details")==simultaneous.Details&&J.S(payload,"state")==simultaneous.State,"SET_ACTIVITY uses Watching and the actual composed title lines");
   Check(J.P(payload,"assets").ValueKind==JsonValueKind.Undefined&&J.P(payload,"timestamps").ValueKind==JsonValueKind.Undefined,"text-only presence has no uploaded artwork or invented elapsed time");
   await session.Set(null,CancellationToken.None);Check(server.Activities.Last().ValueKind==JsonValueKind.Null,"clear sends an explicit null activity");
   await server.Close();await session.Completion.WaitAsync(TimeSpan.FromSeconds(2));Check(session.Completion.IsCompleted,"Discord close/logout ends the local session cleanly");
  }
  var servers=new ConcurrentQueue<FakeDiscord>();DiscordActivity? current=simultaneous;
  async Task<DiscordRpcSession> Connect(CancellationToken token){var server=new FakeDiscord();servers.Enqueue(server);return await server.Connect(token);}
  using(var stop=new CancellationTokenSource())
  {
   var trace=new ConcurrentQueue<string>();var runner=new DiscordPresenceRunner(_=>Task.FromResult<DiscordActivity?>(Volatile.Read(ref current)),Connect,TimeSpan.FromMilliseconds(10),TimeSpan.FromMilliseconds(250),TimeSpan.FromMilliseconds(10),trace.Enqueue);var task=runner.Run(stop.Token);
   async Task Until(Func<bool> condition){try{await Wait(condition);}catch{Console.WriteLine("RPC diagnostic task="+task.Status+" transitions="+string.Join(',',trace)+" queues="+string.Join(';',servers.Select(server=>server.Failure+":"+string.Join(',',server.Activities.Select(activity=>activity.ValueKind)))));stop.Cancel();await task;throw;}}
   await Wait(()=>servers.TryPeek(out var first)&&first.Activities.Count==1);var initial=servers.First();Volatile.Write(ref current,recording);await Task.Delay(80);Check(initial.Activities.Count==1,"rapid programme changes are debounced before updating Discord");
   await Wait(()=>initial.Activities.Count>=2);await initial.Close();await Wait(()=>servers.Count>=2&&servers.Last().Activities.Count>=1);Check(servers.Last().HandshakeValid,"Discord reconnect repeats the handshake and republishes current facts");
   Volatile.Write(ref current,null);var latest=servers.Last();await Until(()=>latest.Activities.LastOrDefault().ValueKind==JsonValueKind.Null);Check(latest.Activities.Last().ValueKind==JsonValueKind.Null,"loss of authoritative activity clears stale presence");
   Volatile.Write(ref current,simultaneous);await Until(()=>servers.Count>=3&&servers.Last().Activities.Count>=1);latest=servers.Last();stop.Cancel();await task;if(latest.Activities.Last().ValueKind!=JsonValueKind.Null)Console.WriteLine("RPC shutdown diagnostic transitions="+string.Join(',',trace)+" queues="+string.Join(';',servers.Select(server=>string.Join(',',server.Activities.Select(activity=>activity.ValueKind)))));Check(latest.Activities.Last().ValueKind==JsonValueKind.Null,"shutdown cancellation clears presence before closing IPC");
  }
  foreach(var server in servers)await server.DisposeAsync();servers.Clear();
  await using(var controller=new DiscordPresenceController((device,_)=>Task.FromResult<DiscordActivity?>(new("Watching: "+device.Id,"On OpenTiVo")),async(_,token)=>await Connect(token)))
  {
   var first=new Device{Id="First",Address="127.0.0.1",Token="fixture-private"};
   await controller.Configure(false,DiscordSharingSettings.DefaultApplicationId,first);await controller.Configure(true,DiscordSharingSettings.DefaultApplicationId,new Device{Id="Unpaired"});Check(servers.IsEmpty,"disabled or unpaired sharing never contacts Discord");
   await controller.Configure(true,DiscordSharingSettings.DefaultApplicationId,first);await Wait(()=>servers.Count==1&&servers.First().Activities.Count==1);await controller.Configure(true,DiscordSharingSettings.DefaultApplicationId,first);await Task.Delay(20);Check(servers.Count==1,"unchanged settings/device do not reconnect or flicker presence");
   await controller.Configure(true,DiscordSharingSettings.DefaultApplicationId,new Device{Id="Second",Address="127.0.0.1",Token="fixture-private"});await Wait(()=>servers.Count==2&&servers.Last().Activities.Count==1);Check(servers.First().Activities.Last().ValueKind==JsonValueKind.Null&&J.S(servers.Last().Activities.Last(),"details")=="Watching: Second","device change clears the old activity before publishing the new device");
   await controller.Configure(false,DiscordSharingSettings.DefaultApplicationId,first);Check(servers.Last().Activities.Last().ValueKind==JsonValueKind.Null,"turning sharing off explicitly clears Discord activity");
  }
  foreach(var server in servers)await server.DisposeAsync();return passed;
 }
 static async Task Wait(Func<bool> condition){using var limit=new CancellationTokenSource(TimeSpan.FromSeconds(4));while(!condition())await Task.Delay(10,limit.Token);}
 sealed class FakeDiscord:IAsyncDisposable
 {
  readonly string name="mipsdvr-private-rpc-test-"+Guid.NewGuid().ToString("N");readonly NamedPipeServerStream server;readonly CancellationTokenSource stop=new();readonly SemaphoreSlim writes=new(1);readonly Task loop;
  public bool HandshakeValid,PongSeen;public string? Failure;public ConcurrentQueue<JsonElement> Activities=new();
  public FakeDiscord(){server=new(name,PipeDirection.InOut,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous);loop=Serve();}
  public async Task<DiscordRpcSession> Connect(CancellationToken token=default){var client=new NamedPipeClientStream(".",name,PipeDirection.InOut,PipeOptions.Asynchronous);await client.ConnectAsync(2000,token);return await DiscordRpcSession.Connect(client,DiscordSharingSettings.DefaultApplicationId,token);}
  async Task<(int Opcode,byte[] Body)> Read(){var header=new byte[8];await server.ReadExactlyAsync(header,stop.Token);int size=BinaryPrimitives.ReadInt32LittleEndian(header.AsSpan(4));if(size is <0 or >65536)throw new InvalidDataException();var body=new byte[size];await server.ReadExactlyAsync(body,stop.Token);return(BinaryPrimitives.ReadInt32LittleEndian(header),body);}
  async Task Write(int opcode,byte[] body){await writes.WaitAsync(stop.Token);try{var header=new byte[8];BinaryPrimitives.WriteInt32LittleEndian(header,opcode);BinaryPrimitives.WriteInt32LittleEndian(header.AsSpan(4),body.Length);await server.WriteAsync(header,stop.Token);await server.WriteAsync(body,stop.Token);}finally{writes.Release();}}
  async Task Serve(){try{await server.WaitForConnectionAsync(stop.Token);var handshake=await Read();using(var doc=JsonDocument.Parse(handshake.Body))HandshakeValid=handshake.Opcode==0&&J.D(doc.RootElement,"v")==1&&J.S(doc.RootElement,"client_id")==DiscordSharingSettings.DefaultApplicationId;await Write(1,"{\"evt\":\"READY\"}"u8.ToArray());await Write(3,"fixture-ping"u8.ToArray());while(!stop.IsCancellationRequested){var frame=await Read();if(frame.Opcode==4){PongSeen=Encoding.UTF8.GetString(frame.Body)=="fixture-ping";continue;}using var command=JsonDocument.Parse(frame.Body);var root=command.RootElement;if(J.S(root,"cmd")!="SET_ACTIVITY")throw new InvalidDataException();Activities.Enqueue(J.P(J.P(root,"args"),"activity").Clone());await Write(1,JsonSerializer.SerializeToUtf8Bytes(new{cmd="SET_ACTIVITY",nonce=J.S(root,"nonce"),evt=(string?)null}));}}catch(Exception error)when(error is IOException or OperationCanceledException or ObjectDisposedException){Failure=error.GetType().Name;}
  }
  public async Task Close(){if(server.IsConnected)await Write(2,"{}"u8.ToArray());}
  public async ValueTask DisposeAsync(){stop.Cancel();server.Dispose();await loop;stop.Dispose();writes.Dispose();}
 }
}
