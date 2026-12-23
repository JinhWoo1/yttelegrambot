"""Telegram bot that downloads YouTube videos as MP4 or audio as MP3."""

import asyncio
import logging
import os
import re
import shutil
import tempfile
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType, MessageLimit
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

DOWNLOAD_DIR = Path(__file__).resolve().parent / "downloads"

# Telegram bots can upload at most 50 MB, so stop slightly below that.
MAX_UPLOAD_MB = 49
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

MP3_KBPS = 192
UPLOAD_TIMEOUT = 300  # seconds; PTB's default is too short for ~49 MB files
MAX_PENDING_LINKS = 1000  # oldest links are forgotten beyond this


def under(megabytes: int) -> str:
    """Return a yt-dlp filter that rejects formats known to exceed the size.

    Some formats report only an exact or only an approximate size; "<?" lets a
    missing value pass, so whichever one is present decides.
    """
    return f"[filesize<?{megabytes}M][filesize_approx<?{megabytes}M]"


# yt-dlp size filters apply to each stream separately, so every pair adds up to
# 48 MB. Longer videos need a larger share for audio. "/" means "otherwise try".
VIDEO_FORMAT = "/".join(
    [
        f"bv[ext=mp4]{under(40)}+ba[ext=m4a]{under(8)}",
        f"bv[ext=mp4]{under(32)}+ba[ext=m4a]{under(16)}",
        f"bv[ext=mp4]{under(24)}+ba[ext=m4a]{under(24)}",
        f"b[ext=mp4]{under(48)}",
        # Nothing is known to fit: fall back to 720p, then to anything.
        "b[ext=mp4][height<=720]/bv[height<=720]+ba/b",
    ]
)

VIDEO = "v"
AUDIO = "a"

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
)
# httpx logs full request URLs at INFO level, and those contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# YouTube links
# --------------------------------------------------------------------------

URL_RE = re.compile(
    r"(?<![\w.-])(?:https?://)?(?:[\w-]+\.)*(?:youtube\.com|youtu\.be)/\S+",
    re.IGNORECASE,
)
VIDEO_ID_RE = re.compile(r"[\w-]{11}", re.ASCII)
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
SHORT_HOSTS = {"youtu.be", "www.youtu.be"}

# Maps short IDs to URLs: callback_data is limited to 64 bytes, so the buttons
# carry only the ID. Kept in memory, so links are forgotten on restart.
pending_links: dict[str, str] = {}


def extract_video_url(text: str) -> str | None:
    """Return a clean watch URL for the first YouTube video linked in the text.

    Rebuilding the URL from the video ID drops playlist parameters, and
    playlist or channel links, which have no video ID, are rejected.
    """
    for match in URL_RE.finditer(text):
        link = match.group()
        if "://" not in link:
            link = f"https://{link}"
        try:
            parsed = urlparse(link)
        except ValueError:
            continue

        host = (parsed.hostname or "").lower()
        parts = parsed.path.strip("/").split("/")
        video_id = ""
        if host in SHORT_HOSTS:
            video_id = parts[0]
        elif host in YOUTUBE_HOSTS:
            if parts[0] == "watch":
                video_id = parse_qs(parsed.query).get("v", [""])[0]
            elif parts[0] in {"shorts", "live", "embed"} and len(parts) > 1:
                video_id = parts[1]

        # match() rather than fullmatch() tolerates trailing punctuation.
        if id_match := VIDEO_ID_RE.match(video_id):
            return f"https://www.youtube.com/watch?v={id_match.group()}"
    return None


def remember_link(url: str) -> str:
    """Store a URL and return the short ID that refers to it."""
    while len(pending_links) >= MAX_PENDING_LINKS:
        pending_links.pop(next(iter(pending_links)))  # dicts keep insertion order
    link_id = uuid.uuid4().hex[:12]
    pending_links[link_id] = url
    return link_id


# --------------------------------------------------------------------------
# Downloading (blocking code, run in a worker thread)
# --------------------------------------------------------------------------


class UserFacingError(Exception):
    """An error whose message can be shown to the user as is."""


class FileTooLargeError(UserFacingError):
    def __init__(self) -> None:
        super().__init__(
            f"❌ This file is larger than {MAX_UPLOAD_MB} MB, so Telegram won't let "
            "me send it. Try a shorter video."
        )


@dataclass
class Media:
    """A finished download."""

    path: Path
    title: str
    duration: int | None
    width: int | None
    height: int | None


def make_size_guard():
    """Return a yt-dlp progress hook that aborts oversized downloads early."""
    downloaded: dict[str, int] = {}  # video and audio arrive as separate files

    def hook(progress: dict) -> None:
        downloaded[progress["filename"]] = progress.get("downloaded_bytes") or 0
        if sum(downloaded.values()) > MAX_UPLOAD_BYTES:
            raise FileTooLargeError

    return hook


def write_cookies(folder: Path) -> Path | None:
    """Save the optional YOUTUBE_COOKIES setting as a file yt-dlp can read.

    yt-dlp rewrites its cookie file, so each download gets its own copy. It is
    deleted together with the folder.
    """
    cookies = os.getenv("YOUTUBE_COOKIES", "").strip()
    if not cookies:
        return None
    path = folder / "cookies.txt"
    path.touch(mode=0o600)
    path.write_text(cookies + "\n", encoding="utf-8")
    return path


def build_options(kind: str, folder: Path) -> dict:
    """Build the yt-dlp options for a video or audio download."""
    options = {
        "outtmpl": str(folder / "%(title).100B.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "progress_hooks": [make_size_guard()],
        # yt-dlp needs a JavaScript runtime for YouTube; it uses whichever exists.
        "js_runtimes": {"deno": {}, "node": {}},
    }
    if cookie_file := write_cookies(folder):
        options["cookiefile"] = str(cookie_file)
    if kind == AUDIO:
        options["format"] = "bestaudio/best"
        options["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": str(MP3_KBPS),
            }
        ]
    else:
        options["format"] = VIDEO_FORMAT
        # Prefer H.264/AAC, which plays in every Telegram client.
        options["format_sort"] = ["vcodec:h264", "acodec:aac"]
        options["merge_output_format"] = "mp4"
        # Only does work if a fallback format is not already MP4.
        options["postprocessors"] = [
            {"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}
        ]
    return options


def download_media(url: str, kind: str, folder: Path) -> Media:
    """Download a URL into the folder. Blocking: call via asyncio.to_thread()."""
    with YoutubeDL(build_options(kind, folder)) as ydl:
        # Look at the metadata first to reject hopeless requests cheaply.
        info = ydl.extract_info(url, download=False)
        if info.get("is_live"):
            raise UserFacingError("❌ Live streams can't be downloaded.")
        duration = info.get("duration") or 0
        if kind == AUDIO and duration * MP3_KBPS * 1000 / 8 > MAX_UPLOAD_BYTES:
            raise FileTooLargeError

        info = ydl.process_ie_result(info, download=True)

    return Media(
        path=Path(info["requested_downloads"][0]["filepath"]),
        title=info.get("title") or "Untitled",
        duration=int(duration) or None,
        width=info.get("width"),
        height=info.get("height"),
    )


# --------------------------------------------------------------------------
# Telegram handlers
# --------------------------------------------------------------------------

HELP_TEXT = (
    "👋 Hi! I download YouTube videos and audio.\n\n"
    "1. Send me a YouTube link (youtube.com or youtu.be).\n"
    "2. Choose Video (MP4) or Audio (MP3).\n"
    "3. Wait while I download and send the file.\n\n"
    f"Files can be up to {MAX_UPLOAD_MB} MB. Playlists and live streams aren't "
    "supported."
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start."""
    await update.effective_message.reply_text(HELP_TEXT)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Reply to a YouTube link with the format buttons."""
    message = update.effective_message
    url = extract_video_url(message.text)
    if url is None:
        # Stay quiet in groups, where most messages aren't meant for the bot.
        if message.chat.type == ChatType.PRIVATE:
            await message.reply_text(
                "Please send me a link to a single YouTube video "
                "(youtube.com or youtu.be)."
            )
        return

    link_id = remember_link(url)
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "🎬 Video (MP4)", callback_data=f"{VIDEO}:{link_id}"
                ),
                InlineKeyboardButton(
                    "🎵 Audio (MP3)", callback_data=f"{AUDIO}:{link_id}"
                ),
            ]
        ]
    )
    await message.reply_text("Choose a format:", reply_markup=keyboard)


async def send_media(
    context: ContextTypes.DEFAULT_TYPE, chat_id: int, kind: str, media: Media
) -> None:
    """Upload a finished download to the chat."""
    timeouts = {"read_timeout": UPLOAD_TIMEOUT, "write_timeout": UPLOAD_TIMEOUT}
    if kind == AUDIO:
        await context.bot.send_audio(
            chat_id,
            audio=media.path,
            title=media.title,
            duration=media.duration,
            **timeouts,
        )
    else:
        await context.bot.send_video(
            chat_id,
            video=media.path,
            caption=media.title[: MessageLimit.CAPTION_LENGTH],
            duration=media.duration,
            width=media.width,
            height=media.height,
            supports_streaming=True,
            **timeouts,
        )


async def handle_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Download and send the format picked with the inline buttons."""
    query = update.callback_query
    kind, link_id = query.data.split(":", 1)
    # Removing the link before the first await makes double taps harmless.
    url = pending_links.pop(link_id, None)

    # Stops the button's loading spinner. Failing to do so is only cosmetic.
    with suppress(TelegramError):
        await query.answer()

    if url is None:
        # Either a double tap or a button from before a restart. Leave the status
        # message alone if a download is running: it no longer has buttons.
        if query.message and getattr(query.message, "reply_markup", None):
            with suppress(TelegramError):
                await context.bot.send_message(
                    query.message.chat.id,
                    "This button has already been used or has expired. "
                    "If nothing is downloading, please send the link again.",
                )
        return

    folder: Path | None = None
    try:
        # The message that held the buttons becomes the status message.
        await query.edit_message_text("⏳ Downloading...")

        DOWNLOAD_DIR.mkdir(exist_ok=True)
        folder = Path(tempfile.mkdtemp(dir=DOWNLOAD_DIR))
        media = await asyncio.to_thread(download_media, url, kind, folder)

        if media.path.stat().st_size > MAX_UPLOAD_BYTES:
            raise FileTooLargeError

        await query.edit_message_text("📤 Uploading...")
        await send_media(context, query.message.chat.id, kind, media)
    except Exception as error:
        if isinstance(error, UserFacingError):
            text = str(error)
        elif isinstance(error, DownloadError):
            logger.warning("Download failed for %s: %s", url, error)
            if "not a bot" in str(error):
                # YouTube often does this to cloud servers, whatever the video.
                text = (
                    "❌ YouTube is blocking the server I run on, so I can't "
                    "download this right now."
                )
            else:
                text = (
                    "❌ I couldn't download this video. It may be private, "
                    "age-restricted, or unavailable."
                )
        elif isinstance(error, TelegramError):
            logger.exception("Telegram request failed for %s", url)
            text = "❌ I couldn't send the file. Please try again."
        else:
            logger.exception("Unexpected error for %s", url)
            text = "❌ Something went wrong. Please try again."
        with suppress(TelegramError):
            await query.edit_message_text(text)
    else:
        # The media has arrived, so a failed cleanup here isn't an error.
        with suppress(TelegramError):
            await query.delete_message()
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def main() -> None:
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set. Add it to your .env file.")
    if shutil.which("ffmpeg") is None:
        raise SystemExit("FFmpeg was not found. See README.md for how to install it.")

    # By default PTB handles one update at a time, so a download would hold up
    # every other user even though it runs in a thread.
    app = Application.builder().token(token).concurrent_updates(True).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.UpdateType.MESSAGE, handle_text
        )
    )
    app.add_handler(
        CallbackQueryHandler(handle_choice, pattern=rf"^[{VIDEO}{AUDIO}]:")
    )

    logger.info("Bot is running. Press Ctrl+C to stop.")
    app.run_polling()


if __name__ == "__main__":
    main()
