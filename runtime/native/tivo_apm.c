/* Publish the original TiVo APM partitions through Linux BLKPG. */
#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <linux/blkpg.h>
#include <linux/fs.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

enum { sector_size = 512, max_entries = 63, first_mfs = 10, last_mfs = 13 };

static uint32_t be32(const unsigned char *p)
{
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static int read_sector(int disk, unsigned int sector, unsigned char *buffer)
{
    return pread(disk, buffer, sector_size, (off_t)sector * sector_size) == sector_size;
}

int main(int argc, char **argv)
{
    if (argc != 2) {
        fprintf(stderr, "Usage: tivo-apm BLOCK_DEVICE\n");
        return 2;
    }

    int disk = open(argv[1], O_RDONLY | O_CLOEXEC);
    if (disk < 0) {
        perror(argv[1]);
        return 1;
    }
    uint64_t disk_bytes;
    unsigned char sector[sector_size];
    if (ioctl(disk, BLKGETSIZE64, &disk_bytes) < 0 ||
        !read_sector(disk, 1, sector) || memcmp(sector, "PM", 2) != 0) {
        fprintf(stderr, "Cannot read a TiVo partition map from %s\n", argv[1]);
        close(disk);
        return 1;
    }

    const unsigned int entries = be32(sector + 4);
    if (entries < last_mfs || entries > max_entries) {
        fprintf(stderr, "Unexpected TiVo map entry count %u\n", entries);
        close(disk);
        return 1;
    }

    struct blkpg_partition partitions[last_mfs - first_mfs + 1] = {0};
    for (unsigned int i = first_mfs; i <= last_mfs; ++i) {
        if (!read_sector(disk, i, sector) || memcmp(sector, "PM", 2) != 0 ||
            be32(sector + 4) != entries || memcmp(sector + 48, "MFS\0", 4) != 0) {
            fprintf(stderr, "Invalid MFS partition map entry %u\n", i);
            close(disk);
            return 1;
        }
        const uint64_t offset = (uint64_t)be32(sector + 8) * sector_size;
        const uint64_t length = (uint64_t)be32(sector + 12) * sector_size;
        if (!length || offset >= disk_bytes || length > disk_bytes - offset) {
            fprintf(stderr, "MFS partition %u extends past the disk\n", i);
            close(disk);
            return 1;
        }
        partitions[i - first_mfs] = (struct blkpg_partition){
            .pno = (int)i, .start = (long long)offset, .length = (long long)length,
        };
    }

    for (unsigned int i = first_mfs; i <= last_mfs; ++i) {
        struct blkpg_partition *partition = &partitions[i - first_mfs];
        struct blkpg_ioctl_arg request = {
            .op = BLKPG_ADD_PARTITION, .datalen = sizeof(*partition), .data = partition,
        };
        if (ioctl(disk, BLKPG, &request) < 0) {
            perror("BLKPG_ADD_PARTITION");
            close(disk);
            return 1;
        }
        printf("OPENTE3_MFS_PARTITION %u %lld %lld\n", i, partition->start, partition->length);
    }
    close(disk);
    return 0;
}

