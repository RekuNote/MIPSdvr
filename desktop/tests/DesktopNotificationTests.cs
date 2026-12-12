using System.Text.Json;
using MIPSdvr.Desktop;

static class DesktopNotificationTests
{
 public static int Run()
 {
  int passed=0;void Check(bool value,string label){if(!value)throw new Exception(label);passed++;Console.WriteLine("PASS "+label);}
  static JsonElement Json(object value)=>JsonSerializer.SerializeToElement(value);
  static JsonElement Rec(params (string Id,string State)[] rows)=>Json(new{available=true,items=rows.Select(row=>new{id=row.Id,title="Programme "+row.Id,state=row.State}).ToArray()});
  static JsonElement Done(params (string Key,int Episodes)[] rows)=>Json(new{items=rows.Select(row=>new{key=row.Key,title="Programme "+row.Key,episodes=row.Episodes,added="fixture"}).ToArray()});
  var tracker=new DesktopNotificationTracker();Check(tracker.Recordings(Rec(("old","saved"),("existing","recording"))).Count==0,"initial saved/active inventory establishes a silent baseline");
  Check(tracker.Recordings(Rec(("old","saved"),("existing","recording"),("new","recording"))).Single().Kind=="recording-start","new active recording creates one starting notice");
  Check(tracker.Recordings(Rec(("old","saved"),("existing","recording"),("new","recording"))).Count==0,"duplicate active snapshots do not repeat notices");
  Check(tracker.Recordings(Json(new{available=false,items=Array.Empty<object>()})).Count==0&&tracker.Recordings(Rec()).Count==0,"unavailable snapshots and disappearing recordings never claim saved");
  Check(tracker.Recordings(Rec(("new","saved"))).Single().Kind=="recording-saved"&&tracker.Recordings(Rec(("new","saved"))).Count==0,"only same-ID explicit saved transition produces one completion");
  tracker.Reconnect();Check(tracker.Recordings(Rec(("existing","saved"),("while-away","recording"))).Count==0,"reconnect reseeds without historical save/start spam");
  Check(tracker.Torrents(Done(("series",5))).Count==0,"finished downloads start with a silent baseline");
  Check(tracker.Torrents(Json(new{pending=true,items=Array.Empty<object>()})).Count==0,"slow pending downloads cannot clear the inventory");
  Check(tracker.Torrents(Done(("series",5))).Count==0,"same inventory after a pending response stays silent");
  Check(tracker.Torrents(Done()).Count==0&&tracker.Torrents(Done(("series",5))).Count==0,"temporary empty inventory cannot turn an old finished title into a new download");
  Check(tracker.Torrents(Done(("series",6))).Single().Kind=="download-finished","new episode file in an existing finished series notifies once");
  Check(tracker.Torrents(Done(("series",6),("movie",0))).Count==1&&tracker.Torrents(Done(("series",6),("movie",0))).Count==0,"new explicit finished film notifies without duplicates");
  tracker.Reconnect();Check(tracker.Torrents(Done(("offline-film",0))).Count==0,"reconnection does not notify old finished downloads");
  Check(DesktopNotificationTracker.Clean("https://fixture.invalid/?access_token=fixture")=="Programme","notification text never exposes source URLs or credentials");
  var blue=DesktopTheme.Parse("#073A75");var shared=DesktopTheme.Brush(blue);DesktopTheme.Apply("wine_red");
  Check(shared.Color==DesktopTheme.Parse("#361925")&&ReferenceEquals(shared,DesktopTheme.Brush(blue))&&!shared.CanFreeze,"already-created cards follow the shared Wine palette without WPF freezing their shared brush");
  Check(DesktopTheme.Resolve(DesktopTheme.Parse("#07182A"),"wine_red")==DesktopTheme.Parse("#1C0D13")&&DesktopTheme.Resolve(DesktopTheme.Parse("#159DF9"),"wine_red")==DesktopTheme.Parse("#EC1C24"),"Wine edge and selected accent match the selected device palette");
  DesktopTheme.Apply("unknown");Check(shared.Color==blue&&DesktopTheme.Current=="blue","unknown device themes restore exact existing Blue colors");
  var started=new DesktopNotice("recording-start","fixture","Recording started","Programme",ArtUrl:"/poster",ScreenshotUrl:"/stream-frame");
  Check(!started.Completed&&started.ImageUrl=="/stream-frame"&&(started with{ScreenshotUrl=null}).ImageUrl==null,"recording starts require an actual stream image and never substitute poster art");
  var saved=new DesktopNotice("recording-saved","fixture","Recording saved","Programme","/poster");
  Check(saved.Completed&&saved.ImageUrl=="/poster"&&new DesktopNotice("download-finished","fixture","Downloaded","Programme").Completed,"saved recordings and finished downloads select the large artwork presentation");
  Check(!new DesktopNotice("download-start","fixture","Downloading","Programme","/poster").Completed,"started downloads keep artwork beside all notification text");
  return passed;
 }
}
