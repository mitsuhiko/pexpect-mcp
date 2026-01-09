# Native Firmware Debugger

MCP server for debugging native-compiled firmware binaries using lldb and RPC communication.

## Available Utilities

When using `pexpect_tool`, these are pre-imported:

### RPC Functions
- `spawn_firmware(path)` - Spawn a firmware binary, returns pexpect child
- `rpc_call(child, method, params)` - Send RPC and wait for result
- `send_rpc(child, method, params, msg_id)` - Send RPC request
- `read_rpc_responses(child, timeout)` - Read and parse responses
- `get_pid(child)` - Get PID for lldb attach

### Low-level Framing
- `frame_with_crc(payload)` - Frame a JSON string
- `parse_frames(data)` - Parse framed bytes

### Binary Paths
- `PUMP_BINARY`, `PIPETTE_BINARY`, `XY_BINARY`, `GRIPPER_BINARY`

## Workflow: RPC Communication

```python
# Spawn firmware and send RPC
child = spawn_firmware(str(XY_BINARY))
result = rpc_call(child, "ping")
print(result)  # {'jsonrpc': '2.0', 'result': 'pong', 'id': 1}
child.terminate()
```

## Workflow: Debugging with lldb

1. Spawn the firmware binary
2. Get its PID
3. In a separate lldb session, attach to the process
4. Send RPC commands to trigger the code path you want to debug

```python
# Step 1: Spawn firmware
child = spawn_firmware(str(XY_BINARY))
pid = get_pid(child)
print(f"PID: {pid}")
print(f"Attach with: lldb -p {pid}")

# Step 2: In another terminal/session, run:
#   lldb -p <pid>
#   (lldb) b xy_move_to_absolute  # set breakpoint
#   (lldb) c  # continue

# Step 3: Send RPC to trigger breakpoint
result = rpc_call(child, "home_xy", {"speed": 5000, "accel": 10000})
result = rpc_call(child, "move_to_absolute", {"x": 1000, "y": 2000, "speed": 5000, "accel": 10000})
print(result)

# Clean up
child.terminate()
```

## Workflow: lldb in Same Session

You can also spawn lldb directly and interact with both lldb and the firmware:

```python
# Spawn firmware first
fw = spawn_firmware(str(XY_BINARY))
pid = get_pid(fw)

# Spawn lldb attached to it
lldb = pexpect.spawn(f'lldb -p {pid}')
lldb.expect('\\(lldb\\)')

# Set breakpoint
lldb.sendline('b handle_rpc_message')
lldb.expect('\\(lldb\\)')
print(lldb.before.decode())

# Continue execution
lldb.sendline('c')
lldb.expect('\\(lldb\\)', timeout=1)  # may timeout if process is running

# Now send RPC - this will hit the breakpoint
send_rpc(fw, "ping")

# lldb should now be at breakpoint
lldb.expect('\\(lldb\\)', timeout=5)
print(lldb.before.decode())

# Examine state
lldb.sendline('bt')
lldb.expect('\\(lldb\\)')
print(lldb.before.decode())
```

## Building Native Firmware

Before debugging, build the native firmware:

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
