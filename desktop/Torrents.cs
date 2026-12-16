using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace MIPSdvr.Desktop;

public sealed class TorrentTitle
{
 public string Key{get;init;}="";public string Id{get;init;}="";public string Title{get;init;}="";public string Type{get;init;}="";public string Description{get;init;}="";public string ArtUrl{get;init;}="";public string Genres{get;init;}="";public string Rating{get;init;}="";public string Name{get;init;}="";public string Indexer{get;init;}="";public string State{get;init;}="";public string Message{get;init;}="";
 public int Year{get;init;}public double Minutes{get;init;}public long Size{get;init;}public int Percent{get;init;}public long Rate{get;init;}public int Peers{get;init;}public int Releases{get;init;}public double Score{get;init;}
 public string YearText=>Year>0?Year.ToString(CultureInfo.InvariantCulture):"—";
 public string SizeText=>Bytes(Size);public string ProgressText=>Percent+"%";public string RateText=>Rate>0?Bytes(Rate)+"/s":"—";
 public string StateText=>State switch{"paused"=>"Paused","starting"=>"Starting","downloading"=>"Downloading","filing"=>"Filing","problem"=>"Needs attention",_=>State};
 public string Facts=>string.Join(" · ",new[]{Type,Year>0?YearText:"",Rating,Minutes>0?Minutes.ToString("0",CultureInfo.CurrentCulture)+" min":"",Score>0?Score.ToString("0.0",CultureInfo.CurrentCulture)+"/10":"",Size>0?SizeText:""}.Where(x=>x.Length>0));
 public static string Bytes(long value)=>value<=0?"—":value>=1073741824?$"{value/1073741824d:0.00} GB":value>=1048576?$"{value/1048576d:0.#} MB":$"{value/1024d:0.#} KB";
 public static TorrentTitle From(JsonElement e)=>new(){Key=J.S(e,"key"),Id=J.S(e,"id"),Title=J.S(e,"title"),Type=J.S(e,"type"),Description=J.S(e,"overview","description"),ArtUrl=J.S(e,"art_url"),Genres=J.List(e,"genres"),Rating=J.S(e,"rating"),Name=J.S(e,"name"),Indexer=J.S(e,"indexer"),State=J.S(e,"state"),Message=J.S(e,"message"),Year=(int)J.D(e,"year"),Minutes=J.D(e,"minutes"),Score=J.D(e,"score"),Size=(long)Math.Max(0,J.D(e,"size","size_bytes")),Percent=(int)Math.Clamp(J.D(e,"percent"),0,100),Rate=(long)Math.Max(0,J.D(e,"rate")),Peers=(int)Math.Max(0,J.D(e,"peers")),Releases=(int)Math.Max(0,J.D(e,"releases"))};
}
public sealed class TorrentVersion
{
 public int Id{get;init;}public string Name{get;init;}="";public string Quality{get;init;}="";public string Indexer{get;init;}="";public string Selection{get;init;}="";public long Size{get;init;}public int Seeders{get;init;}public int? Leechers{get;init;}
 public string SizeText=>TorrentTitle.Bytes(Size);public string LeechersText=>Leechers?.ToString(CultureInfo.CurrentCulture)??"—";
 public static TorrentVersion From(JsonElement e)=>new(){Id=(int)J.D(e,"id"),Name=J.S(e,"name"),Quality=J.S(e,"quality"),Indexer=J.S(e,"indexer"),Selection=J.S(e,"selection"),Size=(long)Math.Max(0,J.D(e,"size")),Seeders=(int)Math.Max(0,J.D(e,"seeders")),Leechers=J.P(e,"leechers").ValueKind is JsonValueKind.Number?(int)Math.Max(0,J.D(e,"leechers")):null};
}

/// <summary>The paired appliance owns indexer credentials, torrent state and media URLs.</summary>
public sealed class TorrentApi : IDisposable
{
 readonly DeviceApi api;
 public TorrentApi(Device device)
 {
  if(device.IsNative)throw new NotSupportedException("Torrents requires an OpenTiVo DVR.");
  if(!device.Paired)throw new PairingRequiredException("Pair this computer with the selected OpenTiVo in Manage.");
  api=new(device);
 }
 internal static string TitleKey(string key)=>key!=null&&Regex.IsMatch(key,@"\A(?:radarr|sonarr):[1-9][0-9]{0,14}\z")?key:throw new ArgumentException("Choose a title from the list.");
 internal static string JobId(string id)=>id!=null&&Regex.IsMatch(id,@"\A[0-9a-fA-F]{40}\z")?id:throw new ArgumentException("Choose a download from the list.");
 public Task<JsonElement> Status(CancellationToken token)=>api.Get("v1/torrents/status",token);
 public Task<JsonElement> Indexers(CancellationToken token)=>api.Get("v1/torrents/indexers",token);
 public Task<JsonElement> Search(string query,CancellationToken token,Action<JsonElement>? partial=null)
 {
  query=string.Join(' ',query.Split((char[]?)null,StringSplitOptions.RemoveEmptyEntries));if(query.Length<2||query.Length>120)throw new ArgumentException("Enter between 2 and 120 characters to search.");
  return api.Ready("v1/torrents/search?q="+Uri.EscapeDataString(query),token,partial);
 }
 public Task<JsonElement> Releases(string key,CancellationToken token)=>api.Ready("v1/torrents/releases?key="+Uri.EscapeDataString(TitleKey(key)),token);
 public Task<JsonElement> Progress(CancellationToken token)=>api.Ready("v1/torrents/progress",token);
 public Task<JsonElement> Finished(CancellationToken token)=>api.Ready("v1/torrents/finished",token);
 public Task<JsonElement> Files(string key,CancellationToken token)=>api.Ready("v1/torrents/files?key="+Uri.EscapeDataString(TitleKey(key)),token);
 public Task<JsonElement> WatchOnDvr(string identity,CancellationToken token)
 {
  if(!Regex.IsMatch(identity??"",@"\A[0-9a-f]{32}\z"))throw new ArgumentException("Choose a downloaded video from the list.");
  return api.Post("v1/media/"+identity+"/play-on-tivo",new{},token);
 }
 public Task<JsonElement> Download(string key,int id,string selection,CancellationToken token){if(id<0)throw new ArgumentOutOfRangeException(nameof(id));if(!Regex.IsMatch(selection??"",@"\A[0-9a-f]{64}\z"))throw new ArgumentException("Refresh the available versions before downloading.");return api.Post("v1/torrents/download",new{key=TitleKey(key),id,selection},token);}
 public Task<JsonElement> Job(string action,string id,CancellationToken token){if(action is not("pause" or "resume" or "cancel"))throw new ArgumentException("Unsupported download action.");return api.Post("v1/torrents/"+action,new{id=JobId(id)},token);}
 public Task<JsonElement> Remove(string key,CancellationToken token)=>api.Post("v1/torrents/remove",new{key=TitleKey(key)},token);
 public void Dispose()=>api.Dispose();
}
