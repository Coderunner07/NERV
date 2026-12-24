#!/usr/bin/env python3
"""Tiny HTTPS CONNECT proxy on 127.0.0.1 that caps total download speed, for tools (pip) with no limit option.
throttle.py PORT BYTES_PER_SECOND"""
import asyncio, sys, time

next_free = 0.0


async def pump(reader, writer, rate):
    global next_free
    try:
        while data := await reader.read(32768):
            if rate:
                now = time.monotonic()
                next_free = max(now, next_free) + len(data) / rate
                await asyncio.sleep(next_free - now)
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


async def handle(reader, writer, rate):
    head = await reader.readuntil(b"\r\n\r\n")
    method, target = head.split()[:2]
    host, _, port = target.decode().rpartition(":")
    if method != b"CONNECT" or port != "443":
        writer.close()
        return
    up_reader, up_writer = await asyncio.open_connection(host, 443, limit=65536)
    writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
    await asyncio.gather(pump(reader, up_writer, 0), pump(up_reader, writer, rate))


async def main():
    rate = int(sys.argv[2])
    server = await asyncio.start_server(lambda r, w: handle(r, w, rate), "127.0.0.1", int(sys.argv[1]))
    async with server:
        await server.serve_forever()


asyncio.run(main())
