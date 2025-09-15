import os
import io
import logging
import PIL.Image
import asyncio
import nest_asyncio
import textwrap
from pyrogram import Client, filters, idle
from pyrogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    Poll,
    CallbackQuery
)
from pyrogram.enums import ParseMode, PollType
import google.generativeai as genai

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ========= Configuration Storage =========
class Config:
    def __init__(self):
        self.AUTHORIZED_USERS = {7145991193}
        self.TARGET_CHANNEL = -1002464876558
        self.PREFIX = "[POLL]"
        self.EXPLANATION_LINK = "t.me/link"
        self.EXPLANATION_ENABLED = True

        self.GOOGLE_API_KEYS = [
            "AIzaSyAgzShEWTFbhX22u9e7j6DCgt0KFuC39oo",
            "AIzaSyDp0JOx_K9vh8TD7hmzHuca01SVIZ0X_Jk"
        ]
        self.api_key_index = 0

    def get_next_api_key(self):
        if not self.GOOGLE_API_KEYS or "YOUR_NEW_SECURE_API_KEY" in self.GOOGLE_API_KEYS[0]:
            raise ValueError("Google API keys are not configured properly in Config.")
        key = self.GOOGLE_API_KEYS[self.api_key_index]
        self.api_key_index = (self.api_key_index + 1) % len(self.GOOGLE_API_KEYS)
        logger.info(f"Using API key ending with ...{key[-4:]} for this session.")
        return key

config = Config()

# ========= Bot Setup =========
API_ID = 26400657
API_HASH = "c20ddfa6c36b3fb15cabc735c180f738"
BOT_TOKEN = "8412618569:AAEEtkNqGEzG65ZEu1PzlHaomcweplkAdjc"
MODEL_NAME = "gemini-1.5-flash"

app = Client("mcq_quiz_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

# 'created_polls' is now a dictionary to easily manage individual polls by message ID
created_polls = {}
model_for_session = None

# --- ব্যাখ্যা তৈরির ফাংশন ---
async def generate_complete_explanation(model, question, correct_answer_label, option_text):
    try:
        prompt = textwrap.dedent(f"""
            Generate a complete yet concise explanation for this MCQ in Bangla within 160 characters.
            Question: {question}
            Correct Answer: {correct_answer_label}) {option_text}
            Guidelines: Use Unicode for math notations (e.g., ², ₂). Be direct and informative.
        """)

        response = await asyncio.to_thread(
            model.generate_content,
            prompt,
        )
        return response.text.strip()[:160]
    except Exception as e:
        logger.error(f"Explanation generation error: {e}", exc_info=True)
        return "সঠিক উত্তরটি হলো"

async def is_authorized(user_id):
    return user_id in config.AUTHORIZED_USERS

# ========= Admin Command Handler =========
@app.on_message(filters.command(["01869293233"]))
async def manage_authorized_users(client: Client, message: Message):
    if message.from_user.id not in config.AUTHORIZED_USERS:
         return await message.reply_text("🚫 এই কমান্ড শুধুমাত্র অনুমোদিত ব্যবহারকারীগণ ব্যবহার করতে পারবেন।")

    if len(message.command) < 2:
        user_list = ", ".join(f"`{uid}`" for uid in config.AUTHORIZED_USERS)
        return await message.reply_text(
            f"🔐 অনুমোদিত ব্যবহারকারীগণ:\n{user_list}\n\n"
            "**ব্যবহার:**\n"
            "`/01869293233 add <user_id>`\n"
            "`/01869293233 remove <user_id>`"
        )

    action = message.command[1].lower()
    if len(message.command) < 3:
        return await message.reply_text("❌ User ID প্রয়োজন।")

    try:
        user_id_to_manage = int(message.command[2])
    except ValueError:
        return await message.reply_text("❌ User ID অবশ্যই একটি সংখ্যা হতে হবে।")

    if action == "add":
        config.AUTHORIZED_USERS.add(user_id_to_manage)
        await message.reply_text(f"✅ ব্যবহারকারী `{user_id_to_manage}`-কে যুক্ত করা হয়েছে।")
    elif action == "remove":
        if user_id_to_manage in config.AUTHORIZED_USERS and len(config.AUTHORIZED_USERS) == 1:
            return await message.reply_text("❌ আপনি একমাত্র অ্যাডমিনকে সরাতে পারবেন না।")
        config.AUTHORIZED_USERS.discard(user_id_to_manage)
        await message.reply_text(f"✅ ব্যবহারকারী `{user_id_to_manage}`-কে সরিয়ে দেওয়া হয়েছে।")
    else:
        await message.reply_text("❌ ভুল অ্যাকশন। 'add' অথবা 'remove' ব্যবহার করুন।")


# ========= Settings Handlers =========
async def get_settings_markup_and_text():
    status_text = "অন (AI দিয়ে ব্যাখ্যা তৈরি হবে)" if config.EXPLANATION_ENABLED else "অফ (শুধু লিংক দেখাবে)"
    toggle_button_text = f"❌ ব্যাখ্যা ফিচার অফ করুন" if config.EXPLANATION_ENABLED else f"✅ ব্যাখ্যা ফিচার অন করুন"

    text = (f"⚙️ বর্তমান সেটিংস:\n\n"
            f"• চ্যানেল আইডি: `{config.TARGET_CHANNEL}`\n"
            f"• প্রিফিক্স: `{config.PREFIX}`\n"
            f"• ব্যাখ্যা লিঙ্ক: `{config.EXPLANATION_LINK}`\n"
            f"• ব্যাখ্যা মোড: **{status_text}**")
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton(toggle_button_text, callback_data="toggle_explanation")],
        [InlineKeyboardButton("📢 চ্যানেল আইডি পরিবর্তন", callback_data="set_channel")],
        [InlineKeyboardButton("🏷️ প্রিফিক্স পরিবর্তন", callback_data="set_prefix")],
        [InlineKeyboardButton("🔗 ব্যাখ্যা লিঙ্ক পরিবর্তন", callback_data="set_link")],
        [InlineKeyboardButton("❌ বন্ধ করুন", callback_data="close_settings")]])
    return text, markup

@app.on_message(filters.command(["settings"]))
async def settings_cmd(client: Client, message: Message):
    if not await is_authorized(message.from_user.id): return await message.reply_text("🚫 অননুমোদিত অ্যাক্সেস")
    settings_text, settings_markup = await get_settings_markup_and_text()
    await message.reply_text(settings_text, reply_markup=settings_markup)

@app.on_callback_query(filters.regex(r"^(toggle_explanation|set_channel|set_prefix|set_link|close_settings)$"))
async def handle_settings_callbacks(client: Client, callback: CallbackQuery):
    if not await is_authorized(callback.from_user.id): return await callback.answer("🚫 অননুমোদিত অ্যাক্সেস", show_alert=True)

    action = callback.data

    if action == "toggle_explanation":
        config.EXPLANATION_ENABLED = not config.EXPLANATION_ENABLED
        status_text = "অন" if config.EXPLANATION_ENABLED else "অফ"
        await callback.answer(f"ব্যাখ্যা মোড এখন {status_text}")
        settings_text, settings_markup = await get_settings_markup_and_text()
        await callback.message.edit_text(settings_text, reply_markup=settings_markup)

    elif action in ["set_channel", "set_prefix", "set_link"]:
        prompts = {
            "set_channel": "📢 নতুন চ্যানেল আইডি পাঠান (উদাহরণ: -100123456789):",
            "set_prefix": "🏷️ নতুন প্রিফিক্স পাঠান (উদাহরণ: [QUIZ]):",
            "set_link": "🔗 নতুন ব্যাখ্যা লিঙ্ক পাঠান (উদাহরণ: t.me/yourchannel):"
        }
        await callback.message.edit_text(prompts[action])
        await callback.answer()

    elif action == "close_settings":
        await callback.message.delete()
        await callback.answer("সেটিংস বন্ধ করা হয়েছে")

@app.on_message(filters.private & ~filters.command(["start", "help", "mcq", "send", "settings", "01869293233"]))
async def handle_settings_input(client: Client, message: Message):
    if not await is_authorized(message.from_user.id): return
    if not message.reply_to_message or not message.reply_to_message.from_user.is_self: return

    reply_text = message.reply_to_message.text
    original_message = message.reply_to_message

    if "চ্যানেল আইডি" in reply_text:
        try:
            config.TARGET_CHANNEL = int(message.text.strip())
            await message.reply(f"✅ চ্যানেল আইডি আপডেট: `{config.TARGET_CHANNEL}`")
        except ValueError:
            await message.reply("❌ অবৈধ চ্যানেল আইডি!")
    elif "প্রিফিক্স" in reply_text:
        config.PREFIX = message.text.strip()
        await message.reply(f"✅ প্রিফিক্স আপডেট: `{config.PREFIX}`")
    elif "ব্যাখ্যা লিঙ্ক" in reply_text:
        config.EXPLANATION_LINK = message.text.strip()
        await message.reply(f"✅ ব্যাখ্যা লিঙ্ক আপডেট: `{config.EXPLANATION_LINK}`")

    await original_message.delete()

# ========= MCQ Command =========
@app.on_message(filters.command(["mcq"]))
async def mcq_cmd(client: Client, message: Message):
    global created_polls, model_for_session
    if not await is_authorized(message.from_user.id): return await message.reply_text("🚫 অননুমোদিত অ্যাক্সেস")
    if not message.reply_to_message or not message.reply_to_message.photo: return await message.reply_text("❌ একটি MCQ ছবিতে রিপ্লাই করুন")

    status_msg = await message.reply("🔍 ছবি বিশ্লেষণ করা হচ্ছে...")

    try:
        api_key = config.get_next_api_key()
        genai.configure(api_key=api_key)
        model_for_session = genai.GenerativeModel(MODEL_NAME)

        img_data = await client.download_media(message.reply_to_message, in_memory=True)
        img = PIL.Image.open(io.BytesIO(img_data.getbuffer()))

        prompt = textwrap.dedent("""
            # আউটপুট ফরম্যাট:
            প্রশ্ন: [প্রশ্নের টেক্সট প্রশ্ন নাম্বার ছাড়া]
            ক) [অপশন ক]
            খ) [অপশন খ]
            গ) [অপশন গ]
            ঘ) [অপশন ঘ]
            ঙ) [যদি পঞ্চম অপশন থাকে]
            সঠিক উত্তর: [সঠিক উত্তরের বর্ণ]
            # নিয়মাবলী:
            ১. হুবহু কপি করবে। কোনো অনুবাদ করবে না।
            ২. গাণিতিক চিহ্নের জন্য ইউনিকোড (², ₂) ব্যবহার করবে।
        """)

        response = await asyncio.to_thread(
            model_for_session.generate_content,
            [prompt, img],
        )

        extracted_text = response.text
        question_blocks = []
        current_block = {}
        OPTION_LABELS = ["ক", "খ", "গ", "ঘ", "ঙ"]
        for line in extracted_text.split('\n'):
            line = line.strip()
            if not line: continue
            if line.startswith("প্রশ্ন:"):
                if current_block: question_blocks.append(current_block)
                current_block = {"question": line.replace("প্রশ্ন:", "").strip(), "options": {}, "correct": ""}
            elif line.startswith(tuple(f"{label})" for label in OPTION_LABELS)):
                current_block["options"][line[0]] = line[2:].strip()
            elif line.startswith("সঠিক উত্তর:"):
                current_block["correct"] = line.replace("সঠিক উত্তর:", "").strip()
        if current_block: question_blocks.append(current_block)

        created_polls.clear()

        for block in question_blocks:
            try:
                found_labels = sorted(block.get("options", {}).keys())
                if not found_labels or block['correct'] not in found_labels:
                    logger.warning(f"Skipping poll due to missing options or invalid correct answer: {block}")
                    continue

                correct_option_id = found_labels.index(block['correct'])
                options_list = [f"{label}) {block['options'][label]}" for label in found_labels]
                question_text = f"{config.PREFIX}\n\n{block['question']}"
                
                final_explanation = None
                if config.EXPLANATION_ENABLED:
                    generated_explanation = await generate_complete_explanation(
                        model_for_session,
                        question=block['question'],
                        correct_answer_label=block['correct'],
                        option_text=block['options'].get(block['correct'], '')
                    )
                    final_explanation = f"{generated_explanation}\n\n🔗 {config.EXPLANATION_LINK}"
                else:
                    final_explanation = config.EXPLANATION_LINK

                # Send poll and get the message object
                sent_poll_msg = await client.send_poll(
                    chat_id=message.chat.id,
                    question=question_text,
                    options=options_list,
                    correct_option_id=correct_option_id,
                    type=PollType.QUIZ,
                    explanation=final_explanation,
                    is_anonymous=True
                )

                # Store poll info in the dictionary with message ID as the key
                poll_data = {
                    "question": question_text,
                    "options": options_list,
                    "correct_option_id": correct_option_id,
                    "explanation": final_explanation,
                    "original_block": block, # Store original parsed data for editing
                    "labels": found_labels # Store labels for easy access
                }
                created_polls[sent_poll_msg.id] = poll_data

                # Add Edit/Delete buttons to the poll message
                markup = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("🗑️ ডিলিট", callback_data=f"delete:{sent_poll_msg.id}"),
                        InlineKeyboardButton("✏️ এডিট", callback_data=f"edit:{sent_poll_msg.id}")
                    ]
                ])
                await sent_poll_msg.edit_reply_markup(reply_markup=markup)

                await asyncio.sleep(2)

            except Exception as e:
                logger.error(f"Poll creation error in loop: {e}", exc_info=True)
                await message.reply(f"'{block.get('question', 'একটি প্রশ্ন')}' তৈরিতে ত্রুটি: {e}")
                continue

        await status_msg.edit_text(f"✅ {len(created_polls)}টি পোল তৈরি হয়েছে!\n\n📢 চ্যানেলে পাঠাতে /send দিন")
    
    except Exception as e:
        logger.error(f"MCQ command error: {e}", exc_info=True)
        await status_msg.edit_text("❌ একটি মারাত্মক ত্রুটি হয়েছে! বিস্তারিত জানতে লগ চেক করুন।")


# ========= Edit and Delete Poll Handler =========
@app.on_callback_query(filters.regex(r"^(delete|edit|edit_select):"))
async def handle_poll_actions(client: Client, callback: CallbackQuery):
    if not await is_authorized(callback.from_user.id):
        return await callback.answer("🚫 অননুমোদিত অ্যাক্সেস", show_alert=True)

    action, msg_id_str = callback.data.split(":", 1)
    message_id = int(msg_id_str.split(":")[0])

    if message_id not in created_polls:
        return await callback.answer("❌ এই পোলটি আর উপলব্ধ নেই।", show_alert=True)

    if action == "delete":
        del created_polls[message_id]
        await callback.message.delete()
        await callback.answer("🗑️ পোল ডিলিট করা হয়েছে।", show_alert=True)

    elif action == "edit":
        poll_data = created_polls[message_id]
        buttons = []
        for i, option_text in enumerate(poll_data["options"]):
            # Add a checkmark to the current correct answer
            prefix = "✅ " if i == poll_data["correct_option_id"] else ""
            buttons.append(
                InlineKeyboardButton(
                    f"{prefix}{option_text}",
                    callback_data=f"edit_select:{message_id}:{i}"
                )
            )
        
        # Add a cancel button
        buttons.append(InlineKeyboardButton("❌ বাতিল", callback_data=f"edit_select:{message_id}:cancel"))
        
        edit_markup = InlineKeyboardMarkup([buttons[i:i+1] for i in range(len(buttons))]) # One button per row
        await callback.message.edit_reply_markup(reply_markup=edit_markup)
        await callback.answer("✏️ নতুন সঠিক উত্তর নির্বাচন করুন।")
        
    elif action == "edit_select":
        _, original_msg_id_str, new_index_str = callback.data.split(":")
        original_message_id = int(original_msg_id_str)
        
        # Handle cancellation
        if new_index_str == 'cancel':
            markup = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🗑️ ডিলিট", callback_data=f"delete:{original_message_id}"),
                    InlineKeyboardButton("✏️ এডিট", callback_data=f"edit:{original_message_id}")
                ]
            ])
            await callback.message.edit_reply_markup(reply_markup=markup)
            return await callback.answer("✏️ এডিট বাতিল করা হয়েছে।")

        new_correct_index = int(new_index_str)
        poll_data = created_polls[original_message_id]

        if new_correct_index == poll_data["correct_option_id"]:
            markup = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🗑️ ডিলিট", callback_data=f"delete:{original_message_id}"),
                    InlineKeyboardButton("✏️ এডিট", callback_data=f"edit:{original_message_id}")
                ]
            ])
            await callback.message.edit_reply_markup(reply_markup=markup)
            return await callback.answer("⚠️ এটি পূর্বেই সঠিক উত্তর হিসেবে নির্বাচিত ছিল।", show_alert=True)

        # --- Update Poll ---
        await callback.answer("🔄 পোল আপডেট করা হচ্ছে...", show_alert=False)
        original_block = poll_data["original_block"]
        labels = poll_data["labels"]
        
        # Update correct answer info
        new_correct_label = labels[new_correct_index]
        new_correct_option_text = original_block["options"][new_correct_label]

        # Regenerate explanation
        new_explanation = ""
        if config.EXPLANATION_ENABLED:
            explanation_text = await generate_complete_explanation(
                model_for_session,
                question=original_block['question'],
                correct_answer_label=new_correct_label,
                option_text=new_correct_option_text
            )
            new_explanation = f"{explanation_text}\n\n🔗 {config.EXPLANATION_LINK}"
        else:
            new_explanation = config.EXPLANATION_LINK

        # Delete the old poll message
        await callback.message.delete()
        
        # Remove old entry from created_polls
        del created_polls[original_message_id]

        # Send a new poll with updated info
        new_poll_msg = await client.send_poll(
            chat_id=callback.message.chat.id,
            question=poll_data["question"],
            options=poll_data["options"],
            correct_option_id=new_correct_index,
            type=PollType.QUIZ,
            explanation=new_explanation,
            is_anonymous=True
        )

        # Add new entry to created_polls
        new_poll_data = {
            "question": poll_data["question"],
            "options": poll_data["options"],
            "correct_option_id": new_correct_index,
            "explanation": new_explanation,
            "original_block": original_block,
            "labels": labels
        }
        created_polls[new_poll_msg.id] = new_poll_data

        # Add Edit/Delete buttons to the new poll message
        markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🗑️ ডিলিট", callback_data=f"delete:{new_poll_msg.id}"),
                InlineKeyboardButton("✏️ এডিট", callback_data=f"edit:{new_poll_msg.id}")
            ]
        ])
        await new_poll_msg.edit_reply_markup(reply_markup=markup)


# ========= Other Handlers =========
@app.on_message(filters.command(["send"]))
async def send_to_channel(client: Client, message: Message):
    if not await is_authorized(message.from_user.id): return await message.reply_text("🚫 অননুমোদিত অ্যাক্সেস")
    if not created_polls: return await message.reply_text("❌ কোনো পোল তৈরি করা হয়নি।")

    status_msg = await message.reply(f"📢 `{config.TARGET_CHANNEL}` চ্যানেলে পোল পাঠানো হচ্ছে...")
    success_count = 0
    total_polls = len(created_polls)
    
    # Iterate over the dictionary values to send polls
    for poll_data in list(created_polls.values()):
        try:
            await client.send_poll(
                chat_id=config.TARGET_CHANNEL,
                question=poll_data["question"],
                options=poll_data["options"],
                correct_option_id=poll_data["correct_option_id"],
                type=PollType.QUIZ,
                explanation=poll_data["explanation"],
                is_anonymous=True)
            success_count += 1
            await asyncio.sleep(2)
        except Exception as e:
        