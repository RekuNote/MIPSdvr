using Microsoft.Win32;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Threading;
using System.Windows.Controls;
namespace MIPSdvrMedia;
public record UsbTarget(int DiskNumber, int PartitionNumber, string UniqueId, string Serial, string Model, long Size, string Letter, string VolumeId)
{
    public string Display => PartitionNumber > 0 ? $"{Letter}:  ·  {Model} / partition {PartitionNumber}  ·  {Size / 1073741824.0:F1} GB" : $"Disk {DiskNumber}  ·  {Model}  ·  {Size / 1073741824.0:F1} GB";
}
public partial class MainWindow : Window
{
    bool partitionMode;
    string? iso;
    readonly string image;
    readonly VhdSelection selectedImage;
    internal string SelectedImagePath => image;
    bool busy, refreshing, closeAfterDownload;
    CancellationTokenSource? isoDownload;
    public MainWindow(bool allowPartition, VhdSelection selectedImage, bool enumerateUsb = true)
    {
        selectedImage.RequireCurrentSource(); this.selectedImage = selectedImage; image = selectedImage.Path;
        InitializeComponent(); partitionMode = allowPartition;
        ImageLabel.Text = "Selected at startup: " + Path.GetFileName(image);
        DesktopImageLabel.Text = ImageLabel.Text;
        ImageLabel.ToolTip = image; DesktopImageLabel.ToolTip = image;
        PartitionTargetOption.IsChecked = allowPartition;
        SetTargetMode();
        PartitionTargetOption.Checked += ChangePartitionMode;
        PartitionTargetOption.Unchecked += ChangePartitionMode;
        if (enumerateUsb)
        {
            Loaded += async (_, _) => { await RefreshTargets(); };
            Activated += async (_, _) => { if(!busy && !refreshing) await RefreshTargets(); };
        }
        Closing += (_, e) => {
            if(isoDownload is not null){e.Cancel=true;closeAfterDownload=true;isoDownload.Cancel();Status.Text="Cancelling the Debian download…";}
            else if (busy) { e.Cancel = true; MessageBox.Show(this, "Wait for the current task to finish before closing."); }
        };
    }
    void PickIso(object sender, RoutedEventArgs e) { if(busy)return;var d = new OpenFileDialog { Filter = "Debian Live LXDE ISO|*.iso", Title = "Choose Debian Live LXDE amd64 ISO" }; if (d.ShowDialog(this) == true) { iso = d.FileName; IsoLabel.Text = Path.GetFileName(iso);IsoLabel.ToolTip=iso; UpdateReady(); } }
    async void DownloadIso(object sender,RoutedEventArgs e)
    {
        if(isoDownload is not null){isoDownload.Cancel();DownloadIsoButton.IsEnabled=false;Status.Text="Cancelling the Debian download…";return;}
        if(busy||refreshing)return;
        busy=true;UpdateReady();
        var downloads=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),"Downloads");
        var dialog=new SaveFileDialog{Title="Save Debian Live LXDE ISO",Filter="Debian ISO image|*.iso",FileName=DebianIsoDownloader.FileName,
            AddExtension=true,DefaultExt=".iso",OverwritePrompt=false,InitialDirectory=Directory.Exists(downloads)?downloads:Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments)};
        if(dialog.ShowDialog(this)!=true){busy=false;UpdateReady();return;}
        using var cancellation=new CancellationTokenSource();isoDownload=cancellation;
        DownloadIsoButton.Content="Cancel";Progress.Visibility=Visibility.Visible;Progress.IsIndeterminate=true;Status.ToolTip=null;UpdateReady();
        try
        {
            using var downloader=new DebianIsoDownloader();
            var progress=new Progress<DebianDownloadProgress>(value=>{
                if(!ReferenceEquals(isoDownload,cancellation))return;
                Progress.IsIndeterminate=!value.Total.HasValue;
                if(value.Total is >0)Progress.Value=Math.Clamp(value.Received*100d/value.Total.Value,0,100);
                Status.Text=value.Stage+(value.Received>0?value.Total is >0?$" {value.Received/1073741824d:0.00} / {value.Total.Value/1073741824d:0.00} GB":$" {value.Received/1073741824d:0.00} GB":"");
            });
            iso=await downloader.DownloadAsync(dialog.FileName,progress,cancellation.Token);
            IsoLabel.Text=Path.GetFileName(iso);IsoLabel.ToolTip=iso;Status.Text="Debian ISO downloaded, checksum verified and selected.";
        }
        catch(OperationCanceledException){Status.Text=cancellation.IsCancellationRequested?"Debian download cancelled. You can choose a local ISO or download again.":"The Debian download timed out. Try again or choose a local ISO.";}
        catch(Exception error){Status.Text="Debian download failed: "+error.Message;Status.ToolTip=error.Message;}
        finally
        {
            isoDownload=null;busy=false;DownloadIsoButton.Content="Download";Progress.Visibility=Visibility.Collapsed;UpdateReady();
            if(closeAfterDownload)Close();
        }
    }
    void TargetChanged(object sender, System.Windows.Controls.SelectionChangedEventArgs e) => UpdateReady();
    void UpdateReady() {
        if (CreateButton != null) CreateButton.IsEnabled = !busy && !refreshing && File.Exists(iso) && File.Exists(image) && Targets.SelectedItem is UsbTarget && EmbeddedFiles.Available;
        if (PartitionTargetOption != null) PartitionTargetOption.IsEnabled = !busy && !refreshing;
        if (DesktopButton != null) DesktopButton.IsEnabled = !busy && File.Exists(image) && DesktopGenerator.Available;
        if(PickIsoButton!=null)PickIsoButton.IsEnabled=!busy&&!refreshing;
        if(DownloadIsoButton!=null)DownloadIsoButton.IsEnabled=isoDownload is not null||!busy&&!refreshing;
        if(Targets!=null)Targets.IsEnabled=!busy&&!refreshing;
        foreach(var item in new[]{CreateNav,DesktopNav,AboutNav,RequirementsNav,OptionsNav,HelpNav})if(item!=null)item.IsEnabled=isoDownload is null;
    }
    void SetTargetMode() {
        ModeHint.Text = partitionMode ? "Partition mode · use an empty FAT32 partition or replace a recognized Linux installer." : "Creates a UEFI installer. All data on the selected USB drive will be erased.";
        TargetCaption.Text = partitionMode ? "Partition" : "USB Drive";
        Targets.Tag = partitionMode ? "Select installer partition..." : "Select USB drive...";
    }
    async void ChangePartitionMode(object sender, RoutedEventArgs e) {
        if (busy || refreshing) { PartitionTargetOption.IsChecked = partitionMode; return; }
        partitionMode = PartitionTargetOption.IsChecked == true;
        Targets.SelectedItem = null; Targets.ItemsSource = null;
        SetTargetMode(); UpdateReady(); await RefreshTargets();
    }
    static string PsQuote(string s) => "'" + s.Replace("'", "''") + "'";
    static async Task<string> ReadPowerShell(string code)
    {
        code = "$ProgressPreference='SilentlyContinue'; " + code;
        var p = Process.Start(new ProcessStartInfo("powershell.exe") { Arguments = "-NoProfile -NonInteractive -EncodedCommand " + Convert.ToBase64String(Encoding.Unicode.GetBytes(code)), UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true })!;
        var output = p.StandardOutput.ReadToEndAsync(); var error = p.StandardError.ReadToEndAsync(); await p.WaitForExitAsync(); var text = await output; if (p.ExitCode != 0) throw new Exception(await error); return text;
    }
    async Task RefreshTargets()
    {
        if(refreshing||busy) return;
        refreshing = true;
        UpdateReady();
        var previous = Targets.SelectedItem as UsbTarget;
        try
        {
            var code = "$ErrorActionPreference='Stop'; $out=@(); foreach($d in @(Get-Disk | Where-Object {$_.BusType -eq 'USB' -and -not $_.IsBoot -and -not $_.IsSystem -and -not $_.IsOffline -and -not $_.IsReadOnly})) {" +
                (partitionMode ? "foreach($p in @(Get-Partition -DiskNumber $d.Number | Where-Object {$_.DriveLetter -and -not $_.IsBoot -and -not $_.IsSystem})) {try{$v=[IO.DriveInfo]::new([string]$p.DriveLetter+':\\'); if($v.IsReady -and $v.DriveFormat -eq 'FAT32' -and $v.VolumeLabel -ne 'HomeworkForProbation') {$out+=[pscustomobject]@{DiskNumber=[int]$d.Number;PartitionNumber=[int]$p.PartitionNumber;UniqueId=[string]$d.UniqueId;Serial=[string]$d.SerialNumber;Model=[string]$d.FriendlyName;Size=[long]$p.Size;Letter=[string]$p.DriveLetter;VolumeId=[string]$p.Guid}}}catch{}}" : "$protected=$false;foreach($p in @(Get-Partition -DiskNumber $d.Number)){if($p.DriveLetter){try{if(([IO.DriveInfo]::new([string]$p.DriveLetter+':\\')).VolumeLabel -eq 'HomeworkForProbation'){$protected=$true}}catch{}}};if(-not $protected){$out+=[pscustomobject]@{DiskNumber=[int]$d.Number;PartitionNumber=0;UniqueId=[string]$d.UniqueId;Serial=[string]$d.SerialNumber;Model=[string]$d.FriendlyName;Size=[long]$d.Size;Letter='';VolumeId=''}}") + "}; ConvertTo-Json -InputObject @($out) -Compress";
            var json = await ReadPowerShell(code); Targets.ItemsSource = JsonSerializer.Deserialize<UsbTarget[]>(json) ?? [];
            if(previous != null) Targets.SelectedItem = Targets.Items.Cast<UsbTarget>().FirstOrDefault(x => x.UniqueId == previous.UniqueId && x.PartitionNumber == previous.PartitionNumber && x.VolumeId == previous.VolumeId);
            Status.Text = Targets.Items.Count == 0 ? "No eligible USB target found. Connect a USB drive." : "Choose the Debian ISO and a USB destination.";
        }
        catch (Exception ex) { Status.Text = "Unable to read USB drives. Reconnect the drive and try again."; Status.ToolTip = ex.Message; }
        finally { refreshing = false; }
        UpdateReady();
    }
    async void CreateUsb(object sender, RoutedEventArgs e)
    {
        if (busy||refreshing||Targets.SelectedItem is not UsbTarget t || iso == null || image == null) return;
        try { selectedImage.RequireCurrentSource(); }
        catch (Exception error) { Status.Text = "The selected VHD is no longer available: " + error.Message; return; }
        var warning = partitionMode ? $"Create the installer in {t.Display}?\n\nAn existing Linux installer on this partition will be replaced. Other partitions will not be resized, formatted or written to." : $"ERASE ALL DATA on {t.Display}?\n\nEvery partition on this USB drive will be removed.\nSerial: {t.Serial}\n\nThis action cannot be undone.";
        if (MessageBox.Show(this, warning, "Confirm USB destination", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes) return;
        busy = true; UpdateReady(); Progress.Visibility = Visibility.Visible; Progress.IsIndeterminate = true;
        var work = Path.Combine(Path.GetTempPath(), "MIPSdvr-Media-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(work);
        string bundle;
        try { bundle = await EmbeddedFiles.EnsureAsync(new Progress<string>(m => Status.Text = m)); selectedImage.RequireCurrentSource(); }
        catch (Exception ex) { Status.Text = "Could not unpack the installer files: " + ex.Message; busy = false; Progress.Visibility = Visibility.Collapsed; UpdateReady(); return; }
        var jobPath = Path.Combine(work, "job.json"); var progressPath = Path.Combine(work, "progress.txt"); var resultPath = Path.Combine(work, "result.json");
        File.WriteAllText(jobPath, JsonSerializer.Serialize(new { Iso = iso, Image = image, PartitionMode = partitionMode, Target = t, Payload = Path.Combine(bundle, "payload"), Installer = Path.Combine(bundle, "installer"), Progress = progressPath, Result = resultPath }), new UTF8Encoding(false));
        var timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(600) }; timer.Tick += (_, _) => { try { if (File.Exists(progressPath)) Status.Text = File.ReadAllText(progressPath); } catch (IOException) { } }; timer.Start();
        try
        {
            var command = "& " + PsQuote(Path.Combine(bundle, "installer", "Create-Usb.ps1")) + " -JobFile " + PsQuote(jobPath);
            var p = Process.Start(new ProcessStartInfo("powershell.exe") { Arguments = "-NoProfile -ExecutionPolicy Bypass -EncodedCommand " + Convert.ToBase64String(Encoding.Unicode.GetBytes(command)), UseShellExecute = true, Verb = "runas", WindowStyle = ProcessWindowStyle.Hidden })!;
            await p.WaitForExitAsync();
            if (!File.Exists(resultPath)) throw new Exception("USB creation stopped before reporting a result. " + (File.Exists(progressPath) ? File.ReadAllText(progressPath) : ""));
            using var doc = JsonDocument.Parse(File.ReadAllText(resultPath)); var root = doc.RootElement;
            if (!root.GetProperty("Success").GetBoolean()) throw new Exception(root.GetProperty("Message").GetString());
            Status.Text = "Installer USB ready. Boot its UEFI entry on your device.";
            MessageBox.Show(this, Status.Text + "\n\nThe device will show the MIPSdvr installer. Installation still asks you to confirm its destination drive.", "USB ready");
        }
        catch (Exception ex) { Status.Text = "Creation failed: " + ex.Message; MessageBox.Show(this, ex.Message, "USB creation failed", MessageBoxButton.OK, MessageBoxImage.Error); }
        finally { timer.Stop(); busy = false; Progress.Visibility = Visibility.Collapsed; UpdateReady(); }
    }
    async void GenerateDesktop(object sender, RoutedEventArgs e)
    {
        if (busy || image is null) return;
        var dialog = new SaveFileDialog { Title = "Save OpenTiVo Desktop", Filter = "Windows application|*.exe", FileName = "OpenTiVo Desktop 0.2.3.exe", AddExtension = true, OverwritePrompt = true };
        if (dialog.ShowDialog(this) != true) return;
        busy = true; UpdateReady(); DesktopProgress.Visibility = Visibility.Visible; DesktopProgress.IsIndeterminate = true;
        try
        {
            var result = await DesktopGenerator.GenerateAsync(selectedImage, dialog.FileName, new Progress<string>(message => DesktopStatus.Text = message), replaceExisting: File.Exists(dialog.FileName));
            DesktopStatus.Text = "OpenTiVo Desktop is ready: " + result.OutputPath;
        }
        catch (Exception error) { DesktopStatus.Text = "Desktop creation failed: " + error.Message; }
        finally { busy = false; DesktopProgress.Visibility = Visibility.Collapsed; UpdateReady(); }
    }
    void SelectNav(Button selected) { foreach(var item in new[] {CreateNav,DesktopNav,AboutNav,RequirementsNav,OptionsNav,HelpNav}) item.Tag = item == selected ? "selected" : null; OptionsPanel.Visibility = Visibility.Collapsed; DesktopPanel.Visibility = Visibility.Collapsed; }
    void CreatePage(object sender, RoutedEventArgs e) { SelectNav(CreateNav); CreatePanel.Visibility = Visibility.Visible; InfoPanel.Visibility = Visibility.Collapsed; }
    void DesktopPage(object sender, RoutedEventArgs e) { SelectNav(DesktopNav); CreatePanel.Visibility = Visibility.Collapsed; InfoPanel.Visibility = Visibility.Collapsed; DesktopPanel.Visibility = Visibility.Visible; UpdateReady(); }
    void OptionsPage(object sender, RoutedEventArgs e) { SelectNav(OptionsNav); CreatePanel.Visibility = Visibility.Collapsed; InfoPanel.Visibility = Visibility.Collapsed; OptionsPanel.Visibility = Visibility.Visible; }
    void Info(string title, string body) { CreatePanel.Visibility = Visibility.Collapsed; InfoPanel.Visibility = Visibility.Visible; MetadataCredits.Visibility = Visibility.Collapsed; InfoTitle.Text = title; InfoBody.Text = body; }
    void AboutPage(object sender, RoutedEventArgs e) { SelectNav(AboutNav); Info("About MIPSdvr", "The original TiVo Premiere TE3 firmware, resources and navigation, running on Linux through a MIPS process translation layer.\n\nJellyfin supplies your On Demand library, DVR recordings, live channels and TV guide. Search can also find titles outside your libraries using your server's metadata provider.\n\nBuild details: payload/build.json."); MetadataCredits.Visibility = Visibility.Visible; }
    void RequirementsPage(object sender, RoutedEventArgs e) { SelectNav(RequirementsNav); Info("Requirements", "Windows 10 or 11, x64, with administrator access for writing USB media.\n\nDebian Live 13 LXDE amd64 ISO (Python 3.13) and the Premiere 20.7.4d.RC15 VHD.\n\nA USB drive of at least 8 GB, or a FAT32 installer partition with enough free space when partition mode is enabled.\n\nTarget: x86/64 UEFI computer, at least 8 GB RAM and 32 GB storage. Internet is required during installation to download Debian packages.\n\nA Jellyfin server for your library, channels and guide."); }
    void HelpPage(object sender, RoutedEventArgs e) { SelectNav(HelpNav); Info("Help", "Your Premiere VHD is selected when the tool starts. Choose the Debian Live ISO and USB destination. Confirm the displayed drive identity, then choose Create Installer USB.\n\nTo preserve other partitions, open Options and enable Use an existing USB partition. The --allow-partition-target startup flag still enables this option.\n\nPartition mode uses an empty FAT32 volume or replaces a recognized Linux installer. It never shrinks, repartitions or formats the USB drive. Some firmware only boots the first USB partition. Select its explicit UEFI entry.\n\nAfter installing, unplug and reconnect the USB when prompted, then restart. The installed account is tivo; set its password through your private installer configuration. MIPSdvr starts fullscreen automatically."); }
}
