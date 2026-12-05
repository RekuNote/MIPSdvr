using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 PcLibraryManager? pcLibraryManager;PcMediaServer? pcMediaServer;PcLibraryPage? pcLibraryPage;bool pcInitializing,pcSyncing,pcMetadataAgain;readonly HashSet<string> pcRestored=[];
 void EnsurePcLibraryPreview(){if(!preview)return;pcLibraryPage??=new(this,null,()=>Task.CompletedTask,()=>Task.CompletedTask,_=>{});MusicPanel.Child=pcLibraryPage;}
 async Task EnsurePcLibraries()
 {
  if(preview){EnsurePcLibraryPreview();return;}if(pcLibraryManager!=null||pcInitializing)return;pcInitializing=true;
  try
  {
   pcLibraryManager=new();pcLibraryPage=new(this,pcLibraryManager,SharePcLibraries,StopPcSharing,OpenPcItem);MusicPanel.Child=pcLibraryPage;
   pcLibraryManager.Changed+=()=>{if(lifetime.IsCancellationRequested||Dispatcher.HasShutdownStarted)return;Dispatcher.BeginInvoke(()=>{pcLibraryPage.Refresh();SchedulePcMetadata();});};pcLibraryManager.Progress+=value=>{if(!lifetime.IsCancellationRequested&&!Dispatcher.HasShutdownStarted)Dispatcher.BeginInvoke(()=>pcLibraryPage.SetProgress(value));};
   await pcLibraryManager.InitializeAsync();if(pcLibraryManager.SharingEnabled&&pcLibraryManager.Peers().Length>0&&pcLibraryManager.Libraries().Length>0)StartPcServer();
  }
  catch(Exception error){Status("PC libraries: "+error.Message);MusicPanel.Child=new TextBlock{Text="PC libraries could not be opened. "+error.Message,TextWrapping=TextWrapping.Wrap,Margin=new(20)};}
  finally{pcInitializing=false;}
 }
 PcMediaServer StartPcServer()
 {
  if(pcLibraryManager==null)throw new InvalidOperationException("PC libraries are not ready.");return pcMediaServer??=new(pcLibraryManager);
 }
 async Task LoadLocalMedia(){await EnsurePcLibraries();pcLibraryPage?.Refresh();}
 async Task SharePcLibraries()
 {
  await EnsurePcLibraries();if(pcLibraryManager==null||pcLibraryPage==null)return;if(device==null||device.IsNative||!device.Paired||!device.Supports("pc_libraries"))throw new InvalidOperationException("Select a paired OpenTiVo with the PC Media Library update installed.");if(pcLibraryManager.Libraries().Length==0)throw new InvalidOperationException("Add at least one folder library first.");var target=device;
  pcLibraryPage.SetStatus("Connecting PC libraries to "+target.DisplayName+"…");await pcLibraryManager.SetSharingAsync(true,lifetime.Token);await LibraryDeviceSync.RegisterAsync(pcLibraryManager,StartPcServer(),target,lifetime.Token);pcRestored.Add(target.Id);pcLibraryPage.SetStatus("PC libraries are shared with "+target.DisplayName+".");SchedulePcMetadata();
 }
 async Task StopPcSharing()
 {
  if(pcLibraryManager==null)return;await pcLibraryManager.SetSharingAsync(false,lifetime.Token);pcMediaServer?.Dispose();pcMediaServer=null;pcLibraryManager.CancelMetadata(false);
  if(device?.Paired==true&&!device.IsNative&&pcLibraryManager.Peers().Any(peer=>peer.Id==device.Id)){try{await LibraryDeviceSync.UnregisterAsync(pcLibraryManager,device,lifetime.Token);}catch(Exception error)when(error is IOException or System.Net.Http.HttpRequestException or OperationCanceledException){}}
  pcLibraryPage?.SetStatus("PC library sharing is stopped.");
 }
 void RestorePcLink()
 {
  if(preview||pcLibraryManager==null||!pcLibraryManager.SharingEnabled||device?.Supports("pc_libraries")!=true||!device.Paired||!pcLibraryManager.Peers().Any(peer=>peer.Id==device.Id)||!pcRestored.Add(device.Id))return;var target=device;_=Restore();
  async Task Restore(){try{await LibraryDeviceSync.RegisterAsync(pcLibraryManager,StartPcServer(),target,lifetime.Token);if(device==target)SchedulePcMetadata();}catch(Exception error){pcRestored.Remove(target.Id);pcLibraryPage?.SetStatus("Library connection: "+error.Message);}}
 }
 void SchedulePcMetadata()
 {
  if(pcSyncing){pcMetadataAgain=true;return;}if(preview||pcLibraryManager==null||!pcLibraryManager.SharingEnabled||device?.Supports("pc_libraries")!=true||!device.Paired||!pcLibraryManager.Peers().Any(peer=>peer.Id==device.Id))return;
  if(!pcLibraryManager.Libraries().Any(root=>!root.Indexing&&root.Items.Any(item=>item.Type is "Movie" or "Series" or "Episode"&&item.MetadataDeviceId.Length==0)))return;
  // The manager owns the run: Stop metadata on the page cancels it and holds automatic passes until Refresh metadata.
  var manager=pcLibraryManager;var run=manager.BeginMetadata(lifetime.Token);if(run==null)return;run.CancelAfter(TimeSpan.FromMinutes(20));pcSyncing=true;pcMetadataAgain=false;var source=device;pcLibraryPage?.SetMetadataRunning(true);
  _=Run();async Task Run(){try{await LibraryDeviceSync.MetadataAsync(manager,source,new Progress<string>(message=>{if(!manager.MetadataCancelled)pcLibraryPage?.SetStatus(message);}),run.Token);pcLibraryPage?.SetStatus("Metadata refreshed through "+source.DisplayName+".");}catch(OperationCanceledException){if(manager.MetadataCancelled)pcLibraryPage?.SetStatus("Metadata lookup cancelled. Choose Refresh metadata to try again.");}catch(Exception error){pcLibraryPage?.SetStatus("Metadata: "+error.Message);}finally{manager.EndMetadata(run);pcSyncing=false;pcLibraryPage?.SetMetadataRunning(false);if(pcMetadataAgain&&!lifetime.IsCancellationRequested)SchedulePcMetadata();}}
 }
 void OpenPcItem(PcLibraryItem item)
 {
  if(pcLibraryManager==null)return;var current=pcLibraryManager.Resolve(item.Id);OpenLocalMedia(SafeLibraryFiles.Candidate(current.Library,current.Item.RelativePath),current.Item.Type=="Photo");
 }
 void OpenLocalMedia(string file,bool photo)
 {
  if(photo){var image=new BitmapImage();image.BeginInit();image.UriSource=new Uri(file);image.DecodePixelWidth=1800;image.CacheOption=BitmapCacheOption.OnLoad;image.EndInit();var window=new Window{Title=Path.GetFileName(file)+" — OpenTiVo Desktop",Owner=this,Width=900,Height=650,WindowStartupLocation=WindowStartupLocation.CenterOwner,Content=new Image{Source=image,Stretch=Stretch.Uniform,Margin=new(18)}};window.Show();}else{var player=PlayerWindow.CreateLocal(file);player.Owner=this;player.Show();}
 }
}
