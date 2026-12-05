using System.Diagnostics;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using MIPSdvr.Desktop;

static class RemoteDisplayTests
{
 static int passed;
 static void Check(bool condition,string label){if(!condition)throw new Exception(label);Console.WriteLine("PASS Remote Display "+label);passed++;}
 static async Task Reject<T>(Func<Task> action,string label)where T:Exception{try{await action();}catch(T){Check(true,label);return;}throw new Exception("Expected rejection: "+label);}
 static byte[] Jpeg(int width=1280,int height=720)=>new byte[]{255,216,255,192,0,17,8,(byte)(height>>8),(byte)height,(byte)(width>>8),(byte)width,3,1,17,0,2,17,0,3,17,0,255,217};
 static byte[] Part(long sequence,byte[]? jpeg=null,string? size=null,string extra="")
 {
  jpeg??=Jpeg();var header=Encoding.ASCII.GetBytes($"--OpenTiVoDisplay\r\nContent-Type: image/jpeg\r\nContent-Length: {size??jpeg.Length.ToString()}\r\nX-Frame-Sequence: {sequence}\r\nX-Frame-Monotonic: 123.45\r\n{extra}\r\n");
  return header.Concat(jpeg).Concat(new byte[]{13,10}).ToArray();
 }
 public static async Task<int> Run()
 {
  passed=0;using var fragmented=new Fragmented(Part(1).Concat(Part(2)).ToArray(),1);var reader=new RemoteDisplayReader(fragmented,"OpenTiVoDisplay");
  var first=await reader.Read(CancellationToken.None);var second=await reader.Read(CancellationToken.None);
  Check(first.Sequence==1&&second.Sequence==2&&first.CapturedAt==123.45&&first.Jpeg.SequenceEqual(Jpeg()),"one-byte network fragments preserve framing and exact image bytes");
  using(var stream=new MemoryStream(Part(2).Concat(Part(2)).ToArray())){var repeated=new RemoteDisplayReader(stream,"OpenTiVoDisplay");await repeated.Read(CancellationToken.None);await Reject<InvalidDataException>(()=>repeated.Read(CancellationToken.None),"repeated sequence is rejected");}
  using(var stream=new MemoryStream(Part(1,size:"2097153")))await Reject<InvalidDataException>(()=>new RemoteDisplayReader(stream,"OpenTiVoDisplay").Read(CancellationToken.None),"oversize frame rejected before image allocation");
  using(var stream=new MemoryStream(Part(1,Jpeg(4096,2160))))await Reject<InvalidDataException>(()=>new RemoteDisplayReader(stream,"OpenTiVoDisplay").Read(CancellationToken.None),"JPEG dimensions bounded before WPF decoding");
  using(var stream=new MemoryStream(Part(1,extra:"Content-Length: 23\r\n")))await Reject<InvalidDataException>(()=>new RemoteDisplayReader(stream,"OpenTiVoDisplay").Read(CancellationToken.None),"duplicate framing headers rejected");
  using(var stream=new MemoryStream(Encoding.ASCII.GetBytes(new string('a',1025)+"\r\n")))await Reject<InvalidDataException>(()=>new RemoteDisplayReader(stream,"OpenTiVoDisplay").Read(CancellationToken.None),"header line bounded");
  using(var stream=new NeverStream())using(var cancel=new CancellationTokenSource(30))await Reject<OperationCanceledException>(()=>new RemoteDisplayReader(stream,"OpenTiVoDisplay").Read(cancel.Token),"closing cancels a stalled frame read");

  var buffer=new RemoteDisplayBuffer<int>(30,60);for(int i=0;i<29;i++)buffer.Add(i,1);
  Check(!buffer.TryTake(0,out _)&&buffer.Buffering,"playout waits for a full second rather than displaying network bursts");buffer.Add(29,1);
  Check(buffer.TryTake(0,out var initial)&&initial!.Value==0&&initial.Due==0&&!buffer.Buffering,"first scheduled frame starts after the complete prebuffer");
  Check(!buffer.TryTake(.01,out _),"playout never emits faster than thirty frames per second");
  for(int i=1;i<30;i++)Check(buffer.TryTake(i/30d,out var next)&&next!.Value==i&&Math.Abs(next.Due-i/30d)<1e-6,"source frame scheduled "+i);
  Check(!buffer.TryTake(1,out _)&&buffer.Buffering,"undersupply returns to buffering instead of racing the clock");
  for(int i=30;i<59;i++)buffer.Add(i,1);Check(!buffer.TryTake(2,out _),"rebuffer also requires a full second");buffer.Add(59,1);
  Check(buffer.TryTake(2,out var resumed)&&resumed!.Value==30&&resumed.Due==2,"resume restarts the schedule without an immediate catch-up burst");
  var slow=new RemoteDisplayBuffer<int>(30,60);for(int i=0;i<30;i++)slow.Add(i,1);slow.TryTake(0,out _);
  Check(slow.TryTake(.5,out var caught)&&caught!.Value==15&&slow.Dropped==14&&Math.Abs(caught.Due-.5)<1e-6,"slow consumers discard elapsed slots while preserving the presentation clock");
  for(int i=30;i<300;i++)slow.Add(i,2);Check(slow.Count<=60&&slow.Bytes<=120&&slow.Dropped>200,"long-running overload stays bounded");
  slow.Reset();Check(slow.Count==0&&slow.Buffering&&slow.Bytes==0,"disconnect clears buffered frames and resets prebuffering");

  var responsive=new RemoteDisplayBuffer<int>();for(int i=0;i<5;i++)responsive.Add(i,1);
  Check(!responsive.TryTake(0,out _)&&responsive.Buffering,"responsive startup waits for six frames rather than thirty");responsive.Add(5,1);
  Check(responsive.TryTake(0,out var fastFirst)&&fastFirst!.Value==0,"responsive startup begins after a 200ms reserve");
  Check(!responsive.TryTake(.01,out _),"short reserve keeps the same thirty fps presentation clock");
  for(int i=1;i<6;i++)Check(responsive.TryTake(i/30d,out var next)&&next!.Value==i,"responsive frame scheduled "+i);
  Check(!responsive.TryTake(.2,out _)&&responsive.Buffering,"short reserve rebuffers on undersupply");
  for(int i=6;i<11;i++)responsive.Add(i,1);Check(!responsive.TryTake(1,out _),"responsive rebuffer still needs six frames");responsive.Add(11,1);
  Check(responsive.TryTake(1,out var fastResume)&&fastResume!.Value==6&&fastResume.Due==1,"responsive rebuffer resumes without the former one-second wait");
  var burst=new RemoteDisplayBuffer<int>();for(int i=0;i<100;i++)burst.Add(i,2);
  Check(burst.Count==8&&burst.Bytes==16,"responsive backlog is capped at eight frames even after a large burst");
  Check(burst.TryTake(5,out var newest)&&newest!.Value==94&&burst.Count==5&&burst.Dropped==94,"startup trims an eight-frame burst to its newest six before playback");
  var delayed=new RemoteDisplayBuffer<int>();for(int i=0;i<6;i++)delayed.Add(i,1);delayed.TryTake(0,out _);
  Check(delayed.TryTake(.5,out var latest)&&latest!.Value==5&&delayed.Dropped==4&&latest.Due==.5,"responsive late consumer skips stale frames rather than displaying a burst");
  for(int i=0;i<1000;i++)delayed.Add(i,RemoteDisplayReader.MaximumJpegBytes);
  Check(delayed.Count==8&&delayed.Bytes==16L*1024*1024,"actual responsive JPEG backlog is at most sixteen MiB");
  foreach(var invalid in new[]{(0,8),(9,8),(1,61),(-1,8)})
   await Reject<ArgumentOutOfRangeException>(()=>Task.Run(()=>new RemoteDisplayBuffer<int>(invalid.Item1,invalid.Item2)),"invalid reserve/maximum rejected "+invalid);

  var device=new Device{Address="127.0.0.1",Port=11440,Token="private-fixture-token"};var auth=new FixtureHandler();
  using(var client=new RemoteDisplayClient(device,auth))
  {
   using var cancel=new CancellationTokenSource();int seen=0;
   await Reject<OperationCanceledException>(async()=>await client.Run(frame=>{seen++;cancel.Cancel();},cancel.Token),"active HTTP reader cancels after delivery");
   Check(seen==1&&auth.Authorized&&auth.Path=="/v1/display/stream"&&!auth.QueryHasToken,"paired bearer stays in the request header, outside its URL");
  }
  using(var client=new RemoteDisplayClient(device,new FixtureHandler(HttpStatusCode.Unauthorized)))await Reject<PairingRequiredException>(()=>client.Run(_=>{},CancellationToken.None),"unpaired stream has an actionable pairing message");
  using(var client=new RemoteDisplayClient(device,new FixtureHandler(HttpStatusCode.Redirect)))await Reject<HttpRequestException>(()=>client.Run(_=>{},CancellationToken.None),"redirect response rejected without reading its body");
  using(var client=new RemoteDisplayClient(device,new FixtureHandler(HttpStatusCode.TooManyRequests)))await Reject<HttpRequestException>(()=>client.Run(_=>{},CancellationToken.None),"second remote display is reported busy");
  return passed;
 }
 public static async Task<int> Smoke(string reportPath)
 {
  var settings=new SettingsStore();var saved=settings.Devices.Single(x=>x.Address=="192.0.2.10"&&x.Port==11440&&!x.IsNative);
  var device=new Device{Id=saved.Id,Address=saved.Address,Port=saved.Port,Name=saved.Name};settings.Apply(device);
  using var client=new RemoteDisplayClient(device);using var cancel=new CancellationTokenSource(TimeSpan.FromSeconds(15));
  var clock=Stopwatch.StartNew();double first=0,last=0;long count=0,sequence=0;byte[]? initial=null;
  try
  {
   await client.Run(frame=>{if(count==0){first=clock.Elapsed.TotalSeconds;initial=frame.Jpeg;}last=clock.Elapsed.TotalSeconds;sequence=frame.Sequence;if(++count>=90)cancel.Cancel();},cancel.Token);
  }
  catch(OperationCanceledException)when(count>=90){}
  string path=Path.GetFullPath(reportPath);Directory.CreateDirectory(Path.GetDirectoryName(path)!);
  if(initial!=null)await File.WriteAllBytesAsync(Path.ChangeExtension(path,"jpg"),initial);
  await File.WriteAllTextAsync(path,JsonSerializer.Serialize(new{frames=count,first_sequence=sequence-count+1,last_sequence=sequence,elapsed_seconds=last-first,observed_frames_per_second=count>1?(count-1)/(last-first):0,credentials_in_output=false,device_commands=0},new JsonSerializerOptions{WriteIndented=true}));
  return count==90?0:2;
 }
 sealed class FixtureHandler(HttpStatusCode code=HttpStatusCode.OK):HttpMessageHandler
 {
  public bool Authorized,QueryHasToken;public string? Path;
  protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,CancellationToken token)
  {
   Authorized=request.Headers.Authorization?.Scheme=="Bearer"&&request.Headers.Authorization.Parameter=="private-fixture-token";Path=request.RequestUri!.AbsolutePath;QueryHasToken=request.RequestUri.Query.Length>0;
   var response=new HttpResponseMessage(code){Content=new StreamContent(new Fragmented(Part(1).Concat(Part(2)).ToArray(),3))};
   response.Content.Headers.ContentType=System.Net.Http.Headers.MediaTypeHeaderValue.Parse("multipart/x-mixed-replace; boundary=OpenTiVoDisplay");response.Headers.Location=new Uri("http://example.invalid/private");return Task.FromResult(response);
  }
 }
 sealed class Fragmented(byte[] bytes,int maximum):MemoryStream(bytes)
 {
  public override ValueTask<int> ReadAsync(Memory<byte> buffer,CancellationToken token=default)=>base.ReadAsync(buffer[..Math.Min(buffer.Length,maximum)],token);
 }
 sealed class NeverStream:Stream
 {
  public override bool CanRead=>true;public override bool CanSeek=>false;public override bool CanWrite=>false;public override long Length=>throw new NotSupportedException();public override long Position{get=>0;set=>throw new NotSupportedException();}
  public override async ValueTask<int> ReadAsync(Memory<byte> buffer,CancellationToken token=default){await Task.Delay(Timeout.Infinite,token);return 0;}
  public override int Read(byte[] buffer,int offset,int count)=>throw new NotSupportedException();public override void Flush(){}public override long Seek(long offset,SeekOrigin origin)=>throw new NotSupportedException();public override void SetLength(long value)=>throw new NotSupportedException();public override void Write(byte[] buffer,int offset,int count)=>throw new NotSupportedException();
 }
}
