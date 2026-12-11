import asyncio
import json

from github_mcp import (
    describe_connection_error,
    list_repository_issues,
)


async def main():
    try:
        result = await list_repository_issues()

        print("\nGitHub MCP connection successful.")
        print(f"Repository: {result['repository']}")

        print("\nIssue response:")
        print(
            json.dumps(
                result["payload"],
                indent=2,
                ensure_ascii=False,
            )
        )

    except Exception as error:
        print("\nGitHub MCP connection failed.")
        print(describe_connection_error(error))


if __name__ == "__main__":
    asyncio.run(main())