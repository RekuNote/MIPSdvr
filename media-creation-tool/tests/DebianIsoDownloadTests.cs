using System.Net;
using System.Security.Cryptography;
using System.Text;
using MIPSdvrMedia;

static class Program
{
    static int checks;
    static readonly byte[] Iso=Enumerable.Range(0,128).Select(n=>(byte)n).ToArray();
    static void Check(bool value,string label){if(!value)throw new Exception(label);Console.WriteLine("PASS "+label);checks++;}
    static async Task Reject<T>(Func<Task> action,string label)where T:Exception{try{await action();}catch(T){Check(true,label);return;}throw new Exception("Expected "+typeof(T).Name+": "+label);}
    static string Manifest(byte[]? image=null)=>Convert.ToHexString(SHA256.HashData(image??Iso)).ToLowerInvariant()+"  "+DebianIsoDownloader.FileName+"\n";
    static DebianIsoDownloader Downloader(HttpMessageHandler handler,Func<string,long>? space=null)=>new(handler,1,1024,16,space??(_=>1_000_000));
    static string Output(string folder,string name)=>Path.Combine(folder,name+".iso");
    static void Clean(string folder)=>Check(!Directory.EnumerateFiles(folder,"*.partial").Any(),"owned partial files are removed");
    static async Task Main()
    {
        string temporary=Path.Combine(Path.GetTempPath(),"MIPSdvr-Debian-tests-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(temporary);
        try
        {
            var handler=new Handler();string path=Output(temporary,"success");var stages=new List<DebianDownloadProgress>();
            using(var downloader=Downloader(handler))
            {
                string result=await downloader.DownloadAsync(path,new InlineProgress(value=>{stages.Add(value);if(value.Stage.StartsWith("Verifying"))Check(!File.Exists(path),"ISO remains unavailable until checksum passes");}),CancellationToken.None);
                Check(result==Path.GetFullPath(path)&&File.ReadAllBytes(path).SequenceEqual(Iso),"successful stream is saved byte-for-byte after checksum verification");
            }
            Check(handler.Paths.SequenceEqual(new[]{DebianIsoDownloader.ChecksumsUri,DebianIsoDownloader.ImageUri}),"checksum metadata is fetched before the exact requested ISO");
            Check(handler.NoCredentials,"download requests contain no pairing credentials or query tokens");
            Check(stages.Any(x=>x.Received==Iso.Length)&&stages[^1].Stage.Contains("verified"),"download progress reports bytes and final verified state");Clean(temporary);

            using(var downloader=Downloader(new Handler{Checksum=Manifest(new byte[]{9})}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"bad-checksum"),null,CancellationToken.None),"incorrect checksum rejects the ISO");
            Check(!File.Exists(Output(temporary,"bad-checksum")),"bad checksum is never exposed as a usable ISO");Clean(temporary);
            using(var downloader=Downloader(new Handler{Checksum="00  another.iso\n"}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"missing-hash"),null,CancellationToken.None),"missing exact release checksum is actionable");
            using(var downloader=Downloader(new Handler{Checksum=Manifest()+Manifest()}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"duplicate-hash"),null,CancellationToken.None),"duplicate release checksum is rejected");
            using(var downloader=Downloader(new Handler{Checksum=new string('z',64)+"  "+DebianIsoDownloader.FileName+"\n"}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"invalid-hash"),null,CancellationToken.None),"non-hexadecimal published checksum is rejected");
            using(var downloader=Downloader(new Handler{Checksum=new string('x',65537)}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"large-list"),null,CancellationToken.None),"oversized checksum manifest is bounded");
            using(var downloader=Downloader(new Handler()))await Reject<ArgumentException>(()=>downloader.DownloadAsync(Path.Combine(temporary,"wrong.vhd"),null,CancellationToken.None),"the download cannot be saved over a VHD path");
            using(var downloader=Downloader(new Handler()))await Reject<DirectoryNotFoundException>(()=>downloader.DownloadAsync(Output(Path.Combine(temporary,"missing"),"image"),null,CancellationToken.None),"the download requires a chosen existing folder");

            var existing=Output(temporary,"existing");File.WriteAllText(existing,"keep existing ISO");handler=new Handler();
            using(var downloader=Downloader(handler))await Reject<IOException>(()=>downloader.DownloadAsync(existing,null,CancellationToken.None),"existing destination is never overwritten");
            Check(File.ReadAllText(existing)=="keep existing ISO"&&handler.Paths.Count==0,"existing file is preserved without starting any download");
            string raced=Output(temporary,"raced");
            using(var downloader=Downloader(new Handler()))await Reject<IOException>(()=>downloader.DownloadAsync(raced,new InlineProgress(value=>{if(value.Stage.StartsWith("Verifying"))File.WriteAllText(raced,"another writer");}),CancellationToken.None),"destination created during download is preserved");
            Check(File.ReadAllText(raced)=="another writer","atomic completion does not replace another writer's file");Clean(temporary);

            using(var downloader=Downloader(new Handler(),_=>10))await Reject<IOException>(()=>downloader.DownloadAsync(Output(temporary,"no-space"),null,CancellationToken.None),"insufficient disk space is rejected before creating the partial");Clean(temporary);
            using(var downloader=Downloader(new Handler{Length=1025}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"too-large"),null,CancellationToken.None),"oversized Content-Length is rejected before streaming");
            using(var downloader=Downloader(new Handler{Length=Iso.Length+1}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"truncated"),null,CancellationToken.None),"truncated ISO is rejected");Clean(temporary);
            using(var downloader=Downloader(new Handler{Length=10}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"overrun"),null,CancellationToken.None),"stream cannot exceed its advertised length");Clean(temporary);
            using(var downloader=Downloader(new Handler{Mime="text/html"}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"html"),null,CancellationToken.None),"HTML error document is not accepted as an ISO");
            using(var downloader=Downloader(new Handler{Status=HttpStatusCode.NotFound}))await Reject<HttpRequestException>(()=>downloader.DownloadAsync(Output(temporary,"missing-release"),null,CancellationToken.None),"retired current-live release reports a useful error");
            using(var downloader=Downloader(new Handler{Redirect=new Uri("https://example.invalid/iso")}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"redirect-host"),null,CancellationToken.None),"redirect to another host is not followed");
            using(var downloader=Downloader(new Handler{Redirect=new Uri("http://chuangtzu.ftp.acc.umu.se/debian-cd/current-live/amd64/iso-hybrid/SHA256SUMS")}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"redirect-http"),null,CancellationToken.None),"HTTPS downgrade is not followed");
            using(var downloader=Downloader(new Handler{Redirect=new Uri(DebianIsoDownloader.ChecksumsUri,"../SHA256SUMS")}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"redirect-path"),null,CancellationToken.None),"redirect cannot silently substitute another release path");
            using(var downloader=Downloader(new Handler{Redirect=DebianIsoDownloader.ChecksumsUri}))await Reject<InvalidDataException>(()=>downloader.DownloadAsync(Output(temporary,"redirect-loop"),null,CancellationToken.None),"trusted redirect loops are bounded");

            using(var cancel=new CancellationTokenSource())
            {
                handler=new Handler{OnIsoRead=()=>cancel.Cancel()};
                using(var downloader=Downloader(handler))await Reject<OperationCanceledException>(()=>downloader.DownloadAsync(Output(temporary,"cancelled"),null,cancel.Token),"cancel interrupts active ISO streaming");
            }
            Check(!File.Exists(Output(temporary,"cancelled")),"cancelled ISO is never selected or exposed");Clean(temporary);
            using(var downloader=Downloader(new Handler{ThrowOnRead=true}))await Reject<IOException>(()=>downloader.DownloadAsync(Output(temporary,"connection"),null,CancellationToken.None),"broken stream fails without retaining the owned partial");Clean(temporary);

            Console.WriteLine($"{checks} Debian download checks passed. No network, full ISO or USB writes were used.");
        }
        finally
        {
            string root=Path.GetFullPath(Path.GetTempPath()).TrimEnd(Path.DirectorySeparatorChar)+Path.DirectorySeparatorChar;
            string resolved=Path.GetFullPath(temporary);
            if(!resolved.StartsWith(root,StringComparison.OrdinalIgnoreCase)||!Path.GetFileName(resolved).StartsWith("MIPSdvr-Debian-tests-",StringComparison.Ordinal))
                throw new IOException("Fixture cleanup escaped its private temporary folder.");
            Directory.Delete(resolved,true);
        }
    }

    sealed class InlineProgress(Action<DebianDownloadProgress> action):IProgress<DebianDownloadProgress>{public void Report(DebianDownloadProgress value)=>action(value);}
    sealed class Handler:HttpMessageHandler
    {
        public List<Uri> Paths=[];public bool NoCredentials=true;public string? Checksum;public long? Length;public string Mime="application/x-iso9660-image";public HttpStatusCode Status=HttpStatusCode.OK;public Uri? Redirect;public Action? OnIsoRead;public bool ThrowOnRead;
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,CancellationToken token)
        {
            token.ThrowIfCancellationRequested();Paths.Add(request.RequestUri!);NoCredentials&=request.Headers.Authorization is null&&request.RequestUri!.Query.Length==0;
            if(Redirect is not null){var response=new HttpResponseMessage(HttpStatusCode.Redirect);response.Headers.Location=Redirect;return Task.FromResult(response);}
            if(Status!=HttpStatusCode.OK)return Task.FromResult(new HttpResponseMessage(Status));
            HttpContent content;
            if(request.RequestUri==DebianIsoDownloader.ChecksumsUri)content=new StringContent(Checksum??Manifest(),Encoding.UTF8);
            else if(request.RequestUri==DebianIsoDownloader.ImageUri)
            {
                content=new StreamContent(new Input(Iso,OnIsoRead,ThrowOnRead));content.Headers.ContentLength=Length??Iso.Length;
                content.Headers.ContentType=new(Mime);
            }
            else throw new Exception("Unexpected fixture URL");
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK){Content=content});
        }
    }
    sealed class Input(byte[] value,Action? read,bool broken):MemoryStream(value)
    {
        public override ValueTask<int> ReadAsync(Memory<byte> buffer,CancellationToken token=default)
        {
            if(broken)throw new IOException("Fixture connection ended");
            var result=base.ReadAsync(buffer[..Math.Min(buffer.Length,17)],token);read?.Invoke();return result;
        }
    }
}
