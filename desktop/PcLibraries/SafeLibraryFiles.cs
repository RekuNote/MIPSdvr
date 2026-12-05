using Microsoft.Win32.SafeHandles;
using System.Runtime.InteropServices;
using System.Text;

namespace MIPSdvr.Desktop;

public static class SafeLibraryFiles
{
 [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]static extern SafeFileHandle CreateFile(string path,uint access,uint share,IntPtr security,uint creation,uint flags,IntPtr template);
 [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]static extern uint GetFinalPathNameByHandle(SafeFileHandle handle,StringBuilder path,uint length,uint flags);
 [StructLayout(LayoutKind.Sequential)]struct FileIdentity{public uint Attributes;public System.Runtime.InteropServices.ComTypes.FILETIME Created,Accessed,Written;public uint Volume,SizeHigh,SizeLow,Links,IndexHigh,IndexLow;}
 [DllImport("kernel32.dll",SetLastError=true)]static extern bool GetFileInformationByHandle(SafeFileHandle handle,out FileIdentity information);
 [StructLayout(LayoutKind.Sequential)]struct FileBasic{public long Created,Accessed,Written,Changed;public uint Attributes,Padding;}
 [DllImport("kernel32.dll",SetLastError=true)]static extern bool GetFileInformationByHandleEx(SafeFileHandle handle,int informationClass,out FileBasic information,uint size);
 public static string ETag(FileStream stream,string id)
 {
  if(!GetFileInformationByHandle(stream.SafeFileHandle,out var info))throw new IOException("The media identity could not be verified.");
  // Copy tools can replace content in place while keeping the size and write time, so also bind the tag to the
  // NTFS change time and a bounded sample of the real bytes (head, middle, tail; at most 192 KB per request).
  long changed=GetFileInformationByHandleEx(stream.SafeFileHandle,0,out var basic,(uint)Marshal.SizeOf<FileBasic>())?basic.Changed:0;
  var identity=$"{id}:{info.Volume:x}:{info.IndexHigh:x}:{info.IndexLow:x}:{info.Written.dwHighDateTime:x}:{info.Written.dwLowDateTime:x}:{changed:x}:{stream.Length:x}:{Convert.ToHexString(Sample(stream))}";
  return "\""+Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(Encoding.UTF8.GetBytes(identity))).ToLowerInvariant()+"\"";
 }
 static byte[] Sample(FileStream stream)
 {
  const int part=65536;long length=stream.Length;using var hash=System.Security.Cryptography.IncrementalHash.CreateHash(System.Security.Cryptography.HashAlgorithmName.SHA256);var buffer=new byte[(int)Math.Min(part,length)];
  foreach(var offset in new[]{0L,length>2*part?length/2-part/2:-1,length>part?length-part:-1}.Where(value=>value>=0).Distinct()){int read=0,count;while(read<buffer.Length&&(count=RandomAccess.Read(stream.SafeFileHandle,buffer.AsSpan(read),offset+read))>0)read+=count;hash.AppendData(buffer,0,read);}
  return hash.GetHashAndReset();
 }
 public static string ValidateRoot(string path)
 {
  var full=Path.GetFullPath(path);if(!Directory.Exists(full))throw new DirectoryNotFoundException("The selected media folder is unavailable.");
  if((File.GetAttributes(full)&FileAttributes.ReparsePoint)!=0)throw new IOException("Choose the original folder rather than a folder link.");
  return full.TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar)+Path.DirectorySeparatorChar;
 }
 public static string Candidate(PcLibraryDefinition root,string relative)
 {
  if(string.IsNullOrWhiteSpace(relative)||Path.IsPathRooted(relative)||relative.Split(['\\','/']).Any(p=>p is "." or ".."||p.Contains(':')))throw new InvalidDataException("Invalid media location.");
  var folder=ValidateRoot(root.RootPath);var path=Path.GetFullPath(Path.Combine(folder,relative));if(!Under(path,folder))throw new InvalidDataException("Media is outside its library.");
  var current=folder;foreach(var part in relative.Split(['\\','/'],StringSplitOptions.RemoveEmptyEntries)){current=Path.Combine(current,part);if((File.GetAttributes(current)&FileAttributes.ReparsePoint)!=0)throw new IOException("Linked files are not shared.");}
  return path;
 }
 public static FileStream Open(PcLibraryDefinition root,PcLibraryItem item)
 {
  if(!root.Enabled||item.IsFolder||item.LibraryId!=root.Id)throw new FileNotFoundException("This media item is unavailable.");var path=Candidate(root,item.RelativePath);
  var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read,131072,FileOptions.Asynchronous|FileOptions.SequentialScan);
  try
  {
   using var directory=CreateFile(Path.GetFullPath(root.RootPath),0,7,IntPtr.Zero,3,0x02000000,IntPtr.Zero);if(directory.IsInvalid)throw new IOException("The media folder could not be opened.");
   if(!Under(RealPath(stream.SafeFileHandle),RealPath(directory)))throw new IOException("Media moved outside its library.");return stream;
  }
  catch{stream.Dispose();throw;}
 }
 static bool Under(string file,string root)=>file.StartsWith(root.TrimEnd('\\','/')+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase);
 static string RealPath(SafeFileHandle handle)
 {
  var value=new StringBuilder(32768);uint count=GetFinalPathNameByHandle(handle,value,(uint)value.Capacity,0);if(count==0||count>=value.Capacity)throw new IOException("The media location could not be verified.");var path=value.ToString();
  if(path.StartsWith("\\\\?\\UNC\\",StringComparison.OrdinalIgnoreCase))return "\\\\"+path[8..];return path.StartsWith("\\\\?\\",StringComparison.Ordinal)?path[4..]:path;
 }
}
