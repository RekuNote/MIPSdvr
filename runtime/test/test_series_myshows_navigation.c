#include <assert.h>
#include <string.h>
#define OPENTE3_SERIES_BOOKMARK_TEST
#include "../native/series_bookmark.c"

static int accepts(const char *source)
{
    struct BookmarkText text={(int)strlen(source),source};unsigned number=0;
    int result=bookmark_navigation_collection(&text,&number);
    if(result)assert(number==536870913u);
    return result;
}
int main(void)
{
    assert(accepts("{\"type\":\"myShowsItem\",\"collectionType\":\"series\",\"isFolder\":false,\"myShowsItemId\":\"tivo:cl.536870913\",\"collectionId\":\"tivo:cl.536870913\"}"));
    assert(!accepts("{\"type\":\"myShowsItem\",\"collectionType\":\"series\",\"isFolder\":true,\"myShowsItemId\":\"tivo:cl.536870913\",\"collectionId\":\"tivo:cl.536870913\"}"));
    assert(!accepts("{\"type\":\"myShowsItem\",\"collectionType\":\"series\",\"isFolder\":false,\"myShowsItemId\":\"tivo:cl.100\",\"collectionId\":\"tivo:cl.100\"}"));
    assert(!accepts("{\"type\":\"myShowsItem\",\"collectionType\":\"series\",\"isFolder\":false,\"contentId\":\"tivo:ct.536870913\",\"myShowsItemId\":\"tivo:cl.536870913\",\"collectionId\":\"tivo:cl.536870913\"}"));
    assert(!accepts("{\"type\":\"myShowsItem\",\"collectionType\":\"movie\",\"isFolder\":false,\"myShowsItemId\":\"tivo:cl.536870913\",\"collectionId\":\"tivo:cl.536870913\"}"));
    assert(!accepts("{\"type\":\"myShowsItem\",\"collectionType\":\"series\",\"isFolder\":false,\"myShowsItemId\":\"tivo:rc.536870913\",\"collectionId\":\"tivo:cl.536870913\"}"));
    assert(!accepts("{\"type\":\"myShowsItem\",\"collectionType\":\"series\",\"isFolder\":false,\"myShowsItemId\":\"tivo:cl.536870913\",\"collectionId\":\"tivo:cl.536870914\"}"));
    assert(!accepts("{\"type\":\"myShowsItem\",\"collectionType\":\"series\",\"isFolder\":false,\"myShowsItemId\":\"tivo:cl.536870913\",\"collectionId\":\"tivo:cl.536870913\",\"collectionId\":\"tivo:cl.536870913\"}"));
    assert(!accepts("{\"type\":\"myShowsItem\",\"collectionType\":\"series\",\"isFolder\":\"false\",\"myShowsItemId\":\"tivo:cl.536870913\",\"collectionId\":\"tivo:cl.536870913\"}"));
    return 0;
}
