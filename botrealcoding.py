import asyncio
import logging
import json
import os
import sqlite3
import time
from datetime import datetime

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes
from telethon import TelegramClient
from telethon.tl.functions.channels import JoinChannelRequest, LeaveChannelRequest
from telethon.tl.functions.messages import ImportChatInviteRequest, SendReactionRequest, GetBotCallbackAnswerRequest
from telethon.tl.types import ReactionEmoji, PeerChannel
from telethon.errors import SessionPasswordNeededError, FloodWaitError
from telethon.sessions import StringSession

# ========== MONGODB SETUP (PERMANENT STORAGE) ==========
from pymongo import MongoClient

# 🔴 APNI MONGODB URI YAHAN DALO 🔴
MONGO_URI = "mongodb+srv://hetsojitra307_db_user:RjscbTjNPPgW7y6x@cluster0.xxxxx.mongodb.net/?retryWrites=true&w=majority"

try:
    mongo_client = MongoClient(MONGO_URI)
    db = mongo_client['telegram_bot']
    accounts_collection = db['accounts']
    users_collection = db['users']
    campaigns_collection = db['campaigns']
    campaign_logs_collection = db['campaign_logs']
    settings_collection = db['settings']
    print("✅ MongoDB Connected Successfully!")
except Exception as e:
    print(f"⚠️ MongoDB Error: {e}")
    print("Bot will continue but accounts won't be saved permanently!")

# ========== CONFIGURATION ==========
BOT_TOKEN = "8844627283:AAEXrWPuumux16WEOKXMrs5N_0u_mmZ9Lms"
API_ID = 34627198
API_HASH = "718657620d5518e011a96af50d1c726d"
OWNER_ID = 6424957214

# ========== ACCOUNT FUNCTIONS (MONGODB) ==========
def load_accounts(user_id):
    """Load accounts from MongoDB - NEVER DELETES"""
    try:
        accounts = list(accounts_collection.find({'user_id': user_id}))
        for acc in accounts:
            acc['_id'] = str(acc['_id'])
        return accounts
    except:
        return []

def save_accounts(user_id, accounts):
    """Save accounts to MongoDB - PERMANENT"""
    try:
        accounts_collection.delete_many({'user_id': user_id})
        for acc in accounts:
            acc['user_id'] = user_id
            accounts_collection.insert_one(acc)
        return True
    except:
        return False

def load_all_accounts_from_all_users():
    """For admin - get all accounts from ALL users"""
    try:
        accounts = list(accounts_collection.find({}))
        for acc in accounts:
            acc['_id'] = str(acc['_id'])
        return accounts
    except:
        return []

def load_campaigns(user_id):
    try:
        campaigns = list(campaigns_collection.find({'user_id': user_id}).sort('timestamp', -1).limit(50))
        for c in campaigns:
            c['_id'] = str(c['_id'])
        return campaigns
    except:
        return []

def save_campaign(user_id, campaign):
    try:
        campaign['user_id'] = user_id
        campaign['timestamp'] = str(datetime.now())
        campaigns_collection.insert_one(campaign)
    except:
        pass

def save_campaign_log(user_id, username, action, target, accounts_used, success_count, failed_count):
    try:
        log = {
            'user_id': user_id,
            'username': username,
            'action': action,
            'target': target,
            'accounts_used': accounts_used,
            'success_count': success_count,
            'failed_count': failed_count,
            'timestamp': str(datetime.now())
        }
        campaign_logs_collection.insert_one(log)
    except:
        pass

def load_settings(user_id):
    try:
        setting = settings_collection.find_one({'user_id': user_id})
        if setting:
            return {'delay': setting.get('delay', 1.0)}
        return {'delay': 1.0}
    except:
        return {'delay': 1.0}

def save_settings(user_id, settings_data):
    try:
        settings_collection.update_one(
            {'user_id': user_id},
            {'$set': {'delay': settings_data.get('delay', 1.0)}},
            upsert=True
        )
    except:
        pass

def is_admin(user_id):
    if user_id == OWNER_ID:
        return True
    try:
        user = users_collection.find_one({'user_id': user_id})
        return user and user.get('is_admin', 0) == 1
    except:
        return False

def make_admin(user_id):
    try:
        users_collection.update_one(
            {'user_id': user_id},
            {'$set': {'is_admin': 1}},
            upsert=True
        )
    except:
        pass

def get_all_users():
    try:
        users = list(users_collection.find({}).sort('joined_date', -1))
        result = []
        for u in users:
            result.append((
                u.get('user_id'),
                u.get('username', ''),
                u.get('first_name', ''),
                u.get('joined_date', ''),
                u.get('is_admin', 0)
            ))
        return result
    except:
        return []

def init_db():
    try:
        accounts_collection.create_index('user_id')
        users_collection.create_index('user_id')
        print("✅ Database indexes created")
    except:
        pass

async def send_notification_to_owner(context, user_id, username, action, target, accounts_used, success_count, failed_count, is_owner_action=False):
    if is_owner_action:
        notification_text = f"""👑 **OWNER CAMPAIGN EXECUTED**
━━━━━━━━━━━━━━━━━━━━━━

👤 **By:** Owner (You)
⚡ **Action:** `{action}`
🎯 **Target:** `{target}`
📊 **Accounts Used:** {accounts_used}
✅ **Success:** {success_count}
❌ **Failed:** {failed_count}
⏰ **Time:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"""
    else:
        notification_text = f"""🔔 **NEW CAMPAIGN ALERT!**
━━━━━━━━━━━━━━━━━━━━━━

👤 **User:** `{user_id}`
📛 **Username:** @{username if username else 'No username'}
⚡ **Action:** `{action}`
🎯 **Target:** `{target}`
📊 **Accounts Used:** {accounts_used}
✅ **Success:** {success_count}
❌ **Failed:** {failed_count}
⏰ **Time:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"""
    
    try:
        await context.bot.send_message(chat_id=OWNER_ID, text=notification_text, parse_mode='Markdown')
    except:
        pass

ACTIVE_CLIENTS = {}
PENDING_OTP = {}
PENDING_2FA = {}
WAITING_FOR = {}
PENDING_CAMPAIGN = {}

async def is_account_live(account):
    try:
        client = await get_client(account)
        if client:
            me = await client.get_me()
            return True
        return False
    except Exception:
        return False

async def get_client(account):
    phone = account.get('phone')
    session_path = account.get('session')
    session_string = account.get('session_string')
    
    if phone and phone in ACTIVE_CLIENTS:
        client = ACTIVE_CLIENTS[phone]
        try:
            if client.is_connected():
                me = await client.get_me()
                return client
            else:
                await client.connect()
                me = await client.get_me()
                return client
        except:
            ACTIVE_CLIENTS.pop(phone, None)
            return None
    
    if session_string:
        try:
            client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
            await client.connect()
            me = await client.get_me()
            if me:
                ACTIVE_CLIENTS[me.phone] = client
                return client
        except:
            pass
    
    if session_path and os.path.exists(f"{session_path}.session"):
        try:
            client = TelegramClient(session_path, API_ID, API_HASH)
            await client.connect()
            me = await client.get_me()
            if me:
                ACTIVE_CLIENTS[me.phone] = client
                return client
        except:
            pass
    
    return None

# ========== CANCEL BUTTON HANDLER ==========
async def cancel_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cancel button - clears everything and returns to main menu"""
    query = update.callback_query
    await query.answer()
    
    user_id = query.from_user.id
    
    WAITING_FOR.pop(user_id, None)
    PENDING_OTP.pop(user_id, None)
    PENDING_2FA.pop(user_id, None)
    PENDING_CAMPAIGN.pop(user_id, None)
    
    context.user_data.pop('campaign_action', None)
    context.user_data.pop('campaign_accounts', None)
    context.user_data.pop('dm_target', None)
    context.user_data.pop('dm_accounts', None)
    context.user_data.pop('dm_is_owner', None)
    context.user_data.pop('dm_is_admin', None)
    context.user_data.pop('dm_action', None)
    context.user_data.pop('dm_link', None)
    
    await query.edit_message_text("❌ Operation cancelled.\n\nReturning to main menu...")
    await show_main_menu(update, context)

# ========== MAIN MENU WITH COLOUR BUTTONS ==========
async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    first_name = update.effective_user.first_name or "User"
    admin = is_admin(user_id)
    
    if admin:
        all_accounts = load_all_accounts_from_all_users()
        active_count = 0
        for acc in all_accounts:
            if await is_account_live(acc):
                active_count += 1
        accounts_text = f"📊 TOTAL ACCOUNTS (ALL USERS): {len(all_accounts)}\n🟢 Active: {active_count}\n🔴 Dead: {len(all_accounts)-active_count}"
    else:
        accounts = load_accounts(user_id)
        active_count = 0
        for acc in accounts:
            if await is_account_live(acc):
                active_count += 1
        accounts_text = f"📊 Your Accounts: {len(accounts)}\n🟢 Active: {active_count}\n🔴 Dead: {len(accounts)-active_count}"
    
    keyboard = [
        [InlineKeyboardButton("🟢 Add Account", callback_data="add_account"), 
         InlineKeyboardButton("🔵 My Accounts", callback_data="my_accounts")],
        [InlineKeyboardButton("🔥 New Campaign", callback_data="new_campaign"), 
         InlineKeyboardButton("🟡 My Campaigns", callback_data="my_campaigns")],
        [InlineKeyboardButton("🟣 Scheduled", callback_data="scheduled"), 
         InlineKeyboardButton("🟠 My Stats", callback_data="my_stats")],
        [InlineKeyboardButton("⚪ Settings", callback_data="settings"), 
         InlineKeyboardButton("❤️ My Profile", callback_data="profile")],
        [InlineKeyboardButton("🔵 Help & Guide", callback_data="help"), 
         InlineKeyboardButton("🟢 Support", callback_data="support")],
    ]
    
    if admin:
        keyboard.insert(0, [InlineKeyboardButton("👑 ADMIN PANEL", callback_data="admin_panel")])
    
    text = f"""**Welcome back, {first_name}!** 🎉

**Auto Voter - Telegram Automation Bot**

React • Vote • View • Join • DM
Fast, reliable & smart Telegram automation

{accounts_text}

**Choose an option:**"""
    
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    username = update.effective_user.username or ""
    first_name = update.effective_user.first_name or ""
    
    try:
        users_collection.update_one(
            {'user_id': user_id},
            {'$set': {
                'username': username,
                'first_name': first_name,
                'joined_date': str(datetime.now()),
                'is_admin': 1 if user_id == OWNER_ID else 0
            }},
            upsert=True
        )
    except:
        pass
    
    await show_main_menu(update, context)

# ========== ADD ACCOUNT MENU WITH CANCEL BUTTON ==========
async def add_account_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("📱 Phone + OTP", callback_data="add_phone_otp")],
        [InlineKeyboardButton("🔑 Session String", callback_data="add_session_string")],
        [InlineKeyboardButton("📦 Bulk Sessions", callback_data="add_bulk_sessions")],
        [InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")],
    ]
    text = "📱 **Add Telegram Account**\n\nHow would you like to add an account?"
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def add_phone_otp(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    WAITING_FOR[user_id] = 'phone'
    
    keyboard = [[InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")]]
    
    await update.callback_query.edit_message_text(
        "📱 **Phone + OTP**\n\nSend phone number with country code:\n\n"
        "**Examples:**\n• `+919876543210` (India)\n• `+6285353549653` (Indonesia)",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def handle_phone(update: Update, context: ContextTypes.DEFAULT_TYPE, phone: str):
    user_id = update.effective_user.id
    phone = phone.strip().replace(" ", "")
    
    if not phone.startswith('+'):
        await update.message.reply_text("❌ Phone number must start with +")
        return
    
    accounts = load_accounts(user_id)
    for acc in accounts:
        if acc.get('phone') == phone:
            await update.message.reply_text("❌ This account is already added!")
            return
    
    status = await update.message.reply_text("📱 Sending OTP request...")
    
    try:
        session_path = f"sessions/user_{user_id}_{int(time.time())}"
        os.makedirs("sessions", exist_ok=True)
        client = TelegramClient(session_path, API_ID, API_HASH)
        await client.connect()
        sent = await client.send_code_request(phone)
        
        PENDING_OTP[user_id] = {
            'client': client,
            'phone': phone,
            'hash': sent.phone_code_hash,
            'session': session_path
        }
        await status.edit_text("✅ OTP sent! Enter the 5-digit code:")
    except Exception as e:
        await status.edit_text(f"❌ Error: {str(e)[:100]}")

async def verify_otp(update: Update, context: ContextTypes.DEFAULT_TYPE, code: str):
    user_id = update.effective_user.id
    if user_id not in PENDING_OTP:
        await update.message.reply_text("❌ No pending OTP!")
        return
    
    data = PENDING_OTP[user_id]
    status = await update.message.reply_text("🔐 Verifying OTP...")
    
    try:
        await data['client'].sign_in(phone=data['phone'], code=code, phone_code_hash=data['hash'])
        me = await data['client'].get_me()
        
        account = {
            'phone': data['phone'], 'session': data['session'], 'username': me.username or 'No username',
            'user_id': me.id, 'first_name': me.first_name or '', 'added_date': str(datetime.now()), 'type': 'phone_otp'
        }
        accounts = load_accounts(user_id)
        accounts.append(account)
        save_accounts(user_id, accounts)
        ACTIVE_CLIENTS[data['phone']] = data['client']
        del PENDING_OTP[user_id]
        await status.edit_text(f"✅ Account added!\n👤 @{account['username']}\n📱 {data['phone']}")
    except SessionPasswordNeededError:
        PENDING_2FA[user_id] = {'client': data['client'], 'phone': data['phone'], 'session': data['session']}
        del PENDING_OTP[user_id]
        await status.edit_text("🔐 2FA enabled! Send your password:")
    except Exception as e:
        await status.edit_text(f"❌ Error: {str(e)[:100]}")

async def verify_2fa(update: Update, context: ContextTypes.DEFAULT_TYPE, password: str):
    user_id = update.effective_user.id
    if user_id not in PENDING_2FA:
        await update.message.reply_text("❌ No pending 2FA!")
        return
    
    data = PENDING_2FA[user_id]
    status = await update.message.reply_text("🔐 Verifying 2FA...")
    
    try:
        await data['client'].sign_in(password=password)
        me = await data['client'].get_me()
        account = {
            'phone': data['phone'], 'session': data['session'], 'username': me.username or 'No username',
            'user_id': me.id, 'first_name': me.first_name or '', 'added_date': str(datetime.now()), 'type': 'phone_otp'
        }
        accounts = load_accounts(user_id)
        accounts.append(account)
        save_accounts(user_id, accounts)
        ACTIVE_CLIENTS[data['phone']] = data['client']
        del PENDING_2FA[user_id]
        await status.edit_text(f"✅ 2FA Account added!\n👤 @{account['username']}")
    except Exception as e:
        await status.edit_text(f"❌ Error: {str(e)[:100]}")

async def add_session_string(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    WAITING_FOR[user_id] = 'session_string'
    
    keyboard = [[InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")]]
    
    await update.callback_query.edit_message_text(
        "🔑 **Session String**\n\nSend your Telethon session string.",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def handle_session_string(update: Update, context: ContextTypes.DEFAULT_TYPE, session_str: str):
    user_id = update.effective_user.id
    status = await update.message.reply_text("🔐 Connecting...")
    try:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH)
        await client.connect()
        if not await client.is_user_authorized():
            await status.edit_text("❌ Invalid session string!")
            return
        me = await client.get_me()
        phone = me.phone if me.phone else f"user_{me.id}"
        accounts = load_accounts(user_id)
        for acc in accounts:
            if acc.get('phone') == phone:
                await status.edit_text(f"❌ Already added!")
                return
        session_path = f"sessions/user_{user_id}_{int(time.time())}"
        os.makedirs("sessions", exist_ok=True)
        with open(f"{session_path}.session_string", 'w') as f:
            f.write(session_str)
        account = {
            'phone': phone, 'session': session_path, 'session_string': session_str,
            'username': me.username or 'No username', 'user_id': me.id,
            'first_name': me.first_name or '', 'added_date': str(datetime.now()), 'type': 'session_string'
        }
        accounts.append(account)
        save_accounts(user_id, accounts)
        ACTIVE_CLIENTS[phone] = client
        await status.edit_text(f"✅ Account added!\n👤 @{account['username']}\n📱 {phone}")
    except Exception as e:
        await status.edit_text(f"❌ Error: {str(e)[:100]}")

async def add_bulk_sessions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    WAITING_FOR[user_id] = 'bulk_sessions'
    
    keyboard = [[InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")]]
    
    await update.callback_query.edit_message_text(
        "📦 **Bulk Sessions**\n\nSend multiple session strings (one per line):",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def handle_bulk_sessions(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
    user_id = update.effective_user.id
    lines = text.strip().split('\n')
    session_strings = [s.strip() for s in lines if s.strip()]
    status = await update.message.reply_text(f"📦 Processing {len(session_strings)} sessions...")
    added = 0
    for session_str in session_strings:
        try:
            client = TelegramClient(StringSession(session_str), API_ID, API_HASH)
            await client.connect()
            if not await client.is_user_authorized():
                continue
            me = await client.get_me()
            phone = me.phone if me.phone else f"user_{me.id}"
            accounts = load_accounts(user_id)
            already = False
            for acc in accounts:
                if acc.get('phone') == phone:
                    already = True
                    break
            if already:
                continue
            session_path = f"sessions/user_{user_id}_{int(time.time())}_{added}"
            with open(f"{session_path}.session_string", 'w') as f:
                f.write(session_str)
            account = {
                'phone': phone, 'session': session_path, 'session_string': session_str,
                'username': me.username or 'No username', 'user_id': me.id,
                'first_name': me.first_name or '', 'added_date': str(datetime.now()), 'type': 'bulk_session'
            }
            accounts.append(account)
            save_accounts(user_id, accounts)
            ACTIVE_CLIENTS[phone] = client
            added += 1
        except:
            pass
        await asyncio.sleep(0.5)
    await status.edit_text(f"✅ Added {added}/{len(session_strings)} accounts!")

# ==================== MY ACCOUNTS ====================
async def my_accounts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    is_owner_or_admin = is_admin(user_id)
    
    if is_owner_or_admin:
        all_accounts = load_all_accounts_from_all_users()
        live = []
        expired = []
        for a in all_accounts:
            if await is_account_live(a):
                live.append(a)
            else:
                expired.append(a)
        
        context.user_data['admin_all_accounts'] = all_accounts
        
        text = f"📋 **My Accounts – Live/Working**\n━━━━━━━━━━━━━━━━━━━━━━\n\n**Total:** {len(live)}\n\n"
        for a in live[:20]:
            text += f"👤 @{a.get('username', 'No username')}\n📱 `{a['phone']}`\n👑 Owner: `{a.get('real_owner')}`\n\n"
        
        keyboard = [
            [InlineKeyboardButton(f"🟢 Live Accounts ({len(live)})", callback_data="admin_view_live"),
             InlineKeyboardButton(f"🔴 Expired ({len(expired)})", callback_data="admin_view_expired")],
            [InlineKeyboardButton("🗑️ Remove", callback_data="admin_remove_prompt"),
             InlineKeyboardButton("🗑️ REMOVE ALL", callback_data="admin_remove_all_prompt")],
            [InlineKeyboardButton("➕ Add Another", callback_data="add_account")],
            [InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")],
        ]
    else:
        accounts = load_accounts(user_id)
        live = []
        expired = []
        for a in accounts:
            if await is_account_live(a):
                live.append(a)
            else:
                expired.append(a)
        
        context.user_data['user_accounts'] = accounts
        
        text = f"📋 **My Accounts – Live/Working**\n━━━━━━━━━━━━━━━━━━━━━━\n\n**Total:** {len(live)}\n\n"
        for a in live[:20]:
            text += f"👤 @{a.get('username', 'No username')}\n📱 `{a['phone']}`\n\n"
        
        keyboard = [
            [InlineKeyboardButton(f"🟢 Live Accounts ({len(live)})", callback_data="user_view_live"),
             InlineKeyboardButton(f"🔴 Expired ({len(expired)})", callback_data="user_view_expired")],
            [InlineKeyboardButton("🗑️ Remove", callback_data="user_remove_prompt"),
             InlineKeyboardButton("🗑️ REMOVE ALL", callback_data="user_remove_all_prompt")],
            [InlineKeyboardButton("➕ Add Another", callback_data="add_account")],
            [InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")],
        ]
    
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

# ==================== ADMIN PANEL ====================
async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    if not is_admin(user_id):
        await update.callback_query.answer("❌ Only Admins!", show_alert=True)
        return
    
    is_owner = (user_id == OWNER_ID)
    
    keyboard = []
    
    if is_owner:
        keyboard.append([InlineKeyboardButton("👑 MAKE ADMIN", callback_data="admin_make")])
        keyboard.append([InlineKeyboardButton("📋 ALL USERS", callback_data="admin_all_users")])
    
    keyboard.append([InlineKeyboardButton("📊 BOT STATS", callback_data="admin_stats")])
    keyboard.append([InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")])
    
    text = f"👑 **ADMIN PANEL**\n━━━━━━━━━━━━━━━━━━━━━━\n\nWelcome Admin!\n\nSelect an option:"
    
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def admin_make_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    if user_id != OWNER_ID:
        await update.callback_query.answer("❌ Only Owner!", show_alert=True)
        return
    
    WAITING_FOR[user_id] = 'make_admin'
    
    keyboard = [[InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")]]
    
    await update.callback_query.edit_message_text(
        "👑 **MAKE ADMIN**\n\nSend the user ID to make admin:\n\nExample: `123456789`",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def handle_make_admin(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
    user_id = update.effective_user.id
    if user_id != OWNER_ID:
        await update.message.reply_text("❌ Only Owner!")
        return
    
    try:
        target = int(text.strip())
        make_admin(target)
        await update.message.reply_text(f"✅ User `{target}` is now an ADMIN!", parse_mode='Markdown')
    except:
        await update.message.reply_text("❌ Invalid user ID!")

async def admin_all_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    if user_id != OWNER_ID:
        await update.callback_query.answer("❌ Only Owner!", show_alert=True)
        return
    
    users = get_all_users()
    
    if not users:
        await update.callback_query.edit_message_text("📭 No users found!")
        return
    
    text = "👥 **ALL USERS**\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for u in users:
        uid, username, first_name, joined_date, is_admin_user = u
        accounts = load_accounts(uid)
        admin_badge = "👑 ADMIN" if is_admin_user else "👤 USER"
        text += f"**{admin_badge}**\n"
        text += f"🆔 ID: `{uid}`\n"
        text += f"📛 Name: {first_name or 'Unknown'}\n"
        text += f"📝 Username: @{username or 'No username'}\n"
        text += f"📱 Accounts: {len(accounts)}\n"
        text += f"📅 Joined: {joined_date[:10] if joined_date else 'Unknown'}\n"
        text += "━━━━━━━━━━━━━━━━━━━━━━\n"
    
    keyboard = [[InlineKeyboardButton("🔙 BACK", callback_data="admin_panel")]]
    await update.callback_query.edit_message_text(text[:4000], reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def admin_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    if not is_admin(user_id):
        await update.callback_query.answer("❌ Only Admin!", show_alert=True)
        return
    
    all_accounts = load_all_accounts_from_all_users()
    
    total_users = len(get_all_users())
    total_admins = len([u for u in get_all_users() if u[4] == 1])
    
    total_campaigns = 0
    try:
        total_campaigns = campaigns_collection.count_documents({})
    except:
        pass
    
    text = f"""📊 **BOT STATISTICS**
━━━━━━━━━━━━━━━━━━━━━━

👥 **USERS:**
   • Total: {total_users}
   • Admins: {total_admins}

📱 **ACCOUNTS:**
   • Total: {len(all_accounts)}

📁 **CAMPAIGNS:**
   • Total: {total_campaigns}

🟢 **Bot Status:** Running"""
    
    keyboard = [[InlineKeyboardButton("🔙 BACK", callback_data="admin_panel")]]
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def admin_view_live(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    all_accounts = context.user_data.get('admin_all_accounts', [])
    live = []
    for a in all_accounts:
        if await is_account_live(a):
            live.append(a)
    
    text = f"📋 **Live Accounts**\n━━━━━━━━━━━━━━━━━━━━━━\n\n**Total:** {len(live)}\n\n"
    for a in live[:20]:
        text += f"👤 @{a.get('username', 'No username')}\n📱 `{a['phone']}`\n👑 Owner: `{a.get('real_owner')}`\n\n"
    
    keyboard = [
        [InlineKeyboardButton("🔴 View Expired", callback_data="admin_view_expired")],
        [InlineKeyboardButton("🗑️ Remove", callback_data="admin_remove_prompt")],
        [InlineKeyboardButton("🔙 Back", callback_data="my_accounts")],
    ]
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def admin_view_expired(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    all_accounts = context.user_data.get('admin_all_accounts', [])
    expired = []
    for a in all_accounts:
        if not await is_account_live(a):
            expired.append(a)
    
    text = f"📋 **Expired Accounts**\n━━━━━━━━━━━━━━━━━━━━━━\n\n**Total:** {len(expired)}\n\n"
    for a in expired[:20]:
        text += f"👤 @{a.get('username', 'No username')}\n📱 `{a['phone']}`\n👑 Owner: `{a.get('real_owner')}`\n\n"
    
    keyboard = [
        [InlineKeyboardButton("🟢 View Live", callback_data="admin_view_live")],
        [InlineKeyboardButton("🗑️ Remove All Expired", callback_data="admin_remove_all_expired")],
        [InlineKeyboardButton("🔙 Back", callback_data="my_accounts")],
    ]
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def admin_remove_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    WAITING_FOR[user_id] = 'admin_remove_phone'
    
    keyboard = [[InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")]]
    
    await update.callback_query.edit_message_text(
        "🗑️ **Remove Account**\n\nSend the phone number of the account to remove:\n\nExample: `+919876543210`",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def admin_remove_account(update: Update, context: ContextTypes.DEFAULT_TYPE, phone: str):
    user_id = update.effective_user.id
    all_accounts = context.user_data.get('admin_all_accounts', [])
    
    found = None
    for a in all_accounts:
        if a.get('phone') == phone:
            found = a
            break
    
    if not found:
        await update.message.reply_text("❌ Account not found!")
        return
    
    owner = found.get('real_owner')
    owner_accounts = load_accounts(int(owner))
    new_accounts = [a for a in owner_accounts if a.get('phone') != phone]
    save_accounts(int(owner), new_accounts)
    
    context.user_data['admin_all_accounts'] = load_all_accounts_from_all_users()
    
    await update.message.reply_text(f"✅ Account `{phone}` removed successfully!", parse_mode='Markdown')

async def admin_remove_all_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    all_accounts = context.user_data.get('admin_all_accounts', [])
    
    keyboard = [
        [InlineKeyboardButton("✅ YES, REMOVE ALL", callback_data="admin_remove_all_confirm")],
        [InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")],
    ]
    await update.callback_query.edit_message_text(
        f"⚠️ **WARNING!**\n\nYou are about to remove ALL {len(all_accounts)} accounts from ALL users!\n\nThis action CANNOT be undone!\n\nAre you sure?",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def admin_remove_all_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    users = get_all_users()
    
    for u in users:
        save_accounts(u[0], [])
    
    context.user_data['admin_all_accounts'] = []
    
    await update.callback_query.edit_message_text(
        "✅ **ALL ACCOUNTS REMOVED!**",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Main Menu", callback_data="main")]]),
        parse_mode='Markdown'
    )

async def admin_remove_all_expired(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    all_accounts = context.user_data.get('admin_all_accounts', [])
    expired = []
    for a in all_accounts:
        if not await is_account_live(a):
            expired.append(a)
    
    by_owner = {}
    for a in expired:
        owner = a.get('real_owner')
        if owner not in by_owner:
            by_owner[owner] = []
        by_owner[owner].append(a)
    
    for owner, accs in by_owner.items():
        owner_accounts = load_accounts(int(owner))
        owner_phones = [a.get('phone') for a in accs]
        new_accounts = [a for a in owner_accounts if a.get('phone') not in owner_phones]
        save_accounts(int(owner), new_accounts)
    
    context.user_data['admin_all_accounts'] = load_all_accounts_from_all_users()
    
    await update.callback_query.edit_message_text(
        f"✅ **REMOVED {len(expired)} EXPIRED ACCOUNTS!**",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data="my_accounts")]]),
        parse_mode='Markdown'
    )

async def user_view_live(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    accounts = context.user_data.get('user_accounts', [])
    live = []
    for a in accounts:
        if await is_account_live(a):
            live.append(a)
    
    text = f"📋 **Live Accounts**\n━━━━━━━━━━━━━━━━━━━━━━\n\n**Total:** {len(live)}\n\n"
    for a in live[:20]:
        text += f"👤 @{a.get('username', 'No username')}\n📱 `{a['phone']}`\n\n"
    
    keyboard = [
        [InlineKeyboardButton("🔴 View Expired", callback_data="user_view_expired")],
        [InlineKeyboardButton("🗑️ Remove", callback_data="user_remove_prompt")],
        [InlineKeyboardButton("🔙 Back", callback_data="my_accounts")],
    ]
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def user_view_expired(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    accounts = context.user_data.get('user_accounts', [])
    expired = []
    for a in accounts:
        if not await is_account_live(a):
            expired.append(a)
    
    text = f"📋 **Expired Accounts**\n━━━━━━━━━━━━━━━━━━━━━━\n\n**Total:** {len(expired)}\n\n"
    for a in expired[:20]:
        text += f"👤 @{a.get('username', 'No username')}\n📱 `{a['phone']}`\n\n"
    
    keyboard = [
        [InlineKeyboardButton("🟢 View Live", callback_data="user_view_live")],
        [InlineKeyboardButton("🗑️ Remove All Expired", callback_data="user_remove_all_expired")],
        [InlineKeyboardButton("🔙 Back", callback_data="my_accounts")],
    ]
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def user_remove_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    WAITING_FOR[user_id] = 'user_remove_phone'
    
    keyboard = [[InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")]]
    
    await update.callback_query.edit_message_text(
        "🗑️ **Remove Account**\n\nSend the phone number of the account to remove:\n\nExample: `+919876543210`",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def user_remove_account(update: Update, context: ContextTypes.DEFAULT_TYPE, phone: str):
    user_id = update.effective_user.id
    accounts = load_accounts(user_id)
    
    found = None
    for a in accounts:
        if a.get('phone') == phone:
            found = a
            break
    
    if not found:
        await update.message.reply_text("❌ Account not found!")
        return
    
    new_accounts = [a for a in accounts if a.get('phone') != phone]
    save_accounts(user_id, new_accounts)
    
    context.user_data['user_accounts'] = new_accounts
    
    await update.message.reply_text(f"✅ Account `{phone}` removed successfully!", parse_mode='Markdown')

async def user_remove_all_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    accounts = context.user_data.get('user_accounts', [])
    
    keyboard = [
        [InlineKeyboardButton("✅ YES, REMOVE ALL", callback_data="user_remove_all_confirm")],
        [InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")],
    ]
    await update.callback_query.edit_message_text(
        f"⚠️ **WARNING!**\n\nYou are about to remove ALL {len(accounts)} accounts!\n\nThis action CANNOT be undone!\n\nAre you sure?",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def user_remove_all_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    save_accounts(user_id, [])
    context.user_data['user_accounts'] = []
    
    await update.callback_query.edit_message_text(
        "✅ **ALL ACCOUNTS REMOVED!**",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Main Menu", callback_data="main")]]),
        parse_mode='Markdown'
    )

async def user_remove_all_expired(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    accounts = context.user_data.get('user_accounts', [])
    expired = []
    for a in accounts:
        if not await is_account_live(a):
            expired.append(a)
    
    new_accounts = []
    for a in accounts:
        if await is_account_live(a):
            new_accounts.append(a)
    
    save_accounts(user_id, new_accounts)
    context.user_data['user_accounts'] = new_accounts
    
    await update.callback_query.edit_message_text(
        f"✅ **REMOVED {len(expired)} EXPIRED ACCOUNTS!**",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data="my_accounts")]]),
        parse_mode='Markdown'
    )

# ==================== NEW CAMPAIGN ====================
async def new_campaign(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    is_owner = (user_id == OWNER_ID)
    is_admin_user = is_admin(user_id)
    
    if is_owner:
        all_accounts = load_all_accounts_from_all_users()
        accounts = []
        for a in all_accounts:
            if await is_account_live(a):
                accounts.append(a)
        prefix = "👑 OWNER"
        account_count = len(accounts)
    elif is_admin_user:
        all_accounts = load_all_accounts_from_all_users()
        accounts = []
        for a in all_accounts:
            if await is_account_live(a):
                accounts.append(a)
        prefix = "👑 ADMIN"
        account_count = len(accounts)
    else:
        accounts = []
        for a in load_accounts(user_id):
            if await is_account_live(a):
                accounts.append(a)
        prefix = "📱 USER"
        account_count = len(accounts)
    
    if not accounts:
        await update.callback_query.edit_message_text("❌ No active accounts found!")
        return
    
    context.user_data['campaign_accounts'] = accounts
    context.user_data['campaign_is_owner'] = is_owner
    context.user_data['campaign_is_admin'] = is_admin_user
    
    keyboard = [
        [InlineKeyboardButton("❤️ React Only", callback_data="campaign_react")],
        [InlineKeyboardButton("🗳️ Vote Only", callback_data="campaign_vote")],
        [InlineKeyboardButton("❤️+🗳️ React+Vote", callback_data="campaign_reactvote")],
        [InlineKeyboardButton("👁️ View Only", callback_data="campaign_view")],
        [InlineKeyboardButton("📢 Join Channel", callback_data="campaign_join")],
        [InlineKeyboardButton("❌ Leave Channel", callback_data="campaign_leave")],
        [InlineKeyboardButton("💬 Bulk DM", callback_data="campaign_dm")],
        [InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")],
    ]
    
    text = f"""{prefix} MODE - NEW CAMPAIGN
━━━━━━━━━━━━━━━━━━━━━━

📊 **Active Accounts:** {account_count}

⚠️ Your action will be performed on ALL these accounts!

Select an action:"""
    
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def campaign_action(update: Update, context: ContextTypes.DEFAULT_TYPE, action: str):
    user_id = update.callback_query.from_user.id
    context.user_data['campaign_action'] = action
    WAITING_FOR[user_id] = 'campaign_link'
    
    account_count = len(context.user_data.get('campaign_accounts', []))
    
    keyboard = [[InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")]]
    
    await update.callback_query.edit_message_text(
        f"📢 **{action.upper()}**\n\n"
        f"This action will be performed on **{account_count} accounts**\n\n"
        f"Send the link:\n\n"
        f"Examples:\n• Join: `t.me/username` or `t.me/+invitecode`\n"
        f"• React/Vote/View: `t.me/username/123`\n"
        f"• DM: `@username`",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def handle_campaign_link(update: Update, context: ContextTypes.DEFAULT_TYPE, link: str):
    user_id = update.effective_user.id
    action = context.user_data.get('campaign_action')
    
    if not action:
        await update.message.reply_text("❌ Please select action again.")
        return
    
    PENDING_CAMPAIGN[user_id] = {
        'action': action,
        'link': link
    }
    
    if action == 'join':
        keyboard = [
            [InlineKeyboardButton("✅ Skip (already joined)", callback_data="join_skip")],
            [InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")],
        ]
        await update.message.reply_text(
            f"📢 **Join Channel**\n\nChannel link: `{link}`\n\nTap **Skip** if all accounts are already joined:",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
        WAITING_FOR[user_id] = 'join_confirm'
        return
    
    await show_campaign_summary(update, context, user_id)

async def join_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    await show_campaign_summary(update, context, user_id)

async def show_campaign_summary(update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: int):
    campaign = PENDING_CAMPAIGN.get(user_id)
    if not campaign:
        await update.message.reply_text("❌ Campaign data lost!")
        return
    
    action = campaign['action']
    link = campaign['link']
    accounts = context.user_data.get('campaign_accounts', [])
    is_owner = (user_id == OWNER_ID)
    is_admin_user = is_admin(user_id)
    
    if not accounts:
        await update.message.reply_text("❌ No active accounts found!")
        return
    
    action_names = {
        'react': '🟢 React Only',
        'vote': '🟣 Vote Only',
        'reactvote': '🟡 React + Vote',
        'view': '🔵 View Only',
        'join': '📢 Join Channel',
        'leave': '❌ Leave Channel',
        'dm': '💬 Bulk DM'
    }
    
    prefix = "OWNER" if is_owner else ("ADMIN" if is_admin_user else "USER")
    
    summary = f"""{prefix} MODE - **Campaign Summary**
━━━━━━━━━━━━━━━━━━━━━━

**Action:** {action_names.get(action, action)}
**Post:** `{link}`"""
    
    if action in ['react', 'reactvote']:
        summary += f"\n**Reaction:** 🔥"
    
    summary += f"\n**Accounts:** {len(accounts)} will run\n\nTap **Run** to start the campaign."
    
    keyboard = [
        [InlineKeyboardButton("✅ Run Campaign", callback_data="run_campaign")],
        [InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")],
    ]
    
    if update.callback_query:
        await update.callback_query.edit_message_text(summary, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
    else:
        await update.message.reply_text(summary, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def run_campaign(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    campaign = PENDING_CAMPAIGN.get(user_id)
    
    if not campaign:
        await update.callback_query.edit_message_text("❌ Campaign data lost! Please start over.")
        return
    
    action = campaign['action']
    link = campaign['link']
    accounts = context.user_data.get('campaign_accounts', [])
    is_owner = (user_id == OWNER_ID)
    is_admin_user = is_admin(user_id)
    
    conn = sqlite3.connect('automation_bot.db')
    c = conn.cursor()
    c.execute("SELECT username FROM users WHERE user_id = ?", (user_id,))
    result = c.fetchone()
    conn.close()
    username = result[0] if result else "Unknown"
    
    if not accounts:
        await update.callback_query.edit_message_text("❌ No active accounts found!")
        return
    
    prefix = "👑 OWNER" if is_owner else ("👑 ADMIN" if is_admin_user else "📱 USER")
    status_msg = await update.callback_query.edit_message_text(f"{prefix} - 🔄 Running {action} on {len(accounts)} accounts...")
    
    results = {'success': 0, 'failed': 0}
    
    for i, acc in enumerate(accounts):
        try:
            client = await get_client(acc)
            if not client:
                results['failed'] += 1
                continue
            
            try:
                me = await client.get_me()
                if not me:
                    results['failed'] += 1
                    continue
            except:
                results['failed'] += 1
                continue
            
            if action == 'join':
                if 't.me/+' in link:
                    hash_part = link.split('t.me/+')[-1].split('/')[0]
                    await client(ImportChatInviteRequest(hash_part))
                else:
                    username_target = link.replace('@', '').replace('t.me/', '').split('/')[0]
                    await client(JoinChannelRequest(username_target))
                results['success'] += 1
                
            elif action == 'leave':
                target = link.replace('@', '').replace('t.me/', '').strip()
                await client(LeaveChannelRequest(target))
                results['success'] += 1
                
            elif action == 'dm':
                target = link.replace('@', '').replace('t.me/', '').split('/')[0]
                WAITING_FOR[user_id] = 'dm_message'
                context.user_data['dm_target'] = target
                context.user_data['dm_accounts'] = accounts
                context.user_data['dm_is_owner'] = is_owner
                context.user_data['dm_is_admin'] = is_admin_user
                context.user_data['dm_action'] = action
                context.user_data['dm_link'] = link
                
                keyboard = [[InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")]]
                await status_msg.edit_text(
                    f"🎯 Target: {link}\n\nNow send the message:",
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )
                return
                
            elif action == 'react':
                clean = link.replace('https://', '').replace('http://', '').strip()
                if 't.me/c/' in clean:
                    parts = clean.split('t.me/c/')[1].split('/')
                    entity = int(parts[0])
                    msg_id = int(parts[1].split('?')[0])
                    peer = PeerChannel(abs(entity))
                else:
                    parts = clean.split('t.me/')[1].split('/')
                    entity = parts[0]
                    msg_id = int(parts[1].split('?')[0])
                    peer = entity
                await client(SendReactionRequest(peer=peer, msg_id=msg_id, reaction=[ReactionEmoji(emoticon='🔥')]))
                results['success'] += 1
                
            elif action == 'vote':
                clean = link.replace('https://', '').replace('http://', '').strip()
                if 't.me/c/' in clean:
                    parts = clean.split('t.me/c/')[1].split('/')
                    entity = int(parts[0])
                    msg_id = int(parts[1].split('?')[0])
                    is_private = True
                else:
                    parts = clean.split('t.me/')[1].split('/')
                    entity = parts[0]
                    msg_id = int(parts[1].split('?')[0])
                    is_private = False
                
                if is_private:
                    msg = await client.get_messages(PeerChannel(abs(entity)), ids=msg_id)
                    peer = PeerChannel(abs(entity))
                else:
                    msg = await client.get_messages(entity, ids=msg_id)
                    peer = entity
                
                if msg and msg.reply_markup:
                    for row in msg.reply_markup.rows:
                        for button in row.buttons:
                            if hasattr(button, 'data') and button.data:
                                await client(GetBotCallbackAnswerRequest(peer=peer, msg_id=msg_id, data=button.data))
                                results['success'] += 1
                                break
                        else:
                            continue
                        break
                else:
                    results['failed'] += 1
                    
            elif action == 'view':
                clean = link.replace('https://', '').replace('http://', '').strip()
                if 't.me/c/' in clean:
                    parts = clean.split('t.me/c/')[1].split('/')
                    entity = int(parts[0])
                    msg_id = int(parts[1].split('?')[0])
                    await client.get_messages(PeerChannel(abs(entity)), ids=msg_id)
                else:
                    parts = clean.split('t.me/')[1].split('/')
                    entity = parts[0]
                    msg_id = int(parts[1].split('?')[0])
                    await client.get_messages(entity, ids=msg_id)
                results['success'] += 1
                
            elif action == 'reactvote':
                clean = link.replace('https://', '').replace('http://', '').strip()
                if 't.me/c/' in clean:
                    parts = clean.split('t.me/c/')[1].split('/')
                    entity = int(parts[0])
                    msg_id = int(parts[1].split('?')[0])
                    peer = PeerChannel(abs(entity))
                    is_private = True
                else:
                    parts = clean.split('t.me/')[1].split('/')
                    entity = parts[0]
                    msg_id = int(parts[1].split('?')[0])
                    peer = entity
                    is_private = False
                
                await client(SendReactionRequest(peer=peer, msg_id=msg_id, reaction=[ReactionEmoji(emoticon='🔥')]))
                
                if is_private:
                    msg = await client.get_messages(PeerChannel(abs(entity)), ids=msg_id)
                else:
                    msg = await client.get_messages(entity, ids=msg_id)
                
                if msg and msg.reply_markup:
                    for row in msg.reply_markup.rows:
                        for button in row.buttons:
                            if hasattr(button, 'data') and button.data:
                                await client(GetBotCallbackAnswerRequest(peer=peer, msg_id=msg_id, data=button.data))
                                results['success'] += 1
                                break
                        else:
                            continue
                        break
                else:
                    results['failed'] += 1
                    
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds)
            results['failed'] += 1
        except:
            results['failed'] += 1
        
        delay = load_settings(user_id).get('delay', 1.0)
        await asyncio.sleep(delay)
    
    if action != 'dm':
        campaign_data = {
            'action': action,
            'target': link,
            'result': f"Success {results['success']} / Failed {results['failed']}",
            'status': 'completed',
            'timestamp': str(datetime.now())
        }
        save_campaign(user_id, campaign_data)
        save_campaign_log(user_id, username, action, link, len(accounts), results['success'], results['failed'])
        
        if not is_owner:
            await send_notification_to_owner(context, user_id, username, action, link, len(accounts), results['success'], results['failed'], False)
        
        owner_tag = " (ALL USERS)" if (is_owner or is_admin_user) else ""
        await status_msg.edit_text(
            f"✅ **{action.upper()} COMPLETE!{owner_tag}**\n\n"
            f"✅ Success: {results['success']}\n"
            f"❌ Failed: {results['failed']}\n"
            f"📊 Total: {len(accounts)}",
            parse_mode='Markdown'
        )
    
    del PENDING_CAMPAIGN[user_id]

async def handle_dm_message(update: Update, context: ContextTypes.DEFAULT_TYPE, msg: str):
    user_id = update.effective_user.id
    target = context.user_data.get('dm_target')
    accounts = context.user_data.get('dm_accounts', [])
    is_owner = context.user_data.get('dm_is_owner', False)
    is_admin_user = context.user_data.get('dm_is_admin', False)
    action = context.user_data.get('dm_action', 'dm')
    link = context.user_data.get('dm_link', target)
    
    if not target or not accounts:
        await update.message.reply_text("❌ Session expired!")
        return
    
    conn = sqlite3.connect('automation_bot.db')
    c = conn.cursor()
    c.execute("SELECT username FROM users WHERE user_id = ?", (user_id,))
    result = c.fetchone()
    conn.close()
    username = result[0] if result else "Unknown"
    
    prefix = "👑 OWNER" if is_owner else ("👑 ADMIN" if is_admin_user else "📱 USER")
    status = await update.message.reply_text(f"{prefix} - 🔄 Sending DM to {target} with {len(accounts)} accounts...")
    success = 0
    failed = 0
    
    for acc in accounts:
        try:
            client = await get_client(acc)
            if not client:
                failed += 1
                continue
            
            try:
                me = await client.get_me()
                if not me:
                    failed += 1
                    continue
            except:
                failed += 1
                continue
            
            if target.isdigit():
                entity = await client.get_entity(int(target))
            else:
                entity = await client.get_entity(target)
            await client.send_message(entity, msg)
            success += 1
        except:
            failed += 1
        await asyncio.sleep(load_settings(user_id).get('delay', 1.0))
    
    campaign_data = {
        'action': 'Bulk DM',
        'target': target,
        'result': f"Sent {success} / Failed {failed}",
        'status': 'completed',
        'timestamp': str(datetime.now())
    }
    save_campaign(user_id, campaign_data)
    save_campaign_log(user_id, username, 'Bulk DM', target, len(accounts), success, failed)
    
    if not is_owner:
        await send_notification_to_owner(context, user_id, username, 'Bulk DM', target, len(accounts), success, failed, False)
    
    owner_tag = " (ALL USERS)" if (is_owner or is_admin_user) else ""
    await status.edit_text(
        f"✅ **DM BULK COMPLETE!{owner_tag}**\n\n"
        f"✅ Sent: {success}\n"
        f"❌ Failed: {failed}\n"
        f"📊 Total: {len(accounts)}",
        parse_mode='Markdown'
    )
    
    context.user_data.pop('dm_target', None)
    context.user_data.pop('dm_accounts', None)
    context.user_data.pop('dm_is_owner', None)
    context.user_data.pop('dm_is_admin', None)
    context.user_data.pop('dm_action', None)
    context.user_data.pop('dm_link', None)
    if user_id in PENDING_CAMPAIGN:
        del PENDING_CAMPAIGN[user_id]

async def my_campaigns(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    campaigns = load_campaigns(user_id)
    if not campaigns:
        await update.callback_query.edit_message_text("📁 No campaigns yet!", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MAIN", callback_data="main")]]))
        return
    text = "📁 **MY CAMPAIGNS**\n━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for i, c in enumerate(campaigns[:10], 1):
        text += f"{i}. **{c['action']}**\n   Target: `{c['target'][:40]}`\n   Result: {c['result']}\n   Time: {c['timestamp'].split('.')[0]}\n\n"
    await update.callback_query.edit_message_text(text[:4000], reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MAIN", callback_data="main")]]), parse_mode='Markdown')

async def my_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    is_owner_or_admin = is_admin(user_id)
    
    if is_owner_or_admin:
        all_accounts = load_all_accounts_from_all_users()
        active = 0
        for a in all_accounts:
            if await is_account_live(a):
                active += 1
        campaigns = load_campaigns(user_id)
        text = f"📊 **ADMIN STATS**\n━━━━━━━━━━━━━━━━━━━━━━\n\n📱 Total Accounts: {len(all_accounts)}\n🟢 Active: {active}\n🔴 Dead: {len(all_accounts)-active}\n📁 Your Campaigns: {len(campaigns)}"
    else:
        accounts = load_accounts(user_id)
        active = 0
        for a in accounts:
            if await is_account_live(a):
                active += 1
        campaigns = load_campaigns(user_id)
        text = f"📊 **YOUR STATS**\n━━━━━━━━━━━━━━━━━━━━━━\n\n📱 Accounts: {len(accounts)}\n🟢 Active: {active}\n🔴 Dead: {len(accounts)-active}\n📁 Campaigns: {len(campaigns)}"
    
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MAIN", callback_data="main")]]), parse_mode='Markdown')

async def scheduled(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.edit_message_text("⏰ **SCHEDULED**\nComing soon!", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MAIN", callback_data="main")]]))

async def settings_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    settings = load_settings(user_id)
    current_delay = settings.get('delay', 1.0)
    
    keyboard = [
        [InlineKeyboardButton("⚡ 0.5s", callback_data="delay_0.5"), InlineKeyboardButton("⚡ 1s", callback_data="delay_1.0")],
        [InlineKeyboardButton("⚡ 1.5s", callback_data="delay_1.5"), InlineKeyboardButton("⚡ 2s", callback_data="delay_2.0")],
        [InlineKeyboardButton("🎯 Custom", callback_data="custom_delay")],
        [InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")],
    ]
    await update.callback_query.edit_message_text(f"⚙️ **SETTINGS**\nCurrent Delay: {current_delay}s", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def set_delay(update: Update, context: ContextTypes.DEFAULT_TYPE, delay: str):
    user_id = update.callback_query.from_user.id
    settings = load_settings(user_id)
    settings['delay'] = float(delay)
    save_settings(user_id, settings)
    await update.callback_query.edit_message_text(f"✅ Delay set to {delay}s", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 BACK", callback_data="settings")]]))

async def custom_delay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    WAITING_FOR[user_id] = 'custom_delay'
    
    keyboard = [[InlineKeyboardButton("🔴 CANCEL", callback_data="cancel_action")]]
    
    await update.callback_query.edit_message_text(
        "Send delay in seconds (example: 0.8):",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def handle_custom_delay(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
    user_id = update.effective_user.id
    try:
        delay = float(text)
        if delay <= 0: raise ValueError
        settings = load_settings(user_id)
        settings['delay'] = delay
        save_settings(user_id, settings)
        await update.message.reply_text(f"✅ Delay set to {delay}s")
    except:
        await update.message.reply_text("❌ Invalid value!")

async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    user = users_collection.find_one({'user_id': user_id})
    if user:
        first_name = user.get('first_name', 'Unknown')
        username = user.get('username', 'Unknown')
        joined_date = user.get('joined_date', 'Unknown')
        is_admin_user = user.get('is_admin', 0)
    else:
        first_name = 'Unknown'
        username = 'Unknown'
        joined_date = 'Unknown'
        is_admin_user = 0
    
    accounts = load_accounts(user_id)
    campaigns = load_campaigns(user_id)
    admin_badge = " 👑 OWNER" if user_id == OWNER_ID else (" 👑 ADMIN" if is_admin_user else "")
    text = f"👤 **PROFILE{admin_badge}**\n━━━━━━━━━━━━━━━━━━━━━━\n\n🆔 `{user_id}`\n👤 {first_name}\n📝 @{username}\n📅 {joined_date[:10] if joined_date else 'Unknown'}\n📊 Accounts: {len(accounts)}\n📁 Campaigns: {len(campaigns)}"
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MAIN", callback_data="main")]]), parse_mode='Markdown')

async def help_guide(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    is_owner = (user_id == OWNER_ID)
    is_admin_user = is_admin(user_id)
    
    admin_text = ""
    if is_owner:
        admin_text = """
👑 **OWNER SPECIAL FEATURES:**
• Make any user ADMIN
• View all users list
• Get notifications for all campaigns
• Full control over bot"""
    elif is_admin_user:
        admin_text = """
👑 **ADMIN FEATURES:**
• See ALL users accounts
• Run campaigns on ALL accounts
• Access Admin Panel"""
    
    text = f"""🤖 **HOW TO USE**
━━━━━━━━━━━━━━━━━━━━━━

📌 **ADD ACCOUNTS (3 WAYS)**
• Phone + OTP - Add via phone number
• Session String - Add via Telethon session
• Bulk Sessions - Add multiple at once

📌 **RUN CAMPAIGN**
1. Click 'New Campaign'
2. Select action (React/Vote/Join/DM)
3. Send link
4. Review summary
5. Tap 'Run Campaign'

📌 **AVAILABLE ACTIONS**
❤️ React - Add 🔥 reaction
🗳️ Vote - Click inline button
👁️ View - View the post
📢 Join Channel - Join channel
❌ Leave Channel - Leave channel
💬 Bulk DM - Send messages

📌 **MY ACCOUNTS**
• Live Accounts - Working accounts
• Expired - Dead accounts
• Remove - Delete single account
• REMOVE ALL - Delete all accounts

{admin_text}

👨‍💻 **Support:** https://t.me/cutexvotingbot"""
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MAIN", callback_data="main")]]), parse_mode='Markdown')

async def support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = "📞 **SUPPORT**\n👨‍💻 https://t.me/cutexvotingbot"
    await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MAIN", callback_data="main")]]), parse_mode='Markdown')

async def remove_dead_accounts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.callback_query.from_user.id
    accounts = load_accounts(user_id)
    active = []
    dead = []
    for a in accounts:
        if await is_account_live(a):
            active.append(a)
        else:
            dead.append(a)
    
    if dead:
        save_accounts(user_id, active)
        await update.callback_query.edit_message_text(f"✅ Removed {len(dead)} dead accounts!\nKept {len(active)} active.")
    else:
        await update.callback_query.edit_message_text("✅ No dead accounts found!")

# ========== MESSAGE HANDLER ==========
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    user_id = update.effective_user.id
    text = update.message.text.strip()
    
    state = WAITING_FOR.get(user_id)
    
    if state == 'phone':
        await handle_phone(update, context, text)
        WAITING_FOR.pop(user_id, None)
    elif state == 'session_string':
        await handle_session_string(update, context, text)
        WAITING_FOR.pop(user_id, None)
    elif state == 'bulk_sessions':
        await handle_bulk_sessions(update, context, text)
        WAITING_FOR.pop(user_id, None)
    elif state == 'campaign_link':
        await handle_campaign_link(update, context, text)
        WAITING_FOR.pop(user_id, None)
    elif state == 'dm_message':
        await handle_dm_message(update, context, text)
        WAITING_FOR.pop(user_id, None)
    elif state == 'custom_delay':
        await handle_custom_delay(update, context, text)
        WAITING_FOR.pop(user_id, None)
    elif state == 'make_admin':
        await handle_make_admin(update, context, text)
        WAITING_FOR.pop(user_id, None)
    elif state == 'admin_remove_phone':
        await admin_remove_account(update, context, text)
        WAITING_FOR.pop(user_id, None)
    elif state == 'user_remove_phone':
        await user_remove_account(update, context, text)
        WAITING_FOR.pop(user_id, None)
    elif text.isdigit() and len(text) == 5 and user_id in PENDING_OTP:
        await verify_otp(update, context, text)
    elif user_id in PENDING_2FA:
        await verify_2fa(update, context, text)
    else:
        await update.message.reply_text("❌ Send /start")

# ========== CALLBACK HANDLER ==========
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "main":
        await show_main_menu(update, context)
    elif data == "add_account":
        await add_account_menu(update, context)
    elif data == "add_phone_otp":
        await add_phone_otp(update, context)
    elif data == "add_session_string":
        await add_session_string(update, context)
    elif data == "add_bulk_sessions":
        await add_bulk_sessions(update, context)
    elif data == "my_accounts":
        await my_accounts(update, context)
    elif data == "remove_dead":
        await remove_dead_accounts(update, context)
    elif data == "new_campaign":
        await new_campaign(update, context)
    elif data == "my_campaigns":
        await my_campaigns(update, context)
    elif data == "scheduled":
        await scheduled(update, context)
    elif data == "my_stats":
        await my_stats(update, context)
    elif data == "settings":
        await settings_menu(update, context)
    elif data == "profile":
        await profile(update, context)
    elif data == "help":
        await help_guide(update, context)
    elif data == "support":
        await support(update, context)
    elif data.startswith("delay_"):
        await set_delay(update, context, data.replace("delay_", ""))
    elif data == "custom_delay":
        await custom_delay(update, context)
    elif data.startswith("campaign_"):
        action = data.replace("campaign_", "")
        await campaign_action(update, context, action)
    elif data == "join_skip":
        user_id = query.from_user.id
        await show_campaign_summary(update, context, user_id)
    elif data == "run_campaign":
        await run_campaign(update, context)
    elif data == "admin_panel":
        await admin_panel(update, context)
    elif data == "admin_make":
        await admin_make_prompt(update, context)
    elif data == "admin_all_users":
        await admin_all_users(update, context)
    elif data == "admin_stats":
        await admin_stats(update, context)
    elif data == "admin_view_live":
        await admin_view_live(update, context)
    elif data == "admin_view_expired":
        await admin_view_expired(update, context)
    elif data == "admin_remove_prompt":
        await admin_remove_prompt(update, context)
    elif data == "admin_remove_all_prompt":
        await admin_remove_all_prompt(update, context)
    elif data == "admin_remove_all_confirm":
        await admin_remove_all_confirm(update, context)
    elif data == "admin_remove_all_expired":
        await admin_remove_all_expired(update, context)
    elif data == "user_view_live":
        await user_view_live(update, context)
    elif data == "user_view_expired":
        await user_view_expired(update, context)
    elif data == "user_remove_prompt":
        await user_remove_prompt(update, context)
    elif data == "user_remove_all_prompt":
        await user_remove_all_prompt(update, context)
    elif data == "user_remove_all_confirm":
        await user_remove_all_confirm(update, context)
    elif data == "user_remove_all_expired":
        await user_remove_all_expired(update, context)
    elif data == "cancel_action":
        await cancel_button_handler(update, context)

# ========== MAIN ==========
async def main():
    logging.basicConfig(level=logging.INFO)
    logging.getLogger('telethon').setLevel(logging.WARNING)
    
    init_db()
    os.makedirs("sessions", exist_ok=True)
    
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    
    print("=" * 50)
    print("🤖 MONGODB BOT STARTED - ACCOUNTS PERMANENT!")
    print("=" * 50)
    print("✅ Accounts stored in MongoDB (Never delete)")
    print("✅ Colour buttons working")
    print("✅ Cancel buttons everywhere")
    print("=" * 50)
    
    await app.initialize()
    await app.start()
    await app.updater.start_polling()
    await asyncio.Event().wait()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n🛑 Bot stopped - Accounts SAFE in MongoDB!")