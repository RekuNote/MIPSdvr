using System.Text.Json;
using System.Windows.Media;

namespace MIPSdvr.Desktop;

public sealed record DesktopNotice(string Kind,string Id,string Title,string Body,string? ArtUrl=null,string? ScreenshotUrl=null)
{
 public ImageSource? Artwork{get;init;}
 public bool Completed=>Kind is "recording-saved" or "download-finished" or "pc-download";
 public string? ImageUrl=>Kind=="recording-start"?ScreenshotUrl:ArtUrl;
}

/// <summary>Only explicit complete snapshots cause events; gaps never imply completion.</summary>
public sealed class DesktopNotificationTracker
{
 readonly Dictionary<string,string> recordingStates=[];
 Dictionary<string,(int Episodes,string Added)> finished=[];
 bool recordingBaseline,torrentBaseline;bool? batteryLow;
 public void Reconnect(){recordingBaseline=false;torrentBaseline=false;batteryLow=null;}
 public DesktopNotice? Battery(JsonElement snapshot)
 {
  if(J.P(snapshot,"available").ValueKind!=JsonValueKind.True)return null;
  var raw=J.P(snapshot,"percentage");
  if(raw.ValueKind!=JsonValueKind.Number||!raw.TryGetDouble(out var percentage)||!double.IsFinite(percentage)||percentage<0||percentage>100)return null;
  bool charging=J.P(snapshot,"charging").ValueKind==JsonValueKind.True;
  bool low=!charging&&percentage<=20;
  DesktopNotice? notice=low&&batteryLow!=true
   ?new("battery-low","battery-low","TiVo battery low",$"The TiVo laptop battery is at {percentage:0}%. Connect power.")
   :null;
  batteryLow=low;return notice;
 }
 public IReadOnlyList<DesktopNotice> Recordings(JsonElement snapshot)
 {
  if(J.P(snapshot,"available").ValueKind!=JsonValueKind.True||J.P(snapshot,"pending").ValueKind==JsonValueKind.True||J.P(snapshot,"items").ValueKind!=JsonValueKind.Array)return [];
  var rows=J.Items(snapshot,"items");if(rows.Length>2000)return [];
  var result=new List<DesktopNotice>();var seen=new HashSet<string>();
  foreach(var row in rows)
  {
   string id=J.S(row,"id"),state=J.S(row,"state");
   if(id.Length==0||id.Length>120||!seen.Add(id)||state is not("recording" or "saved"))return [];
  }
  foreach(var row in rows)
  {
   string id=J.S(row,"id"),state=J.S(row,"state"),title=Clean(J.S(row,"title"));recordingStates.TryGetValue(id,out var before);
   if(recordingBaseline&&state=="recording"&&before==null)result.Add(new("recording-start",id,"Recording started",title,ScreenshotUrl:J.S(row,"screenshot_url")));
   if(recordingBaseline&&state=="saved"&&before=="recording")result.Add(new("recording-saved",id,"Recording saved",title,J.S(row,"art_url")));
   recordingStates[id]=state;
  }
  if(recordingStates.Count>4096){recordingStates.Clear();foreach(var row in rows)recordingStates[J.S(row,"id")]=J.S(row,"state");}
  recordingBaseline=true;return result;
 }
 public IReadOnlyList<DesktopNotice> Torrents(JsonElement snapshot)
 {
  if(J.P(snapshot,"pending").ValueKind==JsonValueKind.True||J.P(snapshot,"error").ValueKind==JsonValueKind.String||J.P(snapshot,"items").ValueKind!=JsonValueKind.Array)return [];
  var rows=J.Items(snapshot,"items");if(rows.Length>2000)return [];
  var current=new Dictionary<string,(int Episodes,string Added)>();var result=new List<DesktopNotice>();
  foreach(var row in rows)
  {
   string key=J.S(row,"key");if(key.Length==0||key.Length>120||current.ContainsKey(key))return [];
   int episodes=(int)Math.Clamp(J.D(row,"episodes"),0,100000);string added=J.S(row,"added");current[key]=(episodes,added);
   if(torrentBaseline&&(!finished.TryGetValue(key,out var previous)||episodes>previous.Episodes||episodes==0&&added.Length>0&&added!=previous.Added))
    result.Add(new("download-finished",key+":"+episodes+":"+added,"Download finished",Clean(J.S(row,"title")),J.S(row,"art_url")));
  }
  foreach(var pair in current)
  {
   if(finished.TryGetValue(pair.Key,out var previous)&&previous.Episodes>pair.Value.Episodes)continue;
   finished[pair.Key]=pair.Value;
  }
  if(finished.Count>4096)finished=current;
  torrentBaseline=true;return result;
 }
 public static string Clean(string value)=>DiscordActivity.Clean(value,240) is{Length:>0} clean?clean:"Programme";
}
