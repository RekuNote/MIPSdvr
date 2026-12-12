namespace MIPSdvrMedia;

// The UI and job file carry this object, never a display string or a disk index.
public sealed record UsbTarget(int DiskNumber, int PartitionNumber, string UniqueId, string Serial,
    string Model, long Size, string Letter, string VolumeId)
{
    public string Display => PartitionNumber > 0
        ? $"{Letter}:  ·  {Model} / partition {PartitionNumber}  ·  {Size / 1073741824.0:F1} GB"
        : $"Disk {DiskNumber}  ·  {Model}  ·  {Size / 1073741824.0:F1} GB";

    public bool IsValid(bool partitionMode) => DiskNumber >= 0 && Size > 0 &&
        !string.IsNullOrWhiteSpace(UniqueId) && !UniqueId.Any(char.IsControl) &&
        (partitionMode
            ? PartitionNumber > 0 && Letter is { Length: 1 } && char.IsAsciiLetter(Letter[0]) &&
              !string.IsNullOrWhiteSpace(VolumeId)
            : PartitionNumber == 0 && string.IsNullOrEmpty(Letter) && string.IsNullOrEmpty(VolumeId));

    public bool SameIdentity(UsbTarget other) => DiskNumber == other.DiskNumber &&
        PartitionNumber == other.PartitionNumber && UniqueId == other.UniqueId && Serial == other.Serial &&
        Size == other.Size && Letter == other.Letter && VolumeId == other.VolumeId;

    public override string ToString() => Display;
}
