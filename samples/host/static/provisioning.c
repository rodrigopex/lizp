#include "provisioning.h"
#include "lizp_generated.h"

#include <stddef.h>
#include <stdio.h>

struct queue {
    unsigned long capacity;
    unsigned long configured_bytes;
    size_t storage_bytes;
    unsigned char *storage;
};

#define QUEUE_DESCRIPTOR(node) \
    { .capacity = LZ_FEAT_PROP(node, capacity), \
      .configured_bytes = LZ_FEAT_CONST(node, storage_size), \
      .storage_bytes = sizeof (unsigned char[LZ_FEAT_CONST(node, storage_size)]), \
      .storage = (unsigned char[LZ_FEAT_CONST(node, storage_size)]){0} },
static struct queue queues[] = {
    LZ_FEAT_FOREACH_ENABLED(messaging_queue, QUEUE_DESCRIPTOR)
};
#undef QUEUE_DESCRIPTOR

_Static_assert(LZ_CONST(application_memory) == 1152UL,
               "Lizp configuration must total 1152 bytes");
_Static_assert(LZ_FEAT_COUNT(messaging_queue) == 4UL, "four declared queues");
_Static_assert(LZ_FEAT_COUNT_ENABLED(messaging_queue) == 2UL,
               "only the two application queues are enabled");
_Static_assert(LZ_FEAT_CONST(LZ_FEAT_LABEL(events), storage_size) == 1024UL,
               "events storage size");
_Static_assert(LZ_FEAT_CONST(LZ_FEAT_LABEL(commands), storage_size) == 128UL,
               "commands storage size");
_Static_assert(sizeof queues / sizeof queues[0] == 2U,
               "enabled iteration provisions two queues");

#define DEBUG_QUEUE LZ_FEAT_LABEL(debug)
#define SPARE_QUEUE LZ_FEAT_LABEL(spare)
#define TRACE_QUEUE LZ_FEAT_LABEL(trace)
_Static_assert(LZ_FEAT_EXISTS(DEBUG_QUEUE) && !LZ_FEAT_IS_ENABLED(DEBUG_QUEUE),
               "debug is disabled by its ancestor group");
_Static_assert(LZ_FEAT_EXISTS(SPARE_QUEUE) && !LZ_FEAT_IS_ENABLED(SPARE_QUEUE),
               "spare is disabled and incomplete");
_Static_assert(!LZ_FEAT_PROP_EXISTS(SPARE_QUEUE, item_size),
               "spare omits required item-size");
_Static_assert(!LZ_FEAT_CONST_EXISTS(SPARE_QUEUE, storage_size),
               "incomplete spare has no schema storage size");
_Static_assert(!LZ_FEAT_EXISTS(TRACE_QUEUE), "trace is absent");
#undef DEBUG_QUEUE
#undef SPARE_QUEUE
#undef TRACE_QUEUE

int check_queue_provisioning(void)
{
    const size_t storage_bytes = queues[0].storage_bytes + queues[1].storage_bytes;

    if (queues[0].capacity != 16UL || queues[0].configured_bytes != 1024UL ||
        queues[0].storage_bytes != 1024U ||
        queues[1].capacity != 8UL || queues[1].configured_bytes != 128UL ||
        queues[1].storage_bytes != 128U ||
        queues[0].storage == queues[1].storage) {
        fputs("Queue provisioning check failed\n", stderr);
        return 1;
    }

    queues[0].storage[0] = 0xA5U;
    queues[1].storage[0] = 0x5AU;
    if (queues[0].storage[0] != 0xA5U || queues[1].storage[0] != 0x5AU) {
        fputs("Queue storage use check failed\n", stderr);
        return 1;
    }

    printf("Lizp configured application-memory: %lu bytes\n",
           LZ_CONST(application_memory));
    printf("C fixed queue storage (sizeof): %zu bytes\n", storage_bytes);
    printf("Provisioned queues: %lu/%lu bytes, %lu/%lu bytes\n",
           queues[0].capacity, queues[0].configured_bytes,
           queues[1].capacity, queues[1].configured_bytes);
    return 0;
}
