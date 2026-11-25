# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description: Browser tool demo - Demonstrates web browsing capabilities

This example shows how to use browser tools for web interaction:
1. BrowserTool - Web page navigation and interaction
2. UrlCrawlerTool - URL content extraction
"""
import sys
import os
import asyncio

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from reqflow import Agent, OpenAIChat
from reqflow.tools.browser_tool import BrowserTool
from reqflow.agent.config import PromptConfig


async def main():
    agent = Agent(
        model=OpenAIChat(id="gpt-4o"),
        tools=[BrowserTool()],
        prompt_config=PromptConfig(add_datetime_to_instructions=True),
    )

    print("=" * 60)
    print("Example 1: Visit Webpage")
    print("=" * 60)
    await agent.print_response(
        "访问 https://github.com/shibing624/reqflow 并总结这个项目的主要功能"
    )

    print("\n" + "=" * 60)
    print("Example 2: Search and Browse")
    print("=" * 60)
    await agent.print_response(
        "搜索Python最新版本的发布说明，并总结主要更新内容"
    )


if __name__ == "__main__":
    asyncio.run(main())
