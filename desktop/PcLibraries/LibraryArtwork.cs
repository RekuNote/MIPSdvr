using System.Security.Cryptography;
using System.Windows.Media.Imaging;

namespace MIPSdvr.Desktop;

public sealed class LibraryArtwork(PcLibraryManager libraries)
{
 public async Task<string> StoreAsync(byte[] input,CancellationToken token)
 {
  if(input.Length>12*1024*1024)throw new InvalidDataException("Artwork is too large.");var bytes=await Task.Run(()=>Jpeg(input),token);var hash=Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();var path=libraries.Persistence.ArtPath(hash);Directory.CreateDirectory(Path.GetDirectoryName(path)!);if(!File.Exists(path)){var temporary=path+"."+Guid.NewGuid().ToString("N")+".new";try{await File.WriteAllBytesAsync(temporary,bytes,token);File.Move(temporary,path,true);}finally{if(File.Exists(temporary))File.Delete(temporary);}}return hash;
 }
 public async Task<byte[]> GetAsync(PcLibraryItem item,CancellationToken token)
 {
  // Even cached covers are authorized against the currently enabled root/item.
  var current=libraries.Resolve(item.Id);if(current.Item.ArtHash.Length>0){var path=libraries.Persistence.ArtPath(current.Item.ArtHash);if(File.Exists(path)&&new FileInfo(path).Length<=12*1024*1024)return await File.ReadAllBytesAsync(path,token);}
  if(item.Type!="Photo")throw new FileNotFoundException("No artwork is available.");using var file=SafeLibraryFiles.Open(current.Library,current.Item);if(file.Length>64L*1024*1024)throw new InvalidDataException("This photo is too large to preview.");using var output=new MemoryStream();await file.CopyToAsync(output,token);return await Task.Run(()=>Jpeg(output.ToArray()),token);
 }
 static byte[] Jpeg(byte[] input)
 {
  using var source=new MemoryStream(input);var image=new BitmapImage();image.BeginInit();image.StreamSource=source;image.DecodePixelWidth=1280;image.CacheOption=BitmapCacheOption.OnLoad;image.EndInit();image.Freeze();var encoder=new JpegBitmapEncoder{QualityLevel=85};encoder.Frames.Add(BitmapFrame.Create(image));using var result=new MemoryStream();encoder.Save(result);if(result.Length>12*1024*1024)throw new InvalidDataException("The preview is too large.");return result.ToArray();
 }
}
