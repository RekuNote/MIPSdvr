using System.Diagnostics;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;

namespace MIPSdvrMedia;

public sealed record DebianDownloadProgress(long Received,long? Total,string Stage);

/// <summary>Download the selected Debian release and verify its published SHA-256 before use.</summary>
public sealed class DebianIsoDownloader : IDisposable
{
    public const string FileName="debian-live-13.8.0-amd64-lxde.iso";
    public static readonly Uri ImageUri=new("https://chuangtzu.ftp.acc.umu.se/debian-cd/current-live/amd64/iso-hybrid/"+FileName);
    public static readonly Uri ChecksumsUri=new(ImageUri,"SHA256SUMS");
    const int MaximumChecksumBytes=65536;
    readonly HttpClient http;
    readonly long minimumBytes,maximumBytes,reserveBytes;
    readonly Func<string,long> availableSpace;

    public DebianIsoDownloader():this(new SocketsHttpHandler{AllowAutoRedirect=false,ConnectTimeout=TimeSpan.FromSeconds(20)},
        512L*1024*1024,8L*1024*1024*1024,256L*1024*1024,FreeSpace){}

    internal DebianIsoDownloader(HttpMessageHandler handler,long minimumBytes,long maximumBytes,long reserveBytes,Func<string,long> availableSpace)
    {
        if(minimumBytes<1||maximumBytes<minimumBytes||reserveBytes<0)throw new ArgumentOutOfRangeException(nameof(minimumBytes));
        this.minimumBytes=minimumBytes;this.maximumBytes=maximumBytes;this.reserveBytes=reserveBytes;this.availableSpace=availableSpace;
        http=new HttpClient(handler){Timeout=Timeout.InfiniteTimeSpan};
        http.DefaultRequestHeaders.UserAgent.ParseAdd("MIPSdvr-Media-Creation-Tool/0.1.5");
    }

    static long FreeSpace(string path)=>new DriveInfo(Path.GetPathRoot(path)!).AvailableFreeSpace;

    async Task<HttpResponseMessage> Open(Uri original,CancellationToken token)
    {
        var current=original;
        for(int redirect=0;redirect<=4;redirect++)
        {
            using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(TimeSpan.FromSeconds(30));
            using var request=new HttpRequestMessage(HttpMethod.Get,current);
            var response=await http.SendAsync(request,HttpCompletionOption.ResponseHeadersRead,deadline.Token).ConfigureAwait(false);
            if(response.StatusCode is HttpStatusCode.MovedPermanently or HttpStatusCode.Redirect or HttpStatusCode.SeeOther or HttpStatusCode.TemporaryRedirect or HttpStatusCode.PermanentRedirect)
            {
                var location=response.Headers.Location;response.Dispose();
                if(location is null)throw new InvalidDataException("The Debian mirror returned an invalid redirect.");
                var next=new Uri(current,location);
                if(redirect==4||next.Scheme!=Uri.UriSchemeHttps||next.Host!=original.Host||next.Port!=original.Port||
                   next.AbsolutePath!=original.AbsolutePath||next.UserInfo.Length!=0||next.Query.Length!=0||next.Fragment.Length!=0)
                    throw new InvalidDataException("The Debian mirror redirected outside the trusted download location. Choose a local ISO instead.");
                current=next;continue;
            }
            if(!response.IsSuccessStatusCode)
            {
                int status=(int)response.StatusCode;response.Dispose();
                throw new HttpRequestException(status==404?
                    "This Debian release is no longer available at the mirror. Choose a local Debian Live LXDE amd64 ISO instead.":
                    $"The Debian mirror returned HTTP {status}. Try again later or choose a local ISO.");
            }
            return response;
        }
        throw new InvalidDataException("The Debian mirror returned too many redirects.");
    }

    internal static byte[] ParseChecksum(string text)
    {
        string? match=null;
        foreach(var raw in text.Split('\n'))
        {
            var line=raw.TrimEnd('\r');
            if(line.Length<67)continue;
            var name=line[64..].TrimStart(' ','\t');if(name.StartsWith('*'))name=name[1..];
            if(!name.Equals(FileName,StringComparison.Ordinal))continue;
            if(match is not null||!line.AsSpan(0,64).ToArray().All(Uri.IsHexDigit)||line[64] is not(' ' or '\t'))
                throw new InvalidDataException("Debian's checksum list is ambiguous or invalid.");
            match=line[..64];
        }
        return match is null?throw new InvalidDataException("Debian's published checksum list does not include this ISO. Choose a local ISO or try again later."):
            Convert.FromHexString(match);
    }

    async Task<byte[]> Checksum(CancellationToken token)
    {
        using var response=await Open(ChecksumsUri,token).ConfigureAwait(false);
        if(response.Content.Headers.ContentLength>MaximumChecksumBytes)throw new InvalidDataException("Debian's checksum list is too large.");
        await using var input=await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
        using var output=new MemoryStream();var bytes=new byte[4096];
        while(true)
        {
            using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(TimeSpan.FromSeconds(30));
            int count=await input.ReadAsync(bytes,deadline.Token).ConfigureAwait(false);if(count==0)break;
            if(output.Length+count>MaximumChecksumBytes)throw new InvalidDataException("Debian's checksum list is too large.");
            output.Write(bytes,0,count);
        }
        return ParseChecksum(new UTF8Encoding(false,true).GetString(output.ToArray()));
    }

    void Space(string path,long needed)
    {
        if(availableSpace(path)<checked(needed+reserveBytes))
            throw new IOException("There is not enough free space to save the Debian ISO. Choose a drive with at least 4 GB free.");
    }

    public async Task<string> DownloadAsync(string destination,IProgress<DebianDownloadProgress>? progress,CancellationToken token)
    {
        string target=Path.GetFullPath(destination);
        if(!target.EndsWith(".iso",StringComparison.OrdinalIgnoreCase))throw new ArgumentException("Save the Debian image as an .iso file.",nameof(destination));
        string folder=Path.GetDirectoryName(target)!;
        if(!Directory.Exists(folder))throw new DirectoryNotFoundException("Choose an existing folder for the Debian ISO.");
        if(File.Exists(target)||Directory.Exists(target))throw new IOException("That file already exists. Use Choose to select it, or save the download under another name.");
        using var lifetime=CancellationTokenSource.CreateLinkedTokenSource(token);lifetime.CancelAfter(TimeSpan.FromHours(2));token=lifetime.Token;
        progress?.Report(new(0,null,"Checking Debian's published checksum…"));
        byte[] expected=await Checksum(token).ConfigureAwait(false);
        using var response=await Open(ImageUri,token).ConfigureAwait(false);
        long? total=response.Content.Headers.ContentLength;
        if(total is not null&&(total<minimumBytes||total>maximumBytes))throw new InvalidDataException("The Debian mirror returned an unexpected ISO size.");
        var mime=response.Content.Headers.ContentType?.MediaType;
        if(mime is "text/html" or "application/json" or "text/plain")throw new InvalidDataException("The Debian mirror did not return an ISO image.");
        Space(target,total??minimumBytes);
        string partial=Path.Combine(folder,".MIPSdvr-Debian-"+Guid.NewGuid().ToString("N")+".partial");bool owned=false;
        try
        {
            await using(var input=await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false))
            {
                await using var output=new FileStream(partial,FileMode.CreateNew,FileAccess.Write,FileShare.None,262144,FileOptions.Asynchronous|FileOptions.SequentialScan);
                owned=true;using var hash=IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
                long received=0,nextSpaceCheck=64L*1024*1024;var bytes=new byte[262144];var clock=Stopwatch.StartNew();long nextProgress=0;
                while(true)
                {
                    using var deadline=CancellationTokenSource.CreateLinkedTokenSource(token);deadline.CancelAfter(TimeSpan.FromSeconds(60));
                    int count=await input.ReadAsync(bytes,deadline.Token).ConfigureAwait(false);if(count==0)break;
                    if(received+count>maximumBytes||total is not null&&received+count>total)throw new InvalidDataException("The Debian download exceeded its expected size.");
                    await output.WriteAsync(bytes.AsMemory(0,count),token).ConfigureAwait(false);hash.AppendData(bytes,0,count);received+=count;
                    if(received>=nextSpaceCheck){Space(target,total is not null?total.Value-received:64L*1024*1024);nextSpaceCheck=received+64L*1024*1024;}
                    if(clock.ElapsedMilliseconds>=nextProgress){progress?.Report(new(received,total,"Downloading Debian…"));nextProgress=clock.ElapsedMilliseconds+200;}
                }
                if(received<minimumBytes||total is not null&&received!=total)throw new InvalidDataException("The Debian download ended before the complete ISO arrived.");
                progress?.Report(new(received,total,"Verifying Debian's SHA-256 checksum…"));
                if(!CryptographicOperations.FixedTimeEquals(expected,hash.GetHashAndReset()))
                    throw new InvalidDataException("The Debian ISO failed its published SHA-256 checksum. The incomplete download will not be used. Try again.");
                await output.FlushAsync(token).ConfigureAwait(false);output.Flush(true);
            }
            token.ThrowIfCancellationRequested();File.Move(partial,target,false);owned=false;
            progress?.Report(new(new FileInfo(target).Length,total,"Debian ISO verified and ready."));return target;
        }
        finally
        {
            if(owned)try{File.Delete(partial);}catch(IOException){}catch(UnauthorizedAccessException){}
        }
    }

    public void Dispose()=>http.Dispose();
}
