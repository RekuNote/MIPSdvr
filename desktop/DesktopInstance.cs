using System.Diagnostics;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.Principal;

namespace MIPSdvr.Desktop;

/// <summary>A second launch activates the current user's existing Desktop window.</summary>
public sealed class DesktopInstance : IDisposable
{
 readonly Mutex mutex;
 readonly string pipeName;
 readonly CancellationTokenSource stop=new();
 public bool IsFirst{get;}

 public DesktopInstance(Action activate,string? name=null)
 {
  string key=(name??"OpenTiVo.Desktop")+"."+WindowsIdentity.GetCurrent().User!.Value;
  mutex=new Mutex(false,@"Local\"+key,out bool first);IsFirst=first;
  pipeName=key+".Activate";
  if(first)_=Listen(activate);
 }

 async Task Listen(Action activate)
 {
  while(!stop.IsCancellationRequested)
  {
   try
   {
    using var pipe=new NamedPipeServerStream(pipeName,PipeDirection.InOut,1,
        PipeTransmissionMode.Byte,PipeOptions.Asynchronous|PipeOptions.CurrentUserOnly);
    await pipe.WaitForConnectionAsync(stop.Token);
    using var request=CancellationTokenSource.CreateLinkedTokenSource(stop.Token);
    request.CancelAfter(TimeSpan.FromSeconds(3));
    await pipe.WriteAsync(BitConverter.GetBytes(Environment.ProcessId),request.Token);
    var command=new byte[1];await pipe.ReadExactlyAsync(command,request.Token);
    if(command[0]==1&&!stop.IsCancellationRequested)activate();
   }
   catch(OperationCanceledException){}
   catch(IOException){if(!stop.IsCancellationRequested)await Task.Delay(50,stop.Token).ConfigureAwait(false);}
   catch(ObjectDisposedException){return;}
  }
 }

 public async Task<bool> ActivateExisting()
 {
  if(IsFirst)return false;
  using var timeout=new CancellationTokenSource(TimeSpan.FromSeconds(3));
  try
  {
   using var pipe=new NamedPipeClientStream(".",pipeName,PipeDirection.InOut,
       PipeOptions.Asynchronous|PipeOptions.CurrentUserOnly);
   await pipe.ConnectAsync(timeout.Token);
   var process=new byte[4];await pipe.ReadExactlyAsync(process,timeout.Token);
   // Transfer this foreground launch's permission before the existing UI
   // restores its hidden/minimised window. No elevated process is needed.
   AllowSetForegroundWindow(BitConverter.ToInt32(process));
   await pipe.WriteAsync(new byte[]{1},timeout.Token);
   return true;
  }
  catch(Exception error)when(error is IOException or OperationCanceledException or UnauthorizedAccessException){return false;}
 }

 [DllImport("user32.dll")]
 [return:MarshalAs(UnmanagedType.Bool)]
 static extern bool AllowSetForegroundWindow(int processId);

 public void Dispose(){stop.Cancel();mutex.Dispose();}
}
