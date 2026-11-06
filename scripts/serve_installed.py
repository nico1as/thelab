"""Run the installed GPU router manually; Ctrl-C stops its owned processes."""
import asyncio
import signal

from the_lab.config import Settings
from the_lab.inference_catalog import LocalServer


async def main():
    settings = Settings()
    server = LocalServer(settings.data_dir, settings.local_server_port)
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    try:
        await server.ensure()
        print(f'Installed GPU model router ready at {server.base_url}', flush=True)
        await stop.wait()
    finally:
        await server.close()


asyncio.run(main())
