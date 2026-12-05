using System.Net;
using System.Net.Sockets;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace MIPSdvr.Desktop;

public static class LibraryDeviceSync
{
 public static bool Private(IPAddress address)
 {
  if(address.IsIPv4MappedToIPv6)address=address.MapToIPv4();if(IPAddress.IsLoopback(address)||address.IsIPv6LinkLocal)return true;var bytes=address.GetAddressBytes();return address.AddressFamily==AddressFamily.InterNetwork?(bytes[0]==10||bytes[0]==172&&bytes[1] is >=16 and <=31||bytes[0]==192&&bytes[1]==168||bytes[0]==169&&bytes[1]==254):(bytes[0]&0xfe)==0xfc;
 }
 // Metadata lookups are bounded: a pending/empty reply is polled MetadataPolls times, and a title that gets no
 // usable answer in MetadataAttemptLimit passes is marked attempted ("unmatched") until the user refreshes it.
 internal static int MetadataPolls=30,MetadataAttemptLimit=3;internal static TimeSpan MetadataPollDelay=TimeSpan.FromSeconds(2);
 public static Task RegisterAsync(PcLibraryManager libraries,PcMediaServer server,Device device,CancellationToken token)=>RegisterAsync(libraries,server,device,11441,token);
 internal static async Task RegisterAsync(PcLibraryManager libraries,PcMediaServer server,Device device,int port,CancellationToken token)
 {
  if(device.IsNative||!device.Paired||!device.Supports("pc_libraries"))throw new InvalidOperationException("Pair with an OpenTiVo version that supports the PC Media Library.");
  if(server.Port!=port)throw new InvalidOperationException("PC sharing must use port 11441.");var addresses=await Dns.GetHostAddressesAsync(device.Address,token);addresses=addresses.Where(Private).Distinct().ToArray();if(addresses.Length==0)throw new InvalidOperationException("PC libraries can only be shared with a DVR on your private network.");foreach(var peer in addresses)server.AllowTemporary(peer);
  try
  {
   using var api=new DeviceApi(device);var result=await api.Post("v1/pc-libraries/register",new{id=libraries.Id,name=libraries.Name,port,token=libraries.Token},token);if(J.P(result,"registered").ValueKind!=JsonValueKind.True)throw new InvalidDataException("The DVR did not register these PC libraries.");
   // Persist the exact private address(es) the DVR really used to validate this PC (IPv6 included), so removing the
   // temporary authorization cannot cut off a working connection. Only if no callback was observed, keep every
   // resolved private address. Still exact-peer only; no server key is copied here.
   var seen=addresses.Where(server.TemporaryValidated).Select(PcMediaServer.Address).ToArray();var saved=seen.Length>0?seen:addresses.Select(PcMediaServer.Address).ToArray();
   await libraries.SavePeerAsync(new(){Id=device.Id,Name=device.DisplayName,Address=saved[0],Addresses=saved,Port=device.Port,RegisteredAt=DateTimeOffset.UtcNow},token);
  }
  finally{foreach(var peer in addresses)server.RemoveTemporary(peer);}
 }
 public static async Task UnregisterAsync(PcLibraryManager libraries,Device device,CancellationToken token){using var api=new DeviceApi(device);await api.Post("v1/pc-libraries/unregister",new{id=libraries.Id},token);await libraries.RemovePeerAsync(device.Id,token);}
 public static async Task MetadataAsync(PcLibraryManager libraries,Device device,IProgress<string>? progress,CancellationToken token)
 {
  if(device.IsNative||!device.Paired||!device.Supports("pc_libraries"))return;using var api=new DeviceApi(device);var art=new LibraryArtwork(libraries);
  foreach(var library in libraries.Libraries().Where(root=>root.Definition.Enabled&&root.Definition.Kind is "movies" or "shows"&&!root.Indexing))
  {
   var candidates=library.Items.Where(item=>item.Type is "Movie" or "Series" or "Episode"&&item.MetadataStatus!="matched"&&item.MetadataDeviceId.Length==0).ToArray();int done=0;
   foreach(var group in candidates.GroupBy(item=>item.Type))
   {
    foreach(var batch in group.Chunk(8))
    {
     token.ThrowIfCancellationRequested();if(!libraries.Enabled(library.Definition.Id))break;progress?.Report($"Finding metadata · {done} / {candidates.Length} titles");var payload=new{kind=group.Key,items=batch.Select(item=>new{id=item.Id,title=item.Title.Length>300?item.Title[..300]:item.Title,year=item.Year,season=item.Season,episode=item.Episode,series_title=item.SeriesTitle,file_name=item.FileName,provider_ids=item.ProviderIds})};
     if(JsonSerializer.SerializeToUtf8Bytes(payload).Length>7900)throw new InvalidDataException("A metadata request is too large. Shorten unusually long filenames.");JsonElement response;
     // The appliance answers from a background lookup: an empty or pending
     // reply means "not finished yet". Wait a bounded time, then move on and
     // leave this batch for a later cycle rather than looping forever.
     var finished=false;response=default;for(var attempt=0;attempt<MetadataPolls&&!finished;attempt++){if(attempt>0)await Task.Delay(MetadataPollDelay,token);response=await api.Post("v1/pc-libraries/metadata",payload,token);finished=J.P(response,"pending").ValueKind!=JsonValueKind.True&&J.Items(response,"items").Any();}
     var sent=batch.ToDictionary(item=>item.Id);var updates=new Dictionary<string,(PcLibraryItem Original,JsonElement Result,string Art)>();if(finished)foreach(var row in J.Items(response,"items"))
     {
      var original=batch.FirstOrDefault(item=>item.Id==J.S(row,"id"));if(original==null)continue;var status=J.S(row,"metadata_status");if(status is not("matched" or "ambiguous" or "unmatched"))continue;string hash="";
      if(status=="matched"&&Regex.IsMatch(J.S(row,"art_url"),@"^/v1/media/[0-9a-f]{32}/art$")){try{hash=await art.StoreAsync(await api.Art(J.S(row,"art_url"),token),token);}catch(Exception error)when(error is InvalidDataException or IOException or System.Net.Http.HttpRequestException or NotSupportedException or FormatException){}}
      updates[original.Id]=(original,row,hash);
     }
     await libraries.UpdateMetadataAsync(library.Definition.Id,current=>
     {
      // Unmatched/ambiguous answers are final for this DVR; rows the DVR skipped or never finished only count an attempt.
      if(!sent.TryGetValue(current.Id,out var original)||current.Fingerprint!=original.Fingerprint||current.MetadataDeviceId.Length>0)return current;int attempts=current.MetadataAttempts+1;
      if(!updates.TryGetValue(current.Id,out var change))return attempts>=MetadataAttemptLimit?current with{MetadataAttempts=attempts,MetadataStatus="unmatched",MetadataDeviceId=device.Id}:current with{MetadataAttempts=attempts};
      var status=J.S(change.Result,"metadata_status");if(status!="matched")return current with{MetadataStatus=status,MetadataDeviceId=device.Id,MetadataAttempts=attempts};var title=J.S(change.Result,"title");return current with{MetadataStatus="matched",MetadataDeviceId=device.Id,MetadataAttempts=attempts,Title=title.Length>0?title:current.Title,Description=J.S(change.Result,"description"),Year=J.D(change.Result,"year")>0?(int)J.D(change.Result,"year"):current.Year,Rating=J.S(change.Result,"rating"),Genres=J.Items(change.Result,"genres").Select(value=>value.ToString()).ToArray(),DurationSeconds=J.D(change.Result,"duration_seconds")>0?J.D(change.Result,"duration_seconds"):current.DurationSeconds,ArtHash=change.Art};
     },token);done+=batch.Length;
    }
   }
  }
 }
}
