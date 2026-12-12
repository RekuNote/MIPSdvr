using System.Buffers.Binary;
using System.IO;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace MIPSdvrMedia;

/// <summary>Fill reserved Win32 icon slots without moving the .NET bundle.</summary>
internal static class DesktopExecutableIcon
{
 sealed record Resource(int Type,int Id,int Language,int Entry,int Offset,int Size);
 public static void Apply(string executable,byte[] logoPng)
 {
  var bytes=File.ReadAllBytes(executable);
  void Range(int offset,int size){if(offset<0||size<0||offset>bytes.Length-size)throw new InvalidDataException("Invalid Desktop icon resource.");}
  ushort U16(int offset){Range(offset,2);return BinaryPrimitives.ReadUInt16LittleEndian(bytes.AsSpan(offset,2));}
  uint U32(int offset){Range(offset,4);return BinaryPrimitives.ReadUInt32LittleEndian(bytes.AsSpan(offset,4));}
  void Set16(int offset,ushort value){Range(offset,2);BinaryPrimitives.WriteUInt16LittleEndian(bytes.AsSpan(offset,2),value);}
  void Set32(int offset,uint value){Range(offset,4);BinaryPrimitives.WriteUInt32LittleEndian(bytes.AsSpan(offset,4),value);}
  if(U16(0)!=0x5A4D)throw new InvalidDataException("Invalid Desktop executable.");
  int pe=checked((int)U32(60)),optional=pe+24;
  if(U32(pe)!=0x4550)throw new InvalidDataException("Invalid Desktop PE header.");
  int count=U16(pe+6),section=optional+U16(pe+20),magic=U16(optional);
  int directories=optional+(magic==0x20B?112:magic==0x10B?96:throw new InvalidDataException("Invalid Desktop PE format."));
  int Offset(uint rva)
  {
   for(int i=0;i<count;i++)
   {
    int at=section+i*40;uint start=U32(at+12),size=U32(at+16),raw=U32(at+20);
    if(rva>=start&&rva-start<size){int result=checked((int)(raw+rva-start));Range(result,1);return result;}
   }
   throw new InvalidDataException("Desktop icon address is outside the executable.");
  }
  int root=Offset(U32(directories+16));var resources=new List<Resource>();
  void Walk(int at,List<int> path)
  {
   if(path.Count>3)throw new InvalidDataException("Invalid Desktop resource depth.");
   int entries=U16(at+12)+U16(at+14);
   if(entries>4096)throw new InvalidDataException("Too many Desktop resources.");
   for(int i=0;i<entries;i++)
   {
    uint name=U32(at+16+i*8),target=U32(at+20+i*8);if((name&0x80000000)!=0)continue;
    var next=new List<int>(path){checked((int)name)};
    if((target&0x80000000)!=0)Walk(checked(root+(int)(target&0x7FFFFFFF)),next);
    else if(next.Count==3)
    {
     int entry=checked(root+(int)target),offset=Offset(U32(entry)),size=checked((int)U32(entry+4));Range(offset,size);
     resources.Add(new(next[0],next[1],next[2],entry,offset,size));
    }
   }
  }
  Walk(root,new());
  var groups=resources.Where(r=>r.Type==14).ToArray();
  if(groups.Length==0)throw new InvalidDataException("The Desktop template has no reserved icon slots. Rebuild its generator bundle.");
  using var png=new MemoryStream(logoPng);
  var logo=BitmapDecoder.Create(png,BitmapCreateOptions.PreservePixelFormat,BitmapCacheOption.OnLoad).Frames[0];
  var rendered=new Dictionary<int,byte[]>();int changed=0;
  foreach(var group in groups)
  {
   int images=U16(group.Offset+4);if(U16(group.Offset)!=0||U16(group.Offset+2)!=1||images is <1 or >32||6+images*14>group.Size)throw new InvalidDataException("Invalid Desktop icon group.");
   for(int i=0;i<images;i++)
   {
    int row=group.Offset+6+i*14,width=bytes[row]==0?256:bytes[row],height=bytes[row+1]==0?256:bytes[row+1],id=U16(row+12);
    if(width!=height||width is <16 or >256)throw new InvalidDataException("Unsupported Desktop icon dimensions.");
    var slot=resources.FirstOrDefault(r=>r.Type==3&&r.Id==id&&r.Language==group.Language)??throw new InvalidDataException("Missing Desktop icon slot.");
    if(!rendered.TryGetValue(width,out var image))
    {
     var drawing=new DrawingVisual();double scale=(width-4.0)/Math.Max(logo.PixelWidth,logo.PixelHeight),w=logo.PixelWidth*scale,h=logo.PixelHeight*scale;
     using(var context=drawing.RenderOpen())
     {
      context.PushOpacityMask(new ImageBrush(logo){Stretch=Stretch.Fill});
      context.DrawRectangle(Brushes.White,null,new Rect((width-w)/2,(height-h)/2,w,h));context.Pop();
     }
     var bitmap=new RenderTargetBitmap(width,height,96,96,PixelFormats.Pbgra32);bitmap.Render(drawing);
     var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bitmap));using var output=new MemoryStream();encoder.Save(output);rendered[width]=image=output.ToArray();
    }
    if(image.Length>slot.Size)throw new InvalidDataException("The supplied logo exceeds its reserved Desktop icon slot.");
    Array.Clear(bytes,slot.Offset,slot.Size);image.CopyTo(bytes,slot.Offset);Set32(slot.Entry+4,(uint)image.Length);
    bytes[row+2]=0;Set16(row+4,1);Set16(row+6,32);Set32(row+8,(uint)image.Length);changed++;
   }
  }
  if(changed<4)throw new InvalidDataException("Desktop icon resolutions are incomplete.");
  // All resource positions and the complete single-file bundle stay fixed.
  File.WriteAllBytes(executable,bytes);
 }
}
