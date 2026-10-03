FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CARD_BOT_DB_PATH=/data/card_bot.sqlite3

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && addgroup --system cardbot \
    && adduser --system --ingroup cardbot cardbot \
    && mkdir -p /data \
    && chown -R cardbot:cardbot /data

USER cardbot
VOLUME ["/data"]
EXPOSE 8080

CMD ["python", "-m", "card_party_bot"]
