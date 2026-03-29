"""
CMIO Debug API — local HTTP server for live broadcast data access.

Runs alongside the BroadcastReader in the same asyncio event loop.
Enabled via API_ENABLED=true in .env. Writes require API_WRITES_ENABLED=true.

Endpoints:
    GET  /api/health          — liveness, uptime, cycle count
    GET  /api/snapshot         — current sensor state (same as Firestore)
    GET  /api/raw              — all broadcast values (mapped + unmapped)
    GET  /api/raw/{index}      — single broadcast index value
    GET  /api/blocks           — block structure (offsets, sizes)
    POST /api/write            — write parameter (requires API_WRITES_ENABLED)
    POST /api/write_panel      — panel commands: eco_mode, hp_start, hp_stop (requires API_WRITES_ENABLED)
"""

import json
import logging
from typing import Any

from aiohttp import web

logger = logging.getLogger(__name__)


def create_app(reader, transport=None, writes_enabled: bool = False, write_device=None) -> web.Application:
    """Create the aiohttp application with all routes.

    Args:
        reader: BroadcastReader instance (for snapshot, raw data, health)
        transport: GM3SerialTransport instance (needed for writes)
        writes_enabled: Whether POST /api/write is active
        write_device: Pre-registered GM3Device (registered before broadcast loop starts)
    """
    app = web.Application()
    app["reader"] = reader
    app["transport"] = transport
    app["writes_enabled"] = writes_enabled
    app["write_device"] = write_device

    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/snapshot", handle_snapshot)
    app.router.add_get("/api/raw", handle_raw)
    app.router.add_get("/api/raw/{index}", handle_raw_index)
    app.router.add_get("/api/blocks", handle_blocks)

    if writes_enabled:
        app.router.add_post("/api/write", handle_write)
        app.router.add_post("/api/write_panel", handle_write_panel)

    return app


async def handle_health(request: web.Request) -> web.Response:
    """GET /api/health — liveness check with uptime and stats."""
    reader = request.app["reader"]
    return web.json_response(reader.health())


async def handle_snapshot(request: web.Request) -> web.Response:
    """GET /api/snapshot — current mapped sensor state."""
    reader = request.app["reader"]
    return web.json_response(reader.snapshot())


async def handle_raw(request: web.Request) -> web.Response:
    """GET /api/raw — all broadcast values from last cycle."""
    reader = request.app["reader"]
    data = reader.raw_snapshot()
    return web.json_response(data)


async def handle_raw_index(request: web.Request) -> web.Response:
    """GET /api/raw/{index} — single broadcast index value."""
    reader = request.app["reader"]
    try:
        index = int(request.match_info["index"])
    except ValueError:
        return web.json_response({"error": "index must be an integer"}, status=400)

    raw_data = reader._last_cycle_raw.get(index)
    if raw_data is None:
        return web.json_response(
            {"error": f"index {index} not found in last cycle"},
            status=404,
        )

    # Decode the raw value
    import struct
    n = len(raw_data)
    result: dict[str, Any] = {"index": index, "raw_hex": raw_data.hex(), "size": n}

    if n == 1:
        result["byte"] = raw_data[0]
    elif n == 2:
        result["word"] = struct.unpack("<H", raw_data[:2])[0]
        result["signed"] = struct.unpack("<h", raw_data[:2])[0]
    elif n == 4:
        result["float"] = round(struct.unpack("<f", raw_data)[0], 2)
        result["dword"] = struct.unpack("<I", raw_data)[0]
    elif b"\x00" in raw_data:
        null = raw_data.find(b"\x00")
        result["str"] = raw_data[:null].decode("latin-1", errors="replace")

    # Add mapped info
    from gm3.broadcast import BROADCAST_MAP
    mapping = BROADCAST_MAP.get(index)
    if mapping:
        result["mapped_name"] = mapping[0]
        result["mapped_type"] = mapping[1]

    return web.json_response(result)


async def handle_blocks(request: web.Request) -> web.Response:
    """GET /api/blocks — block structure info."""
    reader = request.app["reader"]
    return web.json_response(reader.block_info())


async def handle_write(request: web.Request) -> web.Response:
    """POST /api/write — write a parameter value.

    Body: {"param": "HDWTSetPoint", "value": 45}
       or {"param_id": 103, "value": 45}
    """
    if not request.app["writes_enabled"]:
        return web.json_response(
            {"error": "writes disabled (set API_WRITES_ENABLED=true)"},
            status=403,
        )

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"error": "invalid JSON body"}, status=400)

    value = body.get("value")
    param = body.get("param")
    param_id = body.get("param_id")

    if value is None:
        return web.json_response({"error": "missing 'value' field"}, status=400)
    if param is None and param_id is None:
        return web.json_response(
            {"error": "must provide 'param' (name) or 'param_id' (int)"},
            status=400,
        )

    try:
        device = await _get_write_device(request)
    except Exception as e:
        return web.json_response(
            {"error": f"failed to register write device: {e}"},
            status=500,
        )

    reader = request.app["reader"]

    try:
        async with reader.write_lock:
            if param:
                success = await device.write_param(param, value)
            else:
                # Find slug by param_id
                slug = None
                for s, p in device.device_map.items():
                    if p.id == param_id:
                        slug = s
                        break
                if not slug:
                    return web.json_response(
                        {"error": f"param_id {param_id} not found in device map"},
                        status=404,
                    )
                success = await device.write_param(slug, value)

        return web.json_response({"success": success, "param": param or slug, "value": value})

    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def _get_write_device(request: web.Request):
    """Lazy-init and return the GM3Device for panel/param writes."""
    if request.app["write_device"] is None:
        from cmcu_reader import get_write_device
        device = await get_write_device(request.app["transport"])
        request.app["write_device"] = device
    return request.app["write_device"]


async def handle_write_panel(request: web.Request) -> web.Response:
    """POST /api/write_panel — execute panel-write commands (eco mode, HP start/stop).

    Body: {"command": "eco_mode", "value": "on-1"}
          {"command": "hp_start"}
          {"command": "hp_start", "circuits": [2]}
          {"command": "hp_stop"}
    """
    if not request.app["writes_enabled"]:
        return web.json_response(
            {"error": "writes disabled (set API_WRITES_ENABLED=true)"},
            status=403,
        )

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"error": "invalid JSON body"}, status=400)

    command = body.get("command")
    if not command:
        return web.json_response({"error": "missing 'command' field"}, status=400)

    try:
        device = await _get_write_device(request)
    except Exception as e:
        return web.json_response(
            {"error": f"failed to register write device: {e}"},
            status=500,
        )

    reader = request.app["reader"]

    try:
        async with reader.write_lock:
            if command == "eco_mode":
                value = body.get("value")
                if value not in ("off", "on-1", "on-2"):
                    return web.json_response(
                        {"error": "value must be 'off', 'on-1', or 'on-2'"},
                        status=400,
                    )
                success = await device.set_eco_mode(value)

            elif command == "hp_start":
                circuits = body.get("circuits")
                success = await device.hp_start(circuits)

            elif command == "hp_stop":
                success = await device.hp_stop()

            else:
                return web.json_response(
                    {"error": f"unknown command: {command} (use eco_mode, hp_start, hp_stop)"},
                    status=400,
                )

        return web.json_response({"success": success, "command": command})

    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def start_api(reader, transport, port: int = 8080, writes_enabled: bool = False, write_device=None) -> None:
    """Start the HTTP API server as an asyncio task."""
    app = create_app(reader, transport, writes_enabled, write_device)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info("Debug API started on http://0.0.0.0:%d", port)
