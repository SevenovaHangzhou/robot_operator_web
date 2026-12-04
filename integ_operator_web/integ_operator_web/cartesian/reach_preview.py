"""Bounded subprocess lifecycle and snapshot fencing for read-only reach jobs."""
import asyncio
import multiprocessing
import time

from .errors import JogError


def same_positions(now, captured):
    return all(type(now.get(n)) in (int, float) and abs(now[n]-v) <= 1e-5 for n, v in captured.items())


async def run(spec, positions, side, valid, *, timeout_s=15.):
    from .reach_estimate import worker
    context = multiprocessing.get_context('spawn')
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=worker, args=(send, spec, positions, side), daemon=True)
    deadline = time.monotonic()+timeout_s
    # Starting spawn serializes the URDF and can wait for a new interpreter.
    # Keep that work off the WebSocket/heartbeat event loop as well.
    starting = asyncio.create_task(asyncio.to_thread(process.start))
    try:
        await asyncio.shield(starting)
        send.close()
        while True:
            if not valid():
                raise JogError('preview_stale', '姿态、模型或运行状态已变化，本次范围估计已取消')
            if time.monotonic() > deadline:
                raise JogError('preview_timeout', '范围估计超时；未显示未经验证的线段')
            if receive.poll():
                try:
                    result = receive.recv()
                except EOFError as exc:
                    raise JogError('preview_failed', '范围估计进程提前退出') from exc
                if not result['ok']:
                    raise JogError(result['error'], result['message'])
                return result
            await asyncio.sleep(.05)
    finally:
        await asyncio.gather(starting, return_exceptions=True)
        send.close()
        receive.close()
        if process.pid is not None:
            if process.is_alive():
                process.terminate()
            await asyncio.to_thread(process.join, 1.)
            if process.is_alive():
                process.kill()
                await asyncio.to_thread(process.join, 1.)
        process.close()
