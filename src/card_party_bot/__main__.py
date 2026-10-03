import os

from dotenv import load_dotenv

from .discord_app import CardPartyBot


def main() -> None:
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit("找不到 DISCORD_TOKEN；請複製 .env.example 為 .env 並填入 Bot Token。")
    CardPartyBot().run(token, log_handler=None)


if __name__ == "__main__":
    main()

