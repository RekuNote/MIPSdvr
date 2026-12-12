/* Exercise the real switcher sender through a socket pair, not a mock sender. */
#define main switcher_main_for_fixture
#include "../native/tvbus_switcher.c"
#undef main
#include <assert.h>
static void receive_exact(int fd,uint8_t *out,size_t count)
{ while(count){ssize_t n=read(fd,out,count);assert(n>0);out+=n;count-=n;} }
static unsigned receive_message(int fd,uint8_t *body,size_t expected)
{
    size_t size=0;unsigned count=0;uint32_t flags;
    do {
        uint8_t header[24];receive_exact(fd,header,24);
        uint32_t part=tvbus_frame_word(header+12);flags=tvbus_frame_word(header+16);
        assert(part<=256 && 24+part<=280 && size+part<=expected);
        receive_exact(fd,body+size,part);size+=part;count++;
    } while(flags&0x200);
    assert(size==expected);return count;
}
int main(void)
{
    int pair[2];assert(!socketpair(AF_UNIX,SOCK_STREAM,0,pair));sockets[1].fd=pair[0];
    uint8_t input[52]={0},reply[512],received[512],greeting[32]={1,2,3};
    assert(send_raw(1,greeting,sizeof greeting));receive_exact(pair[1],received,sizeof greeting);
    assert(!memcmp(greeting,received,sizeof greeting));
    guide_put32(input+8,0x16512);guide_put32(input+12,28);guide_put32(input+20,0x7d3c14);
    guide_put32(input+24,0x12340003);guide_put32(input+28,0x16515);guide_put32(input+32,0x297163);
    guide_put32(input+36,12);guide_put32(input+40,5);
    struct GuidePolicy policy={.expires_day=100,.size=237};
    for(unsigned i=0;i<policy.size;i++)policy.controls[i]=(uint8_t)i;
    size_t total=guide_policy_reply(&policy,99,input,sizeof input,reply,sizeof reply);
    assert(total==289 && guide_be32(reply+12)==265);
    send_record(1,reply,total);assert(receive_message(pair[1],received,265)==2);
    assert(!memcmp(received,reply+24,265));
    struct GuideLease lease={.size=total};memcpy(lease.reply,reply,total);
    uint8_t renewed[512];size_t n=guide_policy_renew(&policy,99,&lease,1,renewed,sizeof renewed);
    assert(n==52+289);send_record(1,renewed,n);
    assert(receive_message(pair[1],received,28)==1);
    assert(receive_message(pair[1],received,265)==2 && !memcmp(received,reply+24,265));
    close(pair[0]);close(pair[1]);puts("TVBUS_REAL_SOCKET_CAPABILITY_AND_RENEWAL_PASS");return 0;
}
