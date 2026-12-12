using MIPSdvr.Desktop;

static class DesktopStartupTests
{
 public static int Run()
 {
  int passed=0;void Check(bool condition,string label){if(!condition)throw new Exception(label);passed++;Console.WriteLine("PASS "+label);}
  var folder=Path.Combine(Path.GetTempPath(),"mipsdvr-startup-fixture-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(folder);
  try
  {
   var path=Path.Combine(folder,"settings.json");var settings=new SettingsStore(path);
   Check(!settings.RunInTray&&!settings.StartOnBoot&&!File.Exists(path),"new tray/startup preferences default off without writing settings");
   File.WriteAllText(path,"{\"Downloads\":\"fixture-downloads\",\"Devices\":[{\"Id\":\"fixture\",\"Name\":\"Saved DVR\",\"Token\":\"fixture-token\"}],\"Discord\":{\"Enabled\":true}}");
   settings=new SettingsStore(path);Check(!settings.RunInTray&&!settings.StartOnBoot&&settings.Devices.Count==1,"older settings keep saved devices and default both new options off");
   settings.RunInTray=true;settings.StartOnBoot=true;settings.Save();var restored=new SettingsStore(path);
   Check(restored.RunInTray&&restored.StartOnBoot&&restored.Devices[0].Token=="fixture-token"&&restored.Discord.Enabled&&restored.Downloads=="fixture-downloads","both preferences persist without replacing pairing or Discord settings");
   restored.StartOnBoot=false;restored.Save();restored=new SettingsStore(path);Check(restored.RunInTray&&!restored.StartOnBoot,"tray and startup choices remain independent");
   restored.NotificationsEnabled=false;restored.Save();Check(!new SettingsStore(path).NotificationsEnabled&&new SettingsStore(path).RunInTray,"notification choice persists independently of tray and startup");
   const string executable=@"C:\A folder with spaces\OpenTiVo Desktop.exe";
   Check(DesktopStartup.Command(executable)=="\""+executable+"\" --startup","startup command quotes the complete executable path and supplies silent-start flag");
   Check(DesktopStartup.Matches(DesktopStartup.Command(executable),executable.ToUpperInvariant())&&!DesktopStartup.Matches("unrelated.exe",executable),"startup detection recognises only the current application command");
   var writes=new List<string?>();Check(writes.Count==0,"loading preferences and building a startup command has no registration side effects");
   DesktopStartup.Set(true,executable,writes.Add);DesktopStartup.Set(false,executable,writes.Add);
   Check(writes.Count==2&&writes[0]==DesktopStartup.Command(executable)&&writes[1]==null,"explicit enable and disable register/remove only through the supplied writer");
   foreach(var bad in new[]{"relative.exe","C:\\bad\"path.exe","C:\\bad\rpath.exe","C:\\bad\npath.exe"})
   {
    bool rejected=false;try{DesktopStartup.Set(true,bad,writes.Add);}catch(ArgumentException){rejected=true;}
    Check(rejected&&writes.Count==2,"invalid executable cannot add startup arguments or write registration");
   }
   return passed;
  }
  finally{Directory.Delete(folder,true);}
 }
}
