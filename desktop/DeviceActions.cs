using System.Text.Json;
using System.Windows;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 CancellationTokenSource? detailsLoad;MediaItem? actionItem;Device? actionDevice;DeviceActions deviceActions=new();bool actionBusy;
 void ScheduleDeviceActions()
 {
  if(view!="Details")return;
  if(actionItem==selected&&actionDevice==device){RenderDeviceActions();return;}
  detailsLoad?.Cancel();actionItem=selected;actionDevice=device;deviceActions=new();actionBusy=false;DetailsActionStatus.Text="";
  if(preview){deviceActions=new(){PlayOnTiVo=true,DownloadToTiVo=true,WatchlistSupported=true,WishlistSupported=true};RenderDeviceActions();return;}
  RenderDeviceActions();if(selected==null||device?.Supports("device_actions")!=true)return;
  detailsLoad=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);detailsLoad.CancelAfter(TimeSpan.FromMinutes(3));DetailsActionStatus.Text="Checking available DVR actions…";_=LoadDeviceActions(selected,device,detailsLoad.Token);
 }
 async Task LoadDeviceActions(MediaItem item,Device source,CancellationToken token)
 {
  try{using var api=new DeviceApi(source);var result=await api.Ready("v1/media/"+Uri.EscapeDataString(item.Id)+"/actions",token);if(token.IsCancellationRequested||view!="Details"||selected!=item||device!=source)return;deviceActions=DeviceActions.From(result);DetailsActionStatus.Text=deviceActions.DownloadState.Length>0?"DVR download: "+deviceActions.DownloadState:"";RenderDeviceActions();}
  catch(Exception error){if(!token.IsCancellationRequested&&view=="Details"&&selected==item&&device==source)DetailsActionStatus.Text=Friendly(error);}
 }
 void RenderDeviceActions()
 {
  bool stream=selected!=null&&(preview||deviceActions.CanStream(selected));bool transfer=selected!=null&&(preview||deviceActions.CanTransfer(selected));DetailsPlay.Visibility=stream?Visibility.Visible:Visibility.Collapsed;DetailsPlay.IsEnabled=stream&&!preview;DetailsTransfer.Visibility=transfer?Visibility.Visible:Visibility.Collapsed;DetailsTransfer.IsEnabled=transfer&&!preview&&operation==null;
  bool live=selected?.ChannelNumber is{Length:>0}&&device?.Supports("device_actions")!=true;DetailsWatch.Visibility=deviceActions.PlayOnTiVo||live?Visibility.Visible:Visibility.Collapsed;DetailsWatch.IsEnabled=!preview&&!actionBusy;
  DetailsDownload.Visibility=deviceActions.DownloadToTiVo?Visibility.Visible:Visibility.Collapsed;DetailsDownload.IsEnabled=!preview&&!actionBusy;
  DetailsWatchlist.Visibility=deviceActions.WatchlistSupported?Visibility.Visible:Visibility.Collapsed;DetailsWatchlist.IsEnabled=!preview&&!actionBusy;DetailsWatchlist.Content=IconLabel("star",deviceActions.InWatchlist?"Remove from Watchlist":"Add to Watchlist");
  DetailsWishlist.Visibility=deviceActions.WishlistSupported?Visibility.Visible:Visibility.Collapsed;DetailsWishlist.IsEnabled=!preview&&!actionBusy;
 }
 async Task PerformDeviceAction(string name,object body)
 {
  if(preview||actionBusy||selected==null||device?.Supports("device_actions")!=true)return;
  bool allowed=name switch{"play-on-tivo"=>deviceActions.PlayOnTiVo,"download-to-tivo"=>deviceActions.DownloadToTiVo,"watchlist"=>deviceActions.WatchlistSupported,"wishlist"=>deviceActions.WishlistSupported,_=>false};if(!allowed)return;
  var item=selected;var target=device;actionBusy=true;RenderDeviceActions();DetailsActionStatus.Text="Sending to "+target.DisplayName+"…";
  try
  {
   using var api=new DeviceApi(target);using var timeout=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);timeout.CancelAfter(TimeSpan.FromSeconds(25));var result=await api.Post("v1/media/"+Uri.EscapeDataString(item.Id)+"/"+name,body,timeout.Token);
   if(view!="Details"||selected!=item||device!=target)return;var message=J.S(result,"message");DetailsActionStatus.Text=message.Length>0?message:name=="play-on-tivo"?"Playing on your TiVo.":name=="download-to-tivo"?"Download queued on your TiVo.":name=="watchlist"?"Watchlist updated.":"WishList Search created.";
   if(name!="play-on-tivo"){var updated=await api.Ready("v1/media/"+Uri.EscapeDataString(item.Id)+"/actions",timeout.Token);if(view=="Details"&&selected==item&&device==target)deviceActions=DeviceActions.From(updated);}
  }
  catch(Exception error){if(view=="Details"&&selected==item&&device==target)DetailsActionStatus.Text=Friendly(error);}
  finally{if(view=="Details"&&selected==item&&device==target){actionBusy=false;RenderDeviceActions();}}
 }
 async void DevicePlayClick(object sender,RoutedEventArgs e){if(deviceActions.PlayOnTiVo)await PerformDeviceAction("play-on-tivo",new{});else if(device?.Supports("device_actions")!=true&&selected?.ChannelNumber is{Length:>0})WatchClick(sender,e);}
 async void DeviceDownloadClick(object sender,RoutedEventArgs e)=>await PerformDeviceAction("download-to-tivo",new{});
 async void DeviceWatchlistClick(object sender,RoutedEventArgs e)=>await PerformDeviceAction("watchlist",new{enabled=!deviceActions.InWatchlist});
 async void DeviceWishlistClick(object sender,RoutedEventArgs e)=>await PerformDeviceAction("wishlist",new{});
}
