/* ferbrowser-gnu.ld — GNU ld script for the FerOS user program ferbrowser.elf.
 * Like the other user programs, plus a PT_NOTE "FerOS" type 1
 * requesting the 56 MiB heap cap from the ELF loader (Phase E: the
 * the vendored FerBrowser core (HTML/CSS/layout/paint arenas
 * plus a 960x640 window framebuffer and viewport raster) and
 * the Ferra bump allocator
 * never reuses Vec growth copies; scripts/build.sh also applies the
 * free-list allocator patch to this program).
 */
ENTRY(_start)
PHDRS { text PT_LOAD; note PT_NOTE; }
SECTIONS {
  . = 0x2000000;
  .text : { *(.text) *(.text.*) } :text
  .rodata : { *(.rodata) *(.rodata.*) } :text
  .data : { *(.data) *(.data.*) } :text
  .bss : { *(.bss) *(.bss.*) *(COMMON) } :text
  .note.feros : {
    LONG(6); LONG(8); LONG(1);
    BYTE(70); BYTE(101); BYTE(114); BYTE(79); BYTE(83); BYTE(0); BYTE(0); BYTE(0);
    QUAD(58720256);
  } :note
  /DISCARD/ : { *(.eh_frame*) *(.comment) }
}
