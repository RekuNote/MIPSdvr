using Microsoft.Win32;
using System.Collections.ObjectModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Interop;

namespace MIPSdvr.Desktop;

public partial class MainWindow : Window
{
 readonly TorrentsPage torrentsPage;
 public ObservableCollection<Device> Devices{get;}=[];public ObservableCollection<MediaItem> VisibleItems{get;}=[];
 readonly SettingsStore settings=new();readonly bool preview;readonly SemaphoreSlim remoteGate=new(1);
 readonly CancellationTokenSource lifetime=new();CancellationTokenSource? load,discovery,operation,artLoad;
 List<MediaItem> items=[];List<GuideChannel> guideChannels=[];List<Button> guideCells=[];int totalItems;string catalogPath="",catalogKind="Movie";int deviceEpoch;bool pageLoading;string providerNotice="",detailsListItemId="",seriesParentQuery="";MediaItem? parentSeries;MediaItem? selected;Device? device;string view="Now",detailsOrigin="Now";DateTimeOffset guideStart;int generation;
 [DllImport("dwmapi.dll")]static extern int DwmSetWindowAttribute(IntPtr window,int attribute,ref int value,int length);
 public MainWindow(bool preview=false,bool startOnBoot=false)
 {
  InitializeComponent();this.preview=preview;DataContext=this;torrentsPage=new(Status);TorrentsPanel.Child=torrentsPage;
  Width=Math.Min(1240,SystemParameters.WorkArea.Width*.96);Height=Math.Min(830,SystemParameters.WorkArea.Height*.96);
  if(preview)Title="OpenTiVo Desktop — Preview";
  SourceInitialized+=(_,_)=>{int dark=1;DwmSetWindowAttribute(new WindowInteropHelper(this).Handle,20,ref dark,sizeof(int));};
  SetIcons();InitializeDesktopLifetime(startOnBoot);InitializeDesktopNotifications();InitializeDiscordSharing();
  DownloadFolderText.Text=settings.Downloads;guideStart=DateTimeOffset.Now.AddMinutes(-DateTimeOffset.Now.Minute%30).AddSeconds(-DateTimeOffset.Now.Second);
  BuildRemote();PreviewKeyDown+=RemoteKey;Closed+=(_,_)=>{CloseRemoteDisplay();torrentsPage.Dispose();lifetime.Cancel();load?.Cancel();discovery?.Cancel();operation?.Cancel();artLoad?.Cancel();pcLibraryManager?.CancelMetadata(false);pcMediaServer?.Dispose();pcLibraryManager?.Dispose();};Loaded+=async(_,_)=>{if(preview)LoadPreview();else{await EnsurePcLibraries();await Discover();}};SetView("Now");
 }
 void TitleDrag(object sender,MouseButtonEventArgs e){if(e.ChangedButton!=MouseButton.Left)return;if(e.ClickCount==2)WindowState=WindowState==WindowState.Maximized?WindowState.Normal:WindowState.Maximized;else DragMove();}
 void MinimizeClick(object sender,RoutedEventArgs e)=>WindowState=WindowState.Minimized;
 void MaximizeClick(object sender,RoutedEventArgs e)=>WindowState=WindowState==WindowState.Maximized?WindowState.Normal:WindowState.Maximized;
 void CloseClick(object sender,RoutedEventArgs e)=>Close();
 async void DiscoverClick(object sender,RoutedEventArgs e)=>await Discover();
 async Task Discover()
 {
  if(preview){Status("Preview device selected. No network requests are sent.");return;}
  discovery?.Cancel();discovery=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);discovery.CancelAfter(TimeSpan.FromSeconds(8));
  Status("Searching the local network for TiVo and OpenTiVo…");DeviceCaption.Text="Searching your local network…";
  foreach(var saved in settings.Devices){if(Devices.All(d=>d.Id!=saved.Id))AddDevice(new(){Id=saved.Id,Address=saved.Address,Name=saved.Name,Port=saved.Port,IsNative=saved.IsNative});}
  var heard=new HashSet<string>();try{await LanDiscovery.Discover(d=>Dispatcher.Invoke(()=>{heard.Add(d.Id);AddDevice(d);}),discovery.Token);}catch(OperationCanceledException){}catch(Exception e){Status(Friendly(e));}
  DeviceCaption.Text=heard.Count>0?$"{heard.Count} device{(heard.Count==1?"":"s")} responded":Devices.Count>0?"Saved DVRs · none responded to discovery":"No DVR found · use Add address";
  Status(heard.Count>0?"Device search complete.":"No DVR responded to discovery. Saved devices remain available; you can also add an address.");
 }
 void AddDevice(Device found)
 {
  if(string.IsNullOrWhiteSpace(found.Address)||string.IsNullOrWhiteSpace(found.Id))return;
  var existing=Devices.FirstOrDefault(d=>d.Id==found.Id||d.Address==found.Address&&d.IsNative==found.IsNative);
  if(existing!=null){existing.Update(found);if(ReferenceEquals(existing,device)){UpdateDeviceLabels();if(!preview&&existing.Paired&&items.Count==0&&view is "Now" or "Catalog")_=Reload();}return;}
  settings.Apply(found);Devices.Add(found);if(DevicePicker.SelectedIndex<0)DevicePicker.SelectedIndex=0;
 }
 async void DeviceChanged(object sender,SelectionChangedEventArgs e)
 {
  DesktopTheme.Apply("blue");notificationSource="";
  CloseRemoteDisplay();torrentsPage.Deactivate();int epoch=++deviceEpoch;load?.Cancel();generation++;artLoad?.Cancel();device=DevicePicker.SelectedItem as Device;nowPlaying=null;FollowNowPlaying();var target=device;selected=null;items=[];guideChannels=[];parentSeries=null;catalogPath="";VisibleItems.Clear();UpdateDeviceLabels();UpdateHero();
  if(target!=null&&!target.IsNative&&!preview)
  {
   try{using var api=new DeviceApi(target);var info=await api.Get("v1/info",lifetime.Token);if(epoch!=deviceEpoch)return;target.Update(new(){Name=J.S(info,"name"),Id=target.Id,Address=target.Address,Port=target.Port,Version=J.S(info,"version"),Capabilities=J.Items(info,"capabilities").Select(x=>x.ToString()).ToArray()});UpdateDeviceLabels();}catch(Exception error){if(epoch==deviceEpoch)Status(Friendly(error));}
  }
  if(epoch!=deviceEpoch)return;if(view=="Details")SetView("Now");await Reload();
 }
 void UpdateDeviceLabels()
 {
  RestorePcLink();
  ManageDeviceName.Text=device?.DisplayName??"Select a device";ManageDeviceDetail.Text=device==null?"Find a DVR on your local network or add its address.":$"{device.Detail} · {device.Address}"+(device.Paired?device.IsNative?" · Media Access Key saved":" · Paired":" · Not paired");PairButton.Content=device?.IsNative==true?"Configure Media Access Key":"Pair this computer";
  DevicePicker.IsEnabled=operation==null;PairButton.IsEnabled=device!=null&&!preview&&operation==null;UploadButton.IsEnabled=!preview&&device?.Supports("updates")==true&&device.Paired&&operation==null;
  if(device!=null)DeviceCaption.Text=preview?"Preview device · no network connection":device.Detail+(device.Paired?" · Paired":device.IsNative?" · Add Media Access Key":" · Pair in Manage");
  UpdateRemoteDisplayControls();_=ConfigureDiscord();
  _=RefreshDesktopStatus();
 }
 async void NavigateClick(object sender,RoutedEventArgs e){var tag=(sender as FrameworkElement)?.Tag?.ToString();if(tag!=null){if(tag=="Catalog"){catalogPath="";parentSeries=null;}if(tag=="Now")ShowNowPlayingPreview();SetView(tag);await Reload();}}
 void SetView(string name)
 {
  if(name!="Torrents")torrentsPage.Deactivate();TorrentsPanel.Visibility=name=="Torrents"?Visibility.Visible:Visibility.Collapsed;
  load?.Cancel();detailsLoad?.Cancel();variantsLoad?.Cancel();if(name!="Details"){variantGroup="";variantDevice=null;}if(name!="Details"){actionItem=null;actionDevice=null;}generation++;if(name!=view&&name!="Details"&&view!="Details"){selected=null;if(name is "Now" or "Catalog"){items=[];VisibleItems.Clear();}}view=name;foreach(var child in new FrameworkElement[]{ListPanel,GuidePanel,AppsPanel,MessagesPanel,ManagePanel,MusicPanel,RemotePanel,DetailsPanel,EmptyPanel})child.Visibility=Visibility.Collapsed;
  Hero.Visibility=name is "Now" or "Catalog" or "Guide"?Visibility.Visible:Visibility.Collapsed;TopTabs.Visibility=name=="Remote"?Visibility.Collapsed:Visibility.Visible;
  ListPanel.Visibility=name is "Now" or "Catalog"?Visibility.Visible:Visibility.Collapsed;GuidePanel.Visibility=name=="Guide"?Visibility.Visible:Visibility.Collapsed;AppsPanel.Visibility=name=="Apps"?Visibility.Visible:Visibility.Collapsed;ManagePanel.Visibility=name=="Manage"?Visibility.Visible:Visibility.Collapsed;MessagesPanel.Visibility=name=="Messages"?Visibility.Visible:Visibility.Collapsed;MusicPanel.Visibility=name=="Music"?Visibility.Visible:Visibility.Collapsed;RemotePanel.Visibility=name=="Remote"?Visibility.Visible:Visibility.Collapsed;
  WatchButton.Visibility=name is "Guide" or "Now" or "Catalog"?Visibility.Visible:Visibility.Collapsed;TransferButton.Visibility=name is "Now" or "Catalog"?Visibility.Visible:Visibility.Collapsed;SearchBox.IsEnabled=name is "Now" or "Catalog";SearchBox.ToolTip=name=="Catalog"?"Search movies and shows (Enter)":"Filter this list (Enter)";
  WatchButton.Background=(Brush)FindResource("Primary");WatchButton.BorderBrush=DesktopTheme.Brush(Color.FromRgb(53,190,255));if(name=="Guide"){PlayButton.ClearValue(Button.BackgroundProperty);PlayButton.ClearValue(Button.BorderBrushProperty);}else{PlayButton.Background=(Brush)FindResource("Primary");PlayButton.BorderBrush=DesktopTheme.Brush(Color.FromRgb(53,190,255));}
  DetailsPanel.Visibility=name=="Details"?Visibility.Visible:Visibility.Collapsed;Hero.Height=name=="Guide"?206:242;HeroDescription.MaxHeight=name=="Guide"?43:78;HeroDescription.Margin=new(0,name=="Guide"?8:15,0,0);CatalogMovies.Visibility=CatalogSeries.Visibility=name=="Catalog"?Visibility.Visible:Visibility.Collapsed;
  foreach(var b in new[]{NavNow,NavGuide,NavMusic,NavMessages,NavTorrents,NavRemote,TabShows,TabWatch,TabApps,TabManage}){bool active=b.Tag?.ToString()==(name=="Details"?detailsOrigin:name);b.Background=active?(Brush)FindResource("Primary"):b.Style==FindResource("Nav")?Brushes.Transparent:DesktopTheme.Brush(Color.FromRgb(24,44,67));if(active)b.BorderBrush=DesktopTheme.Brush(Color.FromRgb(58,189,255));}
  if(name=="Remote")Status("Remote Control · keyboard shortcuts are active in this view.");FollowNowPlaying();UpdateHero();
 }
 async void RefreshClick(object sender,RoutedEventArgs e)=>await Reload();
 async void SearchKeyDown(object sender,KeyEventArgs e){if(e.Key==Key.Enter){e.Handled=true;if(view=="Catalog"&&catalogPath.Length==0)await Reload();else if(view is "Now" or "Catalog")Filter();}}
 void Filter(){var previous=selected?.Id;VisibleItems.Clear();var query=SearchBox.Text.Trim();foreach(var item in items.Where(i=>view=="Catalog"&&catalogPath.Length==0||query.Length==0||(i.Title+" "+i.Episode).Contains(query,StringComparison.CurrentCultureIgnoreCase)))VisibleItems.Add(item);if(operation==null)FooterText.Text=$"{VisibleItems.Count}"+(totalItems>items.Count?$" of {totalItems}":"")+$" {(view=="Catalog"?"titles":"recordings")}";var keep=VisibleItems.FirstOrDefault(i=>i.Id==previous);if(VisibleItems.Count>0&&(keep!=null||view!="Now"))RecordingsGrid.SelectedItem=keep??VisibleItems[0];else{RecordingsGrid.SelectedItem=null;selected=null;UpdateHero();}}
 async Task Reload()
 {
  if(view=="Torrents"){await torrentsPage.Activate(device,preview);return;}
  if(!IsInitialized)return;if(preview){RenderPreview();return;}
  load?.Cancel();load=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);load.CancelAfter(TimeSpan.FromMinutes(3));int mine=++generation;var token=load.Token;
  UpdateDeviceLabels();if(view is "Manage" or "Remote" or "Details")return;
  if(view=="Music"){await LoadLocalMedia();return;}
  if(device==null){Empty("Choose your DVR","Find devices on your local network, or add its address.");return;}
  if(device.IsNative&&view!="Now"){Empty("This TiVo uses its own TV interface",view=="Guide"?"Use Guide on the remote to open the original TiVo guide. Desktop guide data is available on OpenTiVo devices.":"This feature is not advertised by the selected TiVo. You can browse its recordings and use Remote Control.");return;}
  if(!device.Paired){Empty("Connect to "+device.DisplayName,device.IsNative?"Configure its Media Access Key in Manage to load recordings.":"Choose Manage and pair this computer to browse your OpenTiVo.");return;}
  providerNotice="";Status("Loading "+(view=="Now"?"recordings":view=="Catalog"?"movies and shows":view.ToLowerInvariant())+"…");
  try
  {
   if(view is "Now" or "Catalog")
   {
    int resultTotal=0;List<MediaItem> result;if(device.IsNative)result=await NativeTiVo.Recordings(device,token);else{using var api=new DeviceApi(device);var path=ListPath(0);var json=await GetReady(api,path,token,partial=>{if(mine!=generation)return;var rows=J.Items(partial,"items");if(rows.Length>0){items=rows.Select(row=>MediaItem.From(row,view=="Catalog")).ToList();totalItems=(int)J.D(partial,"total");EmptyPanel.Visibility=Visibility.Collapsed;Filter();UpdateListActions();}});providerNotice=J.S(json,"error");result=J.Items(json,"items","Items").Select(x=>MediaItem.From(x,view=="Catalog")).ToList();resultTotal=(int)J.D(json,"total");}
    if(mine!=generation)return;totalItems=Math.Max(resultTotal,result.Count);items=result;EmptyPanel.Visibility=Visibility.Collapsed;Filter();UpdateListActions();if(items.Count==0)Empty(view=="Now"?"No recordings yet":"No titles found",view=="Now"?"Record a programme on your DVR to see it here.":"Try another search, or check the selected provider libraries on your DVR.");
   }
   else if(view=="Guide")
   {
    using var api=new DeviceApi(device);var json=await GetReady(api,"v1/guide?start="+Uri.EscapeDataString(guideStart.ToUniversalTime().ToString("o"))+"&end="+Uri.EscapeDataString(guideStart.AddHours(2).ToUniversalTime().ToString("o")),token,partial=>{if(mine!=generation)return;var rows=J.Items(partial,"channels");if(rows.Length>0){EmptyPanel.Visibility=Visibility.Collapsed;RenderGuide(rows.Select(ReadChannel).ToList(),guideChannels.Count>0);}});providerNotice=J.S(json,"error");if(mine!=generation)return;var channels=J.Items(json,"channels").Select(ReadChannel).ToList();EmptyPanel.Visibility=Visibility.Collapsed;RenderGuide(channels);if(channels.Count==0)Empty("No channels available","Add streams or select a Live TV provider on your OpenTiVo.");
   }
   else if(view=="Messages")
   {
    using var api=new DeviceApi(device);var json=await api.Get("v1/messages",token);if(mine!=generation)return;EmptyPanel.Visibility=Visibility.Collapsed;MessagesRows.Children.Clear();var messages=J.Items(json,"items");foreach(var entry in messages)MessagesRows.Children.Add(Card(J.S(entry,"title"),J.S(entry,"body","description"),J.S(entry,"created_at")));if(messages.Length==0)MessagesRows.Children.Add(Card("You're up to date","No messages from this OpenTiVo.",""));
   }
   else if(view=="Apps")
   {
    using var api=new DeviceApi(device);var json=await api.Get("v1/apps",token);if(mine!=generation)return;EmptyPanel.Visibility=Visibility.Collapsed;AppsRows.Children.Clear();var appDevice=device;foreach(var item in J.Items(json,"items")){var panel=new StackPanel();panel.Children.Add(new TextBlock{Text=J.S(item,"name"),FontSize=20,FontWeight=FontWeights.SemiBold});panel.Children.Add(new TextBlock{Text=J.S(item,"description"),TextWrapping=TextWrapping.Wrap,Foreground=(Brush)FindResource("MutedBrush"),Margin=new(0,8,0,14)});var id=J.S(item,"id");var button=new Button{Content="Open on DVR",HorizontalAlignment=HorizontalAlignment.Left};button.Click+=async(_,_)=>{try{using var client=new DeviceApi(appDevice);await client.Post("v1/apps/launch",new{id},lifetime.Token);Status("App opened on your OpenTiVo.");}catch(Exception error){Error(error);}};panel.Children.Add(button);AppsRows.Children.Add(PanelCard(panel));}if(AppsRows.Children.Count==0)AppsRows.Children.Add(Card("No apps advertised","This device has no apps available for desktop launch.",""));
   }
   Status(providerNotice.Length>0?providerNotice:"Updated · "+DateTime.Now.ToString("HH:mm"));
  }
  catch(OperationCanceledException){if(!lifetime.IsCancellationRequested&&mine==generation)Status("Request cancelled or timed out. You can try Refresh.");}
  catch(Exception error){if(mine==generation){Status(Friendly(error));Empty(error is PairingRequiredException?"Pair this computer":"Unable to load this view",Friendly(error));}}
 }
 async Task<JsonElement> GetReady(DeviceApi api,string path,CancellationToken token,Action<JsonElement>? partial=null)
 {
  return await api.Ready(path,token,response=>{partial?.Invoke(response);var error=J.S(response,"error");Status(error.Length>0?error:"The DVR is refreshing provider data in the background…");});
 }
 GuideChannel ReadChannel(JsonElement e)=>new(){Id=J.S(e,"id"),Name=J.S(e,"name"),Number=J.S(e,"number"),Programs=J.Items(e,"programs").Select(p=>new GuideProgram{Id=J.S(p,"id"),Title=J.S(p,"title"),Description=J.S(p,"description"),Start=J.Date(p,"start")??guideStart,End=J.Date(p,"end")??guideStart.AddMinutes(30),ArtUrl=J.S(p,"art_url"),StreamUrl=J.S(p,"stream_url")}).ToList()};
 void RenderGuide(List<GuideChannel> channels,bool retainSelection=false)
 {
  guideChannels=channels;GuideRows.Children.Clear();guideCells.Clear();GuideDate.Text=guideStart.ToLocalTime().ToString("ddd d MMM yyyy");double available=GuideScroller.ViewportWidth;if(available<100)available=Math.Max(600,Body.ActualWidth-20);double label=176,width=Math.Max(300,available-label-2),scale=width/120;
  var header=new Canvas{Width=label+width,Height=31,Background=DesktopTheme.Brush(Color.FromRgb(23,45,69))};header.Children.Add(new TextBlock{Text="CHANNEL",Margin=new(12,8,0,0),Foreground=(Brush)FindResource("MutedBrush"),FontSize=10,FontWeight=FontWeights.SemiBold});
  for(int n=0;n<4;n++){var text=new TextBlock{Text=guideStart.AddMinutes(30*n).ToLocalTime().ToString("HH:mm"),Margin=new(10,7,0,0),FontSize=12,Foreground=DesktopTheme.Brush(Color.FromRgb(208,226,243))};Canvas.SetLeft(text,label+width*n/4);header.Children.Add(text);}GuideRows.Children.Add(header);
  int index=0;foreach(var channel in channels)
  {
   var row=new Canvas{Width=label+width,Height=43,Background=DesktopTheme.Brush(index++%2==0?Color.FromRgb(8,27,45):Color.FromRgb(11,34,55))};var titlePanel=new Grid{Width=label,Height=43};titlePanel.ColumnDefinitions.Add(new(){Width=new(35)});titlePanel.ColumnDefinitions.Add(new());titlePanel.Children.Add(new TextBlock{Text=channel.Number,VerticalAlignment=VerticalAlignment.Center,HorizontalAlignment=HorizontalAlignment.Center,Foreground=DesktopTheme.Brush(Color.FromRgb(144,178,207)),FontSize=12});var channelTitle=new TextBlock{Text=channel.Name,VerticalAlignment=VerticalAlignment.Center,Margin=new(5,0,9,0),TextTrimming=TextTrimming.CharacterEllipsis,FontSize=12,ToolTip=channel.Name};Grid.SetColumn(channelTitle,1);titlePanel.Children.Add(channelTitle);row.Children.Add(titlePanel);
   bool any=false;foreach(var program in channel.Programs.OrderBy(p=>p.Start))
   {
    var left=Math.Max(0,(program.Start-guideStart).TotalMinutes*scale);var right=Math.Min(width,(program.End-guideStart).TotalMinutes*scale);if(right<=left)continue;any=true;var b=new Button{Content=new TextBlock{Text=program.Title,TextTrimming=TextTrimming.CharacterEllipsis,FontSize=12},HorizontalContentAlignment=HorizontalAlignment.Left,Width=Math.Max(1,right-left-2),Height=41,MinHeight=0,Padding=new(10,0,8,0),Background=DesktopTheme.Brush(Color.FromRgb(19,50,79)),BorderBrush=DesktopTheme.Brush(Color.FromRgb(39,75,105)),ToolTip=$"{program.Start.ToLocalTime():HH:mm}–{program.End.ToLocalTime():HH:mm}  {program.Title}"};Canvas.SetLeft(b,label+left);Canvas.SetTop(b,1);b.Click+=(_,_)=>{SelectGuide(program,channel);foreach(var cell in guideCells){cell.Background=DesktopTheme.Brush(Color.FromRgb(19,50,79));cell.BorderBrush=DesktopTheme.Brush(Color.FromRgb(39,75,105));}b.Background=(Brush)FindResource("Primary");b.BorderBrush=DesktopTheme.Brush(Color.FromRgb(81,205,255));};guideCells.Add(b);row.Children.Add(b);
   }
   if(!any){var empty=new TextBlock{Text="Programme information unavailable",Foreground=(Brush)FindResource("MutedBrush"),FontSize=12,Margin=new(12,13,0,0)};Canvas.SetLeft(empty,label);row.Children.Add(empty);}GuideRows.Children.Add(row);
  }
  FooterText.Text=$"{channels.Count} channels · {guideStart.ToLocalTime():HH:mm}–{guideStart.AddHours(2).ToLocalTime():HH:mm}";
  if(!retainSelection&&channels.FirstOrDefault(c=>c.Programs.Any(p=>p.End>guideStart&&p.Start<guideStart.AddHours(2))) is{} first&&first.Programs.FirstOrDefault(p=>p.End>guideStart&&p.Start<guideStart.AddHours(2)) is{} initial){SelectGuide(initial,first);if(guideCells.Count>0){guideCells[0].Background=(Brush)FindResource("Primary");guideCells[0].BorderBrush=DesktopTheme.Brush(Color.FromRgb(81,205,255));}}
 }
 void SelectGuide(GuideProgram program,GuideChannel channel){selected=new(){Id=program.Id,Title=program.Title,Description=program.Description,StreamUrl=program.StreamUrl,RecordedAt=program.Start,DurationSeconds=(program.End-program.Start).TotalSeconds,ArtUrl=program.ArtUrl,Channel=channel.Number+" "+channel.Name,ChannelNumber=channel.Number};UpdateHero();}
 void GuideSizeChanged(object sender,SizeChangedEventArgs e){if(view=="Guide"&&guideChannels.Count>0&&Math.Abs(e.NewSize.Width-e.PreviousSize.Width)>2)RenderGuide(guideChannels,true);}
 async void GuidePreviousClick(object sender,RoutedEventArgs e){guideStart=guideStart.AddDays(-1);await Reload();}
 async void GuideNextClick(object sender,RoutedEventArgs e){guideStart=guideStart.AddDays(1);await Reload();}
 async void GuideEarlierClick(object sender,RoutedEventArgs e){guideStart=guideStart.AddHours(-2);await Reload();}
 async void GuideLaterClick(object sender,RoutedEventArgs e){guideStart=guideStart.AddHours(2);await Reload();}
 async void GuideTodayClick(object sender,RoutedEventArgs e){guideStart=DateTimeOffset.Now.AddMinutes(-DateTimeOffset.Now.Minute%30).AddSeconds(-DateTimeOffset.Now.Second);await Reload();}
 string ListPath(int offset){var path=view=="Now"?"v1/recordings":catalogPath.Length>0?catalogPath:"v1/catalog?kind="+catalogKind+"&query="+Uri.EscapeDataString(SearchBox.Text.Trim());return path+(path.Contains('?')?"&":"?")+"offset="+offset+"&limit=100";}
 void UpdateListActions(){CatalogMovies.Background=catalogKind=="Movie"?(Brush)FindResource("Primary"):DesktopTheme.Brush(Color.FromRgb(24,44,67));CatalogSeries.Background=catalogKind=="Series"?(Brush)FindResource("Primary"):DesktopTheme.Brush(Color.FromRgb(24,44,67));bool catalog=view=="Catalog"&&catalogPath.Length==0;RecordingsGrid.Columns[1].Header=catalog?"Genres":"Episode";((DataGridTextColumn)RecordingsGrid.Columns[1]).Binding=new Binding(catalog?"Genres":"Episode");RecordingsGrid.Columns[2].Header=view=="Catalog"?"Added / released":"Date recorded";LoadMoreButton.Visibility=!preview&&device!=null&&!device.IsNative&&items.Count<totalItems?Visibility.Visible:Visibility.Collapsed;LoadMoreButton.IsEnabled=!pageLoading;SeriesBackButton.Visibility=view=="Catalog"&&parentSeries!=null?Visibility.Visible:Visibility.Collapsed;}
 async void LoadMoreClick(object sender,RoutedEventArgs e)
 {
  if(device==null||device.IsNative||preview||pageLoading)return;pageLoading=true;UpdateListActions();int mine=generation;var currentView=view;var path=ListPath(items.Count);var source=device;
  try{using var api=new DeviceApi(source);using var timeout=CancellationTokenSource.CreateLinkedTokenSource(load?.Token??lifetime.Token);timeout.CancelAfter(TimeSpan.FromMinutes(3));var response=await GetReady(api,path,timeout.Token);if(generation!=mine||source!=device)return;var next=J.Items(response,"items").Select(x=>MediaItem.From(x,currentView=="Catalog")).ToList();totalItems=(int)J.D(response,"total");items.AddRange(next.Where(n=>items.All(i=>i.Id!=n.Id)));if(next.Count==0)totalItems=items.Count;Filter();Status("More titles loaded.");}catch(Exception error){if(mine==generation)Error(error);}finally{pageLoading=false;UpdateListActions();}
 }
 async void CatalogKindClick(object sender,RoutedEventArgs e){catalogKind=(sender as FrameworkElement)?.Tag?.ToString()=="Series"?"Series":"Movie";catalogPath="";parentSeries=null;selected=null;SearchBox.Clear();UpdateListActions();await Reload();}
 async void EpisodesClick(object sender,RoutedEventArgs e){if(selected?.ChildrenUrl is not{Length:>0})return;parentSeries=selected;catalogPath=selected.ChildrenUrl;seriesParentQuery=SearchBox.Text;SearchBox.Clear();SetView("Catalog");await Reload();}
 void SeriesBackClick(object sender,RoutedEventArgs e){var series=parentSeries;parentSeries=null;catalogPath="";if(series==null)return;selected=series;SearchBox.Text=seriesParentQuery;detailsOrigin="Catalog";detailsListItemId=series.Id;SetView("Details");}
 void Empty(string title,string text){EmptyTitle.Text=title;EmptyText.Text=text;EmptyPanel.Visibility=Visibility.Visible;selected=null;UpdateHero();}
 void RecordingSelected(object sender,SelectionChangedEventArgs e){selected=RecordingsGrid.SelectedItem as MediaItem;UpdateHero();}
 void RecordingDoubleClick(object sender,MouseButtonEventArgs e){if(selected!=null)DetailsClick(sender,e);}
 void UpdateHero()
 {
  var hero=HeroItem;bool playing=view=="Now";
  HeroTitle.Text=hero?.Title??(playing&&device!=null?"Nothing playing":device==null?"Your shows, together":device.DisplayName);
  HeroEpisode.Text=hero is{ChannelNumber.Length:>0}?(hero.ChannelNumber+" "+hero.Channel).Trim()+(hero.SeasonEpisode is{Length:>0}?" · "+hero.SeasonEpisode:""):hero?.SeasonEpisode??(view=="Catalog"?"Movies & TV shows":"Now Playing");
  HeroDescription.Text=hero?.Description??(device==null?"Choose a DVR to browse recordings, view the guide and control your TV.":playing?"What your TiVo is playing appears here.":"Select a programme to see its details.");
  HeroDate.Text=hero?.DateText??"";HeroDetails.Text=hero?.DetailText??"";HeroArt.Source=null;
  PlayButton.IsEnabled=selected!=null&&!string.IsNullOrEmpty(selected.StreamUrl)&&!preview;TransferButton.IsEnabled=selected!=null&&!string.IsNullOrEmpty(selected.DownloadUrl)&&!preview&&operation==null;DetailsButton.IsEnabled=selected!=null&&view is "Now" or "Catalog" or "Guide";WatchButton.IsEnabled=device!=null&&!preview&&(view is "Now" or "Catalog"?selected!=null&&device.Supports("device_actions")==true&&!device.IsNative:selected?.ChannelNumber is{Length:>0});
  if(view=="Details")UpdateDetails();
  artLoad?.Cancel();artLoad=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);if(hero?.ArtUrl is{Length:>0}&&device!=null&&!device.IsNative&&!preview)_=LoadArt(hero,device,artLoad.Token);
 }
 async Task LoadArt(MediaItem item,Device source,CancellationToken token){try{using var api=new DeviceApi(source);var bytes=await api.Art(item.ArtUrl!,token);if(token.IsCancellationRequested||HeroItem!=item)return;var image=new BitmapImage();using var stream=new MemoryStream(bytes);image.BeginInit();image.CacheOption=BitmapCacheOption.OnLoad;image.StreamSource=stream;image.EndInit();image.Freeze();HeroArt.Source=image;if(view=="Details")DetailsArt.Source=image;}catch(Exception error)when(error is HttpRequestException or IOException or OperationCanceledException or NotSupportedException){}}
 async void AddDeviceClick(object sender,RoutedEventArgs e)
 {
  var dialog=new InputDialog("Add a device","OpenTiVo IP address or host name. For a native TiVo, enter tivo:// followed by its address.",false,"192.168.1.100"){Owner=this};if(dialog.ShowDialog()!=true)return;try{using var timeout=new CancellationTokenSource(TimeSpan.FromSeconds(8));AddDevice(await LanDiscovery.Probe(dialog.Value,timeout.Token));Status("Device added.");}catch(Exception error){Error(error);}
 }
 async void PairClick(object sender,RoutedEventArgs e)
 {
  if(device==null){SetView("Manage");Status("Select a device first.");return;}if(preview){Status("Pairing is disabled in preview mode.");return;}
  var target=device;try
  {
   if(target.IsNative)
   {
    using var timeout=new CancellationTokenSource(TimeSpan.FromSeconds(12));var certificate=await NativeTiVo.Certificate(target,timeout.Token);
    if(target.CertificatePin!=certificate.Pin){var text="Verify that this is your TiVo at "+target.Address+".\n\nCertificate SHA-256:\n"+string.Join(" ",Enumerable.Range(0,certificate.Pin.Length/8).Select(n=>certificate.Pin.Substring(n*8,8)))+"\n\nTrust this certificate for this device?";if(MessageBox.Show(this,text,"Trust TiVo certificate",MessageBoxButton.YesNo,MessageBoxImage.Question)!=MessageBoxResult.Yes)return;}
    var key=new InputDialog("Configure TiVo","Media Access Key (found in TiVo System Information)",true){Owner=this};if(key.ShowDialog()!=true)return;if(key.Value.Length==0)return;target.CertificatePin=certificate.Pin;target.Mak=key.Value;
   }
   else
   {
    using var api=new DeviceApi(target);var pending=await api.Post("v1/pair/request",new{client_name="OpenTiVo Desktop on "+Environment.MachineName},lifetime.Token);var request=J.S(pending,"request_id");var code=new InputDialog("Pair with "+target.DisplayName,"On your TV, open Settings > OpenTiVo > Connect OpenTiVo Desktop. Enter the six-digit code shown there.",false){Owner=this};if(code.ShowDialog()!=true)return;if(code.Value.Length!=6||!code.Value.All(char.IsAsciiDigit))throw new ArgumentException("Enter the six-digit code shown on your TV.");var paired=await api.Post("v1/pair",new{request_id=request,code=code.Value,client_name="OpenTiVo Desktop on "+Environment.MachineName},lifetime.Token);target.Token=J.S(paired,"token");if(string.IsNullOrEmpty(target.Token))throw new InvalidDataException("The device did not return a pairing token.");
   }
   settings.SaveDevice(target);UpdateDeviceLabels();Status("This computer is connected to "+target.DisplayName+".");if(device==target){SetView("Now");await Reload();}
  }catch(Exception error){Error(error);}
 }
 void DetailsClick(object sender,RoutedEventArgs e){if(selected==null||view is not("Now" or "Catalog" or "Guide"))return;detailsOrigin=view;detailsListItemId=selected.Id;SetView("Details");}
 async void DetailsBackClick(object sender,RoutedEventArgs e){var previous=selected;SetView(detailsOrigin);await Reload();if(previous!=null){if(detailsOrigin is "Now" or "Catalog"){var match=VisibleItems.FirstOrDefault(i=>i.Id==detailsListItemId)??VisibleItems.FirstOrDefault(i=>i.Id==previous.Id)??VisibleItems.FirstOrDefault(i=>i.Title==previous.Title&&i.Type==previous.Type);if(match!=null)RecordingsGrid.SelectedItem=match;}else{selected=previous;UpdateHero();}}}
 void UpdateDetails(){DetailsTitle.Text=selected?.Title??"Programme details";DetailsEpisode.Text=selected?.SeasonEpisode??"";DetailsDescription.Text=selected?.Description is{Length:>0}?selected.Description:"No description has been supplied by this DVR.";DetailsFacts.Text=(selected?.RecordedAt!=null?selected.DateText+"\n\n":"")+(selected?.DetailText??"")+(selected?.SizeBytes>0?"\n\nFile size: "+selected.SizeText:"");DetailsArt.Source=HeroArt.Source;DetailsPlay.IsEnabled=selected?.StreamUrl is{Length:>0}&&!preview;DetailsTransfer.IsEnabled=selected?.DownloadUrl is{Length:>0}&&!preview&&operation==null;DetailsWatch.Visibility=selected?.ChannelNumber is{Length:>0}?Visibility.Visible:Visibility.Collapsed;DetailsWatch.IsEnabled=!preview;DetailsEpisodes.Visibility=selected?.ChildrenUrl is{Length:>0}?Visibility.Visible:Visibility.Collapsed;DetailsAvailability.Text=selected?.ChildrenUrl is{Length:>0}?"Browse available episodes from this series.":preview?"Preview data. Connect a DVR to stream or transfer programmes.":selected?.StreamUrl is{Length:>0}?"Available to stream from "+device?.DisplayName:selected?.DownloadUrl is{Length:>0}?"Available for transfer from "+device?.DisplayName:"This item does not currently have a playable file on the selected DVR.";ScheduleDeviceActions();ScheduleProviderVariants();}
 void SetIcons(){foreach(var (button,icon,label) in new[]{(NavNow,"monitor","Now Playing"),(NavGuide,"calendar","TV Guide"),(NavMusic,"music","PC Media Library"),(NavMessages,"messages","Settings & Messages"),(NavTorrents,"download","Torrents"),(NavRemote,"remote","Remote Control"),(TabShows,"monitor","My Shows"),(TabWatch,"star","What to Watch Now"),(TabApps,"apps","Apps"),(TabManage,"settings","Manage"),(PlayButton,"play","Stream on this PC"),(TransferButton,"download","Transfer to this PC"),(DetailsButton,"info","Details"),(WatchButton,"tv","Play on TiVo"),(DetailsBackButton,"arrow-left","Back"),(DetailsPlay,"play","Stream on this PC"),(DetailsTransfer,"download","Transfer to this PC"),(DetailsWatch,"tv","Play on TiVo"),(DetailsDownload,"download","Download to TiVo"),(DetailsWatchlist,"star","Add to Watchlist"),(DetailsWishlist,"search","Create WishList Search"),(DetailsEpisodes,"apps","View episodes"),(SeriesBackButton,"arrow-left","Back to series"),(GuidePrevDay,"arrow-left","Day"),(GuideNextDay,"arrow-right","Day"),(GuideEarlier,"rewind",""),(GuideLater,"forward","")})button.Content=IconLabel(icon,label);}
 static StackPanel IconLabel(string icon,string label){var panel=new StackPanel{Orientation=Orientation.Horizontal};panel.Children.Add(new SvgIcon{Icon=icon,Width=17,Height=17,Margin=new(0,0,label.Length>0?9:0,0),VerticalAlignment=VerticalAlignment.Center});if(label.Length>0)panel.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center});return panel;}
 async void PlayClick(object sender,RoutedEventArgs e){if(selected?.StreamUrl is not{Length:>0}||device==null||preview){Status("Select a playable programme first.");return;}try{var player=await PlayerWindow.Create(device,selected,lifetime.Token);player.Owner=this;player.Show();}catch(Exception error){Error(error);}}
 async void WatchClick(object sender,RoutedEventArgs e)
 {
  // My Shows recordings and On Demand titles start in the TiVo's own player.
  if(view is "Now" or "Catalog"){await PlayOnTiVoFromList();return;}
  if(selected?.ChannelNumber is not{Length:>0}||device==null||preview)return;var target=device;var channel=selected.ChannelNumber;var identity=selected.Id;
  try{if(!target.IsNative){using var api=new DeviceApi(target);await api.Post("v1/play",new{id=identity,kind="live",channel_number=channel},lifetime.Token);}else{if(!channel.All(char.IsAsciiDigit)){Status("Use the remote to tune this channel number.");return;}await SendRemote("LIVETV",target);foreach(char digit in channel){await SendRemote("NUM"+digit,target);await Task.Delay(100,lifetime.Token);}await SendRemote("ENTER",target);}Status("Tuned channel "+channel+" on "+target.DisplayName+".");}catch(Exception error){Error(error);}
 }
 async Task PlayOnTiVoFromList()
 {
  if(selected==null||device==null||preview)return;
  if(device.IsNative||device.Supports("device_actions")!=true){Status("Play on TiVo needs a paired OpenTiVo.");return;}
  var item=selected;var target=device;WatchButton.IsEnabled=false;Status("Sending "+item.Title+" to "+target.DisplayName+"…");
  try
  {
   using var api=new DeviceApi(target);using var timeout=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);timeout.CancelAfter(TimeSpan.FromSeconds(25));
   var result=await api.Post("v1/media/"+Uri.EscapeDataString(item.Id)+"/play-on-tivo",new{},timeout.Token);var message=J.S(result,"message");
   Status(message.Length>0?message:"Playing "+item.Title+" on "+target.DisplayName+".");
  }
  catch(Exception error){Error(error);}
  finally{WatchButton.IsEnabled=true;}
 }
 void BeginOperation(string text){if(operation!=null)throw new InvalidOperationException("Another transfer is active.");operation=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);operation.CancelAfter(TimeSpan.FromMinutes(30));FooterText.Text=text;OperationProgress.Value=0;OperationProgress.IsIndeterminate=true;OperationProgress.Visibility=Visibility.Visible;CancelOperation.Visibility=Visibility.Visible;UpdateDeviceLabels();UpdateHero();}
 void EndOperation(){operation?.Dispose();operation=null;OperationProgress.IsIndeterminate=false;OperationProgress.Visibility=Visibility.Collapsed;CancelOperation.Visibility=Visibility.Collapsed;UpdateDeviceLabels();UpdateHero();}
 IProgress<(long Done,long Total)> Progress(string label)=>new Progress<(long Done,long Total)>(value=>{OperationProgress.IsIndeterminate=value.Total<=0;if(value.Total>0)OperationProgress.Value=value.Done*100d/value.Total;FooterText.Text=$"{label} · {value.Done/1048576d:0.0}"+(value.Total>0?$" / {value.Total/1048576d:0.0} MB":" MB");});
 void CancelClick(object sender,RoutedEventArgs e){operation?.Cancel();Status("Cancelling the current transfer…");}
 async void TransferClick(object sender,RoutedEventArgs e)
 {
  if(selected?.DownloadUrl is not{Length:>0}||device==null||preview)return;if(operation!=null){Status("A transfer is already active.");return;}
  var noticeItem=selected;var noticeDevice=device;var noticeArtwork=HeroItem?.Id==selected.Id?HeroArt.Source:null;bool transferStarted=false;var transferProgressBase=Progress("Transferring");IProgress<(long Done,long Total)> transferProgress=new Progress<(long Done,long Total)>(value=>{transferProgressBase.Report(value);if(!transferStarted&&value.Done>0){transferStarted=true;ShowDesktopNotice(new("download-start",noticeItem.Id,"Download started",noticeItem.Title,noticeItem.ArtUrl){Artwork=noticeArtwork},noticeDevice.DisplayName,null,noticeDevice);}});
  string? partial=null;try{Directory.CreateDirectory(settings.Downloads);var name=string.Concat((selected.Title+(selected.Episode.Length>0?" - "+selected.Episode:"")).Select(c=>Path.GetInvalidFileNameChars().Contains(c)?'_':c));if(name.Length>150)name=name[..150];var extension=device.IsNative?".TiVo":Path.GetExtension(selected.FileName);if(extension.Length==0||extension.Length>10||!extension.Skip(1).All(char.IsAsciiLetterOrDigit))extension=".mp4";var destination=Path.Combine(settings.Downloads,name+extension);for(int n=2;File.Exists(destination);n++)destination=Path.Combine(settings.Downloads,$"{name} ({n}){extension}");partial=destination+"."+Guid.NewGuid().ToString("N")+".partial";BeginOperation("Preparing transfer…");var token=operation!.Token;if(device.IsNative)await NativeTiVo.Download(device,selected.DownloadUrl,partial,transferProgress,token);else{using var api=new DeviceApi(device);await api.Download(selected.DownloadUrl,partial,transferProgress,token);}File.Move(partial,destination,false);partial=null;FooterText.Text="Transfer complete · "+Path.GetFileName(destination);Status("Saved to "+settings.Downloads+(device.IsNative?". Native .TiVo recordings retain their original encryption.":"."));ShowDesktopNotice(new("pc-download",destination,"Download finished",noticeItem.Title,noticeItem.ArtUrl){Artwork=noticeArtwork},noticeDevice.DisplayName,null,noticeDevice);}
  catch(OperationCanceledException){Status("Transfer cancelled.");FooterText.Text="Transfer cancelled";}catch(Exception error){Error(error);}finally{if(partial!=null)try{File.Delete(partial);}catch(IOException){}EndOperation();}
 }
 void BrowseUpdateClick(object sender,RoutedEventArgs e){var file=new OpenFileDialog{Title="Choose an MIPSdvr Media Creation Tool",Filter="MIPSdvr Media Creation Tool (*.exe)|*.exe",CheckFileExists=true};if(file.ShowDialog(this)==true)UpdatePath.Text=file.FileName;}
 void UpdateMenuClick(object sender,RoutedEventArgs e){SetView("Manage");if(UpdatePath.Text.Length==0)BrowseUpdateClick(sender,e);}
 async void UploadClick(object sender,RoutedEventArgs e)
 {
  if(device==null||device.IsNative||!device.Paired){Status("Pair with an OpenTiVo device before sending an update.");return;}if(!File.Exists(UpdatePath.Text)){BrowseUpdateClick(sender,e);if(!File.Exists(UpdatePath.Text))return;}if(preview)return;
  var target=device;string? temporary=null;try{BeginOperation("Exporting signed update…");UpdateOutcome.Text="Preparing the update from the selected media creation tool…";temporary=Path.Combine(Path.GetTempPath(),"OpenTiVoDesktop",Guid.NewGuid().ToString("N"));var file=await UpdateExport.Create(UpdatePath.Text,temporary,operation!.Token);UpdateOutcome.Text="Copying the signed update to "+target.DisplayName+"…";using var api=new DeviceApi(target);var response=await api.Upload(file,Progress("Sending update"),operation.Token);UpdateOutcome.Text=J.S(response,"message");if(UpdateOutcome.Text.Length==0)UpdateOutcome.Text="Update copied. Confirm it on the OpenTiVo's TV screen to begin installation.";FooterText.Text="Update ready on DVR";Status("The update has been copied; installation still requires confirmation on your OpenTiVo.");}
  catch(OperationCanceledException){UpdateOutcome.Text="Update transfer cancelled.";Status("Cancelled.");}catch(Exception error){UpdateOutcome.Text=Friendly(error);Error(error);}finally{EndOperation();if(temporary!=null&&Path.GetFileName(temporary).Length==32)try{Directory.Delete(temporary,true);}catch(IOException){}}
 }
 void ChooseFolderClick(object sender,RoutedEventArgs e){var dialog=new OpenFolderDialog{Title="Recording transfer folder",InitialDirectory=Directory.Exists(settings.Downloads)?settings.Downloads:Environment.GetFolderPath(Environment.SpecialFolder.MyVideos)};if(dialog.ShowDialog(this)==true){try{settings.Downloads=dialog.FolderName;settings.Save();DownloadFolderText.Text=settings.Downloads;}catch(Exception error)when(error is IOException or UnauthorizedAccessException){Error(error);}}}
 void OpenFolderClick(object sender,RoutedEventArgs e){try{Directory.CreateDirectory(settings.Downloads);Process.Start(new ProcessStartInfo(settings.Downloads){UseShellExecute=true});}catch(Exception error){Error(error);}}
 static Border PanelCard(UIElement content)=>new(){Child=content,Padding=new(20),CornerRadius=new(9),Background=DesktopTheme.Brush(Color.FromRgb(12,35,59)),BorderBrush=DesktopTheme.Brush(Color.FromRgb(49,82,111)),BorderThickness=new(1),Margin=new(0,0,0,13)};
 Border Card(string title,string body,string date){var panel=new StackPanel();panel.Children.Add(new TextBlock{Text=title,FontSize=19,FontWeight=FontWeights.SemiBold});if(date.Length>0)panel.Children.Add(new TextBlock{Text=date,FontSize=11,Foreground=(Brush)FindResource("MutedBrush"),Margin=new(0,6,0,0)});panel.Children.Add(new TextBlock{Text=body,TextWrapping=TextWrapping.Wrap,Margin=new(0,13,0,0),Foreground=(Brush)FindResource("MutedBrush")});return PanelCard(panel);}
 void BuildRemote()
 {
  var row=new StackPanel{Orientation=Orientation.Horizontal,HorizontalAlignment=HorizontalAlignment.Center};var left=new StackPanel{Width=132,Margin=new(0,9,14,0)};
  foreach(var (label,key) in new[]{("TiVo","TIVO"),("My Shows","NOWSHOWING"),("Live TV","LIVETV"),("Info","INFO"),("Back","EXIT")})left.Children.Add(RemoteButton(label,key));row.Children.Add(left);
  var pad=new Grid{Width=180,Height=180,Margin=new(0,14,15,0)};for(int i=0;i<3;i++){pad.ColumnDefinitions.Add(new());pad.RowDefinitions.Add(new());}foreach(var (label,key,r,c) in new[]{("▲","UP",0,1),("◀","LEFT",1,0),("Select","SELECT",1,1),("▶","RIGHT",1,2),("▼","DOWN",2,1)}){var b=RemoteButton(label,key);b.Padding=new(3);Grid.SetRow(b,r);Grid.SetColumn(b,c);pad.Children.Add(b);}row.Children.Add(pad);
  var colors=new StackPanel{Width=61};foreach(var (label,key,color) in new[]{("A","ACTION_A","#DCAD00"),("B","ACTION_B","#009DDD"),("C","ACTION_C","#D42929"),("D","ACTION_D","#4C9D16")}){var button=RemoteButton(label,key);button.Background=(Brush)new BrushConverter().ConvertFromString(color)!;colors.Children.Add(button);}row.Children.Add(colors);
  var channel=new StackPanel{Width=90,Margin=new(4,30,10,0)};channel.Children.Add(RemoteButton("Ch +","CHANNELUP"));channel.Children.Add(RemoteButton("Ch −","CHANNELDOWN"));channel.Children.Add(RemoteButton("Guide","GUIDE"));row.Children.Add(channel);
  var numbers=new Grid{Width=225};for(int i=0;i<3;i++)numbers.ColumnDefinitions.Add(new());for(int i=0;i<4;i++)numbers.RowDefinitions.Add(new());for(int n=1;n<=9;n++){var b=RemoteButton(n.ToString(),"NUM"+n);Grid.SetRow(b,(n-1)/3);Grid.SetColumn(b,(n-1)%3);numbers.Children.Add(b);}foreach(var(label,key,c)in new[]{("Clear","CLEAR",0),("0","NUM0",1),("Enter","ENTER",2)}){var b=RemoteButton(label,key);Grid.SetRow(b,3);Grid.SetColumn(b,c);numbers.Children.Add(b);}row.Children.Add(numbers);RemoteButtons.Children.Add(row);
  var thumbs=new StackPanel{Orientation=Orientation.Horizontal,HorizontalAlignment=HorizontalAlignment.Center,Margin=new(0,14,0,15)};thumbs.Children.Add(RemoteButton("Thumbs down","THUMBSDOWN"));thumbs.Children.Add(RemoteButton("● Record","RECORD"));thumbs.Children.Add(RemoteButton("Thumbs up","THUMBSUP"));thumbs.Children.Add(RemoteButton("Zoom","ZOOM"));RemoteButtons.Children.Add(thumbs);
  var play=new StackPanel{Orientation=Orientation.Horizontal,HorizontalAlignment=HorizontalAlignment.Center};foreach(var(label,key)in new[]{("↶ Replay","REPLAY"),("◀◀","REVERSE"),("▶ Play","PLAY"),("Ⅱ Pause","PAUSE"),("▶▶","FORWARD"),("Advance ↷","ADVANCE"),("■ Stop","FPSTOP")})play.Children.Add(RemoteButton(label,key));RemoteButtons.Children.Add(play);
 }
 Button RemoteButton(string label,string key){var icons=new Dictionary<string,string>{{"UP","arrow-up"},{"DOWN","arrow-down"},{"LEFT","arrow-left"},{"RIGHT","arrow-right"},{"PLAY","play"},{"PAUSE","pause"},{"FORWARD","forward"},{"REVERSE","rewind"},{"REPLAY","replay"},{"ADVANCE","advance"},{"FPSTOP","stop"},{"RECORD","record"},{"LIVETV","tv"},{"THUMBSUP","thumb-up"},{"THUMBSDOWN","thumb-down"},{"TIVO","tv"},{"NOWSHOWING","monitor"},{"GUIDE","calendar"},{"INFO","info"},{"EXIT","arrow-left"}};object content=icons.TryGetValue(key,out var icon)?IconLabel(icon,key is "UP" or "DOWN" or "LEFT" or "RIGHT" or "FORWARD" or "REVERSE"?"":key=="FPSTOP"?"Stop":key=="REPLAY"?"Replay":key=="ADVANCE"?"Advance":key=="RECORD"?"Record":key=="PLAY"?"Play":key=="PAUSE"?"Pause":label):label;var button=new Button{Content=content,Style=(Style)FindResource("RemoteButton"),ToolTip=key};button.Click+=async(_,_)=>{try{await SendRemote(key);}catch(Exception error){Error(error);}};return button;}
 async Task SendRemote(string key,Device? target=null){target??=device;if(target==null){Status("Select a DVR first.");return;}if(preview){Status("Preview remote · "+key);return;}await remoteGate.WaitAsync(lifetime.Token);try{using var timeout=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);timeout.CancelAfter(TimeSpan.FromSeconds(5));if(target.IsNative)await NativeTiVo.Remote(target,key,timeout.Token);else{using var api=new DeviceApi(target);await api.Post("v1/remote",new{key},timeout.Token);}Status(target.DisplayName+" · "+key);}finally{remoteGate.Release();}}
 async void RemoteKey(object sender,KeyEventArgs e){if(view!="Remote"||Keyboard.FocusedElement is TextBox or PasswordBox||Keyboard.Modifiers!=ModifierKeys.None)return;var map=new Dictionary<Key,string>{{Key.Up,"UP"},{Key.Down,"DOWN"},{Key.Left,"LEFT"},{Key.Right,"RIGHT"},{Key.Enter,"SELECT"},{Key.Escape,"EXIT"},{Key.T,"TIVO"},{Key.M,"NOWSHOWING"},{Key.G,"GUIDE"},{Key.I,"INFO"},{Key.L,"LIVETV"},{Key.Space,"PAUSE"},{Key.P,"PLAY"},{Key.F,"FORWARD"},{Key.V,"REVERSE"},{Key.S,"REPLAY"},{Key.N,"ADVANCE"},{Key.X,"FPSTOP"},{Key.U,"THUMBSUP"},{Key.J,"THUMBSDOWN"},{Key.MediaPlayPause,"PAUSE"},{Key.MediaStop,"FPSTOP"},{Key.MediaNextTrack,"ADVANCE"},{Key.MediaPreviousTrack,"REPLAY"},{Key.PageUp,"CHANNELUP"},{Key.PageDown,"CHANNELDOWN"}};string? key=map.GetValueOrDefault(e.Key);if(e.Key>=Key.D0&&e.Key<=Key.D9)key="NUM"+(e.Key-Key.D0);if(e.Key>=Key.NumPad0&&e.Key<=Key.NumPad9)key="NUM"+(e.Key-Key.NumPad0);if(key==null)return;e.Handled=true;try{await SendRemote(key);}catch(Exception error){Error(error);}}
 void Status(string text)=>StatusText.Text=text;
 void Error(Exception error){Status(Friendly(error));if(error is PairingRequiredException)SetView("Manage");}
 static string Friendly(Exception error)=>error switch{OperationCanceledException=>"The request timed out or was cancelled.",SocketException=>"The DVR did not respond. Check that it is awake and connected to the same network.",HttpRequestException h=>h.Message.Contains("401")?"Pair this computer with the selected device.":h.Message,AuthenticationException=>"The TiVo secure connection could not be established.",_=>error.Message};
 void ShortcutsClick(object sender,RoutedEventArgs e)=>MessageBox.Show(this,"Remote Control shortcuts:\n\nArrows + Enter: navigate / Select\nT: TiVo · G: Guide · L: Live TV · I: Info\nP: Play · Space: Pause · X: Stop\nF: Fast forward · V: Rewind\nS: Replay · N: Advance\nU / J: Thumbs up / down\nPage Up / Down: Channel up / down\n0–9: channel digits · Escape: Back","Keyboard shortcuts");
 void AboutClick(object sender,RoutedEventArgs e)=>MessageBox.Show(this,"OpenTiVo Desktop 0.2.3\n\nBrowse, transfer and control supported TiVo and OpenTiVo devices on your local network.\nSoftware updates are verified and confirmed on the DVR.","About OpenTiVo Desktop");
 void LoadPreview(){AddDevice(new(){Id="preview",Name="Living Room DVR",Address="192.0.2.10",Version="0.1.0",Capabilities=["recordings","guide","catalog","remote","updates"]});RenderPreview();}
 void RenderPreview()
 {
  EmptyPanel.Visibility=Visibility.Collapsed;DeviceCaption.Text="Preview device · no network connection";FooterText.Text="Preview · example data";
  if(view is "Now" or "Catalog")
  {
   items=[new(){Id="preview-1",Title="Ramsay's Kitchen Nightmares",Episode="Bonaparte's",Description="Gordon visits a struggling restaurant and helps its owners make a fresh start.",Channel="115 BBCA",Rating="TV-M",Genres="Food & cooking",DurationSeconds=3600,RecordedAt=DateTimeOffset.Now.AddHours(-2),SizeBytes=286261248},new(){Id="preview-2",Title="Maisy",Episode="Playtime",Description="Maisy and her friends find new ways to play.",DurationSeconds=1800,RecordedAt=DateTimeOffset.Now.AddDays(-1),SizeBytes=389021696},new(){Id="preview-3",Title="Lost",Episode="All the Best Cowboys Have Daddy Issues",DurationSeconds=3600,RecordedAt=DateTimeOffset.Now.AddDays(-2),SizeBytes=1700782080},new(){Id="preview-4",Title="The Apprentice",Episode="The Final Four",DurationSeconds=3540,RecordedAt=DateTimeOffset.Now.AddDays(-3),SizeBytes=1673527296}];Filter();
  }
  else if(view=="Guide"){var names=new[]{"Beyond Belief: Fact or Fiction","Cagney & Lacey","FBI Files","Highway to Heaven","More TV Crime","On the Case","Paramount Stories","Pluto TV America"};RenderGuide(names.Select((name,i)=>new GuideChannel{Id="preview-channel-"+i,Number=(i+1).ToString(),Name=name,Programs=Enumerable.Range(0,4).Select(n=>new GuideProgram{Id=$"p{i}-{n}",Title=n%2==0?name:"Partners",Description="Example programme information in preview mode.",Start=guideStart.AddMinutes(n*30),End=guideStart.AddMinutes((n+1)*30)}).ToList()}).ToList());}
  else if(view=="Messages"){MessagesRows.Children.Clear();MessagesRows.Children.Add(Card("Preview mode","This is sample data for reviewing the app layout. No device has been paired and no network operation is performed.",""));}
  else if(view=="Apps"){AppsRows.Children.Clear();AppsRows.Children.Add(Card("YouTube","Supported apps from your connected DVR appear here.","Preview"));}
  else if(view=="Music")EnsurePcLibraryPreview();
  else if(view=="Torrents")torrentsPage.Activate(device,true).GetAwaiter().GetResult();
  if(view is "Now" or "Catalog")UpdateListActions();UpdateDeviceLabels();Status("Preview mode · example data, no device commands");
 }
}

public class InputDialog : Window
{
 readonly TextBox text=new();readonly PasswordBox password=new();readonly bool secret;public string Value=>secret?password.Password.Trim():text.Text.Trim();
 public InputDialog(string title,string caption,bool secret,string initial="")
 {
  Style=(Style)Application.Current.FindResource(typeof(Window));this.secret=secret;Title=title;Width=450;SizeToContent=SizeToContent.Height;ResizeMode=ResizeMode.NoResize;WindowStartupLocation=WindowStartupLocation.CenterOwner;ShowInTaskbar=false;var panel=new StackPanel{Margin=new(23)};panel.Children.Add(new TextBlock{Text=title,FontSize=21,FontWeight=FontWeights.SemiBold,Margin=new(0,0,0,15)});panel.Children.Add(new TextBlock{Text=caption,TextWrapping=TextWrapping.Wrap,Margin=new(0,0,0,16)});text.Text=initial;text.MinHeight=password.MinHeight=35;if(secret)panel.Children.Add(password);else panel.Children.Add(text);var buttons=new StackPanel{Orientation=Orientation.Horizontal,HorizontalAlignment=HorizontalAlignment.Right,Margin=new(0,22,0,0)};var cancel=new Button{Content="Cancel",IsCancel=true,Margin=new(0,0,9,0)};var ok=new Button{Content="Continue",IsDefault=true};ok.Click+=(_,_)=>DialogResult=true;buttons.Children.Add(cancel);buttons.Children.Add(ok);panel.Children.Add(buttons);Content=panel;Loaded+=(_,_)=>{if(secret)password.Focus();else{text.Focus();text.SelectAll();}};
 }
}
