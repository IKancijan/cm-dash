"""
CLI entry point for CMIO one-off commands.

When the CMIO service is running, commands go through the debug API.
When the service is stopped, commands use direct serial access.

Usage:
    ./cmio hp start              Start heat pump
    ./cmio hp stop               Stop heat pump
    ./cmio eco off|on-1|on-2     Set eco mode
    ./cmio snapshot              Current sensor readings
    ./cmio raw [index]           Raw broadcast value(s)
    ./cmio status                Service health check
"""

import asyncio
import json
import os
import sys

from dotenv import load_dotenv


API_BASE = None  # set in main() from .env


def main():
    load_dotenv()

    global API_BASE
    port = os.getenv("API_PORT", "8080")
    API_BASE = f"http://localhost:{port}"

    args = sys.argv[1:]
    if not args:
        _usage()

    cmd = args[0]

    if cmd == "hp" and len(args) >= 2:
        action = args[1]
        if action in ("start", "stop"):
            asyncio.run(_hp_command(action))
        else:
            print(f"Unknown hp action: {action} (use start, stop)")
            sys.exit(1)

    elif cmd == "eco" and len(args) >= 2:
        mode = args[1]
        if mode in ("off", "on-1", "on-2"):
            asyncio.run(_eco_command(mode))
        else:
            print(f"Unknown eco mode: {mode} (use off, on-1, on-2)")
            sys.exit(1)

    elif cmd == "snapshot":
        asyncio.run(_snapshot())

    elif cmd == "raw":
        index = args[1] if len(args) >= 2 else None
        asyncio.run(_raw(index))

    elif cmd == "status":
        asyncio.run(_status())

    else:
        print(f"Unknown command: {' '.join(args)}")
        _usage()


def _usage():
    print("Usage: cmio <command> [args]")
    print()
    print("Commands:")
    print("  hp start        Start heat pump")
    print("  hp stop         Stop heat pump")
    print("  eco off         Eco mode off")
    print("  eco on-1        Eco mode on-1")
    print("  eco on-2        Eco mode on-2")
    print("  snapshot        Current sensor readings")
    print("  raw [index]     Raw broadcast value(s)")
    print("  status          Service health check")
    sys.exit(1)


# ---------------------------------------------------------------------------
# API helpers — try API first, fall back to direct serial
# ---------------------------------------------------------------------------

def _api_available() -> bool:
    """Check if the CMIO service API is reachable."""
    import urllib.request
    try:
        urllib.request.urlopen(f"{API_BASE}/api/health", timeout=2)
        return True
    except Exception:
        return False


def _api_get(path: str) -> dict:
    import urllib.request
    resp = urllib.request.urlopen(f"{API_BASE}{path}", timeout=10)
    return json.loads(resp.read())


def _api_post(path: str, body: dict) -> dict:
    import urllib.request
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    resp = urllib.request.urlopen(req, timeout=10)
    return json.loads(resp.read())


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

async def _hp_command(action: str):
    if _api_available():
        result = _api_post("/api/write_panel", {"command": f"hp_{action}"})
        print(result.get("message", result))
    else:
        transport, device = await _connect_serial()
        try:
            if action == "start":
                await device.hp_start()
            else:
                await device.hp_stop()
            print(f"HP {action} sent (direct serial)")
        finally:
            await transport.close()


async def _eco_command(mode: str):
    if _api_available():
        result = _api_post("/api/write_panel", {"command": "eco_mode", "value": mode})
        print(result.get("message", result))
    else:
        transport, device = await _connect_serial()
        try:
            await device.set_eco_mode(mode)
            print(f"Eco mode set to {mode} (direct serial)")
        finally:
            await transport.close()


async def _snapshot():
    if _api_available():
        data = _api_get("/api/snapshot")
        print(json.dumps(data, indent=2))
    else:
        print("CMIO service not running. Start it first for snapshot data.")
        sys.exit(1)


async def _raw(index=None):
    if _api_available():
        path = f"/api/raw/{index}" if index else "/api/raw"
        data = _api_get(path)
        print(json.dumps(data, indent=2))
    else:
        print("CMIO service not running. Start it first for raw data.")
        sys.exit(1)


async def _status():
    if _api_available():
        data = _api_get("/api/health")
        print(json.dumps(data, indent=2))
    else:
        print("CMIO service not running.")
        sys.exit(1)


# ---------------------------------------------------------------------------
# Direct serial fallback (only for write commands when API is down)
# ---------------------------------------------------------------------------

async def _connect_serial():
    from .gm3.transport import GM3SerialTransport
    from .gm3.device import GM3Device

    port = os.getenv("SERIAL_PORT", "/dev/ttyUSB0")
    transport = GM3SerialTransport(port)
    await transport.connect()
    device = GM3Device(transport)
    await device.register()
    return transport, device


if __name__ == "__main__":
    main()
