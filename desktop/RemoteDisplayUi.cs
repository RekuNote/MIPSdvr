using System.Windows;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 RemoteDisplayWindow? remoteDisplay;

 void UpdateRemoteDisplayControls()
 {
  if(RemoteDisplayButton is null)return;
  RemoteDisplayButton.IsEnabled=!preview&&device?.Paired==true&&device.Supports("remote_display");
  RemoteDisplayButton.ToolTip=device is null?"Select a DVR first.":device.IsNative?
   "Remote Display is available on OpenTiVo devices.":!device.Paired?
   "Pair this computer with the DVR first.":!device.Supports("remote_display")?
   "This DVR needs an update to support Remote Display.":
   "Open the DVR display in a separate window.";
 }

 void CloseRemoteDisplay()
 {
  remoteDisplay?.Close();
  remoteDisplay=null;
 }

 void OpenRemoteDisplayClick(object sender,RoutedEventArgs e)
 {
  if(remoteDisplay is not null){remoteDisplay.Activate();return;}
  var target=device;
  if(preview||target?.Paired!=true||!target.Supports("remote_display"))return;
  try
  {
   var window=new RemoteDisplayWindow(target,key=>SendRemote(key,target)){Owner=this};
   remoteDisplay=window;
   window.Closed+=(_,_)=>{if(ReferenceEquals(remoteDisplay,window))remoteDisplay=null;};
   window.Show();
  }
  catch(Exception error){remoteDisplay=null;Error(error);}
 }
}
