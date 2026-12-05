using System.Net;
using System.Net.Http;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using MIPSdvr.Desktop;

/// <summary>Like the WPF dispatcher: posted continuations run only when its own (here blocked) thread pumps.</summary>
sealed class UiThreadContext:SynchronizationContext{public override void Post(SendOrPostCallback callback,object? state){}public override SynchronizationContext CreateCopy()=>this;}

static class PcLibraryTests
{
 public static async Task<int> Run(string temporary)
 {
  int count=0;void Check(bool valid,string label){if(!valid)throw new Exception(label);Console.WriteLine("PASS "+label);count++;}
  // Deterministic: no watcher-triggered rescan may race an explicit one in these checks.
  PcLibraryManager.WatchDelay=TimeSpan.FromHours(1);
  async Task Reject(Func<Task> work,string label){try{await work();}catch(Exception error)when(error is InvalidDataException or IOException or ArgumentException or KeyNotFoundException){Check(true,label);return;}throw new Exception("Expected rejection: "+label);}
  var folder=Path.Combine(temporary,"pc-libraries");Directory.CreateDirectory(folder);
  // Regression: Desktop 0.2.0 opened to a white window on a PC's first run. The new key was saved with a
  // blocking wait on the WPF UI thread while the async write resumed on that same dispatcher.
  {var firstRun=Path.Combine(folder,"first-run");Exception? failure=null;var ui=new Thread(()=>{SynchronizationContext.SetSynchronizationContext(new UiThreadContext());try{using var created=new PcLibraryManager(firstRun);}catch(Exception error){failure=error;}}){IsBackground=true};ui.SetApartmentState(ApartmentState.STA);ui.Start();
   Check(ui.Join(TimeSpan.FromSeconds(20))&&failure==null&&File.Exists(Path.Combine(firstRun,"settings.json"))&&!Directory.EnumerateFiles(firstRun,"*.new").Any(),"first run on a UI thread saves its key without deadlocking");}var movies=Path.Combine(folder,"Movies");var shows=Path.Combine(folder,"Shows");var photos=Path.Combine(folder,"Photos");var music=Path.Combine(folder,"Music");foreach(var root in new[]{movies,shows,photos,music})Directory.CreateDirectory(root);
  var bytes=Encoding.ASCII.GetBytes("actual bounded fixture media bytes");await File.WriteAllBytesAsync(Path.Combine(movies,"Arrival (2016).mkv"),bytes);await File.WriteAllBytesAsync(Path.Combine(shows,"Example.Show.S01E02.mp4"),bytes);await File.WriteAllBytesAsync(Path.Combine(music,"Tagged song.mp3"),Id3());var image=Image();await File.WriteAllBytesAsync(Path.Combine(photos,"Photo.png"),image);
  using var manager=new PcLibraryManager(Path.Combine(folder,"state"));var movieRoot=await manager.AddAsync("movies","Movies",movies,CancellationToken.None);var showRoot=await manager.AddAsync("shows","TV Shows",shows,CancellationToken.None);var photoRoot=await manager.AddAsync("photos","Photos",photos,CancellationToken.None);var musicRoot=await manager.AddAsync("music","Music",music,CancellationToken.None);foreach(var root in manager.Libraries())await manager.RescanAsync(root.Definition.Id);
  var movie=manager.Browse(movieRoot.Id,"",0,100).Items.Single();Check(movie.Type=="Movie"&&movie.Title=="Arrival"&&movie.Year==2016,"explicit movie folder indexes title and year");
  var series=manager.Browse(showRoot.Id,"",0,100).Items.Single();var season=manager.Browse(showRoot.Id,series.Id,0,100).Items.Single();var episode=manager.Browse(showRoot.Id,season.Id,0,100).Items.Single();Check(series.Type=="Series"&&season.Type=="Season"&&episode.Type=="Episode"&&episode.SeriesTitle=="Example Show"&&episode.Season==1&&episode.Episode==2,"TV files group under series and season folders");
  var song=manager.Browse(musicRoot.Id,"",0,100).Items.Single();Check(song.Title=="Fixture Song"&&song.Artist=="Fixture Artist"&&song.Album=="Fixture Album"&&song.DurationSeconds==120,"music tags are read locally without an online account");
  var wire=JsonSerializer.Serialize(movie.Wire());Check(!wire.Contains(folder,StringComparison.OrdinalIgnoreCase)&&!wire.Contains("RelativePath")&&!wire.Contains("RootPath"),"library wire DTOs contain no Windows paths");Check(!File.ReadAllText(Path.Combine(folder,"state","settings.json")).Contains(manager.Token),"PC bearer is encrypted in persisted settings");
  await Reject(()=>Task.Run(()=>SafeLibraryFiles.Open(movieRoot,movie with{RelativePath="../private.mkv"}).Dispose()),"relative traversal rejected before file access");
  using var server=new PcMediaServer(manager,0);server.AllowTemporary(IPAddress.Loopback);using var client=new HttpClient(new HttpClientHandler{UseProxy=false}){BaseAddress=new Uri("http://127.0.0.1:"+server.Port+"/")};client.DefaultRequestHeaders.Authorization=new("Bearer",manager.Token);
  using(var info=JsonDocument.Parse(await client.GetStringAsync("v1/info"))){Check(info.RootElement.GetProperty("id").GetString()==manager.Id,"real PC HTTP server validates its private identity");Check(info.RootElement.GetProperty("name").GetString()==Environment.MachineName,"PC info reports the current Windows computer name");}
  using(var wrong=new HttpClient(new HttpClientHandler{UseProxy=false})){using var response=await wrong.GetAsync(client.BaseAddress+"v1/info");Check(response.StatusCode==HttpStatusCode.Forbidden,"PC info also requires the private bearer");}
  using(var origin=new HttpRequestMessage(HttpMethod.Get,"v1/libraries")){origin.Headers.Add("Origin","http://example.invalid");using var response=await client.SendAsync(origin);Check(response.StatusCode==HttpStatusCode.Forbidden,"browser-origin access is rejected");}
  using(var range=new HttpRequestMessage(HttpMethod.Get,"v1/items/"+movie.Id+"/stream")){range.Headers.Range=new(2,8);using var response=await client.SendAsync(range);Check(response.StatusCode==HttpStatusCode.PartialContent&&(await response.Content.ReadAsByteArrayAsync()).SequenceEqual(bytes.Skip(2).Take(7)),"real PC file streaming honors byte ranges");}
  using(var head=new HttpRequestMessage(HttpMethod.Head,"v1/items/"+movie.Id+"/file")){using var response=await client.SendAsync(head);Check(response.Content.Headers.ContentLength==bytes.Length&&(await response.Content.ReadAsByteArrayAsync()).Length==0,"PC HEAD returns real size without a body");}
  using(var range=new HttpRequestMessage(HttpMethod.Get,"v1/items/"+movie.Id+"/file")){range.Headers.TryAddWithoutValidation("Range","bytes=0-1,4-5");using var response=await client.SendAsync(range);Check(response.StatusCode==HttpStatusCode.RequestedRangeNotSatisfiable,"multi-range requests are rejected explicitly");}
  var moviePath=Path.Combine(movies,"Arrival (2016).mkv");async Task<string> Tag(){using var response=await client.GetAsync("v1/items/"+movie.Id+"/file");return response.Headers.ETag?.Tag??"";}
  async Task<(HttpStatusCode Code,byte[] Body)> Ranged(string tag){using var request=new HttpRequestMessage(HttpMethod.Get,"v1/items/"+movie.Id+"/stream");request.Headers.Range=new(2,8);request.Headers.TryAddWithoutValidation("If-Range",tag);using var response=await client.SendAsync(request);return(response.StatusCode,await response.Content.ReadAsByteArrayAsync());}
  var originalTag=await Tag();var stamp=File.GetLastWriteTimeUtc(moviePath);var replaced=Enumerable.Reverse(bytes).ToArray();await File.WriteAllBytesAsync(moviePath,replaced);File.SetLastWriteTimeUtc(moviePath,stamp);var replacedTag=await Tag();
  Check(originalTag.Length>2&&replacedTag.Length>2&&replacedTag!=originalTag&&new FileInfo(moviePath).Length==bytes.Length&&File.GetLastWriteTimeUtc(moviePath)==stamp,"same-size in-place replacement with a preserved timestamp changes the file ETag");
  var outdated=await Ranged(originalTag);Check(outdated.Code==HttpStatusCode.OK&&outdated.Body.SequenceEqual(replaced),"a stale If-Range returns the full replaced file with 200");
  var fresh=await Ranged(replacedTag);Check(fresh.Code==HttpStatusCode.PartialContent&&fresh.Body.SequenceEqual(replaced.Skip(2).Take(7)),"a matching If-Range resumes the replaced file with 206");
  var swap=moviePath+".swap";await File.WriteAllBytesAsync(swap,bytes);File.SetLastWriteTimeUtc(swap,stamp);File.Move(swap,moviePath,true);var swappedTag=await Tag();var afterSwap=await Ranged(replacedTag);Check(swappedTag.Length>2&&swappedTag!=replacedTag&&swappedTag!=originalTag&&afterSwap.Code==HttpStatusCode.OK&&afterSwap.Body.SequenceEqual(bytes),"an atomic same-size file swap also invalidates If-Range");
  using(var invalid=await client.GetAsync("v1/libraries/"+movieRoot.Id+"/items?parent_id="+series.Id))Check(invalid.StatusCode==HttpStatusCode.NotFound,"cross-library browse parents are rejected");
  var photo=manager.Browse(photoRoot.Id,"",0,100).Items.Single();var jpeg=await client.GetByteArrayAsync("v1/items/"+photo.Id+"/art");Check(jpeg.Length>4&&jpeg[0]==255&&jpeg[1]==216&&jpeg[^2]==255&&jpeg[^1]==217,"photo previews use a valid native JPEG format");
  var persisted=new PcLibraryPersistence(Path.Combine(folder,"state"));Check(persisted.State.Id==manager.Id&&persisted.Token==manager.Token&&(await persisted.LoadIndexAsync(movieRoot,CancellationToken.None))?.Items.Single().Id==movie.Id,"library identities and indexes persist across a restart");
  using(var cancel=new CancellationTokenSource()){cancel.Cancel();await RejectCancelled(()=>Task.Run(()=>LibraryScanner.Scan(movieRoot,manager.Token,[],null,cancel.Token)));Check(true,"folder indexing honors cancellation");}
  await manager.SetEnabledAsync(photoRoot.Id,false,CancellationToken.None);using(var off=await client.GetAsync("v1/items/"+photo.Id+"/art"))using(var listed=JsonDocument.Parse(await client.GetStringAsync("v1/libraries")))Check(off.StatusCode==HttpStatusCode.NotFound&&!manager.Enabled(photoRoot.Id)&&listed.RootElement.GetProperty("items").EnumerateArray().All(root=>root.GetProperty("id").GetString()!=photoRoot.Id)&&File.Exists(Path.Combine(photos,"Photo.png")),"turning a library off hides it and refuses its files without deleting them");
  Check(new PcLibraryPersistence(Path.Combine(folder,"state")).State.Libraries.Single(root=>root.Id==photoRoot.Id).Enabled==false,"a turned-off library stays off after a restart");
  await manager.SetEnabledAsync(photoRoot.Id,true,CancellationToken.None);for(var wait=0;wait<100&&manager.Libraries().Single(root=>root.Definition.Id==photoRoot.Id).Indexing;wait++)await Task.Delay(50);using(var on=await client.GetAsync("v1/items/"+photo.Id+"/art"))Check(on.StatusCode==HttpStatusCode.OK&&manager.Enabled(photoRoot.Id),"turning a library back on restores access to the same items");
  await manager.RemoveAsync(movieRoot.Id,CancellationToken.None);using(var stale=await client.GetAsync("v1/items/"+movie.Id+"/file"))Check(stale.StatusCode==HttpStatusCode.NotFound&&File.Exists(Path.Combine(movies,"Arrival (2016).mkv")),"removing a library revokes stale media without deleting source files");
  await manager.SetSharingAsync(false,CancellationToken.None);using(var stopped=await client.GetAsync("v1/libraries"))Check(stopped.StatusCode==HttpStatusCode.Forbidden,"stopping sharing denies existing authorized peers");
  await Registration(folder,bytes,Check);await Edges(folder,bytes,Check);
  LibraryDeviceSync.MetadataPolls=30;LibraryDeviceSync.MetadataPollDelay=TimeSpan.FromSeconds(2);PcLibraryManager.WatchDelay=TimeSpan.FromSeconds(2);
  return count;
 }
 static async Task Registration(string folder,byte[] bytes,Action<bool,string> Check)
 {
  var none=CancellationToken.None;LibraryDeviceSync.MetadataPollDelay=TimeSpan.FromMilliseconds(10);LibraryDeviceSync.MetadataPolls=3;
  var root=Path.Combine(folder,"registration");var movies=Path.Combine(root,"Movies");Directory.CreateDirectory(movies);foreach(var name in new[]{"Known (2001).mkv","Unknown.mkv","Twin.mkv","Missing.mkv"})await File.WriteAllBytesAsync(Path.Combine(movies,name),bytes);
  using var reg=new PcLibraryManager(Path.Combine(root,"state"));var library=await reg.AddAsync("movies","Movies",movies,none);await reg.RescanAsync(library.Id);
  using var server=new PcMediaServer(reg,0);await using var dvr=new PcDvrFixture();var target=new Device{Id="fixture-dvr",Name="Fixture DVR",Address="localhost",Port=dvr.Port,Token=PcDvrFixture.Bearer,Capabilities=["pc_libraries"]};
  var resolved=(await Dns.GetHostAddressesAsync("localhost")).Where(LibraryDeviceSync.Private).Select(PcMediaServer.Address).Distinct().ToArray();
  async Task<bool> Reaches(string host){using var http=new HttpClient(new HttpClientHandler{UseProxy=false}){BaseAddress=new Uri($"http://{host}:{server.Port}/"),Timeout=TimeSpan.FromSeconds(10)};http.DefaultRequestHeaders.Authorization=new("Bearer",reg.Token);try{using var response=await http.GetAsync("v1/info");return response.StatusCode==HttpStatusCode.OK;}catch(HttpRequestException){return false;}}
  reg.Persistence.State.Name="Stale renamed PC";await reg.Persistence.SaveAsync();
  await LibraryDeviceSync.RegisterAsync(reg,server,target,server.Port,none);var registered=reg.Peers().Single();
  Check(registered.Id==target.Id&&registered.AllAddresses.SequenceEqual(["::1"])&&!server.TemporaryValidated(IPAddress.IPv6Loopback)&&await Reaches("[::1]"),"registration persists the IPv6 peer the DVR actually validated from");Check(dvr.RegisteredName==Environment.MachineName&&reg.Name==Environment.MachineName,"registration names the PC by its current Windows computer name, not a stale saved name");
  Check(!resolved.Contains("127.0.0.1")||!await Reaches("127.0.0.1"),"exact-peer authorization still refuses resolved addresses the DVR did not use");
  dvr.CallBack=false;await LibraryDeviceSync.RegisterAsync(reg,server,target,server.Port,none);Check(reg.Peers().Single().AllAddresses.Order().SequenceEqual(resolved.Order()),"without an observed callback registration keeps only the resolved private DVR addresses");dvr.CallBack=true;await LibraryDeviceSync.RegisterAsync(reg,server,target,server.Port,none);
  await reg.SavePeerAsync(new(){Id="legacy",Address="::1"},none);await reg.RemovePeerAsync(target.Id,none);Check(await Reaches("[::1]"),"older single-address peer settings still authorize");await reg.RemovePeerAsync("legacy",none);await LibraryDeviceSync.RegisterAsync(reg,server,target,server.Port,none);
  PcLibraryItem Row(string file)=>reg.Libraries().Single().Items.Single(item=>item.FileName==file);
  await LibraryDeviceSync.MetadataAsync(reg,target,null,none);var known=Row("Known (2001).mkv");
  Check(known.MetadataStatus=="matched"&&known.Title=="Known Title"&&known.Year==2001&&known.Description=="Fixture description","matched metadata without a year keeps the parsed year");
  Check(Row("Unknown.mkv").MetadataStatus=="unmatched"&&Row("Unknown.mkv").MetadataDeviceId==target.Id&&Row("Twin.mkv").MetadataStatus=="ambiguous"&&Row("Twin.mkv").MetadataDeviceId==target.Id&&Row("Missing.mkv").MetadataDeviceId==""&&Row("Missing.mkv").MetadataAttempts==1,"unmatched and ambiguous replies are marked attempted; skipped rows count one attempt");
  await LibraryDeviceSync.MetadataAsync(reg,target,null,none);await LibraryDeviceSync.MetadataAsync(reg,target,null,none);var posts=dvr.MetadataPosts;await LibraryDeviceSync.MetadataAsync(reg,target,null,none);
  Check(Row("Missing.mkv").MetadataDeviceId==target.Id&&Row("Missing.mkv").MetadataAttempts==3&&dvr.Lookups["Missing"]==1+2*LibraryDeviceSync.MetadataPolls&&dvr.Lookups["Unknown"]==1&&dvr.Lookups["Twin"]==1&&dvr.Lookups["Known"]==1&&dvr.MetadataPosts==posts,"metadata retries are bounded per title and answered titles are not retried");
  async Task Reset(){await reg.UpdateMetadataAsync(library.Id,item=>item.FileName=="Unknown.mkv"?item with{MetadataDeviceId="",MetadataAttempts=0}:item,none);}
  await Reset();dvr.Pending=true;posts=dvr.MetadataPosts;for(var pass=0;pass<4;pass++)await LibraryDeviceSync.MetadataAsync(reg,target,null,none);
  Check(dvr.MetadataPosts==posts+9&&Row("Unknown.mkv").MetadataDeviceId==target.Id&&Row("Unknown.mkv").MetadataAttempts==3,"pending metadata replies are polled a bounded number of times and passes stop after the limit");
  await Reset();var run=reg.BeginMetadata(none);Check(run!=null&&reg.MetadataRunning&&reg.BeginMetadata(none)==null,"only one metadata pass runs at a time");
  LibraryDeviceSync.MetadataPolls=50;LibraryDeviceSync.MetadataPollDelay=TimeSpan.FromMilliseconds(100);var lookup=LibraryDeviceSync.MetadataAsync(reg,target,null,run!.Token);await Task.Delay(250);reg.CancelMetadata();bool cancelled=false;try{await lookup;}catch(OperationCanceledException){cancelled=true;}reg.EndMetadata(run);
  Check(cancelled&&reg.MetadataCancelled&&!reg.MetadataRunning&&reg.BeginMetadata(none)==null&&Row("Unknown.mkv").MetadataAttempts==0&&Row("Unknown.mkv").MetadataDeviceId=="","cancelling metadata stops the pass, records no attempt and holds automatic passes");
  reg.ResumeMetadata();var again=reg.BeginMetadata(none);Check(again!=null&&!reg.MetadataCancelled,"Refresh metadata resumes lookups after a cancel");reg.EndMetadata(again!);
  await LibraryDeviceSync.UnregisterAsync(reg,target,none);Check(reg.Peers().Length==0&&!await Reaches("[::1]"),"unregistering removes the saved peer and its access");
 }
 static async Task Edges(string folder,byte[] bytes,Action<bool,string> Check)
 {
  var none=CancellationToken.None;var root=Path.Combine(folder,"edge");var state=Path.Combine(root,"state");var churn=Path.Combine(root,"Churn");var locked=Path.Combine(root,"Locked");Directory.CreateDirectory(churn);Directory.CreateDirectory(locked);
  for(var n=0;n<20;n++)await File.WriteAllBytesAsync(Path.Combine(churn,$"Film {n} (2001).mkv"),bytes);foreach(var name in new[]{"A.mp3","B.mp3"})await File.WriteAllBytesAsync(Path.Combine(locked,name),Id3());
  using var edge=new PcLibraryManager(state);PcLibrarySnapshot Snapshot(string id)=>edge.Libraries().Single(library=>library.Definition.Id==id);async Task Idle(string id){for(var wait=0;wait<200&&Snapshot(id).Indexing;wait++)await Task.Delay(25);}
  var steady=await edge.AddAsync("movies","Steady",churn,none);Check(edge.Watching(steady.Id),"adding a library starts its folder watcher");
  await Task.WhenAll(Enumerable.Range(0,6).Select(_=>edge.RescanAsync(steady.Id)));Check(!Snapshot(steady.Id).Indexing&&Snapshot(steady.Id).Error.Length==0&&Snapshot(steady.Id).MediaCount==20,"concurrent rescans of one library settle on one complete index");
  var doomed=await edge.AddAsync("shows","Doomed",churn,none);var race=new List<Task>();for(var n=0;n<4;n++)race.Add(edge.RescanAsync(doomed.Id));race.Add(edge.RemoveAsync(doomed.Id,none));for(var n=0;n<4;n++)race.Add(edge.RescanAsync(doomed.Id));await Task.WhenAll(race);await Task.Delay(200);
  Check(edge.Libraries().All(library=>library.Definition.Id!=doomed.Id)&&!edge.Watching(doomed.Id)&&!File.Exists(edge.Persistence.IndexPath(doomed.Id))&&new PcLibraryPersistence(state).State.Libraries.All(library=>library.Id!=doomed.Id),"rescans racing a remove neither throw nor resurrect the removed library");
  await edge.SetEnabledAsync(steady.Id,false,none);var watchingOff=edge.Watching(steady.Id);await edge.SetEnabledAsync(steady.Id,true,none);await Idle(steady.Id);Check(!watchingOff&&edge.Watching(steady.Id),"turning a library off disposes its watcher and turning it on restores it");
  var music=await edge.AddAsync("music","Locked",locked,none);await edge.RescanAsync(music.Id);var b=Path.Combine(locked,"B.mp3");var c=Path.Combine(locked,"C.mp3");await File.WriteAllBytesAsync(b,Id3().Concat(new byte[64]).ToArray());await File.WriteAllBytesAsync(c,Id3());
  using(new FileStream(b,FileMode.Open,FileAccess.ReadWrite,FileShare.None))using(new FileStream(c,FileMode.Open,FileAccess.ReadWrite,FileShare.None))await edge.RescanAsync(music.Id);var partial=Snapshot(music.Id);
  Check(!partial.Indexing&&partial.Error.Length>0&&partial.Items.Any(item=>item.FileName=="A.mp3")&&partial.Items.Any(item=>item.FileName=="B.mp3")&&partial.Items.All(item=>item.FileName!="C.mp3"),"a locked file is skipped without failing the scan and its cached entry is kept");
  await edge.RescanAsync(music.Id);Check(Snapshot(music.Id).Error.Length==0&&Snapshot(music.Id).MediaCount==3,"the next rescan indexes files once they are readable");
  var settings=Path.Combine(state,"settings.json");var saved=await File.ReadAllBytesAsync(settings);var roots=edge.Libraries().Length;var peers=edge.Peers().Length;var extra=Path.Combine(root,"Extra");Directory.CreateDirectory(extra);
  async Task<bool> Fails(Func<Task> work){try{await work();return false;}catch(IOException){return true;}}
  File.SetAttributes(settings,FileAttributes.ReadOnly);
  try
  {
   bool add=await Fails(()=>edge.AddAsync("photos","Extra",extra,none)),rename=await Fails(()=>edge.RenameAsync(steady.Id,"Renamed",none)),off=await Fails(()=>edge.SetEnabledAsync(steady.Id,false,none)),remove=await Fails(()=>edge.RemoveAsync(steady.Id,none)),peer=await Fails(()=>edge.SavePeerAsync(new(){Id="peer",Address="192.168.1.2"},none)),sharing=await Fails(()=>edge.SetSharingAsync(false,none));
   Check(add&&rename&&off&&remove&&peer&&sharing,"read-only settings make every library change report an error");var kept=Snapshot(steady.Id);
   Check(edge.Libraries().Length==roots&&edge.Persistence.State.Libraries.Count==roots&&kept.Definition.Name=="Steady"&&kept.Definition.Enabled&&edge.Watching(steady.Id)&&edge.Peers().Length==peers&&edge.SharingEnabled&&edge.Browse(steady.Id,"",0,100).Total==20,"failed saves roll back in-memory library, peer and sharing state");
   Check((await File.ReadAllBytesAsync(settings)).SequenceEqual(saved)&&!Directory.EnumerateFiles(state,"*.new").Any(),"failed saves leave the settings file intact with no partial files");
  }
  finally{File.SetAttributes(settings,FileAttributes.Normal);}
  await edge.RenameAsync(steady.Id,"Renamed",none);Check(new PcLibraryPersistence(state).State.Libraries.Single(library=>library.Id==steady.Id).Name=="Renamed","settings save normally once writable again");
  await edge.RemoveAsync(steady.Id,none);Check(!edge.Watching(steady.Id)&&!File.Exists(edge.Persistence.IndexPath(steady.Id))&&File.Exists(Path.Combine(churn,"Film 0 (2001).mkv")),"removing a library disposes its watcher and deletes only its cached index");
 }
 static async Task RejectCancelled(Func<Task> task){try{await task();}catch(OperationCanceledException){return;}throw new Exception("Cancellation did not stop indexing.");}
 static byte[] Image(){var bitmap=BitmapSource.Create(4,4,96,96,PixelFormats.Rgb24,null,Enumerable.Repeat((byte)80,48).ToArray(),12);var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bitmap));using var output=new MemoryStream();encoder.Save(output);return output.ToArray();}
 static byte[] Id3()
 {
  using var frames=new MemoryStream();foreach(var (id,value) in new[]{("TIT2","Fixture Song"),("TPE1","Fixture Artist"),("TALB","Fixture Album"),("TLEN","120000")}){var text=new[]{(byte)3}.Concat(Encoding.UTF8.GetBytes(value)).ToArray();frames.Write(Encoding.ASCII.GetBytes(id));frames.Write(new byte[]{0,0,0,(byte)text.Length,0,0});frames.Write(text);}int size=(int)frames.Length;return new byte[]{(byte)'I',(byte)'D',(byte)'3',3,0,0,(byte)((size>>21)&127),(byte)((size>>14)&127),(byte)((size>>7)&127),(byte)(size&127)}.Concat(frames.ToArray()).ToArray();
 }
}
sealed class PcDvrFixture:IAsyncDisposable
{
 // Owned loopback stand-in for the appliance's PC library routes; it calls the PC back from the request's own peer like the real appliance.
 readonly TcpListener listener=new(IPAddress.IPv6Loopback,0);readonly CancellationTokenSource stop=new();public const string Bearer="dvr-fixture-bearer";public int Port{get;}
 public volatile bool CallBack=true,Pending;public string RegisteredName="";public int MetadataPosts;public readonly System.Collections.Concurrent.ConcurrentDictionary<string,int> Lookups=new();
 public PcDvrFixture(){listener.Start();Port=((IPEndPoint)listener.LocalEndpoint).Port;_=Accept();}
 async Task Accept(){try{while(!stop.IsCancellationRequested)_=Serve(await listener.AcceptTcpClientAsync(stop.Token));}catch(Exception error)when(error is OperationCanceledException or SocketException or ObjectDisposedException){}}
 async Task Serve(TcpClient tcp)
 {
  using(tcp)try
  {
   var stream=tcp.GetStream();var raw=new List<byte>();var one=new byte[1];while(raw.Count<16384){if(await stream.ReadAsync(one,stop.Token)==0)return;raw.Add(one[0]);if(raw.Count>3&&raw[^4]==13&&raw[^3]==10&&raw[^2]==13&&raw[^1]==10)break;}
   var lines=Encoding.ASCII.GetString(raw.ToArray()).Split("\r\n");var path=lines[0].Split(' ')[1];var headers=lines.Skip(1).Where(line=>line.Contains(':')).Select(line=>line.Split(':',2)).ToDictionary(pair=>pair[0],pair=>pair[1].Trim(),StringComparer.OrdinalIgnoreCase);var body=new byte[int.TryParse(headers.GetValueOrDefault("Content-Length"),out var size)&&size<1_000_000?size:0];await stream.ReadExactlyAsync(body,stop.Token);
   async Task Json(int code,object value){var data=JsonSerializer.SerializeToUtf8Bytes(value);await stream.WriteAsync(Encoding.ASCII.GetBytes($"HTTP/1.1 {code} Fixture\r\nContent-Length: {data.Length}\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n"),stop.Token);await stream.WriteAsync(data,stop.Token);}
   if(headers.GetValueOrDefault("Authorization")!="Bearer "+Bearer){await Json(401,new{error="Pair this computer"});return;}
   using var json=JsonDocument.Parse(body.Length>0?body:"{}"u8.ToArray());var request=json.RootElement;
   if(path=="/v1/pc-libraries/register")
   {
    RegisteredName=request.GetProperty("name").GetString()??"";if(!CallBack){await Json(200,new{registered=true});return;}
    var peer=((IPEndPoint)tcp.Client.RemoteEndPoint!).Address;var host=peer.IsIPv4MappedToIPv6?peer.MapToIPv4().ToString():peer.AddressFamily==AddressFamily.InterNetworkV6?"["+peer+"]":peer.ToString();
    using var http=new HttpClient(new HttpClientHandler{UseProxy=false}){BaseAddress=new Uri($"http://{host}:{request.GetProperty("port").GetInt32()}/"),Timeout=TimeSpan.FromSeconds(10)};http.DefaultRequestHeaders.Authorization=new("Bearer",request.GetProperty("token").GetString());
    using var info=JsonDocument.Parse(await http.GetStringAsync("v1/info"));var valid=info.RootElement.GetProperty("id").GetString()==request.GetProperty("id").GetString();await Json(valid?200:502,new{registered=valid});return;
   }
   if(path=="/v1/pc-libraries/unregister"){await Json(200,new{ok=true});return;}
   if(path=="/v1/pc-libraries/metadata")
   {
    Interlocked.Increment(ref MetadataPosts);var items=request.GetProperty("items").EnumerateArray().Select(item=>(Id:item.GetProperty("id").GetString()!,Title:item.GetProperty("title").GetString()!)).ToArray();foreach(var item in items)Lookups.AddOrUpdate(item.Title,1,(_,n)=>n+1);
    if(Pending){await Json(200,new{pending=true,items=Array.Empty<object>()});return;}
    await Json(200,new{items=items.Where(item=>item.Title!="Missing").Select(item=>item.Title switch{"Known"=>(object)new{id=item.Id,metadata_status="matched",title="Known Title",description="Fixture description"},"Twin"=>new{id=item.Id,metadata_status="ambiguous"},_=>new{id=item.Id,metadata_status="unmatched"}})});return;
   }
   await Json(404,new{error="Unknown fixture endpoint"});
  }
  catch(Exception error)when(error is IOException or SocketException or OperationCanceledException or ObjectDisposedException or HttpRequestException or JsonException){}
 }
 public ValueTask DisposeAsync(){stop.Cancel();listener.Stop();return ValueTask.CompletedTask;}
}
