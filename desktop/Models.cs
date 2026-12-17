using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Windows.Media;

namespace MIPSdvr.Desktop;

public class Notify : INotifyPropertyChanged
{
 public event PropertyChangedEventHandler? PropertyChanged;
 protected void Changed([CallerMemberName]string? name=null)=>PropertyChanged?.Invoke(this,new(name));
 protected bool Set<T>(ref T field,T value,[CallerMemberName]string? name=null){if(EqualityComparer<T>.Default.Equals(field,value))return false;field=value;Changed(name);return true;}
}
public class Device : Notify
{
 public string Id{get;set;}="";public string Name{get;set;}="";public string Address{get;set;}="";public int Port{get;set;}=11440;public string Version{get;set;}="";public bool IsNative{get;set;}
 public string[] Capabilities{get;set;}=[];public string? Token{get;set;}public string? Mak{get;set;}public string? CertificatePin{get;set;}
 public bool Paired=>IsNative?!string.IsNullOrEmpty(Mak)&&!string.IsNullOrEmpty(CertificatePin):!string.IsNullOrEmpty(Token);
 public string DisplayName=>string.IsNullOrWhiteSpace(Name)?Address:Name;
 public string Detail=>IsNative?"TiVo DVR":string.IsNullOrEmpty(Version)?"OpenTiVo":"OpenTiVo "+Version;
 public Uri BaseUri=>new UriBuilder(Uri.UriSchemeHttp,Address,Port).Uri;
 public bool Supports(string value)=>!IsNative&&Capabilities.Contains(value,StringComparer.OrdinalIgnoreCase);
 public override string ToString()=>DisplayName;
 public void Update(Device other){if(!string.IsNullOrWhiteSpace(other.Name))Name=other.Name;if(!string.IsNullOrWhiteSpace(other.Address))Address=other.Address;Port=other.Port;if(!string.IsNullOrWhiteSpace(other.Version))Version=other.Version;if(other.Capabilities.Length>0)Capabilities=other.Capabilities;Changed(nameof(DisplayName));Changed(nameof(Detail));}
}
public class MediaItem
{
 public string Id{get;set;}="";public string Title{get;set;}="";public string Episode{get;set;}="";public string Description{get;set;}="";public string Channel{get;set;}="";public string Rating{get;set;}="";public string Genres{get;set;}="";
 public double DurationSeconds{get;set;}public long SizeBytes{get;set;}public DateTimeOffset? RecordedAt{get;set;}public int Season{get;set;}public int EpisodeNumber{get;set;}
 public string Provider{get;set;}="";public string ProviderLabel=>Provider;public string VariantsUrl{get;set;}="";public string FileName{get;set;}="";public string Type{get;set;}="";public string ChildrenUrl{get;set;}="";public string? ArtUrl{get;set;}public string? StreamUrl{get;set;}public string? DownloadUrl{get;set;}public bool IsCatalog{get;set;}public string? ChannelNumber{get;set;}
 public string DurationText=>DurationSeconds<=0?"—":DurationSeconds>=3600?$"{(int)(DurationSeconds/3600)}:{(int)(DurationSeconds%3600/60):00}:{(int)(DurationSeconds%60):00}":$"{(int)(DurationSeconds/60)}:{(int)(DurationSeconds%60):00}";
 public string SizeText=>SizeBytes<=0?"—":SizeBytes>=1073741824?$"{SizeBytes/1073741824d:0.00} GB":$"{SizeBytes/1048576d:0.#} MB";
 public string DateText=>RecordedAt?.ToLocalTime().ToString("ddd d MMM, HH:mm",CultureInfo.CurrentCulture)??"—";
 public string SeasonEpisode=>Season>0?$"Season {Season}"+(EpisodeNumber>0?$"  ·  Episode {EpisodeNumber}":""):Episode;
 public string TypeText=>Type switch{"Folder"=>"Folder","Bookmark"=>"Bookmark","Recording"=>SeasonEpisode.Length>0?SeasonEpisode:"Recording",_=>SeasonEpisode};
 public string DetailText=>string.Join("\n",new[]{Channel.Length>0?"Channel: "+Channel:"",DurationSeconds>0?"Duration: "+DurationText:"",Rating.Length>0?"Rated: "+Rating:"",Genres}.Where(x=>x.Length>0));
 public static MediaItem From(JsonElement e,bool catalog=false)=>new(){Id=J.S(e,"id","Id"),Title=J.S(e,"title","Name","Title"),Episode=J.S(e,"episode","EpisodeTitle"),Description=J.S(e,"description","Overview"),Channel=J.S(e,"channel","channel_name"),ChannelNumber=J.S(e,"channel_number","number"),Rating=J.S(e,"rating","OfficialRating"),Genres=J.List(e,"genres","Genres"),DurationSeconds=J.D(e,"duration_seconds","duration"),SizeBytes=(long)J.D(e,"size_bytes","size"),RecordedAt=J.Date(e,"recorded_at","created_at","DateCreated"),Season=(int)J.D(e,"season","ParentIndexNumber"),EpisodeNumber=(int)J.D(e,"episode_number","IndexNumber"),ArtUrl=J.S(e,"art_url","image_url"),StreamUrl=J.S(e,"stream_url"),DownloadUrl=J.S(e,"download_url"),IsCatalog=catalog,FileName=J.S(e,"file_name"),Type=J.S(e,"type"),ChildrenUrl=J.S(e,"children_url"),Provider=J.S(e,"provider"),VariantsUrl=J.S(e,"variants_url")};
}
public class GuideChannel{public string Id{get;set;}="";public string Number{get;set;}="";public string Name{get;set;}="";public List<GuideProgram> Programs{get;set;}=[];}
public class GuideProgram{public string Id{get;set;}="";public string Title{get;set;}="";public string Description{get;set;}="";public string? ArtUrl{get;set;}public string? StreamUrl{get;set;}public DateTimeOffset Start{get;set;}public DateTimeOffset End{get;set;}}
public class DeviceMessage{public string Title{get;set;}="";public string Body{get;set;}="";public string CreatedAt{get;set;}="";}
public static class J
{
 public static JsonElement P(JsonElement e,params string[] names){foreach(var name in names)if(e.ValueKind==JsonValueKind.Object&&e.TryGetProperty(name,out var v))return v;return default;}
 public static string S(JsonElement e,params string[] names){var p=P(e,names);return p.ValueKind is JsonValueKind.Null or JsonValueKind.Undefined?"":p.ToString();}
 public static double D(JsonElement e,params string[] names)=>double.TryParse(S(e,names),NumberStyles.Any,CultureInfo.InvariantCulture,out var v)?v:0;
 public static DateTimeOffset? Date(JsonElement e,params string[] names)=>DateTimeOffset.TryParse(S(e,names),CultureInfo.InvariantCulture,DateTimeStyles.AssumeUniversal,out var v)?v:null;
 public static string List(JsonElement e,params string[] names){var p=P(e,names);return p.ValueKind==JsonValueKind.Array?string.Join(", ",p.EnumerateArray().Select(x=>x.ToString())):p.ToString();}
 public static JsonElement[] Items(JsonElement e,params string[] names){var p=e.ValueKind==JsonValueKind.Array?e:P(e,names.Length>0?names:["items","Items"]);return p.ValueKind==JsonValueKind.Array?p.EnumerateArray().Select(x=>x.Clone()).ToArray():[];}
}
public static class SettingsPaths
{
 // Read the established storage location when an existing installation has data.
 // The legacy directory is deliberately retained to preserve pairing and PC-library identities.
 public static string DesktopDirectory(string localAppData)
 {
  var current=Path.Combine(localAppData,"OpenTiVo","Desktop");
  var legacy=Path.Combine(localAppData,"MIPSdvr","Desktop");
  static bool HasState(string root)=>File.Exists(Path.Combine(root,"settings.json"))||File.Exists(Path.Combine(root,"pc-libraries","settings.json"));
  return HasState(current)||!HasState(legacy)?current:legacy;
 }
}
public sealed class SettingsStore
{
 private readonly string path=Path.Combine(SettingsPaths.DesktopDirectory(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)),"settings.json");
 public string Downloads{get;set;}=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyVideos),"OpenTiVo Recordings");
 public string MediaFolder{get;set;}=Environment.GetFolderPath(Environment.SpecialFolder.MyMusic);
 public DiscordSharingSettings Discord{get;set;}=new();
 public bool RunInTray{get;set;}public bool StartOnBoot{get;set;}public bool NotificationsEnabled{get;set;}=true;
 public List<SavedDevice> Devices{get;set;}=[];
 public SettingsStore(string? settingsPath=null){if(settingsPath!=null)path=settingsPath;try{if(File.Exists(path)){var s=JsonSerializer.Deserialize<SavedSettings>(File.ReadAllText(path));if(s!=null){if(!string.IsNullOrWhiteSpace(s.Downloads))Downloads=s.Downloads;if(!string.IsNullOrWhiteSpace(s.MediaFolder))MediaFolder=s.MediaFolder;Devices=s.Devices??[];Discord=s.Discord??new();RunInTray=s.RunInTray;StartOnBoot=s.StartOnBoot;NotificationsEnabled=s.NotificationsEnabled;}}}catch(IOException){}catch(UnauthorizedAccessException){}catch(JsonException){}}
 public void Apply(Device device){var s=Devices.FirstOrDefault(x=>x.Id==device.Id)??Devices.FirstOrDefault(x=>x.Address==device.Address);if(s==null)return;try{device.Token=Secrets.Unprotect(s.Token);device.Mak=Secrets.Unprotect(s.Mak);device.CertificatePin=s.CertificatePin;}catch(Exception e)when(e is CryptographicException or FormatException){}}
 public void SaveDevice(Device device){Devices.RemoveAll(x=>x.Id==device.Id);Devices.Add(new(){Id=device.Id,Address=device.Address,Name=device.Name,Port=device.Port,IsNative=device.IsNative,Token=Secrets.Protect(device.Token),Mak=Secrets.Protect(device.Mak),CertificatePin=device.CertificatePin});Save();}
 public void Save(){Directory.CreateDirectory(Path.GetDirectoryName(path)!);var temp=path+".new";File.WriteAllText(temp,JsonSerializer.Serialize(new SavedSettings{Downloads=Downloads,MediaFolder=MediaFolder,Devices=Devices,Discord=Discord,RunInTray=RunInTray,StartOnBoot=StartOnBoot,NotificationsEnabled=NotificationsEnabled},new JsonSerializerOptions{WriteIndented=true}));File.Move(temp,path,true);}
 public class SavedSettings{public string MediaFolder{get;set;}=Environment.GetFolderPath(Environment.SpecialFolder.MyMusic);public string Downloads{get;set;}="";public List<SavedDevice> Devices{get;set;}=[];public DiscordSharingSettings Discord{get;set;}=new();public bool RunInTray{get;set;}public bool StartOnBoot{get;set;}public bool NotificationsEnabled{get;set;}=true;}
 public class SavedDevice{public string Id{get;set;}="";public string Address{get;set;}="";public string Name{get;set;}="";public int Port{get;set;}=11440;public bool IsNative{get;set;}public string? Token{get;set;}public string? Mak{get;set;}public string? CertificatePin{get;set;}}
}
public static class Secrets
{
 [StructLayout(LayoutKind.Sequential)]struct Blob{public int Count;public IntPtr Data;}
 [DllImport("crypt32.dll",SetLastError=true,CharSet=CharSet.Unicode)]static extern bool CryptProtectData(ref Blob input,string? description,IntPtr entropy,IntPtr reserved,IntPtr prompt,uint flags,out Blob output);
 [DllImport("crypt32.dll",SetLastError=true)]static extern bool CryptUnprotectData(ref Blob input,IntPtr description,IntPtr entropy,IntPtr reserved,IntPtr prompt,uint flags,out Blob output);
 [DllImport("kernel32.dll")]static extern IntPtr LocalFree(IntPtr value);
 public static string? Protect(string? value)=>string.IsNullOrEmpty(value)?null:Convert.ToBase64String(Transform(Encoding.UTF8.GetBytes(value),true));
 public static string? Unprotect(string? value)=>string.IsNullOrEmpty(value)?null:Encoding.UTF8.GetString(Transform(Convert.FromBase64String(value),false));
 static byte[] Transform(byte[] value,bool protect){var input=new Blob{Count=value.Length,Data=Marshal.AllocHGlobal(value.Length)};Blob output=default;try{Marshal.Copy(value,0,input.Data,value.Length);var ok=protect?CryptProtectData(ref input,"OpenTiVo Desktop",IntPtr.Zero,IntPtr.Zero,IntPtr.Zero,1,out output):CryptUnprotectData(ref input,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero,1,out output);if(!ok)throw new CryptographicException(Marshal.GetLastWin32Error());var result=new byte[output.Count];Marshal.Copy(output.Data,result,0,result.Length);return result;}finally{Marshal.FreeHGlobal(input.Data);if(output.Data!=IntPtr.Zero)LocalFree(output.Data);CryptographicOperations.ZeroMemory(value);}}
}

public sealed class DeviceActions
{
 public bool? StreamOnPc{get;init;}public bool? TransferToPc{get;init;}public bool CanStream(MediaItem item)=>item.StreamUrl is{Length:>0}&&StreamOnPc!=false;public bool CanTransfer(MediaItem item)=>item.DownloadUrl is{Length:>0}&&TransferToPc!=false;public bool PlayOnTiVo{get;init;}public bool DownloadToTiVo{get;init;}public bool WatchlistSupported{get;init;}public bool InWatchlist{get;init;}public bool WishlistSupported{get;init;}public string DownloadState{get;init;}="";
 public static DeviceActions From(JsonElement value)=>new(){StreamOnPc=J.P(value,"stream_on_pc").ValueKind switch{JsonValueKind.True=>true,JsonValueKind.False=>false,_=>null},TransferToPc=J.P(value,"transfer_to_pc").ValueKind switch{JsonValueKind.True=>true,JsonValueKind.False=>false,_=>null},PlayOnTiVo=J.P(value,"play_on_tivo").ValueKind==JsonValueKind.True,DownloadToTiVo=J.P(value,"download_to_tivo").ValueKind==JsonValueKind.True,WatchlistSupported=J.P(value,"watchlist_supported").ValueKind==JsonValueKind.True,InWatchlist=J.P(value,"in_watchlist").ValueKind==JsonValueKind.True,WishlistSupported=J.P(value,"wishlist_supported").ValueKind==JsonValueKind.True,DownloadState=J.S(value,"download_state")};
}

