using System.Net.Http;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace MIPSdvr.Desktop;

public sealed class TorrentsPage : UserControl, IDisposable
{
 public event Action<TorrentTitle,Device>? DownloadStarted;
 readonly Action<string> status;
 readonly TextBox query=new(){MaxLength=120,MinWidth=150,ToolTip="Search the selected DVR's configured indexers"};
 readonly TextBlock notice=new(){TextWrapping=TextWrapping.Wrap,Margin=new(0,7,0,9),FontSize=12};
 readonly TextBlock indexersText=new(){TextWrapping=TextWrapping.Wrap,Margin=new(0,0,0,7),FontSize=12};
 readonly TextBlock title=new(){FontSize=21,TextWrapping=TextWrapping.Wrap,Margin=new(0,12,0,6)};
 readonly TextBlock facts=new(){FontSize=12,TextWrapping=TextWrapping.Wrap,Margin=new(0,0,0,8)};
 readonly TextBlock description=new(){FontSize=13,TextWrapping=TextWrapping.Wrap};
 readonly TextBlock releaseInfo=new(){FontSize=11,TextWrapping=TextWrapping.Wrap,Margin=new(0,10,0,0)};
 readonly Image art=new(){Stretch=Stretch.Uniform,Height=174};
 readonly DataGrid titles=new(){MinHeight=100},versions=new(){MinHeight=90},files=new(){MinHeight=90};
 readonly Button search=new(){Content="Search",Margin=new(8,0,0,0)},refresh=new(){Content="Refresh",Margin=new(8,0,0,0)},cancel=new(){Content="Cancel request",Margin=new(8,0,0,0),Visibility=Visibility.Collapsed};
 readonly Button download=new(){Content="Download selected version",Margin=new(0,8,0,0),IsEnabled=false},pause=new(){Content="Pause",Margin=new(0,8,6,0),IsEnabled=false},stop=new(){Content="Cancel download…",Margin=new(0,8,0,0),IsEnabled=false},remove=new(){Content="Delete from DVR…",Margin=new(0,8,0,0),IsEnabled=false},play=new(){Content="Stream on this PC",Margin=new(0,8,0,0),IsEnabled=false};
 readonly Button searchTab=new(){Content="Search",Margin=new(0,0,7,0)},progressTab=new(){Content="In progress",Margin=new(0,0,7,0)},finishedTab=new(){Content="Finished"};
 readonly Button watch=new(){Content="Watch on DVR",Margin=new(0,8,0,0),IsEnabled=false};
 readonly Grid secondary=new(){Margin=new(0,10,0,0)};readonly StackPanel actions=new(),searchRow=new(){Orientation=Orientation.Horizontal};
 readonly Grid listArea=new();readonly DispatcherTimer poll=new(){Interval=TimeSpan.FromSeconds(4)};
 Device? device;string signature="",tab="Search";bool active,preview,busy,commandBusy;int generation,selectionGeneration;
 CancellationTokenSource? request,selection,artRequest;TorrentTitle? chosen;TorrentVersion? version;MediaItem? file;
 public TorrentsPage(Action<string> status)
 {
  this.status=status;var root=new DockPanel();var header=new StackPanel();DockPanel.SetDock(header,Dock.Top);header.Children.Add(new TextBlock{Text="Torrents",FontSize=24,Margin=new(0,0,0,10)});
  var tabs=new DockPanel{Margin=new(0,0,0,10)};DockPanel.SetDock(refresh,Dock.Right);tabs.Children.Add(refresh);DockPanel.SetDock(cancel,Dock.Right);tabs.Children.Add(cancel);var buttons=new StackPanel{Orientation=Orientation.Horizontal};buttons.Children.Add(searchTab);buttons.Children.Add(progressTab);buttons.Children.Add(finishedTab);tabs.Children.Add(buttons);header.Children.Add(tabs);
  var searchGrid=new Grid();searchGrid.ColumnDefinitions.Add(new());searchGrid.ColumnDefinitions.Add(new(){Width=GridLength.Auto});searchGrid.Children.Add(query);Grid.SetColumn(search,1);searchGrid.Children.Add(search);searchRow.Children.Add(searchGrid);searchGrid.Width=420;header.Children.Add(searchRow);header.Children.Add(notice);header.Children.Add(indexersText);root.Children.Add(header);
  var body=new Grid();body.ColumnDefinitions.Add(new(){Width=new(1,GridUnitType.Star)});body.ColumnDefinitions.Add(new(){Width=new(250)});
  secondary.RowDefinitions.Add(new(){Height=GridLength.Auto});secondary.RowDefinitions.Add(new(){Height=new(1,GridUnitType.Star)});Grid.SetRow(versions,1);Grid.SetRow(files,1);listArea.RowDefinitions.Add(new(){Height=new(1,GridUnitType.Star)});listArea.RowDefinitions.Add(new(){Height=new(1,GridUnitType.Star)});listArea.Children.Add(titles);Grid.SetRow(secondary,1);listArea.Children.Add(secondary);body.Children.Add(listArea);
  var details=new StackPanel();details.Children.Add(new Border{Height=180,Background=DesktopTheme.Brush(Color.FromRgb(8,30,49)),CornerRadius=new(7),Child=art});details.Children.Add(title);details.Children.Add(facts);details.Children.Add(description);details.Children.Add(releaseInfo);details.Children.Add(actions);var scroll=new ScrollViewer{Content=details,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,Margin=new(14,0,0,0)};Grid.SetColumn(scroll,1);body.Children.Add(scroll);root.Children.Add(body);Content=root;
  Column(versions,"Version","Name",2);Column(versions,"Size","SizeText",.65);Column(versions,"Seeds","Seeders",.5);Column(versions,"Leeches","LeechersText",.5);Column(versions,"Indexer","Indexer",.9);
  Column(files,"Video","Title",2);Column(files,"Episode","SeasonEpisode",1);Column(files,"Length","DurationText",.6);Column(files,"Size","SizeText",.6);
  searchTab.Click+=async(_,_)=>await Switch("Search");progressTab.Click+=async(_,_)=>await Switch("In progress");finishedTab.Click+=async(_,_)=>await Switch("Finished");search.Click+=async(_,_)=>await Reload();refresh.Click+=async(_,_)=>await Reload();cancel.Click+=(_,_)=>request?.Cancel();query.KeyDown+=async(_,e)=>{if(e.Key==Key.Enter){e.Handled=true;await Reload();}};
  titles.SelectionChanged+=async(_,_)=>await SelectTitle();versions.SelectionChanged+=(_,_)=>{version=versions.SelectedItem as TorrentVersion;UpdateActions();};files.SelectionChanged+=(_,_)=>{file=files.SelectedItem as MediaItem;UpdateActions();};files.MouseDoubleClick+=async(_,_)=>await Play();
  download.Click+=async(_,_)=>await Download();pause.Click+=async(_,_)=>await Job(chosen?.State=="paused"?"resume":"pause");stop.Click+=async(_,_)=>await Job("cancel");remove.Click+=async(_,_)=>await Remove();play.Click+=async(_,_)=>await Play();
  watch.Click+=async(_,_)=>await WatchOnDvr();
  poll.Tick+=async(_,_)=>{if(active&&tab=="In progress"&&!busy&&!commandBusy)await Reload(true);};Configure();
 }
 static void Column(DataGrid grid,string header,string property,double width)=>grid.Columns.Add(new DataGridTextColumn{Header=header,Binding=new Binding(property),Width=new DataGridLength(width,DataGridLengthUnitType.Star),MinWidth=55});
 void Configure()
 {
  searchRow.Visibility=tab=="Search"?Visibility.Visible:Visibility.Collapsed;secondary.Children.Clear();actions.Children.Clear();titles.Columns.Clear();Column(titles,"Title","Title",2.2);
  if(tab=="In progress"){Column(titles,"Done","ProgressText",.5);Column(titles,"Speed","RateText",.7);Column(titles,"Status","StateText",.8);actions.Children.Add(pause);actions.Children.Add(stop);}
  else{Column(titles,"Type","Type",.6);Column(titles,tab=="Search"?"Year":"Size",tab=="Search"?"YearText":"SizeText",.6);}
  if(tab=="Search"){secondary.Children.Add(new TextBlock{Text="Available versions · choose one to download",Margin=new(0,0,0,6),FontSize=12});secondary.Children.Add(versions);actions.Children.Add(download);}
  if(tab=="Finished"){secondary.Children.Add(new TextBlock{Text="Downloaded videos",Margin=new(0,0,0,6),FontSize=12});secondary.Children.Add(files);actions.Children.Add(watch);actions.Children.Add(play);actions.Children.Add(remove);}
  secondary.Visibility=tab=="In progress"?Visibility.Collapsed:Visibility.Visible;listArea.RowDefinitions[1].Height=tab=="In progress"?new(0):new(1,GridUnitType.Star);
  foreach(var button in new[]{searchTab,progressTab,finishedTab}){button.BorderBrush=DesktopTheme.Brush(button.Content?.ToString()==tab?Color.FromRgb(53,190,255):Color.FromRgb(68,96,124));button.FontWeight=button.Content?.ToString()==tab?FontWeights.SemiBold:FontWeights.Normal;}
  UpdateActions();
 }
 public async Task Activate(Device? target,bool fixture=false)
 {
  string next=target==null?"":$"{target.Id}|{target.Address}|{target.Port}|{target.Token}";
  if(signature!=next){Deactivate();signature=next;device=target;indexersText.Text="";Clear();}
  preview=fixture;active=true;poll.Start();await Reload();
 }
 public void Deactivate(){active=false;busy=false;generation++;selectionGeneration++;request?.Cancel();selection?.Cancel();artRequest?.Cancel();poll.Stop();}
 async Task Switch(string name){if(tab==name)return;tab=name;Clear();Configure();await Reload();}
 void Clear(){selectionGeneration++;selection?.Cancel();artRequest?.Cancel();artRequest?.Dispose();artRequest=null;titles.ItemsSource=null;versions.ItemsSource=null;files.ItemsSource=null;chosen=null;version=null;file=null;art.Source=null;title.Text="";facts.Text="";description.Text="";releaseInfo.Text="";UpdateActions();}
 bool Current(int mine,Device target)=>active&&generation==mine&&ReferenceEquals(device,target);
 void Note(string text){notice.Text=text;status(text);}
 async Task Reload(bool background=false)
 {
  if(!active)return;if(preview){RenderPreview();return;}if(device==null){Note("Choose a DVR to browse its torrent indexers and downloads.");return;}if(device.IsNative){Note("Torrents is available on OpenTiVo DVRs.");return;}if(!device.Paired){Note("Pair this computer with the selected DVR in Manage.");return;}
  request?.Cancel();request?.Dispose();request=new();request.CancelAfter(TimeSpan.FromMinutes(3));var token=request.Token;var target=device;int mine=++generation;var previous=chosen?.Id.Length>0?chosen.Id:chosen?.Key;busy=true;cancel.Visibility=background?Visibility.Collapsed:Visibility.Visible;
  if(!background)Note(tab=="Search"?"Searching the DVR's indexers…":"Loading "+tab.ToLowerInvariant()+"…");
  try
  {
   using var api=new TorrentApi(target);var state=await api.Status(token);if(!Current(mine,target))return;
   if(J.P(state,"enabled").ValueKind==JsonValueKind.False||J.P(state,"ready").ValueKind==JsonValueKind.False){Clear();Note(J.S(state,"message") is{Length:>0} message?message:"Enable and configure Torrents in the DVR's settings first.");return;}
   if(!background){var configured=await api.Indexers(token);if(!Current(mine,target))return;var names=J.Items(configured,"items").Select(x=>J.S(x,"name")).Where(x=>x.Length>0).ToArray();indexersText.Text=names.Length>0?"Indexers: "+string.Join(", ",names):"No indexers configured. Add one in the DVR's Torrents settings.";}
   JsonElement result;
   if(tab=="Search")
   {
    if(query.Text.Trim().Length<2){Clear();Note("Search the indexers configured on "+target.DisplayName+". Nothing downloads until you choose a version.");return;}
    result=await api.Search(query.Text,token,partial=>{if(Current(mine,target)&&J.Items(partial,"items").Length>0)ShowTitles(partial,null);});
   }
   else result=tab=="In progress"?await api.Progress(token):await api.Finished(token);
   if(!Current(mine,target))return;ShowTitles(result,previous);int count=J.Items(result,"items").Length;
   Note(count==0?(tab=="Search"?"No matching releases. Try another title or check the DVR's indexers.":tab=="Finished"?"No finished downloads yet.":"No downloads in progress."):$"{count} {(tab=="Search"?"titles":tab=="Finished"?"downloaded titles":"downloads · maximum 4 active")}");
  }
  catch(OperationCanceledException){if(Current(mine,target)&&!background)Note("Request cancelled or timed out. Select Refresh to try again.");}
  catch(Exception error){if(Current(mine,target))Note(error is PairingRequiredException?error.Message:error is HttpRequestException?error.Message:"Unable to load torrents. "+error.Message);}
  finally{if(generation==mine){busy=false;cancel.Visibility=Visibility.Collapsed;UpdateActions();}}
 }
 void ShowTitles(JsonElement result,string? keep)
 {
  var rows=J.Items(result,"items").Select(TorrentTitle.From).ToArray();titles.ItemsSource=rows;var item=rows.FirstOrDefault(x=>(x.Id.Length>0?x.Id:x.Key)==keep)??rows.FirstOrDefault();titles.SelectedItem=item;if(item==null){chosen=null;versions.ItemsSource=null;files.ItemsSource=null;art.Source=null;title.Text="";facts.Text="";description.Text="";releaseInfo.Text="";UpdateActions();}
 }
 async Task SelectTitle()
 {
  selection?.Cancel();selection?.Dispose();selection=new();selection.CancelAfter(TimeSpan.FromMinutes(3));artRequest?.Cancel();artRequest?.Dispose();artRequest=null;var token=selection.Token;int mine=++selectionGeneration;var target=device;chosen=titles.SelectedItem as TorrentTitle;version=null;file=null;versions.ItemsSource=null;files.ItemsSource=null;art.Source=null;
  var item=chosen;if(item==null){UpdateActions();return;}title.Text=item.Title;facts.Text=item.Facts;description.Text=item.Description;releaseInfo.Text=string.Join("\n",new[]{item.Genres,item.Name.Length>0?"Torrent: "+item.Name:"",item.Indexer.Length>0?"Indexer: "+item.Indexer:"",item.Message}.Where(x=>x.Length>0));UpdateActions();
  if(preview){versions.ItemsSource=PreviewVersions();files.ItemsSource=new[]{new MediaItem{Title=item.Title,DurationSeconds=634,SizeBytes=58000000}};return;}
  if(target==null||!active)return;_=LoadArt(target,item,mine,token);
  try
  {
   using var api=new TorrentApi(target);
   if(tab=="Search"){var response=await api.Releases(item.Key,token);if(!SelectionCurrent(mine,target,item))return;versions.ItemsSource=J.Items(response,"versions").Select(TorrentVersion.From).ToArray();versions.SelectedIndex=0;}
   else if(tab=="Finished"){var response=await api.Files(item.Key,token);if(!SelectionCurrent(mine,target,item))return;files.ItemsSource=J.Items(response,"items").Select(x=>MediaItem.From(x,true)).ToArray();files.SelectedIndex=0;if(files.Items.Count==0)Note("This title is still being added to the local library. Try Refresh in a moment.");}
  }
  catch(OperationCanceledException){}
  catch(Exception error){if(SelectionCurrent(mine,target,item))Note("Could not load this title. "+error.Message);}
  finally{if(SelectionCurrent(mine,target,item))UpdateActions();}
 }
 bool SelectionCurrent(int mine,Device target,TorrentTitle item)=>active&&selectionGeneration==mine&&ReferenceEquals(device,target)&&ReferenceEquals(chosen,item);
 async Task LoadArt(Device target,TorrentTitle item,int mine,CancellationToken token)
 {
  if(item.ArtUrl.Length==0)return;artRequest=CancellationTokenSource.CreateLinkedTokenSource(token);
  try{using var api=new DeviceApi(target);var bytes=await api.Art(item.ArtUrl,artRequest.Token);using var stream=new MemoryStream(bytes);var image=new BitmapImage();image.BeginInit();image.CacheOption=BitmapCacheOption.OnLoad;image.StreamSource=stream;image.DecodePixelWidth=500;image.EndInit();image.Freeze();if(SelectionCurrent(mine,target,item))art.Source=image;}
  catch(Exception error)when(error is OperationCanceledException or HttpRequestException or IOException or InvalidOperationException or NotSupportedException){}
 }
 void UpdateActions()
 {
  bool allowed=active&&!preview&&device is{IsNative:false,Paired:true}&&!commandBusy&&!busy;
  download.IsEnabled=allowed&&tab=="Search"&&chosen!=null&&version?.Selection.Length==64;pause.IsEnabled=stop.IsEnabled=allowed&&tab=="In progress"&&chosen?.Id.Length>0&&chosen.State!="filing";pause.Content=chosen?.State=="paused"?"Resume":"Pause";
  remove.IsEnabled=allowed&&tab=="Finished"&&chosen!=null;play.IsEnabled=allowed&&tab=="Finished"&&file?.StreamUrl is{Length:>0};
  watch.IsEnabled=allowed&&tab=="Finished"&&device?.Supports("device_actions")==true&&file?.Id.Length==32;
 }
 async Task Download(){var item=chosen;var selectedVersion=version;var target=device;if(item==null||selectedVersion==null||target==null)return;await Command(api=>api.Download(item.Key,selectedVersion.Id,selectedVersion.Selection,request!.Token),"Download started on the DVR.",()=>DownloadStarted?.Invoke(item,target));}
 async Task Job(string action)
 {
  var item=chosen;if(item==null)return;if(action=="cancel"&&MessageBox.Show(Window.GetWindow(this),$"Cancel downloading {item.Title} and delete its partial files from the DVR?","Cancel download",MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)!=MessageBoxResult.Yes)return;
  await Command(api=>api.Job(action,item.Id,request!.Token),action=="pause"?"Download paused.":action=="resume"?"Download resumed.":"Download cancelled.");
 }
 async Task Remove(){var item=chosen;if(item==null)return;if(MessageBox.Show(Window.GetWindow(this),$"Permanently delete {item.Title} and all of its downloaded video files from the DVR?","Delete download",MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)!=MessageBoxResult.Yes)return;await Command(api=>api.Remove(item.Key,request!.Token),"Downloaded title deleted from the DVR.");}
 async Task Command(Func<TorrentApi,Task<JsonElement>> run,string success,Action? succeeded=null)
 {
  if(commandBusy||device==null)return;var target=device;int mine=++generation;request?.Cancel();request?.Dispose();request=new();request.CancelAfter(TimeSpan.FromMinutes(3));commandBusy=true;UpdateActions();
  try{using var api=new TorrentApi(target);await run(api);succeeded?.Invoke();if(Current(mine,target)){Note(success);await Reload();}}
  catch(OperationCanceledException){if(Current(mine,target))Note("Request cancelled. Refresh to check the DVR's current download state.");}
  catch(Exception error){if(Current(mine,target))Note(error.Message);}
  finally{commandBusy=false;UpdateActions();}
 }
 async Task Play()
 {
  var target=device;var item=file;int mine=selectionGeneration;if(target==null||item?.StreamUrl is not{Length:>0}||preview)return;
  try{var window=await PlayerWindow.Create(target,item,CancellationToken.None);if(!ReferenceEquals(device,target)||!ReferenceEquals(file,item)||selectionGeneration!=mine||!active){window.Close();return;}window.Owner=Window.GetWindow(this);window.Show();}
  catch(Exception error){Note("Could not open the downloaded video. "+error.Message);}
 }
 async Task WatchOnDvr()
 {
  var target=device;var item=file;var title=chosen;int mine=selectionGeneration;
  if(target==null||item==null||title==null||!watch.IsEnabled)return;
  commandBusy=true;UpdateActions();
  using var timeout=CancellationTokenSource.CreateLinkedTokenSource(selection?.Token??CancellationToken.None);
  timeout.CancelAfter(TimeSpan.FromSeconds(30));
  try
  {
   using var api=new TorrentApi(target);await api.WatchOnDvr(item.Id,timeout.Token);
   if(SelectionCurrent(mine,target,title)&&ReferenceEquals(file,item))Note("Playing "+item.Title+" on "+target.DisplayName+".");
  }
  catch(OperationCanceledException){if(SelectionCurrent(mine,target,title))Note("DVR playback request timed out. Check the TV before trying again.");}
  catch(Exception error){if(SelectionCurrent(mine,target,title))Note("Could not play on the DVR. "+error.Message);}
  finally{commandBusy=false;UpdateActions();}
 }
 static TorrentVersion[] PreviewVersions()=>[new(){Id=0,Name="Big.Buck.Bunny.2008.1080p",Size=58000000,Seeders=12,Leechers=2,Indexer="Your configured indexer",Quality="1080p"}];
 internal void RenderPreviewTab(string name){Deactivate();preview=true;active=true;tab=name;Clear();Configure();RenderPreview();}
 void RenderPreview()
 {
  Note("Preview only · the selected DVR owns its indexers and downloads.");titles.ItemsSource=new[]{new TorrentTitle{Key="radarr:10378",Title="Big Buck Bunny",Type="Movie",Year=2008,Minutes=10,Description="A large rabbit takes a stand against three mischievous animals.",Genres="Animation, Family",Size=58000000,Percent=42,Rate=1200000,State="downloading",Name="Big.Buck.Bunny.2008.1080p"}};titles.SelectedIndex=0;UpdateActions();
 }
 public void Dispose(){Deactivate();request?.Dispose();selection?.Dispose();artRequest?.Dispose();}
}
