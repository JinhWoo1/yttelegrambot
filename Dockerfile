# Runs the bot on a cloud host, so no computer of your own has to stay on.
FROM denoland/deno:bin AS deno

FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# yt-dlp needs a JavaScript runtime for YouTube.
COPY --from=deno /deno /usr/local/bin/deno

RUN useradd --create-home bot
USER bot
WORKDIR /home/bot/app

RUN python -m venv /home/bot/venv
ENV PATH="/home/bot/venv/bin:$PATH" PYTHONUNBUFFERED=1

COPY --chown=bot requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=bot bot.py ./

# Updating yt-dlp on every start means a restart is enough when YouTube changes.
# "exec" lets the bot receive the host's stop signal and shut down cleanly.
CMD ["sh", "-c", "pip install --no-cache-dir -qU 'yt-dlp[default]' || echo 'Could not update yt-dlp, using the installed version'; exec python bot.py"]
