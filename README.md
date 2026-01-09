# native-firmware-debugger

An MCP server for debugging native-compiled firmware binaries with lldb and RPC communication.

## Overview

This MCP server enables AI assistants to:
- Spawn native firmware binaries and communicate via JSON-RPC
- Use lldb to set breakpoints and debug firmware code
- Access pre-built RPC utilities without writing transport code

## Installation

```bash
cd controller/agents/native-firmware-debugger
uv tool install .
```

## Usage

### As an MCP Server

Add to your Claude Code configuration (`.mcp.json`):

```json
{
  "mcpServers": {
    "firmware-debugger": {
      "command": "native-firmware-debugger"
    }
  }
}
```

### Tool Usage

The server provides a single tool: `pexpect_tool`

**Pre-imported utilities:**
- `spawn_firmware(path)` - Spawn a firmware binary
- `rpc_call(child, method, params)` - Send RPC and get result
- `get_pid(child)` - Get PID for lldb attach
- `PUMP_BINARY`, `XY_BINARY`, etc. - Paths to firmware binaries

**Example - Send RPC:**

```python
child = spawn_firmware(str(XY_BINARY))
result = rpc_call(child, "ping")
print(result)  # {'result': 'pong', ...}
child.terminate()
```

**Example - Debug with lldb:**

```python
# Spawn firmware
child = spawn_firmware(str(XY_BINARY))
pid = get_pid(child)

# Attach lldb in separate session
lldb = pexpect.spawn(f'lldb -p {pid}')
lldb.expect('\\(lldb\\)')
lldb.sendline('b handle_rpc_message')
lldb.expect('\\(lldb\\)')
lldb.sendline('c')

# Send RPC to trigger breakpoint
send_rpc(child, "ping")

# Examine in lldb
lldb.expect('\\(lldb\\)')
lldb.sendline('bt')
```

## Requirements

- Python >= 3.12.1
- pexpect >= 4.9.0
- mcp >= 1.13.0
