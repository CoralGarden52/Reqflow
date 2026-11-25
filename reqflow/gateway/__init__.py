# -*- coding: utf-8 -*-
"""
@author: evelyn(2193436736@qq.com)
@description: ReqFlow Gateway - FastAPI server + IM bots + cron scheduler.

Requires the [gateway] extras:
    pip install reqflow[gateway]            # FastAPI + IM + cron
    pip install reqflow[telegram]           # + Telegram bot
    pip install reqflow[discord]            # + Discord bot
    pip install reqflow[slack]              # + Slack bot
"""
try:
    import fastapi  # noqa: F401
except ImportError as e:
    raise ImportError(
        "reqflow.gateway requires the [gateway] extras. Install with:\n\n"
        "    pip install reqflow[gateway]            # FastAPI + IM + cron\n"
        "    pip install reqflow[telegram]           # + Telegram bot\n"
        "    pip install reqflow[discord]            # + Discord bot\n"
    ) from e

from reqflow.version import __version__
