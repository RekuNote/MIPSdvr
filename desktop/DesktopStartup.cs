using Microsoft.Win32;

namespace MIPSdvr.Desktop;

public static class DesktopStartup
{
 const string RunKey=@"Software\Microsoft\Windows\CurrentVersion\Run";
 const string ValueName="OpenTiVo Desktop";
 public static string Command(string executable)
 {
  if(string.IsNullOrWhiteSpace(executable)||!Path.IsPathFullyQualified(executable)||!executable.EndsWith(".exe",StringComparison.OrdinalIgnoreCase)||executable.IndexOfAny(['"','\r','\n','\0'])>=0)
   throw new ArgumentException("The Desktop application path is unavailable.");
  return "\""+executable+"\" --startup";
 }
 public static string? Read(){using var key=Registry.CurrentUser.OpenSubKey(RunKey);return key?.GetValue(ValueName) as string;}
 public static bool Matches(string? value,string executable)=>string.Equals(value,Command(executable),StringComparison.OrdinalIgnoreCase);
 public static void Write(string? value)
 {
  using var key=Registry.CurrentUser.CreateSubKey(RunKey,true);
  if(value==null)key.DeleteValue(ValueName,false);else key.SetValue(ValueName,value,RegistryValueKind.String);
 }
 public static void Set(bool enabled,string executable,Action<string?>? write=null)=>(write??Write)(enabled?Command(executable):null);
}
