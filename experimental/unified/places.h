#ifndef TRIAL_PLACES_H
#define TRIAL_PLACES_H

#include <stdbool.h>
#include <stdint.h>

/* The fixture has one scalar argument and up to four mapped members.
 * Neither plan contains an invocation address. */
enum { PLACE_LIMIT = 4, PLACE_WIDTH = 7, READ_FIELD = 1, WRITE_FIELD = 2 };
#ifdef LZ_STATE
enum { EVENT_MEMBER = 2 };
struct alarm { uint16_t code; };
#endif

struct place {
    uint8_t argument;
    uint8_t member;
    uint8_t rights;
};

#ifdef LZ_RECORDS
struct selection {
    uint8_t plan; /* zero for an owned register */
    uint8_t index;
};
enum { RECORD_DUTY = 4, RECORD_LIMIT, RECORD_ENABLED };
static inline bool record_plan(uint8_t index)
{
    return index == SOURCE_PLAN || index == DEST_PLAN;
}
#endif

struct borrows {
    const struct sensor_sample *source;
#ifdef LZ_MONITOR
    uint32_t *counter;
#else
    struct sensor_sample *destination;
#endif
#ifdef LZ_LOCALS
    struct calibration *local;
#ifdef LZ_SCOPED
    uint8_t depth;
#ifdef LZ_TEXT
    struct text_buffer {
        char data[TEXT_CAPACITY];
        uint8_t used;
        bool live;
        bool complete;
    } text;
#endif
#ifdef LZ_RECORDS
    struct selection selected[LZ_LOCALS];
#endif
#ifdef LZ_STATE
    uint8_t event_depth;
    struct alarm *event;
    struct calibration *persistent;
#endif
#endif
#endif
};

struct bvm_verified_package;
#ifdef LZ_TEXT
enum { TEMPERATURE_MEMBER = 4 };
bool validate_text(const uint8_t *section);
const uint8_t *text_section(const struct bvm_verified_package *view);
bool verify_text(const struct bvm_verified_package *view, uint8_t *scratch);
#endif
#ifdef LZ_RECORDS
bool bind_record(struct borrows *args, uint8_t plan, uint32_t index);
struct channel *writable_channel(const struct borrows *args, unsigned lane);
bool read_record(const struct place *p, const struct borrows *args, uint32_t *cell);
bool write_record(const struct place *p, const struct borrows *args, uint32_t cell);
#endif
#ifdef LZ_ARRAYS
enum { HISTORY_MEMBER = 3 };
bool history_access(const struct place *p, const struct borrows *args, bool store, uint32_t *cells);
static inline bool array_opcode(uint8_t op)
{
#ifdef LZ_INDEXED
    return op == BVM_OP_ALOAD || op == BVM_OP_ASTORE;
#else
    (void)op;
    return false;
#endif
}

static inline bool store_opcode(uint8_t op)
{
#ifdef LZ_INDEXED
    if (op == BVM_OP_ASTORE) return true;
#endif
    return op == BVM_OP_STORE;
}
#endif
#ifdef LZ_SCOPED
bool verify_scopes(const struct bvm_verified_package *view, uint8_t *scratch);
bool scope_step(struct borrows *args, uint32_t id);
#ifdef LZ_PLANS
uint32_t plan_id(uint8_t index);
#elif defined(LZ_DIRECT)
static inline uint32_t scope_id(uint8_t op)
{
    switch (op) {
    case BVM_OP_ENTER_CAL: return LZ_ENTER_ID;
    case BVM_OP_CLONE_CAL: return LZ_CLONE_ID;
    case BVM_OP_LEAVE_CAL: return LZ_LEAVE_ID;
    default: return 0;
    }
}
#endif
#endif
bool resolve_places(struct bvm_verified_package *view);
bool read_place(const struct place *place, const struct borrows *args, uint32_t *cell);
bool write_place(const struct place *place, const struct borrows *args, uint32_t cell);

#endif
