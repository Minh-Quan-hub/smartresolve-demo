import asyncio
import os

import httpx2
from dotenv import load_dotenv
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client

from knowledge_agent import ROOT


MCP_URL = "https://api.githubcopilot.com/mcp/"


def get_github_settings():
    load_dotenv(ROOT / ".env", override=True)

    settings = {
        "token": os.getenv("GITHUB_TOKEN", "").strip(),
        "owner": os.getenv("GITHUB_OWNER", "").strip(),
        "repo": os.getenv("GITHUB_REPO", "").strip(),
    }

    if (
        not settings["token"]
        or settings["token"] == "replace_with_your_github_token"
    ):
        raise ValueError("Add GITHUB_TOKEN to your .env file.")

    if (
        not settings["owner"]
        or settings["owner"] == "replace_with_your_github_username"
    ):
        raise ValueError("Add GITHUB_OWNER to your .env file.")

    if not settings["repo"]:
        raise ValueError("Add GITHUB_REPO to your .env file.")

    return settings


async def require_issue_tool(session, tool_name):
    """Discover the configured issue tool, following MCP pagination."""
    cursor = None
    while True:
        page = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor))
        if any(tool.name == tool_name for tool in page.tools):
            return
        cursor = page.next_cursor
        if not cursor:
            raise RuntimeError(f"GitHub did not expose {tool_name}.")


async def list_repository_issues():
    """Read issues from the configured repository through MCP."""
    settings = get_github_settings()

    headers = {
        "Authorization": f"Bearer {settings['token']}",
        "X-MCP-Toolsets": "issues",
        "X-MCP-Readonly": "true",
    }

    async with asyncio.timeout(60):
        async with httpx2.AsyncClient(
            headers=headers,
            timeout=httpx2.Timeout(40.0, connect=15.0),
            follow_redirects=False,
        ) as http_client:

            async with streamable_http_client(
                MCP_URL,
                http_client=http_client,
            ) as (read_stream, write_stream):

                async with ClientSession(
                    read_stream,
                    write_stream,
                ) as session:

                    await session.initialize()

                    await require_issue_tool(session, "list_issues")

                    result = await session.call_tool(
                        "list_issues",
                        arguments={
                            "owner": settings["owner"],
                            "repo": settings["repo"],
                            "perPage": 5,
                        },
                    )

                    if not isinstance(result, types.CallToolResult) or result.is_error:
                        raise RuntimeError(
                            "GitHub rejected the repository read. "
                            "Check the owner, repository, and "
                            "token permissions."
                        )

                    if result.structured_content is not None:
                        payload = result.structured_content
                    else:
                        payload = [
                            block.text
                            for block in result.content
                            if block.type == "text"
                        ]

                    return {
                        "repository": (
                            f"{settings['owner']}/"
                            f"{settings['repo']}"
                        ),
                        "payload": payload,
                    }


def describe_connection_error(error):
    """Show useful diagnostics without printing credentials."""
    if isinstance(error, BaseExceptionGroup):
        return "; ".join(
            describe_connection_error(child)
            for child in error.exceptions
        )

    if isinstance(error, httpx2.HTTPStatusError):
        return f"HTTP {error.response.status_code}"

    if isinstance(error, (ValueError, RuntimeError)):
        return str(error)

    return type(error).__name__