namespace MIPSdvr.Desktop;

public sealed class PcLibraryManager:IDisposable
{
 readonly object gate=new();readonly SemaphoreSlim mutations=new(1),scanners=new(2);readonly CancellationTokenSource stop=new();
 readonly Dictionary<string,PcLibrarySnapshot> snapshots=[];readonly Dictionary<string,CancellationTokenSource> scans=[];readonly Dictionary<string,FileSystemWatcher> watchers=[];readonly Dictionary<string,CancellationTokenSource> debounce=[];CancellationTokenSource? metadataRun;bool metadataHeld;
 internal static TimeSpan WatchDelay=TimeSpan.FromSeconds(2);
 public PcLibraryPersistence Persistence{get;}public event Action? Changed;public event Action<PcScanProgress>? Progress;
 // The TiVo lists this PC under its real current Windows computer name (e.g. "Music on USERSLAPTOP"); State.Name is
 // still persisted for compatibility but can go stale after a rename, so it is never used on the wire.
 public string Id=>Persistence.State.Id;public string Name=>Environment.MachineName;public bool SharingEnabled=>Persistence.State.SharingEnabled;
 internal string Token=>Persistence.Token;
 public PcLibraryManager(string? directory=null){Persistence=new(directory);foreach(var definition in Persistence.State.Libraries)snapshots[definition.Id]=new(){Definition=definition};}
 public PcLibrarySnapshot[] Libraries(){lock(gate)return snapshots.Values.ToArray();}
 public PcPeer[] Peers(){lock(gate)return Persistence.State.Peers.Select(peer=>peer with{}).ToArray();}
 public bool Enabled(string library){lock(gate)return snapshots.TryGetValue(library,out var snapshot)&&snapshot.Definition.Enabled;}
 internal bool Watching(string library){lock(gate)return watchers.ContainsKey(library);}
 public bool MetadataRunning{get{lock(gate)return metadataRun!=null;}}public bool MetadataCancelled{get{lock(gate)return metadataHeld;}}
 /// Starts one metadata pass, or returns null while one runs or after the user cancelled metadata (until ResumeMetadata).
 public CancellationTokenSource? BeginMetadata(CancellationToken lifetime){lock(gate){if(metadataRun!=null||metadataHeld||stop.IsCancellationRequested)return null;return metadataRun=CancellationTokenSource.CreateLinkedTokenSource(stop.Token,lifetime);}}
 public void EndMetadata(CancellationTokenSource run){lock(gate){if(metadataRun==run)metadataRun=null;run.Dispose();}}
 /// Cancels the running metadata pass. hold=true is the user's explicit cancel and stops automatic passes until ResumeMetadata.
 public void CancelMetadata(bool hold=true){lock(gate){if(hold)metadataHeld=true;metadataRun?.Cancel();}}
 public void ResumeMetadata(){lock(gate)metadataHeld=false;}
 public async Task InitializeAsync()
 {
  foreach(var library in Libraries())
  {
   try{var cached=await Persistence.LoadIndexAsync(library.Definition,stop.Token);if(cached!=null){lock(gate)snapshots[library.Definition.Id]=cached;Changed?.Invoke();}}catch(Exception error)when(error is InvalidDataException or IOException or System.Text.Json.JsonException){}
   if(library.Definition.Enabled){Watch(library.Definition);_=RescanAsync(library.Definition.Id);}
  }
 }
 public async Task<PcLibraryDefinition> AddAsync(string kind,string name,string path,CancellationToken token)
 {
  if(!PcLibraryKinds.All.Contains(kind))throw new ArgumentException("Choose a supported library type.");path=SafeLibraryFiles.ValidateRoot(path);name=name.Trim();if(name.Length is 0 or >120||name.Any(char.IsControl))throw new ArgumentException("Use a library name of 1–120 characters.");
  await mutations.WaitAsync(token);PcLibraryDefinition definition;
  try
  {
   lock(gate){if(Persistence.State.Libraries.Any(root=>root.Kind==kind&&string.Equals(root.RootPath,path,StringComparison.OrdinalIgnoreCase)))throw new InvalidOperationException("That folder is already in this type of library.");definition=new(){Name=name,Kind=kind,RootPath=path};Persistence.State.Libraries.Add(definition);snapshots[definition.Id]=new(){Definition=definition};}
   try{await Persistence.SaveAsync(token);}catch{lock(gate){Persistence.State.Libraries.Remove(definition);snapshots.Remove(definition.Id);}throw;}
  }
  finally{mutations.Release();}
  Watch(definition);Changed?.Invoke();_=RescanAsync(definition.Id);return definition;
 }
 public async Task RemoveAsync(string id,CancellationToken token)
 {
  await mutations.WaitAsync(token);
  try
  {
   // Hide it first (the server stops serving it), roll back if settings cannot be saved, then stop its scan/watcher and drop the cached index.
   // Index writes also take the mutation lock, so a scan finishing concurrently cannot resurrect it.
   PcLibraryDefinition definition;PcLibrarySnapshot? snapshot;int index;lock(gate){index=Persistence.State.Libraries.FindIndex(root=>root.Id==id);if(index<0)return;definition=Persistence.State.Libraries[index];Persistence.State.Libraries.RemoveAt(index);snapshots.Remove(id,out snapshot);}
   try{await Persistence.SaveAsync(token);}catch{lock(gate){Persistence.State.Libraries.Insert(Math.Min(index,Persistence.State.Libraries.Count),definition);if(snapshot!=null)snapshots[id]=snapshot;}throw;}
   lock(gate){if(scans.Remove(id,out var scan))scan.Cancel();if(debounce.Remove(id,out var timer))timer.Cancel();if(watchers.Remove(id,out var watcher))watcher.Dispose();}Persistence.DeleteIndex(id);
  }
  finally{mutations.Release();}Changed?.Invoke();
 }
 public async Task RenameAsync(string id,string name,CancellationToken token)
 {
  name=name.Trim();if(name.Length is 0 or >120||name.Any(char.IsControl))throw new ArgumentException("Use a library name of 1–120 characters.");await mutations.WaitAsync(token);
  try{PcLibraryDefinition definition;string old;lock(gate){definition=Persistence.State.Libraries.Single(root=>root.Id==id);old=definition.Name;definition.Name=name;}try{await Persistence.SaveAsync(token);}catch{lock(gate)definition.Name=old;throw;}}finally{mutations.Release();}Changed?.Invoke();
 }
 /// Turning a library off stops its scan and folder watcher and makes the
 /// server refuse its items (also mid-transfer, checked per chunk). Source
 /// files and the cached index are kept so turning it back on is quick.
 public async Task SetEnabledAsync(string id,bool enabled,CancellationToken token)
 {
  await mutations.WaitAsync(token);PcLibraryDefinition definition;
  try
  {
   lock(gate)
   {
    definition=Persistence.State.Libraries.Single(root=>root.Id==id);if(definition.Enabled==enabled)return;definition.Enabled=enabled;
   }
   try{await Persistence.SaveAsync(token);}catch{lock(gate)definition.Enabled=!enabled;throw;}
   if(!enabled)lock(gate){if(scans.Remove(id,out var scan))scan.Cancel();if(debounce.Remove(id,out var timer))timer.Cancel();if(watchers.Remove(id,out var watcher))watcher.Dispose();if(snapshots.TryGetValue(id,out var snapshot))snapshots[id]=snapshot with{Indexing=false};}
  }
  finally{mutations.Release();}
  Changed?.Invoke();if(enabled){Watch(definition);_=RescanAsync(id);}
 }
 public async Task SetSharingAsync(bool enabled,CancellationToken token){await mutations.WaitAsync(token);try{var old=Persistence.State.SharingEnabled;Persistence.State.SharingEnabled=enabled;try{await Persistence.SaveAsync(token);}catch{Persistence.State.SharingEnabled=old;throw;}}finally{mutations.Release();}Changed?.Invoke();}
 public Task SavePeerAsync(PcPeer peer,CancellationToken token)=>ChangePeersAsync(peers=>{peers.RemoveAll(old=>old.Id==peer.Id);peers.Add(peer);},token);
 public Task RemovePeerAsync(string id,CancellationToken token)=>ChangePeersAsync(peers=>peers.RemoveAll(peer=>peer.Id==id),token);
 async Task ChangePeersAsync(Action<List<PcPeer>> change,CancellationToken token){await mutations.WaitAsync(token);try{List<PcPeer> old;lock(gate){old=[..Persistence.State.Peers];change(Persistence.State.Peers);}try{await Persistence.SaveAsync(token);}catch{lock(gate)Persistence.State.Peers=old;throw;}}finally{mutations.Release();}Changed?.Invoke();}
 public void CancelScan(string id){lock(gate)if(scans.TryGetValue(id,out var scan))scan.Cancel();}
 public async Task RescanAsync(string id)
 {
  PcLibrarySnapshot before;CancellationTokenSource scan;
  lock(gate){if(!snapshots.TryGetValue(id,out before!)||!before.Definition.Enabled)return;if(scans.Remove(id,out var old))old.Cancel();scan=CancellationTokenSource.CreateLinkedTokenSource(stop.Token);scans[id]=scan;snapshots[id]=before with{Indexing=true,Cancelled=false,Error=""};}Changed?.Invoke();bool entered=false;
  try
  {
   await scanners.WaitAsync(scan.Token);entered=true;var progress=new InlineProgress<PcScanProgress>(value=>Progress?.Invoke(value));var indexed=await Task.Run(()=>LibraryScanner.Scan(before.Definition,Token,before.Items,progress,scan.Token,Persistence.DirectoryPath),scan.Token);scan.Token.ThrowIfCancellationRequested();
   await mutations.WaitAsync(scan.Token);try{lock(gate){if(!scans.TryGetValue(id,out var current)||current!=scan||!snapshots.ContainsKey(id))return;snapshots[id]=indexed;}await Persistence.SaveIndexAsync(indexed,scan.Token);}finally{mutations.Release();}
  }
  catch(OperationCanceledException){lock(gate)if(scans.TryGetValue(id,out var current)&&current==scan&&snapshots.TryGetValue(id,out var currentSnapshot))snapshots[id]=currentSnapshot with{Indexing=false,Cancelled=true};}
  catch(Exception error)when(error is InvalidDataException or IOException or UnauthorizedAccessException){lock(gate)if(scans.TryGetValue(id,out var current)&&current==scan&&snapshots.TryGetValue(id,out var currentSnapshot))snapshots[id]=currentSnapshot with{Indexing=false,Error=error is DirectoryNotFoundException?"The media folder is unavailable.":"Some media could not be indexed. Check the folder and try Rescan."};}
  finally{if(entered)scanners.Release();lock(gate)if(scans.TryGetValue(id,out var current)&&current==scan)scans.Remove(id);scan.Dispose();Changed?.Invoke();}
 }
 public (PcLibraryItem[] Items,int Total,bool Pending) Browse(string libraryId,string parentId,int offset,int limit)
 {
  if(offset<0||limit is <1 or >200)throw new ArgumentException("Choose a valid page.");PcLibrarySnapshot snapshot;lock(gate)if(!snapshots.TryGetValue(libraryId,out snapshot!)||!snapshot.Definition.Enabled)throw new KeyNotFoundException();
  if(parentId==libraryId)parentId="";if(parentId.Length>0&&!snapshot.Items.Any(item=>item.Id==parentId&&item.IsFolder))throw new KeyNotFoundException();
  var rows=snapshot.Items.Where(item=>item.ParentId==parentId).OrderBy(item=>!item.IsFolder).ThenBy(item=>item.Season).ThenBy(item=>item.Episode).ThenBy(item=>item.Title,StringComparer.OrdinalIgnoreCase).ThenBy(item=>item.Id).ToArray();return(rows.Skip(offset).Take(limit).ToArray(),rows.Length,snapshot.Indexing);
 }
 public (PcLibraryDefinition Library,PcLibraryItem Item) Resolve(string id)
 {
  PcLibrarySnapshot? snapshot;PcLibraryItem? item;lock(gate){snapshot=snapshots.Values.FirstOrDefault(root=>root.Definition.Enabled&&root.Items.Any(candidate=>candidate.Id==id));item=snapshot?.Items.FirstOrDefault(candidate=>candidate.Id==id);}if(snapshot==null||item==null)throw new KeyNotFoundException();
  SafeLibraryFiles.ValidateRoot(snapshot.Definition.RootPath);if(!item.IsFolder){using var file=SafeLibraryFiles.Open(snapshot.Definition,item);}else if(item.RelativePath.Length>0&&!Directory.Exists(SafeLibraryFiles.Candidate(snapshot.Definition,item.RelativePath)))throw new KeyNotFoundException();return(snapshot.Definition,item);
 }
 public async Task UpdateMetadataAsync(string libraryId,Func<PcLibraryItem,PcLibraryItem> update,CancellationToken token)
 {
  await mutations.WaitAsync(token);try{PcLibrarySnapshot changed;lock(gate){if(!snapshots.TryGetValue(libraryId,out var old))return;changed=old with{Items=old.Items.Select(update).ToArray()};snapshots[libraryId]=changed;}await Persistence.SaveIndexAsync(changed,token);}finally{mutations.Release();}Changed?.Invoke();
 }
 void Watch(PcLibraryDefinition definition)
 {
  try
  {
   var watcher=new FileSystemWatcher(definition.RootPath){IncludeSubdirectories=true,NotifyFilter=NotifyFilters.FileName|NotifyFilters.DirectoryName|NotifyFilters.LastWrite};
   void Schedule(string path)
   {
    if(path.StartsWith(Persistence.DirectoryPath,StringComparison.OrdinalIgnoreCase))return;var extension=Path.GetExtension(path);if(extension.Length>0&&!PcLibraryKinds.Includes(definition.Kind,extension))return;CancellationTokenSource timer;
    lock(gate){if(debounce.Remove(definition.Id,out var previous))previous.Cancel();timer=CancellationTokenSource.CreateLinkedTokenSource(stop.Token);debounce[definition.Id]=timer;}
    _=Task.Run(async()=>{try{await Task.Delay(WatchDelay,timer.Token);await RescanAsync(definition.Id);}catch(OperationCanceledException){}finally{lock(gate)if(debounce.TryGetValue(definition.Id,out var current)&&current==timer)debounce.Remove(definition.Id);timer.Dispose();}});
   }
   watcher.Changed+=(_,e)=>Schedule(e.FullPath);watcher.Created+=(_,e)=>Schedule(e.FullPath);watcher.Deleted+=(_,e)=>Schedule(e.FullPath);watcher.Renamed+=(_,e)=>Schedule(e.FullPath);watcher.Error+=(_,_)=>Schedule(definition.RootPath);watcher.EnableRaisingEvents=true;
   // A library removed or turned off while this watcher was being created must not keep a watcher.
   lock(gate){if(!snapshots.TryGetValue(definition.Id,out var snapshot)||!snapshot.Definition.Enabled){watcher.Dispose();return;}if(watchers.Remove(definition.Id,out var old))old.Dispose();watchers[definition.Id]=watcher;}
  }
  catch(Exception error)when(error is InvalidDataException or IOException or UnauthorizedAccessException or ArgumentException){}
 }
 public void Dispose(){stop.Cancel();lock(gate){metadataRun?.Cancel();foreach(var scan in scans.Values.ToArray())scan.Cancel();foreach(var timer in debounce.Values.ToArray())timer.Cancel();foreach(var watcher in watchers.Values)watcher.Dispose();watchers.Clear();}}
 sealed class InlineProgress<T>(Action<T> action):IProgress<T>{public void Report(T value)=>action(value);}
}
