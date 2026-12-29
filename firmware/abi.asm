; SDCC passes bytes in DPL. The ROM passes a controller offset in R4 and
; a callback event in R7. Keep this shim restricted to calling conventions.
    .module abi
    .globl _handle_setup, _poll_link, _bus_event, _payload
    .globl _setup_entry, _event_entry, _poll_entry
    .area GATES (CODE)
.if LAB
    .globl _load_region
; E0CA descriptor trampoline. The stock V9b guard requires this exact entry.
    ljmp 0x7efd
.endif

_setup_entry:
.if LAB
; Preserve the resident laboratory channel independent of C state.
    mov dptr,#0x0100
    movx a,@dptr
    cjne a,#0xc0,dispatch
    inc dptr
    movx a,@dptr
    cjne a,#0xf7,dispatch
    ljmp 0xff28
dispatch:
.endif
    push 0x04
    mov a,r4
    rr a
    mov dpl,a
    lcall _handle_setup
    pop 0x04
    mov a,dpl
    cjne a,#0xfe,reply
; Recreate 4591's argument registers for normal ROM standard requests.
    mov r5,#0
    mov r3,#0xfe
    mov r1,0x1f
    mov r2,#0
.if LAB
    ljmp 0xff28
.else
    ljmp 0x0056
.endif
reply:
    cjne a,#0xff,send
    mov 0x06,0x04
    mov r7,#0
    ljmp 0x67e7
send:
    mov r5,a
    mov a,r4
    rr a
    mov r3,a
    mov r4,#0
    mov r6,#>_payload
    mov r7,#<_payload
    ljmp 0x7efd

_event_entry:
    mov dpl,r7
    ljmp _bus_event

_poll_entry:
    lcall _poll_link
    ljmp 0x42f0

.if LAB
    .area LOADSTUB (CODE)
; V9b main loop branches here with a saved register frame on the stack.
    lcall _load_region
    ljmp 0xf3b9
.endif
