import json
import os
import signal
import sys
import traceback
import zlib
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List, Optional

import pexpect
from mcp.server.fastmcp import FastMCP


mcp = FastMCP("native-firmware-debugger")

# Global timeout setting (can be overridden by tool caller)
TIMEOUT = 30
# Default pexpect timeout (2 seconds less than hard timeout to avoid signal timeout)
DEFAULT_PEXPECT_TIMEOUT = TIMEOUT - 2

pexpect_session: Optional[pexpect.spawn] = None
session_globals: Dict[str, Any] = {}


class TimeoutError(Exception):
    """Raised when pexpect operation times out."""

    pass


def timeout_handler(signum, frame):
    """Signal handler for timeout."""
    raise TimeoutError("Operation timed out after {} seconds".format(TIMEOUT))


def safe_str(obj: Any) -> str:
    """Safely convert object to string, handling bytes and other types."""
    if isinstance(obj, bytes):
        try:
            return obj.decode("utf-8", errors="replace")
        except:
            return repr(obj)
    return str(obj)


# =============================================================================
# RPC Framing Utilities
# =============================================================================
# These implement the STX/ETX framing protocol with CRC32 used by firmware

START_BYTE = 0x02  # STX
END_BYTE = 0x03    # ETX
RS_BYTE = 0x1E     # Record Separator between payload and CRC hex


def _crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def frame_with_crc(payload: str) -> bytes:
    """Wrap a JSON string in STX/CRC/ETX framing.

    Args:
        payload: JSON string to frame

    Returns:
        Framed bytes: STX + payload + RS + CRC32_hex + ETX
    """
    b = payload.encode()
    crc = _crc32(b)
    crc_hex = f"{crc:08X}".encode()
    return bytes([START_BYTE]) + b + bytes([RS_BYTE]) + crc_hex + bytes([END_BYTE])


def parse_frames(data: bytes) -> List[Dict[str, Any]]:
    """Parse all JSON-RPC framed responses from raw byte data.

    Args:
        data: Raw bytes containing zero or more framed messages

    Returns:
        List of parsed message dictionaries
    """
    frames: List[Dict[str, Any]] = []
    i = 0
    while i < len(data):
        if data[i] == START_BYTE:
            end = data.find(bytes([END_BYTE]), i)
            if end > i:
                frame_content = data[i + 1 : end]
                rs_pos = frame_content.rfind(bytes([RS_BYTE]))
                if rs_pos > 0:
                    json_bytes = frame_content[:rs_pos]
                    crc_hex = frame_content[rs_pos + 1 :]
                    try:
                        expected_crc = int(crc_hex.decode(), 16)
                        if _crc32(json_bytes) == expected_crc:
                            frames.append(json.loads(json_bytes.decode()))
                    except (ValueError, json.JSONDecodeError):
                        pass  # Skip malformed frame
                i = end + 1
                continue
        i += 1
    return frames


# =============================================================================
# High-level RPC Helpers (subprocess-based for firmware)
# =============================================================================

import subprocess
import select
import time


def send_rpc(child: subprocess.Popen, method: str, params: Optional[Dict[str, Any]] = None, msg_id: int = 1) -> None:
    """Send a framed JSON-RPC request to a firmware subprocess.

    Args:
        child: subprocess.Popen object with firmware binary
        method: RPC method name
        params: Optional parameters dict
        msg_id: Message ID for request/response correlation
    """
    msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params or {}, "id": msg_id})
    framed = frame_with_crc(msg)
    child.stdin.write(framed)
    child.stdin.flush()


def read_rpc_responses(child: subprocess.Popen, timeout: float = 2.0) -> List[Dict[str, Any]]:
    """Read and parse RPC responses from a firmware subprocess.

    Args:
        child: subprocess.Popen object
        timeout: How long to wait for data

    Returns:
        List of parsed response dictionaries
    """
    output = b""
    start = time.time()

    # Ensure non-blocking
    os.set_blocking(child.stdout.fileno(), False)

    while time.time() - start < timeout:
        ready, _, _ = select.select([child.stdout], [], [], 0.1)
        if ready:
            chunk = child.stdout.read(4096)
            if chunk:
                output += chunk

    return parse_frames(output)


def rpc_call(child: subprocess.Popen, method: str, params: Optional[Dict[str, Any]] = None,
             msg_id: int = 1, timeout: float = 2.0) -> Optional[Dict[str, Any]]:
    """Send an RPC request and wait for the result response.

    Args:
        child: subprocess.Popen object with firmware binary
        method: RPC method name
        params: Optional parameters dict
        msg_id: Message ID for request/response correlation
        timeout: How long to wait for response

    Returns:
        The result frame dict, or None if not found
    """
    send_rpc(child, method, params, msg_id)

    output = b""
    start = time.time()
    os.set_blocking(child.stdout.fileno(), False)

    while time.time() - start < timeout:
        ready, _, _ = select.select([child.stdout], [], [], 0.1)
        if ready:
            chunk = child.stdout.read(4096)
            if chunk:
                output += chunk
                frames = parse_frames(output)
                # Look for result frame
                for resp in frames:
                    if resp.get("id") == msg_id and ("result" in resp or "error" in resp):
                        return resp

    return None


def spawn_firmware(binary_path: str) -> subprocess.Popen:
    """Spawn a native firmware binary for RPC communication.

    Uses subprocess.Popen with pipes (not pty) since firmware
    expects raw stdin/stdout, not terminal I/O.

    Args:
        binary_path: Path to the native firmware binary

    Returns:
        subprocess.Popen object ready for RPC
    """
    return subprocess.Popen(
        [binary_path],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def get_pid(child) -> int:
    """Get the PID of a child process (useful for lldb attach).

    Works with both subprocess.Popen and pexpect.spawn objects.
    """
    return child.pid


# =============================================================================
# Firmware Binary Paths
# =============================================================================

def _find_project_root() -> Optional[Path]:
    """Find the project root by looking for controller/ directory."""
    # Start from this file's location and walk up
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "controller").is_dir() and (parent / "firmware").is_dir():
            return parent
    return None


def _get_binary_paths() -> Dict[str, Path]:
    """Get paths to native firmware binaries."""
    root = _find_project_root()
    if root is None:
        return {}

    firmware_dir = root / "firmware"
    return {
        "PUMP_BINARY": firmware_dir / "pump/.pio/build/native/program",
        "PIPETTE_BINARY": firmware_dir / "pipette/.pio/build/native/program",
        "XY_BINARY": firmware_dir / "xy-gantry/.pio/build/native/program",
        "GRIPPER_BINARY": firmware_dir / "gripper/.pio/build/native/program",
    }


# =============================================================================
# MCP Tool
# =============================================================================

@mcp.tool()
def pexpect_tool(code: str, timeout: Optional[int] = None) -> str:
    """Execute Python code with pexpect and RPC utilities for firmware debugging.

    Available utilities (pre-imported):
    - pexpect: The pexpect library
    - frame_with_crc(payload): Wrap JSON string in STX/CRC/ETX framing
    - parse_frames(data): Parse framed responses from bytes
    - send_rpc(child, method, params, msg_id): Send framed RPC request
    - read_rpc_responses(child, timeout): Read and parse RPC responses
    - rpc_call(child, method, params, msg_id, timeout): Send RPC and get result
    - spawn_firmware(path): Spawn a firmware binary for RPC
    - get_pid(child): Get PID for lldb attach

    Binary paths (if project found):
    - PUMP_BINARY, PIPETTE_BINARY, XY_BINARY, GRIPPER_BINARY

    Example - Send RPC to firmware:
        child = spawn_firmware(str(XY_BINARY))
        result = rpc_call(child, "ping")
        print(result)
        child.terminate()

    Example - Debug with lldb:
        child = spawn_firmware(str(XY_BINARY))
        pid = get_pid(child)
        print(f"Attach lldb with: lldb -p {pid}")
        # ... send RPCs, set breakpoints in lldb ...

    Args:
        code: Python code to execute
        timeout: Optional timeout in seconds (default 30s)

    Returns:
        The result of code execution
    """
    if not code:
        return "No code provided"

    global pexpect_session, session_globals, TIMEOUT

    # Use provided timeout or global default
    actual_timeout = timeout if timeout is not None else TIMEOUT
    pexpect_timeout = (
        min(actual_timeout - 2, DEFAULT_PEXPECT_TIMEOUT) if actual_timeout > 2 else 1
    )

    # Set up print capture
    captured_output = StringIO()
    original_print = print

    def captured_print(*args, **kwargs):
        kwargs_copy = kwargs.copy()
        kwargs_copy["file"] = captured_output
        original_print(*args, **kwargs_copy)
        original_print(*args, **kwargs)

    # Set up the execution environment with all utilities
    local_vars = session_globals.copy()
    local_vars["pexpect"] = pexpect
    local_vars["subprocess"] = subprocess
    local_vars["os"] = os
    local_vars["select"] = select
    local_vars["time"] = time
    local_vars["print"] = captured_print

    # Add RPC utilities
    local_vars["frame_with_crc"] = frame_with_crc
    local_vars["parse_frames"] = parse_frames
    local_vars["send_rpc"] = send_rpc
    local_vars["read_rpc_responses"] = read_rpc_responses
    local_vars["rpc_call"] = rpc_call
    local_vars["spawn_firmware"] = spawn_firmware
    local_vars["get_pid"] = get_pid

    # Add binary paths
    for name, path in _get_binary_paths().items():
        local_vars[name] = path

    # If we have an active session, make it available as 'child'
    if pexpect_session is not None:
        local_vars["child"] = pexpect_session
        pexpect_session.timeout = pexpect_timeout

    # Set up signal alarm for timeout
    old_handler = signal.signal(signal.SIGALRM, timeout_handler)
    signal.alarm(actual_timeout)

    try:
        # Try to execute as an expression first
        result = eval(code, {"__builtins__": __builtins__}, local_vars)
        _update_globals(local_vars, pexpect_timeout)
        return _format_response(result, captured_output.getvalue())

    except SyntaxError:
        try:
            exec(code, {"__builtins__": __builtins__}, local_vars)
            _update_globals(local_vars, pexpect_timeout)
            return _format_response(
                "Code executed successfully", captured_output.getvalue()
            )

        except Exception as exec_error:
            return _format_response(f"Error: {exec_error}", captured_output.getvalue())

    except TimeoutError as timeout_error:
        tb = traceback.format_exc()
        error_msg = f"Timeout Error: {timeout_error}\n\nTraceback:\n{tb}"
        return _format_response(error_msg, captured_output.getvalue())

    except Exception as eval_error:
        return _format_response(f"Error: {eval_error}", captured_output.getvalue())

    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)


def _format_response(result, log_output):
    """Format the response with RESULT, LOG sections."""
    response_parts = [
        safe_str(result) if result is not None else "",
        "---",
        log_output.strip() if log_output else "(no output)",
    ]
    return "\n".join(response_parts)


def _update_globals(local_vars, pexpect_timeout):
    global pexpect_session
    for key, value in local_vars.items():
        if key not in ["__builtins__", "pexpect", "print",
                       "frame_with_crc", "parse_frames", "send_rpc",
                       "read_rpc_responses", "rpc_call", "spawn_firmware", "get_pid"]:
            session_globals[key] = value
            if key == "child" and isinstance(value, pexpect.spawn):
                pexpect_session = value
                pexpect_session.timeout = pexpect_timeout


def main():
    """Main entry point for the MCP server."""
    mcp.run()


if __name__ == "__main__":
    main()
