using Microsoft.Win32;
using System.IO;
using System.Text.Json;
using System.Windows;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 const int TvListMaximumBytes = 32 * 1024 * 1024;

 bool CanTransferTvList()
 {
  if (preview || device == null || device.IsNative || !device.Paired)
  {
   Status("Pair with an OpenTiVo device to import or export Local Channels.");
   return false;
  }
  if (operation != null) { Status("Wait for the current transfer to finish."); return false; }
  return true;
 }

 async void ExportTvListClick(object sender, RoutedEventArgs e)
 {
  if (!CanTransferTvList()) return;
  var target = device!;
  var dialog = new SaveFileDialog { Title = "Export Local Channels", FileName = "LocalChannels.TVLIST",
   Filter = "TV channel lists (*.TVLIST)|*.TVLIST", DefaultExt = ".TVLIST", AddExtension = true };
  if (dialog.ShowDialog(this) != true) return;
  string? temporary = null;
  try
  {
   BeginOperation("Exporting Local Channels…");
   using var api = new DeviceApi(target,TimeSpan.FromSeconds(90));
   var document = await api.Get("v1/local-channels/tvlist", operation!.Token, TvListMaximumBytes);
   if (J.S(document, "format") != "MIPSdvr.TVLIST") throw new InvalidDataException("The DVR returned an invalid channel list.");
   var bytes = JsonSerializer.SerializeToUtf8Bytes(document, new JsonSerializerOptions { WriteIndented = true });
   if (bytes.Length > TvListMaximumBytes) throw new InvalidDataException("The channel list exceeds 32 MiB.");
   temporary = dialog.FileName + "." + Guid.NewGuid().ToString("N") + ".tmp";
   await File.WriteAllBytesAsync(temporary, bytes, operation.Token);
   File.Move(temporary, dialog.FileName, true); temporary = null;
   TvListOutcome.Text = "Saved " + Path.GetFileName(dialog.FileName) + ".";
   Status("Local Channels exported.");
  }
  catch (OperationCanceledException) { TvListOutcome.Text = "Export cancelled."; }
  catch (Exception error) { TvListOutcome.Text = Friendly(error); Error(error); }
  finally
  {
   if (temporary != null) try { File.Delete(temporary); } catch (IOException) { }
   EndOperation();
  }
 }

 async void ImportTvListClick(object sender, RoutedEventArgs e)
 {
  if (!CanTransferTvList()) return;
  var target = device!;
  var dialog = new OpenFileDialog { Title = "Import Local Channels", CheckFileExists = true,
   Filter = "TV channel lists (*.TVLIST)|*.TVLIST" };
  if (dialog.ShowDialog(this) != true) return;
  try
  {
   BeginOperation("Importing Local Channels…");
   if (new FileInfo(dialog.FileName).Length > TvListMaximumBytes) throw new InvalidDataException("Choose a .TVLIST file of 32 MiB or less.");
   var bytes = await File.ReadAllBytesAsync(dialog.FileName, operation!.Token);
   if (bytes.Length > TvListMaximumBytes) throw new InvalidDataException("The channel list exceeds 32 MiB.");
   using var document = JsonDocument.Parse(bytes);
   if (J.S(document.RootElement, "format") != "MIPSdvr.TVLIST") throw new InvalidDataException("Choose a valid .TVLIST channel list.");
   using var api = new DeviceApi(target,TimeSpan.FromSeconds(90));
   var result = await api.Post("v1/local-channels/tvlist", document.RootElement, operation.Token);
   if (J.P(result, "pending").ValueKind == JsonValueKind.True)
   {
    var id = J.S(result, "id");
    if (!Guid.TryParseExact(id, "N", out _)) throw new InvalidDataException("The DVR returned an invalid import status.");
    TvListOutcome.Text = "Applying sources on " + target.DisplayName + "…";
    result = await api.Ready("v1/local-channels/tvlist/status?id=" + id, operation.Token);
   }
   if (J.P(result, "ok").ValueKind != JsonValueKind.True)
   {
    var reason = J.S(result, "error");
    throw new InvalidDataException(reason.Length is > 0 and <= 240 ? reason : "Local Channels could not be imported.");
   }
   TvListOutcome.Text = "Imported successfully. Playlists, streams and programme guides will keep refreshing from their sources.";
   Status("Local Channels imported.");
  }
  catch (OperationCanceledException) { TvListOutcome.Text = "Stopped waiting. An import already accepted by the DVR may still finish."; }
  catch (Exception error) { TvListOutcome.Text = Friendly(error); Error(error); }
  finally { EndOperation(); }
 }
}
