using System.Net;
using MIPSdvr.Desktop;

static class PcFixtureHost
{
 public static async Task<int> Run(string root,string peer,string state)
 {
  root=Path.GetFullPath(root);state=Path.GetFullPath(state);if(!Directory.Exists(root))throw new DirectoryNotFoundException("The owned fixture folder is missing.");var address=IPAddress.Parse(peer);if(!LibraryDeviceSync.Private(address))throw new ArgumentException("The fixture DVR must be on the private network.");
  using var manager=new PcLibraryManager(state);
  foreach(var (name,kind) in new[]{("Movies","movies"),("Music","music"),("Photos","photos"),("Shows","shows")})
  {
   var folder=Path.Combine(root,name);if(!Directory.Exists(folder))continue;var existing=manager.Libraries().FirstOrDefault(library=>library.Definition.Kind==kind&&library.Definition.RootPath.TrimEnd('\\','/').Equals(folder.TrimEnd('\\','/'),StringComparison.OrdinalIgnoreCase));if(existing==null)await manager.AddAsync(kind,name,folder,CancellationToken.None);
  }
  foreach(var library in manager.Libraries())await manager.RescanAsync(library.Definition.Id);await manager.SetSharingAsync(true,CancellationToken.None);await manager.SavePeerAsync(new(){Id=new string('1',32),Name="Owned fixture DVR",Address=address.ToString(),RegisteredAt=DateTimeOffset.UtcNow},CancellationToken.None);
  using var server=new PcMediaServer(manager);server.AllowTemporary(IPAddress.Loopback);var ready=Path.Combine(state,"READY.json");await File.WriteAllTextAsync(ready,System.Text.Json.JsonSerializer.Serialize(new{id=manager.Id,name=manager.Name,port=server.Port,libraries=manager.Libraries().Length}));Console.WriteLine("Owned PC library fixture ready on port "+server.Port+". No credentials are printed.");
  while(!File.Exists(Path.Combine(state,"STOP")))await Task.Delay(500);return 0;
 }
}
