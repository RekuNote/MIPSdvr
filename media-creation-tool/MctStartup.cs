using System.IO;
using System.Security.Cryptography;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace MIPSdvrMedia;

/// <summary>The one validated, read-only image selected before the main UI.</summary>
public sealed class VhdSelection : IDisposable
{
    readonly FileStream source;
    bool disposed;
    public string Path { get; }
    internal DesktopFirmwareAssets Assets { get; }

    VhdSelection(string path, FileStream source, DesktopFirmwareAssets assets)
    {
        Path = path; this.source = source; Assets = assets;
    }

    public static async Task<VhdSelection> OpenAsync(string path, IProgress<string>? progress = null,
        CancellationToken cancellation = default)
    {
        string canonical = DesktopGenerator.ResolveTargetPath(path);
        var guard = new FileStream(canonical, FileMode.Open, FileAccess.Read, FileShare.Read,
            1024 * 1024, FileOptions.Asynchronous | FileOptions.RandomAccess);
        try
        {
            var assets = await DesktopGenerator.ReadLogoAsync(canonical, progress, cancellation).ConfigureAwait(false);
            DesktopGenerator.RequireSameFile(guard, canonical);
            return new VhdSelection(canonical, guard, assets);
        }
        catch { guard.Dispose(); throw; }
    }

    internal void RequireCurrentSource()
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        DesktopGenerator.RequireSameFile(source, Path);
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true; source.Dispose();
    }
}

internal static class MctStartup
{
    internal static void ApplyLogo(ResourceDictionary resources, VhdSelection selected)
    {
        selected.RequireCurrentSource();
        using var input = new MemoryStream(selected.Assets.Logo, writable: false);
        var image = new BitmapImage();
        image.BeginInit(); image.CacheOption = BitmapCacheOption.OnLoad; image.StreamSource = input;
        image.EndInit(); image.Freeze();
        // Use the original image alpha as a white mark; never rewrite the VHD PNG.
        var drawing = new DrawingGroup { OpacityMask = new ImageBrush(image) { Stretch = Stretch.Fill } };
        drawing.Children.Add(new GeometryDrawing(Brushes.White, null,
            new RectangleGeometry(new Rect(0, 0, image.PixelWidth, image.PixelHeight))));
        var logo = new DrawingImage(drawing); logo.Freeze();
        resources["TiVoMark"] = logo;
    }

    internal static object RenderCheck(MainWindow window, VhdSelection selected, string pngPath)
    {
        var content = (FrameworkElement)window.Content;
        var size = new Size(1280, 720);
        content.Measure(size); content.Arrange(new Rect(size)); content.UpdateLayout();
        var bitmap = new RenderTargetBitmap(1280, 720, 96, 96, PixelFormats.Pbgra32);
        bitmap.Render(content);
        var encoder = new PngBitmapEncoder(); encoder.Frames.Add(BitmapFrame.Create(bitmap));
        using (var output = new FileStream(pngPath, FileMode.CreateNew, FileAccess.Write, FileShare.None)) encoder.Save(output);
        var font = (FontFamily)Application.Current.Resources["Helvetica"];
        var face = new Typeface(font, FontStyles.Normal, FontWeights.Light, FontStretches.Normal);
        if (!face.TryGetGlyphTypeface(out var glyph) ||
            !glyph.FontUri.ToString().EndsWith("/assets/helveticaneue.ttf", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("The original MCT Helvetica Neue font was not loaded.");
        return new
        {
            schema = 1, source_vhd_sha256 = selected.Assets.SourceVhdSha256,
            logo_source_path = selected.Assets.LogoSourcePath,
            logo_sha256 = Convert.ToHexString(SHA256.HashData(selected.Assets.Logo)).ToLowerInvariant(),
            font_uri = glyph.FontUri.ToString(), font_weight = glyph.Weight.ToOpenTypeWeight(),
            image_path = selected.Path, usb_enumeration = false, main_window_shown = false,
            selected_image_reused = window.SelectedImagePath == selected.Path
        };
    }
}
