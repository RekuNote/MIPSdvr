using System.Buffers.Binary;
using System.Text;

namespace MIPSdvr.Desktop;

public sealed record MusicTags(string Title="",string Artist="",string Album="",double Duration=0);
public static class LocalMusicTags
{
 // Read only bounded, standard local tag blocks. No online account or codec package.
 public static MusicTags Read(Stream input,string extension)
 {
  try{return extension.ToLowerInvariant() switch{".mp3"=>Id3(input),".flac"=>Flac(input),".wav"=>Wave(input),_=>new()};}catch(Exception error)when(error is InvalidDataException or IOException or ArgumentException or DecoderFallbackException){return new();}
 }
 static byte[] Bytes(Stream stream,int count){var data=new byte[count];stream.ReadExactly(data);return data;}
 static int Big(ReadOnlySpan<byte> data)=>BinaryPrimitives.ReadInt32BigEndian(data);
 static string Text(byte[] data)
 {
  if(data.Length<2)return "";var encoding=data[0] switch{0=>Encoding.Latin1,1=>Encoding.Unicode,2=>Encoding.BigEndianUnicode,_=>Encoding.UTF8};int start=1;
  if(data[0]==1&&data.Length>3){if(data[1]==0xfe&&data[2]==0xff)encoding=Encoding.BigEndianUnicode;if(data[1] is 0xff or 0xfe)start=3;}
  return encoding.GetString(data,start,data.Length-start).Trim('\0',' ','\ufeff');
 }
 static MusicTags Id3(Stream stream)
 {
  if(stream.Length<10)return new();var header=Bytes(stream,10);if(Encoding.ASCII.GetString(header,0,3)!="ID3"||header[3] is not(3 or 4)||(header[5]&0xd0)!=0)return new();int length=0;foreach(byte value in header.AsSpan(6,4)){if(value>127)return new();length=(length<<7)|value;}if(length>1024*1024||length>stream.Length-10)return new();var bytes=Bytes(stream,length);var values=new Dictionary<string,string>();
  for(int at=0;at+10<=bytes.Length;){string kind=Encoding.ASCII.GetString(bytes,at,4);int size=header[3]==4?((bytes[at+4]&127)<<21)|((bytes[at+5]&127)<<14)|((bytes[at+6]&127)<<7)|(bytes[at+7]&127):Big(bytes.AsSpan(at+4,4));if(size<=0||size>bytes.Length-at-10)break;if(kind.StartsWith('T'))values[kind]=Text(bytes.AsSpan(at+10,size).ToArray());at+=10+size;}
  double.TryParse(values.GetValueOrDefault("TLEN"),out var milliseconds);return new(values.GetValueOrDefault("TIT2")??"",values.GetValueOrDefault("TPE1")??"",values.GetValueOrDefault("TALB")??"",Math.Max(0,milliseconds/1000));
 }
 static MusicTags Flac(Stream stream)
 {
  if(stream.Length<8||Encoding.ASCII.GetString(Bytes(stream,4))!="fLaC")return new();var tags=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);double duration=0;int total=4;
  for(int blocks=0;blocks<128;blocks++)
  {
   var header=Bytes(stream,4);int length=(header[1]<<16)|(header[2]<<8)|header[3];total+=length+4;if(total>1024*1024||length>stream.Length-stream.Position)break;var data=Bytes(stream,length);int kind=header[0]&127;
   if(kind==0&&data.Length>=18){ulong packed=BinaryPrimitives.ReadUInt64BigEndian(data.AsSpan(10,8));long samples=(long)(packed&0xfffffffff);long rate=(long)(packed>>44);if(rate>0)duration=samples/(double)rate;}
   if(kind==4&&data.Length>=8)
   {
    int at=0;int Take(){if(at+4>data.Length)throw new InvalidDataException();int n=BinaryPrimitives.ReadInt32LittleEndian(data.AsSpan(at,4));at+=4;return n;}int vendor=Take();if(vendor<0||vendor>data.Length-at)break;at+=vendor;int count=Take();if(count<0||count>4096)break;
    for(int n=0;n<count;n++){int size=Take();if(size<0||size>data.Length-at)break;var value=Encoding.UTF8.GetString(data,at,size).Split('=',2);at+=size;if(value.Length==2)tags[value[0]]=value[1];}
   }
   if((header[0]&128)!=0)break;
  }
  return new(tags.GetValueOrDefault("TITLE")??"",tags.GetValueOrDefault("ARTIST")??"",tags.GetValueOrDefault("ALBUM")??"",duration);
 }
 static MusicTags Wave(Stream stream)
 {
  if(stream.Length<12)return new();var header=Bytes(stream,12);if(Encoding.ASCII.GetString(header,0,4)!="RIFF"||Encoding.ASCII.GetString(header,8,4)!="WAVE")return new();uint rate=0;
  for(int n=0;n<128&&stream.Position+8<=stream.Length;n++){var chunk=Bytes(stream,8);uint size=BinaryPrimitives.ReadUInt32LittleEndian(chunk.AsSpan(4));if(size>stream.Length-stream.Position)break;string kind=Encoding.ASCII.GetString(chunk,0,4);if(kind=="fmt "&&size>=16){var format=Bytes(stream,16);rate=BinaryPrimitives.ReadUInt32LittleEndian(format.AsSpan(8));stream.Seek(size-16+(size&1),SeekOrigin.Current);}else if(kind=="data")return new(Duration:rate>0?size/(double)rate:0);else stream.Seek(size+(size&1),SeekOrigin.Current);}return new();
 }
}
