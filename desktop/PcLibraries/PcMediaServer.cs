using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace MIPSdvr.Desktop;

public sealed class PcMediaServer:IDisposable
{
 readonly PcLibraryManager libraries;readonly LibraryArtwork artwork;readonly TcpListener listener;readonly CancellationTokenSource stop=new();readonly SemaphoreSlim capacity=new(12);readonly object peersLock=new();readonly HashSet<string> temporaryPeers=[],validatedPeers=[];int disposed;
 public int Port{get;}public event Action<string>? Status;
 public PcMediaServer(PcLibraryManager libraries,int port=11441)
 {
  this.libraries=libraries;artwork=new(libraries);listener=new(IPAddress.IPv6Any,port);listener.Server.DualMode=true;listener.Start();Port=((IPEndPoint)listener.LocalEndpoint).Port;_=Accept();
 }
 internal static string Address(IPAddress address)=>address.IsIPv4MappedToIPv6?address.MapToIPv4().ToString():address.ToString();
 public void AllowTemporary(IPAddress address){var value=Address(address);lock(peersLock){temporaryPeers.Add(value);validatedPeers.Remove(value);}}
 public void RemoveTemporary(IPAddress address){var value=Address(address);lock(peersLock){temporaryPeers.Remove(value);validatedPeers.Remove(value);}}
 /// True once this temporarily allowed exact peer has presented the PC key, i.e. the DVR really connected from it.
 public bool TemporaryValidated(IPAddress address){var value=Address(address);lock(peersLock)return temporaryPeers.Contains(value)&&validatedPeers.Contains(value);}
 bool Allowed(IPAddress address){var value=Address(address);lock(peersLock)if(temporaryPeers.Contains(value))return true;return libraries.Peers().Any(peer=>peer.AllAddresses.Any(text=>IPAddress.TryParse(text,out var saved)&&LibraryDeviceSync.Private(saved)&&Address(saved)==value));}
 async Task Accept()
 {
  try{while(!stop.IsCancellationRequested){var tcp=await listener.AcceptTcpClientAsync(stop.Token);if(!await capacity.WaitAsync(0,stop.Token)){tcp.Dispose();continue;}_=Serve(tcp);}}
  catch(Exception error)when(error is OperationCanceledException or SocketException or ObjectDisposedException){}
 }
 async Task Serve(TcpClient tcp)
 {
  bool writing=false;using(tcp)try
  {
   if(tcp.Client.RemoteEndPoint is not IPEndPoint initialPeer||!Allowed(initialPeer.Address))return;
   using var deadline=CancellationTokenSource.CreateLinkedTokenSource(stop.Token);deadline.CancelAfter(TimeSpan.FromSeconds(10));var stream=tcp.GetStream();var request=await Request.Read(stream,deadline.Token);bool head=request.Method=="HEAD";
   if(request.Method is not("GET" or "HEAD")){writing=true;await Reply(stream,405,[],"application/json",head,"Allow: GET, HEAD\r\n",deadline.Token);return;}
   if(!libraries.SharingEnabled||tcp.Client.RemoteEndPoint is not IPEndPoint peer||!Allowed(peer.Address)||request.Headers.ContainsKey("Origin")||!Authorize(request.Headers.GetValueOrDefault("Authorization"))){writing=true;await Error(stream,403,"PC library access is not authorized.",head,deadline.Token);return;}
   {var seen=Address(peer.Address);lock(peersLock)if(temporaryPeers.Contains(seen))validatedPeers.Add(seen);}
   deadline.CancelAfter(TimeSpan.FromHours(12));var token=deadline.Token;var path=request.Path;
   // This protocol identifier is a compatibility contract with existing DVRs.
   if(path=="/v1/info"){writing=true;await Json(stream,new{schema=1,id=libraries.Id,name=libraries.Name,protocol="opentivo-pc-library-v1",capabilities=libraries.Libraries().Where(root=>root.Definition.Enabled).Select(root=>root.Definition.Kind).Distinct().ToArray()},head,token);return;}
   if(path=="/v1/libraries"){writing=true;await Json(stream,new{items=libraries.Libraries().Where(root=>root.Definition.Enabled).Select(root=>root.Wire())},head,token);return;}
   var browse=Regex.Match(path,@"^/v1/libraries/([0-9a-f]{32})/items$");
   if(browse.Success)
   {
    int offset=Number(request.Query,"offset",0),limit=Number(request.Query,"limit",100);var parent=request.Query.GetValueOrDefault("parent_id")??"";if(parent.Length>0&&!PcLibraryKinds.IsId(parent))throw new ArgumentException();var page=libraries.Browse(browse.Groups[1].Value,parent,offset,limit);writing=true;await Json(stream,new{items=page.Items.Select(item=>item.Wire()),total=page.Total,pending=page.Pending},head,token);return;
   }
   var itemPath=Regex.Match(path,@"^/v1/items/([0-9a-f]{32})(?:/(stream|file|art))?$");
   if(!itemPath.Success){writing=true;await Error(stream,404,"The requested library item was not found.",head,token);return;}
   var current=libraries.Resolve(itemPath.Groups[1].Value);var action=itemPath.Groups[2].Value;
   if(action.Length==0){writing=true;await Json(stream,current.Item.Wire(),head,token);return;}
   if(action=="art"){var image=await artwork.GetAsync(current.Item,token);writing=true;await Bytes(stream,image,"image/jpeg",request,token);return;}
   if(current.Item.IsFolder)throw new KeyNotFoundException();await using var media=SafeLibraryFiles.Open(current.Library,current.Item);long length=media.Length;var etag=SafeLibraryFiles.ETag(media,current.Item.Id);
   if(request.Headers.GetValueOrDefault("If-None-Match")==etag&&!request.Headers.ContainsKey("Range")){writing=true;await Reply(stream,304,[],PcLibraryKinds.Mime("."+current.Item.Container),head,"ETag: "+etag+"\r\n",token);return;}
   string? range=request.Headers.GetValueOrDefault("Range");if(request.Headers.TryGetValue("If-Range",out var ifRange)&&ifRange!=etag)range=null;var interval=ByteRange.Parse(range,length);
   if(!interval.Valid){writing=true;await Reply(stream,416,[],"application/octet-stream",head,$"Content-Range: bytes */{length}\r\n",token);return;}
   string extras="Accept-Ranges: bytes\r\nETag: "+etag+"\r\n"+(interval.Partial?$"Content-Range: bytes {interval.Start}-{interval.End}/{length}\r\n":"")+"Content-Disposition: "+(action=="file"?"attachment":"inline")+"; filename*=UTF-8''"+Uri.EscapeDataString(current.Item.FileName)+"\r\n";
   writing=true;await Headers(stream,interval.Partial?206:200,interval.Length,PcLibraryKinds.Mime("."+current.Item.Container),extras,token);if(head)return;media.Position=interval.Start;var buffer=new byte[131072];long remaining=interval.Length;
   while(remaining>0){if(!libraries.SharingEnabled||!libraries.Enabled(current.Library.Id))return;int count=await media.ReadAsync(buffer.AsMemory(0,(int)Math.Min(buffer.Length,remaining)),token);if(count==0)break;await stream.WriteAsync(buffer.AsMemory(0,count),token);remaining-=count;}
  }
  catch(Exception error)when(error is InvalidDataException or IOException or SocketException or OperationCanceledException or ObjectDisposedException or ArgumentException or KeyNotFoundException or NotSupportedException or FormatException)
  {
   // Never return exception messages: they can contain private Windows paths.
   try{if(!writing&&tcp.Connected){writing=true;await Error(tcp.GetStream(),error is ArgumentException?400:404,"This media item is unavailable.",false,CancellationToken.None);}}catch(Exception replyError)when(replyError is IOException or SocketException or ObjectDisposedException){}
  }
  finally{capacity.Release();}
 }
 bool Authorize(string? header)
 {
  if(header==null||header.Length>512||!header.StartsWith("Bearer ",StringComparison.Ordinal))return false;var received=Encoding.ASCII.GetBytes(header[7..]);var expected=Encoding.ASCII.GetBytes(libraries.Token);return received.Length==expected.Length&&CryptographicOperations.FixedTimeEquals(received,expected);
 }
 static int Number(Dictionary<string,string> query,string key,int fallback)=>!query.TryGetValue(key,out var text)?fallback:int.TryParse(text,NumberStyles.None,CultureInfo.InvariantCulture,out var value)?value:throw new ArgumentException();
 static async Task Json(Stream stream,object value,bool head,CancellationToken token)=>await Reply(stream,200,JsonSerializer.SerializeToUtf8Bytes(value),"application/json; charset=utf-8",head,"",token);
 static Task Error(Stream stream,int code,string value,bool head,CancellationToken token)=>Reply(stream,code,JsonSerializer.SerializeToUtf8Bytes(new{error=value}),"application/json",head,"",token);
 static async Task Reply(Stream stream,int code,byte[] body,string mime,bool head,string extra,CancellationToken token){await Headers(stream,code,body.Length,mime,extra,token);if(!head&&body.Length>0)await stream.WriteAsync(body,token);}
 static Task Headers(Stream stream,int code,long length,string mime,string extra,CancellationToken token)=>stream.WriteAsync(Encoding.ASCII.GetBytes($"HTTP/1.1 {code} {Reason(code)}\r\nContent-Length: {length}\r\nContent-Type: {mime}\r\nConnection: close\r\nCache-Control: private, no-cache\r\nX-Content-Type-Options: nosniff\r\n{extra}\r\n"),token).AsTask();
 static string Reason(int code)=>code switch{200=>"OK",206=>"Partial Content",304=>"Not Modified",400=>"Bad Request",403=>"Forbidden",404=>"Not Found",405=>"Method Not Allowed",416=>"Range Not Satisfiable",_=>"Error"};
 static async Task Bytes(Stream stream,byte[] bytes,string mime,Request request,CancellationToken token){var range=ByteRange.Parse(request.Headers.GetValueOrDefault("Range"),bytes.Length);if(!range.Valid){await Reply(stream,416,[],mime,request.Method=="HEAD",$"Content-Range: bytes */{bytes.Length}\r\n",token);return;}await Headers(stream,range.Partial?206:200,range.Length,mime,"Accept-Ranges: bytes\r\n"+(range.Partial?$"Content-Range: bytes {range.Start}-{range.End}/{bytes.Length}\r\n":""),token);if(request.Method!="HEAD")await stream.WriteAsync(bytes.AsMemory((int)range.Start,(int)range.Length),token);}
 public void Dispose(){if(Interlocked.Exchange(ref disposed,1)!=0)return;stop.Cancel();listener.Stop();Status?.Invoke("PC library sharing stopped.");}
 sealed record Request(string Method,string Path,Dictionary<string,string> Headers,Dictionary<string,string> Query)
 {
  public static async Task<Request> Read(Stream stream,CancellationToken token)
  {
   using var buffer=new MemoryStream();var one=new byte[1];while(buffer.Length<16384){if(await stream.ReadAsync(one,token)==0)throw new IOException();buffer.WriteByte(one[0]);if(buffer.Length>=4){var raw=buffer.GetBuffer();int size=(int)buffer.Length;if(raw[size-4]==13&&raw[size-3]==10&&raw[size-2]==13&&raw[size-1]==10)break;}}if(buffer.Length>=16384)throw new ArgumentException();
   var lines=Encoding.ASCII.GetString(buffer.ToArray()).Split("\r\n");var first=lines[0].Split(' ');if(first.Length!=3||first[0].Length>8||first[1].Length>2048||!first[1].StartsWith('/')||first[1].StartsWith("//")||first[2] is not("HTTP/1.1" or "HTTP/1.0"))throw new ArgumentException();var headers=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
   foreach(var line in lines.Skip(1).Where(value=>value.Length>0)){int colon=line.IndexOf(':');if(colon<1||char.IsWhiteSpace(line[0])||!headers.TryAdd(line[..colon],line[(colon+1)..].Trim()))throw new ArgumentException();}
   if(headers.ContainsKey("Transfer-Encoding")||headers.TryGetValue("Content-Length",out var length)&&length!="0")throw new ArgumentException();var target=first[1].Split('?',2);var query=new Dictionary<string,string>();if(target.Length==2)foreach(var part in target[1].Split('&')){var pair=part.Split('=',2);if(query.Count>=8||!query.TryAdd(Uri.UnescapeDataString(pair[0]),pair.Length==2?Uri.UnescapeDataString(pair[1]):""))throw new ArgumentException();}
   return new(first[0],target[0],headers,query);
  }
 }
}
public readonly record struct ByteRange(bool Valid,bool Partial,long Start,long End)
{
 public long Length=>End<Start?0:End-Start+1;
 public static ByteRange Parse(string? value,long length)
 {
  if(value==null)return new(true,false,0,length-1);if(length<=0||!value.StartsWith("bytes=",StringComparison.Ordinal)||value.Contains(','))return default;var parts=value[6..].Split('-');if(parts.Length!=2)return default;
  if(parts[0].Length==0){if(!long.TryParse(parts[1],NumberStyles.None,CultureInfo.InvariantCulture,out var suffix)||suffix<=0)return default;return new(true,true,Math.Max(0,length-suffix),length-1);}
  if(!long.TryParse(parts[0],NumberStyles.None,CultureInfo.InvariantCulture,out var start)||start>=length)return default;long end=length-1;if(parts[1].Length>0&&(!long.TryParse(parts[1],NumberStyles.None,CultureInfo.InvariantCulture,out end)||end<start))return default;return new(true,true,start,Math.Min(end,length-1));
 }
}
