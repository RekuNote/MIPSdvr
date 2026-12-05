using System.Collections.ObjectModel;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 public ObservableCollection<MediaItem> DetailVariants{get;}=[];
 CancellationTokenSource? variantsLoad;string variantGroup="";Device? variantDevice;bool settingVariants;
 void ScheduleProviderVariants()
 {
  if(view!="Details"||selected==null)return;var path=selected.VariantsUrl;
  if(variantDevice==device&&variantGroup==path)return;
  variantsLoad?.Cancel();variantGroup=path;variantDevice=device;settingVariants=true;DetailVariants.Clear();settingVariants=false;DetailsProviderPanel.Visibility=Visibility.Collapsed;
  if(preview||path.Length==0||device==null||device.IsNative)return;
  variantsLoad=CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);variantsLoad.CancelAfter(TimeSpan.FromMinutes(3));_=LoadProviderVariants(path,device,variantsLoad.Token);
 }
 async Task LoadProviderVariants(string path,Device source,CancellationToken token)
 {
  bool Current()=>!token.IsCancellationRequested&&view=="Details"&&device==source&&variantGroup==path;
  void Apply(JsonElement response)
  {
   if(!Current())return;var rows=J.Items(response,"items");if(rows.Length==0)return;var previous=selected?.Id;settingVariants=true;DetailVariants.Clear();foreach(var row in rows){var item=MediaItem.From(row,true);item.VariantsUrl=path;DetailVariants.Add(item);}var chosen=DetailVariants.FirstOrDefault(item=>item.Id==previous)??DetailVariants[0];DetailsProviderPicker.SelectedItem=chosen;settingVariants=false;DetailsProviderPanel.Visibility=DetailVariants.Count>1?Visibility.Visible:Visibility.Collapsed;
   if(selected?.Id!=chosen.Id){selected=chosen;UpdateHero();}
  }
  try{using var api=new DeviceApi(source);var result=await api.Ready(path,token,Apply);Apply(result);}
  catch(Exception error){if(Current())DetailsActionStatus.Text=Friendly(error);}
 }
 void DetailsProviderChanged(object sender,SelectionChangedEventArgs e)
 {
  if(settingVariants||view!="Details"||DetailsProviderPicker.SelectedItem is not MediaItem choice)return;
  selected=choice;UpdateHero();
 }
}
