# Native Firmware Debugger

MCP server for debugging native-compiled firmware binaries using lldb and RPC communication.

## How It Works / Gotchas

### Why subprocess for firmware, pexpect for lldb

The firmware binaries expect raw stdin/stdout pipes for the framed JSON-RPC protocol. Using `pexpect.spawn()` creates a pseudo-terminal (pty) which adds terminal handling that breaks the binary protocol. So we use `subprocess.Popen()` with pipes for firmware RPC.

However, lldb is an interactive debugger that needs terminal-like interaction, so we use `pexpect.spawn()` for lldb.

### Buffer draining after lldb attach

When lldb attaches to a process (`lldb -p <pid>`), it loads symbols and prints tons of output like:
```
Locating external symbol file: libsystem_kernel.dylib...
Parsing symbol table: libsystem_kernel.dylib...
```

This output contains multiple `(lldb)` prompts. If you don't drain this buffer, subsequent `expect(r'\(lldb\)')` calls match stale prompts and return garbage. The `DebugSession._drain_buffer()` method handles this by reading until no more prompts appear.

### The cont() + sleep pattern

When you call `dbg.cont()`, lldb sends `c` to resume the process. But the process might not be fully running yet when the function returns. If you immediately send an RPC, it might not get processed.

Pattern that works:
```python
dbg.cont()
time.sleep(0.2)  # Let process actually resume
result = dbg.rpc("ping")
```

### Process stops on lldb attach

When lldb attaches to a running process, it sends SIGSTOP which halts execution. You must call `dbg.cont()` after attach before the firmware will process any RPC messages.

### Breakpoints on frequently-called functions

If you set a breakpoint on `loop()` (called continuously), the process will stop immediately after every `cont()`. This is useful for stepping through, but means RPC won't complete until you continue past the breakpoint.

## Quick Start

```python
# Simple RPC without debugging
child = spawn_firmware(str(XY_BINARY))
result = rpc_call(child, "ping")
print(result)  # {'result': 'pong', 'id': 1}
child.kill()
```

```python
# Full debug session
dbg = DebugSession(XY_BINARY)
dbg.cont()  # Resume from initial stop

# RPC while running
result = dbg.rpc("ping")
print(result)

# Set breakpoint and debug
dbg.breakpoint("loop")
print(dbg.backtrace())
print(dbg.lldb("frame variable"))  # Raw lldb command
dbg.step_over()
dbg.cont()

dbg.cleanup()
```

## DebugSession API

### Lifecycle
- `DebugSession(binary_path, attach_lldb=True)` - Start firmware, optionally attach lldb
- `dbg.attach()` - Manually attach lldb (if attach_lldb=False)
- `dbg.cleanup()` - Kill both processes

### Debugging
- `dbg.breakpoint(name)` - Set breakpoint by function name
- `dbg.cont()` - Continue execution
- `dbg.step_over()` - Step over (next line)
- `dbg.step_into()` - Step into function
- `dbg.step_out()` - Step out of function
- `dbg.backtrace()` - Get call stack
- `dbg.print_var(expr)` - Print variable/expression
- `dbg.frame_info()` - Current frame info
- `dbg.list_source()` - Show source around current line
- `dbg.lldb(cmd)` - Run any raw lldb command

### RPC
- `dbg.rpc(method, params)` - Send RPC, wait for result
- `dbg.send_rpc_no_wait(method, params)` - Send RPC without waiting
- `dbg.read_responses(timeout)` - Read pending responses

## Low-level Utilities

```python
# Framing
frame_with_crc(payload)  # Frame JSON string
parse_frames(data)       # Parse framed bytes

# RPC helpers
spawn_firmware(path)     # Spawn binary
send_rpc(child, method, params, msg_id)
read_rpc_responses(child, timeout)
rpc_call(child, method, params, msg_id, timeout)
get_pid(child)           # Get PID for lldb attach
```

## Binary Paths

Pre-defined paths available:
- `PUMP_BINARY`
- `PIPETTE_BINARY`
- `XY_BINARY`
- `GRIPPER_BINARY`

## Building Native Firmware

```bash
pio run -e native -d firmware/xy-gantry
pio run -e native -d firmware/pump
pio run -e native -d firmware/pipette
pio run -e native -d firmware/gripper
```

## RPC Methods by Device

### All devices
- `ping` -> `"pong"`
- `get_type` -> device type string

### XY Gantry
- `home_xy {speed, accel}` - Home both axes
- `move_to_absolute {x, y, speed, accel}` - Move to position
- `get_position` - Get current position
- `stop_all` - Emergency stop

### Pipette
- `move_z_absolute {position, speed, accel}` - Move Z axis
- `move_plunger_absolute {position, speed, accel}` - Move plunger
- `get_position` - Get Z and plunger positions

### Gripper
- `move_z_to {position, speed, accel}` - Move both Z motors
- `open_gripper` - Open gripper servo
- `close_gripper {percentage}` - Close gripper
- `get_position` - Get Z positions and gripper state
