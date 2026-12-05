using System.Windows;
namespace MIPSdvr.Desktop;
public partial class App : Application
{
 protected override void OnStartup(StartupEventArgs e)
 {
  int verifyTemplate=Array.IndexOf(e.Args,"--verify-template"),verifyAssets=Array.IndexOf(e.Args,"--verify-assets");
  if(verifyTemplate>=0){try{if(verifyTemplate+1>=e.Args.Length)throw new ArgumentException("Specify an asset verification report.");DesktopAssets.VerifyTemplate(e.Args[verifyTemplate+1]);Shutdown(0);}catch(Exception error){if(verifyTemplate+1<e.Args.Length)File.WriteAllText(e.Args[verifyTemplate+1],error.Message);Shutdown(2);}return;}
  try{DesktopAssets.Load(Resources,e.Args.Contains("--preview")||e.Args.Contains("--render-previews"));if(verifyAssets>=0){if(verifyAssets+1>=e.Args.Length)throw new ArgumentException("Specify an asset verification report.");DesktopAssets.VerifyPersonalization(e.Args[verifyAssets+1]);Shutdown(0);return;}}
  catch(Exception error){if(verifyAssets>=0){if(verifyAssets+1<e.Args.Length)File.WriteAllText(e.Args[verifyAssets+1],error.Message);}else MessageBox.Show(error.Message,"OpenTiVo Desktop");Shutdown(2);return;}
  base.OnStartup(e);int render=Array.IndexOf(e.Args,"--render-previews");
  if(render>=0){if(render+1>=e.Args.Length){Shutdown(2);return;}try{new MainWindow(true).RenderPreviews(e.Args[render+1]);Shutdown();}catch(Exception error){try{File.WriteAllText(Path.Combine(e.Args[render+1],"render-failed.txt"),error.ToString());}catch(IOException){}Shutdown(1);}return;}
  var window=new MainWindow(e.Args.Contains("--preview"));MainWindow=window;window.Show();
 }
}
