using System.Diagnostics;
using System.IO.Compression;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Net.NetworkInformation;
using System.Net.Security;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.Json;
using System.Xml.Linq;

namespace MIPSdvr.Desktop;

public sealed class DeviceApi : IDisposable
{
 readonly Device device;readonly HttpClient http;readonly TimeSpan requestTimeout;
 public DeviceApi(Device device,TimeSpan? timeout=null){this.device=device;requestTimeout=timeout??TimeSpan.FromSeconds(25);http=new HttpClient(new HttpClientHandler{AllowAutoRedirect=false,UseProxy=false}){BaseAddress=device.BaseUri,Timeout=requestTimeout};if(device.Token is{Length:>0})http.DefaultRequestHeaders.Authorization=new("Bearer",device.Token);}
 public Uri Resolve(string value){if(!Uri.TryCreate(http.BaseAddress,value,out var uri)||uri.Scheme!=http.BaseAddress!.Scheme||uri.Host!=http.BaseAddress.Host||uri.Port!=http.BaseAddress.Port||uri.UserInfo.Length>0)throw new InvalidDataException("The device returned an external media address.");return uri;}
 public async Task<JsonElement> Get(string path,CancellationToken token=default,int maximum=16*1024*1024){using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(requestTimeout);token=deadline.Token;using var response=await http.GetAsync(Resolve(path),HttpCompletionOption.ResponseHeadersRead,token);return await Read(response,token,maximum);}
 public async Task<JsonElement> Ready(string path,CancellationToken token,Action<JsonElement>? partial=null,TimeSpan? interval=null)
 {
  while(true)
  {
   var response=await Get(path,token);token.ThrowIfCancellationRequested();bool pending=J.P(response,"pending").ValueKind==JsonValueKind.True;
   if(!pending)
   {
    var error=J.S(response,"error");if(error.Length>0&&J.Items(response,"items").Length==0&&J.Items(response,"channels").Length==0)throw new HttpRequestException(error);
    return response;
   }
   partial?.Invoke(response);await Task.Delay(interval??TimeSpan.FromSeconds(2),token);
  }
 }
 public async Task<JsonElement> Post(string path,object body,CancellationToken token=default){using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(requestTimeout);token=deadline.Token;using var request=new HttpRequestMessage(HttpMethod.Post,Resolve(path)){Content=new StringContent(JsonSerializer.Serialize(body),Encoding.UTF8,"application/json")};using var response=await http.SendAsync(request,HttpCompletionOption.ResponseHeadersRead,token);return await Read(response,token);}
 static async Task<JsonElement> Read(HttpResponseMessage response,CancellationToken token,int maximum=16*1024*1024){if(response.StatusCode==HttpStatusCode.Unauthorized)throw new PairingRequiredException("Pair this computer with the selected OpenTiVo.");if(!response.IsSuccessStatusCode){string error="";try{using var doc=JsonDocument.Parse(await BoundedText(response.Content,token,maximum));error=J.S(doc.RootElement,"message","error");}catch(JsonException){}throw new HttpRequestException(error.Length>0?error:$"The device returned HTTP {(int)response.StatusCode}.");}using var json=JsonDocument.Parse(await BoundedText(response.Content,token,maximum));return json.RootElement.Clone();}
 internal static async Task<string> BoundedText(HttpContent content,CancellationToken token,int maximum=16*1024*1024)
 {
  if(maximum<1||maximum>32*1024*1024)throw new ArgumentOutOfRangeException(nameof(maximum));if(content.Headers.ContentLength>maximum)throw new InvalidDataException("The device response is too large.");await using var input=await content.ReadAsStreamAsync(token);using var output=new MemoryStream();var buffer=new byte[32768];int count;while((count=await input.ReadAsync(buffer,token))>0){if(output.Length+count>maximum)throw new InvalidDataException("The device response is too large.");output.Write(buffer,0,count);}return Encoding.UTF8.GetString(output.ToArray());
 }
 public async Task<byte[]> Art(string path,CancellationToken token,TimeSpan? timeout=null){using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(timeout??TimeSpan.FromSeconds(20));token=deadline.Token;using var response=await http.GetAsync(Resolve(path),HttpCompletionOption.ResponseHeadersRead,token);response.EnsureSuccessStatusCode();if(response.Content.Headers.ContentLength>12*1024*1024)throw new InvalidDataException("Image is too large.");await using var source=await response.Content.ReadAsStreamAsync(token);using var output=new MemoryStream();var buffer=new byte[32768];int n;while((n=await source.ReadAsync(buffer,token))>0){if(output.Length+n>12*1024*1024)throw new InvalidDataException("Image is too large.");output.Write(buffer,0,n);}return output.ToArray();}
 public async Task Download(string path,string output,IProgress<(long Done,long Total)> progress,CancellationToken token){using var response=await http.GetAsync(Resolve(path),HttpCompletionOption.ResponseHeadersRead,token);response.EnsureSuccessStatusCode();await using var incoming=await response.Content.ReadAsStreamAsync(token);await using var outgoing=new FileStream(output,FileMode.CreateNew,FileAccess.Write,FileShare.None,1<<17,true);var total=response.Content.Headers.ContentLength??0;var buffer=new byte[1<<17];long done=0;int n;while((n=await incoming.ReadAsync(buffer,token))>0){await outgoing.WriteAsync(buffer.AsMemory(0,n),token);done+=n;progress.Report((done,total));}await outgoing.FlushAsync(token);}
 public async Task<JsonElement> Upload(string package,IProgress<(long Done,long Total)> progress,CancellationToken token){using var client=new HttpClient(new HttpClientHandler{AllowAutoRedirect=false,UseProxy=false}){BaseAddress=device.BaseUri,Timeout=Timeout.InfiniteTimeSpan};client.DefaultRequestHeaders.Authorization=new("Bearer",device.Token);await using var file=new FileStream(package,FileMode.Open,FileAccess.Read,FileShare.Read,1<<17,true);using var content=new ProgressContent(file,progress);using var response=await client.PostAsync("v1/updates",content,token);return await Read(response,token);}
 public async Task<JsonElement> UploadApk(string package,IProgress<(long Done,long Total)> progress,CancellationToken token)
 {
  using var client=new HttpClient(new HttpClientHandler{AllowAutoRedirect=false,UseProxy=false}){BaseAddress=device.BaseUri,Timeout=TimeSpan.FromMinutes(3)};client.DefaultRequestHeaders.Authorization=new("Bearer",device.Token);
  await using var file=new FileStream(package,FileMode.Open,FileAccess.Read,FileShare.Read,1<<17,true);using var content=new ProgressContent(file,progress);content.Headers.ContentType=new("application/vnd.android.package-archive");using var response=await client.PostAsync("v1/android/apks",content,token);return await Read(response,token);
 }
 public void Dispose()=>http.Dispose();
 class ProgressContent : HttpContent
 {
  readonly Stream source;readonly IProgress<(long,long)> progress;
  public ProgressContent(Stream stream,IProgress<(long,long)> progress){source=stream;this.progress=progress;Headers.ContentType=new("application/zip");Headers.ContentLength=stream.Length;}
  protected override bool TryComputeLength(out long length){length=source.Length;return true;}
  protected override Task SerializeToStreamAsync(Stream target,TransportContext? context)=>SerializeToStreamAsync(target,context,CancellationToken.None);
  protected override async Task SerializeToStreamAsync(Stream target,TransportContext? context,CancellationToken token){var buffer=new byte[1<<17];long done=0;int n;while((n=await source.ReadAsync(buffer,token))>0){await target.WriteAsync(buffer.AsMemory(0,n),token);done+=n;progress.Report((done,source.Length));}}
 }
}
public class PairingRequiredException(string message):Exception(message);

public static class LanDiscovery
{
 // Existing appliances retain their discovery contracts; query both generations.
 internal static readonly string[] DiscoveryPrefixes=["MIPSDVR_DISCOVER","OPENTIVO_DISCOVER"];
 static bool ProjectService(string name)=>name.Contains("._mipsdvr",StringComparison.OrdinalIgnoreCase)||name.Contains("._opentivo",StringComparison.OrdinalIgnoreCase);
 public static async Task Discover(Action<Device> found,CancellationToken token)
 {
  var nonce=Guid.NewGuid().ToString("N");
  using var udp=new UdpClient(AddressFamily.InterNetwork);udp.EnableBroadcast=true;udp.Client.Bind(new IPEndPoint(IPAddress.Any,0));
  var targets=new HashSet<IPAddress>{IPAddress.Broadcast};
  foreach(var nic in NetworkInterface.GetAllNetworkInterfaces().Where(n=>n.OperationalStatus==OperationalStatus.Up&&n.NetworkInterfaceType!=NetworkInterfaceType.Loopback))
   foreach(var address in nic.GetIPProperties().UnicastAddresses.Where(a=>a.Address.AddressFamily==AddressFamily.InterNetwork))
   {var ip=address.Address.GetAddressBytes();var mask=address.IPv4Mask.GetAddressBytes();targets.Add(new IPAddress(ip.Select((x,i)=>(byte)(x|~mask[i])).ToArray()));}
  foreach(var prefix in DiscoveryPrefixes)foreach(var address in targets)try{await udp.SendAsync(Encoding.ASCII.GetBytes(prefix+" 1 "+nonce+"\n"),new IPEndPoint(address,11440),token);}catch(SocketException){}
  var receivers=new[]{ReceiveOpen(udp,nonce,found,token),DiscoverMdns(found,token),DiscoverBeacon(found,token)};
  await Task.WhenAll(receivers);
 }
 static async Task ReceiveOpen(UdpClient udp,string nonce,Action<Device> found,CancellationToken token){while(!token.IsCancellationRequested){try{var packet=await udp.ReceiveAsync(token);if(packet.Buffer.Length>8192)continue;using var doc=JsonDocument.Parse(packet.Buffer);var e=doc.RootElement;var returned=J.S(e,"nonce");if(returned!=nonce)continue;if(J.D(e,"schema")!=1)continue;var id=J.S(e,"id");if(id.Length==0)continue;var port=(int)J.D(e,"api_port");if(port<1||port>65535)continue;found(new(){Id=id,Name=J.S(e,"name"),Address=packet.RemoteEndPoint.Address.ToString(),Port=port,Version=J.S(e,"version"),Capabilities=J.Items(e,"capabilities").Select(x=>x.ToString()).ToArray()});}catch(OperationCanceledException){break;}catch(JsonException){}catch(SocketException){break;}}}
 static byte[] DnsQuery(string name,int type=12){using var ms=new MemoryStream();ms.Write(new byte[]{0,0,0,0,0,1,0,0,0,0,0,0});foreach(var label in name.Split('.')){var bytes=Encoding.ASCII.GetBytes(label);ms.WriteByte((byte)bytes.Length);ms.Write(bytes);}ms.WriteByte(0);ms.Write(new byte[]{(byte)(type>>8),(byte)type,0,1});return ms.ToArray();}
 static async Task DiscoverMdns(Action<Device> found,CancellationToken token)
 {
  using var udp=new UdpClient(AddressFamily.InterNetwork);var queried=new HashSet<string>(StringComparer.OrdinalIgnoreCase);try{udp.Client.SetSocketOption(SocketOptionLevel.Socket,SocketOptionName.ReuseAddress,true);udp.Client.Bind(new IPEndPoint(IPAddress.Any,5353));udp.JoinMulticastGroup(IPAddress.Parse("224.0.0.251"));foreach(var type in new[]{"_tivo-device._tcp.local","_tivo-videos._tcp.local","_tivo-mindrpc._tcp.local","_mipsdvr._tcp.local","_opentivo._tcp.local"})await udp.SendAsync(DnsQuery(type),new IPEndPoint(IPAddress.Parse("224.0.0.251"),5353),token);while(!token.IsCancellationRequested){var packet=await udp.ReceiveAsync(token);foreach(var instance in PtrTargets(packet.Buffer)){if(queried.Count<64&&queried.Add(instance))await udp.SendAsync(DnsQuery(instance,255),new IPEndPoint(IPAddress.Parse("224.0.0.251"),5353),token);}foreach(var device in ParseDns(packet.Buffer,packet.RemoteEndPoint.Address.ToString()))found(device);}}catch(OperationCanceledException){}catch(SocketException){}
 }
 public static IEnumerable<string> PtrTargets(byte[] data)
 {
  var result=new List<string>();if(data.Length<12||data.Length>65535)return result;
  try
  {
   int U16(int at)=>(data[at]<<8)|data[at+1];
   string Name(ref int at,int depth=0){if(depth>12)throw new InvalidDataException();var labels=new List<string>();for(int n=0;n<128;n++){if(at>=data.Length)throw new InvalidDataException();int size=data[at++];if(size==0)return string.Join('.',labels);if((size&192)==192){if(at>=data.Length)throw new InvalidDataException();int pointer=((size&63)<<8)|data[at++];labels.Add(Name(ref pointer,depth+1));return string.Join('.',labels);}if(size>63||at+size>data.Length)throw new InvalidDataException();labels.Add(Encoding.UTF8.GetString(data,at,size));at+=size;}throw new InvalidDataException();}
   int offset=12,questions=U16(4),count=U16(6)+U16(8)+U16(10);if(questions>256||count>512)return result;for(int n=0;n<questions;n++){Name(ref offset);offset+=4;}
   for(int n=0;n<count;n++){Name(ref offset);if(offset+10>data.Length)break;int type=U16(offset),length=U16(offset+8);offset+=10;int end=offset+length;if(end>data.Length)break;if(type==12){int current=offset;var name=Name(ref current);if(name.Contains("._tivo",StringComparison.OrdinalIgnoreCase)||ProjectService(name))result.Add(name);}offset=end;}
  }catch(Exception error)when(error is IndexOutOfRangeException or InvalidDataException or ArgumentException){}return result;
 }
 public static IEnumerable<Device> ParseDns(byte[] data,string address)
 {
  var output=new List<Device>();if(data.Length<12||data.Length>65535)return output;
  try
  {
   int U16(int at)=>(data[at]<<8)|data[at+1];int offset=12;
   string Name(ref int at,int depth=0){if(depth>12)throw new InvalidDataException();var labels=new List<string>();for(var count=0;count<128;count++){if(at>=data.Length)throw new InvalidDataException();var size=data[at++];if(size==0)break;if((size&0xc0)==0xc0){if(at>=data.Length)throw new InvalidDataException();int jump=((size&63)<<8)|data[at++];labels.Add(Name(ref jump,depth+1));break;}if(size>63||at+size>data.Length)throw new InvalidDataException();labels.Add(Encoding.UTF8.GetString(data,at,size));at+=size;}return string.Join('.',labels);}
   int questions=U16(4),answers=U16(6)+U16(8)+U16(10);if(questions>256||answers>512)return output;
   for(int i=0;i<questions;i++){Name(ref offset);offset+=4;}
   var services=new Dictionary<string,(int Port,string Host)>();var texts=new Dictionary<string,Dictionary<string,string>>();
   for(int i=0;i<answers;i++){var name=Name(ref offset);if(offset+10>data.Length)break;int type=U16(offset),length=U16(offset+8);offset+=10;int end=offset+length;if(end>data.Length)break;
    if(type==33&&length>=6){int p=offset+6;services[name]=(U16(offset+4),Name(ref p));}
    if(type==16){var fields=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);for(int p=offset;p<end;){int size=data[p++];if(p+size>end)break;var text=Encoding.UTF8.GetString(data,p,size);p+=size;var parts=text.Split('=',2);if(parts.Length==2)fields[parts[0]]=parts[1];}texts[name]=fields;}offset=end;
   }
   foreach(var pair in services){if(!pair.Key.Contains("._tivo",StringComparison.OrdinalIgnoreCase)&&!ProjectService(pair.Key))continue;var fields=texts.GetValueOrDefault(pair.Key)??new();bool open=ProjectService(pair.Key);var label=pair.Key.Split("._",2)[0];output.Add(new(){Id=fields.GetValueOrDefault("identity")??fields.GetValueOrDefault("tsn")??"tivo:"+address,Name=fields.GetValueOrDefault("machine")??fields.GetValueOrDefault("name")??label,Address=address,Port=open?pair.Value.Port:443,IsNative=!open,Version=fields.GetValueOrDefault("version")??"",Capabilities=open?[]:["recordings","remote"]});}
  }catch(Exception e)when(e is IndexOutOfRangeException or ArgumentException or InvalidDataException){}return output;
 }
 static async Task DiscoverBeacon(Action<Device> found,CancellationToken token)
 {
  using var udp=new UdpClient(AddressFamily.InterNetwork);try{udp.Client.SetSocketOption(SocketOptionLevel.Socket,SocketOptionName.ReuseAddress,true);udp.Client.Bind(new IPEndPoint(IPAddress.Any,2190));udp.EnableBroadcast=true;var text=Encoding.UTF8.GetBytes("tivoconnect=1\nmethod=broadcast\nidentity=mipsdvr-desktop-"+Environment.MachineName+"\nmachine=OpenTiVo Desktop\nplatform=pc\nservices=\n");await udp.SendAsync(text,new IPEndPoint(IPAddress.Broadcast,2190),token);while(!token.IsCancellationRequested){var packet=await udp.ReceiveAsync(token);if(packet.Buffer.Length>8192)continue;var fields=Encoding.UTF8.GetString(packet.Buffer).Split('\n').Select(x=>x.Trim().Split('=',2)).Where(x=>x.Length==2).GroupBy(x=>x[0],StringComparer.OrdinalIgnoreCase).ToDictionary(x=>x.Key,x=>x.Last()[1],StringComparer.OrdinalIgnoreCase);if(!(fields.GetValueOrDefault("platform")??"").Contains("tcd",StringComparison.OrdinalIgnoreCase))continue;found(new(){Id=fields.GetValueOrDefault("identity")??"tivo:"+packet.RemoteEndPoint.Address,Name=fields.GetValueOrDefault("machine")??"TiVo DVR",Address=packet.RemoteEndPoint.Address.ToString(),Port=443,IsNative=true,Capabilities=["recordings","remote"]});}}catch(OperationCanceledException){}catch(SocketException){}
 }
 public static async Task<Device> Probe(string address,CancellationToken token)
 {
  if(!Uri.TryCreate(address.Contains("://")?address:"http://"+address,UriKind.Absolute,out var uri)||uri.UserInfo.Length>0||uri.Host.Length==0)throw new ArgumentException("Enter a device IP address or host name.");
  if(uri.Scheme=="tivo")return new Device{Id="tivo:"+uri.Host,Name="TiVo at "+uri.Host,Address=uri.Host,Port=443,IsNative=true,Capabilities=["recordings","remote"]};if(uri.Scheme is not("http" or "https"))throw new ArgumentException("Use an IP address, host name or tivo://address for a native TiVo.");
  var port=uri.IsDefaultPort?11440:uri.Port;var device=new Device{Address=uri.Host,Port=port};
  using var api=new DeviceApi(device);var info=await api.Get("v1/info",token);if(J.D(info,"schema")!=1)throw new InvalidDataException("This address did not identify an OpenTiVo device.");device.Id=J.S(info,"id");if(device.Id.Length==0)throw new InvalidDataException("The device did not return an identity.");device.Name=J.S(info,"name");device.Version=J.S(info,"version");device.Capabilities=J.Items(info,"capabilities").Select(x=>x.ToString()).ToArray();return device;
 }
}

public static class NativeTiVo
{
 public static async Task Remote(Device device,string key,CancellationToken token){if(!RemoteKeys.Contains(key))throw new ArgumentException("Unsupported remote key.");using var tcp=new TcpClient();await tcp.ConnectAsync(device.Address,31339,token);await tcp.GetStream().WriteAsync(Encoding.ASCII.GetBytes("IRCODE "+key+"\r"),token);}
 public static readonly HashSet<string> RemoteKeys=["UP","DOWN","LEFT","RIGHT","SELECT","TIVO","NOWSHOWING","GUIDE","LIVETV","CLEAR","ENTER","PLAY","PAUSE","CHANNELUP","CHANNELDOWN","INFO","EXIT","RED","GREEN","YELLOW","BLUE","RECORD","FORWARD","REVERSE","REPLAY","ADVANCE","THUMBSUP","THUMBSDOWN","FPSTOP","SLOW","ZOOM","ACTION_A","ACTION_B","ACTION_C","ACTION_D",..Enumerable.Range(0,10).Select(x=>"NUM"+x)];
 public static async Task<(string Pin,string Subject)> Certificate(Device device,CancellationToken token){using var tcp=new TcpClient();await tcp.ConnectAsync(device.Address,443,token);X509Certificate2? cert=null;await using var ssl=new SslStream(tcp.GetStream(),false,(_,c,_,_)=>{if(c!=null)cert=new(c);return true;});await ssl.AuthenticateAsClientAsync(new SslClientAuthenticationOptions{TargetHost=device.Address,EnabledSslProtocols=SslProtocols.None},token);if(cert==null)throw new InvalidDataException("The TiVo did not provide a certificate.");using(cert)return(Convert.ToHexString(SHA256.HashData(cert.RawData)),cert.Subject);}
 static HttpClient Client(Device device){if(string.IsNullOrEmpty(device.Mak)||string.IsNullOrEmpty(device.CertificatePin))throw new PairingRequiredException("Add this TiVo’s Media Access Key in Manage.");var handler=new HttpClientHandler{AllowAutoRedirect=false,UseProxy=false,Credentials=new NetworkCredential("tivo",device.Mak),ServerCertificateCustomValidationCallback=(_,certificate,_,_)=>certificate!=null&&Convert.ToHexString(SHA256.HashData(certificate.RawData)).Equals(device.CertificatePin,StringComparison.OrdinalIgnoreCase)};return new HttpClient(handler){Timeout=TimeSpan.FromSeconds(25)};}
 static string Value(XElement e,string name)=>e.Descendants().FirstOrDefault(x=>x.Name.LocalName==name)?.Value??"";
 public static async Task<List<MediaItem>> Recordings(Device device,CancellationToken token){using var client=Client(device);var all=new List<MediaItem>();for(int offset=0;offset<5000;offset+=100){var url=$"https://{device.Address}/TiVoConnect?Command=QueryContainer&Container=%2FNowPlaying&Recurse=Yes&ItemCount=100&AnchorOffset={offset}";using var response=await client.GetAsync(url,HttpCompletionOption.ResponseHeadersRead,token);if(response.StatusCode==HttpStatusCode.Unauthorized)throw new PairingRequiredException("The TiVo did not accept this Media Access Key.");response.EnsureSuccessStatusCode();var xml=XDocument.Parse(await DeviceApi.BoundedText(response.Content,token));var items=xml.Descendants().Where(x=>x.Name.LocalName=="Item").ToArray();foreach(var item in items){var content=Value(item,"ContentType");if(content.Contains("container"))continue;var duration=double.TryParse(Value(item,"Duration"),out var ms)?ms/1000:0;var size=long.TryParse(Value(item,"SourceSize"),out var count)?count:0;var capture=Value(item,"CaptureDate");DateTimeOffset? recorded=null;if(long.TryParse(capture,System.Globalization.NumberStyles.HexNumber,null,out var seconds))try{recorded=DateTimeOffset.FromUnixTimeSeconds(seconds);}catch(ArgumentOutOfRangeException){}var link=item.Descendants().FirstOrDefault(x=>x.Name.LocalName=="Content")?.Descendants().FirstOrDefault(x=>x.Name.LocalName=="Url")?.Value;all.Add(new(){Id=Value(item,"SourceId"),Title=Value(item,"Title"),Episode=Value(item,"EpisodeTitle"),Description=Value(item,"Description"),DurationSeconds=duration,SizeBytes=size,RecordedAt=recorded,Channel=Value(item,"SourceChannel")+" "+Value(item,"SourceStation"),DownloadUrl=link});}if(items.Length<100)break;}return all;}
 public static async Task Download(Device device,string url,string file,IProgress<(long,long)> progress,CancellationToken token){if(!Uri.TryCreate(url,UriKind.Absolute,out var uri)||uri.Host!=device.Address||uri.Scheme is not("https" or "http"))throw new InvalidDataException("TiVo returned an untrusted download address.");if(uri.Scheme=="http")uri=new UriBuilder(uri){Scheme="https",Port=443}.Uri;using var client=Client(device);client.Timeout=Timeout.InfiniteTimeSpan;using var response=await client.GetAsync(uri,HttpCompletionOption.ResponseHeadersRead,token);response.EnsureSuccessStatusCode();await using var incoming=await response.Content.ReadAsStreamAsync(token);await using var output=new FileStream(file,FileMode.CreateNew,FileAccess.Write,FileShare.None,1<<17,true);var bytes=new byte[1<<17];long done=0;int n;while((n=await incoming.ReadAsync(bytes,token))>0){await output.WriteAsync(bytes.AsMemory(0,n),token);done+=n;progress.Report((done,response.Content.Headers.ContentLength??0));}}
}

public static class UpdateExport
{
 public static async Task<string> Create(string executable,string directory,CancellationToken token)
 {
  ValidateExecutable(executable);
  Directory.CreateDirectory(directory);var output=Path.Combine(directory,"mipsdvr-update.zip");
  var info=new ProcessStartInfo(executable){UseShellExecute=false,CreateNoWindow=true};info.ArgumentList.Add("--export-update");info.ArgumentList.Add(output);
  using var timeout=CancellationTokenSource.CreateLinkedTokenSource(token);timeout.CancelAfter(TimeSpan.FromMinutes(3));
  using var process=Process.Start(info)??throw new InvalidOperationException("Could not open the media creation tool.");try{await process.WaitForExitAsync(timeout.Token);}catch(OperationCanceledException){try{process.Kill(true);}catch(InvalidOperationException){}if(!token.IsCancellationRequested)throw new TimeoutException("This media creation tool did not finish exporting an update. Select the latest MIPSdvr Media Creation Tool; older versions may not support desktop updates.");throw;}
  if(process.ExitCode!=0||!File.Exists(output)||new FileInfo(output).Length==0)throw new InvalidDataException("This media creation tool could not export a signed update. Select the latest MIPSdvr Media Creation Tool.");
  await Validate(output,token);return output;
 }
 public static async Task Validate(string output,CancellationToken token=default)
 {
  using var zip=ZipFile.OpenRead(output);if(zip.Entries.Count>512)throw new InvalidDataException("The update contains too many files.");var names=new HashSet<string>(StringComparer.Ordinal);long bytes=0;foreach(var entry in zip.Entries){var name=entry.FullName;if(name.Contains('\\')||name.Contains(':')||name.StartsWith('/')||name.Split('/').Any(p=>p is ".." or ".")||!names.Add(name))throw new InvalidDataException("The exported update has unsafe paths.");bytes+=entry.Length;if(bytes>2L*1024*1024*1024)throw new InvalidDataException("The update is too large.");}
  if(!names.Contains("update-release.json")||!names.Contains("update-release.sig"))throw new InvalidDataException("The export has no signed release manifest.");
  var manifestEntry=zip.GetEntry("update-release.json")!;if(manifestEntry.Length>262144)throw new InvalidDataException("The release manifest is too large.");using var manifest=JsonDocument.Parse(manifestEntry.Open());var files=J.Items(manifest.RootElement,"files");if(files.Length==0||J.S(manifest.RootElement,"version").Length==0||J.D(manifest.RootElement,"schema")!=1)throw new InvalidDataException("The release manifest is incomplete.");foreach(var item in files){var name=J.S(item,"path");var entry=zip.GetEntry(name)??throw new InvalidDataException("The update is incomplete.");if(entry.Length!=(long)J.D(item,"size"))throw new InvalidDataException("An update file has the wrong length.");await using var stream=entry.Open();var hash=Convert.ToHexString(await SHA256.HashDataAsync(stream,token));if(!hash.Equals(J.S(item,"sha256"),StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("An update file failed its checksum.");}
 }
 public static void ValidateExecutable(string executable)
 {
  if(!File.Exists(executable)||!Path.GetExtension(executable).Equals(".exe",StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("Choose an MIPSdvr Media Creation Tool executable.");
  var version=FileVersionInfo.GetVersionInfo(executable);
  // Earlier signed exporters remain valid inputs for upgrading existing appliances.
  if(!new[]{"MIPSdvr Media Creation Tool","OpenTiVo Media Creation Tool"}.Any(expected=>version.ProductName==expected&&version.FileDescription==expected&&string.Equals(Path.GetFileNameWithoutExtension(version.OriginalFilename),expected,StringComparison.Ordinal)))throw new InvalidDataException("This file does not identify itself as the MIPSdvr Media Creation Tool. Choose the original media tool executable.");
 }
}
