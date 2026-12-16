using System.Collections.Concurrent;
using System.IO.Compression;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using MIPSdvr.Desktop;

static class Tests
{
 static int passed;
 static void Check(bool condition,string label){if(!condition)throw new Exception(label);Console.WriteLine("PASS "+label);passed++;}
 static async Task Reject<T>(Func<Task> action,string label)where T:Exception{try{await action();}catch(T){Check(true,label);return;}throw new Exception("Expected rejection: "+label);}
 static JsonElement Json(string text)=>JsonDocument.Parse(text).RootElement.Clone();
 public static async Task<int> Main(string[] args)
 {
  if(args.Length==4&&args[0]=="--serve-pc-fixture")return await PcFixtureHost.Run(args[1],args[2],args[3]);
  if(args.Length==1&&args[0]=="--startup-only"){Console.WriteLine($"{DesktopStartupTests.Run()} Desktop startup checks passed; user startup settings were not changed.");return 0;}
  if(args.Length==1&&args[0]=="--instance-only"){Console.WriteLine($"{await DesktopInstanceTests.Run()} Desktop instance checks passed.");return 0;}
  if(args.Length==1&&args[0]=="--torrents-only"){Console.WriteLine($"{await TorrentTests.Run()} Torrent checks passed.");return 0;}
  if(args.Length==1&&args[0]=="--notifications-only"){Console.WriteLine($"{DesktopNotificationTests.Run()} notification/theme checks passed without windows or user settings changes.");return 0;}
  if(args.Length==1&&args[0]=="--discord-only"){Console.WriteLine($"{await DiscordPresenceTests.Run()} Discord checks passed using private fake IPC only.");return 0;}
  if(args.Length==1&&args[0]=="--remote-display-only"){Console.WriteLine($"{await RemoteDisplayTests.Run()} Remote Display checks passed without a device.");return 0;}
  if(args.Length==2&&args[0]=="--remote-display-smoke")return await RemoteDisplayTests.Smoke(args[1]);
  if(args.Length==2&&args[0]=="--torrent-smoke")return await TorrentTests.Smoke(args[1]);
  string temporary=Path.Combine(Path.GetTempPath(),"mipsdvr-desktop-tests-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(temporary);
  try
  {
   await using var server=new Fixture();var device=new Device{Id="fixture",Name="Fixture DVR",Address="127.0.0.1",Port=server.Port};using var unpaired=new DeviceApi(device);
   Check(J.D(await unpaired.Get("v1/info"),"schema")==1,"public device information");
   await Reject<PairingRequiredException>(()=>unpaired.Get("v1/recordings"),"unpaired inventory rejected");
   var request=await unpaired.Post("v1/pair/request",new{client_name="test"});var pair=await unpaired.Post("v1/pair",new{request_id=J.S(request,"request_id"),code="123456",client_name="test"});device.Token=J.S(pair,"token");using var client=new DeviceApi(device);
   int partialRows=0;var ready=await client.Ready("v1/recordings",CancellationToken.None,p=>partialRows=J.Items(p,"items").Length,TimeSpan.FromMilliseconds(10));Check(partialRows==1&&J.Items(ready,"items").Length==2,"partial cached rows arrive before background refresh finishes");
   await Reject<HttpRequestException>(()=>client.Ready("v1/provider-error",CancellationToken.None),"provider error stays actionable rather than empty titles");
   using(var cancel=new CancellationTokenSource(60))await Reject<OperationCanceledException>(()=>client.Ready("v1/pending",cancel.Token,interval:TimeSpan.FromMilliseconds(10)),"pending inventory cancels promptly");
   await Reject<InvalidDataException>(()=>client.Get("v1/oversize"),"large JSON response bounded before allocation");
   await Reject<HttpRequestException>(()=>client.Get("v1/redirect"),"HTTP redirects are not followed");Check(!server.Paths.ContainsKey("/v1/leak"),"redirect destination never receives credentials");
   foreach(var address in new[]{"http://example.invalid/v1/file","//example.invalid/v1/file","http://person@127.0.0.1:"+server.Port+"/v1/file"})await Reject<InvalidDataException>(()=>Task.Run(()=>client.Resolve(address)),"same-origin media validation");
   string output=Path.Combine(temporary,"recording.mkv");long progress=0;await client.Download("v1/file",output,new InlineProgress(v=>progress=v.Done),CancellationToken.None);Check(File.ReadAllBytes(output).SequenceEqual(Fixture.Media)&&progress==Fixture.Media.Length,"recording bytes and real transfer progress");
   string upload=Path.Combine(temporary,"release.zip");File.WriteAllBytes(upload,new byte[]{1,2,3,4});var staged=await client.Upload(upload,new InlineProgress(_=>{}),CancellationToken.None);Check(J.P(staged,"staged").ValueKind==JsonValueKind.True&&server.Upload.SequenceEqual(new byte[]{1,2,3,4}),"OTA sends raw ZIP and stages without starting installation");
   var apk=await client.UploadApk(upload,new InlineProgress(_=>{}),CancellationToken.None);Check(J.S(apk,"id")=="apk-fixture"&&server.Upload.SequenceEqual(new byte[]{1,2,3,4})&&server.ApkContentType=="application/vnd.android.package-archive","APK upload keeps exact bytes and Android content type");Check(!server.Paths.ContainsKey("/v1/android/install-jobs"),"dropping an APK uploads for review without starting installation");
   await client.Post("v1/remote",new{key="PAUSE"});Check(server.Remote=="PAUSE","paired remote JSON contract");
   var offered=DeviceActions.From(await client.Ready("v1/media/action-id/actions",CancellationToken.None,interval:TimeSpan.FromMilliseconds(10)));Check(offered.PlayOnTiVo&&offered.DownloadToTiVo&&offered.WatchlistSupported,"details action availability comes from paired backend");
   await client.Post("v1/media/action-id/play-on-tivo",new{});await client.Post("v1/media/action-id/download-to-tivo",new{});Check(server.DevicePlays==1&&server.DeviceDownloads==1,"device play and DVR download use separate explicit routes");
   await client.Post("v1/media/action-id/watchlist",new{enabled=true});Check(DeviceActions.From(await client.Ready("v1/media/action-id/actions",CancellationToken.None,interval:TimeSpan.FromMilliseconds(10))).InWatchlist,"watchlist state refresh after add");await client.Post("v1/media/action-id/watchlist",new{enabled=false});Check(!DeviceActions.From(await client.Ready("v1/media/action-id/actions",CancellationToken.None,interval:TimeSpan.FromMilliseconds(10))).InWatchlist,"watchlist state refresh after remove");

   await using(var first=new PlaybackProxy(device,"v1/file"))
   await using(var second=new PlaybackProxy(device,"v1/file"))
   {
    using var http=new HttpClient();using var range=new HttpRequestMessage(HttpMethod.Get,first.Url);range.Headers.Range=new(2,5);using var response=await http.SendAsync(range);Check(response.StatusCode==HttpStatusCode.PartialContent&&(await response.Content.ReadAsByteArrayAsync()).SequenceEqual(Fixture.Media.Skip(2).Take(4)),"player proxy forwards byte ranges and auth");
    Check(!first.Url.ToString().Contains(device.Token!)&&first.Url!=second.Url,"independent player routes keep tokens out of URLs");Check((await http.GetByteArrayAsync(second.Url)).SequenceEqual(Fixture.Media),"second player transport remains independent");await first.DisposeAsync();await first.DisposeAsync();Check((await http.GetByteArrayAsync(second.Url)).Length==Fixture.Media.Length,"closing one player twice leaves the other working");
   }
   var media=MediaItem.From(Json("{\"id\":\"1\",\"title\":\"Series\",\"type\":\"Series\",\"children_url\":\"/v1/catalog?series_id=1\",\"file_name\":\"show.mkv\",\"season\":3,\"episode_number\":16,\"genres\":[\"Comedy\"],\"duration_seconds\":3661}"),true);Check(media.Type=="Series"&&media.ChildrenUrl.Length>0&&media.FileName.EndsWith(".mkv")&&media.SeasonEpisode.Contains("16")&&media.DurationText=="1:01:01","series, metadata and true container mapping");
   int partialVariants=0;var versions=await client.Ready("v1/media/group/variants",CancellationToken.None,p=>partialVariants=J.Items(p,"items").Length,TimeSpan.FromMilliseconds(10));var choices=J.Items(versions,"items").Select(item=>MediaItem.From(item,true)).ToArray();Check(partialVariants==1&&choices.Length==2,"provider variants preserve partial results while refreshing");Check(choices[1].Provider=="Fixture provider B"&&choices[1].StreamUrl=="/v1/media/variant-b/stream","provider selection uses its owner-specific media routes");
   var actions=DeviceActions.From(Json("{\"play_on_tivo\":true,\"download_to_tivo\":false,\"watchlist_supported\":true,\"in_watchlist\":true,\"wishlist_supported\":false}"));Check(actions.PlayOnTiVo&&!actions.DownloadToTiVo&&actions.WatchlistSupported&&actions.InWatchlist&&!actions.WishlistSupported,"device actions keep watchlist and WishList capabilities distinct");
   var available=new MediaItem{StreamUrl="/v1/media/id/stream",DownloadUrl="/v1/media/id/file"};var blocked=DeviceActions.From(Json("{\"stream_on_pc\":false,\"transfer_to_pc\":false}"));Check(!blocked.CanStream(available)&&!blocked.CanTransfer(available),"explicit PC playback and transfer policy overrides URLs");Check(new DeviceActions().CanStream(available)&&new DeviceActions().CanTransfer(available),"older API omitting PC policy keeps working URL fallback");Check(!new DeviceActions().CanStream(new())&&!new DeviceActions().CanTransfer(new()),"metadata-only titles never gain playable file actions");
   const string secret="fixture-only-secret";var protectedValue=Secrets.Protect(secret);Check(protectedValue!=secret&&Secrets.Unprotect(protectedValue)==secret,"Windows user-bound secret storage round trip");
   var profileRoot=Path.Combine(temporary,"profile-root");var currentProfile=Path.Combine(profileRoot,"OpenTiVo","Desktop");var legacyProfile=Path.Combine(profileRoot,"MIPSdvr","Desktop");
   Check(SettingsPaths.DesktopDirectory(profileRoot)==currentProfile,"new installs use the OpenTiVo settings directory");
   Directory.CreateDirectory(legacyProfile);File.WriteAllText(Path.Combine(legacyProfile,"settings.json"),"{}");Directory.CreateDirectory(currentProfile);
   Check(SettingsPaths.DesktopDirectory(profileRoot)==legacyProfile,"existing pairing settings stay readable when the new directory is empty");
   File.WriteAllText(Path.Combine(currentProfile,"settings.json"),"{}");Check(SettingsPaths.DesktopDirectory(profileRoot)==currentProfile,"populated current settings take precedence without overwriting legacy data");
   Check(LanDiscovery.DiscoveryPrefixes.Contains("MIPSDVR_DISCOVER")&&LanDiscovery.DiscoveryPrefixes.Contains("OPENTIVO_DISCOVER"),"new and existing appliance discovery contracts remain supported");
   Check(LanDiscovery.ParseDns(DnsPacket(),"192.0.2.12").Single().DisplayName=="Living Room DVR","native TiVo mDNS SRV and TXT mapping");
   foreach(var service in new[]{"_mipsdvr","_opentivo"})Check(!LanDiscovery.ParseDns(DnsPacket(service),"192.0.2.12").Single().IsNative,"current and legacy project mDNS remain API appliances: "+service);
   var random=new Random(42);for(int n=0;n<500;n++){var packet=new byte[random.Next(0,150)];random.NextBytes(packet);_=LanDiscovery.ParseDns(packet,"192.0.2.1").ToArray();_=LanDiscovery.PtrTargets(packet).ToArray();}Check(true,"malformed mDNS packets are bounded and ignored");
   await Reject<ArgumentException>(()=>NativeTiVo.Remote(device,"PAUSE\rIRCODE TIVO",CancellationToken.None),"native remote rejects command injection before connecting");
   string valid=Package(temporary,"valid.zip");await UpdateExport.Validate(valid);Check(true,"release manifest file length and SHA256 validated");
   await Reject<InvalidDataException>(()=>UpdateExport.Validate(Package(temporary,"bad-hash.zip",badHash:true)),"corrupt update checksum rejected");
   await Reject<InvalidDataException>(()=>UpdateExport.Validate(Package(temporary,"traversal.zip",unsafePath:true)),"unsafe update paths rejected without extracting");
   await Reject<InvalidDataException>(()=>Task.Run(()=>UpdateExport.ValidateExecutable(Environment.ProcessPath!)),"unrelated executable rejected before execution");
   passed+=await TorrentTests.Run();passed+=await DesktopInstanceTests.Run();passed+=DesktopAssetTests.Run(temporary);passed+=await DiscordPresenceTests.Run();passed+=await PcLibraryTests.Run(temporary);passed+=await RemoteDisplayTests.Run();
   Console.WriteLine($"{passed} checks passed. No device, native window or user settings were changed.");return 0;
  }
  catch(Exception error){Console.Error.WriteLine(error);return 1;}
  finally{var full=Path.GetFullPath(temporary);var parent=Path.GetFullPath(Path.GetTempPath());if(full.StartsWith(parent,StringComparison.OrdinalIgnoreCase)&&Path.GetFileName(full).StartsWith("mipsdvr-desktop-tests-",StringComparison.Ordinal))Directory.Delete(full,true);}
 }
 static string Package(string folder,string name,bool badHash=false,bool unsafePath=false)
 {
  var path=Path.Combine(folder,name);using var zip=ZipFile.Open(path,ZipArchiveMode.Create);var data=Encoding.UTF8.GetBytes("test signed payload");var file=unsafePath?"../escape":"application.tar.gz";using(var stream=zip.CreateEntry(file).Open())stream.Write(data);var manifest=JsonSerializer.Serialize(new{schema=1,version="0.1.0",files=new[]{new{path=file,size=data.Length,sha256=badHash?new string('0',64):Convert.ToHexString(SHA256.HashData(data))}}});using(var writer=new StreamWriter(zip.CreateEntry("update-release.json").Open()))writer.Write(manifest);using(var writer=new StreamWriter(zip.CreateEntry("update-release.sig").Open()))writer.Write("fixture signature; device validates trust");return path;
 }
 static byte[] DnsPacket(string service="_tivo-videos")
 {
  using var output=new MemoryStream();void U16(int n){output.WriteByte((byte)(n>>8));output.WriteByte((byte)n);}void Name(string name){foreach(var label in name.Split('.')){var data=Encoding.UTF8.GetBytes(label);output.WriteByte((byte)data.Length);output.Write(data);}output.WriteByte(0);}void Record(int kind,byte[] body){Name("Room."+service+"._tcp.local");U16(kind);U16(1);output.Write(new byte[]{0,0,0,60});U16(body.Length);output.Write(body);}
  output.Write(new byte[]{0,0,0x84,0,0,0,0,2,0,0,0,0});Record(33,new byte[]{0,0,0,0,1,187,4,(byte)'t',(byte)'i',(byte)'v',(byte)'o',5,(byte)'l',(byte)'o',(byte)'c',(byte)'a',(byte)'l',0});var text=Encoding.UTF8.GetBytes("machine=Living Room DVR");Record(16,new[]{(byte)text.Length}.Concat(text).ToArray());return output.ToArray();
 }
 sealed class InlineProgress(Action<(long Done,long Total)> action):IProgress<(long Done,long Total)>{public void Report((long Done,long Total) value)=>action(value);}
}

sealed class Fixture:IAsyncDisposable
{
 readonly TcpListener listener=new(IPAddress.Loopback,0);readonly CancellationTokenSource stop=new();int recordings;public int Port{get;}public byte[] Upload=[];public string Remote="",ApkContentType="";public int DevicePlays,DeviceDownloads;int actionReads,variantReads;public bool InWatchlist;public ConcurrentDictionary<string,int> Paths=new();public static readonly byte[] Media=Encoding.ASCII.GetBytes("fixture media for range and transfer verification");
 public Fixture(){listener.Start();Port=((IPEndPoint)listener.LocalEndpoint).Port;_=Accept();}
 async Task Accept(){try{while(!stop.IsCancellationRequested){var client=await listener.AcceptTcpClientAsync(stop.Token);_=Serve(client);}}catch(OperationCanceledException){}catch(SocketException){}}
 async Task Serve(TcpClient tcp)
 {
  using(tcp)try
  {
   var stream=tcp.GetStream();var raw=new List<byte>();var one=new byte[1];while(raw.Count<16384){if(await stream.ReadAsync(one,stop.Token)==0)return;raw.Add(one[0]);if(raw.Count>3&&raw.TakeLast(4).SequenceEqual(new byte[]{13,10,13,10}))break;}var lines=Encoding.ASCII.GetString(raw.ToArray()).Split("\r\n");var path=lines[0].Split(' ')[1];Paths.AddOrUpdate(path,1,(_,n)=>n+1);var headers=lines.Skip(1).Where(l=>l.Contains(':')).Select(l=>l.Split(':',2)).ToDictionary(p=>p[0],p=>p[1].Trim(),StringComparer.OrdinalIgnoreCase);int length=int.TryParse(headers.GetValueOrDefault("Content-Length"),out var size)?size:0;if(length>1_000_000)return;var body=new byte[length];await stream.ReadExactlyAsync(body,stop.Token);
   async Task Reply(int code,byte[] value,string extra=""){var header=Encoding.ASCII.GetBytes($"HTTP/1.1 {code} Fixture\r\nContent-Length: {value.Length}\r\nContent-Type: application/json\r\nConnection: close\r\n{extra}\r\n");await stream.WriteAsync(header,stop.Token);await stream.WriteAsync(value,stop.Token);}
   Task Json(int code,object value)=>Reply(code,Encoding.UTF8.GetBytes(JsonSerializer.Serialize(value)));
   if(path=="/v1/info"){await Json(200,new{schema=1,id="fixture",name="Fixture DVR"});return;}
   if(path=="/v1/pair/request"){await Json(200,new{request_id="request",expires_in=300});return;}
   if(path=="/v1/pair"){using var value=JsonDocument.Parse(body);await Json(value.RootElement.GetProperty("code").GetString()=="123456"?200:403,new{token="fixture-bearer",device_id="fixture"});return;}
   if(headers.GetValueOrDefault("Authorization")!="Bearer fixture-bearer"){await Json(401,new{error="Pair this computer"});return;}
   if(path=="/v1/recordings"){bool pending=Interlocked.Increment(ref recordings)==1;await Json(200,new{pending,items=Enumerable.Range(1,pending?1:2).Select(n=>new{id=n.ToString(),title="Title "+n}),total=2});return;}
   if(path=="/v1/pending"){await Json(200,new{pending=true,items=Array.Empty<object>()});return;}
   if(path=="/v1/provider-error"){await Json(200,new{pending=false,error="Provider unavailable",items=Array.Empty<object>()});return;}
   if(path=="/v1/oversize"){await stream.WriteAsync(Encoding.ASCII.GetBytes("HTTP/1.1 200 OK\r\nContent-Length: 20000000\r\nConnection: close\r\n\r\n"));return;}
   if(path=="/v1/redirect"){await Reply(302,[],"Location: http://127.0.0.1:"+Port+"/v1/leak\r\n");return;}
   if(path=="/v1/file"){if(headers.TryGetValue("Range",out var range)){var parts=range.Replace("bytes=","").Split('-');int from=int.Parse(parts[0]),to=int.Parse(parts[1]);await Reply(206,Media.Skip(from).Take(to-from+1).ToArray(),$"Content-Range: bytes {from}-{to}/{Media.Length}\r\n");}else await Reply(200,Media);return;}
   if(path=="/v1/updates"){Upload=body;await Json(200,new{staged=true,version="0.1.0",message="Confirm the update on your OpenTiVo"});return;}
   if(path=="/v1/android/apks"){Upload=body;ApkContentType=headers.GetValueOrDefault("Content-Type","");await Json(202,new{id="apk-fixture",installed=false});return;}
   if(path=="/v1/media/group/variants"){bool pending=Interlocked.Increment(ref variantReads)==1;await Json(200,new{pending,items=new[]{new{id="variant-a",title="One title",provider="Fixture provider A",stream_url="/v1/media/variant-a/stream"},new{id="variant-b",title="One title",provider="Fixture provider B",stream_url="/v1/media/variant-b/stream"}}.Take(pending?1:2)});return;}
   if(path=="/v1/media/action-id/actions"){if(Interlocked.Increment(ref actionReads)==1){await Json(200,new{pending=true});return;}await Json(200,new{play_on_tivo=true,download_to_tivo=true,watchlist_supported=true,in_watchlist=InWatchlist,wishlist_supported=false,download_state=DeviceDownloads>0?"queued":""});return;}
   if(path=="/v1/media/action-id/play-on-tivo"){DevicePlays++;await Json(202,new{message="Playing on your TiVo"});return;}
   if(path=="/v1/media/action-id/download-to-tivo"){DeviceDownloads++;await Json(202,new{message="Download queued"});return;}
   if(path=="/v1/media/action-id/watchlist"){using var value=JsonDocument.Parse(body);InWatchlist=value.RootElement.GetProperty("enabled").GetBoolean();await Json(200,new{ok=true});return;}
   if(path=="/v1/remote"){using var json=JsonDocument.Parse(body);Remote=json.RootElement.GetProperty("key").GetString()!;await Json(200,new{ok=true});return;}
   await Json(404,new{error="Unknown fixture endpoint"});
  }
  catch(Exception error)when(error is IOException or SocketException or OperationCanceledException or ObjectDisposedException){}
 }
 public ValueTask DisposeAsync(){stop.Cancel();listener.Stop();return ValueTask.CompletedTask;}
}
