using System.Windows.Media.Imaging;
using System.Net.Http;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 readonly Dictionary<string,BitmapImage> heroImages=new();
 string heroImageKey="";bool heroImageLoading;DateTime heroImageRetry;int heroImageLoad;
 static string ImageKey(Device source,MediaItem item)=>source.Id+"|"+source.Address+"|"+source.Port+"|"+item.Id+"|"+item.ArtUrl;
 void UpdateHeroArtwork(MediaItem? item)
 {
  string key=item?.ArtUrl is{Length:>0}&&device!=null&&!device.IsNative&&!preview?ImageKey(device,item):"";
  if(key!=heroImageKey)
  {
   artLoad?.Cancel();artLoad?.Dispose();artLoad=null;heroImageKey=key;heroImageLoading=false;heroImageRetry=DateTime.MinValue;
   HeroArt.Source=heroImages.GetValueOrDefault(key);
   if(view=="Details")DetailsArt.Source=HeroArt.Source;
  }
  if(key.Length==0||HeroArt.Source!=null||heroImageLoading||DateTime.UtcNow<heroImageRetry)return;
  artLoad=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);heroImageLoading=true;
  _=LoadHeroArtwork(item!,device!,key,++heroImageLoad,artLoad.Token);
 }
 async Task LoadHeroArtwork(MediaItem item,Device source,string key,int request,CancellationToken token)
 {
  try
  {
   for(int attempt=0;attempt<3;attempt++)
   {
    try
    {
     using var api=new DeviceApi(source);var bytes=await api.Art(item.ArtUrl!,token);
     if(token.IsCancellationRequested||key!=heroImageKey)return;
     var image=new BitmapImage();using var stream=new MemoryStream(bytes);
     image.BeginInit();image.CacheOption=BitmapCacheOption.OnLoad;image.StreamSource=stream;image.EndInit();image.Freeze();
     if(heroImages.Count>=32)heroImages.Remove(heroImages.Keys.First());heroImages[key]=image;
     HeroArt.Source=image;if(view=="Details")DetailsArt.Source=image;return;
    }
    catch(Exception error)when(error is HttpRequestException or IOException or NotSupportedException)
    {
     if(attempt==2)break;
     await Task.Delay(TimeSpan.FromSeconds(attempt==0?1:3),token);
    }
   }
   if(key==heroImageKey)heroImageRetry=DateTime.UtcNow.AddSeconds(10);
  }
  catch(OperationCanceledException){}
  finally{if(key==heroImageKey&&request==heroImageLoad)heroImageLoading=false;}
 }
}
