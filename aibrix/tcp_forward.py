"""Transparent TCP forwarder for AIBrix timing runs.

Each AIBrix model pod runs this instead of an engine: it listens on :8000 and pipes
bytes to one real vLLM engine on the kind host (TARGET=host:port). The AIBrix gateway
still sees one pod per engine (its own routing, metrics scraping, and health checks go
through unchanged), while inference runs on the host's GPUs. Streaming (SSE) passes
through untouched because nothing is parsed.
"""
import asyncio
import os

LISTEN = int(os.environ.get("PORT", "8000"))
HOST, PORT = os.environ["TARGET"].rsplit(":", 1)


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def handle(cr, cw):
    try:
        ur, uw = await asyncio.open_connection(HOST, int(PORT))
    except OSError:
        cw.close()
        return
    await asyncio.gather(pipe(cr, uw), pipe(ur, cw))


async def main():
    server = await asyncio.start_server(handle, "0.0.0.0", LISTEN)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
