using System.Text.Json;
using System.Windows.Threading;

namespace MIPSdvr.Desktop;

/// <summary>Now Playing banner: what the paired OpenTiVo is playing, not the highlighted row.</summary>
public partial class MainWindow
{
 MediaItem? nowPlaying;DispatcherTimer? nowTimer;bool nowLoading;
 /// <summary>The item the hero banner describes: current playback in Now Playing, else the selection.</summary>
 MediaItem? HeroItem=>view=="Now"?selected??nowPlaying:selected;
 /// <summary>Clear the clicked title so the preview shows what the TiVo is playing (with its TiVo art).</summary>
 void ShowNowPlayingPreview(){RecordingsGrid.SelectedItem=null;selected=null;_=RefreshNowPlaying();}
 void FollowNowPlaying()
 {
  if(nowTimer==null){nowTimer=new DispatcherTimer{Interval=TimeSpan.FromSeconds(10)};nowTimer.Tick+=async(_,_)=>await RefreshNowPlaying();}
  if(view=="Now"){nowTimer.Start();_=RefreshNowPlaying();}else nowTimer.Stop();
 }
 /// <summary>Artwork boxes match the TiVo's 4:3 tiles; width follows the banner's height.</summary>
 void HeroArtFrameSized(object sender,System.Windows.SizeChangedEventArgs e){if(e.HeightChanged)HeroArtFrame.Width=Math.Round(e.NewSize.Height*4/3);}
 async Task RefreshNowPlaying()
 {
  var source=device;
  if(source==null||source.IsNative||preview||source.Supports("now_playing")!=true)
  {
   if(nowPlaying!=null){nowPlaying=null;if(view=="Now")UpdateHero();}
   return;
  }
  if(nowLoading)return;nowLoading=true;
  try
  {
   using var api=new DeviceApi(source);var result=await api.Get("v1/now-playing",lifetime.Token);
   if(device!=source)return;
   var element=J.P(result,"item");var item=element.ValueKind==JsonValueKind.Object?MediaItem.From(element):null;
   if(item?.Id!=nowPlaying?.Id||item?.Title!=nowPlaying?.Title||item?.ChannelNumber!=nowPlaying?.ChannelNumber||item?.ArtUrl!=nowPlaying?.ArtUrl)
   {nowPlaying=item;if(view=="Now")UpdateHero();}
  }
  catch(Exception error)when(error is not OutOfMemoryException){}  // The banner keeps its last value; the list still works.
  finally{nowLoading=false;}
 }
}
