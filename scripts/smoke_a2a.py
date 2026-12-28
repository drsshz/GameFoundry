import asyncio
from gamefoundry.settings import settings
from a2a.client import ClientConfig, create_client
from a2a.helpers import new_text_message
from a2a.types import Role, SendMessageRequest


async def main() -> None:
    client = await create_client(
        agent=str(settings.a2a_url),
        client_config=ClientConfig(streaming=False),
    )

    try:
        message = new_text_message(
            "Get the current game state",
            role=Role.ROLE_USER,
        )
        request = SendMessageRequest(message=message)

        async for response in client.send_message(request):
            print(response)
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())