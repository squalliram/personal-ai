#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int send_payload(const char *body, size_t len)
{
    char *copy = malloc(len + 1);
    if (!copy) {
        return -1;
    }
    memcpy(copy, body, len);
    copy[len] = '\0';

    if (len == 0) {
        fprintf(stderr, "empty payload\n");
        return -1;
    }

    printf("sending %s\n", copy);
    free(copy);
    return 0;
}
