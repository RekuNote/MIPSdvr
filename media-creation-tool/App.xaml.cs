using System.Windows;
namespace MIPSdvrMedia;
public partial class App : Application
{
    VhdSelection? selectedImage;

    protected override void OnExit(ExitEventArgs e)
    {
        selectedImage?.Dispose();
        base.OnExit(e);
    }

    protected override async void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        var desktop = Array.IndexOf(e.Args, "--generate-desktop");
        if (desktop >= 0)
        {
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            if (desktop + 2 >= e.Args.Length) { Shutdown(2); return; }
            string output = e.Args[desktop + 2];
            string report = desktop + 3 < e.Args.Length ? e.Args[desktop + 3] : output + ".report.json";
            // Reports are always new files and may never alias either input or output.
            // On invalid report arguments, exit without writing an error into that path.
            try
            {
                string sourcePath = DesktopGenerator.ResolveTargetPath(e.Args[desktop + 1]);
                string outputPath = DesktopGenerator.ResolveTargetPath(output);
                string reportPath = DesktopGenerator.ResolveTargetPath(report);
                if (System.IO.File.Exists(reportPath) || System.IO.Directory.Exists(reportPath) ||
                    reportPath.Equals(sourcePath, StringComparison.OrdinalIgnoreCase) ||
                    reportPath.Equals(outputPath, StringComparison.OrdinalIgnoreCase)) { Shutdown(2); return; }
                report = reportPath;
            }
            catch { Shutdown(2); return; }
            void Report(object value)
            {
                using var stream = new System.IO.FileStream(report, System.IO.FileMode.CreateNew, System.IO.FileAccess.Write, System.IO.FileShare.None);
                System.Text.Json.JsonSerializer.Serialize(stream, value, new System.Text.Json.JsonSerializerOptions { WriteIndented = true });
            }
            try
            {
                var result = await DesktopGenerator.GenerateAsync(e.Args[desktop + 1], output);
                Report(new { success = true, result });
                Shutdown(0);
            }
            catch (Exception error)
            {
                try { Report(new { success = false, error = error.Message }); } catch { }
                Shutdown(2);
            }
            return;
        }
        var export = Array.IndexOf(e.Args, "--export-update");
        if (export >= 0)
        {
            if (export + 1 >= e.Args.Length) { Shutdown(2); return; }
            try { EmbeddedFiles.ExportUpdate(e.Args[export + 1]); Shutdown(0); }
            catch (Exception ex)
            {
                try { System.IO.File.WriteAllText(e.Args[export + 1] + ".error.txt", ex.Message); } catch { }
                Shutdown(2);
            }
            return;
        }
        if (e.Args.Contains("--help")) { MessageBox.Show("MIPSdvr Media Creation Tool\n\nOptions → Use an existing USB partition\nSelect an empty FAT32 partition or replace a recognized Linux installer. Other partitions are preserved.\n\n--allow-partition-target\nPreselect partition mode at startup. It can also be changed in Options.\n\nWhole-drive mode erases the selected USB drive and initializes it for UEFI boot."); Shutdown(); return; }
        var verify = Array.IndexOf(e.Args, "--verify-bundle");
        if (verify >= 0)
        {
            // Diagnostic: stream the embedded installer/payload and check every
            // payload file against SHA256SUMS. Writes a report; never touches USB.
            var report = verify + 1 < e.Args.Length ? e.Args[verify + 1] : System.IO.Path.Combine(System.IO.Path.GetTempPath(), "MIPSdvr-bundle-check.txt");
            Shutdown(VerifyBundle(report)); return;
        }
        ShutdownMode = ShutdownMode.OnExplicitShutdown;
        var uiCheck = Array.IndexOf(e.Args, "--verify-vhd-ui");
        if (uiCheck >= 0)
        {
            if (uiCheck + 3 >= e.Args.Length) { Shutdown(2); return; }
            try
            {
                string source = DesktopGenerator.ResolveTargetPath(e.Args[uiCheck + 1]);
                string report = DesktopGenerator.ResolveTargetPath(e.Args[uiCheck + 2]);
                string picture = DesktopGenerator.ResolveTargetPath(e.Args[uiCheck + 3]);
                if (new[] { report, picture }.Any(path => System.IO.File.Exists(path) || System.IO.Directory.Exists(path)) ||
                    new[] { source, report, picture }.Distinct(StringComparer.OrdinalIgnoreCase).Count() != 3)
                    throw new System.IO.IOException("Choose distinct new diagnostic output files.");
                selectedImage = await VhdSelection.OpenAsync(source);
                MctStartup.ApplyLogo(Resources, selectedImage);
                var window = new MainWindow(false, selectedImage, enumerateUsb: false);
                var result = MctStartup.RenderCheck(window, selectedImage, picture);
                using var output = new System.IO.FileStream(report, System.IO.FileMode.CreateNew, System.IO.FileAccess.Write, System.IO.FileShare.None);
                System.Text.Json.JsonSerializer.Serialize(output, result, new System.Text.Json.JsonSerializerOptions { WriteIndented = true });
                window.Close(); Shutdown(0);
            }
            catch { Shutdown(2); }
            return;
        }
        var dialog = new Microsoft.Win32.OpenFileDialog
        {
            Title = "Select your Premiere VHD to open MIPSdvr",
            Filter = "TiVo Premiere image (*.vhd)|*.vhd", Multiselect = false, CheckFileExists = true
        };
        if (dialog.ShowDialog() != true) { Shutdown(0); return; }
        try
        {
            selectedImage = await VhdSelection.OpenAsync(dialog.FileName);
            MctStartup.ApplyLogo(Resources, selectedImage);
            var window = new MainWindow(e.Args.Contains("--allow-partition-target"), selectedImage);
            MainWindow = window; ShutdownMode = ShutdownMode.OnMainWindowClose; window.Show();
        }
        catch (Exception error)
        {
            MessageBox.Show("The Premiere image could not be opened.\n\n" + error.Message,
                "MIPSdvr startup", MessageBoxButton.OK, MessageBoxImage.Error);
            Shutdown(2);
        }
    }

    static int VerifyBundle(string report)
    {
        var lines = new List<string>();
        try
        {
            var assembly = System.Reflection.Assembly.GetExecutingAssembly();
            var resources = assembly.GetManifestResourceNames().ToDictionary(n => n.Replace('\\', '/'), n => n, StringComparer.Ordinal);
            bool Present(string folder, string name) => resources.ContainsKey("bundle/" + folder + "/" + name.Replace('\\', '/'));
            System.IO.Stream Payload(string name) => assembly.GetManifestResourceStream(resources["bundle/payload/" + name.Replace('\\', '/')])
                ?? throw new System.IO.InvalidDataException("Missing embedded payload: " + name);
            lines.Add("root embedded resources (streamed without extraction)");
            int ok = 0, bad = 0;
            using var checksums = new System.IO.StreamReader(Payload("SHA256SUMS"));
            while (checksums.ReadLine() is string line)
            {
                var expected = line[..64]; var name = line[66..];
                using var f = Payload(name);
                if (Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(f)).Equals(expected, StringComparison.OrdinalIgnoreCase)) ok++; else { bad++; lines.Add("MISMATCH " + name); }
            }
            lines.Add($"payload ok={ok} bad={bad}");
            DesktopGenerator.VerifyBundle(lines);
            foreach (var name in new[] { "Create-Usb.ps1", "live-bottom-hook", "live-start.sh", @"live\launch_native.py", @"live\native_installer.py", @"live\wifi_setup.py", @"live\network_probe.py", @"live\installer.py", @"live\install_system.py", @"live\post-install.py", @"live\opentivo-network-watchdog.py", @"live\HelveticaNeue.ttf", @"live\tivo-white.png" })
                lines.Add((Present("installer", name) ? "present " : "MISSING ") + @"installer\" + name);
            foreach (var name in new[] { "version.json", "live-runtime-manifest.json", "live-runtime.ext4.gz", @"adapters\libopentivo-live-installer.so", @"live-python\indexed_gzip\indexed_gzip.cpython-313-x86_64-linux-gnu.so" })
                lines.Add((Present("payload", name) ? "present " : "MISSING ") + @"payload\" + name);
            System.IO.File.WriteAllLines(report, lines);
            return bad == 0 && !lines.Any(l => l.StartsWith("MISSING")) ? 0 : 2;
        }
        catch (Exception ex) { lines.Add("ERROR " + ex.Message); System.IO.File.WriteAllLines(report, lines); return 1; }
    }
}
