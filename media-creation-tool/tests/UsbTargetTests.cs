using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Threading;
using System.Xml.Linq;
using MIPSdvrMedia;

static class Program
{
    static int checks;
    static void Check(bool pass, string message) { if (!pass) throw new Exception(message); checks++; }
    [STAThread]
    static void Main(string[] args)
    {
        var target = new UsbTarget(7, 0, "synthetic-usb", "test-serial", "Test USB", 16L << 30, "", "");
        Check(target.IsValid(false) && !target.IsValid(true), "Whole-drive mode mismatch");
        Check(target.ToString() == target.Display && !target.Display.Contains("UniqueId"), "Raw record display");
        var selected = JsonSerializer.Deserialize<UsbTarget>(JsonSerializer.Serialize(target))!;
        Check(selected.SameIdentity(target), "Typed job round trip");
        foreach (var changed in new[] { target with { DiskNumber = 8 }, target with { UniqueId = "other" },
            target with { Serial = "other" }, target with { Size = 8L << 30 } })
            Check(!changed.SameIdentity(target), "Changed disk selected after refresh");
        foreach (var invalid in new[] { target with { DiskNumber = -1 }, target with { UniqueId = "" },
            target with { UniqueId = "test\0" }, target with { Size = 0 }, target with { PartitionNumber = 2 } })
            Check(!invalid.IsValid(false), "Malformed whole-drive record accepted");
        var partition = target with { PartitionNumber = 2, Letter = "E", VolumeId = "{test-guid}", Size = 8L << 30 };
        Check(partition.IsValid(true) && !partition.IsValid(false), "Partition mode mismatch");
        foreach (var invalid in new[] { partition with { Letter = "" }, partition with { Letter = "\0" },
            partition with { Letter = "E:" }, partition with { Letter = "E:\\" }, partition with { Letter = "1" },
            partition with { VolumeId = "" } })
            Check(!invalid.IsValid(true), "Invalid partition letter/identity accepted");
        Check(!partition.SameIdentity(partition with { Letter = "F" }), "Changed letter selected after refresh");
        Check(!partition.SameIdentity(partition with { VolumeId = "{other}" }), "Changed partition selected after refresh");

        // Lay out the actual application ComboBox template offscreen: no Window,
        // disk enumeration, VHD access or foreground UI is created.
        var doc = XDocument.Load(args[0]);
        XNamespace ns = "http://schemas.microsoft.com/winfx/2006/xaml/presentation";
        var dictionary = new XElement(ns + "ResourceDictionary", new XAttribute(XNamespace.Xmlns + "x", "http://schemas.microsoft.com/winfx/2006/xaml"), doc.Root!.Element(ns + "Application.Resources")!.Elements());
        var app = new Application();
        ResourceDictionary Resources(string markup) => (ResourceDictionary)XamlReader.Parse(markup);
        string ReadSelection(ResourceDictionary resources, object item)
        {
            app.Resources = resources;
            var box = new ComboBox { Width = 900, Height = 48, Style = (Style)resources[typeof(ComboBox)], DisplayMemberPath = "Display", ItemsSource = new[] { item }, SelectedIndex = 0 };
            box.Measure(new Size(900, 48)); box.Arrange(new Rect(0, 0, 900, 48)); box.ApplyTemplate();
            Dispatcher.CurrentDispatcher.Invoke(() => { }, DispatcherPriority.ApplicationIdle);
            box.UpdateLayout();
            return string.Join("|", Descendants(box).OfType<TextBlock>().Where(x => x.Visibility == Visibility.Visible).Select(x => x.Text));
        }
        var markup = dictionary.ToString();
        var legacy = new LegacyTarget("Disk 7 · Test USB · 16.0 GB");
        var oldMarkup = markup.Replace(" ContentTemplateSelector=\"{TemplateBinding ItemTemplateSelector}\"", "");
        var originalSelection = ReadSelection(Resources(oldMarkup), legacy);
        Check(originalSelection.Contains("LegacyTarget {"), "Original raw-record failure was not reproduced: " + originalSelection);
        Check(ReadSelection(Resources(markup), legacy).Contains(legacy.Display), "Selected-item data template was not applied");
        Check(!ReadSelection(Resources(markup), legacy).Contains("LegacyTarget {"), "Selected-item template still renders a raw record");
        Check(ReadSelection(Resources(markup), selected).Contains(selected.Display), "Typed target label missing");
        Console.WriteLine(JsonSerializer.Serialize(new { status = "PASS", checks, offscreen_template_regression = true, disk_enumerations = 0, disk_writes = 0 }));
        app.Shutdown();
    }
    static IEnumerable<DependencyObject> Descendants(DependencyObject parent)
    {
        for (int i = 0; i < VisualTreeHelper.GetChildrenCount(parent); i++)
        {
            var child = VisualTreeHelper.GetChild(parent, i); yield return child;
            foreach (var nested in Descendants(child)) yield return nested;
        }
    }
    sealed record LegacyTarget(string Display);
}
