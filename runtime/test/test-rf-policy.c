#include "../native/rf_policy.h"
#include <assert.h>

static int owned(const char *text,unsigned major){FILE *f=tmpfile();assert(f);fputs(text,f);rewind(f);int result=rf_owned_stream(f,major);fclose(f);return result;}
int main(void)
{
    const char *row="609\t0\t11111111111111111111111111111111\n";
    assert(owned(row,609));assert(!owned(row,97));
    assert(!owned("609 0 abc\n",609));
    assert(!owned("609 0 11111111111111111111111111111111 BAD\n",609));
    assert(!owned("609 1 11111111111111111111111111111111\n",609));
    char twice[160];snprintf(twice,sizeof twice,"%s%s",row,row);assert(!owned(twice,609));
    assert(rf_expected_carrier(33)==279000000);assert(rf_expected_carrier(97)==105000000);
    assert(rf_expected_carrier(609)==1060900000);assert(rf_expected_carrier(610)==1061000000);
    unsigned char n[48]={0};uint32_t carrier=1060900000,modulation=16;uint16_t program=1;
    n[20]=n[28]=n[36]=1;memcpy(n+24,&carrier,4);memcpy(n+30,&program,2);memcpy(n+40,&modulation,4);
    assert(rf_network_matches(609,n));assert(!rf_network_matches(97,n));
    n[36]=0;assert(!rf_network_matches(609,n));n[36]=1;
    program=2;memcpy(n+30,&program,2);assert(!rf_network_matches(609,n));
    return 0;
}
