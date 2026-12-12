using System.Windows;
namespace MIPSdvr.Desktop;
public partial class App : Application
{
 System.Threading.Mutex? instance;
 protected override void OnExit(ExitEventArgs e){instance?.Dispose();base.OnExit(e);}
 protected override void OnStartup(StartupEventArgs e)
 {
  bool diagnostic=e.Args.Any(a=>a.StartsWith("--verify-",StringComparison.Ordinal)||a.StartsWith("--render-",StringComparison.Ordinal));
  if(!diagnostic)
  {
   instance=new System.Threading.Mutex(false,@"Local\OpenTiVo.Desktop",out bool first);
   if(!first){instance.Dispose();instance=null;MessageBox.Show("OpenTiVo Desktop is already running. Close the existing app (or choose Exit from its tray menu) before starting a new instance.","OpenTiVo Desktop",MessageBoxButton.OK,MessageBoxImage.Information);Shutdown(0);return;}
  }
  DesktopTheme.Initialize(Resources);
  int themes=Array.IndexOf(e.Args,"--render-theme-previews");
  if(themes>=0){try{if(themes+1>=e.Args.Length)throw new ArgumentException();DesktopAssets.Load(Resources,true);DesktopTheme.CaptureLogo(Resources);new MainWindow(true).RenderThemePreviews(e.Args[themes+1]);Shutdown(0);}catch(Exception error){if(themes+1<e.Args.Length){Directory.CreateDirectory(e.Args[themes+1]);File.WriteAllText(Path.Combine(e.Args[themes+1],"failed.txt"),error.ToString());}Shutdown(2);}return;}
  int verifyTemplate=Array.IndexOf(e.Args,"--verify-template"),verifyAssets=Array.IndexOf(e.Args,"--verify-assets");
  if(verifyTemplate>=0){try{if(verifyTemplate+1>=e.Args.Length)throw new ArgumentException("Specify an asset verification report.");DesktopAssets.VerifyTemplate(e.Args[verifyTemplate+1]);Shutdown(0);}catch(Exception error){if(verifyTemplate+1<e.Args.Length)File.WriteAllText(e.Args[verifyTemplate+1],error.Message);Shutdown(2);}return;}
  try{DesktopAssets.Load(Resources,e.Args.Contains("--preview")||e.Args.Contains("--render-previews"));DesktopTheme.CaptureLogo(Resources);if(verifyAssets>=0){if(verifyAssets+1>=e.Args.Length)throw new ArgumentException("Specify an asset verification report.");DesktopAssets.VerifyPersonalization(e.Args[verifyAssets+1]);Shutdown(0);return;}}
  catch(Exception error){if(verifyAssets>=0){if(verifyAssets+1<e.Args.Length)File.WriteAllText(e.Args[verifyAssets+1],error.Message);}else MessageBox.Show(error.Message,"OpenTiVo Desktop");Shutdown(2);return;}
  base.OnStartup(e);int render=Array.IndexOf(e.Args,"--render-previews");
  if(render>=0){if(render+1>=e.Args.Length){Shutdown(2);return;}try{new MainWindow(true).RenderPreviews(e.Args[render+1]);Shutdown();}catch(Exception error){try{File.WriteAllText(Path.Combine(e.Args[render+1],"render-failed.txt"),error.ToString());}catch(IOException){}Shutdown(1);}return;}
  var window=new MainWindow(e.Args.Contains("--preview"),e.Args.Contains("--startup"));MainWindow=window;window.Show();
 }
}
