ENTRY(reset)
MEMORY {
    rom (rx) : ORIGIN = 0x00000000, LENGTH = 256K
    ram (rwx) : ORIGIN = 0x20000000, LENGTH = 64K
}
SECTIONS {
    .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) . = ALIGN(4); } > rom
    .ARM.exidx : { *(.ARM.exidx*) } > rom
    .data : {
        data_start = .; *(.data*) . = ALIGN(4); data_end = .;
    } > ram AT > rom
    data_load = LOADADDR(.data);
    .bss (NOLOAD) : {
        bss_start = .; *(.bss*) *(COMMON) . = ALIGN(4); bss_end = .;
    } > ram
    stack_end = ORIGIN(ram) + LENGTH(ram);
    stack_begin = stack_end - 8192;
    ASSERT(bss_end < stack_begin, "static image overlaps measurement stack")
}
