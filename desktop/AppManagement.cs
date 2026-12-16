using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 bool apkImportBusy;int appPage;
 static bool Yes(JsonElement row,string key)=>J.P(row,key).ValueKind==JsonValueKind.True;
 TextBlock AppText(string text,double size=14,bool muted=false)=>new(){Text=text,FontSize=size,TextWrapping=TextWrapping.Wrap,Foreground=(Brush)FindResource(muted?"MutedBrush":"TextBrush"),Margin=new(0,3,0,5)};
 Button AppButton(string title,Func<Task> action)
 {
  var button=new Button{Content=title,Margin=new(0,0,10,8),HorizontalAlignment=HorizontalAlignment.Left};
  button.Click+=async(_,_)=>{button.IsEnabled=false;try{await action();}catch(OperationCanceledException){}catch(Exception error){Error(error);}finally{button.IsEnabled=true;}};return button;
 }
 bool AppCurrent(Device target,int epoch)=>!lifetime.IsCancellationRequested&&device==target&&deviceEpoch==epoch;
 FrameworkElement AppIdentity(JsonElement app,Device? target=null)
 {
  var row=new DockPanel{Margin=new(0,0,0,14)};
  var icon=new Image{Width=52,Height=52,Stretch=Stretch.Uniform,Margin=new(0,0,16,0)};
  var placeholder=new Border{Width=56,Height=56,CornerRadius=new(10),Background=(Brush)FindResource("Primary"),Margin=new(0,0,16,0),Child=new TextBlock{Text="APP",FontSize=13,HorizontalAlignment=HorizontalAlignment.Center,VerticalAlignment=VerticalAlignment.Center}};
  row.Children.Add(placeholder);
  string art=J.S(app,"art_url");if(art.Length==0)art=J.S(app,"icon_url");
  if(target!=null&&art.Length>0)_=LoadAppIcon(target,art,icon,placeholder);
  var text=new StackPanel();text.Children.Add(AppText(J.S(app,"name"),23));
  string package=J.S(app,"package");if(package.Length==0&&J.S(app,"id").StartsWith("android:"))package=J.S(app,"id")[8..];
  text.Children.Add(AppText(package.Length>0?package:"OpenTiVo app",13,true));
  string version=J.S(app,"version");if(version.Length>0)text.Children.Add(AppText("Version "+version,13,true));
  row.Children.Add(text);return row;
 }
 async Task LoadAppIcon(Device target,string path,Image image,Border host)
 {
  try{using var api=new DeviceApi(target);var bytes=await api.Art(path,lifetime.Token);var bitmap=new BitmapImage();bitmap.BeginInit();bitmap.CacheOption=BitmapCacheOption.OnLoad;bitmap.StreamSource=new MemoryStream(bytes);bitmap.DecodePixelWidth=128;bitmap.EndInit();bitmap.Freeze();image.Source=bitmap;host.Background=Brushes.Transparent;host.Child=image;image.Margin=new(0);}
  catch(Exception error) when(error is not OutOfMemoryException){/* APKs may have unsupported adaptive artwork. Keep the app placeholder. */}
 }
 void RenderApps(JsonElement json,Device? target)
 {
  appPage++;AppsRows.Children.Clear();AppsRows.Children.Add(AppText("Drop an Android TV APK anywhere in this window to review and install it on your DVR.",14,true));
  foreach(var app in J.Items(json,"items"))
  {
   var panel=new StackPanel();panel.Children.Add(AppIdentity(app,target));var buttons=new WrapPanel();string id=J.S(app,"id");int epoch=deviceEpoch;
   buttons.Children.Add(AppButton("Open on DVR",async()=>{if(target==null||!AppCurrent(target,epoch))return;using var api=new DeviceApi(target);await api.Post("v1/apps/launch",new{id},lifetime.Token);if(AppCurrent(target,epoch))Status("App opened on your OpenTiVo.");}));
   if(id=="youtube")
   {
    bool visible=J.P(app,"visible").ValueKind!=JsonValueKind.False;
    buttons.Children.Add(AppButton(visible?"Hide":"Show",async()=>{if(target==null||!AppCurrent(target,epoch))return;using var api=new DeviceApi(target);await api.Post("v1/apps/action",new{id,action="visibility",visible=!visible},lifetime.Token);if(AppCurrent(target,epoch)&&view=="Apps")await Reload();}));
    panel.Children.Add(AppText(visible?"Shown in TiVo Central and My Shows":"Hidden from TiVo Central and My Shows",13,true));
   }
   else if(id.StartsWith("android:"))
   {
    buttons.Children.Add(AppButton("Uninstall",()=>UninstallApp(target,app,epoch)));
    buttons.Children.Add(AppButton("About",()=>ShowAppAbout(target,app,epoch)));
   }
   panel.Children.Add(buttons);AppsRows.Children.Add(PanelCard(panel));
  }
  if(J.Items(json,"items").Length==0)AppsRows.Children.Add(Card("No apps available","This DVR has no apps available for desktop launch.",""));
 }
 bool ConfirmApp(string title,string message)=>MessageBox.Show(this,message,title,MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)==MessageBoxResult.Yes;
 async Task UninstallApp(Device? target,JsonElement app,int epoch)
 {
  if(target==null||!AppCurrent(target,epoch)||!ConfirmApp("Uninstall "+J.S(app,"name")+"?","Remove this app and its data from "+target.DisplayName+"?"))return;
  using var api=new DeviceApi(target,TimeSpan.FromSeconds(120));await api.Post("v1/apps/action",new{id=J.S(app,"id"),action="uninstall",confirmed=true},lifetime.Token);
  if(AppCurrent(target,epoch)){Status("App uninstalled.");if(view=="Apps")await Reload();}
 }
 async Task ShowAppAbout(Device? target,JsonElement app,int epoch)
 {
  if(target==null||!AppCurrent(target,epoch))return;int page=++appPage,mine=generation;Status("Reading app information…");
  using var api=new DeviceApi(target,TimeSpan.FromSeconds(90));var info=await api.Get("v1/apps/details?id="+Uri.EscapeDataString(J.S(app,"id")),lifetime.Token);
  if(AppCurrent(target,epoch)&&page==appPage&&mine==generation&&view=="Apps"){RenderAppAbout(info,target,epoch);Status("App info · "+J.S(info,"name"));}
 }
 void RenderAppAbout(JsonElement info,Device? target,int epoch)
 {
  int currentPage=++appPage;AppsRows.Children.Clear();AppsRows.Children.Add(AppButton("← Apps",async()=>{if(preview){RenderApps(AppFixtures(),null);return;}await Reload();}));
  var header=new StackPanel();header.Children.Add(AppIdentity(info,target));var actions=new WrapPanel();string id=J.S(info,"id");
  actions.Children.Add(AppButton("Open on DVR",()=>Change("launch")));
  actions.Children.Add(AppButton("Force stop",()=>Change("force-stop","Stop "+J.S(info,"name")+"? Any playback in this app will end.")));
  actions.Children.Add(AppButton("Uninstall",()=>UninstallApp(target,info,epoch)));header.Children.Add(actions);AppsRows.Children.Add(PanelCard(header));
  var permissions=new StackPanel();foreach(var p in J.Items(info,"permissions"))
  {
   string name=J.S(p,"name");var toggle=new CheckBox{Content=name.Replace("android.permission.","").Replace('_',' '),IsChecked=Yes(p,"granted"),IsEnabled=Yes(p,"editable"),Margin=new(0,7,0,7),ToolTip=name};
   toggle.Click+=async(_,_)=>{if(target==null||!AppCurrent(target,epoch))return;toggle.IsEnabled=false;try{using var api=new DeviceApi(target,TimeSpan.FromSeconds(90));await api.Post("v1/apps/action",new{id,action="permission",permission=name,granted=toggle.IsChecked==true},lifetime.Token);await ShowAppAbout(target,info,epoch);}catch(Exception error){toggle.IsChecked=Yes(p,"granted");Error(error);}finally{toggle.IsEnabled=Yes(p,"editable");}};permissions.Children.Add(toggle);
  }
  if(permissions.Children.Count==0)permissions.Children.Add(AppText("No permissions reported by Android.",14,true));
  permissions.Children.Add(AppText("Android manages permissions shown in grey.",12,true));
  AppsRows.Children.Add(PanelCard(new Expander{Header="Permissions",Content=permissions,Padding=new(0,6,0,0)}));
  var defaults=new StackPanel();defaults.Children.Add(AppText("Reset the links and actions this app opens by default.",14,true));var defaultsButton=AppButton("Clear defaults",()=>Change("clear-defaults"));defaultsButton.IsEnabled=Yes(info,"can_clear_defaults");defaults.Children.Add(defaultsButton);AppsRows.Children.Add(PanelCard(new Expander{Header="Open by default",Content=defaults}));
  string install=J.S(info,"installed_at"),updated=J.S(info,"updated_at");
  AppsRows.Children.Add(PanelCard(new Expander{Header="App details",Content=AppText($"Package   {J.S(info,"package")}\nVersion code   {J.S(info,"version_code")}\nTarget Android SDK   {J.S(info,"target_sdk")}\nInstalled from   {J.S(info,"installer")}\nInstalled   {install}\nUpdated   {updated}",13,true)}));
  var storage=new StackPanel();storage.Children.Add(AppText("Storage & cache",19));var sizes=J.P(info,"storage");
  string Size(string field)=>J.P(sizes,field).TryGetInt64(out var bytes)?(bytes/(1024d*1024)).ToString("0.0")+" MB":"Unavailable";
  storage.Children.Add(AppText("App size   "+Size("app")+"     User data (including cache)   "+Size("data")+"     Cache   "+Size("cache"),14,true));
  var storageActions=new WrapPanel{Margin=new(0,14,0,0)};var cache=AppButton("Clear cache",()=>Change("clear-cache"));cache.IsEnabled=Yes(info,"can_clear_cache");if(!cache.IsEnabled)cache.ToolTip="This Android version cannot clear one app’s cache.";storageActions.Children.Add(cache);
  storageActions.Children.Add(AppButton("Clear data",()=>Change("clear-data","Permanently delete this app’s accounts, sign-ins, settings and downloaded content on the DVR?")));storage.Children.Add(storageActions);AppsRows.Children.Add(PanelCard(storage));
  async Task Change(string action,string? confirmation=null)
  {
   if(target==null||!AppCurrent(target,epoch))return;if(confirmation!=null&&!ConfirmApp(action=="clear-data"?"Clear app data?":"Force stop?",confirmation))return;
   using var api=new DeviceApi(target,TimeSpan.FromSeconds(120));
   if(action=="launch")await api.Post("v1/apps/launch",new{id},lifetime.Token);
   else if(action=="clear-data")await api.Post("v1/apps/action",new{id,action,confirmed=true},lifetime.Token);
   else await api.Post("v1/apps/action",new{id,action},lifetime.Token);
   if(AppCurrent(target,epoch)&&view=="Apps"&&currentPage==appPage){if(action=="launch")Status("App opened on your OpenTiVo.");else await ShowAppAbout(target,info,epoch);}
  }
 }
 void InitializeAppManagement()
 {
  AllowDrop=true;PreviewDragOver+=(_,e)=>{if(e.Data.GetDataPresent(DataFormats.FileDrop)){e.Effects=ApkDrop.Files(e.Data.GetData(DataFormats.FileDrop) as string[])!=null&&!apkImportBusy?DragDropEffects.Copy:DragDropEffects.None;e.Handled=true;}};
  PreviewDrop+=async(_,e)=>{if(!e.Data.GetDataPresent(DataFormats.FileDrop))return;e.Handled=true;var path=ApkDrop.Files(e.Data.GetData(DataFormats.FileDrop) as string[]);if(path==null){Status("Drop one .apk file to review an Android TV app.");return;}await ImportApk(path);};
 }
 async Task ImportApk(string path)
 {
  if(apkImportBusy||preview)return;var target=device;int epoch=deviceEpoch;
  if(target==null||target.IsNative||string.IsNullOrEmpty(target.Token)){Status("Select and pair an OpenTiVo DVR before dropping an APK.");return;}
  apkImportBusy=true;string pending="";bool started=false;
  try
  {
   var file=new FileInfo(path);if(!file.Exists||file.Length is <=0 or >512L*1024*1024)throw new InvalidDataException("Choose an APK of 512 MB or less.");
   using var api=new DeviceApi(target,TimeSpan.FromSeconds(120));
   var support=await api.Get("v1/android/support",lifetime.Token);if(!Yes(support,"can_install"))throw new InvalidOperationException(J.S(support,"message"));
   Status("Uploading APK for review…");var uploaded=await api.UploadApk(path,new Progress<(long Done,long Total)>(p=>{if(AppCurrent(target,epoch))Status($"Uploading APK · {p.Done*100/Math.Max(1,p.Total)}%");}),lifetime.Token);pending=J.S(uploaded,"id");
   var review=await api.Get("v1/apps/apks/"+pending+"/review",lifetime.Token);
   if(!AppCurrent(target,epoch))return;
   var dialog=ApkConfirmation(review,target);bool install=dialog.ShowDialog()==true;
   if(!install||!AppCurrent(target,epoch))return;
   started=true;var job=await api.Post("v1/android/install-jobs",new{import_id=pending,sha256=J.S(review,"sha256"),package=J.S(review,"package"),target_id=J.S(review,"target_id"),confirmed=true},lifetime.Token);
   for(int n=0;n<300;n++)
   {
    if(!AppCurrent(target,epoch))return;Status(J.S(job,"message"));string phase=J.S(job,"phase");
    if(phase=="installed"){SetView("Apps");await Reload();Status(J.S(review,"name")+" installed on "+target.DisplayName+".");return;}
    if(phase is "error" or "interrupted")throw new InvalidOperationException(J.S(job,"message"));
    await Task.Delay(2000,lifetime.Token);job=await api.Get("v1/android/install-jobs/"+J.S(job,"id"),lifetime.Token);
   }
   Status("Installation is continuing on the DVR. Check Apps after it finishes.");
  }
  catch(OperationCanceledException){}catch(Exception error){Error(error);}
  finally
  {
   if(pending.Length>0&&!started)try{using var api=new DeviceApi(target);await api.Post("v1/apps/apks/discard",new{id=pending},lifetime.Token);}catch(Exception){}
   apkImportBusy=false;
  }
 }
 Window ApkConfirmation(JsonElement review,Device target)
 {
  var body=new StackPanel{Margin=new(26)};body.Children.Add(AppText("Install application?",25));body.Children.Add(AppIdentity(review,target));body.Children.Add(AppText("Would you like to install this application on "+target.DisplayName+"?",16));body.Children.Add(AppText(J.S(review,"message"),13,true));
  var dialog=new Window{Title="Install Android TV app",Width=550,SizeToContent=SizeToContent.Height,ResizeMode=ResizeMode.NoResize,WindowStartupLocation=WindowStartupLocation.CenterOwner,Content=body,Background=(Brush)FindResource("ThemeBrush06182A"),Foreground=(Brush)FindResource("TextBrush")};if(IsLoaded)dialog.Owner=this;
  var buttons=new WrapPanel{HorizontalAlignment=HorizontalAlignment.Right,Margin=new(0,20,0,0)};var cancel=new Button{Content="Cancel",IsCancel=true,IsDefault=true,Margin=new(0,0,12,0)};cancel.Click+=(_,_)=>dialog.DialogResult=false;var install=new Button{Content="Install",IsEnabled=Yes(review,"can_install"),Background=(Brush)FindResource("Primary")};install.Click+=(_,_)=>dialog.DialogResult=true;buttons.Children.Add(cancel);buttons.Children.Add(install);body.Children.Add(buttons);return dialog;
 }
 static JsonElement AppFixtures()=>JsonSerializer.SerializeToElement(new{items=new object[]{new{id="youtube",name="YouTube",visible=true},new{id="android:org.jellyfin.androidtv",name="Jellyfin",version="0.20.2"},new{id="android:com.netflix.ninja",name="Netflix",version="11.0.1"}}});
 void PreviewAppAbout()=>RenderAppAbout(JsonSerializer.SerializeToElement(new{id="android:org.jellyfin.androidtv",name="Jellyfin",package="org.jellyfin.androidtv",version="0.20.2",version_code="200299",target_sdk="36",installer="APK / sideload",installed_at="2026-12-13 02:47",updated_at="2026-12-13 02:47",permissions=new[]{new{name="android.permission.RECORD_AUDIO",granted=false,editable=true},new{name="android.permission.INTERNET",granted=true,editable=false}},storage=new{app=62400000,data=12900000,cache=2600000},can_clear_cache=true,can_clear_defaults=true}),null,0);
}

public static class ApkDrop
{
 public static string? Files(string[]? paths)=>paths is {Length:1}&&string.Equals(Path.GetExtension(paths[0]),".apk",StringComparison.OrdinalIgnoreCase)?paths[0]:null;
}
