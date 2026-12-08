"""Shared arm/head WebSocket result and audit contract."""

import asyncio
import json
import logging
from ..audit import CURRENT_OPERATION, Operation


async def command_reply(ws, endpoint, raw, connection, login, client, audit, prefix, errors):
    try:
        message = json.loads(raw)
        if not isinstance(message, dict) or not isinstance(message.get("type"), str):
            raise ValueError("message must be an object with a type")
    except ValueError:
        await ws.send_json({"type": "result", "id": None, "ok": False, "error": "bad_json"})
        return
    kind, request_id = message.pop("type"), message.pop("id", None)
    operation = Operation(audit, prefix + kind, message, session=login, client=client,
                          request_id=request_id)
    token = CURRENT_OPERATION.set(operation)
    try:
        result = await asyncio.to_thread(endpoint.command, kind, connection, message)
        reply = {"ok": True, **(result or {})}
    except errors as exc:
        reply = {"ok": False, "error": exc.code, "message": exc.message}
    except (KeyError, TypeError, ValueError, OSError) as exc:
        reply = {"ok": False, "error": "bad_request", "message": f"请求参数无效：{exc}"}
    except Exception:
        logging.getLogger(__name__).exception("operator command failed: %s", operation.id)
        reply = {"ok": False, "error": "operation_unknown",
                 "message": "请求异常，结果待确认；请核对设备状态和操作记录，没有自动重试"}
    finally:
        CURRENT_OPERATION.reset(token)
    operation.reply(reply)
    await ws.send_json({"type": "result", "id": request_id, "operation_id": operation.id, **reply})
