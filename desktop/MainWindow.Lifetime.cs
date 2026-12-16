using System.ComponentModel;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Forms=System.Windows.Forms;
using Drawing=System.Drawing;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 Forms.NotifyIcon? tray;
 bool exitRequested;
 WindowState restoredState=WindowState.Normal;
 void InitializeDesktopLifetime(bool startOnBoot)
 {
  RunInTrayToggle.IsChecked=settings.RunInTray;StartOnBootToggle.IsChecked=settings.StartOnBoot;
  if(startOnBoot&&settings.RunInTray)ShowActivated=false;
  if(!preview)
  {
   try{settings.StartOnBoot=DesktopStartup.Matches(DesktopStartup.Read(),Environment.ProcessPath!);StartOnBootToggle.IsChecked=settings.StartOnBoot;}
   catch(Exception error)when(error is IOException or UnauthorizedAccessException or System.Security.SecurityException or ArgumentException){Status("Desktop startup settings could not be read.");}
   try{UpdateTray();}catch(Exception error)when(error is Win32Exception or ArgumentException){Status("The tray icon is not available.");}
  }
  Closing+=DesktopClosing;
  StateChanged+=(_,_)=>{if(WindowState!=WindowState.Minimized)restoredState=WindowState;else if(!preview&&settings.RunInTray)HideToTray();};
  Loaded+=(_,_)=>{if(startOnBoot&&!preview&&settings.RunInTray)HideToTray();};
  Closed+=(_,_)=>DisposeTray();
  Application.Current.SessionEnding+=(_,_)=>{exitRequested=true;discordClosed=true;};
 }
 void DesktopClosing(object? sender,CancelEventArgs e)
 {
  if(!preview&&!exitRequested&&settings.RunInTray&&HideToTray())e.Cancel=true;
 }
 bool HideToTray()
 {
  if(tray is not{Visible:true})return false;
  Hide();return true;
 }
 internal void RestoreFromTray()
 {
  ShowActivated=true;Show();WindowState=restoredState==WindowState.Maximized?WindowState.Maximized:WindowState.Normal;Activate();
 }
 void UpdateTray()
 {
  if(preview||!settings.RunInTray){DisposeTray();return;}
  if(tray!=null)return;
  var menu=new Forms.ContextMenuStrip();menu.Items.Add("Open OpenTiVo Desktop",null,(_,_)=>Dispatcher.Invoke(RestoreFromTray));
  foreach(var (label,page) in new[]{("TV Guide","Guide"),("On Demand","Catalog"),("Recordings","Now"),("Torrents","Torrents"),("TV Remote","Remote")})
   menu.Items.Add(label,null,(_,_)=>Dispatcher.Invoke(async()=>{RestoreFromTray();SetView(page);await Reload();}));
  menu.Items.Add(new Forms.ToolStripSeparator());menu.Items.Add("Exit",null,(_,_)=>Dispatcher.Invoke(()=>{exitRequested=true;Close();}));
  tray=new Forms.NotifyIcon{Text="OpenTiVo Desktop",ContextMenuStrip=menu,Icon=TrayIcon(),Visible=true};
  tray.MouseClick+=(_,e)=>{if(e.Button==Forms.MouseButtons.Left)Dispatcher.Invoke(()=>{if(IsVisible&&WindowState!=WindowState.Minimized)HideToTray();else RestoreFromTray();});};
 }
 Drawing.Icon TrayIcon()
 {
  if(TryFindResource("DesktopLogo") is not ImageSource logo)return (Drawing.Icon)Drawing.SystemIcons.Application.Clone();
  var drawing=new DrawingVisual();double width=logo.Width,height=logo.Height;
  if(!double.IsFinite(width)||!double.IsFinite(height)||width<=0||height<=0)return (Drawing.Icon)Drawing.SystemIcons.Application.Clone();
  double ratio=Math.Min(28/width,28/height);width*=ratio;height*=ratio;
  using(var context=drawing.RenderOpen())context.DrawImage(logo,new Rect((32-width)/2,(32-height)/2,width,height));
  var bitmap=new RenderTargetBitmap(32,32,96,96,PixelFormats.Pbgra32);bitmap.Render(drawing);
  var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bitmap));using var png=new MemoryStream();encoder.Save(png);
  using var iconStream=new MemoryStream();using(var writer=new BinaryWriter(iconStream,System.Text.Encoding.UTF8,true))
  {
   writer.Write((ushort)0);writer.Write((ushort)1);writer.Write((ushort)1);writer.Write((byte)32);writer.Write((byte)32);writer.Write((byte)0);writer.Write((byte)0);
   writer.Write((ushort)1);writer.Write((ushort)32);writer.Write((uint)png.Length);writer.Write((uint)22);writer.Write(png.ToArray());
  }
  iconStream.Position=0;using var icon=new Drawing.Icon(iconStream);return (Drawing.Icon)icon.Clone();
 }
 void DisposeTray()
 {
  if(tray==null)return;var old=tray;tray=null;old.Visible=false;old.ContextMenuStrip?.Dispose();old.Icon?.Dispose();old.Dispose();
 }
 void DesktopLifetimeClick(object sender,RoutedEventArgs e)
 {
  if(preview){RunInTrayToggle.IsChecked=settings.RunInTray;StartOnBootToggle.IsChecked=settings.StartOnBoot;Status("Preview only; Desktop settings are unchanged.");return;}
  bool oldTray=settings.RunInTray,oldBoot=settings.StartOnBoot,newTray=RunInTrayToggle.IsChecked==true,newBoot=StartOnBootToggle.IsChecked==true;
  string? previousCommand=null;bool registryChanged=false;
  try
  {
   if(newBoot!=oldBoot){previousCommand=DesktopStartup.Read();DesktopStartup.Set(newBoot,Environment.ProcessPath!);registryChanged=true;}
   settings.RunInTray=newTray;settings.StartOnBoot=newBoot;UpdateTray();settings.Save();Status("Desktop settings saved.");
  }
  catch(Exception error)when(error is IOException or UnauthorizedAccessException or System.Security.SecurityException or ArgumentException or Win32Exception)
  {
   settings.RunInTray=oldTray;settings.StartOnBoot=oldBoot;
   if(registryChanged)try{DesktopStartup.Write(previousCommand);}catch(Exception restore)when(restore is IOException or UnauthorizedAccessException or System.Security.SecurityException){}
   try{UpdateTray();}catch(Exception restore)when(restore is Win32Exception or ArgumentException){}
   RunInTrayToggle.IsChecked=oldTray;StartOnBootToggle.IsChecked=oldBoot;Error(error);
  }
 }
}
