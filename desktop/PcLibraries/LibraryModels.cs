using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace MIPSdvr.Desktop;

public static class PcLibraryKinds
{
 public static readonly string[] All=["music","photos","movies","shows"];
 public static string Label(string kind)=>kind switch{"music"=>"Music","photos"=>"Photos","movies"=>"Movies","shows"=>"TV Shows",_=>throw new ArgumentException("Choose a supported library type.")};
 public static bool IsId(string? value)=>value!=null&&Regex.IsMatch(value,"^[0-9a-f]{32}$",RegexOptions.CultureInvariant);
 public static string Id()=>Guid.NewGuid().ToString("N");
 public static string FileId(string secret,string library,string relative)=>Convert.ToHexString(HMACSHA256.HashData(Encoding.UTF8.GetBytes(secret),Encoding.UTF8.GetBytes(library+"\n"+relative.Replace('\\','/').ToLowerInvariant())))[..32].ToLowerInvariant();
 public static string Mime(string extension)=>extension.ToLowerInvariant() switch
 {
  ".mp3"=>"audio/mpeg",".m4a" or ".aac"=>"audio/mp4",".flac"=>"audio/flac",".wav"=>"audio/wav",".wma"=>"audio/x-ms-wma",".ogg" or ".opus"=>"audio/ogg",
  ".jpg" or ".jpeg"=>"image/jpeg",".png"=>"image/png",".gif"=>"image/gif",".bmp"=>"image/bmp",".tif" or ".tiff"=>"image/tiff",".webp"=>"image/webp",
  ".mp4" or ".m4v"=>"video/mp4",".mkv"=>"video/x-matroska",".webm"=>"video/webm",".mov"=>"video/quicktime",".avi"=>"video/x-msvideo",".ts" or ".m2ts" or ".mts"=>"video/mp2t",".mpeg" or ".mpg"=>"video/mpeg",_=>"application/octet-stream"
 };
 public static bool Includes(string kind,string extension)=>kind switch
 {
  "music"=>new[]{".mp3",".m4a",".aac",".flac",".wav",".wma",".ogg",".opus"}.Contains(extension,StringComparer.OrdinalIgnoreCase),
  "photos"=>new[]{".jpg",".jpeg",".png",".gif",".bmp",".tif",".tiff",".webp"}.Contains(extension,StringComparer.OrdinalIgnoreCase),
  "movies" or "shows"=>new[]{".mp4",".m4v",".mkv",".webm",".mov",".avi",".ts",".m2ts",".mts",".mpeg",".mpg"}.Contains(extension,StringComparer.OrdinalIgnoreCase),_=>false
 };
}

public sealed record PcLibraryDefinition
{
 public string Id{get;init;}=PcLibraryKinds.Id();public string Name{get;set;}="";public string Kind{get;init;}="music";
 // Paths belong only to the current Windows user's private settings/index.
 public string RootPath{get;init;}="";public bool Enabled{get;set;}=true;public DateTimeOffset AddedAt{get;init;}=DateTimeOffset.UtcNow;
}
public sealed record PcPeer
{
 public string Id{get;init;}="";public string Name{get;set;}="";public string Address{get;set;}="";public int Port{get;set;}=11440;public DateTimeOffset RegisteredAt{get;set;}
 // Every exact DVR address that actually validated this PC (IPv4 and/or IPv6). Address is kept for older settings files.
 public string[] Addresses{get;set;}=[];
 [JsonIgnore] public string[] AllAddresses=>(Addresses??[]).Append(Address).Where(value=>!string.IsNullOrEmpty(value)).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
}
public sealed record PcLibraryItem
{
 public string Id{get;init;}="";public string LibraryId{get;init;}="";public string ParentId{get;init;}="";public string Type{get;init;}="Folder";public string Title{get;set;}="";
 public string FileName{get;init;}="";public string RelativePath{get;init;}="";public string Container{get;init;}="";public long SizeBytes{get;init;}public long ModifiedTicks{get;init;}
 public int Year{get;set;}public int Season{get;init;}public int Episode{get;init;}public double DurationSeconds{get;set;}public string Description{get;set;}="";public string Rating{get;set;}="";public string[] Genres{get;set;}=[];
 public string SeriesTitle{get;init;}="";public string Artist{get;set;}="";public string Album{get;set;}="";public string MetadataStatus{get;set;}="unmatched";public string MetadataDeviceId{get;set;}="";public int MetadataAttempts{get;set;}public string ArtHash{get;set;}="";public Dictionary<string,string> ProviderIds{get;set;}=[];
 [JsonIgnore] public string SizeText=>IsFolder?"":SizeBytes>=1073741824?$"{SizeBytes/1073741824d:0.00} GB":$"{SizeBytes/1048576d:0.#} MB";
 [JsonIgnore] public string ArtistOrSeries=>Artist.Length>0?Artist:SeriesTitle;
 [JsonIgnore] public bool IsFolder=>Type is "Folder" or "Series" or "Season" or "MusicAlbum" or "MusicArtist";
 [JsonIgnore] public string Fingerprint=>SizeBytes+":"+ModifiedTicks;
 public object Wire()=>new
 {
  id=Id,library_id=LibraryId,parent_id=ParentId,type=Type,title=Title,file_name=FileName,container=Container,size_bytes=SizeBytes,
  modified_at=ModifiedTicks>0?new DateTimeOffset(ModifiedTicks,TimeSpan.Zero).ToString("o"):"",year=Year,season=Season,episode=Episode,duration_seconds=(long)Math.Max(0,DurationSeconds),
  description=Description,series_title=SeriesTitle,rating=Rating,genres=Genres,artist=Artist,album=Album,metadata_status=MetadataStatus,provider_ids=ProviderIds,
  art_url=ArtHash.Length>0||Type=="Photo"?"/v1/items/"+Id+"/art":"",stream_url=IsFolder?"":"/v1/items/"+Id+"/stream",download_url=IsFolder?"":"/v1/items/"+Id+"/file"
 };
}
public sealed record PcLibrarySnapshot
{
 public PcLibraryDefinition Definition{get;init;}=new();public PcLibraryItem[] Items{get;init;}=[];public bool Indexing{get;init;}public bool Cancelled{get;init;}public string Error{get;init;}="";public DateTimeOffset UpdatedAt{get;init;}
 public int MediaCount=>Items.Count(item=>!item.IsFolder);
 public object Wire()=>new{id=Definition.Id,name=Definition.Name,kind=Definition.Kind,item_count=MediaCount,updated_at=UpdatedAt==default?"":UpdatedAt.ToString("o"),indexing=Indexing,pending=Indexing,error=Error};
}
public sealed record PcScanProgress(string LibraryId,int Files,int Folders,string Phase);

public sealed class PcLibraryState
{
 public int Schema{get;set;}=1;public string Id{get;set;}=PcLibraryKinds.Id();public string Name{get;set;}=Environment.MachineName;public string ProtectedToken{get;set;}="";public bool SharingEnabled{get;set;}=true;
 public List<PcLibraryDefinition> Libraries{get;set;}=[];public List<PcPeer> Peers{get;set;}=[];
}
public sealed class PcLibraryPersistence
{
 readonly string directory;readonly SemaphoreSlim writes=new(1);public string DirectoryPath=>directory;public PcLibraryState State{get;}public string Token{get;}
 public PcLibraryPersistence(string? directory=null)
 {
  this.directory=directory??Path.Combine(SettingsPaths.DesktopDirectory(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)),"pc-libraries");
  System.IO.Directory.CreateDirectory(this.directory);var path=Path.Combine(this.directory,"settings.json");
  if(File.Exists(path))
  {
   if(new FileInfo(path).Length>2*1024*1024)throw new InvalidDataException("PC library settings are too large.");
   State=JsonSerializer.Deserialize<PcLibraryState>(File.ReadAllText(path))??throw new InvalidDataException("PC library settings could not be read.");
   if(State.Schema!=1||!PcLibraryKinds.IsId(State.Id))throw new InvalidDataException("PC library settings have an unsupported format.");
   Token=Secrets.Unprotect(State.ProtectedToken)??throw new InvalidDataException("The PC library key is unavailable for this Windows user.");
  }
  else
  {
   Token=Convert.ToBase64String(RandomNumberGenerator.GetBytes(32)).TrimEnd('=').Replace('+','-').Replace('/','_');State=new(){ProtectedToken=Secrets.Protect(Token)!};
   // First run is constructed on the WPF UI thread. Blocking there on an async write that resumes on the
   // captured dispatcher deadlocked and left a white window, so this one synchronous save runs on the pool.
   Task.Run(()=>SaveAsync()).GetAwaiter().GetResult();
  }
  if(!Regex.IsMatch(Token,"^[A-Za-z0-9_-]{32,256}$"))throw new InvalidDataException("The PC library key is invalid.");
  State.Libraries??=[];State.Peers??=[];
  if(State.Libraries.Any(root=>!PcLibraryKinds.IsId(root.Id)||!PcLibraryKinds.All.Contains(root.Kind)))throw new InvalidDataException("PC library definitions are invalid.");
 }
 public string IndexPath(string id)=>Path.Combine(directory,SafeId(id)+".index.json");
 public void DeleteIndex(string id){try{File.Delete(IndexPath(id));}catch(Exception error)when(error is IOException or UnauthorizedAccessException){}}
 public string ArtPath(string hash)=>Path.Combine(directory,"art",SafeHash(hash)+".jpg");
 static string SafeId(string value)=>PcLibraryKinds.IsId(value)?value:throw new ArgumentException("Invalid library identity.");
 static string SafeHash(string value)=>Regex.IsMatch(value,"^[0-9a-f]{64}$")?value:throw new ArgumentException("Invalid artwork identity.");
 public Task SaveAsync(CancellationToken token=default)=>WriteAsync(Path.Combine(directory,"settings.json"),State,token);
 public Task SaveIndexAsync(PcLibrarySnapshot snapshot,CancellationToken token)=>WriteAsync(IndexPath(snapshot.Definition.Id),new CachedIndex{LibraryId=snapshot.Definition.Id,UpdatedAt=snapshot.UpdatedAt,Items=snapshot.Items},token);
 public async Task<PcLibrarySnapshot?> LoadIndexAsync(PcLibraryDefinition definition,CancellationToken token)
 {
  var path=IndexPath(definition.Id);if(!File.Exists(path))return null;if(new FileInfo(path).Length>128L*1024*1024)return null;
  await using var input=File.OpenRead(path);var cache=await JsonSerializer.DeserializeAsync<CachedIndex>(input,cancellationToken:token);
  if(cache?.LibraryId!=definition.Id||cache.Items.Length>250000||cache.Items.Any(item=>item.LibraryId!=definition.Id||!PcLibraryKinds.IsId(item.Id)||item.ParentId.Length>0&&!PcLibraryKinds.IsId(item.ParentId)))return null;
  return new(){Definition=definition,Items=cache.Items,UpdatedAt=cache.UpdatedAt};
 }
 async Task WriteAsync(string path,object value,CancellationToken token)
 {
  await writes.WaitAsync(token);var temporary=path+"."+Guid.NewGuid().ToString("N")+".new";
  try{await using(var output=new FileStream(temporary,FileMode.CreateNew,FileAccess.Write,FileShare.None,32768,true)){await JsonSerializer.SerializeAsync(output,value,value.GetType(),cancellationToken:token);await output.FlushAsync(token);}File.Move(temporary,path,true);}
  // The original exception names private paths; callers show this message and roll back their in-memory change.
  catch(Exception error)when(error is IOException or UnauthorizedAccessException){throw new IOException("PC library settings could not be saved. Check that this Windows user can write to the OpenTiVo settings folder.",error);}
  finally{writes.Release();try{if(File.Exists(temporary))File.Delete(temporary);}catch(Exception error)when(error is IOException or UnauthorizedAccessException){}}
 }
 sealed class CachedIndex{public string LibraryId{get;set;}="";public DateTimeOffset UpdatedAt{get;set;}public PcLibraryItem[] Items{get;set;}=[];}
}
