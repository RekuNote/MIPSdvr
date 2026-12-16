using MIPSdvr.Desktop;

static class DesktopInstanceTests
{
 public static async Task<int> Run()
 {
  string name="OpenTiVo.Desktop.Test."+Guid.NewGuid().ToString("N");
  var activated=new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
  using(var first=new DesktopInstance(()=>activated.TrySetResult(),name))
  using(var second=new DesktopInstance(()=>throw new Exception("Second instance must not own the activation listener"),name))
  {
   if(!first.IsFirst||second.IsFirst)throw new Exception("Exactly one launch must own the desktop instance");
   if(!await second.ActivateExisting())throw new Exception("Second launch must contact the existing desktop");
   await activated.Task.WaitAsync(TimeSpan.FromSeconds(3));
   Console.WriteLine("PASS second launch activates the existing instance through current-user IPC");
  }
  using var replacement=new DesktopInstance(()=>{},name);
  if(!replacement.IsFirst)throw new Exception("Exiting must release single-instance ownership");
  Console.WriteLine("PASS the desktop can start again after its previous instance exits");
  return 2;
 }
}
