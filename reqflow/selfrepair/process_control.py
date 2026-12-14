"""Reap owned worker trees, including Windows virtualenv launcher children."""
import asyncio
import os
import subprocess

from reqflow.utils.async_utils import close_subprocess_transport, terminate_subprocess


async def stop_process_tree(process):
    if os.name == "nt" and process.returncode is None:
        # Killing the venv's python.exe launcher alone leaves its real Python
        # child alive with the report/log handles open. Target only our own PID.
        killer = await asyncio.create_subprocess_exec(
            "taskkill", "/PID", str(process.pid), "/T", "/F",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            await asyncio.wait_for(killer.communicate(), 10)
        except asyncio.TimeoutError:
            await terminate_subprocess(killer)
            raise
        finally:
            close_subprocess_transport(killer)
    await terminate_subprocess(process, process_group=True)
