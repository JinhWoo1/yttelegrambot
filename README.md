# YouTube Telegram Bot

Send the bot a YouTube link and choose **Video (MP4)** or **Audio (MP3)**. It
downloads the file and sends it back to you.

## Windows quick start

1. Download this repository as a ZIP (**Code > Download ZIP**) and extract it.
2. Double-click `install.bat`. It installs Python, FFmpeg and Deno if they are missing,
   asks for your [@BotFather](https://t.me/BotFather) token, and starts the bot.
3. Next time, double-click `start.bat`.

## Run it in the cloud

The `Dockerfile` runs the bot on any host that can run a container all the time. For
example, on [Railway](https://railway.com):

1. Stop any other copy of the bot. Telegram allows only one per token.
2. Sign in with GitHub, create a project, choose **Deploy from GitHub repo**, and pick
   this repository. Railway finds the `Dockerfile` by itself.
3. In the service's **Variables** tab, add `TELEGRAM_BOT_TOKEN` with your token, then
   deploy. Never put the token in the repository.
4. When the logs show `Bot is running`, send the bot a link.

The bot needs no public address or open port. It updates yt-dlp every time it starts.

YouTube blocks many cloud servers. If the bot replies that YouTube is blocking its
server, the bot itself is fine. You can run it on a device on a home connection, or
try signing in with cookies:

1. Create a spare Google account. Don't use your main one, because YouTube may ban it.
2. In a private browser window, sign in to YouTube with the spare account, export the
   cookies in Netscape format (`cookies.txt`), and close the window. The
   [yt-dlp guide](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies)
   explains how.
3. Add the whole file's text as a `YOUTUBE_COOKIES` variable on the host, then deploy.
   Treat it like a password: it gives access to that account.

Cookies expire, so repeat steps 2 and 3 if the block comes back.

The rest of this page covers manual setup on any system.

## Requirements

- Python 3.11 or newer
- [FFmpeg](https://ffmpeg.org/), to merge video and convert audio
- [Deno](https://deno.com/) or [Node.js](https://nodejs.org/) 22 or newer, which yt-dlp needs for YouTube

| System | Install FFmpeg |
| --- | --- |
| Ubuntu / Debian | `sudo apt install ffmpeg` |
| macOS | `brew install ffmpeg` |
| Windows | `winget install Gyan.FFmpeg` |

## Setup

1. Message [@BotFather](https://t.me/BotFather) on Telegram, send `/newbot`, and
   copy the token it gives you.
2. Create a virtual environment and install the dependencies:

   ```bash
   python -m venv .venv
   source .venv/bin/activate   # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```

3. Copy the example settings file and add your token to `.env`:

   ```bash
   cp .env.example .env
   ```

## Run

```bash
python bot.py
```

Open your bot in Telegram, send `/start`, then send it a link.

## Limits

- Files can be up to 49 MB, because Telegram bots can't upload more than 50 MB. For
  MP3s that is about 35 minutes. For videos, the bot picks the best quality that fits.
- Playlists and live streams aren't supported. A video link that includes a playlist
  downloads only that video.
- Links are kept in memory, so buttons sent before a restart stop working.

## Troubleshooting

If downloads that used to work start failing, YouTube has probably changed something.
Update yt-dlp and restart the bot:

```bash
pip install -U "yt-dlp[default]"
```

Only download content you have the right to use.
