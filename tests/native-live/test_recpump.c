/* Compile on Linux with: cc -std=gnu11 -O1 -g -fsanitize=address,undefined
 * test_recpump.c -ldl -pthread -o test_recpump; ./test_recpump
 * Includes the adapter directly from this source checkout.
 */
#include "../../runtime/native/nexus_transport.c"
#include <assert.h>

/* The standalone recording test has no playback adapter to supply this hook. */
int opente3_playpump_pid(uintptr_t channel)
{
    (void)channel;
    return -1;
}

static void make_packet(uint8_t *ts, unsigned sequence)
{
    memset(ts, (uint8_t)sequence, packet);
    ts[0] = 0x47; ts[1] = 0; ts[2] = 0x64; ts[3] = 0x10;
}

int main(void)
{
    setenv("OPENTE3_NATIVE_TUNERS", "1", 1);
    uint32_t settings[1] = {4 * packet + 17};
    uintptr_t handle = NEXUS_Recpump_Open(0, settings);
    struct Recpump *p = recpump(handle);
    assert(p && p->capacity == 4 * packet);
    assert(!((uintptr_t)p->data & 63));
    uint8_t ts[packet], held[packet];
    const void *span;
    size_t size;
    for (unsigned i = 1; i <= 3; ++i) {
        make_packet(ts, i); assert(recpump_packet(p, ts));
    }
    assert(NEXUS_Recpump_GetDataBuffer(handle, &span, &size) == ok);
    assert(span == p->data && size == 3 * packet);
    memcpy(held, span, packet);
    assert(NEXUS_Recpump_DataWriteComplete(handle, packet) == ok);
    assert(!memcmp(span, held, packet)); /* consumed pointer wasn't compacted */
    assert(NEXUS_Recpump_GetDataBuffer(handle, &span, &size) == ok);
    assert(span == p->data + packet && size == 2 * packet);
    assert(((const uint8_t *)span)[4] == 2);
    make_packet(ts, 4); assert(recpump_packet(p, ts));
    make_packet(ts, 5); assert(recpump_packet(p, ts));
    assert(!recpump_packet(p, ts)); /* full FIFO cannot overwrite unread data */
    assert(NEXUS_Recpump_GetDataBuffer(handle, &span, &size) == ok);
    assert(size == 3 * packet); /* never expose a span across the allocation */
    assert(NEXUS_Recpump_DataWriteComplete(handle, size + packet) == invalid);
    assert(NEXUS_Recpump_DataWriteComplete(handle, 1) == invalid);
    assert(NEXUS_Recpump_DataWriteComplete(handle, size) == ok);
    assert(NEXUS_Recpump_GetDataBuffer(handle, &span, &size) == ok);
    assert(span == p->data && size == packet && ((const uint8_t *)span)[4] == 5);
    assert(NEXUS_Recpump_DataWriteComplete(handle, size) == ok);
    for (unsigned i = 6; i < 10006; ++i) {
        make_packet(ts, i); assert(recpump_packet(p, ts));
        assert(NEXUS_Recpump_GetDataBuffer(handle, &span, &size) == ok && size == packet);
        assert(!memcmp(span, ts, packet));
        assert(NEXUS_Recpump_DataWriteComplete(handle, packet) == ok);
    }
    assert(p->total == 10005ULL * packet);

    /* A full FIFO must retain the unconsumed input suffix for the next poll.
       The original feeder consumed all seven and silently lost packets5/6. */
    uint8_t batch[7 * packet];
    p->pid_count = 1; p->pids[0] = 100;
    make_packet(batch, 99); batch[2] = 101; /* irrelevant PID is consumed */
    for (unsigned i = 1; i < 7; ++i) make_packet(batch + i * packet, i);
    size_t consumed = recpump_enqueue(p, batch, 7);
    assert(consumed == 5 && p->length == 4 * packet);
    for (unsigned sequence = 1; sequence <= 4; ) {
        assert(NEXUS_Recpump_GetDataBuffer(handle, &span, &size) == ok);
        for (size_t at = 0; at < size; at += packet) assert(((const uint8_t *)span)[at + 4] == sequence++);
        assert(NEXUS_Recpump_DataWriteComplete(handle, size) == ok);
    }
    assert(recpump_enqueue(p, batch + consumed * packet, 7 - consumed) == 2);
    for (unsigned sequence = 5; sequence <= 6; ) {
        assert(NEXUS_Recpump_GetDataBuffer(handle, &span, &size) == ok);
        for (size_t at = 0; at < size; at += packet) assert(((const uint8_t *)span)[at + 4] == sequence++);
        assert(NEXUS_Recpump_DataWriteComplete(handle, size) == ok);
    }

    /* One PES/PTS pair + SPS/PPS/AUD/SEI + first IDR slice.
       A continuation slice must not create another picture index. */
    p->index_length = 0;
    make_packet(ts, 0xff);
    ts[1] = 0x40;
    const uint8_t pes[] = {0,0,1,0xe0,0,0,0x80,0x80,5,0x21,0,5,0xbf,0x21};
    memcpy(ts + 4, pes, sizeof pes);
    const uint8_t nals[] = {0,0,1,0x67,0x42,0,0x1e,0,0,1,0x68,0xaa,
                           0,0,1,0x09,0xf0,0,0,1,0x06,0xbb,
                           0,0,1,0x65,0x80,0x33,0,0,1,0x65,0x40,0x33};
    memcpy(ts + 4 + sizeof pes, nals, sizeof nals);
    sct_index(p, ts, 0x1234567800ULL);
    assert(p->index_length == 7 * 24);
    const unsigned codes[] = {0xe0,0xfe,0x67,0x68,0x09,0x06,0x65};
    for (unsigned i = 0; i < 7; ++i) {
        const uint8_t *e = p->index + 24 * i;
        assert(e[8] == codes[i] && e[1] == 0 && e[2] == 0x64);
        assert(e[12] == 0x34 && e[13] == 0x56 && e[14] == 0x78 && e[15] == 0);
        if (codes[i] != 0xfe) {
            assert(e[16] == 0x12);
            assert(ts[e[11]] == 0 && ts[e[11]+1] == 0 && ts[e[11]+2] == 1);
            assert(ts[e[11]+3] == codes[i]);
        } else {
            assert(e[16] == 0 && e[17] == 0 && e[18] == 0xaf && e[19] == 0xc8); /* 90000/2 */
        }
    }
    /* PCR on an adaptation-only packet must still be indexed. */
    p->index_length = 0;
    memset(ts, 0xff, packet);
    ts[0]=0x47; ts[1]=0; ts[2]=0x64; ts[3]=0x20; ts[4]=183; ts[5]=0x10;
    ts[6]=0; ts[7]=0; ts[8]=0xaf; ts[9]=0xc8; ts[10]=0x7e; ts[11]=0;
    sct_index(p, ts, 0x1234567800ULL);
    assert(p->index_length == 24);
    const uint8_t *clock = p->index;
    assert(clock[0]==1 && clock[2]==0x64 && clock[8]==0x12 && clock[11]==0x80);
    assert(clock[12]==0x34 && clock[13]==0x56 && clock[14]==0x78 && clock[15]==0);
    assert(clock[20]==0 && clock[21]==0 && clock[22]==0xaf && clock[23]==0xc8);

    uint8_t *old_data = p->data;
    memcpy(held, old_data, packet);
    NEXUS_Recpump_Close(handle);
    assert(!memcmp(old_data, held, packet));
    settings[0] = 12 * packet;
    handle = NEXUS_Recpump_Open(0, settings); p = recpump(handle);
    assert(p->data != old_data && p->capacity >= settings[0]);
    assert(!memcmp(old_data, held, packet)); /* growth cannot invalidate descriptors */
    assert(!((uintptr_t)p->data & 63));
    make_packet(ts, 77); assert(recpump_packet(p, ts));
    old_data = p->data; memcpy(held, old_data, packet);
    size_t cursor = recpump_boundary(p->write_offset,p->capacity);
    NEXUS_Recpump_Close(handle);
    handle = NEXUS_Recpump_Open(0, settings); p = recpump(handle);
    assert(p->data == old_data && p->write_offset == cursor && !(cursor & 15));
    assert(cursor && cursor % packet == 0);
    make_packet(ts, 78); assert(recpump_packet(p, ts));
    assert(!memcmp(old_data, held, packet)); /* aligned new generation retains old data */
    NEXUS_Recpump_Close(handle);
    puts("PASS: FIFO wrap/bounds/lifetime, aligned generation boundaries, PES/PTS, AVC markers, adaptation-only PCR");
    return 0;
}
