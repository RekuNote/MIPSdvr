using System.Text.RegularExpressions;

namespace MIPSdvr.Desktop;

public static class LibraryScanner
{
 static readonly Regex EpisodePattern=new(@"^(?<title>.+?)[ ._-]+[Ss](?<season>\d{1,2})[Ee](?<episode>\d{1,3})(?:\b|[ ._-])",RegexOptions.Compiled|RegexOptions.CultureInvariant);
 static readonly Regex SeasonPattern=new(@"^(?:season|series|s)[ ._-]*(\d{1,2})$",RegexOptions.Compiled|RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
 static readonly Regex Quality=new(@"[ ._-]+(?:2160p|1080p|720p|480p|bluray|brrip|webrip|web-dl|hdtv|x264|x265|h264|h265|hevc|av1)(?:[ ._-].*)?$",RegexOptions.Compiled|RegexOptions.IgnoreCase|RegexOptions.CultureInvariant);
 static readonly Regex YearPattern=new(@"^(?<title>.+?)[ .(\[]+(?<year>(?:19|20)\d{2})[ .)\]]*$",RegexOptions.Compiled|RegexOptions.CultureInvariant);
 public static PcLibrarySnapshot Scan(PcLibraryDefinition library,string secret,PcLibraryItem[] previous,IProgress<PcScanProgress>? progress,CancellationToken token,string? excludedDirectory=null)
 {
  var root=SafeLibraryFiles.ValidateRoot(library.RootPath);var old=previous.ToDictionary(item=>item.Id);var entries=new List<PcLibraryItem>();var files=new List<(string Relative,string Parent)>();int directories=0,skipped=0;
  var queue=new Queue<(string Path,string Relative,string Parent)>();queue.Enqueue((root,"",""));
  var options=new EnumerationOptions{IgnoreInaccessible=true,RecurseSubdirectories=false,AttributesToSkip=FileAttributes.ReparsePoint|FileAttributes.System|FileAttributes.Hidden};
  while(queue.TryDequeue(out var folder))
  {
   token.ThrowIfCancellationRequested();if(++directories>50000)throw new IOException("This library contains too many folders. Choose a more specific media folder.");
   // The root itself must be readable; a subfolder or entry that vanishes or is locked mid-scan is skipped, not fatal.
   string[] children;try{children=Directory.EnumerateFileSystemEntries(folder.Path,"*",options).ToArray();}catch(Exception error)when(folder.Relative.Length>0&&error is IOException or UnauthorizedAccessException){skipped++;continue;}
   foreach(var path in children)
   {
    token.ThrowIfCancellationRequested();if(excludedDirectory!=null&&path.StartsWith(Path.GetFullPath(excludedDirectory).TrimEnd(Path.DirectorySeparatorChar)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)||excludedDirectory!=null&&string.Equals(path,excludedDirectory,StringComparison.OrdinalIgnoreCase))continue;var relative=Path.GetRelativePath(root,path);FileAttributes attributes;try{attributes=File.GetAttributes(path);}catch(Exception error)when(error is IOException or UnauthorizedAccessException){skipped++;continue;}if((attributes&FileAttributes.ReparsePoint)!=0)continue;
    if((attributes&FileAttributes.Directory)!=0)
    {
     var id=PcLibraryKinds.FileId(secret,library.Id,"folder/"+relative);if(library.Kind is "music" or "photos")entries.Add(new(){Id=id,LibraryId=library.Id,ParentId=folder.Parent,Type="Folder",Title=Path.GetFileName(path),RelativePath=relative});queue.Enqueue((path,relative,id));
    }
    else if(PcLibraryKinds.Includes(library.Kind,Path.GetExtension(path)))files.Add((relative,folder.Parent));
    if(files.Count>200000)throw new IOException("This library contains too many media files. Split it into smaller folder libraries.");
   }
   if(directories%20==0)progress?.Report(new(library.Id,files.Count,directories,"Finding media"));
  }
  var series=new Dictionary<string,PcLibraryItem>(StringComparer.OrdinalIgnoreCase);var seasons=new Dictionary<string,PcLibraryItem>(StringComparer.OrdinalIgnoreCase);int processed=0;
  foreach(var file in files)
  {
   token.ThrowIfCancellationRequested();var id=PcLibraryKinds.FileId(secret,library.Id,"file/"+file.Relative);
   try
   {
    var path=SafeLibraryFiles.Candidate(library,file.Relative);var info=new FileInfo(path);_=info.Length;var stem=Path.GetFileNameWithoutExtension(path);var parsed=Name(stem);string parent=library.Kind is "music" or "photos"?file.Parent:"";string type=library.Kind switch{"music"=>"Audio","photos"=>"Photo","shows"=>"Episode",_=>"Movie"};int season=0,episode=0;string seriesTitle="";
    if(library.Kind=="shows")
    {
     var match=EpisodePattern.Match(stem);var parts=file.Relative.Split(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);seriesTitle=match.Success?Clean(match.Groups["title"].Value):parts.Length>1?Clean(parts[0]):parsed.Title;
     if(match.Success){int.TryParse(match.Groups["season"].Value,out season);int.TryParse(match.Groups["episode"].Value,out episode);}
     else foreach(var part in parts.SkipLast(1)){var found=SeasonPattern.Match(part);if(found.Success)int.TryParse(found.Groups[1].Value,out season);}
     if(!series.TryGetValue(seriesTitle,out var group)){group=new(){Id=PcLibraryKinds.FileId(secret,library.Id,"series/"+seriesTitle),LibraryId=library.Id,Type="Series",Title=seriesTitle};series[seriesTitle]=group;entries.Add(Retain(group,old));}
     parent=group.Id;if(season>0){var key=seriesTitle+"/"+season;if(!seasons.TryGetValue(key,out var groupSeason)){groupSeason=new(){Id=PcLibraryKinds.FileId(secret,library.Id,"season/"+key),LibraryId=library.Id,ParentId=group.Id,Type="Season",Title="Season "+season,Season=season,SeriesTitle=seriesTitle};seasons[key]=groupSeason;entries.Add(groupSeason);}parent=groupSeason.Id;}
    }
    var item=new PcLibraryItem{Id=id,LibraryId=library.Id,ParentId=parent,Type=type,Title=parsed.Title,FileName=info.Name,RelativePath=file.Relative,Container=info.Extension.TrimStart('.').ToLowerInvariant(),SizeBytes=info.Length,ModifiedTicks=info.LastWriteTimeUtc.Ticks,Year=parsed.Year,Season=season,Episode=episode,SeriesTitle=seriesTitle};
    if(library.Kind=="music")
    {
     if(old.TryGetValue(id,out var cached)&&cached.Fingerprint==item.Fingerprint)item=item with{Title=cached.Title,Artist=cached.Artist,Album=cached.Album,DurationSeconds=cached.DurationSeconds};
     else{using var media=SafeLibraryFiles.Open(library,item);var tags=LocalMusicTags.Read(media,info.Extension);item.Title=tags.Title.Length>0?tags.Title:Clean(stem);item.Artist=tags.Artist;item.Album=tags.Album;item.DurationSeconds=tags.Duration;}
    }
    entries.Add(Retain(item,old));
   }
   catch(Exception error)when(error is IOException or UnauthorizedAccessException or InvalidDataException)
   {
    // One unreadable (locked, vanished or linked) file must not fail the whole library: keep its cached entry when it still exists.
    skipped++;if(error is not(FileNotFoundException or DirectoryNotFoundException)&&old.TryGetValue(id,out var cached)&&!cached.IsFolder&&(cached.ParentId.Length==0||entries.Any(entry=>entry.Id==cached.ParentId)))entries.Add(cached);
   }
   if(++processed%50==0)progress?.Report(new(library.Id,processed,directories,"Indexing media"));
  }
  progress?.Report(new(library.Id,processed,directories,"Ready"));return new(){Definition=library,Items=entries.ToArray(),UpdatedAt=DateTimeOffset.UtcNow,Error=skipped>0?$"{skipped} item{(skipped==1?"":"s")} could not be read and {(skipped==1?"was":"were")} skipped. Earlier index entries were kept where available.":""};
 }
 static PcLibraryItem Retain(PcLibraryItem item,Dictionary<string,PcLibraryItem> previous)
 {
  if(previous.TryGetValue(item.Id,out var old)&&old.Type==item.Type&&(item.IsFolder||old.Fingerprint==item.Fingerprint))return item with{Title=old.MetadataStatus=="matched"?old.Title:item.Title,Year=old.MetadataStatus=="matched"?old.Year:item.Year,Description=old.Description,Rating=old.Rating,Genres=old.Genres,MetadataStatus=old.MetadataStatus,MetadataDeviceId=old.MetadataDeviceId,MetadataAttempts=old.MetadataAttempts,ArtHash=old.ArtHash,ProviderIds=old.ProviderIds,DurationSeconds=old.DurationSeconds>0?old.DurationSeconds:item.DurationSeconds};return item;
 }
 public static (string Title,int Year) Name(string stem){stem=Quality.Replace(stem,"");var year=YearPattern.Match(stem);if(year.Success&&int.TryParse(year.Groups["year"].Value,out var value)&&value<=DateTime.UtcNow.Year+1)return(Clean(year.Groups["title"].Value),value);return(Clean(stem),0);}
 static string Clean(string value)=>Regex.Replace(value.Replace('.',' ').Replace('_',' '),@"\s+"," ").Trim(' ','-');
}
