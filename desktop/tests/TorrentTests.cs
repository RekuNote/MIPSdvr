using System.Collections.Concurrent;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using MIPSdvr.Desktop;

static class TorrentTests
{
 static int passed;
 static void Check(bool value,string label){if(!value)throw new Exception(label);Console.WriteLine("PASS Torrents: "+label);passed++;}
 static async Task Reject<T>(Func<Task> work,string label)where T:Exception{try{await work();}catch(T){Check(true,label);return;}throw new Exception("Expected rejection: "+label);}
 static JsonElement Json(string value)=>JsonDocument.Parse(value).RootElement.Clone();
 public static async Task<int> Smoke(string address)
 {
  var settings=new SettingsStore();var saved=settings.Devices.FirstOrDefault(x=>x.Address==address&&!x.IsNative);if(saved==null){Console.WriteLine("No saved Desktop pairing for this DVR. No pairing request was made.");return 3;}
  var device=new Device{Id=saved.Id,Address=saved.Address,Port=saved.Port,Name=saved.Name};settings.Apply(device);using var stop=new CancellationTokenSource(TimeSpan.FromMinutes(3));using var api=new TorrentApi(device);
  var status=await api.Status(stop.Token);Check(J.P(status,"ready").ValueKind==JsonValueKind.True,"live DVR torrent engines are ready");var indexers=await api.Indexers(stop.Token);Check(J.Items(indexers,"items").Length>0,"live DVR configured indexers are visible");
  var search=await api.Search("Big Buck Bunny",stop.Token);var result=J.Items(search,"items").Select(TorrentTitle.From).FirstOrDefault();Check(result!=null,"live indexer search returns a real title");var releases=await api.Releases(result!.Key,stop.Token);var versions=J.Items(releases,"versions").Select(TorrentVersion.From).ToArray();Check(versions.Length>0&&versions.All(x=>x.Selection.Length==64),"live release chooser supplies stable version selections");
  using(var mediaApi=new DeviceApi(device)){var image=J.S(releases,"art_url");if(image.Length>0)Check((await mediaApi.Art(image,stop.Token)).Length>100,"live torrent thumbnail is fetched through its paired art proxy");}
  await api.Progress(stop.Token);var finished=await api.Finished(stop.Token);var rows=J.Items(finished,"items").Select(TorrentTitle.From).ToArray();Check(rows.Length>0,"live finished download inventory is visible");var chosen=rows.FirstOrDefault(x=>x.Key==result.Key)??rows[0];var files=J.Items(await api.Files(chosen.Key,stop.Token),"items").Select(x=>MediaItem.From(x,true)).ToArray();var playable=files.FirstOrDefault(x=>x.StreamUrl is{Length:>0});Check(playable!=null,"live finished download resolves a streamable video");
  await using var proxy=new PlaybackProxy(device,playable!.StreamUrl!);using var http=new HttpClient(new HttpClientHandler{UseProxy=false}){Timeout=TimeSpan.FromSeconds(30)};using var request=new HttpRequestMessage(HttpMethod.Get,proxy.Url);request.Headers.Range=new(0,4095);using var response=await http.SendAsync(request,HttpCompletionOption.ResponseHeadersRead,stop.Token);response.EnsureSuccessStatusCode();await using var stream=await response.Content.ReadAsStreamAsync(stop.Token);var bytes=new byte[4096];Check(await stream.ReadAsync(bytes,stop.Token)>0,"live finished media streams through Desktop's credential-hiding player proxy");
  Console.WriteLine("Read-only live torrent smoke passed. No downloads, deletions, pairing approvals or playback commands were sent to the DVR.");return 0;
 }
 public static async Task<int> Run()
 {
  passed=0;await using var fixture=new Server();var device=new Device{Id="fixture",Address="127.0.0.1",Port=fixture.Port,Token="fixture-bearer-only"};
  await Reject<PairingRequiredException>(()=>Task.Run(()=>{using var api=new TorrentApi(new(){Address=device.Address,Port=fixture.Port});}),"unpaired DVR is rejected before sending a request");
  await Reject<NotSupportedException>(()=>Task.Run(()=>{using var api=new TorrentApi(new(){IsNative=true});}),"original TiVo is not sent unsupported torrent requests");
  using var api=new TorrentApi(device);Check(J.P(await api.Status(CancellationToken.None),"ready").ValueKind==JsonValueKind.True,"status uses the paired DVR");
  int partial=0;var result=await api.Search(" Big   Bunny & friends ",CancellationToken.None,p=>partial=J.Items(p,"items").Length);
  Check(partial==1&&J.Items(result,"items").Length==2,"pending indexer search preserves partial rows then collects the full result");
  Check(fixture.Query=="Big Bunny & friends","search words and special characters reach the DVR without becoming query fields");
  var title=TorrentTitle.From(J.Items(result,"items")[0]);Check(title.Key=="radarr:10378"&&title.Title=="Big Buck Bunny"&&title.Minutes==10&&title.ArtUrl=="/v1/torrents/art?key=radarr%3A10378","title metadata and same-device art are used instead of a torrent filename");
  var versions=J.Items(await api.Releases(title.Key,CancellationToken.None),"versions").Select(TorrentVersion.From).ToArray();Check(versions.Length==2&&versions[0].Id==7&&versions[0].Seeders==18&&versions[0].Leechers==0&&versions[1].LeechersText=="—","version identity, size, seeders and unknown leechers stay distinct");
  await api.Download(title.Key,versions[0].Id,versions[0].Selection,CancellationToken.None);var body=fixture.Last["download"];Check(J.S(body,"key")==title.Key&&J.D(body,"id")==7&&J.S(body,"selection")==new string('a',64),"download submits the chosen release ID rather than the visual row number");
  const string hash="0123456789abcdef0123456789abcdef01234567";foreach(var action in new[]{"pause","resume","cancel"}){await api.Job(action,hash,CancellationToken.None);Check(J.S(fixture.Last[action],"id")==hash,"explicit "+action+" acts on its recorded job ID");}
  var progress=TorrentTitle.From(J.Items(await api.Progress(CancellationToken.None),"items")[0]);Check(progress.Percent==42&&progress.StateText=="Paused"&&progress.SizeText.Contains("MB"),"paused download progress and actual size are displayed");
  var finished=await api.Finished(CancellationToken.None);var files=J.Items(await api.Files(J.S(J.Items(finished,"items")[0],"key"),CancellationToken.None),"items").Select(x=>MediaItem.From(x,true)).ToArray();Check(files.Length==1&&files[0].StreamUrl=="/v1/media/0123456789abcdef0123456789abcdef/stream"&&files[0].DurationSeconds==634,"finished title resolves the DVR's playable files and duration");
  await api.WatchOnDvr(files[0].Id,CancellationToken.None);Check(fixture.LastPath=="/v1/media/"+files[0].Id+"/play-on-tivo"&&fixture.Last.ContainsKey("play-on-tivo"),"Watch on DVR plays the selected finished video through the paired native action");
  await Reject<ArgumentException>(()=>api.WatchOnDvr("../other",CancellationToken.None),"invalid finished video cannot address another playback route");
  await api.Remove(title.Key,CancellationToken.None);Check(J.S(fixture.Last["remove"],"key")==title.Key,"finished deletion targets the selected title key");
  await Reject<ArgumentException>(()=>api.Releases("radarr:1&other=2",CancellationToken.None),"malformed title identity never enters a request");
  await Reject<ArgumentException>(()=>api.Job("pause","../../other",CancellationToken.None),"malformed job identity is rejected");
  await Reject<ArgumentException>(()=>api.Job("shutdown",hash,CancellationToken.None),"unsupported actions cannot address other device APIs");
  await Reject<ArgumentException>(()=>api.Search("a",CancellationToken.None),"incomplete search never launches indexers");
  await Reject<ArgumentOutOfRangeException>(()=>api.Download(title.Key,-1,new string('a',64),CancellationToken.None),"negative release IDs are rejected");
  using(var invalid=new TorrentApi(new(){Address=device.Address,Port=fixture.Port,Token="wrong-fixture-token"}))await Reject<PairingRequiredException>(()=>invalid.Status(CancellationToken.None),"expired pairing remains actionable");
  using(var cancelled=new CancellationTokenSource(80))await Reject<OperationCanceledException>(()=>api.Search("slow",cancelled.Token),"leaving a device or view cancels stalled indexer work promptly");
  using(var replacement=new TorrentApi(device))Check(J.P(await replacement.Status(CancellationToken.None),"ready").ValueKind==JsonValueKind.True,"a new device session is independent of a cancelled prior request");
  Check(fixture.Authenticated>10&&!fixture.TokenInUrl,"all reads and mutations send the bearer in its header only");
  Check(TorrentTitle.From(Json("{\"percent\":150,\"rate\":-4,\"size\":-1}")).Percent==100&&TorrentTitle.From(Json("{\"percent\":-3}")).Percent==0,"invalid download numbers cannot overflow progress or imply negative sizes");
  return passed;
 }
 sealed class Server:IAsyncDisposable
 {
  readonly HttpListener listener=new();readonly CancellationTokenSource stop=new();readonly Task serving;int searches;
  public int Port{get;}public int Authenticated;public bool TokenInUrl;public string Query="",LastPath="";public ConcurrentDictionary<string,JsonElement> Last{get;}=new();
  public Server(){var probe=new TcpListener(IPAddress.Loopback,0);probe.Start();Port=((IPEndPoint)probe.LocalEndpoint).Port;probe.Stop();listener.Prefixes.Add($"http://127.0.0.1:{Port}/");listener.Start();serving=Accept();}
  async Task Accept(){try{while(!stop.IsCancellationRequested){var context=await listener.GetContextAsync().WaitAsync(stop.Token);_=Serve(context);}}catch(Exception error)when(error is OperationCanceledException or HttpListenerException or ObjectDisposedException){}}
  async Task Serve(HttpListenerContext context)
  {
   try
   {
    if(context.Request.RawUrl?.Contains("fixture-bearer",StringComparison.Ordinal)==true)TokenInUrl=true;
    if(context.Request.Headers["Authorization"]!="Bearer fixture-bearer-only"){context.Response.StatusCode=401;await Reply(context,"{}");return;}Interlocked.Increment(ref Authenticated);
    LastPath=context.Request.Url!.AbsolutePath;var action=LastPath.Split('/').Last();if(context.Request.HttpMethod=="POST"){using var reader=new StreamReader(context.Request.InputStream);Last[action]=Json(await reader.ReadToEndAsync(stop.Token));await Reply(context,"{\"ok\":true}");return;}
    const string row="{\"key\":\"radarr:10378\",\"title\":\"Big Buck Bunny\",\"type\":\"Movie\",\"minutes\":10,\"art_url\":\"/v1/torrents/art?key=radarr%3A10378\"}";
    string value=action switch
    {
     "status"=>"{\"enabled\":true,\"ready\":true}",
     "search"=>"{\"items\":["+row+(Interlocked.Increment(ref searches)==1?"],\"pending\":true}":","+row+"],\"pending\":false}"),
     "releases"=>"{\"versions\":[{\"id\":7,\"name\":\"Bunny.1080p\",\"size\":58000000,\"selection\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\",\"seeders\":18,\"leechers\":0},{\"id\":8,\"name\":\"Bunny.720p\",\"leechers\":null}]}",
     "progress"=>"{\"items\":[{\"title\":\"Big Buck Bunny\",\"percent\":42,\"state\":\"paused\",\"size\":58000000}]}",
     "finished"=>"{\"items\":["+row+"]}",
     "files"=>"{\"items\":[{\"id\":\"0123456789abcdef0123456789abcdef\",\"title\":\"Big Buck Bunny\",\"duration_seconds\":634,\"stream_url\":\"/v1/media/0123456789abcdef0123456789abcdef/stream\"}]}",
     _=>"{}"
    };
    if(action=="search"){Query=context.Request.QueryString["q"]??"";if(Query=="slow")await Task.Delay(10000,stop.Token);}
    await Reply(context,value);
   }
   catch(Exception error)when(error is OperationCanceledException or HttpListenerException or IOException or ObjectDisposedException){}
   finally{context.Response.Close();}
  }
  static async Task Reply(HttpListenerContext context,string json){var bytes=Encoding.UTF8.GetBytes(json);context.Response.ContentType="application/json";context.Response.ContentLength64=bytes.Length;await context.Response.OutputStream.WriteAsync(bytes);}
  public async ValueTask DisposeAsync(){stop.Cancel();listener.Close();await serving;stop.Dispose();}
 }
}
