import os
import json
import tempfile
import difflib
from dotenv import load_dotenv
from groq import Groq
from gtts import gTTS

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")

groq_client = Groq(api_key=GROQ_API_KEY)

CHAT_MODEL = "llama-3.3-70b-versatile"
WHISPER_MODEL = "whisper-large-v3-turbo"


WELCOME_TEXT = """
👋 Hi! I'm Buddy, your personal English language tutor.

🗣️ Send me voice messages to practice your spoken English.
🎙️ I will check your grammar and pronunciation mistakes and explain them.
😊 With me, you can chat about any topic, anywhere and anytime you want.
"""


START_VOICE_TEXT = """
Hey there! Great to meet you! I’m Buddy, and yep, this is actually my voice!
I’d genuinely love to get to know more about you.
What’s something you’re super into these days?
Maybe you’ve got a hobby or a passion you could tell me about?
Go ahead and send a voice message if you like; it’ll make our chat feel that much more real!
"""


def escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def make_strikethrough_diff(original: str, corrected: str) -> str:
    original_words = original.split()
    corrected_words = corrected.split()

    matcher = difflib.SequenceMatcher(None, original_words, corrected_words)
    result = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            result.extend(escape_html(w) for w in original_words[i1:i2])

        elif tag == "replace":
            wrong = " ".join(original_words[i1:i2])
            right = " ".join(corrected_words[j1:j2])
            if wrong:
                result.append(f"<s>{escape_html(wrong)}</s>")
            if right:
                result.append(f"<b>{escape_html(right)}</b>")

        elif tag == "delete":
            wrong = " ".join(original_words[i1:i2])
            result.append(f"<s>{escape_html(wrong)}</s>")

        elif tag == "insert":
            right = " ".join(corrected_words[j1:j2])
            result.append(f"<b>{escape_html(right)}</b>")

    return " ".join(result)


def groq_chat_json(user_text: str) -> dict:
    system_prompt = """
You are Buddy, a warm English practice buddy.

The user sends spoken English text.
Return ONLY valid JSON.

You must create:
1. corrected_sentence:
   - Correct grammar naturally.
   - Keep user's meaning.
   - Do not over-polish too much.
2. friendly_reply:
   - Reply like a real friend.
   - Do NOT explain grammar.
   - Do NOT say "your mistake is".
   - Ask a natural follow-up question.
3. explanation:
   - Explain mistakes simply.
4. score:
   - Give score out of 100.
   - Include short feedback.

JSON format:
{
  "corrected_sentence": "...",
  "friendly_reply": "...",
  "explanation": "...",
  "score": "..."
}
"""

    response = groq_client.chat.completions.create(
        model=CHAT_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
        temperature=0.7,
    )

    content = response.choices[0].message.content.strip()

    try:
        return json.loads(content)
    except Exception:
        return {
            "corrected_sentence": user_text,
            "friendly_reply": "Oh, I see. Tell me more about that. What happened next?",
            "explanation": "I could not generate a detailed explanation this time.",
            "score": "70/100 — Good effort. Keep speaking more naturally.",
        }


def text_to_voice(text: str) -> str:
    tts = gTTS(text=text, lang="en", slow=False)

    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    tts.save(temp_file.name)
    return temp_file.name


async def send_voice_from_text(update: Update, text: str):
    voice_path = text_to_voice(text)

    with open(voice_path, "rb") as voice:
        await update.message.reply_voice(voice=voice)

    os.remove(voice_path)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_name = update.effective_user.first_name or "there"

    await update.message.reply_text(WELCOME_TEXT)

    await update.message.reply_text(
        f"Hello, {user_name}! I'm Buddy, your English practice buddy! 😊"
    )

    await send_voice_from_text(update, START_VOICE_TEXT)


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🎧 Listening...")

    voice = update.message.voice
    file = await context.bot.get_file(voice.file_id)

    with tempfile.NamedTemporaryFile(delete=False, suffix=".ogg") as temp_audio:
        audio_path = temp_audio.name

    await file.download_to_drive(audio_path)

    with open(audio_path, "rb") as audio_file:
        transcription = groq_client.audio.transcriptions.create(
            file=audio_file,
            model=WHISPER_MODEL,
            response_format="text",
            language="en",
        )

    os.remove(audio_path)

    user_text = str(transcription).strip()

    result = groq_chat_json(user_text)

    corrected_sentence = result.get("corrected_sentence", user_text)
    friendly_reply = result.get("friendly_reply", "Tell me more about that.")
    explanation = result.get("explanation", "No explanation available.")
    score = result.get("score", "No score available.")

    correction_text = make_strikethrough_diff(user_text, corrected_sentence)

    context.user_data["last_explanation"] = explanation
    context.user_data["last_score"] = score

    keyboard = [
        [
            InlineKeyboardButton("Explain", callback_data="explain"),
            InlineKeyboardButton("Score", callback_data="score"),
        ],
        [
            InlineKeyboardButton("Text", callback_data="show_text"),
            InlineKeyboardButton("Help", callback_data="help"),
        ],
    ]

    await update.message.reply_text(
        f"💡 {correction_text}",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )

    await send_voice_from_text(update, friendly_reply)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_text = update.message.text

    result = groq_chat_json(user_text)

    corrected_sentence = result.get("corrected_sentence", user_text)
    friendly_reply = result.get("friendly_reply", "Tell me more about that.")
    explanation = result.get("explanation", "No explanation available.")
    score = result.get("score", "No score available.")

    correction_text = make_strikethrough_diff(user_text, corrected_sentence)

    context.user_data["last_explanation"] = explanation
    context.user_data["last_score"] = score

    keyboard = [
        [
            InlineKeyboardButton("Explain", callback_data="explain"),
            InlineKeyboardButton("Score", callback_data="score"),
        ]
    ]

    await update.message.reply_text(
        f"💡 {correction_text}",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )

    await send_voice_from_text(update, friendly_reply)


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "explain":
        explanation = context.user_data.get(
            "last_explanation",
            "No explanation available yet. Send a voice message first.",
        )
        await query.message.reply_text(f"📘 Explanation:\n\n{explanation}")

    elif query.data == "score":
        score = context.user_data.get(
            "last_score",
            "No score available yet. Send a voice message first.",
        )
        await query.message.reply_text(f"⭐ Score:\n\n{score}")

    elif query.data == "help":
        await query.message.reply_text(WELCOME_TEXT)

    elif query.data == "show_text":
        await query.message.reply_text(
            "Send me a voice message, and I’ll convert it into text, correct it, and reply like a friend."
        )


def main():
    if not TELEGRAM_BOT_TOKEN:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN in .env")

    if not GROQ_API_KEY:
        raise ValueError("Missing GROQ_API_KEY in .env")

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(button_handler))

    print("Buddy bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()