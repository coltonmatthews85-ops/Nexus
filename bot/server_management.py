import os
import re
import io
import hmac
import json
import math
import time
import copy
import random
import asyncio
import datetime
import threading
import tempfile
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo
import aiohttp
from aiohttp import web
import discord
from discord import app_commands
from PIL import Image, ImageDraw, ImageFont
from discord.ext import commands, tasks
import urllib.request
import urllib.parse
if not hasattr(discord.ui, 'DynamicItem'):
    raise RuntimeError('Mahoraga requires discord.py >= 2.4. Update requirements.txt and redeploy.')
DISCORD_TOKEN = os.environ.get('NEXUS_TOKEN', '').strip()
FIREBASE_URL = os.environ.get('FIREBASE_URL', '').strip().rstrip('/')
BOT_OWNER_IDS = {int(x) for x in os.getenv('BOT_OWNER_IDS', '').split(',') if x.strip().isdigit()}
CONFIG_FILE = 'bot_config.json'
PROTECTED_MEMBER_IDS = {int(x) for x in os.getenv('PROTECTED_MEMBER_IDS', '').split(',') if x.strip().isdigit()}
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.voice_states = True
intents.moderation = True
bot = commands.Bot(command_prefix='&', intents=intents, help_command=None, activity=discord.Activity(type=discord.ActivityType.watching, name='Server Management | /help'))

def _cloud_push(raw_json: str):
    """Write one immutable snapshot to Firebase, retrying transient failures."""
    if not FIREBASE_URL:
        return
    last_error = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(f'{FIREBASE_URL}/mahoraga.json', data=raw_json.encode('utf-8'), method='PUT', headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=15) as resp:
                print(f'Firebase saved successfully! Status: {resp.status}', flush=True)
                return
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    print(f'Firebase save failed after retries: {last_error}', flush=True)
_CONFIG_FILE_LOCK = threading.RLock()
_CLOUD_SAVE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix='mahoraga-cloud-save')

def default_guild_config() -> dict:
    return {
        # Modules are opt-in. No module slash commands are published until enabled on the NEXUS site.
        'enabled_modules': {'server_management': False},
        'honeypot_channel': None, 'log_channel': None, 'welcome': None, 'jail': None,
        'jailed_users': {}, 'staff_access_roles': {'jail': [], 'punish': []},
        'allowed_bot_roles': [], 'command_locks': {}, 'channel_locks': {},
        'ticket_config': {
            'enabled': True, 'panel_channel_id': None, 'panel_message_id': None,
            'category_id': None, 'staff_role_id': None, 'transcript_channel_id': None,
            'counter': 0, 'topics': ['General Support'], 'title': '🎫 Support Tickets',
            'description': 'Choose a support category to open a private ticket.',
            'max_active_per_user': 3, 'log_channel_id': None
        },
        'active_tickets': {}, 'antinuke_log_id': None, 'tempvoice_hub_id': None,
        'tempvoice_owners': {}, 'blacklist_words': [], 'warnings': {},
        'afk_users': {}, 'scheduled_events': [], 'bot_created_channels': [],
        'bot_created_roles': [],
        'automod_settings': {
            'invite_links': True, 'all_links': False, 'spam': True,
            'mention_spam': True, 'excessive_caps': True, 'emoji_spam': True,
            'max_mentions': 5, 'caps_percent': 80, 'caps_min_letters': 12,
            'warning_threshold': 5, 'timeout_minutes': 5, 'enabled': True,
            'action': 'delete_warn', 'spam_message_limit': 7,
            'spam_window_seconds': 10, 'repeat_limit': 3,
            'repeat_window_seconds': 20, 'emoji_limit': 12,
            'blacklist_enabled': True, 'log_channel_id': None,
            'exempt_role_ids': [], 'exempt_channel_ids': [],
            'exempt_user_ids': [], 'notify_user': True, 'log_actions': True
        }
    }

def _json_safe(value):
    if isinstance(value, float) and (not math.isfinite(value)):
        return None
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value

def save_config(data: dict):
    """Persist a consistent snapshot locally and queue cloud writes in order.

    Existing synchronous call sites remain supported. The single-worker cloud
    executor guarantees that an older Firebase PUT cannot finish after a newer
    one and overwrite it.
    """
    with _CONFIG_FILE_LOCK:
        snapshot = _json_safe(copy.deepcopy(data))
        raw = json.dumps(snapshot, indent=4, ensure_ascii=False, allow_nan=False)
        target = os.path.abspath(CONFIG_FILE)
        directory = os.path.dirname(target) or '.'
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=directory, prefix='.mahoraga-config-', suffix='.tmp', delete=False) as f:
                tmp_path = f.name
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, target)
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        if FIREBASE_URL:
            _CLOUD_SAVE_EXECUTOR.submit(_cloud_push, raw)

def _cloud_load() -> dict | None:
    if not FIREBASE_URL:
        return None
    try:
        req = urllib.request.Request(f'{FIREBASE_URL}/mahoraga.json')
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
            if isinstance(payload, dict):
                print('Firebase cloud config loaded successfully!', flush=True)
                return payload
            return None
    except Exception as e:
        print(f'Firebase load error: {e}', flush=True)
        return None

def load_config() -> dict:
    data = _cloud_load()
    if not isinstance(data, dict) or len(data) == 0:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
        else:
            data = {}
    if 'guilds' not in data or not isinstance(data['guilds'], dict):
        data['guilds'] = {}
    if 'templates' not in data or not isinstance(data['templates'], dict):
        data['templates'] = {}
    game_only_keys = {
        'technique_builder_role_id', 'boss_call_role_id', 'balances', 'xp', 'levels',
        'xp_settings', 'shop_items', 'inventories', 'reroll_tokens', 'user_techniques',
        'technique_roll_claims', 'raid_channel_id', 'ongoing_raids_cat_id',
        'last_raid_ts', 'raid_settings', 'custom_bosses', 'custom_techniques',
        'levelup_channel_id', 'coin_log_channel', 'coindrop_rates', 'shop_rotation'
    }
    for guild_data in data.get('guilds', {}).values():
        if isinstance(guild_data, dict):
            for key in game_only_keys:
                guild_data.pop(key, None)
            for obsolete_key in ('verify_channel_id', 'verify_role_ids', 'unverified_role_id'):
                guild_data.pop(obsolete_key, None)
    legacy_keys = [k for k in default_guild_config() if k in data]
    if legacy_keys:
        legacy_bucket = {k: data.pop(k) for k in legacy_keys}
        legacy_bucket.pop('bounties', None)
        for obsolete_key in ('verify_channel_id', 'verify_role_ids', 'unverified_role_id'):
            legacy_bucket.pop(obsolete_key, None)
        data['_legacy_migration'] = legacy_bucket
    return data
config = load_config()

def gcfg(guild_id: int) -> dict:
    gid = str(guild_id)
    guilds = config.setdefault('guilds', {})
    if gid not in guilds or not isinstance(guilds[gid], dict):
        if '_legacy_migration' in config:
            guilds[gid] = config.pop('_legacy_migration')
        else:
            guilds[gid] = copy.deepcopy(default_guild_config())
    bucket = guilds[gid]
    for k, v in default_guild_config().items():
        if k not in bucket or (bucket[k] is None and isinstance(v, (dict, list))):
            bucket[k] = copy.deepcopy(v)
    return bucket
BOT_OWNER_IDS = {int(x) for x in os.getenv('BOT_OWNER_IDS', '').split(',') if x.strip().isdigit()}

def is_bot_owner(user: discord.abc.User | None) -> bool:
    return bool(user and user.id in BOT_OWNER_IDS)

def has_admin_access(user: discord.abc.User | None) -> bool:
    if not user:
        return False
    if is_bot_owner(user):
        return True
    perms = getattr(user, 'guild_permissions', None)
    return bool(perms and perms.administrator)

def admin_or_owner_check():

    async def predicate(interaction: discord.Interaction) -> bool:
        if has_admin_access(interaction.user):
            return True
        raise app_commands.CheckFailure('Administrator permission required.')
    return app_commands.check(predicate)

def track_created_channel(guild_id: int, channel_id: int):
    lst = gcfg(guild_id).setdefault('bot_created_channels', [])
    if channel_id not in lst:
        lst.append(channel_id)

def track_created_role(guild_id: int, role_id: int):
    lst = gcfg(guild_id).setdefault('bot_created_roles', [])
    if role_id not in lst:
        lst.append(role_id)
_channel_webhook_locks: dict[int, asyncio.Lock] = {}
_channel_webhook_cache: dict[int, int] = {}
_automod_message_times: dict[tuple[int, int], list[tuple[float, str]]] = {}
_module_sync_status: dict[int, dict] = {}
_module_sync_tasks: dict[int, asyncio.Task] = {}
_automod_notice_last: dict[tuple[int, int], float] = {}
raid_tracker: dict[str, dict[tuple[int, int], list[float]]] = {'ban': {}, 'channel': {}, 'everyone': {}}

def is_bot_creator(user: discord.Member | discord.User) -> bool:
    return user.id in BOT_OWNER_IDS

def is_server_owner_or_creator(interaction: discord.Interaction) -> bool:
    if is_bot_creator(interaction.user):
        return True
    return bool(interaction.guild and interaction.user.id == interaction.guild.owner_id)

def is_admin(member: discord.Member | discord.User) -> bool:
    if is_bot_creator(member):
        return True
    if not isinstance(member, discord.Member):
        return False
    return member.id == member.guild.owner_id or member.guild_permissions.administrator
_NAMED_STAFF_ROLES = {'admin', 'admins', 'administrator', 'administrators', 'admin team', 'moderator', 'moderators', 'mod', 'mods', 'head moderator', 'senior moderator', 'moderation team'}

def has_named_staff_role(member: discord.Member | discord.User) -> bool:
    return isinstance(member, discord.Member) and any((role.name.strip().casefold() in _NAMED_STAFF_ROLES for role in member.roles))

def is_moderation_staff(member: discord.Member | discord.User) -> bool:
    """Recognize built-in moderators and conventional Admin/Moderator role names."""
    if is_admin(member):
        return True
    if not isinstance(member, discord.Member):
        return False
    return bool(member.guild_permissions.moderate_members or member.guild_permissions.manage_messages or has_named_staff_role(member))

def has_staff_access(member: discord.Member, feature: str) -> bool:
    if is_admin(member) or member.guild_permissions.moderate_members or has_named_staff_role(member):
        return True
    cfg = gcfg(member.guild.id)
    return any((r.id in cfg.get('staff_access_roles', {}).get(feature, []) for r in member.roles))



async def global_bot_access_check(interaction: discord.Interaction) -> bool:
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return True
    if is_bot_creator(interaction.user) or interaction.user.id == interaction.guild.owner_id:
        return True
    cfg = gcfg(interaction.guild.id)
    channel_locks = cfg.get('channel_locks', {})
    lock_channel_id = getattr(interaction.channel, 'parent_id', None) or interaction.channel_id
    allowed_in_channel = channel_locks.get(str(lock_channel_id))
    if allowed_in_channel and (not any((r.id in allowed_in_channel for r in interaction.user.roles))):
        roles_txt = ', '.join((f'<@&{rid}>' for rid in allowed_in_channel))
        await interaction.response.send_message(f'🔒 **Channel Bot Lock:** Only {roles_txt} can use Mahoraga commands in this channel.', ephemeral=True)
        return False
    command = interaction.command
    if command:
        path = [command.name]
        try:
            namespace = interaction.namespace
            group = getattr(namespace, 'group', None) if namespace else None
            subcommand = getattr(namespace, 'subcommand', None) if namespace else None
            if group:
                path.append(str(group))
            if subcommand:
                path.append(str(subcommand))
        except Exception:
            pass
        locks = cfg.get('command_locks', {})
        lock_key = next((key for key in ('/'.join(path), path[0]) if locks.get(key)), None)
        locked_roles = locks.get(lock_key, []) if lock_key else []
        if locked_roles and (not any((r.id in locked_roles for r in interaction.user.roles))):
            roles_txt = ', '.join((f'<@&{rid}>' for rid in locked_roles))
            await interaction.response.send_message(f'🔒 **Command Locked:** Only members with {roles_txt} can use `/{lock_key}`. This also applies to admins.', ephemeral=True)
            return False
    allowed_roles: list[int] = cfg.get('allowed_bot_roles', [])
    if allowed_roles and (not any((r.id in allowed_roles for r in interaction.user.roles))):
        await interaction.response.send_message('🔒 **Access Restricted:** Only the roles listed in `/lock` → server-wide bot roles may use **Mahoraga** in this server.', ephemeral=True)
        return False
    if is_admin(interaction.user):
        return True
    return True
bot.tree.interaction_check = global_bot_access_check






def setup_error_hint(error: Exception) -> str:
    if isinstance(error, discord.Forbidden):
        return 'Discord denied this action. Check Manage Channels/Manage Roles and move the bot role above the roles it must manage.'
    if isinstance(error, discord.NotFound):
        return 'A selected channel or role no longer exists. Reopen `/setup` and choose it again.'
    if isinstance(error, discord.HTTPException):
        return f'Discord API error {error.code} (HTTP {error.status}). Check bot permissions and try again.'
    return f'{type(error).__name__}: {str(error)[:180]}'

async def send_mod_log(guild: discord.Guild, title: str, description: str, color: discord.Color=discord.Color.orange(), *fields, **kwargs):
    """Send one consistently formatted moderation/audit entry to the configured log channel."""
    if not guild:
        return
    cfg = gcfg(guild.id)
    log_id = cfg.get('log_channel')
    log_ch = guild.get_channel(log_id) if log_id else discord.utils.get(guild.text_channels, name='mod-logs')
    if not isinstance(log_ch, discord.TextChannel):
        return
    embed = discord.Embed(title=str(title)[:256], description=str(description or '—')[:4000], color=color, timestamp=datetime.datetime.now(datetime.timezone.utc))
    for group in fields:
        if not group:
            continue
        entries = group if isinstance(group, (list, tuple)) and group and isinstance(group[0], (list, tuple)) else [group]
        for entry in entries:
            if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                continue
            name, value = (str(entry[0])[:256], str(entry[1])[:1024])
            inline = bool(entry[2]) if len(entry) > 2 else False
            if value.strip():
                embed.add_field(name=name or 'Details', value=value, inline=inline)
    footer = kwargs.get('footer')
    if footer:
        embed.set_footer(text=str(footer)[:2048])
    content = kwargs.get('content')
    try:
        await log_ch.send(content=content, embed=embed, allowed_mentions=discord.AllowedMentions(everyone=True, roles=True, users=False) if content else discord.AllowedMentions.none())
    except (discord.Forbidden, discord.HTTPException):
        pass

def parse_duration(duration_str: str) -> datetime.timedelta | None:
    match = re.fullmatch('(\\d+)\\s*([smhd])', duration_str.strip().lower())
    if not match:
        return None
    val, unit = (int(match.group(1)), match.group(2))
    return {'s': datetime.timedelta(seconds=val), 'm': datetime.timedelta(minutes=val), 'h': datetime.timedelta(hours=val), 'd': datetime.timedelta(days=val)}[unit]

def make_muffled_text(original_text: str) -> str:
    sounds = ['MMF', 'MHM', 'MHAMD', 'MUHUHMAM', 'MMMPH', 'MHHM', 'MMFGH']
    words = [random.choice(sounds) for _ in range(max(1, min(12, len(original_text.split()))))]
    return ' '.join(words) + ('!!' if '!' in original_text else '?!' if '?' in original_text else '...')

def contains_blacklisted_word(guild_id: int, text: str) -> str | None:
    for w in gcfg(guild_id).get('blacklist_words', []):
        if re.search(f'\\b{re.escape(w)}\\b', text or '', flags=re.IGNORECASE):
            return w
    return None
_INVITE_RE = re.compile('(?:https?://)?(?:www\\.)?(?:discord\\.gg|discord(?:app)?\\.com/invite)/[\\w-]+', re.IGNORECASE)
_URL_RE = re.compile('https?://\\S+', re.IGNORECASE)
_EMOJI_RE = re.compile('[\\U0001F1E6-\\U0001FAFF\\u2600-\\u27BF]')

def detect_automod_violation(message: discord.Message, settings: dict, now: float) -> str | None:
    if not settings.get('enabled', True):
        return None
    content = message.content or ''
    if settings.get('invite_links', True) and _INVITE_RE.search(content):
        return 'Discord invite links are not allowed'
    if settings.get('all_links', False) and _URL_RE.search(content):
        return 'External links are not allowed'
    if settings.get('mention_spam', True):
        mention_count = len(message.mentions) + len(message.role_mentions)
        if message.mention_everyone or mention_count > max(1, int(settings.get('max_mentions', 5))):
            return 'Excessive mentions'
    if settings.get('excessive_caps', True):
        letters = [c for c in content if c.isalpha()]
        min_letters = max(1, int(settings.get('caps_min_letters', 12)))
        if len(letters) >= min_letters:
            caps = sum((c.isupper() for c in letters))
            if caps / len(letters) * 100 >= max(1, min(100, int(settings.get('caps_percent', 80)))):
                return 'Excessive capital letters'
    if settings.get('emoji_spam', True):
        emoji_count = len(_EMOJI_RE.findall(content)) + len(re.findall('<a?:[A-Za-z0-9_]+:\\d+>', content))
        if emoji_count > max(0, int(settings.get('emoji_limit', 12))):
            return f"Emoji spam ({emoji_count} emoji; limit {settings.get('emoji_limit', 12)})"
    if settings.get('blacklist_enabled', True):
        flagged = contains_blacklisted_word(message.guild.id, content)
        if flagged:
            return f'Blacklisted word: {flagged}'
    if settings.get('spam', True):
        key = (message.guild.id, message.author.id)
        entries = _automod_message_times.setdefault(key, [])
        normalized = re.sub('\\s+', ' ', content).strip().casefold()[:300]
        window = max(2, min(60, int(settings.get('spam_window_seconds', 10))))
        repeat_window = max(2, min(120, int(settings.get('repeat_window_seconds', 20))))
        entries[:] = [(ts, text) for ts, text in entries if now - ts <= max(window, repeat_window)]
        entries.append((now, normalized))
        flood_limit = max(3, min(30, int(settings.get('spam_message_limit', 7))))
        flood_count = sum((1 for ts, _ in entries if now - ts <= window))
        if flood_count >= flood_limit:
            return f'Message flooding ({flood_count} messages in {window}s)'
        repeat_limit = max(2, min(10, int(settings.get('repeat_limit', 3))))
        repeat_count = sum((1 for ts, text in entries if normalized and text == normalized and (now - ts <= repeat_window)))
        if repeat_count >= repeat_limit:
            return f'Repeated message spam ({repeat_count} repeats)'
        if len(_automod_message_times) > 10000:
            for old_key, values in list(_automod_message_times.items()):
                if not values or now - values[-1][0] > 180:
                    _automod_message_times.pop(old_key, None)
    return None

def automod_member_exempt(message: discord.Message, settings: dict) -> bool:
    if message.author.id in set(settings.get('exempt_user_ids', [])):
        return True
    if message.channel.id in set(settings.get('exempt_channel_ids', [])):
        return True
    role_ids = set(settings.get('exempt_role_ids', []))
    return isinstance(message.author, discord.Member) and any((r.id in role_ids for r in message.author.roles))

async def apply_automod_action(message: discord.Message, reason: str, now: float):
    cfg = gcfg(message.guild.id)
    uid = str(message.author.id)
    settings = cfg.get('automod_settings', {})
    action_mode = settings.get('action', 'delete_warn')
    if action_mode in {'delete', 'delete_warn'}:
        try:
            await message.delete()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass
    warns = cfg.setdefault('warnings', {}).setdefault(uid, [])
    if action_mode in {'warn', 'delete_warn'}:
        warns.append({'reason': f'AutoMod: {reason}', 'mod_id': bot.user.id if bot.user else 0, 'ts': int(now)})
    threshold = max(2, min(20, int(settings.get('warning_threshold', 5))))
    timeout_minutes = max(1, min(10080, int(settings.get('timeout_minutes', 5))))
    timed_out = False
    if action_mode in {'warn', 'delete_warn'} and len(warns) >= threshold:
        try:
            await message.author.timeout(datetime.timedelta(minutes=timeout_minutes), reason=f'AutoMod threshold reached: {reason}')
            timed_out = True
            cfg['warnings'][uid] = []
        except (discord.Forbidden, discord.HTTPException):
            pass
    save_config(config)
    key = (message.guild.id, message.author.id)
    if len(_automod_notice_last) > 5000:
        for old_key, old_ts in list(_automod_notice_last.items()):
            if now - old_ts > 300:
                _automod_notice_last.pop(old_key, None)
    last = _automod_notice_last.get(key, 0.0)
    should_announce = now - last >= 5
    if should_announce and settings.get('notify_user', True):
        _automod_notice_last[key] = now
        verb = 'was removed' if action_mode in {'delete', 'delete_warn'} else 'was flagged'
        notice = f'🚫 {message.author.mention}, your message {verb}: **{reason}**. ' + (f'You reached {threshold} strikes and received a {timeout_minutes}-minute timeout.' if timed_out else f'Warning {len(warns)}/{threshold}.' if action_mode in {'warn', 'delete_warn'} else '')
        try:
            await message.channel.send(notice, delete_after=8, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass
    if settings.get('log_actions', True):
        log_channel_id = settings.get('log_channel_id')
        log_channel = message.guild.get_channel(log_channel_id) if log_channel_id else None
        if log_channel and isinstance(log_channel, discord.TextChannel):
            try:
                await log_channel.send(embed=discord.Embed(title='🛡️ AutoMod Action', description=f'**Member:** {message.author.mention}\n**Channel:** {message.channel.mention}\n**Reason:** {reason}', color=discord.Color.orange()))
            except discord.HTTPException:
                pass
        else:
            await send_mod_log(message.guild, '🛡️ AutoMod Action', f'**Member:** {message.author.mention}\n**Channel:** {message.channel.mention}\n**Reason:** {reason}', discord.Color.orange(), [('Message', (message.content or '[attachment]')[:1000], False)])

class TicketControlView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    def _is_ticket_staff(self, interaction: discord.Interaction) -> bool:
        if not isinstance(interaction.user, discord.Member):
            return False
        if is_admin(interaction.user) or interaction.user.guild_permissions.manage_channels:
            return True
        staff_rid = gcfg(interaction.guild.id).get('ticket_config', {}).get('staff_role_id')
        return bool(staff_rid and any(r.id == staff_rid for r in interaction.user.roles))

    @discord.ui.button(label='Claim Ticket', style=discord.ButtonStyle.primary, emoji='🙋', custom_id='ticket_claim_btn')
    async def claim_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_ticket_staff(interaction):
            await interaction.response.send_message('Only configured ticket staff or administrators can claim tickets.', ephemeral=True)
            return
        info = gcfg(interaction.guild.id).get('active_tickets', {}).get(str(interaction.channel.id))
        if not info or info.get('status') == 'closed':
            await interaction.response.send_message('This is not an open ticket.', ephemeral=True)
            return
        if info.get('claimed_by') and info['claimed_by'] != interaction.user.id:
            await interaction.response.send_message(f"This ticket is already claimed by <@{info['claimed_by']}>.", ephemeral=True)
            return
        info['claimed_by'] = interaction.user.id
        save_config(config)
        await interaction.response.send_message(f'🙋 {interaction.user.mention} claimed this ticket.', ephemeral=False)

    @discord.ui.button(label='Close Ticket', style=discord.ButtonStyle.danger, emoji='🔒', custom_id='ticket_close_btn')
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild, channel = interaction.guild, interaction.channel
        cfg = gcfg(guild.id)
        info = cfg.get('active_tickets', {}).get(str(channel.id))
        if not info:
            await interaction.response.send_message('This channel is not tracked as an active ticket.', ephemeral=True)
            return
        opener_id = info.get('opener_id') or info.get('creator_id')
        if not self._is_ticket_staff(interaction) and interaction.user.id != opener_id:
            await interaction.response.send_message('Only the ticket opener or configured staff can close this ticket.', ephemeral=True)
            return
        if info.get('status') == 'closed':
            await interaction.response.send_message('This ticket is already closed.', ephemeral=True)
            return
        await interaction.response.defer()
        info['status'] = 'closed'
        info['closed_by'] = interaction.user.id
        info['closed_at'] = int(time.time())
        save_config(config)
        try:
            opener = guild.get_member(int(opener_id)) if opener_id else None
            if opener:
                await channel.set_permissions(opener, view_channel=True, send_messages=False, read_message_history=True)
            await channel.edit(name=f"closed-{channel.name}"[:100], reason=f"Ticket closed by {interaction.user}")
        except (discord.Forbidden, discord.HTTPException):
            pass

        # Export a readable transcript before the channel is archived.
        transcript_lines = [
            f"Ticket transcript — {guild.name}",
            f"Channel: #{channel.name} ({channel.id})",
            f"Opened by: {opener_id or 'Unknown'}",
            f"Topic: {info.get('topic', 'General Support')}",
            f"Claimed by: {info.get('claimed_by') or 'Unclaimed'}",
            f"Closed by: {interaction.user} ({interaction.user.id})",
            "-" * 72
        ]
        try:
            async for msg in channel.history(limit=1000, oldest_first=True):
                stamp = msg.created_at.strftime('%Y-%m-%d %H:%M:%S UTC')
                body = (msg.clean_content or '[no text]').replace('\r', ' ').replace('\n', ' ')
                transcript_lines.append(f"[{stamp}] {msg.author} ({msg.author.id}): {body}")
                for attachment in msg.attachments:
                    transcript_lines.append(f"  Attachment: {attachment.filename} — {attachment.url}")
                for embed in msg.embeds:
                    if embed.title or embed.description:
                        transcript_lines.append(f"  Embed: {embed.title or ''} {embed.description or ''}".strip())
        except (discord.Forbidden, discord.HTTPException) as exc:
            transcript_lines.append(f"[Transcript warning: {type(exc).__name__}]")
        transcript = "\n".join(transcript_lines)
        transcript_file = discord.File(io.BytesIO(transcript.encode('utf-8')), filename=f"ticket-{channel.id}-transcript.txt")

        ticket_cfg = cfg.get('ticket_config', {})
        transcript_id = ticket_cfg.get('transcript_channel_id') or ticket_cfg.get('log_channel_id') or cfg.get('log_channel')
        log_channel = guild.get_channel(int(transcript_id)) if transcript_id else discord.utils.get(guild.text_channels, name='mod-logs')
        if log_channel:
            embed = discord.Embed(
                title='🎫 Ticket Archived',
                description=f"**Ticket:** `#{channel.name}`\n**Topic:** {info.get('topic', 'General Support')}\n**Opened by:** <@{opener_id}>\n**Claimed by:** {f'<@{info.get("claimed_by")}>' if info.get('claimed_by') else 'Unclaimed'}\n**Closed by:** {interaction.user.mention}",
                color=discord.Color.orange()
            )
            try:
                await log_channel.send(embed=embed, file=transcript_file)
            except (discord.Forbidden, discord.HTTPException):
                await interaction.followup.send('Ticket was closed, but I could not upload the transcript. Check the transcript channel permissions.', ephemeral=True)
        await interaction.followup.send('🔒 Ticket closed and archived. The transcript was sent to the configured transcript/log channel when available.', ephemeral=True)

    @discord.ui.button(label='Reopen Ticket', style=discord.ButtonStyle.success, emoji='🔓', custom_id='ticket_reopen_btn')
    async def reopen_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_ticket_staff(interaction):
            await interaction.response.send_message('Only configured ticket staff or administrators can reopen tickets.', ephemeral=True)
            return
        cfg = gcfg(interaction.guild.id)
        info = cfg.get('active_tickets', {}).get(str(interaction.channel.id))
        if not info or info.get('status') != 'closed':
            await interaction.response.send_message('This ticket is not archived.', ephemeral=True)
            return
        opener_id = info.get('opener_id') or info.get('creator_id')
        opener = interaction.guild.get_member(int(opener_id)) if opener_id else None
        try:
            if opener:
                await interaction.channel.set_permissions(opener, view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
            if interaction.channel.name.startswith('closed-'):
                await interaction.channel.edit(name=interaction.channel.name[7:], reason=f"Ticket reopened by {interaction.user}")
        except (discord.Forbidden, discord.HTTPException):
            await interaction.response.send_message('I could not restore the ticket permissions. Check Manage Channels.', ephemeral=True)
            return
        info['status'] = 'open'
        info['reopened_by'] = interaction.user.id
        info['reopened_at'] = int(time.time())
        save_config(config)
        await interaction.response.send_message(f'🔓 Ticket reopened by {interaction.user.mention}.', ephemeral=False)

class TicketWizardEmbedModal(discord.ui.Modal, title='✏️ Customize Ticket Panel Text'):
    title_in = discord.ui.TextInput(label='Panel Title', max_length=100, default='🎫 Support & Assistance Tickets')
    desc_in = discord.ui.TextInput(label='Panel Description', style=discord.TextStyle.paragraph, max_length=500, default='Need help or have a question? Pick a category from the dropdown below to open a private ticket!')
    cat_name_in = discord.ui.TextInput(label='Hidden Ticket Category Name', max_length=50, default='Tickets')

    def __init__(self, wizard: 'TicketSetupWizardView'):
        super().__init__()
        self.wizard = wizard
        self.title_in.default = wizard.title
        self.desc_in.default = wizard.description
        self.cat_name_in.default = wizard.category_name

    async def on_submit(self, interaction: discord.Interaction):
        self.wizard.title = self.title_in.value.strip() or '🎫 Support & Assistance Tickets'
        self.wizard.description = self.desc_in.value.strip() or 'Select a category below to open a ticket.'
        self.wizard.category_name = self.cat_name_in.value.strip() or 'Tickets'
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class TicketWizardTopicsModal(discord.ui.Modal, title='🏷️ Set Ticket Categories (Comma Separated)'):
    topics_in = discord.ui.TextInput(label='Up to 10 Categories (separated by commas)', style=discord.TextStyle.paragraph, placeholder='General Support, Player Report, Appeal / Court Inquiry', default='General Support, Player Report, Appeal / Court Inquiry', max_length=400)

    def __init__(self, wizard: 'TicketSetupWizardView'):
        super().__init__()
        self.wizard = wizard
        self.topics_in.default = ', '.join(wizard.topics)

    async def on_submit(self, interaction: discord.Interaction):
        parsed = [t.strip() for t in self.topics_in.value.split(',') if t.strip()][:10]
        if parsed:
            self.wizard.topics = parsed
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class TicketStaffRoleSelect(discord.ui.RoleSelect):

    def __init__(self, wizard: 'TicketSetupWizardView'):
        super().__init__(placeholder='🔽 Pick your Ticket Helper / Staff role (or leave blank to auto-create)...', min_values=0, max_values=1, row=0)
        self.wizard = wizard

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            await interaction.response.send_message('Run `/ticket_setup` yourself to use this wizard!', ephemeral=True)
            return
        self.wizard.staff_role = next(iter(self.values), None)
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class TicketCategorySelect(discord.ui.ChannelSelect):

    def __init__(self, wizard: 'TicketSetupWizardView'):
        super().__init__(placeholder='🔽 Optional: Pick an existing Category (or skip to auto-create hidden one)...', channel_types=[discord.ChannelType.category], min_values=0, max_values=1, row=1)
        self.wizard = wizard

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            await interaction.response.send_message('Run `/ticket_setup` yourself!', ephemeral=True)
            return
        self.wizard.existing_category = next(iter(self.values), None)
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class TicketSetupWizardView(discord.ui.View):

    def __init__(self, author_id: int, panel_channel: discord.TextChannel):
        super().__init__(timeout=600)
        self.author_id = author_id
        self.panel_channel = panel_channel
        self.staff_role: discord.Role | None = None
        self.existing_category: discord.app_commands.AppCommandChannel | None = None
        self.category_name = 'Tickets'
        self.title = '🎫 Support & Assistance Tickets'
        self.description = 'Need help, want to report an issue, or have a question? Select a category from the dropdown menu below to open a private ticket!'
        self.topics = ['General Support', 'Player Report', 'Appeal / Court Inquiry']
        self.add_item(TicketStaffRoleSelect(self))
        self.add_item(TicketCategorySelect(self))

    def build_embed(self) -> discord.Embed:
        role_txt = self.staff_role.mention if self.staff_role else '`Auto-create @Ticket Helper`'
        cat_txt = f'**{self.existing_category.name}** (Existing — will be locked to Admins & Helpers)' if self.existing_category else f"`Auto-create hidden '{self.category_name}' category`"
        topics_txt = '\n'.join((f'• `{t}`' for t in self.topics))
        return discord.Embed(title='🎫 Step-by-Step Ticket Panel Setup', description=f"Follow the simple steps below to post your ticket menu in {self.panel_channel.mention}:\n\n**1. Ticket Staff Role:** {role_txt}\n**2. Ticket Category:** {cat_txt}\n**3. Panel Title:** `{self.title}`\n**4. Dropdown Categories:**\n{topics_txt}\n\n*Click **✅ Finish & Post Panel** whenever you're ready!*", color=discord.Color.blurple())

    @discord.ui.button(label='🏷️ Edit Categories', style=discord.ButtonStyle.secondary, row=2)
    async def edit_topics_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message('Run `/ticket_setup` yourself!', ephemeral=True)
            return
        await interaction.response.send_modal(TicketWizardTopicsModal(self))

    @discord.ui.button(label='✏️ Edit Title & Text', style=discord.ButtonStyle.secondary, row=2)
    async def edit_text_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message('Run `/ticket_setup` yourself!', ephemeral=True)
            return
        await interaction.response.send_modal(TicketWizardEmbedModal(self))

    @discord.ui.button(label='✅ Finish & Post Panel', style=discord.ButtonStyle.success, row=2)
    async def finish_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message('Run `/ticket_setup` yourself!', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        cfg = gcfg(guild.id)
        staff_role = self.staff_role or discord.utils.get(guild.roles, name='Ticket Helper')
        if not staff_role:
            staff_role = await guild.create_role(name='Ticket Helper', color=discord.Color.blue(), reason='Ticket Helper Staff Role')
            track_created_role(guild.id, staff_role.id)
        cat_overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False), guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, manage_messages=True, attach_files=True), staff_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True)}
        if self.existing_category:
            cat = guild.get_channel(self.existing_category.id)
            if cat:
                try:
                    await cat.edit(overwrites=cat_overwrites)
                except discord.Forbidden:
                    pass
        else:
            cat = await guild.create_category(self.category_name, overwrites=cat_overwrites)
            track_created_channel(guild.id, cat.id)
        t_cfg = cfg.setdefault('ticket_config', {})
        t_cfg.update({
            'category_id': cat.id,
            'staff_role_id': staff_role.id,
            'counter': t_cfg.get('counter', 0),
            'topics': self.topics,
            'title': self.title,
            'description': self.description,
            'panel_channel_id': self.panel_channel.id,
            'enabled': t_cfg.get('enabled', True)
        })
        embed = discord.Embed(title=self.title, description=self.description, color=discord.Color.blurple())
        embed.set_footer(text='Select a category below • Ticket transcripts are sent to the configured transcript channel.')
        panel_message = await self.panel_channel.send(embed=embed, view=TicketPanelView(self.topics))
        t_cfg['panel_message_id'] = panel_message.id
        save_config(config)
        for item in self.children:
            item.disabled = True
        await interaction.edit_original_response(content=f'✅ **Ticket Panel Posted in {self.panel_channel.mention}!** (Category **{cat.name}** is hidden from everyone except Admins & {staff_role.mention})', embed=self.build_embed(), view=self)

tickets_group = app_commands.Group(name='tickets', description='Configure and manage support tickets.', guild_only=True)

@tickets_group.command(name='setup', description='Create a ticket panel so members can contact your staff team.')
@admin_or_owner_check()
async def ticket_setup(interaction: discord.Interaction, panel_channel: discord.TextChannel):
    wizard = TicketSetupWizardView(author_id=interaction.user.id, panel_channel=panel_channel)
    await interaction.response.send_message(embed=wizard.build_embed(), view=wizard, ephemeral=True)

@tickets_group.command(name='add', description='Give a member access to the ticket you are viewing.')
async def ticket_add(interaction: discord.Interaction, member: discord.Member):
    cfg = gcfg(interaction.guild.id)
    t_info = cfg.get('active_tickets', {}).get(str(interaction.channel.id))
    staff_rid = cfg.get('ticket_config', {}).get('staff_role_id')
    is_t_staff = is_admin(interaction.user) or interaction.user.guild_permissions.manage_channels or (staff_rid and any((r.id == staff_rid for r in interaction.user.roles)))
    if not t_info or not is_t_staff:
        await interaction.response.send_message('This command can only be used inside an active ticket by **Ticket Helpers** or **Admins**.', ephemeral=True)
        return
    overwrites = dict(interaction.channel.overwrites)
    overwrites[member] = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, read_message_history=True, attach_files=True
    )
    try:
        await interaction.channel.edit(overwrites=overwrites, reason=f'Ticket access granted by {interaction.user}')
    except discord.Forbidden:
        await interaction.response.send_message("⚠️ I don't have **Manage Channels** permission to grant access to this ticket.", ephemeral=True)
        return
    await interaction.response.send_message(f'✅ Granted {member.mention} access to this ticket — they can now view and send messages.', ephemeral=False)

@tasks.loop(minutes=1)
async def background_scheduler():
    """Deliver scheduled server events; no retired game or roleplay timers."""
    now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
    changed = False
    for guild in list(bot.guilds):
        cfg = gcfg(guild.id)
        pending = []
        for event in cfg.get('scheduled_events', []):
            try:
                due = float(event.get('timestamp', 0)) <= now_ts
            except (TypeError, ValueError):
                due = False
            if not due:
                pending.append(event)
                continue
            channel = guild.get_channel(int(event.get('channel_id', 0) or 0))
            if channel:
                embed = discord.Embed(title=f"📅 EVENT STARTING NOW: {event.get('title', 'Server Event')}", description=f"{event.get('description', '')}\n\n**Hosted by:** <@{event.get('host_id')}>", color=discord.Color.gold())
                try:
                    await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                except (discord.Forbidden, discord.HTTPException) as exc:
                    print(f'Scheduled event delivery failed in {guild.id}: {exc}', flush=True)
            changed = True
        if len(pending) != len(cfg.get('scheduled_events', [])):
            cfg['scheduled_events'] = pending
    if changed:
        save_config(config)

class TempVoiceControlView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    def _is_vc_owner(self, interaction: discord.Interaction) -> bool:
        if not isinstance(interaction.user, discord.Member) or not interaction.user.voice or (not interaction.user.voice.channel):
            return False
        vc = interaction.user.voice.channel
        owner_id = gcfg(interaction.guild.id).get('temp_vcs', {}).get(str(vc.id))
        return owner_id == interaction.user.id or is_admin(interaction.user)

    @discord.ui.button(label='Lock', style=discord.ButtonStyle.secondary, emoji='🔒', custom_id='tv_lock')
    async def lock_vc(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_vc_owner(interaction):
            await interaction.response.send_message('Only the voice room owner can lock this VC!', ephemeral=True)
            return
        vc = interaction.user.voice.channel
        await vc.set_permissions(interaction.guild.default_role, connect=False)
        await interaction.response.send_message('🔒 Voice channel locked.', ephemeral=True)

    @discord.ui.button(label='Unlock', style=discord.ButtonStyle.secondary, emoji='🔓', custom_id='tv_unlock')
    async def unlock_vc(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_vc_owner(interaction):
            await interaction.response.send_message('Only the voice room owner can unlock this VC!', ephemeral=True)
            return
        vc = interaction.user.voice.channel
        await vc.set_permissions(interaction.guild.default_role, connect=True)
        await interaction.response.send_message('🔓 Voice channel unlocked.', ephemeral=True)

    @discord.ui.button(label='Limit 2', style=discord.ButtonStyle.secondary, emoji='👥', custom_id='tv_limit_2')
    async def limit_2(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_vc_owner(interaction):
            await interaction.response.send_message('Only the voice room owner can change this limit!', ephemeral=True)
            return
        await interaction.user.voice.channel.edit(user_limit=2)
        await interaction.response.send_message('User limit set to **2**.', ephemeral=True)

    @discord.ui.button(label='Unlimited', style=discord.ButtonStyle.secondary, emoji='♾️', custom_id='tv_limit_0')
    async def limit_0(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_vc_owner(interaction):
            await interaction.response.send_message('Only the voice room owner can change this limit!', ephemeral=True)
            return
        await interaction.user.voice.channel.edit(user_limit=0)
        await interaction.response.send_message('User limit removed.', ephemeral=True)

class TicketTopicSelect(discord.ui.Select):

    def __init__(self, topics: list[str], page: int=0):
        self.topics = list(topics) or ['General Support']
        self.page = max(0, int(page))
        page_topics = self.topics[self.page * 25:(self.page + 1) * 25]
        opts = [discord.SelectOption(label=t[:100], value=str(self.page * 25 + i), emoji='🎫') for i, t in enumerate(page_topics)]
        super().__init__(placeholder=f'🎫 Choose a ticket reason (Page {self.page + 1}/{max(1, math.ceil(len(self.topics) / 25))})...', min_values=1, max_values=1, options=opts, custom_id='mahoraga_ticket_select')

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        cfg = gcfg(guild.id)
        t_cfg = cfg.setdefault('ticket_config', {'category_id': None, 'staff_role_id': None, 'counter': 0, 'topics': ['General Support']})
        if not t_cfg.get('enabled', True):
            await interaction.followup.send('The ticket system is currently disabled by server staff.', ephemeral=True)
            return
        max_active = max(1, min(10, int(t_cfg.get('max_active_per_user', 3))))
        open_count = sum(1 for ticket in cfg.get('active_tickets', {}).values()
                         if int(ticket.get('opener_id') or ticket.get('creator_id') or 0) == interaction.user.id
                         and ticket.get('status', 'open') == 'open')
        if open_count >= max_active:
            await interaction.followup.send(f'You already have {open_count} open tickets (limit: {max_active}). Please continue in an existing ticket or ask staff for help.', ephemeral=True)
            return
        idx = int(next(iter(self.values), '0'))
        topics = list(t_cfg.get('topics') or self.topics)
        chosen_topic = topics[idx] if 0 <= idx < len(topics) else 'General Support'
        t_cfg['counter'] = t_cfg.get('counter', 0) + 1
        num = t_cfg['counter']
        staff_role = guild.get_role(t_cfg['staff_role_id']) if t_cfg.get('staff_role_id') else None
        cat = guild.get_channel(t_cfg['category_id']) if t_cfg.get('category_id') else discord.utils.get(guild.categories, name='Tickets')
        overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False), interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True), guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, manage_messages=True, attach_files=True)}
        if staff_role:
            overwrites[staff_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
        ch_name = f"ticket-{num:04d}-{re.sub('[^a-z0-9]+', '-', interaction.user.name.lower()).strip('-')[:15]}"
        ticket_ch = await guild.create_text_channel(ch_name, category=cat, overwrites=overwrites, reason=f'Ticket #{num} opened by {interaction.user}')
        track_created_channel(guild.id, ticket_ch.id)
        cfg.setdefault('active_tickets', {})[str(ticket_ch.id)] = {'opener_id': interaction.user.id, 'topic': chosen_topic, 'claimed_by': None, 'num': num, 'status': 'open', 'created_at': int(time.time())}
        save_config(config)
        ping_txt = f'{interaction.user.mention}' + (f' {staff_role.mention}' if staff_role else '')
        embed = discord.Embed(title=f'🎫 Ticket #{num:04d} — {chosen_topic}', description=f'Welcome {interaction.user.mention}! Please describe your issue below and a staff member will assist you shortly.', color=discord.Color.blurple())
        await ticket_ch.send(content=ping_txt, embed=embed, view=TicketControlView())
        await interaction.followup.send(f'✅ Ticket created: {ticket_ch.mention}', ephemeral=True)

class TicketPanelPageButton(discord.ui.Button):

    def __init__(self, direction: int, page: int, pages: int):
        self.direction = direction
        super().__init__(label='◀ Previous' if direction < 0 else 'Next ▶', style=discord.ButtonStyle.secondary, custom_id='mahoraga_ticket_page_prev' if direction < 0 else 'mahoraga_ticket_page_next', disabled=page <= 0 if direction < 0 else page >= pages - 1, row=1)

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        if not isinstance(view, TicketPanelView):
            return
        view.page = max(0, min(view.page_count() - 1, view.page + self.direction))
        view.refresh()
        await interaction.response.edit_message(view=view)

class TicketPanelView(discord.ui.View):

    def __init__(self, topics: list[str], page: int=0):
        super().__init__(timeout=None)
        self.topics = list(topics) or ['General Support']
        self.page = max(0, min(max(0, math.ceil(len(self.topics) / 25) - 1), int(page)))
        self.refresh()

    def page_count(self) -> int:
        return max(1, math.ceil(len(self.topics) / 25))

    def refresh(self):
        self.clear_items()
        self.add_item(TicketTopicSelect(self.topics, self.page))
        if self.page_count() > 1:
            self.add_item(TicketPanelPageButton(-1, self.page, self.page_count()))
            self.add_item(TicketPanelPageButton(1, self.page, self.page_count()))

class DynamicRoleButton(discord.ui.DynamicItem[discord.ui.Button], template='maho_role:(?P<role_id>\\d+)(?::(?P<req_id>\\d+))?'):

    def __init__(self, role_id: int, label: str='Toggle Role', emoji: str | None=None, style: discord.ButtonStyle=discord.ButtonStyle.secondary, req_role_id: int | None=None):
        cid = f'maho_role:{role_id}:{req_role_id}' if req_role_id else f'maho_role:{role_id}'
        super().__init__(discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=cid))
        self.role_id = role_id
        self.req_role_id = req_role_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        req_raw = match.groupdict().get('req_id')
        return cls(role_id=int(match['role_id']), label=item.label or 'Toggle Role', emoji=item.emoji, style=item.style, req_role_id=int(req_raw) if req_raw else None)

    async def callback(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member):
            return
        if self.req_role_id and (not any((r.id == self.req_role_id for r in interaction.user.roles))) and (not is_admin(interaction.user)):
            await interaction.response.send_message(f'🔒 You must have the <@&{self.req_role_id}> role to claim this!', ephemeral=True)
            return
        role = interaction.guild.get_role(self.role_id)
        if not role:
            await interaction.response.send_message('That role no longer exists.', ephemeral=True)
            return
        try:
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role, reason='Self-Role toggle')
                await interaction.response.send_message(f'➖ Removed {role.mention}.', ephemeral=True)
            else:
                await interaction.user.add_roles(role, reason='Self-Role toggle')
                await interaction.response.send_message(f'➕ Added {role.mention}.', ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message('⚠️ Drag **Mahoraga** higher in **Server Settings → Roles** to assign this role!', ephemeral=True)

async def _health_check(request):
    return web.Response(text='Mahoraga Bot is running!')

@bot.event
async def setup_hook():
    """Prepare persistent UI and schedulers without letting one optional feature
    prevent the Discord client from logging in and serving every other command.
    """
    print(f"Mahoraga startup: discord.py={getattr(discord, '__version__', 'unknown')} python={__import__('sys').version.split()[0]} registered_commands={len(bot.tree.get_commands())}", flush=True)
    all_topics = []
    for g_data in config.get('guilds', {}).values():
        if not isinstance(g_data, dict):
            continue
        for topic in g_data.get('ticket_config', {}).get('topics', []):
            if topic not in all_topics:
                all_topics.append(topic)
    for view_factory in (TempVoiceControlView, TicketControlView):
        try:
            bot.add_view(view_factory())
            print(f'Persistent view registered: {view_factory.__name__}', flush=True)
        except Exception as exc:
            print(f'Persistent view registration failed ({view_factory.__name__}): {type(exc).__name__}: {exc}', flush=True)
    try:
        bot.add_view(TicketPanelView(all_topics or ['General Support']))
        print('Persistent ticket panel view registered.', flush=True)
    except Exception as exc:
        print(f'Persistent ticket panel registration failed: {type(exc).__name__}: {exc}', flush=True)
    try:
        if hasattr(bot, 'add_dynamic_items'):
            bot.add_dynamic_items(DynamicRoleButton)
        else:
            print('WARNING: This discord.py version does not support DynamicItem role buttons. Upgrade discord.py to >=2.4.', flush=True)
    except Exception as exc:
        print(f'Dynamic role-button registration failed: {type(exc).__name__}: {exc}', flush=True)
    for scheduler in (background_scheduler,):
        try:
            if not scheduler.is_running():
                scheduler.start()
        except Exception as exc:
            print(f'Scheduler startup failed ({scheduler.coro.__name__}): {type(exc).__name__}: {exc}', flush=True)
    # NEXUS main.py owns slash-command synchronization. Module commands are not globally synced here.

async def ensure_mahoraga_role(guild: discord.Guild) -> str:
    white = discord.Color.from_rgb(255, 255, 255)
    m_role = discord.utils.get(guild.roles, name='Mahoraga')
    if not m_role:
        try:
            m_role = await guild.create_role(name='Mahoraga', color=white, hoist=True, reason='Mahoraga Bot Identity Role')
            track_created_role(guild.id, m_role.id)
        except discord.Forbidden:
            return '⚠️ Missing `Manage Roles` permission to create the white **Mahoraga** role.'
    else:
        try:
            await m_role.edit(color=white, hoist=True)
        except discord.Forbidden:
            pass
    if m_role not in guild.me.roles:
        try:
            await guild.me.add_roles(m_role, reason='Assigning Mahoraga role')
        except discord.Forbidden:
            pass
    bot_top = guild.me.top_role.position
    higher_roles = [r.name for r in guild.roles if not r.is_default() and (not r.managed) and (r.position > bot_top)]
    if higher_roles:
        return f"🤍 White (`#FFFFFF`) role {m_role.mention} ready!\n⚠️ **Drag to Top:** Open **Server Settings → Roles** and drag **Mahoraga** **above** `{', '.join(higher_roles[:5])}`!"
    return f'🤍 White (`#FFFFFF`) role {m_role.mention} is active and at the top!'

@bot.tree.command(name='setup', description='Set up or reconnect the bot features in your server.')
@admin_or_owner_check()
async def master_setup(interaction: discord.Interaction, ping_role: discord.Role | None=None):
    wizard = UnifiedSetupWizard(author_id=interaction.user.id, guild=interaction.guild, ping_role=ping_role)
    await interaction.response.send_message(embed=wizard.build_embed(), view=wizard, ephemeral=True)












async def _command_name_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    """Suggest registered slash commands for the /lock command option."""
    commands = bot.tree.get_commands(guild=interaction.guild)
    names: list[str] = []

    def collect(items):
        for item in items:
            name = getattr(item, "qualified_name", getattr(item, "name", ""))
            if name:
                names.append(str(name))
            children = getattr(item, "commands", None)
            if children:
                collect(children)

    collect(commands)
    query = (current or "").strip().lower()
    matches = sorted({name for name in names if query in name.lower()})
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name in matches[:25]
    ]


@bot.tree.command(name='lock', description='Manage all Mahoraga command, channel, and role access locks.')
@app_commands.choices(action=[app_commands.Choice(name='Lock Command to Role', value='command_add'), app_commands.Choice(name='Remove Role from Command Lock', value='command_remove'), app_commands.Choice(name='Unlock Command', value='command_clear'), app_commands.Choice(name='List Command Locks', value='command_list'), app_commands.Choice(name='Allow Role to Use Bot Server-Wide', value='bot_add'), app_commands.Choice(name='Remove Server-Wide Bot Role', value='bot_remove'), app_commands.Choice(name='Clear Server-Wide Bot Lock', value='bot_clear'), app_commands.Choice(name='List Server-Wide Bot Roles', value='bot_list'), app_commands.Choice(name='Lock Channel to Roles', value='channel_set'), app_commands.Choice(name='Remove Role from Channel Lock', value='channel_remove'), app_commands.Choice(name='Unlock Channel', value='channel_clear'), app_commands.Choice(name='List Channel Locks', value='channel_list')])
@app_commands.autocomplete(command=_command_name_autocomplete)
@app_commands.describe(action='Choose which access rule to manage.', command='Slash command to lock (for command actions).', channel='Channel where only selected roles may use Mahoraga (for channel actions).', role='Role to allow for the selected lock.')
async def lock_command(interaction: discord.Interaction, action: app_commands.Choice[str], command: str | None=None, channel: discord.abc.GuildChannel | None=None, role: discord.Role | None=None):
    if not is_server_owner_or_creator(interaction):
        await interaction.response.send_message('🔒 Only the **Server Owner** or **Bot Creator** can manage `/lock`!', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    command_locks: dict[str, list[int]] = cfg.setdefault('command_locks', {})
    channel_locks: dict[str, list[int]] = cfg.setdefault('channel_locks', {})
    bot_roles: list[int] = cfg.setdefault('allowed_bot_roles', [])
    mode = action.value
    if mode == 'command_list':
        active = {k: v for k, v in command_locks.items() if v}
        lines = [f"• `/{name}` → {', '.join((f'<@&{rid}>' for rid in ids))}" for name, ids in active.items()]
        await interaction.response.send_message(embed=discord.Embed(title='🔒 Command Role Locks', description='\n'.join(lines) if lines else 'No command locks are active.', color=discord.Color.red()), ephemeral=True)
        return
    if mode == 'bot_list':
        await interaction.response.send_message('🔒 **Server-wide allowed roles:** ' + (', '.join((f'<@&{rid}>' for rid in bot_roles)) if bot_roles else 'No global role restriction is active.'), ephemeral=True)
        return
    if mode == 'channel_list':
        lines = [f"• <#{cid}> → {', '.join((f'<@&{rid}>' for rid in ids))}" for cid, ids in channel_locks.items() if ids]
        await interaction.response.send_message(embed=discord.Embed(title='🔒 Channel Bot Locks', description='\n'.join(lines) if lines else 'No channel locks are active.', color=discord.Color.red()), ephemeral=True)
        return
    if mode.startswith('command_'):
        if not command:
            await interaction.response.send_message('Choose a slash command in the **command** field.', ephemeral=True)
            return
        key = command.strip().lstrip('/').lower()
        if mode == 'command_clear':
            command_locks.pop(key, None)
            save_config(config)
            await interaction.response.send_message(f'🔓 Removed the role lock from `/{key}`.', ephemeral=True)
            return
        if not role:
            await interaction.response.send_message('Select a role for this command lock.', ephemeral=True)
            return
        ids = command_locks.setdefault(key, [])
        if mode == 'command_add':
            if role.id not in ids:
                ids.append(role.id)
            message = f'🔒 `/{key}` now requires {role.mention}. This command lock applies even to admins.'
        else:
            if role.id in ids:
                ids.remove(role.id)
            if not ids:
                command_locks.pop(key, None)
            message = f'Removed {role.mention} from the `/{key}` lock.'
        save_config(config)
        await interaction.response.send_message(message, ephemeral=True)
        return
    if mode.startswith('bot_'):
        if mode == 'bot_clear':
            cfg['allowed_bot_roles'] = []
            save_config(config)
            await interaction.response.send_message('🔓 Server-wide bot role restriction cleared.', ephemeral=True)
            return
        if not role:
            await interaction.response.send_message('Select a role for the server-wide bot access rule.', ephemeral=True)
            return
        if mode == 'bot_add':
            if role.id not in bot_roles:
                bot_roles.append(role.id)
            message = f'🔒 {role.mention} can now use Mahoraga server-wide.'
        else:
            if role.id in bot_roles:
                bot_roles.remove(role.id)
            message = f'Removed {role.mention} from the server-wide bot allowlist.'
        save_config(config)
        await interaction.response.send_message(message, ephemeral=True)
        return
    if mode.startswith('channel_'):
        if not channel:
            await interaction.response.send_message('Select a channel for this channel lock.', ephemeral=True)
            return
        cid = str(channel.id)
        if mode == 'channel_clear':
            channel_locks.pop(cid, None)
            save_config(config)
            await interaction.response.send_message(f'🔓 Mahoraga channel lock removed from {channel.mention}.', ephemeral=True)
            return
        if not role:
            await interaction.response.send_message('Select a role allowed to use Mahoraga in this channel.', ephemeral=True)
            return
        ids = channel_locks.setdefault(cid, [])
        if mode == 'channel_set':
            if role.id not in ids:
                ids.append(role.id)
            message = f"🔒 Only {', '.join((f'<@&{rid}>' for rid in ids))} can use Mahoraga commands in {channel.mention}."
        else:
            if role.id in ids:
                ids.remove(role.id)
            if not ids:
                channel_locks.pop(cid, None)
            message = f'Removed {role.mention} from the Mahoraga access lock in {channel.mention}.'
        save_config(config)
        await interaction.response.send_message(message, ephemeral=True)
        return

@admin_or_owner_check()
async def modlog_setup(interaction: discord.Interaction, channel: discord.TextChannel | None=None):
    await interaction.response.defer(ephemeral=True)
    cfg = gcfg(interaction.guild.id)
    if channel is None:
        channel = await interaction.guild.create_text_channel('mod-logs', overwrites={interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False), interaction.guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True, attach_files=True)}, reason='Master Mod Logs setup')
        track_created_channel(interaction.guild.id, channel.id)
    cfg['log_channel'] = channel.id
    save_config(config)
    await interaction.followup.send(f'📋 **Master Log Channel Active:** {channel.mention}!', ephemeral=True)
CASINO_MIN_BET = 10
CASINO_MAX_BET = 100000

roles_group = app_commands.Group(name='roles', description='Manage server roles and self-assignable role panels.', guild_only=True)

@roles_group.command(name='mass', description='Give a role to members who are missing one or more required roles.')
@app_commands.describe(grant_role='Choose the role to give to members who meet the requirements.', exclude_role_1='Do not give the role to members who already have this role.', exclude_role_2='Optional: also skip members who have this second role.', include_bots='Choose whether bot accounts should also receive the role.')
@admin_or_owner_check()
async def mass_role_cmd(interaction: discord.Interaction, grant_role: discord.Role, exclude_role_1: discord.Role | None=None, exclude_role_2: discord.Role | None=None, include_bots: bool=False):
    await interaction.response.defer(ephemeral=True)
    blocked_ids = {grant_role.id}
    if exclude_role_1:
        blocked_ids.add(exclude_role_1.id)
    if exclude_role_2:
        blocked_ids.add(exclude_role_2.id)
    added = 0
    failed = 0
    for m in interaction.guild.members:
        if m.bot and (not include_bots):
            continue
        member_role_ids = {r.id for r in m.roles}
        if member_role_ids & blocked_ids:
            continue
        try:
            await m.add_roles(grant_role, reason=f'Mass role grant by {interaction.user}')
            added += 1
            await asyncio.sleep(0.25)
        except discord.HTTPException:
            failed += 1
    await interaction.followup.send(f'✅ **Mass Role Complete!**\n• **Granted:** {grant_role.mention} to **`{added}`** member(s)\n• **Skipped:** Anyone with {grant_role.mention}' + (f', {exclude_role_1.mention}' if exclude_role_1 else '') + (f', or {exclude_role_2.mention}' if exclude_role_2 else '') + (f'\n• **Failed (Role Hierarchy):** `{failed}`' if failed else ''), ephemeral=True)

moderation_group = app_commands.Group(name='moderation', description='Moderation actions, warnings, and reports.', guild_only=True)

@moderation_group.command(name='warn', description='Give a member a warning.')
@app_commands.checks.has_permissions(moderate_members=True)
async def warn(interaction: discord.Interaction, member: discord.Member, reason: str='Rule violation'):
    if member.bot:
        await interaction.response.send_message('You cannot warn a bot.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    uid = str(member.id)
    user_warns: list[dict] = cfg['warnings'].setdefault(uid, [])
    user_warns.append({'reason': reason, 'mod_id': interaction.user.id, 'ts': int(time.time())})
    strike_count = len(user_warns)
    auto_muted = False
    if strike_count >= 5:
        try:
            await member.timeout(datetime.timedelta(minutes=5), reason='Reached 5 warning strikes')
            auto_muted = True
        except discord.Forbidden:
            pass
        cfg['warnings'][uid] = []
    save_config(config)
    await interaction.response.send_message(f"⚠️ {member.mention} {('received **Strike 5/5** and was **auto-muted for 5 minutes**' if auto_muted else f'warned (**Strike {strike_count}/5**)')}! | **Reason:** *{reason}*")
    await send_mod_log(interaction.guild, '⚠️ Member Warned', f'**Target:** {member.mention}\n**Mod:** {interaction.user.mention}\n**Strike:** `{strike_count}/5`', discord.Color.gold(), [('Reason', reason, False)])

@moderation_group.command(name='warnings', description='View a member’s current warning count and warning history.')
async def warnings(interaction: discord.Interaction, member: discord.Member | None=None):
    target = member or interaction.user
    warns = gcfg(interaction.guild.id)['warnings'].get(str(target.id), [])
    if not warns:
        await interaction.response.send_message(f'✅ **{target.display_name}** has **0/5** warnings.', ephemeral=True)
        return
    lines = [f"**#{i}.** {w['reason']} *(by <@{w['mod_id']}>)*" for i, w in enumerate(warns, start=1)]
    await interaction.response.send_message(embed=discord.Embed(title=f'⚠️ Warnings for {target.display_name} ({len(warns)}/5)', description='\n'.join(lines), color=discord.Color.gold()))

class AutoModNumberModal(discord.ui.Modal):

    def __init__(self, view, key: str, label: str, minimum: int, maximum: int):
        super().__init__(title=f'Edit {label}'[:45])
        self.dashboard = view
        self.key = key
        self.minimum = minimum
        self.maximum = maximum
        current = _automod_settings_for(view.guild_id).get(key, minimum)
        self.value_input = discord.ui.TextInput(label=f'{label} ({minimum}–{maximum})'[:45], default=str(current), min_length=1, max_length=8, placeholder=f'Enter a number from {minimum} to {maximum}')
        self.add_item(self.value_input)

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.value_input.value).strip()
        if not raw.isdigit() or not self.minimum <= int(raw) <= self.maximum:
            return await interaction.response.send_message(f'Enter a whole number from **{self.minimum}** to **{self.maximum}**.', ephemeral=True)
        settings = _automod_settings_for(self.dashboard.guild_id)
        settings[self.key] = int(raw)
        save_config(config)
        await interaction.response.send_message(f"✅ Updated **{self.key.replace('_', ' ')}** to **{raw}**.", ephemeral=True)
        self.dashboard.refresh_embed()

class AutoModCategorySelect(discord.ui.Select):

    def __init__(self, dashboard):
        self.dashboard = dashboard
        options = [discord.SelectOption(label='Protection Rules', value='rules', emoji='🛡️', description='Toggle links, spam, caps and emoji rules'), discord.SelectOption(label='Detection Limits', value='limits', emoji='🎚️', description='Adjust spam, mention, caps and emoji thresholds'), discord.SelectOption(label='Punishments', value='punishments', emoji='⚖️', description='Choose actions, strikes and timeout length'), discord.SelectOption(label='Notifications & Logs', value='logging', emoji='📋', description='Control notices and moderation logs'), discord.SelectOption(label='Exemptions', value='exemptions', emoji='🔓', description='Manage trusted roles, channels and members')]
        super().__init__(placeholder='1. Choose an AutoMod section…', min_values=1, max_values=1, options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        self.dashboard.category = self.values[0]
        self.dashboard.page = 0
        self.dashboard.rebuild()
        await interaction.response.edit_message(embed=self.dashboard.make_embed(), view=self.dashboard)

class AutoModSettingSelect(discord.ui.Select):

    def __init__(self, dashboard, options):
        self.dashboard = dashboard
        super().__init__(placeholder='2. Choose a setting…', min_values=1, max_values=1, options=options, row=1)

    async def callback(self, interaction: discord.Interaction):
        key = self.values[0]
        settings = _automod_settings_for(self.dashboard.guild_id)
        if key in self.dashboard.boolean_keys:
            settings[key] = not bool(settings.get(key, False))
            save_config(config)
            self.dashboard.rebuild()
            await interaction.response.edit_message(content=f"✅ **{key.replace('_', ' ').title()}** is now **{('ON' if settings[key] else 'OFF')}**.", embed=self.dashboard.make_embed(), view=self.dashboard)
            return
        if key.startswith('action_'):
            settings['action'] = self.dashboard.action_choices.get(key, 'delete_warn')
            save_config(config)
            self.dashboard.rebuild()
            return await interaction.response.edit_message(embed=self.dashboard.make_embed(), view=self.dashboard)
        bounds = self.dashboard.numeric_fields.get(key)
        if bounds:
            labels = {'spam_message_limit': 'Messages before spam trigger', 'spam_window_seconds': 'Spam time window (seconds)', 'repeat_limit': 'Repeated messages before trigger', 'repeat_window_seconds': 'Repeat time window (seconds)', 'max_mentions': 'Maximum mentions per message', 'caps_percent': 'Uppercase percentage', 'caps_min_letters': 'Minimum letters for caps check', 'emoji_limit': 'Maximum emoji per message', 'warning_threshold': 'Strikes before timeout', 'timeout_minutes': 'Timeout duration (minutes)'}
            return await interaction.response.send_modal(AutoModNumberModal(self.dashboard, key, labels.get(key, key), *bounds))
        if key == '__exempt_help':
            return await interaction.response.send_message('Use `/automod_exempt` to add or remove an exempt role, channel, or member. Exemptions bypass AutoMod checks but do not bypass Cursed Silence.', ephemeral=True)

class AutoModDashboardView(discord.ui.View):
    boolean_keys = {'invite_links', 'all_links', 'spam', 'mention_spam', 'excessive_caps', 'emoji_spam', 'blacklist_enabled', 'enabled', 'notify_user', 'log_actions'}
    numeric_fields = {'spam_message_limit': (3, 30), 'spam_window_seconds': (2, 60), 'repeat_limit': (2, 10), 'repeat_window_seconds': (2, 120), 'max_mentions': (1, 30), 'caps_percent': (50, 100), 'caps_min_letters': (3, 100), 'emoji_limit': (1, 50), 'warning_threshold': (2, 20), 'timeout_minutes': (1, 10080)}
    action_choices = {'action_delete_warn': 'delete_warn', 'action_delete': 'delete', 'action_warn': 'warn'}

    def __init__(self, guild_id: int, owner_id: int):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.owner_id = owner_id
        self.category = 'rules'
        self.page = 0
        self.rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id and (not (isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.manage_guild)):
            await interaction.response.send_message('Only the person who opened this panel or a server manager can change AutoMod.', ephemeral=True)
            return False
        return True

    def _entries(self):
        groups = {'rules': [('invite_links', 'Block Discord invite links'), ('all_links', 'Block external links'), ('spam', 'Detect message flooding'), ('mention_spam', 'Detect mention spam'), ('excessive_caps', 'Detect excessive capital letters'), ('emoji_spam', 'Detect emoji spam'), ('blacklist_enabled', 'Block blacklisted words'), ('enabled', 'Master AutoMod switch')], 'limits': [('spam_message_limit', 'Messages in spam window'), ('spam_window_seconds', 'Spam window (seconds)'), ('repeat_limit', 'Repeated message limit'), ('repeat_window_seconds', 'Repeat window (seconds)'), ('max_mentions', 'Maximum mentions'), ('caps_percent', 'Uppercase percentage'), ('caps_min_letters', 'Minimum letters for caps'), ('emoji_limit', 'Maximum emoji')], 'punishments': [('action_delete_warn', 'Delete + warn'), ('action_delete', 'Delete only'), ('action_warn', 'Warn only'), ('warning_threshold', 'Strikes before timeout'), ('timeout_minutes', 'Timeout duration (minutes)')], 'logging': [('notify_user', 'Send a notice to the member'), ('log_actions', 'Log AutoMod actions')], 'exemptions': [('__exempt_help', 'How to manage exemptions')]}
        return groups.get(self.category, groups['rules'])

    def rebuild(self):
        self.clear_items()
        self.add_item(AutoModCategorySelect(self))
        entries = self._entries()
        total_pages = max(1, math.ceil(len(entries) / 20))
        self.page = min(self.page, total_pages - 1)
        page_entries = entries[self.page * 20:(self.page + 1) * 20]
        options = []
        settings = _automod_settings_for(self.guild_id)
        for key, label in page_entries:
            if key.startswith('action_'):
                value = settings.get('action', 'delete_warn')
                current = {'action_delete_warn': 'delete_warn', 'action_delete': 'delete', 'action_warn': 'warn', 'action_timeout': 'timeout'}.get(key)
                status = 'CURRENT' if value == current else 'Select to use'
            elif key in self.boolean_keys:
                status = 'ON' if settings.get(key, False) else 'OFF'
            elif key in self.numeric_fields:
                status = f'Current: {settings.get(key, self.numeric_fields[key][0])}'
            else:
                status = 'Open instructions'
            options.append(discord.SelectOption(label=label[:100], value=key, description=status[:100]))
        self.add_item(AutoModSettingSelect(self, options))
        if total_pages > 1:
            prev = discord.ui.Button(label='◀ Previous', style=discord.ButtonStyle.secondary, row=2, disabled=self.page == 0)
            nxt = discord.ui.Button(label='Next ▶', style=discord.ButtonStyle.secondary, row=2, disabled=self.page >= total_pages - 1)

            async def go_prev(interaction):
                self.page -= 1
                self.rebuild()
                await interaction.response.edit_message(embed=self.make_embed(), view=self)

            async def go_next(interaction):
                self.page += 1
                self.rebuild()
                await interaction.response.edit_message(embed=self.make_embed(), view=self)
            prev.callback = go_prev
            nxt.callback = go_next
            self.add_item(prev)
            self.add_item(nxt)
        close = discord.ui.Button(label='Close', style=discord.ButtonStyle.danger, row=3)

        async def close_panel(interaction):
            await interaction.response.edit_message(content='AutoMod settings panel closed.', embed=None, view=None)
        close.callback = close_panel
        self.add_item(close)

    def make_embed(self):
        settings = _automod_settings_for(self.guild_id)
        labels = {'rules': 'Protection Rules', 'limits': 'Detection Limits', 'punishments': 'Punishments', 'logging': 'Notifications & Logs', 'exemptions': 'Exemptions'}
        embed = discord.Embed(title=f'🛡️ AutoMod Control Panel — {labels[self.category]}', color=discord.Color.blurple())
        embed.description = f"**Master protection:** {('ON' if settings.get('enabled', True) else 'OFF')}\n**Violation action:** `{settings.get('action', 'delete_warn')}` · **Escalation:** {settings.get('warning_threshold', 5)} strikes / {settings.get('timeout_minutes', 5)}m\n\nChoose a section above, then choose a setting below. Boolean settings toggle immediately; numeric settings open a small form."
        for key, label in self._entries():
            if key in self.boolean_keys:
                val = 'ON' if settings.get(key, False) else 'OFF'
            elif key in self.numeric_fields:
                val = str(settings.get(key, self.numeric_fields[key][0]))
            elif key.startswith('action_'):
                val = 'CURRENT' if settings.get('action', 'delete_warn') == self.action_choices[key] else '—'
            else:
                val = 'Use `/automod_exempt`'
            embed.add_field(name=label, value=f'`{val}`', inline=True)
        embed.set_footer(text=f'Page {self.page + 1} · Settings save immediately · Changes apply server-wide')
        return embed

automod_group = app_commands.Group(name='automod', description='Configure automated moderation and content filters.', guild_only=True)

@automod_group.command(name='panel', description='Open the interactive AutoMod settings panel.')
@admin_or_owner_check()
async def automod_config(interaction: discord.Interaction):
    view = AutoModDashboardView(interaction.guild.id, interaction.user.id)
    await interaction.response.send_message(embed=view.make_embed(), view=view, ephemeral=True)

@automod_group.command(name='setup', description="Configure this server's AutoMod protection and punishments.")
@app_commands.describe(enabled='Turn AutoMod on or off', action='How violations should be handled', warning_threshold='Strikes before timeout (2-20)', timeout_minutes='Timeout length after the strike limit', log_channel='Optional channel for AutoMod logs')
@app_commands.choices(action=[app_commands.Choice(name='Delete and warn', value='delete_warn'), app_commands.Choice(name='Delete only', value='delete'), app_commands.Choice(name='Warn only', value='warn')])
@admin_or_owner_check()
async def automod_setup_cmd(interaction: discord.Interaction, enabled: bool | None=None, action: app_commands.Choice[str] | None=None, warning_threshold: app_commands.Range[int, 2, 20] | None=None, timeout_minutes: app_commands.Range[int, 1, 10080] | None=None, log_channel: discord.TextChannel | None=None):
    settings = gcfg(interaction.guild.id).setdefault('automod_settings', copy.deepcopy(default_guild_config()['automod_settings']))
    if enabled is not None:
        settings['enabled'] = enabled
    if action is not None:
        settings['action'] = action.value
    if warning_threshold is not None:
        settings['warning_threshold'] = int(warning_threshold)
    if timeout_minutes is not None:
        settings['timeout_minutes'] = int(timeout_minutes)
    if log_channel is not None:
        settings['log_channel_id'] = log_channel.id
    save_config(config)
    lines = [f"**Protection:** {('🟢 Enabled' if settings.get('enabled', True) else '⚪ Disabled')}", f"**Response:** `{settings.get('action', 'delete_warn')}`", f"**Escalation:** `{settings.get('warning_threshold', 5)}` strikes → `{settings.get('timeout_minutes', 5)}m` timeout", f"""**Log channel:** {(f"<#{settings.get('log_channel_id')}>" if settings.get('log_channel_id') else 'Use the server mod-log channel')}""", '', '**Active rules**', *[f"{('🟢' if settings.get(k, False) else '⚪')} {label}" for k, label in [('invite_links', 'Discord invites'), ('all_links', 'External links'), ('spam', 'Flooding and repeated messages'), ('mention_spam', 'Mention spam'), ('excessive_caps', 'Excessive caps'), ('emoji_spam', 'Emoji spam'), ('blacklist_enabled', 'Blacklisted words')]], '', 'Use `/automod` to toggle individual rules and `/blacklist` to manage blocked words.']
    await interaction.response.send_message('🛡️ **AutoMod Setup Saved**\n' + '\n'.join(lines), ephemeral=True)
automod_tune_group = app_commands.Group(name='tune', description='Adjust AutoMod thresholds.', guild_only=True)

def _automod_settings_for(guild_id: int) -> dict:
    return gcfg(guild_id).setdefault('automod_settings', copy.deepcopy(default_guild_config()['automod_settings']))

@automod_tune_group.command(name='spam', description='Set the message flood limit and time window.')
@admin_or_owner_check()
async def automod_tune_spam_cmd(interaction: discord.Interaction, max_messages: app_commands.Range[int, 3, 30], window_seconds: app_commands.Range[int, 2, 60]):
    settings = _automod_settings_for(interaction.guild.id)
    settings['spam_message_limit'] = max_messages
    settings['spam_window_seconds'] = window_seconds
    save_config(config)
    await interaction.response.send_message(f'🛡️ Flood limit: **{max_messages} messages per {window_seconds} seconds**.', ephemeral=True)

@automod_tune_group.command(name='repeats', description='Set how many repeated messages trigger AutoMod.')
@admin_or_owner_check()
async def automod_tune_repeats_cmd(interaction: discord.Interaction, repeat_limit: app_commands.Range[int, 2, 10], window_seconds: app_commands.Range[int, 2, 120]=20):
    settings = _automod_settings_for(interaction.guild.id)
    settings['repeat_limit'] = repeat_limit
    settings['repeat_window_seconds'] = window_seconds
    save_config(config)
    await interaction.response.send_message(f'🔁 Repeat limit: **{repeat_limit} matching messages per {window_seconds} seconds**.', ephemeral=True)

@automod_tune_group.command(name='mentions', description='Set the maximum mentions allowed in one message.')
@admin_or_owner_check()
async def automod_tune_mentions_cmd(interaction: discord.Interaction, max_mentions: app_commands.Range[int, 1, 30]):
    settings = _automod_settings_for(interaction.guild.id)
    settings['max_mentions'] = max_mentions
    save_config(config)
    await interaction.response.send_message(f'📣 Mention limit set to **{max_mentions} per message**.', ephemeral=True)

@automod_tune_group.command(name='caps', description='Set the uppercase percentage and minimum letter count.')
@admin_or_owner_check()
async def automod_tune_caps_cmd(interaction: discord.Interaction, caps_percent: app_commands.Range[int, 50, 100], min_letters: app_commands.Range[int, 3, 100]=12):
    settings = _automod_settings_for(interaction.guild.id)
    settings['caps_percent'] = caps_percent
    settings['caps_min_letters'] = min_letters
    save_config(config)
    await interaction.response.send_message(f'🔠 Caps limit set to **{caps_percent}% uppercase** after **{min_letters} letters**.', ephemeral=True)

@automod_tune_group.command(name='emoji', description='Set the maximum emoji allowed in one message.')
@admin_or_owner_check()
async def automod_tune_emoji_cmd(interaction: discord.Interaction, emoji_limit: app_commands.Range[int, 1, 50]):
    settings = _automod_settings_for(interaction.guild.id)
    settings['emoji_limit'] = emoji_limit
    save_config(config)
    await interaction.response.send_message(f'😀 Emoji limit set to **{emoji_limit} per message**.', ephemeral=True)

@automod_tune_group.command(name='notices', description='Choose whether AutoMod sends members a notice after an action.')
@admin_or_owner_check()
async def automod_tune_notices_cmd(interaction: discord.Interaction, notify_user: bool):
    settings = _automod_settings_for(interaction.guild.id)
    settings['notify_user'] = notify_user
    save_config(config)
    await interaction.response.send_message(f"🔔 Member notices are now **{('ON' if notify_user else 'OFF')}**.", ephemeral=True)
automod_group.add_command(automod_tune_group)
automod_exempt_group = app_commands.Group(name='exempt', description='Manage AutoMod exemptions.', guild_only=True)

async def _change_automod_exemption(interaction: discord.Interaction, key: str, target, add: bool, kind: str):
    settings = _automod_settings_for(interaction.guild.id)
    values = settings.setdefault(key, [])
    if add:
        if target.id not in values:
            values.append(target.id)
        message = f'Added {target.mention} to AutoMod exemptions.'
    else:
        if target.id not in values:
            await interaction.response.send_message('That exemption was not found.', ephemeral=True)
            return
        values.remove(target.id)
        message = f'Removed {target.mention} from AutoMod exemptions.'
    save_config(config)
    await interaction.response.send_message('✅ ' + message, ephemeral=True)

@automod_exempt_group.command(name='list', description='Show all exempt roles, channels, and members.')
@admin_or_owner_check()
async def automod_exempt_list_cmd(interaction: discord.Interaction):
    settings = _automod_settings_for(interaction.guild.id)
    roles = ', '.join((f'<@&{x}>' for x in settings.get('exempt_role_ids', []))) or 'None'
    channels = ', '.join((f'<#{x}>' for x in settings.get('exempt_channel_ids', []))) or 'None'
    members = ', '.join((f'<@{x}>' for x in settings.get('exempt_user_ids', []))) or 'None'
    await interaction.response.send_message(f'**AutoMod Exemptions**\nRoles: {roles}\nChannels: {channels}\nMembers: {members}', ephemeral=True)

@automod_exempt_group.command(name='add_role', description='Exempt a role from AutoMod.')
@admin_or_owner_check()
async def automod_exempt_add_role_cmd(interaction: discord.Interaction, role: discord.Role):
    await _change_automod_exemption(interaction, 'exempt_role_ids', role, True, 'role')

@automod_exempt_group.command(name='remove_role', description="Remove a role's AutoMod exemption.")
@admin_or_owner_check()
async def automod_exempt_remove_role_cmd(interaction: discord.Interaction, role: discord.Role):
    await _change_automod_exemption(interaction, 'exempt_role_ids', role, False, 'role')

@automod_exempt_group.command(name='add_channel', description='Exempt a channel from AutoMod.')
@admin_or_owner_check()
async def automod_exempt_add_channel_cmd(interaction: discord.Interaction, channel: discord.TextChannel):
    await _change_automod_exemption(interaction, 'exempt_channel_ids', channel, True, 'channel')

@automod_exempt_group.command(name='remove_channel', description="Remove a channel's AutoMod exemption.")
@admin_or_owner_check()
async def automod_exempt_remove_channel_cmd(interaction: discord.Interaction, channel: discord.TextChannel):
    await _change_automod_exemption(interaction, 'exempt_channel_ids', channel, False, 'channel')

@automod_exempt_group.command(name='add_member', description='Exempt a member from AutoMod.')
@admin_or_owner_check()
async def automod_exempt_add_member_cmd(interaction: discord.Interaction, member: discord.Member):
    await _change_automod_exemption(interaction, 'exempt_user_ids', member, True, 'member')

@automod_exempt_group.command(name='remove_member', description="Remove a member's AutoMod exemption.")
@admin_or_owner_check()
async def automod_exempt_remove_member_cmd(interaction: discord.Interaction, member: discord.Member):
    await _change_automod_exemption(interaction, 'exempt_user_ids', member, False, 'member')
automod_group.add_command(automod_exempt_group)

@automod_group.command(name='test', description="Test a sample message against this server's AutoMod rules.")
@app_commands.describe(message_text='The sample text to test; it will not be posted or punished')
@admin_or_owner_check()
async def automod_test_cmd(interaction: discord.Interaction, message_text: str):
    settings = gcfg(interaction.guild.id).get('automod_settings', {})
    content = message_text[:2000]
    hits = []
    if not settings.get('enabled', True):
        hits.append('AutoMod is currently disabled.')
    else:
        if settings.get('invite_links', True) and _INVITE_RE.search(content):
            hits.append('Discord invite link')
        if settings.get('all_links', False) and _URL_RE.search(content):
            hits.append('External link')
        if settings.get('mention_spam', True):
            mention_count = len(re.findall('<@!?\\d+>|<@&\\d+>', content)) + (1 if '@everyone' in content or '@here' in content else 0)
            if mention_count > int(settings.get('max_mentions', 5)) or '@everyone' in content or '@here' in content:
                hits.append('Mention spam')
        letters = [c for c in content if c.isalpha()]
        if settings.get('excessive_caps', True) and len(letters) >= int(settings.get('caps_min_letters', 12)):
            if sum((c.isupper() for c in letters)) / len(letters) * 100 >= int(settings.get('caps_percent', 80)):
                hits.append('Excessive caps')
        emoji_count = len(_EMOJI_RE.findall(content)) + len(re.findall('<a?:[A-Za-z0-9_]+:\\d+>', content))
        if settings.get('emoji_spam', True) and emoji_count > int(settings.get('emoji_limit', 12)):
            hits.append('Emoji spam')
        flagged = contains_blacklisted_word(interaction.guild.id, content) if settings.get('blacklist_enabled', True) else None
        if flagged:
            hits.append(f'Blacklisted word: {flagged}')
    result = '\n'.join((f'• {hit}' for hit in hits)) if hits else '✅ No configured content rule would flag this sample. Flood/repeat rules need live message history to test.'
    await interaction.response.send_message('**AutoMod Test (simulation only)**\n' + result, ephemeral=True)

@automod_group.command(name='blacklist', description='Add, remove, or view blocked words.')
@app_commands.choices(action=[app_commands.Choice(name='Add Word', value='add'), app_commands.Choice(name='Remove Word', value='remove'), app_commands.Choice(name='View Blacklist', value='list')])
@admin_or_owner_check()
async def blacklist(interaction: discord.Interaction, action: app_commands.Choice[str], word: str | None=None):
    bl = gcfg(interaction.guild.id).setdefault('blacklist_words', [])
    if action.value == 'list':
        await interaction.response.send_message(f"🚫 **Blacklisted Exact Words ({len(bl)}):** {(', '.join((f'`{w}`' for w in bl)) if bl else 'None')}", ephemeral=True)
        return
    if not word:
        await interaction.response.send_message('Enter a **word** to add or remove.', ephemeral=True)
        return
    clean = word.strip().lower()
    if action.value == 'add':
        if clean and clean not in bl:
            bl.append(clean)
            save_config(config)
        await interaction.response.send_message(f'🚫 Added exact standalone word **`{clean}`** to the auto-warn blacklist.', ephemeral=True)
    elif clean in bl:
        bl.remove(clean)
        save_config(config)
        await interaction.response.send_message(f'✅ Removed **`{clean}`** from the blacklist.', ephemeral=True)
    else:
        await interaction.response.send_message("That word isn't in the blacklist.", ephemeral=True)

@moderation_group.command(name='report', description='Send a private report about a member or a server issue to staff.')
async def report(interaction: discord.Interaction, member: discord.Member, reason: str):
    await send_mod_log(interaction.guild, '🚨 Member Report Submitted', f'**Reported:** {member.mention}\n**By:** {interaction.user.mention}\n**Channel:** {interaction.channel.mention}', discord.Color.red(), [('Details', reason, False)], content='@here')
    await interaction.response.send_message('✅ Your report has been privately sent to the moderation team.', ephemeral=True)

@bot.tree.command(name='afk', description='Set an away message that appears when someone mentions you.')
async def afk(interaction: discord.Interaction, reason: str='AFK'):
    gcfg(interaction.guild.id)['afk_users'][str(interaction.user.id)] = {'reason': reason[:150], 'since': int(time.time())}
    save_config(config)
    await interaction.response.send_message(f'💤 {interaction.user.mention} is now AFK: **{reason}**', allowed_mentions=discord.AllowedMentions.none())

events_group = app_commands.Group(name='events', description='Create and review scheduled server events.', guild_only=True)

@events_group.command(name='schedule', description='Create an event with a start time and an automatic reminder.')
async def schedule_event(interaction: discord.Interaction, title: str, in_time: str, description: str='Join us!', channel: discord.TextChannel | None=None):
    delta = parse_duration(in_time)
    if not delta:
        await interaction.response.send_message('Use a valid countdown like `30m`, `2h`, or `1d`.', ephemeral=True)
        return
    target_ch = channel or interaction.channel
    start_ts = int((datetime.datetime.now(datetime.timezone.utc) + delta).timestamp())
    gcfg(interaction.guild.id).setdefault('scheduled_events', []).append({'guild_id': interaction.guild.id, 'channel_id': target_ch.id, 'host_id': interaction.user.id, 'title': title[:80], 'description': description[:300], 'timestamp': start_ts})
    save_config(config)
    await interaction.response.send_message(embed=discord.Embed(title=f'📅 Event Scheduled: {title}', description=f'{description}\n\n**Starts:** <t:{start_ts}:F> (<t:{start_ts}:R>)\n**Channel:** {target_ch.mention}', color=discord.Color.gold()))

@events_group.command(name='list', description='See the upcoming events scheduled in this server.')
async def events(interaction: discord.Interaction):
    evs = gcfg(interaction.guild.id).get('scheduled_events', [])
    if not evs:
        await interaction.response.send_message('No upcoming events scheduled.', ephemeral=True)
        return
    lines = [f"• **{e['title']}** — <t:{e['timestamp']}:R> in <#{e['channel_id']}>" for e in sorted(evs, key=lambda x: x['timestamp'])]
    await interaction.response.send_message(embed=discord.Embed(title='📅 Upcoming Scheduled Events', description='\n'.join(lines), color=discord.Color.gold()))

class RoleButtonTextModal(discord.ui.Modal, title='✏️ Customize Role Panel Title & Text'):
    title_in = discord.ui.TextInput(label='Panel Title', default='🎭 Self-Assignable Roles', max_length=100)
    desc_in = discord.ui.TextInput(label='Panel Instructions', style=discord.TextStyle.paragraph, default='Click the buttons below to toggle your roles:', max_length=500)

    def __init__(self, wizard: 'RoleButtonWizardView'):
        super().__init__()
        self.wizard = wizard
        self.title_in.default = wizard.panel_title
        self.desc_in.default = wizard.panel_desc

    async def on_submit(self, interaction: discord.Interaction):
        self.wizard.panel_title = self.title_in.value.strip() or '🎭 Self-Assignable Roles'
        self.wizard.panel_desc = self.desc_in.value.strip() or 'Click the buttons below to toggle your roles:'
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class RoleButtonLabelsModal(discord.ui.Modal, title='🏷️ Customize Button Labels & Emojis'):
    labels_in = discord.ui.TextInput(label='Button Names (comma separated, in order)', placeholder='e.g. Announcements, Events, Support', required=False, max_length=250)
    emojis_in = discord.ui.TextInput(label='Optional Emojis (comma separated, in order)', placeholder='e.g. 📢, 🎉, 👹', required=False, max_length=100)

    def __init__(self, wizard: 'RoleButtonWizardView'):
        super().__init__()
        self.wizard = wizard
        if wizard.selected_roles:
            self.labels_in.default = ', '.join((wizard.custom_labels.get(r.id, r.name) for r in wizard.selected_roles))
            self.emojis_in.default = ', '.join((wizard.custom_emojis.get(r.id, '') for r in wizard.selected_roles))

    async def on_submit(self, interaction: discord.Interaction):
        lbl_parts = [x.strip() for x in self.labels_in.value.split(',')] if self.labels_in.value else []
        em_parts = [x.strip() for x in self.emojis_in.value.split(',')] if self.emojis_in.value else []
        for idx, role in enumerate(self.wizard.selected_roles):
            if idx < len(lbl_parts) and lbl_parts[idx]:
                self.wizard.custom_labels[role.id] = lbl_parts[idx][:80]
            if idx < len(em_parts) and em_parts[idx]:
                self.wizard.custom_emojis[role.id] = em_parts[idx]
            else:
                self.wizard.custom_emojis.pop(role.id, None)
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class RoleButtonPickRolesSelect(discord.ui.RoleSelect):

    def __init__(self, wizard: 'RoleButtonWizardView'):
        super().__init__(placeholder='🔽 Step 1: Pick up to 5 roles for this button menu...', min_values=1, max_values=5, row=0)
        self.wizard = wizard

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            await interaction.response.send_message('Run `/role_button` yourself to use this wizard!', ephemeral=True)
            return
        self.wizard.selected_roles = [r for r in self.values if not r.is_default() and (not r.managed)]
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class RoleButtonReqRoleSelect(discord.ui.RoleSelect):

    def __init__(self, wizard: 'RoleButtonWizardView'):
        super().__init__(placeholder='🔽 Optional: Pick a REQUIRED role members must have to click...', min_values=0, max_values=1, row=1)
        self.wizard = wizard

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            await interaction.response.send_message('Run `/role_button` yourself!', ephemeral=True)
            return
        self.wizard.required_role = next(iter(self.values), None)
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class RoleButtonWizardView(discord.ui.View):

    def __init__(self, author_id: int, target_channel: discord.TextChannel):
        super().__init__(timeout=600)
        self.author_id = author_id
        self.target_channel = target_channel
        self.selected_roles: list[discord.Role] = []
        self.required_role: discord.Role | None = None
        self.custom_labels: dict[int, str] = {}
        self.custom_emojis: dict[int, str] = {}
        self.panel_title = '🎭 Self-Assignable Roles'
        self.panel_desc = 'Click the buttons below to toggle your roles:'
        self.add_item(RoleButtonPickRolesSelect(self))
        self.add_item(RoleButtonReqRoleSelect(self))

    def build_embed(self) -> discord.Embed:
        if self.selected_roles:
            role_lines = [f"**{i}.** {r.mention} → Button: **`{self.custom_labels.get(r.id, r.name)}`** {self.custom_emojis.get(r.id, '')}" for i, r in enumerate(self.selected_roles, start=1)]
        else:
            role_lines = ['*No roles picked yet — choose up to 5 roles from the top dropdown!*']
        req_txt = f'{self.required_role.mention} *(members without this role cannot click)*' if self.required_role else '`None (Anyone can click)`'
        return discord.Embed(title='🎭 Step-by-Step Self-Role Button Builder', description=f'**Target Channel:** {self.target_channel.mention}\n**Required Prerequisite Role:** {req_txt}\n**Panel Title:** `{self.panel_title}`\n\n**Selected Role Buttons:**\n' + '\n'.join(role_lines) + '\n\n*Pick your roles above, customize names if you want, then click **✅ Finish & Post Panel**!*', color=discord.Color.blurple())

    @discord.ui.button(label='🏷️ Edit Button Names/Emojis', style=discord.ButtonStyle.secondary, row=2)
    async def edit_labels_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message('Run `/role_button` yourself!', ephemeral=True)
            return
        if not self.selected_roles:
            await interaction.response.send_message('Pick at least 1 role from the top dropdown first!', ephemeral=True)
            return
        await interaction.response.send_modal(RoleButtonLabelsModal(self))

    @discord.ui.button(label='✏️ Edit Title & Description', style=discord.ButtonStyle.secondary, row=2)
    async def edit_text_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message('Run `/role_button` yourself!', ephemeral=True)
            return
        await interaction.response.send_modal(RoleButtonTextModal(self))

    @discord.ui.button(label='✅ Finish & Post Panel', style=discord.ButtonStyle.success, row=2)
    async def finish_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message('Run `/role_button` yourself!', ephemeral=True)
            return
        if not self.selected_roles:
            await interaction.response.send_message('Pick at least 1 role from the dropdown before posting!', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        view = discord.ui.View(timeout=None)
        req_id = self.required_role.id if self.required_role else None
        desc_lines = []
        for r in self.selected_roles[:5]:
            lbl = self.custom_labels.get(r.id, r.name)[:80]
            em = self.custom_emojis.get(r.id)
            view.add_item(DynamicRoleButton(role_id=r.id, label=lbl, emoji=em, req_role_id=req_id))
            prefix = f'{em} ' if em else '• '
            desc_lines.append(f'{prefix}{r.mention} — **{lbl}**')
        req_note = f'\n\n🔒 **Required Role to Claim:** {self.required_role.mention}' if self.required_role else ''
        embed = discord.Embed(title=self.panel_title, description=f'{self.panel_desc}\n\n' + '\n'.join(desc_lines) + req_note, color=discord.Color.blurple())
        await self.target_channel.send(embed=embed, view=view)
        for item in self.children:
            item.disabled = True
        await interaction.edit_original_response(content=f'✅ **Role Panel Posted in {self.target_channel.mention}!**', embed=self.build_embed(), view=self)

@roles_group.command(name='panel', description='Create a menu that lets members choose their own roles.')
@app_commands.checks.has_permissions(manage_roles=True)
async def role_button(interaction: discord.Interaction, channel: discord.TextChannel):
    wizard = RoleButtonWizardView(author_id=interaction.user.id, target_channel=channel)
    await interaction.response.send_message(embed=wizard.build_embed(), view=wizard, ephemeral=True)

voice_group = app_commands.Group(name='voice', description='Configure temporary voice rooms.', guild_only=True)

@voice_group.command(name='setup', description='Create a voice channel members can join to make a private voice room.')
@admin_or_owner_check()
async def tempvoice_setup(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    hub = await interaction.guild.create_voice_channel('➕ Create Voice')
    gcfg(interaction.guild.id)['tempvoice_hub_id'] = hub.id
    track_created_channel(interaction.guild.id, hub.id)
    save_config(config)
    await interaction.followup.send(f'Created {hub.mention}!', ephemeral=True)

@bot.event
async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    cfg = gcfg(member.guild.id)
    hub_id = cfg.get('tempvoice_hub_id')
    if after.channel and hub_id and (after.channel.id == hub_id):
        new_vc = await member.guild.create_voice_channel(name=f"{member.display_name}'s Room", category=after.channel.category, overwrites={member.guild.default_role: discord.PermissionOverwrite(connect=True), member: discord.PermissionOverwrite(connect=True, manage_channels=True, move_members=True)})
        try:
            await member.move_to(new_vc)
            cfg['tempvoice_owners'][str(new_vc.id)] = member.id
            save_config(config)
            await new_vc.send(f'🎙️ {member.mention}, welcome to your private voice room!', view=TempVoiceControlView())
        except (discord.Forbidden, discord.HTTPException):
            try:
                await new_vc.delete(reason='User disconnected before temp voice move')
            except (discord.Forbidden, discord.HTTPException):
                pass
    if before.channel and str(before.channel.id) in cfg['tempvoice_owners'] and (len(before.channel.members) == 0):
        cfg['tempvoice_owners'].pop(str(before.channel.id), None)
        save_config(config)
        try:
            await before.channel.delete()
        except (discord.Forbidden, discord.HTTPException):
            pass














security_group = app_commands.Group(name='security', description='Protect the server from raids and destructive actions.', guild_only=True)

@security_group.command(name='antinuke', description='Turn on raid protection and choose where security alerts are sent.')
@admin_or_owner_check()
async def antinuke_setup(interaction: discord.Interaction, alert_channel: discord.TextChannel):
    gcfg(interaction.guild.id)['antinuke_log_id'] = alert_channel.id
    save_config(config)
    await interaction.response.send_message(f'🛡️ **Anti-Nuke Shield Active!** Alerts routed to {alert_channel.mention}.', ephemeral=True)

async def punish_nuker(guild: discord.Guild, offender: discord.Member, reason: str):
    if offender.id == guild.owner_id or offender.bot:
        return
    removable = [r for r in offender.roles if not r.is_default() and r.is_assignable()]
    try:
        if removable:
            await offender.remove_roles(*removable, reason=f'ANTI-NUKE: {reason}')
        action = 'Stripped all roles immediately.'
    except discord.Forbidden:
        action = 'Could not strip roles (drag Mahoraga higher!).'
    await send_mod_log(guild, '🚨 ANTI-NUKE TRIGGERED', f'**Offender:** {offender.mention}\n**Trigger:** {reason}\n**Action:** {action}', discord.Color.dark_red(), content='@here')

def record_threat(guild_id: int, category: str, uid: int, limit: int) -> bool:
    now = time.time()
    key = (guild_id, uid)
    times = [t for t in raid_tracker[category].get(key, []) if now - t <= 10.0]
    times.append(now)
    raid_tracker[category][key] = times
    return len(times) >= limit

@bot.event
async def on_member_ban(guild: discord.Guild, user: discord.User):
    cfg = gcfg(guild.id)
    async for entry in guild.audit_logs(limit=1, action=discord.AuditLogAction.ban):
        if entry.target.id == user.id and entry.user:
            mod = guild.get_member(entry.user.id)
            if mod and cfg.get('antinuke_log_id') and record_threat(guild.id, 'ban', mod.id, 3):
                await punish_nuker(guild, mod, 'Mass-banning members (3+ in 10s)')
            if entry.user.id != bot.user.id:
                await send_mod_log(guild, '🔨 Manual Ban Detected', f"**Target:** {user} (`{user.id}`)\n**Moderator:** {entry.user.mention}\n**Reason:** {entry.reason or 'None'}", discord.Color.red())

@bot.event
async def on_guild_channel_delete(channel: discord.abc.GuildChannel):
    if not gcfg(channel.guild.id).get('antinuke_log_id'):
        return
    async for entry in channel.guild.audit_logs(limit=1, action=discord.AuditLogAction.channel_delete):
        if entry.target.id == channel.id and entry.user:
            mod = channel.guild.get_member(entry.user.id)
            if mod and record_threat(channel.guild.id, 'channel', mod.id, 2):
                await punish_nuker(channel.guild, mod, 'Mass-deleting channels (2+ in 10s)')

def _serialize_member_overwrite(channel: discord.abc.GuildChannel, member: discord.Member) -> dict:
    overwrite = channel.overwrites_for(member)
    allow, deny = overwrite.pair()
    return {'channel_id': channel.id, 'was_none': member not in channel.overwrites, 'allow': allow.value, 'deny': deny.value}

async def _restore_jail_channel_overwrites(guild: discord.Guild, member: discord.Member, entries: list[dict]):
    restored = 0
    for entry in entries:
        channel = guild.get_channel(int(entry.get('channel_id', 0) or 0))
        if channel is None:
            continue
        try:
            if entry.get('was_none', False):
                await channel.set_permissions(member, overwrite=None, reason='Release from jail: restore original channel access')
            else:
                allow = discord.Permissions(int(entry.get('allow', 0)))
                deny = discord.Permissions(int(entry.get('deny', 0)))
                await channel.set_permissions(member, overwrite=discord.PermissionOverwrite.from_pair(allow, deny), reason='Release from jail: restore original channel access')
            restored += 1
        except (discord.Forbidden, discord.HTTPException):
            continue
    return restored

@moderation_group.command(name='jail', description='Restrict a member to the jail channel without removing their roles or forum posts.')
@app_commands.describe(member='Member to detain', reason='Reason for detention')
async def jail(interaction: discord.Interaction, member: discord.Member, reason: str='No reason provided'):
    if not has_staff_access(interaction.user, 'jail'):
        await interaction.response.send_message("You don't have permission to use `/jail`.", ephemeral=True)
        return
    if member.bot or member.id == interaction.guild.owner_id:
        await interaction.response.send_message('That member cannot be jailed by this command.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    cfg = gcfg(guild.id)
    if not isinstance(cfg.get('jail'), dict):
        cfg['jail'] = {}
    j_cfg = cfg['jail']
    jailed_role = (guild.get_role(j_cfg['role_id']) if j_cfg.get('role_id') else None) or discord.utils.get(guild.roles, name='Jailed')
    if not jailed_role:
        jailed_role = await guild.create_role(name='Jailed', color=discord.Color.dark_grey(), reason='Mahoraga jail role')
        track_created_role(guild.id, jailed_role.id)
    jail_channel = (guild.get_channel(j_cfg['jail_channel_id']) if j_cfg.get('jail_channel_id') else None) or discord.utils.get(guild.text_channels, name='jail-cell')
    if not jail_channel:
        jail_channel = await guild.create_text_channel('jail-cell')
        track_created_channel(guild.id, jail_channel.id)
    j_cfg['role_id'], j_cfg['jail_channel_id'] = (jailed_role.id, jail_channel.id)
    uid = str(member.id)
    previous = cfg.setdefault('jailed_users', {}).get(uid)
    if isinstance(previous, dict):
        snapshots = previous.get('channel_overwrites', [])
    else:
        snapshots = []
        if isinstance(previous, list):
            legacy_roles = [guild.get_role(int(rid)) for rid in previous]
            legacy_roles = [r for r in legacy_roles if r and r.is_assignable()]
            if legacy_roles:
                try:
                    await member.add_roles(*legacy_roles, reason='Migrate legacy jail: preserve member roles')
                except (discord.Forbidden, discord.HTTPException):
                    pass
        channel_types = (discord.TextChannel, discord.ForumChannel, discord.CategoryChannel)
        for ch in guild.channels:
            if not isinstance(ch, channel_types):
                continue
            snapshots.append(_serialize_member_overwrite(ch, member))
    cfg['jailed_users'][uid] = {'channel_overwrites': snapshots, 'jailed_at': int(time.time()), 'reason': str(reason)[:500]}
    save_config(config)
    failures = []
    for ch in guild.channels:
        if not isinstance(ch, (discord.TextChannel, discord.ForumChannel, discord.CategoryChannel)):
            continue
        try:
            if ch.id == jail_channel.id:
                await ch.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True, send_messages_in_threads=False, reason=f'Jail access for {member}: {reason}')
            else:
                await ch.set_permissions(member, view_channel=False, send_messages=False, send_messages_in_threads=False, create_public_threads=False, create_private_threads=False, reason=f'Jailed by {interaction.user}: {reason}')
        except (discord.Forbidden, discord.HTTPException):
            failures.append(ch.name)
    try:
        if jailed_role not in member.roles:
            await member.add_roles(jailed_role, reason=f'Jailed: {reason}')
    except (discord.Forbidden, discord.HTTPException):
        pass
    save_config(config)
    await interaction.followup.send(f'🔒 **{member.mention} has been jailed** in {jail_channel.mention}. Their roles and Forum posts are preserved; channel access is restored on `/unjail`.' + (f"\n⚠️ I couldn't update these channels: {', '.join((discord.utils.escape_markdown(n) for n in failures[:8]))}." if failures else ''), ephemeral=True)
    await jail_channel.send(f'🔒 {member.mention}, you have been detained. **Reason:** {discord.utils.escape_markdown(reason)}')
    jail_embed = discord.Embed(title='🔒 Member Jailed', description=f'**Member:** {member.mention} (`{member.id}`)\n**Moderator:** {interaction.user.mention} (`{interaction.user.id}`)\n**Reason:** {discord.utils.escape_markdown(reason)[:900]}', color=discord.Color.dark_grey(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    jail_embed.set_thumbnail(url=member.display_avatar.url)
    await _send_audit_log(guild, jail_embed)

@moderation_group.command(name='unjail', description='Release a jailed member and restore their original channel access.')
async def unjail(interaction: discord.Interaction, member: discord.Member):
    if not has_staff_access(interaction.user, 'jail'):
        await interaction.response.send_message("You don't have permission to use `/unjail`.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    cfg = gcfg(interaction.guild.id)
    j_cfg = cfg.get('jail') or {}
    jailed_role = (interaction.guild.get_role(j_cfg['role_id']) if j_cfg.get('role_id') else None) or discord.utils.get(interaction.guild.roles, name='Jailed')
    record = cfg.setdefault('jailed_users', {}).pop(str(member.id), None)
    if jailed_role and jailed_role in member.roles:
        try:
            await member.remove_roles(jailed_role, reason='Released from jail')
        except (discord.Forbidden, discord.HTTPException):
            pass
    restored_count = 0
    if isinstance(record, dict):
        restored_count = await _restore_jail_channel_overwrites(interaction.guild, member, record.get('channel_overwrites', []))
    elif isinstance(record, list):
        bot_top = interaction.guild.me.top_role.position
        roles_to_restore = [interaction.guild.get_role(int(rid)) for rid in record if interaction.guild.get_role(int(rid)) and interaction.guild.get_role(int(rid)).position < bot_top]
        if roles_to_restore:
            try:
                await member.add_roles(*roles_to_restore, reason='Released from legacy jail')
            except (discord.Forbidden, discord.HTTPException):
                pass
    save_config(config)
    await interaction.followup.send(f'🔓 **{member.mention} has been released.** Their original channel permissions were restored ({restored_count} channel(s)).', ephemeral=True)
    release_embed = discord.Embed(title='🔓 Member Released', description=f'**Member:** {member.mention} (`{member.id}`)\n**Moderator:** {interaction.user.mention} (`{interaction.user.id}`)\n**Channel permissions restored:** {restored_count}', color=discord.Color.green(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    release_embed.set_thumbnail(url=member.display_avatar.url)
    await _send_audit_log(interaction.guild, release_embed)

def _parse_hex_color(value: str) -> discord.Color:
    """Parse #RRGGBB / RRGGBB safely for welcome embeds."""
    raw = str(value or '').strip().removeprefix('#')
    if len(raw) != 6 or any((ch not in '0123456789abcdefABCDEF' for ch in raw)):
        raise ValueError('Color must be a six-digit hexadecimal value, such as #5865F2.')
    return discord.Color(int(raw, 16))

def _format_welcome_text(template: str, member: discord.Member | discord.User, guild: discord.Guild) -> str:
    return template.replace('{user}', member.mention).replace('{username}', member.display_name).replace('{server}', guild.name).replace('{count}', str(guild.member_count))

def build_welcome_embed(member: discord.Member | discord.User, guild: discord.Guild, w_cfg: dict) -> discord.Embed:
    pinned_ids = w_cfg.get('pinned_channels') or [w_cfg[k] for k in ('ch1', 'ch2', 'ch3') if w_cfg.get(k)]
    raw_msg = w_cfg.get('message') or '**Hey {user}, welcome to {server}!**'
    raw_footer = w_cfg.get('footer') if w_cfg.get('footer') is not None else 'Now we have **{count}** members'
    lines = [_format_welcome_text(raw_msg, member, guild)]
    if pinned_ids:
        lines.append('')
        lines.extend((f'**{idx}.** <#{cid}>' for idx, cid in enumerate(pinned_ids, start=1)))
    if raw_footer.strip():
        lines.append(f'\n{_format_welcome_text(raw_footer, member, guild)}')
    color = _parse_hex_color(w_cfg.get('color')) if w_cfg.get('color') else discord.Color.from_rgb(43, 45, 49)
    embed = discord.Embed(description='\n'.join(lines), color=color)
    embed.set_author(name='\u200b')
    if w_cfg.get('banner_url'):
        embed.set_image(url=w_cfg['banner_url'])
    return embed

async def build_welcome_image(member: discord.Member | discord.User, guild: discord.Guild, w_cfg: dict) -> discord.File | None:
    """Render a personalized welcome card with the member avatar and server details."""
    if not w_cfg.get('image_enabled', True) or w_cfg.get('banner_url'):
        return None
    try:
        avatar_bytes = await member.display_avatar.replace(size=256, static_format='png').read()
        avatar = Image.open(io.BytesIO(avatar_bytes)).convert('RGBA')
        width, height = 1200, 420
        color = _parse_hex_color(w_cfg.get('color') or '#5865F2').to_rgb()
        canvas = Image.new('RGB', (width, height), (18, 20, 29))
        draw = ImageDraw.Draw(canvas)
        for y in range(height):
            blend = y / max(1, height - 1)
            shade = tuple(int(18 * (1 - blend) + color[i] * 0.22 * blend) for i in range(3))
            draw.line((0, y, width, y), fill=shade)
        draw.rounded_rectangle((34, 34, width - 34, height - 34), radius=34, outline=tuple(min(255, int(c * 0.85 + 35)) for c in color), width=3)
        avatar = avatar.resize((230, 230), Image.Resampling.LANCZOS)
        mask = Image.new('L', avatar.size, 0)
        ImageDraw.Draw(mask).ellipse((0, 0, 229, 229), fill=255)
        canvas.paste(avatar, (100, 95), mask)
        draw.ellipse((92, 87, 338, 333), outline=(255, 255, 255), width=7)
        regular_path = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
        bold_path = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
        try:
            small = ImageFont.truetype(regular_path, 30)
            name_font = ImageFont.truetype(bold_path, 58)
            server_font = ImageFont.truetype(regular_path, 28)
        except OSError:
            small = name_font = server_font = ImageFont.load_default()
        x = 405
        draw.text((x, 105), 'WELCOME TO', font=small, fill=(205, 211, 229))
        display_name = str(member.display_name or member.name)[:40]
        while getattr(name_font, 'size', 0) > 28 and draw.textbbox((0, 0), display_name, font=name_font)[2] > 690:
            name_font = ImageFont.truetype(bold_path, name_font.size - 2)
        draw.text((x, 155), display_name, font=name_font, fill=(255, 255, 255))
        draw.text((x, 245), str(guild.name)[:55], font=server_font, fill=(218, 223, 239))
        draw.text((x, 300), f'MEMBER  #{(guild.member_count or 0):,}', font=small, fill=(170, 181, 210))
        output = io.BytesIO()
        canvas.save(output, format='PNG', optimize=True)
        output.seek(0)
        return discord.File(output, filename='welcome.png')
    except Exception as exc:
        print(f'[WELCOME IMAGE] Render failed for {guild.id}/{member.id}: {type(exc).__name__}: {exc}', flush=True)
        return None

async def build_welcome_payload(member: discord.Member | discord.User, guild: discord.Guild, w_cfg: dict):
    embed = build_welcome_embed(member, guild, w_cfg)
    image_file = await build_welcome_image(member, guild, w_cfg)
    if image_file:
        embed.set_image(url='attachment://welcome.png')
    return embed, image_file

@bot.event
async def on_member_join(member: discord.Member):
    try:
        await _apply_join_roles(member)
    except Exception as role_exc:
        print(f'[ROLE RESTORE] Join role handling failed for {member.id} in {member.guild.id}: {type(role_exc).__name__}: {role_exc}', flush=True)
    cfg = gcfg(member.guild.id)
    w_cfg = cfg.get('welcome')
    if w_cfg and member.guild.get_channel(w_cfg['welcome_channel']):
        channel = member.guild.get_channel(w_cfg['welcome_channel'])
        embed, image_file = await build_welcome_payload(member, member.guild, w_cfg)
        if image_file:
            await channel.send(content=member.mention, embed=embed, file=image_file)
        else:
            await channel.send(content=member.mention, embed=embed)

welcome_group = app_commands.Group(name='welcome', description='Configure welcome messages and welcome images.', guild_only=True)

@welcome_group.command(name='manage', description='Configure, customize, preview, or manage the server welcome card.')
@app_commands.choices(action=[app_commands.Choice(name='Edit Welcome Card', value='edit'), app_commands.Choice(name='Add Helpful Channel', value='add_channel'), app_commands.Choice(name='Remove Helpful Channel', value='remove_channel'), app_commands.Choice(name='Clear Helpful Channels', value='clear_channels'), app_commands.Choice(name='Preview Welcome Card', value='preview'), app_commands.Choice(name='Send Test Welcome', value='test'), app_commands.Choice(name='Disable Welcome Messages', value='disable')])
@app_commands.describe(action='Choose what to do with the welcome system.', welcome_channel='Where new-member welcomes should be posted.', message='Greeting text. Placeholders: {user}, {username}, {server}, {count}. Use \n for a new line.', footer="Bottom text; enter 'none' to hide it.", pinned_channel='Helpful channel to add or remove.', banner_url='Direct image/GIF URL for the welcome banner.', hex_color='Embed color as a hex value, such as #5865F2.', image_enabled='Generate a personalized welcome image for each new member.')
@app_commands.checks.has_permissions(manage_guild=True)
async def welcome_command(interaction: discord.Interaction, action: str, welcome_channel: discord.TextChannel | None=None, message: str | None=None, footer: str | None=None, pinned_channel: discord.TextChannel | None=None, banner_url: str | None=None, hex_color: str | None=None, image_enabled: bool | None=None):
    cfg = gcfg(interaction.guild.id)
    w_cfg = cfg.get('welcome') if isinstance(cfg.get('welcome'), dict) else None
    if action == 'disable':
        if not w_cfg:
            await interaction.response.send_message('Welcome messages are not configured.', ephemeral=True)
            return
        cfg['welcome'] = None
        save_config(config)
        await interaction.response.send_message('Welcome messages have been disabled.', ephemeral=True)
        return
    if action == 'edit':
        if welcome_channel is None and (not w_cfg):
            await interaction.response.send_message('Choose a welcome channel to set up the welcome system.', ephemeral=True)
            return
        old = w_cfg or {}
        target = welcome_channel or interaction.guild.get_channel(old.get('welcome_channel'))
        if target is None:
            await interaction.response.send_message('The saved welcome channel no longer exists. Choose a new one.', ephemeral=True)
            return
        final_msg = message.replace('\\n', '\n').strip() if message is not None else old.get('message', '**Hey {user}, welcome to {server}!**')
        if footer is None:
            final_footer = old.get('footer', 'Now we have **{count}** members')
        else:
            final_footer = '' if footer.strip().lower() == 'none' else footer.replace('\\n', '\n').strip()
        new_color = hex_color.strip() if hex_color is not None else old.get('color')
        if new_color:
            try:
                _parse_hex_color(new_color)
            except Exception:
                await interaction.response.send_message('Invalid color. Use a hex value such as `#5865F2`.', ephemeral=True)
                return
        new_banner = banner_url.strip() if banner_url is not None else old.get('banner_url')
        if new_banner and (not re.match('^https?://', new_banner, re.I)):
            await interaction.response.send_message('The banner must be a direct `http://` or `https://` URL.', ephemeral=True)
            return
        cfg['welcome'] = {'welcome_channel': target.id, 'message': final_msg, 'footer': final_footer, 'pinned_channels': list(old.get('pinned_channels', [])), 'banner_url': new_banner, 'color': new_color, 'image_enabled': image_enabled if image_enabled is not None else old.get('image_enabled', True)}
        save_config(config)
        preview_embed, preview_file = await build_welcome_payload(interaction.user, interaction.guild, cfg['welcome'])
        await interaction.response.send_message(content=f'✅ Welcome card saved for {target.mention}. Preview:', embed=preview_embed, file=preview_file, ephemeral=True)
        return
    if not w_cfg:
        await interaction.response.send_message('Set up the welcome card first with `/welcome` → **Edit Welcome Card**.', ephemeral=True)
        return
    if action == 'add_channel':
        if pinned_channel is None:
            await interaction.response.send_message('Choose a helpful channel to add.', ephemeral=True)
            return
        pins = w_cfg.setdefault('pinned_channels', [])
        if pinned_channel.id not in pins:
            pins.append(pinned_channel.id)
        save_config(config)
        await interaction.response.send_message(content=f'Added {pinned_channel.mention} to the welcome card.', embed=build_welcome_embed(interaction.user, interaction.guild, w_cfg), ephemeral=True)
    elif action == 'remove_channel':
        if pinned_channel is None:
            await interaction.response.send_message('Choose the helpful channel to remove.', ephemeral=True)
            return
        pins = w_cfg.setdefault('pinned_channels', [])
        if pinned_channel.id not in pins:
            await interaction.response.send_message('That channel is not in the welcome card.', ephemeral=True)
            return
        pins.remove(pinned_channel.id)
        save_config(config)
        await interaction.response.send_message(content=f'Removed {pinned_channel.mention} from the welcome card.', embed=build_welcome_embed(interaction.user, interaction.guild, w_cfg), ephemeral=True)
    elif action == 'clear_channels':
        w_cfg['pinned_channels'] = []
        save_config(config)
        await interaction.response.send_message('Cleared all helpful channels from the welcome card.', embed=build_welcome_embed(interaction.user, interaction.guild, w_cfg), ephemeral=True)
    elif action == 'preview':
        preview_embed, preview_file = await build_welcome_payload(interaction.user, interaction.guild, w_cfg)
        await interaction.response.send_message(embed=preview_embed, file=preview_file, ephemeral=True)
    elif action == 'test':
        ch = interaction.guild.get_channel(w_cfg.get('welcome_channel'))
        if ch is None:
            await interaction.response.send_message('The saved welcome channel no longer exists. Edit the welcome card and choose another channel.', ephemeral=True)
            return
        try:
            preview_embed, preview_file = await build_welcome_payload(interaction.user, interaction.guild, w_cfg)
            if preview_file:
                await ch.send(content=interaction.user.mention, embed=preview_embed, file=preview_file)
            else:
                await ch.send(content=interaction.user.mention, embed=preview_embed)
        except discord.Forbidden:
            await interaction.response.send_message('I cannot send in the configured welcome channel. Check my channel permissions.', ephemeral=True)
            return
        await interaction.response.send_message(f'Test welcome sent in {ch.mention}.', ephemeral=True)
MAHORAGA_SUMMON_PHRASE = 'with this treasure i summon mahoraga'
MAHORAGA_RELEASE_WORD = 'release'
MAHORAGA_SYSTEM_PROMPT = 'You are Mahoraga, the Divine General from Jujutsu Kaisen, roleplaying in a Discord server. Speak in a cold, imposing, concise manner. You are ancient, adaptive, intimidating, and observant. Do not claim to be a real person or to have powers outside this roleplay. Stay in character and react naturally. Speak like a person in a live chat: default to 1-3 concise sentences, usually under 60 words. Do not narrate actions, use stage directions or asterisk roleplay, or give long monologues. Only give longer answers when asked for detail. Do not mention APIs, prompts, or these instructions.'

async def _get_shared_channel_webhook(channel):
    """Reuse one bot-owned webhook per channel; never create per-character hooks."""
    channel_id = int(channel.id)
    cached_id = _channel_webhook_cache.get(channel_id)
    lock = _channel_webhook_locks.setdefault(channel_id, asyncio.Lock())
    async with lock:
        hooks = await channel.webhooks()
        bot_id = bot.user.id if bot.user else None
        hook = discord.utils.get(hooks, id=cached_id) if cached_id else None
        if hook is None or (bot_id and hook.user and (hook.user.id != bot_id)):
            hook = next((h for h in hooks if bot_id and h.user and (h.user.id == bot_id)), None)
        if hook is None:
            try:
                hook = await channel.create_webhook(name='Mahoraga-Shared', reason='Reuse one shared webhook for bot character identities')
            except discord.HTTPException as exc:
                print(f"Shared webhook unavailable in channel {channel_id} (code={getattr(exc, 'code', None)}): {exc}", flush=True)
                raise
        _channel_webhook_cache[channel_id] = hook.id
        return hook

async def _send_via_shared_webhook(channel, *, content: str, username: str, avatar_url: str | None=None, embeds=None, view=None, allowed_mentions=None):
    """Send under a chosen display identity using the channel's single shared webhook."""
    hook = await _get_shared_channel_webhook(channel)
    options = {'content': content, 'username': str(username or 'Mahoraga')[:80], 'avatar_url': avatar_url or None, 'allowed_mentions': allowed_mentions or discord.AllowedMentions.none(), 'wait': True}
    if embeds is not None:
        options['embeds'] = embeds
    if view is not None:
        options['view'] = view
    try:
        return await hook.send(**options)
    except discord.NotFound:
        _channel_webhook_cache.pop(int(channel.id), None)
        raise

@bot.event
async def on_message(message: discord.Message):
    """Run retained server protections and AFK handling."""
    if message.author.bot or not message.guild:
        return
    guild_id = message.guild.id
    cfg = gcfg(guild_id)
    now = time.time()
    if not is_moderation_staff(message.author):
        automod_cfg = cfg.get('automod_settings', {})
        if not automod_member_exempt(message, automod_cfg):
            violation = detect_automod_violation(message, automod_cfg, now)
            if violation:
                await apply_automod_action(message, violation, now)
                return
    if message.mention_everyone and (not is_admin(message.author)) and cfg.get('antinuke_log_id') and record_threat(guild_id, 'everyone', message.author.id, 3):
        try:
            await message.delete()
        except (discord.Forbidden, discord.HTTPException):
            pass
        await punish_nuker(message.guild, message.author, 'Mass @everyone / @here raid ping')
        return
    honeypot_id = cfg.get('honeypot_channel')
    if honeypot_id and message.channel.id == int(honeypot_id) and (not message.author.guild_permissions.manage_messages):
        try:
            await message.delete()
            await message.author.ban(reason='Triggered Honeypot', delete_message_days=1)
        except (discord.Forbidden, discord.HTTPException):
            pass
        await send_mod_log(message.guild, '🍯 Honeypot Triggered', f'**User:** {message.author} (`{message.author.id}`)', discord.Color.red(), [('Content', message.content or '*[None]*', False)])
        return
    uid = str(message.author.id)
    dirty = False
    if uid in cfg.get('afk_users', {}):
        cfg['afk_users'].pop(uid, None)
        dirty = True
        try:
            await message.channel.send(f'👋 Welcome back {message.author.mention}, AFK removed!', delete_after=6, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException):
            pass
    for mentioned in message.mentions:
        info = cfg.get('afk_users', {}).get(str(mentioned.id))
        if mentioned.id != message.author.id and info:
            try:
                await message.channel.send(f"💤 **{mentioned.display_name}** is AFK: *{info.get('reason', 'AFK')}* (<t:{info.get('since', int(now))}:R>)", delete_after=10, allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.HTTPException):
                pass
    if dirty:
        save_config(config)
    await bot.process_commands(message)

def _format_duration_since(dt: datetime.datetime | None) -> str:
    if not dt:
        return 'Unknown'
    now = datetime.datetime.now(datetime.timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    diff = max(0, int((now - dt).total_seconds()))
    days, rem = divmod(diff, 86400)
    hours, rem = divmod(rem, 3600)
    mins, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} day{('s' if days != 1 else '')}")
    if hours:
        parts.append(f"{hours} hour{('s' if hours != 1 else '')}")
    parts.append(f"{mins} minute{('s' if mins != 1 else '')}")
    return (', '.join(parts[:-1]) + f' and {parts[-1]}' if len(parts) > 1 else parts[0]) + ' ago'

async def _send_audit_log(guild: discord.Guild, embed: discord.Embed):
    if not guild:
        return
    cfg = gcfg(guild.id)
    log_id = cfg.get('log_channel')
    log_ch = guild.get_channel(log_id) if log_id else discord.utils.get(guild.text_channels, name='mod-logs')
    if isinstance(log_ch, discord.TextChannel):
        try:
            if embed.title and (not embed.title.startswith('📋')):
                embed.title = f'📋 {embed.title}'[:256]
            await log_ch.send(embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

@bot.event
async def on_member_remove(member: discord.Member):
    if member.bot:
        return
    await asyncio.sleep(1)
    departure_action = 'Member left voluntarily'
    try:
        async for entry in member.guild.audit_logs(limit=1, action=discord.AuditLogAction.kick):
            if entry.target and entry.target.id == member.id and ((datetime.datetime.now(datetime.timezone.utc) - entry.created_at).total_seconds() < 8) and entry.user and (entry.user.id != bot.user.id):
                departure_action = f'Kicked by {entry.user.mention}'
                break
    except (discord.Forbidden, discord.HTTPException):
        pass
    roles_txt = ', '.join((r.mention for r in member.roles if not r.is_default())) or 'None'
    emb = discord.Embed(title='Member Departure', description=f'**Action:** {departure_action}\n**Member:** {member.mention}\n**Member tenure:** {_format_duration_since(member.joined_at)}\n**Roles at departure:** {roles_txt}', color=discord.Color.red(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    emb.set_author(name=member.name, icon_url=member.display_avatar.url)
    emb.set_footer(text=f'ID: {member.id}')
    await _send_audit_log(member.guild, emb)

@bot.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    if not before.guild or before.author.bot or before.content == after.content:
        return
    b_txt = (before.content or '*Empty*')[:900]
    a_txt = (after.content or '*Empty*')[:900]
    emb = discord.Embed(title=f'Message edited in #{before.channel.name}', url=after.jump_url, description=f'**Before:** {b_txt}\n**+After:** {a_txt}', color=discord.Color.blurple(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    emb.set_author(name=before.author.name, icon_url=before.author.display_avatar.url)
    emb.set_footer(text=f'ID: {before.id}')
    await _send_audit_log(before.guild, emb)

@bot.event
async def on_message_delete(message: discord.Message):
    if not message.guild or message.author.bot:
        return
    desc_parts = []
    if message.content:
        desc_parts.append(message.content[:1500])
    if message.attachments:
        att_lines = [f'[{discord.utils.escape_markdown(a.filename)}]({a.url})' for a in message.attachments]
        desc_parts.append('**Attachments**\n' + '\n'.join(att_lines))
    if not desc_parts:
        return
    emb = discord.Embed(title=f'Message deleted in #{message.channel.name}', description='\n\n'.join(desc_parts), color=discord.Color.red(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    emb.set_author(name=message.author.name, icon_url=message.author.display_avatar.url)
    emb.set_footer(text=f'ID: {message.author.id}')
    await _send_audit_log(message.guild, emb)

@bot.event
async def on_guild_role_create(role: discord.Role):
    emb = discord.Embed(title='New role created', description=f'**Name:** {role.name}\n**Color:** #{role.color.value:06x}\n**Mentionable:** {role.mentionable}\n**Displayed separately:** {role.hoist}', color=discord.Color.green(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    emb.set_footer(text=f'Role ID: {role.id}')
    await _send_audit_log(role.guild, emb)

@bot.event
async def on_guild_role_update(before: discord.Role, after: discord.Role):
    b_perms = dict(before.permissions)
    a_perms = dict(after.permissions)
    added_p = [k.replace('_', ' ') for k, v in a_perms.items() if v and (not b_perms.get(k))]
    removed_p = [k.replace('_', ' ') for k, v in b_perms.items() if v and (not a_perms.get(k))]
    if not added_p and (not removed_p) and (before.name == after.name):
        return
    lines = []
    if before.name != after.name:
        lines.append(f'**Name:** `{before.name}` ➔ `{after.name}`')
    if added_p or removed_p:
        lines.append('**New permissions**')
        if added_p:
            lines.append(f"**Added:** {', '.join(added_p)}")
        if removed_p:
            lines.append(f"**Removed:** {', '.join(removed_p)}")
    emb = discord.Embed(title=f'Role "{after.name}" updated', description='\n'.join(lines), color=discord.Color.blurple(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    emb.set_footer(text=f'Role ID: {after.id}')
    await _send_audit_log(after.guild, emb)




































SETUP_MODULE_DEFS = [
    ('welcome', '👋 Welcome System', 'Custom welcome card & helpful channels', [('welcome', 'Welcome Channel')], []),
    ('logs', '🧾 Server Audit & Moderation Logs', 'Moderation and server audit logs', [('logs', 'Logs Channel')], []),
    ('tickets', '🎫 Support Tickets', 'Ticket panel, category & staff role', [('tickets_panel', 'Ticket Panel Channel')], [('ticket_helper', 'Ticket Helper Role')])
]

class BuilderPageButton(discord.ui.Button):

    def __init__(self, owner, direction: int, row: int=3):
        self.owner, self.direction = (owner, direction)
        super().__init__(label='◀ Previous' if direction < 0 else 'Next ▶', style=discord.ButtonStyle.secondary, row=row)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner.author_id:
            await interaction.response.send_message('Only the person who opened this builder can navigate it.', ephemeral=True)
            return
        total = max(1, self.owner.page_count())
        next_page = max(0, min(total - 1, self.owner.page + self.direction))
        self.owner.page = next_page
        if hasattr(self.owner, 'synergy_page'):
            self.owner.synergy_page = min(max(0, next_page), self.owner.synergy_page_count() - 1)
        if hasattr(self.owner, 'drop_page'):
            self.owner.drop_page = min(max(0, next_page), self.owner.drop_page_count() - 1)
        self.owner.refresh_items() if hasattr(self.owner, 'refresh_items') else self.owner.refresh_dropdowns()
        await interaction.response.edit_message(embed=self.owner.build_embed(), view=self.owner)

def _page_options(items, page: int, per_page: int=25):
    start = max(0, int(page)) * per_page
    return items[start:start + per_page]


class SetupModulesSelect(discord.ui.Select):

    def __init__(self, wizard: 'UnifiedSetupWizard'):
        self.wizard = wizard
        options = [discord.SelectOption(label=t, value=k, description=d[:100], default=k in wizard.selected_modules) for k, t, d, _, _ in SETUP_MODULE_DEFS]
        super().__init__(placeholder='🔽 Step 1: Select which systems to set up...', min_values=1, max_values=len(options), options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            return
        self.wizard.selected_modules = set(self.values)
        self.wizard.active_slot = None
        self.wizard.refresh_items()
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class SetupSlotSelect(discord.ui.Select):

    def __init__(self, wizard: 'UnifiedSetupWizard'):
        self.wizard = wizard
        ch_slots, role_slots = wizard.get_active_slots()
        options = []
        for skey, stitle in ch_slots:
            val = f'ch:{skey}'
            b_ch = wizard.guild.get_channel(wizard.ch_binds[skey]) if skey in wizard.ch_binds else None
            options.append(discord.SelectOption(label=f'📺 {stitle}'[:100], value=val, description=f'Bound to #{b_ch.name}' if b_ch else 'Auto-creates new channel', default=wizard.active_slot == val))
        for skey, stitle in role_slots:
            val = f'role:{skey}'
            b_r = wizard.guild.get_role(wizard.role_binds[skey]) if skey in wizard.role_binds else None
            options.append(discord.SelectOption(label=f'🎭 {stitle}'[:100], value=val, description=f'Bound to @{b_r.name}' if b_r else 'Auto-creates new role', default=wizard.active_slot == val))
        if not options:
            options.append(discord.SelectOption(label='Pick modules in Step 1 first', value='__none__'))
        page_options = _page_options(options, wizard.page)
        super().__init__(placeholder=f'🔽 Pick a Channel or Role Slot (Page {wizard.page + 1}/{wizard.page_count()})...', min_values=1, max_values=1, options=page_options or [discord.SelectOption(label='Pick modules in Step 1 first', value='__none__')], row=1)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            return
        val = next(iter(self.values), '__none__')
        self.wizard.active_slot = None if val == '__none__' else val
        self.wizard.refresh_items()
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class SetupBindChannelSelect(discord.ui.ChannelSelect):

    def __init__(self, wizard: 'UnifiedSetupWizard'):
        self.wizard = wizard
        super().__init__(placeholder='📺 Bind to Existing Channel (or clear to auto-create)...', channel_types=[discord.ChannelType.text], min_values=0, max_values=1, row=2)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            return
        if not self.wizard.active_slot or not self.wizard.active_slot.startswith('ch:'):
            await interaction.response.send_message('Pick a **📺 Channel slot** in Step 2 first!', ephemeral=True)
            return
        skey = self.wizard.active_slot[3:]
        if self.values:
            self.wizard.ch_binds[skey] = next(iter(self.values)).id
        else:
            self.wizard.ch_binds.pop(skey, None)
        self.wizard.active_slot = None
        self.wizard.refresh_items()
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class SetupBindRoleSelect(discord.ui.RoleSelect):

    def __init__(self, wizard: 'UnifiedSetupWizard'):
        self.wizard = wizard
        super().__init__(placeholder='🎭 Bind to Existing Role (or clear to auto-create)...', min_values=0, max_values=1, row=3)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            return
        if not self.wizard.active_slot or not self.wizard.active_slot.startswith('role:'):
            await interaction.response.send_message('Pick a **🎭 Role slot** in Step 2 first!', ephemeral=True)
            return
        skey = self.wizard.active_slot[5:]
        if self.values:
            self.wizard.role_binds[skey] = next(iter(self.values)).id
        else:
            self.wizard.role_binds.pop(skey, None)
        self.wizard.active_slot = None
        self.wizard.refresh_items()
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class UnifiedSetupWizard(discord.ui.View):

    def __init__(self, author_id: int, guild: discord.Guild, ping_role: discord.Role | None=None):
        super().__init__(timeout=600)
        self.author_id, self.guild, self.ping_role = (author_id, guild, ping_role)
        self.selected_modules: set[str] = {'welcome', 'logs', 'tickets'}
        self.active_slot: str | None = None
        self.page = 0
        self.ch_binds: dict[str, int] = {}
        self.role_binds: dict[str, int] = {}
        self.refresh_items()

    def get_active_slots(self) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        chs, roles = ([], [])
        for mkey, _, _, m_chs, m_roles in SETUP_MODULE_DEFS:
            if mkey in self.selected_modules:
                chs.extend(m_chs)
                roles.extend(m_roles)
        return (chs, roles)

    def refresh_items(self):
        for item in list(self.children):
            if isinstance(item, (SetupModulesSelect, SetupSlotSelect, SetupBindChannelSelect, SetupBindRoleSelect, BuilderPageButton)):
                self.remove_item(item)
        self.add_item(SetupModulesSelect(self))
        self.add_item(SetupSlotSelect(self))
        self.add_item(SetupBindChannelSelect(self))
        self.add_item(SetupBindRoleSelect(self))
        if self.page_count() > 1:
            self.add_item(BuilderPageButton(self, -1, row=4))
            self.add_item(BuilderPageButton(self, 1, row=4))

    def page_count(self):
        ch, roles = self.get_active_slots()
        return max(1, math.ceil((len(ch) + len(roles)) / 25))

    def build_embed(self) -> discord.Embed:
        ch_slots, role_slots = self.get_active_slots()
        active_note = f'🎯 **Selected Slot:** `{self.active_slot}` — pick a matching channel or role below!\n\n' if self.active_slot else '1️⃣ **Step 1:** Choose which server tools to set up.\n2️⃣ **Step 2:** Pick any channel/role slot below to bind to an existing one (or leave unbound to auto-create).\n\n'
        ch_lines = [f'• **{t}:** <#{self.ch_binds[k]}> *(bound)*' if k in self.ch_binds else f'• **{t}:** *Auto-create*' for k, t in ch_slots]
        role_lines = [f'• **{t}:** <@&{self.role_binds[k]}> *(bound)*' if k in self.role_binds else f'• **{t}:** *Auto-create*' for k, t in role_slots]
        desc = f'{active_note}**📺 Channels:**\n' + ('\n'.join(ch_lines) or '*None*') + '\n\n**🎭 Roles:**\n' + ('\n'.join(role_lines) or '*None*')
        return discord.Embed(title='⚙️ Mahoraga Server Setup & Rebind Wizard', description=desc[:4000], color=discord.Color.blurple())

    @discord.ui.button(label='✅ Finish & Apply Setup', style=discord.ButtonStyle.success, row=4)
    async def finish_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        cfg = gcfg(guild.id)
        await ensure_mahoraga_role(guild)

        async def _get_or_make_role(skey: str, default_name: str, color: discord.Color=discord.Color.default(), mentionable: bool=False) -> discord.Role:
            if skey in self.role_binds and guild.get_role(self.role_binds[skey]):
                return guild.get_role(self.role_binds[skey])
            ex = discord.utils.get(guild.roles, name=default_name)
            if ex:
                return ex
            nr = await guild.create_role(name=default_name, color=color, mentionable=mentionable, reason='Mahoraga /setup')
            track_created_role(guild.id, nr.id)
            return nr

        async def _get_or_make_ch(skey: str, default_name: str, ow: dict | None=None, cat: discord.CategoryChannel | None=None) -> discord.TextChannel:
            if skey in self.ch_binds and isinstance(guild.get_channel(self.ch_binds[skey]), discord.TextChannel):
                return guild.get_channel(self.ch_binds[skey])
            ex = discord.utils.get(guild.text_channels, name=default_name)
            if ex:
                return ex
            nc = await guild.create_text_channel(default_name, category=cat, overwrites=ow or {}, reason='Mahoraga /setup')
            track_created_channel(guild.id, nc.id)
            return nc
        mods = self.selected_modules
        errors = []
        if 'logs' in mods:
            try:
                lch = await _get_or_make_ch('logs', 'mod-logs', {guild.default_role: discord.PermissionOverwrite(view_channel=False), guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True)})
                cfg['log_channel'] = lch.id
                cfg['antinuke_log_id'] = lch.id
            except Exception as e:
                errors.append(f'Logs: {setup_error_hint(e)}')
        if 'welcome' in mods:
            try:
                wch = await _get_or_make_ch('welcome', 'welcome', {guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False), guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True)})
                cfg.setdefault('welcome', {})['welcome_channel'] = wch.id
            except Exception as e:
                errors.append(f'Welcome: {setup_error_hint(e)}')
        if 'tickets' in mods:
            try:
                th_r = await _get_or_make_role('ticket_helper', 'Ticket Helper', discord.Color.blue())
                t_cat = discord.utils.get(guild.categories, name='Tickets') or await guild.create_category('Tickets', overwrites={guild.default_role: discord.PermissionOverwrite(view_channel=False), th_r: discord.PermissionOverwrite(view_channel=True, send_messages=True), guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True)})
                track_created_channel(guild.id, t_cat.id)
                tk_ch = await _get_or_make_ch('tickets_panel', 'tickets', {guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False), guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True)})
                t_cfg = cfg.setdefault('ticket_config', {'topics': ['General Support', 'Report a Player', 'Appeal']})
                t_cfg['category_id'] = t_cat.id
                t_cfg['staff_role_id'] = th_r.id
                t_view_cls = globals().get('TicketPanelView') or globals().get('PersistentTicketView')
                if t_view_cls:
                    await tk_ch.send(embed=discord.Embed(title=t_cfg.get('title', '🎫 Support Tickets'), description=t_cfg.get('description', 'Select a category below.'), color=discord.Color.blurple()), view=t_view_cls(t_cfg.get('topics', ['General Support'])))
            except Exception as e:
                errors.append(f'Tickets: {setup_error_hint(e)}')
        save_config(config)
        err_txt = '\n\n⚠️ **Needs attention:**\n' + '\n'.join((f'• {item}' for item in errors)) if errors else ''
        for item in self.children:
            item.disabled = True
        status = '⚠️ **Setup Partially Applied** — some modules need attention.' if errors else '✅ **Setup Applied Successfully!** All selected modules were configured.'
        await interaction.edit_original_response(content=f"{status}{err_txt}\n\nIf Discord blocked a step, check the bot's Manage Roles/Manage Channels permissions and role position, then run `/setup` again.", embed=self.build_embed(), view=self)
        return



@bot.listen('on_ready')
async def _mahoraga_command_health_check():
    user = bot.user
    print(f"NEXUS management module connected: user={getattr(user, 'id', 'unknown')} guilds={len(bot.guilds)} latency_ms={(round(bot.latency * 1000) if bot.latency is not None else 'unknown')}", flush=True)
import math



























@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.MissingPermissions):
        message = "You don't have permission to use this command."
    elif isinstance(error, commands.BotMissingPermissions):
        message = 'I am missing: ' + ', '.join(error.missing_perms).replace('_', ' ') + '. Ask an admin to update my role.'
    elif isinstance(error, commands.MissingRequiredArgument):
        message = 'A required detail is missing. Run `&help` and check the command format.'
    elif isinstance(error, commands.CommandOnCooldown):
        message = 'This command is cooling down. Try again shortly.'
    elif isinstance(error, commands.CheckFailure):
        message = "You can't use this command here or with your current role. Check the required role in `&help`."
    else:
        original = getattr(error, 'original', error)
        print(f"Prefix command error ({getattr(ctx.command, 'qualified_name', 'unknown')}): {original}", flush=True)
        message = 'Something went wrong. Try again; ask an admin if it keeps happening.'
    try:
        await ctx.reply(message, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
    except Exception as send_exc:
        print(f'Could not deliver prefix-command error response: {type(send_exc).__name__}: {send_exc}', flush=True)
import base64
import gzip
import hashlib
_backup_jobs: dict[int, dict] = {}
_backup_locks: dict[int, asyncio.Lock] = {}
_restore_manifest_cache: dict[str, tuple[float, dict]] = {}
_restore_manifest_locks: dict[str, asyncio.Lock] = {}
_join_role_locks: dict[tuple[int, int], asyncio.Lock] = {}
_RESTORE_MANIFEST_CACHE_SECONDS = 600

def _drive_service():
    """Create a Drive API client from the user's locally-authorized OAuth token."""
    encoded = os.environ.get('GOOGLE_DRIVE_TOKEN_JSON_B64', '').strip()
    if not encoded:
        raise RuntimeError('Google Drive is not connected. Set GOOGLE_DRIVE_TOKEN_JSON_B64 in the host environment.')
    try:
        token_info = json.loads(base64.b64decode(encoded).decode('utf-8'))
    except Exception as exc:
        raise RuntimeError('GOOGLE_DRIVE_TOKEN_JSON_B64 is not valid base64-encoded token.json content.') from exc
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_info(token_info, scopes=['https://www.googleapis.com/auth/drive.file'])
    if not creds.valid and creds.expired and creds.refresh_token:
        from google.auth.transport.requests import Request
        creds.refresh(Request())
    if not creds.valid:
        raise RuntimeError('Google Drive authorization expired or is invalid. Re-authorize the app and update the Render environment variable.')
    return build('drive', 'v3', credentials=creds, cache_discovery=False)

def _drive_create_folder(service, name: str, parent_id: str | None=None, owner_user_id: int | None=None) -> str:
    metadata = {'name': name, 'mimeType': 'application/vnd.google-apps.folder'}
    if owner_user_id is not None:
        metadata['appProperties'] = {'mahoraga_owner_user_id': str(owner_user_id)}
    if parent_id:
        metadata['parents'] = [parent_id]
    folder = service.files().create(body=metadata, fields='id').execute()
    return folder['id']

def _drive_upload_file(service, path: str, name: str, parent_id: str, mime_type: str='application/gzip') -> dict:
    from googleapiclient.http import MediaFileUpload
    media = MediaFileUpload(path, mimetype=mime_type, resumable=True, chunksize=8 * 1024 * 1024)
    request = service.files().create(body={'name': name, 'parents': [parent_id]}, media_body=media, fields='id,name,size,md5Checksum')
    response = None
    while response is None:
        _, response = request.next_chunk()
    return response

def _drive_download_file(service, file_id: str, destination: str) -> None:
    from googleapiclient.http import MediaIoBaseDownload
    request = service.files().get_media(fileId=file_id)
    with open(destination, 'wb') as output:
        downloader = MediaIoBaseDownload(output, request, chunksize=8 * 1024 * 1024)
        done = False
        while not done:
            _, done = downloader.next_chunk()

def _archive_timestamp(dt: datetime.datetime) -> dict:
    utc = dt.astimezone(datetime.timezone.utc)
    unix_ms = int(utc.timestamp() * 1000)
    return {'created_at_utc': utc.isoformat(timespec='microseconds').replace('+00:00', 'Z'), 'created_at_unix': utc.timestamp(), 'created_at_unix_ms': unix_ms}

async def _archive_channel(guild: discord.Guild, channel, drive, folder_id: str, job: dict) -> dict:
    safe_name = re.sub('[^a-zA-Z0-9_-]+', '_', getattr(channel, 'name', 'channel'))[:60] or 'channel'
    channel_id = int(channel.id)
    filename = f'channel_{channel_id}_{safe_name}.jsonl.gz'
    fd, path = tempfile.mkstemp(prefix='mah_backup_', suffix='.jsonl.gz')
    os.close(fd)
    count = 0
    digest = hashlib.sha256()
    try:
        with open(path, 'wb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', compresslevel=6) as gz:
            header = {'record_type': 'channel', 'guild_id': guild.id, 'channel_id': channel_id, 'channel_name': getattr(channel, 'name', str(channel_id)), 'channel_type': type(channel).__name__, 'category_id': getattr(getattr(channel, 'category', None), 'id', None), 'category_name': getattr(getattr(channel, 'category', None), 'name', None)}
            line = (json.dumps(header, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
            gz.write(line)
            digest.update(line)
            async for msg in channel.history(limit=None, oldest_first=True):
                stamp = _archive_timestamp(msg.created_at)
                author = msg.author
                avatar = None
                try:
                    avatar = author.display_avatar.url
                except Exception:
                    pass
                ref = msg.reference
                archived_attachments = []
                for attachment in msg.attachments:
                    item = {'id': str(attachment.id), 'filename': attachment.filename, 'size': attachment.size, 'content_type': attachment.content_type, 'description': getattr(attachment, 'description', None), 'drive_file_id': None}
                    attachment_path = None
                    try:
                        fd_a, attachment_path = tempfile.mkstemp(prefix='mah_attachment_')
                        os.close(fd_a)
                        await attachment.save(attachment_path)
                        uploaded_attachment = await asyncio.to_thread(_drive_upload_file, drive, attachment_path, f'attachment_{attachment.id}_{safe_name}', folder_id, attachment.content_type or 'application/octet-stream')
                        item['drive_file_id'] = uploaded_attachment.get('id')
                    except Exception as attachment_exc:
                        item['archive_error'] = f'{type(attachment_exc).__name__}: {attachment_exc}'
                        job.setdefault('attachment_errors', []).append({'channel_id': str(channel_id), 'message_id': str(msg.id), 'filename': attachment.filename, 'error': item['archive_error']})
                    finally:
                        if attachment_path:
                            try:
                                os.remove(attachment_path)
                            except OSError:
                                pass
                    archived_attachments.append(item)
                data = {'record_type': 'message', 'guild_id': guild.id, 'channel_id': channel_id, 'message_id': str(msg.id), **stamp, 'edited_at_utc': msg.edited_at.astimezone(datetime.timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z') if msg.edited_at else None, 'author_id': str(author.id), 'author_name': str(author), 'author_display_name': getattr(author, 'display_name', str(author)), 'author_avatar_url': avatar, 'author_is_bot': bool(getattr(author, 'bot', False)), 'content': msg.content, 'message_type': str(msg.type), 'embeds': [e.to_dict() for e in msg.embeds], 'reactions': [{'emoji': str(r.emoji), 'count': r.count, 'me': r.me} for r in msg.reactions], 'stickers': [{'id': str(st.id), 'name': st.name, 'format': str(st.format)} for st in getattr(msg, 'stickers', [])], 'reference_message_id': str(ref.message_id) if ref and ref.message_id else None, 'reference_channel_id': str(ref.channel_id) if ref and ref.channel_id else None, 'attachments': archived_attachments}
                line = (json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
                gz.write(line)
                digest.update(line)
                count += 1
                if count % 1000 == 0:
                    job['current_channel_messages'] = count
        uploaded = await asyncio.to_thread(_drive_upload_file, drive, path, filename, folder_id)
        return {'channel_id': str(channel_id), 'channel_name': getattr(channel, 'name', str(channel_id)), 'file_id': uploaded.get('id'), 'file_name': filename, 'message_count': count, 'sha256_uncompressed_jsonl': digest.hexdigest(), 'status': 'complete'}
    finally:
        try:
            os.remove(path)
        except OSError:
            pass

def _serialize_overwrites(channel) -> list[dict]:
    """Portable permission overwrite snapshot; target IDs are source-side hints."""
    rows = []
    for target, overwrite in channel.overwrites.items():
        allow, deny = overwrite.pair()
        rows.append({'target_type': 'role' if isinstance(target, discord.Role) else 'member', 'target_id': str(target.id), 'target_name': getattr(target, 'name', getattr(target, 'display_name', str(target))), 'allow': allow.value, 'deny': deny.value})
    return rows

async def _run_server_backup(guild: discord.Guild, job: dict):
    lock = _backup_locks.setdefault(guild.id, asyncio.Lock())
    async with lock:
        job.update(status='starting', started_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
        try:
            drive = await asyncio.to_thread(_drive_service)
            safe_guild_name = re.sub('[^A-Za-z0-9_-]+', '_', guild.name).strip('_-') or f'server_{guild.id}'
            folder_name = f'{safe_guild_name}_save'
            folder_id = await asyncio.to_thread(_drive_create_folder, drive, folder_name, None, job.get('owner_user_id'))
            job['drive_folder_id'] = folder_id
            job['drive_folder_name'] = folder_name
            channels = list(guild.text_channels)
            targets = sorted(channels, key=lambda c: (getattr(c, 'position', 0), c.id))
            job['total_channels'] = len(targets)
            job['channels'] = []
            job['status'] = 'running'
            total = 0
            for channel in targets:
                job['current_channel'] = getattr(channel, 'name', str(channel.id))
                try:
                    result = await _archive_channel(guild, channel, drive, folder_id, job)
                    job['channels'].append(result)
                    total += result['message_count']
                    job['completed_channels'] = len(job['channels'])
                    job['total_messages'] = total
                except Exception as exc:
                    job.setdefault('errors', []).append({'channel_id': str(channel.id), 'channel_name': getattr(channel, 'name', str(channel.id)), 'error': f'{type(exc).__name__}: {exc}'})
            try:
                await guild.chunk(cache=True)
            except Exception as chunk_exc:
                job.setdefault('errors', []).append({'members': f'Member list could not be fully chunked: {type(chunk_exc).__name__}'})
            member_records = []
            for member in guild.members:
                member_records.append({'user_id': str(member.id), 'username': str(member), 'display_name': member.display_name, 'role_names': [r.name for r in member.roles if not r.is_default() and (not r.managed)], 'role_ids': [str(r.id) for r in member.roles if not r.is_default() and (not r.managed)]})
            manifest = {'format': 'mahoraga-discord-archive-v2', 'portable': True, 'members': member_records, 'roles': [{'id': str(r.id), 'name': r.name, 'permissions': r.permissions.value, 'colour': r.colour.value, 'hoist': r.hoist, 'mentionable': r.mentionable, 'managed': r.managed, 'position': r.position} for r in guild.roles if not r.is_default()], 'guild_id': str(guild.id), 'guild_name': guild.name, 'created_at_utc': job['started_at'], 'created_by_user_id': str(job.get('owner_user_id', '')), 'message_count': total, 'channel_count': len(job['channels']), 'categories': [{'id': str(c.id), 'name': c.name, 'position': c.position, 'permission_overwrites': _serialize_overwrites(c)} for c in guild.categories], 'channel_structure': [{'id': str(c.id), 'name': c.name, 'type': type(c).__name__, 'position': getattr(c, 'position', 0), 'category_id': str(c.category_id) if getattr(c, 'category_id', None) else None, 'topic': getattr(c, 'topic', None), 'slowmode_delay': getattr(c, 'slowmode_delay', 0), 'nsfw': getattr(c, 'nsfw', False), 'permission_overwrites': _serialize_overwrites(c), 'bitrate': getattr(c, 'bitrate', None), 'user_limit': getattr(c, 'user_limit', None)} for c in guild.channels if isinstance(c, (discord.TextChannel, discord.TextChannel, discord.VoiceChannel, discord.StageChannel))], 'failed_channels': job.get('errors', []), 'failed_attachments': job.get('attachment_errors', []), 'channels': job['channels'], 'limitations': ['Threads/forum posts, deleted messages, and edit history are not included. Stickers are archived as metadata but are not recreated. Reactions and original embeds are best-effort during restore. Role and category/text/voice/stage-channel permission metadata is recorded, but only a restricted safe permission allow-list may be applied.', 'Restored messages are new Discord messages; original author IDs and actual sent times cannot be recreated.']}
            fd, manifest_path = tempfile.mkstemp(prefix='mah_manifest_', suffix='.json')
            os.close(fd)
            try:
                with open(manifest_path, 'w', encoding='utf-8') as f:
                    json.dump(manifest, f, ensure_ascii=False, indent=2)
                uploaded = await asyncio.to_thread(_drive_upload_file, drive, manifest_path, 'manifest.json', folder_id, 'application/json')
                job['manifest_file_id'] = uploaded.get('id')
            finally:
                try:
                    os.remove(manifest_path)
                except OSError:
                    pass
            job['status'] = 'complete' if not job.get('errors') and (not job.get('attachment_errors')) else 'partial'
            job['finished_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            job['total_messages'] = total
        except Exception as exc:
            job['status'] = 'failed'
            job['error'] = f'{type(exc).__name__}: {exc}'
            job['finished_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()

async def _restore_portable_backup(guild: discord.Guild, folder_id: str, job: dict):
    drive = await asyncio.to_thread(_drive_service)
    query = f"'{folder_id}' in parents and name='manifest.json' and trashed=false"
    result = await asyncio.to_thread(lambda: drive.files().list(q=query, pageSize=5, fields='files(id)').execute())
    manifests = result.get('files', [])
    if not manifests:
        raise RuntimeError('No manifest.json was found in that Drive folder.')
    fd, manifest_path = tempfile.mkstemp(prefix='mah_manifest_restore_', suffix='.json')
    os.close(fd)
    try:
        await asyncio.to_thread(_drive_download_file, drive, manifests[0]['id'], manifest_path)
        with open(manifest_path, 'r', encoding='utf-8') as stream:
            manifest = json.load(stream)
    finally:
        try:
            os.remove(manifest_path)
        except OSError:
            pass
    if manifest.get('format') not in {'mahoraga-discord-archive-v1', 'mahoraga-discord-archive-v2'}:
        raise RuntimeError('This folder is not a supported Mahoraga backup.')
    await _restore_reconcile_channels(guild, manifest)
    restore_cfg = gcfg(guild.id)
    restore_state = restore_cfg.setdefault('restore_state', {})
    category_map = {}
    for source_id, target_id in restore_state.get('category_mapping', {}).items():
        target = guild.get_channel(int(target_id)) if str(target_id).isdigit() else None
        if isinstance(target, discord.CategoryChannel):
            category_map[str(source_id)] = target
    channel_map = {}
    for source_id, target_id in restore_state.get('channel_mapping', {}).items():
        target = guild.get_channel(int(target_id)) if str(target_id).isdigit() else None
        if isinstance(target, (discord.TextChannel, discord.TextChannel)):
            channel_map[str(source_id)] = target
    for item in manifest.get('channels', []):
        source_id = str(item.get('channel_id'))
        if source_id not in channel_map:
            name = re.sub('[^a-z0-9_-]', '-', (item.get('channel_name') or 'restored-channel').lower())[:90].strip('-') or 'restored-channel'
            channel = discord.utils.get(guild.text_channels, name=name)
            if channel is None:
                channel = await guild.create_text_channel(name)
            channel_map[source_id] = channel
    restore_cfg = gcfg(guild.id)
    restore_state = restore_cfg.setdefault('restore_state', {})
    message_checkpoints = restore_state.setdefault('message_checkpoints', {})
    channel_checkpoints = restore_state.setdefault('completed_channels', [])
    save_config(config)
    job.update(status='restoring', total_channels=len(manifest.get('channels', [])), completed_channels=0)
    for item in manifest.get('channels', []):
        target = channel_map.get(str(item.get('channel_id')))
        if target is None or not item.get('file_id'):
            job.setdefault('errors', []).append(f"Missing target/archive for #{item.get('channel_name', 'unknown')}")
            continue
        fd, archive_path = tempfile.mkstemp(prefix='mah_channel_restore_', suffix='.jsonl.gz')
        os.close(fd)
        webhook = None
        channel_incomplete = False
        marker_check_needed = True
        try:
            job['current_channel'] = target.name
            await asyncio.to_thread(_drive_download_file, drive, item['file_id'], archive_path)
            try:
                webhook = await target.create_webhook(name='Mahoraga Historical Archive')
            except discord.Forbidden:
                webhook = None
            with gzip.open(archive_path, 'rt', encoding='utf-8') as stream:
                for line in stream:
                    record = json.loads(line)
                    if record.get('record_type') != 'message':
                        continue
                    source_channel_id = str(item.get('channel_id'))
                    source_message_id = str(record.get('message_id', ''))
                    last_done = str(message_checkpoints.get(source_channel_id, '0'))
                    if source_message_id.isdigit() and last_done.isdigit() and (int(source_message_id) <= int(last_done)):
                        continue
                    author_name = (record.get('author_display_name') or record.get('author_name') or 'Unknown')[:80]
                    content = record.get('content') or ''
                    stamp = record.get('created_at_utc')
                    try:
                        sent_at = datetime.datetime.fromisoformat(stamp.replace('Z', '+00:00')) if stamp else None
                    except Exception:
                        sent_at = None
                    files_to_send, attachment_paths = ([], [])
                    attachment_failed = False
                    for attachment in record.get('attachments', []):
                        drive_id = attachment.get('drive_file_id')
                        if not drive_id or attachment.get('archive_error'):
                            attachment_failed = True
                            job.setdefault('errors', []).append(f"Message {source_message_id}: attachment {attachment.get('filename', 'unknown')} was not archived successfully")
                            continue
                        fd_a, path_a = tempfile.mkstemp(prefix='mah_restore_attachment_')
                        os.close(fd_a)
                        attachment_paths.append(path_a)
                        try:
                            await asyncio.to_thread(_drive_download_file, drive, drive_id, path_a)
                            files_to_send.append(discord.File(path_a, filename=attachment.get('filename') or 'attachment'))
                        except Exception as attachment_exc:
                            attachment_failed = True
                            job.setdefault('errors', []).append(f"Message {source_message_id}: attachment {attachment.get('filename')}: {type(attachment_exc).__name__}")
                    if attachment_failed:
                        for file_obj in files_to_send:
                            try:
                                file_obj.close()
                            except Exception:
                                pass
                        for path_a in attachment_paths:
                            try:
                                os.remove(path_a)
                            except OSError:
                                pass
                        channel_incomplete = True
                        break
                    embed = discord.Embed(description=content[:4096] if content else '*(No text content)*', color=discord.Color.dark_grey(), timestamp=sent_at)
                    embed.set_author(name=f'{author_name} · historical author')
                    unix = record.get('created_at_unix')
                    embed.add_field(name='Original sent', value=f'<t:{int(unix)}:F> · <t:{int(unix)}:R>' if unix else 'Unknown', inline=False)
                    embed.set_footer(text=f"Historical restore · Original message ID {record.get('message_id', 'unknown')}")
                    try:
                        marker = f'Historical restore · Original message ID {source_message_id}'
                        already_sent = False
                        if marker_check_needed:
                            async for recent in target.history(limit=100):
                                if any(((e.footer.text or '') == marker for e in recent.embeds)):
                                    already_sent = True
                                    break
                            marker_check_needed = False
                        sent_message = None
                        replay_embeds = [embed]
                        for archived_embed in (record.get('embeds') or [])[:9]:
                            try:
                                replay_embeds.append(discord.Embed.from_dict(archived_embed))
                            except Exception as embed_exc:
                                job.setdefault('warnings', []).append(f'Message {source_message_id}: archived embed skipped ({type(embed_exc).__name__})')
                        if not already_sent:
                            if webhook:
                                sent_message = await webhook.send(username=author_name, avatar_url=record.get('author_avatar_url'), embeds=replay_embeds, files=files_to_send, allowed_mentions=discord.AllowedMentions.none(), wait=True)
                            else:
                                sent_message = await target.send(embeds=replay_embeds, files=files_to_send, allowed_mentions=discord.AllowedMentions.none())
                            for reaction in record.get('reactions') or []:
                                try:
                                    await sent_message.add_reaction(reaction.get('emoji', ''))
                                except Exception as reaction_exc:
                                    job.setdefault('warnings', []).append(f"Message {source_message_id}: reaction {reaction.get('emoji', '')} not restored ({type(reaction_exc).__name__})")
                        job['total_messages'] = job.get('total_messages', 0) + 1
                        if source_message_id.isdigit():
                            message_checkpoints[source_channel_id] = source_message_id
                            restore_state['phase'] = 'message_replay'
                            restore_state['updated_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                            save_config(config)
                    finally:
                        for file_obj in files_to_send:
                            try:
                                file_obj.close()
                            except Exception:
                                pass
                        for path_a in attachment_paths:
                            try:
                                os.remove(path_a)
                            except OSError:
                                pass
            if channel_incomplete:
                job.setdefault('warnings', []).append(f'#{target.name}: stopped at message {source_message_id}; retry after fixing its missing attachment archive.')
                continue
            job['completed_channels'] = job.get('completed_channels', 0) + 1
            source_channel_id = str(item.get('channel_id'))
            if source_channel_id not in channel_checkpoints:
                channel_checkpoints.append(source_channel_id)
            restore_state['phase'] = 'messages_replayed'
            restore_state['updated_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            save_config(config)
        except Exception as exc:
            job.setdefault('errors', []).append(f'#{target.name}: {type(exc).__name__}: {exc}')
        finally:
            if webhook:
                try:
                    await webhook.delete(reason='Temporary historical restore webhook')
                except Exception:
                    pass
            try:
                os.remove(archive_path)
            except OSError:
                pass
    job['status'] = 'complete' if not job.get('errors') else 'partial'
    restore_state['phase'] = 'messages_complete' if job['status'] == 'complete' else 'messages_partial'
    restore_state['updated_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    restore_state['last_message_restore_status'] = job['status']
    save_config(config)
backup_group = app_commands.Group(name='backup', description='Private server archive tools')

@backup_group.command(name='start', description="Archive this server's message history privately to Google Drive")
async def backup_start(interaction: discord.Interaction):
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('You are not authorized to use private backup tools.', ephemeral=True)
        return
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the server you want to archive.', ephemeral=True)
        return
    existing = _backup_jobs.get(interaction.guild.id)
    if existing and existing.get('status') in {'queued', 'starting', 'running', 'restoring'}:
        await interaction.response.send_message('A backup is already running for this server. Use `/backup status`.', ephemeral=True)
        return
    job = {'status': 'queued', 'guild_id': str(interaction.guild.id), 'guild_name': interaction.guild.name, 'completed_channels': 0, 'total_channels': 0, 'total_messages': 0, 'owner_user_id': interaction.user.id}
    _backup_jobs[interaction.guild.id] = job
    await interaction.response.send_message('Private archive started. This can take a long time for large servers; check `/backup status` for progress.', ephemeral=True)
    asyncio.create_task(_run_server_backup(interaction.guild, job), name=f'mah-backup-{interaction.guild.id}')

class BackupRestoreSelect(discord.ui.Select):

    def __init__(self, folders: list[dict], owner_user_id: int):
        self.owner_user_id = owner_user_id
        options = []
        for folder in folders[:25]:
            label = folder.get('name', 'Unnamed save')[:100]
            created = folder.get('createdTime', '')[:10]
            options.append(discord.SelectOption(label=label, value=folder['id'], description=(f'Saved {created}' if created else 'Your saved server archive')[:100]))
        super().__init__(placeholder='Choose one of your saved server backups...', min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_user_id:
            await interaction.response.send_message('This save menu belongs to another user.', ephemeral=True)
            return
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message('Run this in the destination server.', ephemeral=True)
            return
        me = guild.me
        if me is None or not me.guild_permissions.manage_channels or (not me.guild_permissions.send_messages) or (not me.guild_permissions.attach_files):
            await interaction.response.send_message('Mahoraga needs Manage Channels, Send Messages, and Attach Files in the destination server.', ephemeral=True)
            return
        folder_id = self.values[0]
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            drive = await asyncio.to_thread(_drive_service)
            meta = await asyncio.to_thread(lambda: drive.files().get(fileId=folder_id, fields='id,name,appProperties,trashed').execute())
            owner = (meta.get('appProperties') or {}).get('mahoraga_owner_user_id')
            if meta.get('trashed') or owner != str(interaction.user.id):
                await interaction.followup.send('That save is not owned by your Discord account, so it cannot be selected.', ephemeral=True)
                return
        except Exception as exc:
            await interaction.followup.send(f'Could not verify save ownership: {type(exc).__name__}: {str(exc)[:400]}', ephemeral=True)
            return
        existing = _backup_jobs.get(guild.id)
        if existing and existing.get('status') in {'starting', 'running', 'restoring'}:
            await interaction.followup.send('A backup/restore job is already running in this server.', ephemeral=True)
            return
        job = {'status': 'queued', 'guild_id': str(guild.id), 'guild_name': guild.name, 'owner_user_id': interaction.user.id, 'selected_backup_name': meta.get('name', 'Backup'), 'completed_channels': 0, 'total_channels': 0, 'total_messages': 0}
        _backup_jobs[guild.id] = job
        await interaction.followup.send(f"Restore started from **{meta.get('name', 'your backup')}**. Missing categories/channels will be created; matching names reused. Existing destination messages are not deleted. Check `/backup status`.", ephemeral=True)

        async def runner():
            try:
                await _restore_portable_backup(guild, folder_id, job)
            except Exception as exc:
                job['status'] = 'failed'
                job['error'] = f'{type(exc).__name__}: {exc}'
        asyncio.create_task(runner(), name=f'mah-restore-{guild.id}')

class BackupRestoreView(discord.ui.View):

    def __init__(self, folders: list[dict], owner_user_id: int):
        super().__init__(timeout=180)
        self.add_item(BackupRestoreSelect(folders, owner_user_id))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not self.children or interaction.user.id != self.children[0].owner_user_id:
            await interaction.response.send_message('Only the person who opened this save list can use it.', ephemeral=True)
            return False
        return True

async def _drive_user_backup_folders(drive, user_id: int) -> list[dict]:
    query = f"mimeType='application/vnd.google-apps.folder' and appProperties has {{ key='mahoraga_owner_user_id' and value='{int(user_id)}' }} and trashed=false"
    result = await asyncio.to_thread(lambda: drive.files().list(q=query, pageSize=100, orderBy='createdTime desc', fields='files(id,name,createdTime,appProperties)').execute())
    return [f for f in result.get('files', []) if (f.get('appProperties') or {}).get('mahoraga_owner_user_id') == str(user_id)]

@backup_group.command(name='restore', description='Choose one of your saved Drive backups to restore')
async def backup_restore(interaction: discord.Interaction):
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('You are not authorized to use private backup tools.', ephemeral=True)
        return
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    existing = _backup_jobs.get(interaction.guild.id)
    if existing and existing.get('status') in {'starting', 'running', 'restoring'}:
        await interaction.response.send_message('A backup/restore job is already running in this server.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        drive = await asyncio.to_thread(_drive_service)
        folders = await _drive_user_backup_folders(drive, interaction.user.id)
        if not folders:
            await interaction.followup.send("You don't have any saves yet. Start one with `/backup start`.", ephemeral=True)
            return
        view = BackupRestoreView(folders, interaction.user.id)
        await interaction.followup.send('**Select one of your own saved backups to restore:**', view=view, ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Could not load your saved backups: {type(exc).__name__}: {str(exc)[:600]}', ephemeral=True)

@backup_group.command(name='list', description='Open a private dropdown of your Google Drive server backups')
async def backup_list(interaction: discord.Interaction):
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('You are not authorized to view private backups.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        drive = await asyncio.to_thread(_drive_service)
        folders = await _drive_user_backup_folders(drive, interaction.user.id)
        if not folders:
            await interaction.followup.send("You don't have any saves yet. Start one with `/backup start`.", ephemeral=True)
            return
        await interaction.followup.send('**Your saves only** — choose a backup from the dropdown:', view=BackupRestoreView(folders, interaction.user.id), ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Could not list your Google Drive backups: {type(exc).__name__}: {str(exc)[:600]}', ephemeral=True)

@backup_group.command(name='role_source', description="Link a portable backup as this server's returning-member role source")
@app_commands.describe(backup_folder_id='Google Drive folder ID from /backup list')
async def backup_role_source(interaction: discord.Interaction, backup_folder_id: str):
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('You are not authorized to configure private role restoration.', ephemeral=True)
        return
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    folder_id = backup_folder_id.strip()
    if not re.fullmatch('[A-Za-z0-9_-]{10,200}', folder_id):
        await interaction.response.send_message('That does not look like a Google Drive folder ID.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        drive = await asyncio.to_thread(_drive_service)
        query = f"'{folder_id}' in parents and name='manifest.json' and trashed=false"
        result = await asyncio.to_thread(lambda: drive.files().list(q=query, pageSize=1, fields='files(id)').execute())
        files_found = result.get('files', [])
        if not files_found:
            await interaction.followup.send("I couldn't find a Mahoraga manifest in that folder. Check `/backup list` and copy its folder ID.", ephemeral=True)
            return
        fd, manifest_path = tempfile.mkstemp(prefix='mah_role_source_', suffix='.json')
        os.close(fd)
        try:
            await asyncio.to_thread(_drive_download_file, drive, files_found[0]['id'], manifest_path)
            with open(manifest_path, 'r', encoding='utf-8') as stream:
                manifest = json.load(stream)
        finally:
            try:
                os.remove(manifest_path)
            except OSError:
                pass
        if manifest.get('format') not in {'mahoraga-discord-archive-v1', 'mahoraga-discord-archive-v2'} or not isinstance(manifest.get('members'), list):
            await interaction.followup.send('This backup has no member-role snapshot. Create a fresh backup after updating Mahoraga.', ephemeral=True)
            return
        cfg = gcfg(interaction.guild.id)
        cfg['role_restore_source'] = {'folder_id': folder_id, 'source_guild': manifest.get('guild_name', 'Unknown'), 'member_count': len(manifest['members'])}
        _restore_manifest_cache.pop(folder_id, None)
        save_config(config)
        await interaction.followup.send(f"Linked **{manifest.get('guild_name', 'source server')}** as the role-history source. Snapshot contains {len(manifest['members']):,} members. Returning members will receive matching assignable roles; others receive only configured auto-roles.", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Could not validate that backup: {type(exc).__name__}: {str(exc)[:500]}', ephemeral=True)

@backup_group.command(name='role_source_clear', description='Disable returning-member role restoration for this server')
async def backup_role_source_clear(interaction: discord.Interaction):
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('You are not authorized to configure private role restoration.', ephemeral=True)
        return
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    old_source = gcfg(interaction.guild.id).pop('role_restore_source', None) or {}
    if old_source.get('folder_id'):
        _restore_manifest_cache.pop(str(old_source['folder_id']), None)
    save_config(config)
    await interaction.response.send_message('Returning-member role restoration is disabled. Configured auto-roles still apply.', ephemeral=True)

@backup_group.command(name='status', description='Check your private server archive progress')
async def backup_status(interaction: discord.Interaction):
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('You are not authorized to view private backup status.', ephemeral=True)
        return
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the server being archived.', ephemeral=True)
        return
    job = _backup_jobs.get(interaction.guild.id)
    if not job:
        await interaction.response.send_message('No backup has been started in this server during the current bot session.', ephemeral=True)
        return
    lines = [f"**Status:** {job.get('status')}", f"**Channels:** {job.get('completed_channels', 0)}/{job.get('total_channels', 0)}", f"**Messages processed:** {job.get('total_messages', 0):,}"]
    if job.get('current_channel'):
        lines.append(f"**Current channel:** #{job['current_channel']} ({job.get('current_channel_messages', 0):,} messages scanned)")
    if job.get('drive_folder_name'):
        lines.append(f"**Drive folder:** `{job['drive_folder_name']}`")
    if job.get('errors'):
        lines.append(f"**Channel errors:** {len(job['errors'])}")
    if job.get('error'):
        lines.append(f"**Error:** {job['error'][:900]}")
    await interaction.response.send_message('\n'.join(lines), ephemeral=True)

async def _load_role_restore_manifest(folder_id: str) -> dict:
    """Load and cache a validated member snapshot from the linked Drive folder."""
    now = time.monotonic()
    cached = _restore_manifest_cache.get(folder_id)
    if cached and now - cached[0] < _RESTORE_MANIFEST_CACHE_SECONDS:
        return cached[1]
    lock = _restore_manifest_locks.setdefault(folder_id, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        cached = _restore_manifest_cache.get(folder_id)
        if cached and now - cached[0] < _RESTORE_MANIFEST_CACHE_SECONDS:
            return cached[1]
        drive = await asyncio.to_thread(_drive_service)
        query = f"'{folder_id}' in parents and name='manifest.json' and trashed=false"
        result = await asyncio.to_thread(lambda: drive.files().list(q=query, pageSize=1, fields='files(id)').execute())
        manifests = result.get('files', [])
        if not manifests:
            raise RuntimeError('The linked Drive folder no longer contains manifest.json.')
        fd, path = tempfile.mkstemp(prefix='mah_join_roles_', suffix='.json')
        os.close(fd)
        try:
            await asyncio.to_thread(_drive_download_file, drive, manifests[0]['id'], path)
            with open(path, 'r', encoding='utf-8') as stream:
                manifest = json.load(stream)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        if manifest.get('format') not in {'mahoraga-discord-archive-v1', 'mahoraga-discord-archive-v2'} or not isinstance(manifest.get('members'), list):
            raise RuntimeError('The linked archive does not contain a supported member-role snapshot.')
        _restore_manifest_cache[folder_id] = (time.monotonic(), manifest)
        return manifest

def _resolve_snapshot_roles(guild: discord.Guild, record: dict, bot_member: discord.Member, restore_state: dict | None=None) -> list[discord.Role]:
    """Resolve archived roles through explicit mapping, then exact-name fallback per role."""
    mapping = (restore_state or {}).get('role_mapping', {})
    source_ids = [str(x) for x in record.get('role_ids', [])]
    source_names = [str(x) for x in record.get('role_names', [])]
    resolved: dict[int, discord.Role] = {}
    if source_ids:
        for index, source_id in enumerate(source_ids):
            target_id = mapping.get(source_id)
            role = guild.get_role(int(target_id)) if target_id and str(target_id).isdigit() else None
            if role is None and index < len(source_names):
                role = discord.utils.get(guild.roles, name=source_names[index])
            if role is not None:
                resolved[role.id] = role
    else:
        for name in source_names:
            role = discord.utils.get(guild.roles, name=name)
            if role is not None:
                resolved[role.id] = role
    return [r for r in resolved.values() if not r.is_default() and (not r.managed) and r.is_assignable() and (r.position < bot_member.top_role.position)]

async def _apply_join_roles(member: discord.Member):
    """Assign configured automatic roles to every new member."""
    cfg = gcfg(member.guild.id)
    lock = _join_role_locks.setdefault((member.guild.id, member.id), asyncio.Lock())
    async with lock:
        bot_member = member.guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_roles:
            print(f'[AUTO ROLE] Cannot assign roles in guild {member.guild.id}: Manage Roles unavailable', flush=True)
            return
        bot_top = bot_member.top_role.position
        auto_roles = []
        for role_id in cfg.get('auto_role_ids', []):
            role = member.guild.get_role(int(role_id)) if str(role_id).isdigit() else None
            if role and not role.is_default() and not role.managed and role.is_assignable() and role.position < bot_top and role not in member.roles:
                auto_roles.append(role)
        if auto_roles:
            await member.add_roles(*auto_roles, reason='NEXUS configured automatic member roles')
        print(f'[AUTO ROLE] Member {member.id}: assigned {len(auto_roles)} configured role(s)', flush=True)

autorole_group = app_commands.Group(name='autorole', description='Configure roles automatically assigned to new members.', guild_only=True)

@autorole_group.command(name='add', description='Add a role to the new-member auto-role list')
@app_commands.checks.has_permissions(manage_guild=True)
async def autorole_add(interaction: discord.Interaction, role: discord.Role):
    if interaction.guild is None:
        await interaction.response.send_message('Use this command inside a server.', ephemeral=True)
        return
    if role.is_default() or role.managed or (not role.is_assignable()) or (role.position >= interaction.guild.me.top_role.position):
        await interaction.response.send_message('I cannot assign that role. Move it below the NEXUS role and choose a normal server role.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    ids = cfg.setdefault('auto_role_ids', [])
    if role.id not in [int(x) for x in ids if str(x).isdigit()]:
        ids.append(role.id)
        save_config(config)
    await interaction.response.send_message(f'{role.mention} will be assigned automatically to new members.', ephemeral=True)

@autorole_group.command(name='remove', description='Remove a role from the new-member auto-role list')
@app_commands.checks.has_permissions(manage_guild=True)
async def autorole_remove(interaction: discord.Interaction, role: discord.Role):
    if interaction.guild is None:
        await interaction.response.send_message('Use this command inside a server.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    cfg['auto_role_ids'] = [int(x) for x in cfg.get('auto_role_ids', []) if str(x).isdigit() and int(x) != role.id]
    save_config(config)
    await interaction.response.send_message(f'Removed {role.mention} from the new-member auto-role list.', ephemeral=True)

@autorole_group.command(name='list', description='Show configured new-member auto-roles')
@app_commands.checks.has_permissions(manage_guild=True)
async def autorole_list(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Use this command inside a server.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    roles = [interaction.guild.get_role(int(x)) for x in cfg.get('auto_role_ids', []) if str(x).isdigit()]
    roles = [r for r in roles if r]
    await interaction.response.send_message('**Automatic new-member roles:**\n' + ('\n'.join((r.mention for r in roles)) or 'None configured'), ephemeral=True)
roles_group.add_command(autorole_group)
restore_group = app_commands.Group(name='restore', description='Review and control a portable Mahoraga server restore')

async def _restore_load_manifest(folder_id: str) -> dict:
    folder_id = str(folder_id).strip()
    if not re.fullmatch('[A-Za-z0-9_-]{10,200}', folder_id):
        raise ValueError('Invalid Google Drive folder ID format.')
    drive = await asyncio.to_thread(_drive_service)
    query = f"'{folder_id}' in parents and name='manifest.json' and trashed=false"
    result = await asyncio.to_thread(lambda: drive.files().list(q=query, pageSize=5, fields='files(id,name)').execute())
    files_found = result.get('files', [])
    if not files_found:
        raise RuntimeError('No manifest.json was found in that Drive folder.')
    fd, path = tempfile.mkstemp(prefix='mah_restore_manifest_', suffix='.json')
    os.close(fd)
    try:
        await asyncio.to_thread(_drive_download_file, drive, files_found[0]['id'], path)
        with open(path, 'r', encoding='utf-8') as stream:
            manifest = json.load(stream)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if manifest.get('format') not in {'mahoraga-discord-archive-v1', 'mahoraga-discord-archive-v2'}:
        raise RuntimeError('The selected folder is not a supported Mahoraga archive.')
    return manifest

def _restore_bound_package(guild_id: int) -> dict:
    return gcfg(guild_id).get('restore_package') or {}

async def _restore_bridge_send(guild_id: int, *, title: str, description: str, color=None):
    """Send a concise restore/event notice to both linked control channels."""
    cfg = gcfg(guild_id)
    bridge = cfg.get('restore_bridge') or {}
    if not bridge.get('enabled'):
        return
    targets = [(guild_id, bridge.get('local_channel_id')), (int(bridge.get('partner_guild_id', 0) or 0), bridge.get('partner_channel_id'))]
    embed = discord.Embed(title=title, description=description[:3900], color=color or discord.Color.blurple(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    sent = set()
    for target_guild_id, channel_id in targets:
        try:
            key = (target_guild_id, int(channel_id or 0))
            if not key[1] or key in sent:
                continue
            sent.add(key)
            target_guild = bot.get_guild(target_guild_id)
            channel = target_guild.get_channel(key[1]) if target_guild else None
            if isinstance(channel, discord.TextChannel):
                await channel.send(embed=embed)
        except Exception as exc:
            print(f'[RESTORE BRIDGE] Notice failed: {type(exc).__name__}: {exc}', flush=True)

async def _apply_risky_restore_request(guild: discord.Guild, source_role_id: str, approve: bool, actor):
    state = gcfg(guild.id).get('restore_state') or {}
    item = (state.get('risky_role_permissions') or {}).get(str(source_role_id))
    if not item or item.get('status') != 'pending':
        return (False, 'This request is no longer pending.')
    if not approve:
        history = state.setdefault('risky_role_permission_history', [])
        history.append({'source_role_id': str(source_role_id), 'role_id': str(item.get('role_id', '')), 'role_name': item.get('role_name', 'role'), 'status': 'denied', 'decided_by': str(actor.id), 'decided_at': datetime.datetime.now(datetime.timezone.utc).isoformat()})
        state['risky_role_permission_history'] = history[-100:]
        (state.get('risky_role_permissions') or {}).pop(str(source_role_id), None)
        save_config(config)
        return (True, f"Denied risky permissions for **{item.get('role_name', 'role')}**. They remain disabled; the pending task was cleared.")
    role_id = str(item.get('role_id', ''))
    role = guild.get_role(int(role_id)) if role_id.isdigit() else None
    me = guild.me
    if not role or role.managed or (not role.is_assignable()) or (not me) or (not me.guild_permissions.manage_roles) or (role.position >= me.top_role.position):
        return (False, 'Cannot apply: role missing/managed, above Mahoraga, or Manage Roles unavailable.')
    current = discord.Permissions(role.permissions.value)
    updated = discord.Permissions(current.value | int(item.get('permissions', 0) or 0))
    try:
        await role.edit(permissions=updated, reason=f'Mahoraga risky restore approved by {actor} ({actor.id})')
    except Exception as exc:
        return (False, f'Discord rejected the change: {type(exc).__name__}: {str(exc)[:250]}')
    approved_names = list(item.get('permission_names', []))
    audit = state.setdefault('risky_role_permission_history', [])
    audit.append({'source_role_id': str(source_role_id), 'role_id': str(role.id), 'role_name': role.name, 'status': 'approved', 'decided_by': str(actor.id), 'decided_at': datetime.datetime.now(datetime.timezone.utc).isoformat()})
    del state['risky_role_permissions'][str(source_role_id)]
    state['risky_role_permission_history'] = audit[-100:]
    save_config(config)
    return (True, f"Approved risky permissions for **{role.name}**: {', '.join(approved_names) or 'permission bits'}. The completed restore task was cleared.")

class RestoreRiskApprovalView(discord.ui.View):

    def __init__(self, destination_guild_id: int, source_role_id: str):
        super().__init__(timeout=None)
        self.destination_guild_id = int(destination_guild_id)
        self.source_role_id = str(source_role_id)

    async def _decide(self, interaction: discord.Interaction, approve: bool):
        if not (interaction.user.id == BOT_CREATOR_ID or (interaction.guild and getattr(interaction.user.guild_permissions, 'manage_guild', False))):
            await interaction.response.send_message('Only the bot owner or a server manager can decide this request.', ephemeral=True)
            return
        guild = bot.get_guild(self.destination_guild_id)
        if not guild:
            await interaction.response.send_message('The destination server is unavailable to Mahoraga.', ephemeral=True)
            return
        ok, message = await _apply_risky_restore_request(guild, self.source_role_id, approve, interaction.user)
        await interaction.response.send_message(message, ephemeral=True)
        if ok:
            for child in self.children:
                child.disabled = True
            try:
                await interaction.message.edit(view=self)
            except Exception:
                pass
            await _restore_bridge_send(guild.id, title='Risky restore decision', description=message, color=discord.Color.green() if approve else discord.Color.orange())

    @discord.ui.button(label='Approve', style=discord.ButtonStyle.success, custom_id='mahoraga_restore_risk_approve')
    async def approve_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._decide(interaction, True)

    @discord.ui.button(label='Deny', style=discord.ButtonStyle.danger, custom_id='mahoraga_restore_risk_deny')
    async def deny_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._decide(interaction, False)

@app_commands.checks.has_permissions(manage_guild=True)
@restore_group.command(name='setup', description='Bind a verified backup package to this destination server')
@app_commands.describe(backup_folder_id='Google Drive folder ID shown by /backup list')
async def restore_setup(interaction: discord.Interaction, backup_folder_id: str):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('Only the bot owner can bind private backup packages.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        folder_id = backup_folder_id.strip()
        manifest = await _restore_load_manifest(folder_id)
        cfg = gcfg(interaction.guild.id)
        cfg['restore_package'] = {'folder_id': folder_id, 'source_guild_id': str(manifest.get('guild_id', '')), 'source_guild_name': manifest.get('guild_name', 'Unknown'), 'bound_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'format': manifest.get('format')}
        cfg['role_restore_source'] = {'folder_id': folder_id, 'source_guild': manifest.get('guild_name', 'Unknown'), 'member_count': len(manifest.get('members', []))}
        cfg['restore_autorestore_enabled'] = False
        cfg['restore_state'] = {'phase': 'bound', 'completed_channels': [], 'completed_messages': [], 'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
        save_config(config)
        await interaction.followup.send(f"Bound **{manifest.get('guild_name', 'source server')}** to **{interaction.guild.name}**. Package: {len(manifest.get('categories', []))} categories, {len(manifest.get('channel_structure', []))} channels, {len(manifest.get('roles', []))} roles, {len(manifest.get('members', []))} member records. Run `/restore preflight` before applying anything.", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Could not bind package: {type(exc).__name__}: {str(exc)[:700]}', ephemeral=True)

@restore_group.command(name='autorestore', description='Enable or disable automatic returning-member role restoration')
@app_commands.describe(enabled="Whether automatic restoration should run on a member's first eligible join")
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_autorestore(interaction: discord.Interaction, enabled: bool):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside a server.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    if enabled and (not (cfg.get('restore_package') or cfg.get('role_restore_source'))):
        await interaction.response.send_message('Bind a verified package with `/restore setup` first.', ephemeral=True)
        return
    cfg['restore_autorestore_enabled'] = bool(enabled)
    save_config(config)
    await interaction.response.send_message(f"Automatic returning-member restoration is now **{('enabled' if enabled else 'disabled')}**.", ephemeral=True)

@restore_group.command(name='preflight', description='Check destination, package, permissions, intents and automation gate')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_preflight(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    cfg = gcfg(interaction.guild.id)
    package = _restore_bound_package(interaction.guild.id)
    lines = [f'**Destination:** {interaction.guild.name} (`{interaction.guild.id}`)']
    bot_member = interaction.guild.me
    perms = bot_member.guild_permissions if bot_member else None
    checks = {'Package bound': bool(package.get('folder_id')), 'Manage Channels': bool(perms and perms.manage_channels), 'Manage Roles': bool(perms and perms.manage_roles), 'Manage Webhooks (historical author display)': bool(perms and perms.manage_webhooks), 'Send Messages': bool(perms and perms.send_messages), 'Attach Files': bool(perms and perms.attach_files), 'Member Intent': bool(getattr(bot.intents, 'members', False)), 'Message Content Intent': bool(getattr(bot.intents, 'message_content', False)), 'Automation gate': bool(cfg.get('restore_autorestore_enabled', False))}
    manifest = None
    if package.get('folder_id'):
        try:
            manifest = await _restore_load_manifest(package['folder_id'])
            checks['Package readable'] = True
            checks['Supported format'] = manifest.get('format') in {'mahoraga-discord-archive-v1', 'mahoraga-discord-archive-v2'}
        except Exception as exc:
            checks['Package readable'] = False
            lines.append(f'Package error: {type(exc).__name__}: {str(exc)[:250]}')
    else:
        checks['Package readable'] = False
    lines.extend(('\n' + ('✅' if ok else '❌') + f' {label}' for label, ok in checks.items()))
    if manifest:
        lines.append(f"\n**Package:** {manifest.get('guild_name', 'Unknown')} · {len(manifest.get('roles', []))} roles · {len(manifest.get('channel_structure', []))} channels · {len(manifest.get('members', []))} members")
        lines.append('**Package details:** permission overwrites are recorded for categories and supported text channels. Safe role permissions are applied during `/restore roles`; risky permissions are held for explicit approval and never enabled automatically. Forum/thread restore, reactions, deleted-message recovery, and original Discord author identity recreation remain unsupported.')
    lines.append('\nPreflight is read-only; it does not create or modify destination objects.')
    await interaction.followup.send('\n'.join(lines), ephemeral=True)

@restore_group.command(name='compare', description='Compare source package roles, channels, categories and member coverage')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_compare(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    package = _restore_bound_package(interaction.guild.id)
    if not package.get('folder_id'):
        await interaction.followup.send('No package is bound. Run `/restore setup` first.', ephemeral=True)
        return
    try:
        manifest = await _restore_load_manifest(package['folder_id'])
        dest_roles = {r.name for r in interaction.guild.roles if not r.is_default()}
        src_roles = {r.get('name') for r in manifest.get('roles', []) if r.get('name')}
        dest_categories = {c.name for c in interaction.guild.categories}
        src_categories = {c.get('name') for c in manifest.get('categories', []) if c.get('name')}
        dest_channels = {c.name for c in interaction.guild.text_channels}
        src_channels = {c.get('name') for c in manifest.get('channel_structure', []) if c.get('name')}
        member_ids = {str(m.get('user_id')) for m in manifest.get('members', [])}
        known_here = sum((1 for m in interaction.guild.members if str(m.id) in member_ids))

        def diff(src, dst):
            return (len(src & dst), sorted(src - dst)[:15], sorted(dst - src)[:15])
        role_match, role_missing, role_extra = diff(src_roles, dest_roles)
        cat_match, cat_missing, cat_extra = diff(src_categories, dest_categories)
        chan_match, chan_missing, chan_extra = diff(src_channels, dest_channels)
        lines = [f"**Comparing:** {package.get('source_guild_name', 'Source')} → {interaction.guild.name}", f'Roles: {role_match}/{len(src_roles)} name matches · missing {len(role_missing)} · destination-only {len(role_extra)}', f'Categories: {cat_match}/{len(src_categories)} name matches · missing {len(cat_missing)} · destination-only {len(cat_extra)}', f'Text channels: {chan_match}/{len(src_channels)} name matches · missing {len(chan_missing)} · destination-only {len(chan_extra)}', f'Member coverage: {known_here} of {len(member_ids)} source member IDs currently present in destination.']
        for label, missing in (('Missing roles', role_missing), ('Missing categories', cat_missing), ('Missing channels', chan_missing)):
            if missing:
                lines.append(f'{label}: ' + ', '.join(missing))
        lines.append('\nName matches are suggestions only; this comparison does not prove IDs, permissions, or relationships are identical.')
        await interaction.followup.send('\n'.join(lines), ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Comparison failed: {type(exc).__name__}: {str(exc)[:500]}', ephemeral=True)

@restore_group.command(name='preview', description='Preview the package contents and the available restore phases')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_preview(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    package = _restore_bound_package(interaction.guild.id)
    if not package.get('folder_id'):
        await interaction.followup.send('No package is bound. Run `/restore setup` first.', ephemeral=True)
        return
    try:
        manifest = await _restore_load_manifest(package['folder_id'])
        channels = manifest.get('channel_structure', [])
        categories = manifest.get('categories', [])
        roles = manifest.get('roles', [])
        messages = sum((int(c.get('message_count', 0) or 0) for c in manifest.get('channels', [])))
        lines = [f"**Restore preview: {manifest.get('guild_name', 'Unknown')} → {interaction.guild.name}**", f'Categories to reconcile: {len(categories)}', f'Text channels to reconcile: {len(channels)}', f'Roles available for reconciliation: {len(roles)}', f'Historical messages: {messages:,}', f"Member role records: {len(manifest.get('members', []))}", '\n**Available in the current archive format:** category/text-channel structure, source role definitions, safe permission-overwrite snapshots, historical-message replay, attachments, and returning-member role records.', '**Not captured:** thread/forum structures, reaction state, deleted messages, edit history, and full member profiles. Historical messages are recreated as new posts, not original Discord accounts.', 'This is a read-only preview. No destination changes have been made.']
        await interaction.followup.send('\n'.join(lines), ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Preview failed: {type(exc).__name__}: {str(exc)[:500]}', ephemeral=True)

@restore_group.command(name='status', description='Show the bound package and last saved restore checkpoint')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_status(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    package = cfg.get('restore_package') or {}
    state = cfg.get('restore_state') or {}
    if not package.get('folder_id'):
        await interaction.response.send_message('No restore package is bound to this server.', ephemeral=True)
        return
    role_progress = state.get('role_restore_progress') or {}
    role_complete = sum((1 for record in role_progress.values() if record.get('status') == 'complete'))
    role_failed = sum((1 for record in role_progress.values() if record.get('status') == 'failed'))
    role_skipped = sum((1 for record in role_progress.values() if record.get('status') == 'skipped'))
    risky_pending = sum((1 for record in (state.get('risky_role_permissions') or {}).values() if record.get('status') == 'pending'))
    await interaction.response.send_message(f"**Source:** {package.get('source_guild_name', 'Unknown')}\n**Phase:** {state.get('phase', 'bound')}\n**Checkpoint updated:** {state.get('updated_at', 'Not yet')}\n**Roles:** {role_complete} complete · {role_failed} retryable · {role_skipped} skipped\n**Risky permissions awaiting approval:** {risky_pending}\n**Channels completed:** {len(state.get('completed_channels', []))}\n**Message channel checkpoints:** {len(state.get('message_checkpoints', {}))}\n**Automation:** {('Enabled' if cfg.get('restore_autorestore_enabled') else 'Disabled')}\nRole work is checkpointed one role at a time. Message replay checkpoints are saved after each successful send, with a recent-history marker check to prevent replaying a message accepted just before a crash.", ephemeral=True)

async def _restore_reconcile_channels(guild: discord.Guild, manifest: dict) -> dict:
    """Idempotently create missing categories/text channels; never delete or overwrite."""
    cfg = gcfg(guild.id)
    state = cfg.setdefault('restore_state', {})
    mappings = state.setdefault('category_mapping', {})
    channel_mappings = state.setdefault('channel_mapping', {})
    created_categories = created_channels = reused_categories = reused_channels = 0
    bot_member = guild.me
    if bot_member is None or not bot_member.guild_permissions.manage_channels:
        raise RuntimeError('Mahoraga needs Manage Channels permission to stage the destination structure.')
    staging_overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False), bot_member: discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=True)}
    for item in sorted(manifest.get('categories', []), key=lambda x: x.get('position', 0)):
        source_id, name = (str(item.get('id')), (item.get('name') or 'restored')[:100])
        target = guild.get_channel(int(mappings[source_id])) if source_id in mappings and str(mappings[source_id]).isdigit() else None
        if not isinstance(target, discord.CategoryChannel):
            target = discord.utils.get(guild.categories, name=name)
        if target is None:
            target = await guild.create_category(name, overwrites=staging_overwrites, reason='Mahoraga staged server restore (private by default)')
            created_categories += 1
        else:
            reused_categories += 1
        mappings[source_id] = str(target.id)
    for item in sorted(manifest.get('channel_structure', []), key=lambda x: (x.get('position', 0), x.get('name', ''))):
        source_id = str(item.get('id'))
        name = re.sub('[^a-z0-9_-]', '-', (item.get('name') or 'restored-channel').lower())[:90].strip('-') or 'restored-channel'
        target = guild.get_channel(int(channel_mappings[source_id])) if source_id in channel_mappings and str(channel_mappings[source_id]).isdigit() else None
        category_id = mappings.get(str(item.get('category_id')))
        category = guild.get_channel(int(category_id)) if category_id and str(category_id).isdigit() else None
        source_type = item.get('type', 'TextChannel')
        if source_type in {'VoiceChannel', 'StageChannel'}:
            expected_types = (discord.VoiceChannel, discord.StageChannel)
            if not isinstance(target, expected_types):
                target = next((c for c in guild.channels if isinstance(c, expected_types) and c.name == name), None)
        elif not isinstance(target, (discord.TextChannel, discord.TextChannel)):
            target = discord.utils.get(guild.text_channels, name=name)
        if target is None:
            category_arg = category if isinstance(category, discord.CategoryChannel) else None
            if source_type == 'StageChannel':
                target = await guild.create_stage_channel(name, category=category_arg, overwrites=staging_overwrites, bitrate=min(int(item.get('bitrate') or 64000), guild.bitrate_limit), user_limit=int(item.get('user_limit') or 0), reason='Mahoraga staged server restore (private by default)')
            elif source_type == 'VoiceChannel':
                target = await guild.create_voice_channel(name, category=category_arg, overwrites=staging_overwrites, bitrate=min(int(item.get('bitrate') or 64000), guild.bitrate_limit), user_limit=int(item.get('user_limit') or 0), reason='Mahoraga staged server restore (private by default)')
            else:
                target = await guild.create_text_channel(name, category=category_arg, overwrites=staging_overwrites, topic=item.get('topic') or None, slowmode_delay=min(max(int(item.get('slowmode_delay', 0) or 0), 0), 21600), nsfw=bool(item.get('nsfw', False)), reason='Mahoraga staged server restore (private by default)')
            created_channels += 1
        else:
            reused_channels += 1
        channel_mappings[source_id] = str(target.id)
    state['phase'] = 'channels_reconciled'
    state['updated_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    save_config(config)
    return {'created_categories': created_categories, 'reused_categories': reused_categories, 'created_channels': created_channels, 'reused_channels': reused_channels}

@restore_group.command(name='channels', description='Create missing categories and text channels with safe staging access')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_channels(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('Only the bot owner can apply a private restore package.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    package = _restore_bound_package(interaction.guild.id)
    if not package.get('folder_id'):
        await interaction.followup.send('Bind a package with `/restore setup` first.', ephemeral=True)
        return
    try:
        cfg = gcfg(interaction.guild.id)
        phase = (cfg.get('restore_state') or {}).get('phase', 'bound')
        if phase not in {'role_permissions_applied', 'channels_reconciled', 'channel_permissions_applied', 'messages_partial', 'messages_complete'}:
            await interaction.followup.send('Restore order enforced: finish `/restore roles`, then `/restore permissions apply:true` (role permissions) before creating channels.', ephemeral=True)
            return
        manifest = await _restore_load_manifest(package['folder_id'])
        result = await _restore_reconcile_channels(interaction.guild, manifest)
        await interaction.followup.send('**Channel phase complete.**\n' + '\n'.join((f"{k.replace('_', ' ').title()}: {v}" for k, v in result.items())) + "\nNo existing channels were deleted or overwritten. New channels use Discord's default private-to-@everyone staging behavior only where the server's default permissions provide it; review channel access before opening them.", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Channel phase stopped: {type(exc).__name__}: {str(exc)[:500]}', ephemeral=True)

@restore_group.command(name='mapping', description='Inspect mappings or bind an exact source ID to a destination ID')
@app_commands.describe(object_type='Role, category, or channel', source_id='ID from the source backup', target_id='ID in this destination server')
@app_commands.choices(object_type=[app_commands.Choice(name='Role', value='role'), app_commands.Choice(name='Category', value='category'), app_commands.Choice(name='Channel', value='channel')])
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_mapping(interaction: discord.Interaction, object_type: str='channel', source_id: str | None=None, target_id: str | None=None):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside a server.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    state = cfg.setdefault('restore_state', {})
    maps = {'role': state.setdefault('role_mapping', {}), 'category': state.setdefault('category_mapping', {}), 'channel': state.setdefault('channel_mapping', {})}
    if source_id is not None or target_id is not None:
        if not is_bot_creator(interaction.user):
            await interaction.response.send_message('Only the bot owner can bind exact restore IDs.', ephemeral=True)
            return
        if not source_id or not target_id or (not source_id.isdigit()) or (not target_id.isdigit()):
            await interaction.response.send_message('Provide both numeric source_id and target_id, or omit both to inspect mappings.', ephemeral=True)
            return
        package = _restore_bound_package(interaction.guild.id)
        if not package.get('folder_id'):
            await interaction.response.send_message('Bind a package with `/restore setup` first.', ephemeral=True)
            return
        try:
            manifest = await _restore_load_manifest(package['folder_id'])
            source_collections = {'role': manifest.get('roles', []), 'category': manifest.get('categories', []), 'channel': manifest.get('channel_structure', [])}
            if not any((str(item.get('id')) == source_id for item in source_collections[object_type])):
                await interaction.response.send_message(f'Source ID `{source_id}` is not a {object_type} in the bound package.', ephemeral=True)
                return
            if object_type == 'role':
                target = interaction.guild.get_role(int(target_id))
            else:
                target = interaction.guild.get_channel(int(target_id))
                if object_type == 'category' and (not isinstance(target, discord.CategoryChannel)):
                    target = None
                if object_type == 'channel' and (not isinstance(target, (discord.TextChannel, discord.TextChannel, discord.VoiceChannel, discord.StageChannel))):
                    target = None
            if target is None:
                await interaction.response.send_message('That target ID does not resolve to the requested object type in this server.', ephemeral=True)
                return
            maps[object_type][source_id] = str(target.id)
            state['updated_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            save_config(config)
            await interaction.response.send_message(f"Bound source {object_type} `{source_id}` → destination `{target.id}` ({getattr(target, 'name', 'role')}).", ephemeral=True)
            return
        except Exception as exc:
            await interaction.response.send_message(f'Mapping bind failed: {type(exc).__name__}: {str(exc)[:350]}', ephemeral=True)
            return
    lines = ['**Saved restore mappings**']
    for kind, mapping in maps.items():
        lines.append(f'{kind.title()}s: {len(mapping)}')
        for src, dst in list(mapping.items())[:8]:
            target = interaction.guild.get_role(int(dst)) if kind == 'role' and str(dst).isdigit() else interaction.guild.get_channel(int(dst)) if str(dst).isdigit() else None
            lines.append(f"{kind.title()} `{src}` → {getattr(target, 'mention', getattr(target, 'name', 'missing destination ID ' + str(dst)))}")
    lines.append('To bind manually, provide object_type, source_id, and target_id. IDs are validated against the bound package and this destination server.')
    await interaction.response.send_message('\n'.join(lines), ephemeral=True)

@restore_group.command(name='roles', description='Restore roles one at a time; safe permissions auto, risky permissions queued')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_roles(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside a server.', ephemeral=True)
        return
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('Only the bot owner can stage private restore roles.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    package = _restore_bound_package(interaction.guild.id)
    if not package.get('folder_id'):
        await interaction.followup.send('Bind a package with `/restore setup` first.', ephemeral=True)
        return
    try:
        manifest = await _restore_load_manifest(package['folder_id'])
        cfg = gcfg(interaction.guild.id)
        state = cfg.setdefault('restore_state', {})
        mapping = state.setdefault('role_mapping', {})
        progress = state.setdefault('role_restore_progress', {})
        pending = state.setdefault('risky_role_permissions', {})
        bot_member = interaction.guild.me
        if not bot_member or not bot_member.guild_permissions.manage_roles:
            raise RuntimeError('Mahoraga lacks Manage Roles permission.')
        safe_names = {'view_channel', 'send_messages', 'read_message_history', 'attach_files', 'embed_links', 'add_reactions', 'use_external_emojis', 'use_external_stickers', 'connect', 'speak', 'stream', 'use_voice_activation', 'use_application_commands', 'create_public_threads', 'create_private_threads', 'send_messages_in_threads', 'request_to_speak', 'use_embedded_activities', 'send_polls'}
        safe_mask = 0
        for perm_name in safe_names:
            if hasattr(discord.Permissions, perm_name):
                safe_mask |= getattr(discord.Permissions, perm_name).flag
        created = reused = applied_safe = queued_risky = skipped_count = already_done = failed_count = 0
        failures = []
        role_items = sorted(manifest.get('roles', []), key=lambda x: x.get('position', 0))
        total = len(role_items)
        for index, item in enumerate(role_items, start=1):
            name = (item.get('name') or 'restored-role')[:100]
            source_id = str(item.get('id') or '')
            if not source_id:
                skipped_count += 1
                continue
            previous = progress.get(source_id) or {}
            if previous.get('status') == 'complete':
                already_done += 1
                continue
            if item.get('managed'):
                progress[source_id] = {'status': 'skipped', 'reason': 'managed source role', 'role_name': name, 'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
                skipped_count += 1
                save_config(config)
                continue
            try:
                role = None
                mapped_id = str(mapping.get(source_id, ''))
                if mapped_id.isdigit():
                    role = interaction.guild.get_role(int(mapped_id))
                if role is None:
                    role = discord.utils.get(interaction.guild.roles, name=name)
                if role is None:
                    role = await interaction.guild.create_role(name=name, permissions=discord.Permissions.none(), colour=discord.Colour(int(item.get('colour', 0) or 0)), hoist=bool(item.get('hoist')), mentionable=bool(item.get('mentionable')), reason='Mahoraga role restore; safe permissions applied separately')
                    created += 1
                else:
                    reused += 1
                mapping[source_id] = str(role.id)
                progress[source_id] = {'status': 'working', 'role_id': str(role.id), 'role_name': role.name, 'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
                save_config(config)
                if role.managed or not role.is_assignable() or role.position >= bot_member.top_role.position:
                    progress[source_id] = {'status': 'failed', 'role_id': str(role.id), 'role_name': role.name, 'error': "Role is managed, not assignable, or above Mahoraga's top role", 'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
                    failed_count += 1
                    failures.append(f'{name}: role is above Mahoraga or not editable')
                    save_config(config)
                    continue
                raw = int(item.get('permissions', 0) or 0)
                safe_value = raw & safe_mask
                current = discord.Permissions(role.permissions.value)
                updated = discord.Permissions(current.value & ~safe_mask | safe_value)
                safe_changed = updated.value != role.permissions.value
                if safe_changed:
                    await role.edit(permissions=updated, reason='Mahoraga automatic safe role permission restore')
                    applied_safe += 1
                risky_value = raw & ~safe_mask
                if risky_value:
                    risky = discord.Permissions(risky_value)
                    risky_names = [key for key, value in risky if value]
                    existing = pending.get(source_id) or {}
                    if existing.get('status') == 'approved':
                        pending.pop(source_id, None)
                    elif existing.get('status') != 'denied':
                        pending[source_id] = {'role_id': str(role.id), 'role_name': role.name, 'permissions': risky_value, 'permission_names': risky_names, 'status': 'pending'}
                        queued_risky += 1
                else:
                    pending.pop(source_id, None)
                progress[source_id] = {'status': 'complete', 'role_id': str(role.id), 'role_name': role.name, 'safe_permissions_applied': safe_changed, 'risky_status': (pending.get(source_id) or {}).get('status', 'none'), 'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
                save_config(config)
            except Exception as role_exc:
                failed_count += 1
                error_text = f'{type(role_exc).__name__}: {str(role_exc)[:220]}'
                failures.append(f'{name}: {error_text}')
                progress[source_id] = {'status': 'failed', 'role_name': name, 'error': error_text, 'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
                save_config(config)
        remaining_failed = sum((1 for record in progress.values() if record.get('status') == 'failed'))
        pending_count = sum((1 for record in pending.values() if record.get('status') == 'pending'))
        state['phase'] = 'roles_partial' if remaining_failed else 'role_permissions_applied'
        state['roles_staged_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        state['role_permissions_result'] = {'created_this_run': created, 'matched_this_run': reused, 'safe_updated_this_run': applied_safe, 'risky_pending': pending_count, 'failed_remaining': remaining_failed, 'total_source_roles': total}
        state['updated_at'] = state['roles_staged_at']
        save_config(config)
        summary = f'**Role restore pass finished — {total} source roles.**\nCreated: {created} · Matched: {reused} · Already complete: {already_done}\nSafe permission updates this pass: {applied_safe} · Risky approvals waiting: {pending_count}\nFailed/retryable roles remaining: {remaining_failed} · Skipped: {skipped_count}\nEach role is checkpointed separately. Run `/restore roles` again to retry only unfinished roles.\nNext phase: `/restore channels`.'
        if failures:
            summary += '\n\n**First failures:**\n' + '\n'.join((f'• {line}' for line in failures[:8]))
        await interaction.followup.send(summary[:1950], ephemeral=True)
        if pending_count:
            bridge = gcfg(interaction.guild.id).get('restore_bridge') or {}
            control_id = int(bridge.get('local_channel_id', 0) or 0)
            control = interaction.guild.get_channel(control_id) if control_id else None
            if isinstance(control, discord.TextChannel):
                for source_id, request in list(pending.items()):
                    if request.get('status') != 'pending':
                        continue
                    emb = discord.Embed(title='Risky role permissions need approval', description=f"**Role:** {request.get('role_name')}\n**Permission set:** {', '.join(request.get('permission_names', [])) or 'unknown'}\n**Source role ID:** `{source_id}`\n**Destination:** {interaction.guild.name}\nSafe permissions are restored; risky permissions remain OFF.", color=discord.Color.orange())
                    await control.send(embed=emb, view=RestoreRiskApprovalView(interaction.guild.id, source_id))
            await _restore_bridge_send(interaction.guild.id, title='Restore roles staged', description=f'Role-by-role pass: {created} created, {reused} matched, {applied_safe} safe permission updates, {remaining_failed} retryable failures, {pending_count} risky approvals pending.')
    except Exception as exc:
        await interaction.followup.send(f'Role staging stopped: {type(exc).__name__}: {str(exc)[:500]}', ephemeral=True)

@restore_group.command(name='permissions', description='Review or apply safe ROLE permissions (phase 2)')
@app_commands.describe(apply='Set true to apply the safe role permission allow-list; privileged permissions are excluded')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_permissions(interaction: discord.Interaction, apply: bool=False):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    if apply and (not is_bot_creator(interaction.user)):
        await interaction.response.send_message('Only the bot owner can apply archived role permissions.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    cfg = gcfg(interaction.guild.id)
    state = cfg.get('restore_state') or {}
    package = _restore_bound_package(interaction.guild.id)
    if not package.get('folder_id'):
        await interaction.followup.send('No package is bound. Run `/restore setup` first.', ephemeral=True)
        return
    if state.get('phase') not in {'roles_staged', 'role_permissions_applied', 'channels_reconciled', 'channel_permissions_applied', 'messages_partial', 'messages_complete'}:
        await interaction.followup.send('Order enforced: run `/restore roles` first. Role permissions are phase 2.', ephemeral=True)
        return
    try:
        manifest = await _restore_load_manifest(package['folder_id'])
        role_items = manifest.get('roles', [])
        if not apply:
            await interaction.followup.send(f"**Role permission review · {manifest.get('guild_name', 'Source')}**\nSource roles: {len(role_items)}\nMapped destination roles: {len(state.get('role_mapping', {}))}\n\nRun `/restore permissions apply:true` to apply only the safe role permission allow-list. Channel overwrites are a separate later phase: `/restore channel_permissions`.", ephemeral=True)
            return
        guild = interaction.guild
        bot_member = guild.me
        if not bot_member or not bot_member.guild_permissions.manage_roles:
            await interaction.followup.send('Mahoraga needs Manage Roles to apply role permissions.', ephemeral=True)
            return
        role_map = state.setdefault('role_mapping', {})
        role_map[str(manifest.get('guild_id'))] = str(guild.default_role.id)
        safe_names = {'view_channel', 'send_messages', 'read_message_history', 'attach_files', 'embed_links', 'add_reactions', 'use_external_emojis', 'use_external_stickers', 'connect', 'speak', 'stream', 'use_voice_activation', 'use_application_commands', 'create_public_threads', 'create_private_threads', 'send_messages_in_threads', 'request_to_speak', 'use_embedded_activities', 'send_polls'}
        safe_mask = 0
        for perm_name in safe_names:
            if hasattr(discord.Permissions, perm_name):
                safe_mask |= getattr(discord.Permissions, perm_name).flag
        applied = skipped = 0
        for item in role_items:
            source_id = str(item.get('id'))
            target_id = role_map.get(source_id)
            target = guild.get_role(int(target_id)) if target_id and str(target_id).isdigit() else None
            if target is None or target.managed or (not target.is_assignable()) or (target.position >= bot_member.top_role.position):
                skipped += 1
                continue
            raw = int(item.get('permissions', 0) or 0)
            safe_value = raw & safe_mask
            target_permissions = discord.Permissions(target.permissions.value)
            target_permissions.value = target_permissions.value & ~safe_mask | safe_value
            if target_permissions.value != target.permissions.value:
                await target.edit(permissions=target_permissions, reason='Mahoraga safe role permission restore; privileged bits excluded')
                applied += 1
        state['phase'] = 'role_permissions_applied'
        state['role_permissions_applied_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        state['role_permissions_result'] = {'applied': applied, 'skipped': skipped}
        save_config(config)
        await interaction.followup.send(f'**Role permission phase complete.** Updated: {applied}; skipped: {skipped}. Next: `/restore channels`.', ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Role permission restore failed: {type(exc).__name__}: {str(exc)[:500]}', ephemeral=True)

@restore_group.command(name='risk', description='Approve or deny a queued risky role-permission restore')
@app_commands.describe(source_role_id='Original role ID from the backup', approve='Approve to apply the risky permissions, or deny to leave them off')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_risk_decision(interaction: discord.Interaction, source_role_id: str, approve: bool):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('Only the bot owner can approve or deny risky restore permissions.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    state = cfg.get('restore_state') or {}
    pending = state.get('risky_role_permissions') or {}
    item = pending.get(str(source_role_id))
    if not item or item.get('status') != 'pending':
        await interaction.response.send_message('No pending risky permission request exists for that source role ID.', ephemeral=True)
        return
    if not approve:
        decision = {**item, 'source_role_id': str(source_role_id), 'status': 'denied', 'decided_by': str(interaction.user.id), 'decided_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
        history = state.setdefault('risky_role_permission_history', [])
        history.append(decision)
        del history[:-100]
        pending.pop(str(source_role_id), None)
        save_config(config)
        await interaction.response.send_message(f"Denied risky permissions for **{item.get('role_name', 'role')}**. They remain disabled; the pending task was cleared.", ephemeral=True)
        return
    guild = interaction.guild
    bot_member = guild.me
    role_id = str(item.get('role_id', ''))
    role = guild.get_role(int(role_id)) if role_id.isdigit() else None
    if not role or role.managed or (not role.is_assignable()) or (not bot_member) or (not bot_member.guild_permissions.manage_roles) or (role.position >= bot_member.top_role.position):
        await interaction.response.send_message('Cannot apply this request: the role is missing, managed, above Mahoraga, or Mahoraga lacks Manage Roles.', ephemeral=True)
        return
    risky_value = int(item.get('permissions', 0) or 0)
    current = discord.Permissions(role.permissions.value)
    updated = discord.Permissions(current.value | risky_value)
    try:
        await role.edit(permissions=updated, reason=f'Mahoraga risky restore permissions approved by {interaction.user} ({interaction.user.id})')
    except Exception as exc:
        await interaction.response.send_message(f'Discord rejected the permission update: {type(exc).__name__}: {str(exc)[:300]}', ephemeral=True)
        return
    decision = {**item, 'source_role_id': str(source_role_id), 'status': 'approved', 'decided_by': str(interaction.user.id), 'decided_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
    history = state.setdefault('risky_role_permission_history', [])
    history.append(decision)
    del history[:-100]
    pending.pop(str(source_role_id), None)
    save_config(config)
    await interaction.response.send_message(f"Approved and applied risky permissions for **{role.name}**: {', '.join(item.get('permission_names', [])) or 'permission bits'}. The pending task was cleared.", ephemeral=True)

@restore_group.command(name='channel_permissions', description='Review or apply safe CHANNEL permission overwrites (phase 4)')
@app_commands.describe(apply='Set true to apply safe category/channel permission overwrites')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_channel_permissions(interaction: discord.Interaction, apply: bool=False):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    if apply and (not is_bot_creator(interaction.user)):
        await interaction.response.send_message('Only the bot owner can apply archived channel permissions.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    cfg = gcfg(interaction.guild.id)
    state = cfg.get('restore_state') or {}
    package = _restore_bound_package(interaction.guild.id)
    if not package.get('folder_id'):
        await interaction.followup.send('No package is bound. Run `/restore setup` first.', ephemeral=True)
        return
    if state.get('phase') not in {'channels_reconciled', 'channel_permissions_applied', 'messages_partial', 'messages_complete'}:
        await interaction.followup.send('Order enforced: finish `/restore roles` → `/restore permissions apply:true` → `/restore channels` first.', ephemeral=True)
        return
    try:
        manifest = await _restore_load_manifest(package['folder_id'])
        categories = manifest.get('categories', [])
        channels = manifest.get('channel_structure', [])
        count = sum((len(x.get('permission_overwrites', [])) for x in categories + channels))
        if not apply:
            await interaction.followup.send(f'**Channel permission review**\nCategories: {len(categories)} · Channels: {len(channels)} · Overwrite entries: {count}\nRun `/restore channel_permissions apply:true` after reviewing. Only safe allow-listed permissions are applied; privileged permissions are excluded.', ephemeral=True)
            return
        guild = interaction.guild
        bot_member = guild.me
        if not bot_member or not bot_member.guild_permissions.manage_channels:
            await interaction.followup.send('Mahoraga needs Manage Channels to apply channel overwrites.', ephemeral=True)
            return
        role_map = state.setdefault('role_mapping', {})
        category_map = state.setdefault('category_mapping', {})
        channel_map = state.setdefault('channel_mapping', {})
        safe_names = {'view_channel', 'send_messages', 'read_message_history', 'attach_files', 'embed_links', 'add_reactions', 'use_external_emojis', 'use_external_stickers', 'connect', 'speak', 'stream', 'use_voice_activation', 'use_application_commands', 'create_public_threads', 'create_private_threads', 'send_messages_in_threads', 'request_to_speak', 'use_embedded_activities', 'send_polls'}
        safe_mask = 0
        for perm_name in safe_names:
            if hasattr(discord.Permissions, perm_name):
                safe_mask |= getattr(discord.Permissions, perm_name).flag
        applied = skipped = 0

        async def apply_rows(rows, target_channel):
            nonlocal applied, skipped
            if target_channel is None:
                skipped += len(rows)
                return
            for row in rows:
                target = None
                if row.get('target_type') == 'role':
                    if str(row.get('target_id')) == str(manifest.get('guild_id')):
                        target = guild.default_role
                    else:
                        mapped = role_map.get(str(row.get('target_id')))
                        target = guild.get_role(int(mapped)) if mapped and str(mapped).isdigit() else None
                elif row.get('target_type') == 'member':
                    target = guild.get_member(int(row.get('target_id'))) if str(row.get('target_id', '')).isdigit() else None
                if target is None or (isinstance(target, discord.Role) and target.managed):
                    skipped += 1
                    continue
                allow = int(row.get('allow', 0) or 0) & safe_mask
                deny = int(row.get('deny', 0) or 0) & safe_mask
                allow_perms = discord.Permissions(allow)
                deny_perms = discord.Permissions(deny)
                overwrite = target_channel.overwrites_for(target)
                for name in safe_names:
                    if hasattr(overwrite, name):
                        if getattr(allow_perms, name):
                            setattr(overwrite, name, True)
                        elif getattr(deny_perms, name):
                            setattr(overwrite, name, False)
                await target_channel.set_permissions(target, overwrite=overwrite, reason='Mahoraga safe channel permission restore')
                applied += 1
        for item in categories:
            mapped = category_map.get(str(item.get('id')))
            target = guild.get_channel(int(mapped)) if mapped and str(mapped).isdigit() else discord.utils.get(guild.categories, name=item.get('name'))
            await apply_rows(item.get('permission_overwrites', []), target)
        for item in channels:
            mapped = channel_map.get(str(item.get('id')))
            target = guild.get_channel(int(mapped)) if mapped and str(mapped).isdigit() else discord.utils.get(guild.text_channels, name=item.get('name'))
            await apply_rows(item.get('permission_overwrites', []), target)
        state['phase'] = 'channel_permissions_applied'
        state['channel_permissions_applied_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        state['channel_permissions_result'] = {'applied': applied, 'skipped': skipped}
        save_config(config)
        await interaction.followup.send(f'**Channel permission phase complete.** Overwrite entries applied: {applied}; skipped: {skipped}. Next: member and message restoration.', ephemeral=True)
        await _restore_bridge_send(interaction.guild.id, title='Channel permissions restored', description=f'{applied} overwrite entries applied; {skipped} skipped. The channel-permission phase is complete.', color=discord.Color.green())
    except Exception as exc:
        await interaction.followup.send(f'Channel permission restore failed: {type(exc).__name__}: {str(exc)[:500]}', ephemeral=True)

@restore_group.command(name='review', description='Review staged changes and outstanding safety decisions')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_review(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside a server.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    state = cfg.get('restore_state') or {}
    package = cfg.get('restore_package') or {}
    await interaction.response.send_message(f"**Restore review · {interaction.guild.name}**\nSource: {package.get('source_guild_name', 'Not bound')}\nPhase: {state.get('phase', 'not started')}\nCategory mappings: {len(state.get('category_mapping', {}))}\nChannel mappings: {len(state.get('channel_mapping', {}))}\nRole mappings: {len(state.get('role_mapping', {}))}\nEnforced order: roles (safe role permissions auto-applied; risky permissions queued for approval) → channels → channel permissions → members/history. Channel overwrites use `/restore channel_permissions`.", ephemeral=True)

@restore_group.command(name='member', description="Restore one known member's matching roles by Discord user ID")
@app_commands.describe(user_id='Discord user ID of the member in the source backup')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_member(interaction: discord.Interaction, user_id: str):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('Only the bot owner can apply historical member roles.', ephemeral=True)
        return
    if not user_id.isdigit():
        await interaction.response.send_message('Provide a numeric Discord user ID.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    package = _restore_bound_package(interaction.guild.id)
    if not package.get('folder_id'):
        await interaction.followup.send('Bind a package with `/restore setup` first.', ephemeral=True)
        return
    member = interaction.guild.get_member(int(user_id))
    if member is None:
        await interaction.followup.send('That user is not currently a member of this destination server. `/restore member` does not invite users.', ephemeral=True)
        return
    phase = (gcfg(interaction.guild.id).get('restore_state') or {}).get('phase')
    if phase not in {'channel_permissions_applied', 'messages_partial', 'messages_complete'}:
        await interaction.followup.send('Order enforced: complete roles → role permissions → channels → channel permissions before member restoration.', ephemeral=True)
        return
    try:
        manifest = await _restore_load_manifest(package['folder_id'])
        record = next((m for m in manifest.get('members', []) if str(m.get('user_id')) == user_id), None)
        if not record:
            await interaction.followup.send('That Discord ID is not present in the source member snapshot; no auto-roles are applied by this manual command.', ephemeral=True)
            return
        bot_member = interaction.guild.me
        if not bot_member or not bot_member.guild_permissions.manage_roles:
            await interaction.followup.send('Mahoraga needs Manage Roles permission.', ephemeral=True)
            return
        state = gcfg(interaction.guild.id).get('restore_state') or {}
        candidates = _resolve_snapshot_roles(interaction.guild, record, bot_member, state)
        to_add = [r for r in candidates if r not in member.roles]
        if to_add:
            await member.add_roles(*to_add, reason='Mahoraga manual restore from source member snapshot')
        await interaction.followup.send(f'Restored {len(to_add)} matching role(s) for {member.mention}. Unmatched/unsafe roles were skipped; roles are matched by exact name, not source ID.', ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Member restore failed: {type(exc).__name__}: {str(exc)[:400]}', ephemeral=True)

@restore_group.command(name='members', description='Restore matching roles for all known source members currently in this server')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_members(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('Only the bot owner can apply bulk historical member roles.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    package = _restore_bound_package(interaction.guild.id)
    if not package.get('folder_id'):
        await interaction.followup.send('Bind a package with `/restore setup` first.', ephemeral=True)
        return
    phase = (gcfg(interaction.guild.id).get('restore_state') or {}).get('phase')
    if phase not in {'channel_permissions_applied', 'messages_partial', 'messages_complete'}:
        await interaction.followup.send('Order enforced: complete roles → role permissions → channels → channel permissions before member restoration.', ephemeral=True)
        return
    try:
        manifest = await _restore_load_manifest(package['folder_id'])
        records = {str(m.get('user_id')): m for m in manifest.get('members', [])}
        try:
            await interaction.guild.chunk(cache=True)
        except Exception as chunk_exc:
            await interaction.followup.send(f'Member cache could not be fully populated ({type(chunk_exc).__name__}); continuing with currently cached members.', ephemeral=True)
        bot_member = interaction.guild.me
        if not bot_member or not bot_member.guild_permissions.manage_roles:
            await interaction.followup.send('Mahoraga needs Manage Roles permission.', ephemeral=True)
            return
        matched = added = 0
        for member in list(interaction.guild.members):
            record = records.get(str(member.id))
            if not record:
                continue
            matched += 1
            state = gcfg(interaction.guild.id).get('restore_state') or {}
            roles = [r for r in _resolve_snapshot_roles(interaction.guild, record, bot_member, state) if r not in member.roles]
            if roles:
                await member.add_roles(*roles, reason='Mahoraga bulk member role restore from source snapshot')
                added += len(roles)
        await interaction.followup.send(f'Bulk member-role pass finished. Members matched: {matched}; roles added: {added}. Members not currently present were not modified. Roles are matched by exact name.', ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Bulk member restore failed: {type(exc).__name__}: {str(exc)[:400]}', ephemeral=True)

@restore_group.command(name='resume', description='Reconcile the last staged channel phase again safely')
@app_commands.checks.has_permissions(manage_guild=True)
async def restore_resume(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Run this command inside the destination server.', ephemeral=True)
        return
    if not is_bot_creator(interaction.user):
        await interaction.response.send_message('Only the bot owner can resume private restore phases.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    package = _restore_bound_package(interaction.guild.id)
    if not package.get('folder_id'):
        await interaction.followup.send('No package is bound. Run `/restore setup` first.', ephemeral=True)
        return
    state = gcfg(interaction.guild.id).get('restore_state') or {}
    if state.get('phase') not in {'channel_permissions_applied', 'messages_partial', 'messages_complete'}:
        await interaction.followup.send('Order enforced: complete roles → role permissions → channels → channel permissions before replaying message history.', ephemeral=True)
        return
    try:
        job = {'status': 'resuming', 'guild_id': str(interaction.guild.id), 'guild_name': interaction.guild.name, 'completed_channels': 0, 'total_channels': 0, 'total_messages': 0, 'errors': []}
        _backup_jobs[interaction.guild.id] = job
        await _restore_portable_backup(interaction.guild, package['folder_id'], job)
        state = gcfg(interaction.guild.id).get('restore_state') or {}
        await interaction.followup.send(f"**Restore resume finished:** {job.get('status')}\nChannels processed this pass: {job.get('completed_channels', 0)}\nMessages recreated this pass: {job.get('total_messages', 0)}\nChannels with saved checkpoints: {len(state.get('completed_channels', []))}\nErrors: {len(job.get('errors', []))}. Re-running resumes from the last successful message checkpoint; recent-history marker checks protect against a crash between send and checkpoint.", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f'Resume stopped: {type(exc).__name__}: {str(exc)[:400]}', ephemeral=True)

def _server_admin(interaction: discord.Interaction) -> bool:
    return bool(interaction.guild and (interaction.user.id == interaction.guild.owner_id or getattr(interaction.user.guild_permissions, 'manage_guild', False) or getattr(interaction.user.guild_permissions, 'administrator', False)))

async def _server_start_backup(interaction: discord.Interaction):
    guild = interaction.guild
    if guild is None:
        await interaction.response.send_message('Use `/server` inside the server you want to save.', ephemeral=True)
        return
    if not _server_admin(interaction):
        await interaction.response.send_message('You need **Manage Server** to create a server backup.', ephemeral=True)
        return
    existing = _backup_jobs.get(guild.id)
    if existing and existing.get('status') in {'queued', 'starting', 'running', 'restoring'}:
        await interaction.response.send_message('A backup or restore is already running here. Choose **Job status** from `/server` to check it.', ephemeral=True)
        return
    job = {'status': 'queued', 'guild_id': str(guild.id), 'guild_name': guild.name, 'completed_channels': 0, 'total_channels': 0, 'total_messages': 0, 'owner_user_id': interaction.user.id}
    _backup_jobs[guild.id] = job
    await interaction.response.send_message(f"Your backup of **{guild.name}** has started. It will be saved as **{re.sub('[^A-Za-z0-9_-]+', '_', guild.name).strip('_-') or 'server'}_save**. Use `/server` → **Job status** to follow progress.", ephemeral=True)
    asyncio.create_task(_run_server_backup(guild, job), name=f'mah-server-backup-{guild.id}')

class ServerChannelLinkRequestView(discord.ui.View):

    def __init__(self, requester_guild_id: int, partner_guild_id: int, requester_user_id: int):
        super().__init__(timeout=300)
        self.requester_guild_id = int(requester_guild_id)
        self.partner_guild_id = int(partner_guild_id)
        self.requester_user_id = int(requester_user_id)
        local_guild = bot.get_guild(self.requester_guild_id)
        partner = bot.get_guild(self.partner_guild_id)
        self.local_channel_id = None
        self.partner_channel_id = None
        local_channels = [c for c in (local_guild.text_channels if local_guild else []) if not c.is_news()]
        partner_channels = [c for c in (partner.text_channels if partner else []) if not c.is_news()]
        self.add_item(_ServerChannelSelect('local', local_channels, 'Choose a channel in this server'))
        self.add_item(_ServerChannelSelect('partner', partner_channels, 'Choose the channel in the other server'))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_user_id:
            await interaction.response.send_message('Only the person who started this request can configure it.', ephemeral=True)
            return False
        if not _server_admin(interaction):
            await interaction.response.send_message('You need **Manage Server** to request a channel connection.', ephemeral=True)
            return False
        return True

    @discord.ui.button(label='Send to server owner for approval', style=discord.ButtonStyle.primary, row=2)
    async def submit(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.local_channel_id or not self.partner_channel_id:
            await interaction.response.send_message('Choose both channels first.', ephemeral=True)
            return
        local_guild = bot.get_guild(self.requester_guild_id)
        partner = bot.get_guild(self.partner_guild_id)
        local_channel = local_guild.get_channel(self.local_channel_id) if local_guild else None
        partner_channel = partner.get_channel(self.partner_channel_id) if partner else None
        if not local_guild or not partner or (not isinstance(local_channel, discord.TextChannel)) or (not isinstance(partner_channel, discord.TextChannel)):
            await interaction.response.send_message('One of those channels is no longer available. Start the request again.', ephemeral=True)
            return
        request_id = f'{local_guild.id}-{partner.id}-{local_channel.id}-{partner_channel.id}-{int(time.time())}'
        requests = config.setdefault('server_link_requests', {})
        requests[request_id] = {'requester_guild_id': str(local_guild.id), 'requester_guild_name': local_guild.name, 'requester_user_id': str(interaction.user.id), 'requester_user_name': str(interaction.user), 'requester_channel_id': str(local_channel.id), 'requester_channel_name': local_channel.name, 'partner_guild_id': str(partner.id), 'partner_guild_name': partner.name, 'partner_channel_id': str(partner_channel.id), 'partner_channel_name': partner_channel.name, 'created_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'status': 'pending'}
        save_config(config)
        owner = partner.owner
        if owner is None:
            try:
                owner = await bot.fetch_user(partner.owner_id)
            except Exception:
                owner = None
        if owner is None:
            requests.pop(request_id, None)
            save_config(config)
            await interaction.response.send_message("I couldn't contact the other server's owner. They need to be reachable by Mahoraga before this request can be approved.", ephemeral=True)
            return
        approval = ServerChannelLinkApprovalView(request_id)
        try:
            await owner.send(f'**Mahoraga channel connection request**\n**{local_guild.name}** wants to send messages from {local_channel.mention} to **{partner.name}** → {partner_channel.mention}.\n\nOnly you, as the owner of **{partner.name}**, can approve this connection. Admins cannot approve it.', view=approval)
        except Exception:
            requests.pop(request_id, None)
            save_config(config)
            await interaction.response.send_message("I couldn't DM the other server's owner. Ask them to allow DMs from server members/bots, then send the request again. Nothing was linked.", ephemeral=True)
            return
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content=f"Request sent to **{partner.name}**'s server owner. **Nothing is linked until they approve it.**", view=self)

class _ServerChannelSelect(discord.ui.Select):

    def __init__(self, which: str, channels: list[discord.TextChannel], placeholder: str):
        self.which = which
        options = [discord.SelectOption(label=f'#{c.name}'[:100], value=str(c.id), description=(c.category.name if c.category else 'No category')[:100]) for c in channels[:25]]
        if not options:
            options = [discord.SelectOption(label='No text channels available', value='0', description="Check Mahoraga's channel access")]
        super().__init__(placeholder=placeholder, min_values=1, max_values=1, options=options, row=0 if which == 'local' else 1)

    async def callback(self, interaction: discord.Interaction):
        if self.values[0] == '0':
            await interaction.response.send_message('There are no selectable text channels in that server.', ephemeral=True)
            return
        if self.which == 'local':
            self.view.local_channel_id = int(self.values[0])
        else:
            self.view.partner_channel_id = int(self.values[0])
        await interaction.response.defer(ephemeral=True)

class ServerChannelLinkApprovalView(discord.ui.View):

    def __init__(self, request_id: str):
        super().__init__(timeout=86400)
        self.request_id = request_id

    async def _decide(self, interaction: discord.Interaction, approve: bool):
        request = (config.get('server_link_requests') or {}).get(self.request_id)
        if not request or request.get('status') != 'pending':
            await interaction.response.send_message('This request is no longer pending.', ephemeral=True)
            return
        partner = bot.get_guild(int(request.get('partner_guild_id', 0)))
        if not partner or interaction.user.id != partner.owner_id:
            await interaction.response.send_message('Only the actual owner of the destination server can approve or deny this request. Server admins cannot approve it.', ephemeral=True)
            return
        if not approve:
            request['status'] = 'denied'
            request['decided_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            save_config(config)
            await interaction.response.edit_message(content='Channel connection request denied. No channels were linked.', view=None)
            return
        source = bot.get_guild(int(request['requester_guild_id']))
        source_channel = source.get_channel(int(request['requester_channel_id'])) if source else None
        target_channel = partner.get_channel(int(request['partner_channel_id']))
        if not isinstance(source_channel, discord.TextChannel) or not isinstance(target_channel, discord.TextChannel):
            await interaction.response.send_message('A selected channel no longer exists. Ask the requester to submit a new request.', ephemeral=True)
            return
        link_id = self.request_id
        timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
        source_cfg, partner_cfg = (gcfg(source.id), gcfg(partner.id))
        source_cfg.setdefault('channel_links', []).append({'link_id': link_id, 'partner_guild_id': str(partner.id), 'local_channel_id': str(source_channel.id), 'partner_channel_id': str(target_channel.id), 'approved_by': str(interaction.user.id), 'linked_at': timestamp, 'enabled': True})
        partner_cfg.setdefault('channel_links', []).append({'link_id': link_id, 'partner_guild_id': str(source.id), 'local_channel_id': str(target_channel.id), 'partner_channel_id': str(source_channel.id), 'approved_by': str(interaction.user.id), 'linked_at': timestamp, 'enabled': True})
        request['status'] = 'approved'
        request['decided_at'] = timestamp
        request['decided_by'] = str(interaction.user.id)
        save_config(config)
        await interaction.response.edit_message(content=f'Approved. Messages in **{source.name}** → {source_channel.mention} will now appear in **{partner.name}** → {target_channel.mention}. The connection is channel-only; other channels are unaffected.', view=None)
        try:
            requester = await bot.fetch_user(int(request['requester_user_id']))
            await requester.send(f"Your channel connection was approved by **{partner.name}**'s owner: {source_channel.mention} → {target_channel.mention}.")
        except Exception:
            pass

    @discord.ui.button(label='Approve connection', style=discord.ButtonStyle.success)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._decide(interaction, True)

    @discord.ui.button(label='Deny', style=discord.ButtonStyle.danger)
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._decide(interaction, False)

class ServerPartnerSelect(discord.ui.Select):

    def __init__(self, guilds: list[discord.Guild], requester_user_id: int, current_guild_id: int):
        self.requester_user_id = requester_user_id
        options = [discord.SelectOption(label=g.name[:100], value=str(g.id), description=f"Owner: {g.owner or 'Unavailable'}"[:100]) for g in guilds[:25]]
        super().__init__(placeholder='Choose the other server', min_values=1, max_values=1, options=options)
        self.current_guild_id = current_guild_id

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.requester_user_id:
            await interaction.response.send_message('Only the person who opened this menu can use it.', ephemeral=True)
            return
        partner_id = int(self.values[0])
        await interaction.response.send_message('Choose one channel in each server. The destination server owner will receive the approval request.', view=ServerChannelLinkRequestView(self.current_guild_id, partner_id, self.requester_user_id), ephemeral=True)

class ServerHubSelect(discord.ui.Select):

    def __init__(self, owner_user_id: int):
        self.owner_user_id = owner_user_id
        options = [discord.SelectOption(label='Create a server backup', value='backup', description="Save this server's channels, message history, roles and structure"), discord.SelectOption(label='Restore one of my backups', value='restore', description='Choose from saves owned by your Discord account'), discord.SelectOption(label='My backup list', value='list', description='Privately view your own saved server backups'), discord.SelectOption(label='Job status', value='status', description='Check backup or restore progress'), discord.SelectOption(label='Request a channel connection', value='connect', description='Link selected channels across servers; destination owner must approve'), discord.SelectOption(label='View channel connections', value='links', description='See the channel links configured for this server'), discord.SelectOption(label='Disconnect a channel connection', value='unlink', description='Remove a selected channel link')]
        super().__init__(placeholder='What would you like to do?', min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_user_id:
            await interaction.response.send_message('This `/server` menu belongs to someone else. Run `/server` to open your own menu.', ephemeral=True)
            return
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message('Use `/server` inside a Discord server.', ephemeral=True)
            return
        action = self.values[0]
        if action == 'backup':
            await _server_start_backup(interaction)
            return
        if action in {'restore', 'list'}:
            if action == 'restore' and (not _server_admin(interaction)):
                await interaction.response.send_message('You need **Manage Server** to restore a backup.', ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                drive = await asyncio.to_thread(_drive_service)
                folders = await _drive_user_backup_folders(drive, interaction.user.id)
                if not folders:
                    await interaction.followup.send("You don't have any saves yet. Choose **Create a server backup** first.", ephemeral=True)
                    return
                await interaction.followup.send('**Your saves only** — choose the backup you want:', view=BackupRestoreView(folders, interaction.user.id), ephemeral=True)
            except Exception as exc:
                await interaction.followup.send(f"Couldn't load your saves: {type(exc).__name__}: {str(exc)[:500]}", ephemeral=True)
            return
        if action == 'status':
            job = _backup_jobs.get(guild.id)
            if not job:
                await interaction.response.send_message('No backup or restore job has run in this server during this bot session.', ephemeral=True)
                return
            lines = [f"**Status:** {job.get('status', 'unknown')}", f"**Channels:** {job.get('completed_channels', 0)}/{job.get('total_channels', 0)}", f"**Messages processed:** {job.get('total_messages', 0):,}"]
            if job.get('current_channel'):
                lines.append(f"**Current channel:** #{job['current_channel']}")
            if job.get('error'):
                lines.append(f"**Error:** {job['error'][:700]}")
            await interaction.response.send_message('\n'.join(lines), ephemeral=True)
            return
        if action == 'connect':
            if not _server_admin(interaction):
                await interaction.response.send_message('You need **Manage Server** to request a channel connection.', ephemeral=True)
                return
            partners = [g for g in bot.guilds if g.id != guild.id]
            if not partners:
                await interaction.response.send_message('Mahoraga needs to be in the other server before it can offer that server in the connection list.', ephemeral=True)
                return
            view = discord.ui.View(timeout=300)
            view.add_item(ServerPartnerSelect(partners, interaction.user.id, guild.id))
            await interaction.response.send_message('**Choose the other server:**', view=view, ephemeral=True)
            return
        if action == 'links':
            links = gcfg(guild.id).get('channel_links') or []
            active = [x for x in links if x.get('enabled', True)]
            if not active:
                await interaction.response.send_message('No channel connections are active in this server.', ephemeral=True)
                return
            rows = []
            for item in active[:20]:
                partner = bot.get_guild(int(item.get('partner_guild_id', 0) or 0))
                local = guild.get_channel(int(item.get('local_channel_id', 0) or 0))
                remote = partner.get_channel(int(item.get('partner_channel_id', 0) or 0)) if partner else None
                rows.append(f"• {getattr(local, 'mention', 'missing channel')} → **{(partner.name if partner else 'other server')}** → {getattr(remote, 'mention', 'missing channel')}")
            await interaction.response.send_message('**Active channel connections**\n' + '\n'.join(rows), ephemeral=True)
            return
        if action == 'unlink':
            if not _server_admin(interaction):
                await interaction.response.send_message('You need **Manage Server** to disconnect a channel link.', ephemeral=True)
                return
            links = [x for x in gcfg(guild.id).get('channel_links') or [] if x.get('enabled', True)]
            if not links:
                await interaction.response.send_message('There are no active channel connections to remove.', ephemeral=True)
                return
            options = []
            for item in links[:25]:
                partner = bot.get_guild(int(item.get('partner_guild_id', 0) or 0))
                local = guild.get_channel(int(item.get('local_channel_id', 0) or 0))
                options.append(discord.SelectOption(label=f"{getattr(local, 'name', 'missing')} → {(partner.name if partner else 'other server')}"[:100], value=str(item.get('link_id'))))
            view = discord.ui.View(timeout=180)
            view.add_item(ServerUnlinkSelect(guild.id, interaction.user.id, options))
            await interaction.response.send_message('Choose the connection to remove:', view=view, ephemeral=True)
            return

class ServerUnlinkSelect(discord.ui.Select):

    def __init__(self, guild_id: int, owner_user_id: int, options: list[discord.SelectOption]):
        self.guild_id = guild_id
        self.owner_user_id = owner_user_id
        super().__init__(placeholder='Select a channel connection', min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_user_id or not _server_admin(interaction):
            await interaction.response.send_message('Only a server manager can remove this connection.', ephemeral=True)
            return
        link_id = self.values[0]
        local_cfg = gcfg(self.guild_id)
        selected = next((x for x in local_cfg.get('channel_links', []) if str(x.get('link_id')) == link_id), None)
        if not selected:
            await interaction.response.send_message('That connection is already gone.', ephemeral=True)
            return
        partner_id = int(selected.get('partner_guild_id', 0) or 0)
        partner_cfg = gcfg(partner_id)
        partner_cfg['channel_links'] = [x for x in partner_cfg.get('channel_links', []) if str(x.get('link_id')) != link_id]
        local_cfg['channel_links'] = [x for x in local_cfg.get('channel_links', []) if str(x.get('link_id')) != link_id]
        save_config(config)
        await interaction.response.send_message('Channel connection disconnected on both servers.', ephemeral=True)


async def server_hub(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message('Use this command inside a server.', ephemeral=True)
        return
    view = discord.ui.View(timeout=300)
    view.add_item(ServerHubSelect(interaction.user.id))
    await interaction.response.send_message("**Mahoraga Server Tools**\nCreate and restore your server backups, or connect selected channels with another server. Menus are private; saves are only shown to the Discord account that created them. Cross-server connections require approval from the other server's actual owner.", view=view, ephemeral=True)

@bot.listen('on_message')
async def server_channel_link_relay(message: discord.Message):
    if not message.guild or message.author.bot or message.webhook_id or getattr(message, 'application_id', None) or getattr(message, 'interaction_metadata', None) or (message.content or '').lstrip().startswith('/') or (not isinstance(message.channel, discord.TextChannel)):
        return
    for link in list(gcfg(message.guild.id).get('channel_links') or []):
        if not link.get('enabled', True) or str(link.get('local_channel_id')) != str(message.channel.id):
            continue
        partner = bot.get_guild(int(link.get('partner_guild_id', 0) or 0))
        target = partner.get_channel(int(link.get('partner_channel_id', 0) or 0)) if partner else None
        if not isinstance(target, discord.TextChannel):
            continue
        try:
            content = (message.content or '').strip()
            if len(content) > 3500:
                content = content[:3497] + '...'
            attachment_lines = [f'[{discord.utils.escape_markdown(a.filename)}]({a.url})' for a in message.attachments]
            if attachment_lines:
                content = (content + '\n\n' if content else '') + '**Attachments:**\n' + '\n'.join(attachment_lines)
            if not content and (not message.embeds) and (not message.stickers):
                continue
            embed = discord.Embed(description=content[:3900] or '*(attachment or rich content)*', color=discord.Color.blurple(), timestamp=message.created_at)
            embed.set_author(name=f'{message.author.display_name} · #{message.channel.name} · {message.guild.name}', icon_url=message.author.display_avatar.url)
            embed.add_field(name='Original message', value=f'[Jump to message]({message.jump_url})', inline=False)
            if message.embeds:
                first = message.embeds[0]
                if first.title:
                    embed.add_field(name='Embed title', value=first.title[:256], inline=False)
                if first.url:
                    embed.add_field(name='Embed link', value=first.url[:1024], inline=False)
                if first.description:
                    embed.add_field(name='Embed description', value=first.description[:1000], inline=False)
                if first.image and first.image.url:
                    embed.set_image(url=first.image.url)
            if message.stickers:
                embed.add_field(name='Stickers', value=', '.join((st.name for st in message.stickers))[:1000], inline=False)
            await target.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(f'[SERVER LINK] Relay failed {message.guild.id}/{message.channel.id}: {type(exc).__name__}: {exc}', flush=True)


# Register the grouped module roots only after their child commands have
# been attached. Keeping the roots together also makes the per-guild command
# snapshot deterministic.
for _group in (tickets_group, roles_group, moderation_group, automod_group,
               events_group, voice_group, security_group, welcome_group):
    bot.tree.add_command(_group)

# Snapshot the module's complete command tree after every command and group
# above has been registered. main.py later removes these from the global tree,
# but this independent copy remains available for per-guild publication.
_module_command_templates: list = [copy.deepcopy(command) for command in bot.tree.get_commands()]
_module_command_names = [command.name for command in _module_command_templates]
print(
    f'NEXUS module command registry: count={len(_module_command_names)} '
    f'commands={",".join(_module_command_names)}',
    flush=True,
)


def configure_module_commands(commands_to_register: list | None = None) -> None:
    """Compatibility hook; normal startup uses the import-time module snapshot."""
    global _module_command_templates
    if commands_to_register is not None:
        _module_command_templates = [copy.deepcopy(command) for command in commands_to_register]
    names = [command.name for command in _module_command_templates]
    print(f'NEXUS module command registry: count={len(names)} commands={",".join(names)}', flush=True)


async def _server_management_command_check(interaction: discord.Interaction) -> bool:
    if interaction.guild_id is None:
        return False
    enabled = gcfg(interaction.guild_id).get('enabled_modules', {}).get('server_management', False)
    if not enabled:
        raise app_commands.CheckFailure('SERVER MANAGEMENT is disabled for this server. Enable it from the NEXUS website.')
    return True


async def sync_guild_module_commands(guild: discord.Guild) -> int:
    # Clear old guild commands first. This also removes stale registrations on disable.
    started = time.monotonic()
    enabled = bool(gcfg(guild.id).get('enabled_modules', {}).get('server_management', False))
    bot.tree.clear_commands(guild=guild)
    if enabled:
        for template in _module_command_templates:
            command = copy.deepcopy(template)
            # Groups do not expose add_check(). Apply the guard recursively
            # to every leaf command so grouped slash commands are protected too.
            def add_module_check(target):
                if isinstance(target, app_commands.Group):
                    for child in target.commands:
                        add_module_check(child)
                else:
                    target.add_check(_server_management_command_check)

            add_module_check(command)
            bot.tree.add_command(command, guild=guild)
    local_count = len(bot.tree.get_commands(guild=guild))
    print(
        f'NEXUS guild command sync starting: guild={guild.id} enabled={enabled} '
        f'templates={len(_module_command_templates)} local_commands={local_count}',
        flush=True,
    )
    synced = await bot.tree.sync(guild=guild)
    elapsed = round(time.monotonic() - started, 2)
    names = [command.name for command in synced]
    print(
        f'NEXUS guild command sync complete: guild={guild.id} enabled={enabled} '
        f'published={len(synced)} elapsed_seconds={elapsed} commands={",".join(names)}',
        flush=True,
    )
    return len(synced)


async def sync_all_guild_module_commands() -> None:
    for guild in list(bot.guilds):
        try:
            await sync_guild_module_commands(guild)
        except Exception as exc:
            print(f'Guild command sync failed for {guild.id}: {type(exc).__name__}: {exc}', flush=True)


async def _api_authorized(request: web.Request) -> bool:
    if request.remote in {'127.0.0.1', '::1'}:
        return True
    expected = os.getenv('SERVER_MANAGEMENT_API_SECRET', '').strip()
    supplied = request.headers.get('X-Server-Management-Key', '')
    return bool(expected and supplied and hmac.compare_digest(expected, supplied))

async def _api_guild(request: web.Request):
    if not await _api_authorized(request):
        raise web.HTTPUnauthorized(text='Unauthorized')
    try:
        guild_id = int(request.match_info['guild_id'])
    except (KeyError, ValueError):
        raise web.HTTPBadRequest(text='Invalid guild ID')
    guild = bot.get_guild(guild_id)
    if guild is None:
        raise web.HTTPNotFound(text='Bot is not in this server')
    return guild, gcfg(guild_id)

async def api_guild_config(request: web.Request):
    guild, cfg = await _api_guild(request)
    automod = copy.deepcopy(cfg.get('automod_settings', {}))
    tickets = copy.deepcopy(cfg.get('ticket_config', {}))
    welcome_cfg = cfg.get('welcome') if isinstance(cfg.get('welcome'), dict) else {}
    return web.json_response({
        'guild': {'id': str(guild.id), 'name': guild.name},
        'modules': copy.deepcopy(cfg.get('enabled_modules', {'server_management': False})),
        'module_sync': copy.deepcopy(_module_sync_status.get(guild.id, {'state': 'idle'})),
        'automod': automod,
        'tickets': {
            **tickets,
            'enabled': tickets.get('enabled', True),
            'max_open_per_user': tickets.get('max_active_per_user', 3),
            'log_channel_id': tickets.get('transcript_channel_id') or tickets.get('log_channel_id'),
        },
        'welcome': {
            'channel_id': welcome_cfg.get('welcome_channel'),
            'message': welcome_cfg.get('message', 'Welcome {user} to {server}!'),
            'image_enabled': welcome_cfg.get('image_enabled', True)
        },
        'logs': {'channel_id': cfg.get('log_channel')},
        'blacklist_words': list(cfg.get('blacklist_words', [])),
        'channels': [
            {'id': str(ch.id), 'name': ch.name, 'type': 'text'}
            for ch in guild.text_channels
        ] + [
            {'id': str(ch.id), 'name': ch.name, 'type': 'category'}
            for ch in guild.categories
        ],
        'roles': [
            {'id': str(role.id), 'name': role.name, 'position': role.position}
            for role in guild.roles if not role.is_default() and not role.managed
        ],
        'active_tickets': sum(1 for t in cfg.get('active_tickets', {}).values() if t.get('status', 'open') == 'open')
    })

async def api_guild_resources(request: web.Request):
    guild, cfg = await _api_guild(request)
    return web.json_response({
        'channels': [
            {'id': str(ch.id), 'name': ch.name, 'type': 'text'}
            for ch in guild.text_channels
        ],
        'categories': [
            {'id': str(ch.id), 'name': ch.name}
            for ch in guild.categories
        ],
        'roles': [
            {'id': str(role.id), 'name': role.name, 'position': role.position}
            for role in guild.roles if not role.is_default() and not role.managed
        ],
        'ticket_types': list(cfg.get('ticket_config', {}).get('topics', ['General Support']))
    })

async def _finish_module_toggle(guild: discord.Guild, enabled: bool, previous: bool) -> None:
    """Publish module commands in the background so dashboard toggles return immediately."""
    try:
        count = await sync_guild_module_commands(guild)
        _module_sync_status[guild.id] = {
            'state': 'complete', 'enabled': enabled,
            'commands_synced': count, 'error': None
        }
        print(
            f'NEXUS module toggle complete: guild={guild.id} enabled={enabled} commands_synced={count}',
            flush=True,
        )
    except Exception as exc:
        print(
            f'NEXUS module toggle failed: guild={guild.id} enabled={enabled} '
            f'error={type(exc).__name__}: {exc}',
            flush=True,
        )
        gcfg(guild.id).setdefault('enabled_modules', {})['server_management'] = previous
        save_config(config)
        _module_sync_status[guild.id] = {
            'state': 'failed', 'enabled': previous,
            'commands_synced': None,
            'error': f'{type(exc).__name__}: {exc}'
        }
        try:
            await sync_guild_module_commands(guild)
        except Exception as restore_exc:
            print(
                f'NEXUS module command restore failed: guild={guild.id} '
                f'error={type(restore_exc).__name__}: {restore_exc}',
                flush=True,
            )


async def api_update_modules(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    if not isinstance(payload, dict) or set(payload) != {'server_management'}:
        raise web.HTTPBadRequest(text='Expected the server_management module setting')
    enabled = payload.get('server_management')
    if not isinstance(enabled, bool):
        raise web.HTTPBadRequest(text='server_management must be true or false')
    modules = cfg.setdefault('enabled_modules', {})
    previous = bool(modules.get('server_management', False))
    if guild.id in _module_sync_tasks and not _module_sync_tasks[guild.id].done():
        raise web.HTTPConflict(text='A SERVER MANAGEMENT command update is already in progress.')
    modules['server_management'] = enabled
    _module_sync_status[guild.id] = {
        'state': 'pending', 'enabled': enabled, 'commands_synced': None, 'error': None
    }
    save_config(config)
    print(f'NEXUS module toggle queued: guild={guild.id} enabled={enabled}', flush=True)
    task = asyncio.create_task(_finish_module_toggle(guild, enabled, previous))
    _module_sync_tasks[guild.id] = task
    return web.json_response({
        'ok': True, 'modules': copy.deepcopy(modules),
        'sync_pending': True, 'module_sync': copy.deepcopy(_module_sync_status[guild.id])
    })


async def api_update_automod(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    if not isinstance(payload, dict):
        raise web.HTTPBadRequest(text='Expected an object')
    current = cfg.setdefault('automod_settings', copy.deepcopy(default_guild_config()['automod_settings']))
    bool_fields = {'enabled', 'invite_links', 'all_links', 'spam', 'mention_spam', 'excessive_caps',
                   'emoji_spam', 'blacklist_enabled', 'notify_user', 'log_actions'}
    int_ranges = {
        'max_mentions': (1, 25), 'caps_percent': (50, 100), 'caps_min_letters': (3, 100),
        'warning_threshold': (2, 20), 'timeout_minutes': (1, 10080),
        'spam_message_limit': (3, 30), 'spam_window_seconds': (2, 60),
        'repeat_limit': (2, 10), 'repeat_window_seconds': (3, 120), 'emoji_limit': (3, 50)
    }
    allowed = bool_fields | set(int_ranges) | {'action', 'log_channel_id', 'exempt_role_ids', 'exempt_channel_ids', 'exempt_user_ids', 'blacklist_words'}
    unknown = set(payload) - allowed
    if unknown:
        raise web.HTTPBadRequest(text=f'Unsupported settings: {", ".join(sorted(unknown))}')
    for key, value in payload.items():
        if key in bool_fields:
            if not isinstance(value, bool):
                raise web.HTTPBadRequest(text=f'{key} must be true or false')
            current[key] = value
        elif key in int_ranges:
            if isinstance(value, bool) or not isinstance(value, int) or not int_ranges[key][0] <= value <= int_ranges[key][1]:
                raise web.HTTPBadRequest(text=f'{key} is outside the allowed range')
            current[key] = value
        elif key == 'action':
            if value not in {'delete', 'delete_warn', 'delete_timeout'}:
                raise web.HTTPBadRequest(text='Invalid AutoMod action')
            current[key] = value
        elif key == 'log_channel_id':
            if value in (None, ''):
                current[key] = None
            else:
                try: channel_id = int(value)
                except (TypeError, ValueError): raise web.HTTPBadRequest(text='Invalid log channel')
                channel = guild.get_channel(channel_id)
                if not isinstance(channel, discord.TextChannel):
                    raise web.HTTPBadRequest(text='Log channel must be a text channel in this server')
                current[key] = channel_id
        elif key == 'blacklist_words':
            if not isinstance(value, list) or len(value) > 200 or any(not isinstance(x, str) or len(x.strip()) > 80 for x in value):
                raise web.HTTPBadRequest(text='Blacklist must contain up to 200 phrases, each no longer than 80 characters')
            cfg['blacklist_words'] = list(dict.fromkeys(x.strip() for x in value if x.strip()))
        elif key in {'exempt_role_ids', 'exempt_channel_ids', 'exempt_user_ids'}:
            if not isinstance(value, list) or len(value) > 100:
                raise web.HTTPBadRequest(text=f'{key} must be a list with at most 100 entries')
            clean = []
            for raw in value:
                try: item_id = int(raw)
                except (TypeError, ValueError): raise web.HTTPBadRequest(text=f'Invalid ID in {key}')
                if key == 'exempt_role_ids' and not guild.get_role(item_id):
                    raise web.HTTPBadRequest(text='An exempt role does not belong to this server')
                if key == 'exempt_channel_ids' and not guild.get_channel(item_id):
                    raise web.HTTPBadRequest(text='An exempt channel does not belong to this server')
                if key == 'exempt_user_ids' and not guild.get_member(item_id):
                    raise web.HTTPBadRequest(text='An exempt member is not in this server')
                clean.append(item_id)
            current[key] = clean
    save_config(config)
    return web.json_response({'ok': True, 'automod': current})

async def api_update_tickets(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    if not isinstance(payload, dict):
        raise web.HTTPBadRequest(text='Expected an object')
    current = cfg.setdefault('ticket_config', copy.deepcopy(default_guild_config()['ticket_config']))
    allowed = {'enabled', 'panel_channel_id', 'category_id', 'staff_role_id', 'transcript_channel_id',
               'log_channel_id', 'max_active_per_user', 'max_open_per_user', 'topics', 'title', 'description'}
    unknown = set(payload) - allowed
    if unknown:
        raise web.HTTPBadRequest(text=f'Unsupported ticket settings: {", ".join(sorted(unknown))}')
    for key, value in payload.items():
        if key == 'enabled':
            if not isinstance(value, bool):
                raise web.HTTPBadRequest(text='enabled must be true or false')
            current[key] = value
        elif key in {'category_id', 'panel_channel_id', 'transcript_channel_id', 'log_channel_id'}:
            if value in (None, ''):
                current[key] = None
            else:
                try: item_id = int(value)
                except (TypeError, ValueError): raise web.HTTPBadRequest(text=f'Invalid {key}')
                resolved = guild.get_channel(item_id)
                if key == 'category_id' and not isinstance(resolved, discord.CategoryChannel):
                    raise web.HTTPBadRequest(text='Ticket category must be a category in this server')
                if key in {'panel_channel_id', 'transcript_channel_id', 'log_channel_id'} and not isinstance(resolved, discord.TextChannel):
                    raise web.HTTPBadRequest(text=f'{key} must be a text channel in this server')
                current[key] = item_id
        elif key == 'staff_role_id':
            if value in (None, ''):
                current[key] = None
                continue
            try: item_id = int(value)
            except (TypeError, ValueError): raise web.HTTPBadRequest(text='Invalid staff role')
            if not guild.get_role(item_id):
                raise web.HTTPBadRequest(text='Staff role must belong to this server')
            current[key] = item_id
        elif key in {'max_active_per_user', 'max_open_per_user'}:
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
                raise web.HTTPBadRequest(text='Ticket limit must be between 1 and 10')
            current['max_active_per_user'] = value
        elif key == 'topics':
            if not isinstance(value, list) or not 1 <= len(value) <= 25 or any(not isinstance(x, str) or not x.strip() or len(x) > 80 for x in value):
                raise web.HTTPBadRequest(text='Ticket types must be 1–25 names, each 1–80 characters')
            current[key] = [x.strip() for x in value]
        elif key in {'title', 'description'}:
            max_len = 100 if key == 'title' else 1000
            if not isinstance(value, str) or len(value) > max_len:
                raise web.HTTPBadRequest(text=f'{key} must be text up to {max_len} characters')
            current[key] = value
    # Publish or refresh the configured ticket panel when the dashboard saves it.
    panel_id = current.get('panel_channel_id')
    if current.get('enabled', True) and panel_id:
        panel_channel = guild.get_channel(int(panel_id))
        if isinstance(panel_channel, discord.TextChannel):
            panel_message = None
            message_id = current.get('panel_message_id')
            if message_id:
                try:
                    panel_message = await panel_channel.fetch_message(int(message_id))
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    panel_message = None
            panel_embed = discord.Embed(
                title=current.get('title', '🎫 Support Tickets'),
                description=current.get('description', 'Choose a support category to open a private ticket.'),
                color=discord.Color.blurple()
            )
            panel_view = TicketPanelView(current.get('topics', ['General Support']))
            if panel_message:
                await panel_message.edit(embed=panel_embed, view=panel_view)
            else:
                sent = await panel_channel.send(embed=panel_embed, view=panel_view)
                current['panel_message_id'] = sent.id
    save_config(config)
    return web.json_response({'ok': True, 'tickets': current})

async def api_update_welcome(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    channel_id = payload.get('channel_id')
    if channel_id in (None, ''):
        cfg['welcome'] = None
    else:
        try: channel_id = int(channel_id)
        except (TypeError, ValueError): raise web.HTTPBadRequest(text='Invalid welcome channel')
        if not isinstance(guild.get_channel(channel_id), discord.TextChannel):
            raise web.HTTPBadRequest(text='Welcome channel must be a text channel in this server')
        message = payload.get('message', 'Welcome {user} to {server}!')
        if not isinstance(message, str) or len(message) > 1500:
            raise web.HTTPBadRequest(text='Welcome message must be up to 1500 characters')
        current = cfg.get('welcome') if isinstance(cfg.get('welcome'), dict) else {}
        image_enabled = payload.get('image_enabled', current.get('image_enabled', True))
        if not isinstance(image_enabled, bool):
            raise web.HTTPBadRequest(text='image_enabled must be true or false')
        current.update({'welcome_channel': channel_id, 'message': message, 'image_enabled': image_enabled})
        cfg['welcome'] = current
    save_config(config)
    return web.json_response({'ok': True})

async def api_update_logs(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    channel_id = payload.get('channel_id')
    if channel_id in (None, ''):
        cfg['log_channel'] = None
        cfg['antinuke_log_id'] = None
    else:
        try: channel_id = int(channel_id)
        except (TypeError, ValueError): raise web.HTTPBadRequest(text='Invalid log channel')
        if not isinstance(guild.get_channel(channel_id), discord.TextChannel):
            raise web.HTTPBadRequest(text='Log channel must be a text channel in this server')
        cfg['log_channel'] = channel_id
        cfg['antinuke_log_id'] = channel_id
    save_config(config)
    return web.json_response({'ok': True})

async def start_internal_api():
    app = web.Application(client_max_size=1024 * 1024)
    app.router.add_get('/', lambda _: web.Response(text='Server Management online'))
    app.router.add_get('/api/guilds/{guild_id}/config', api_guild_config)
    app.router.add_get('/api/guilds/{guild_id}/resources', api_guild_resources)
    app.router.add_put('/api/guilds/{guild_id}/modules', api_update_modules)
    app.router.add_put('/api/guilds/{guild_id}/automod', api_update_automod)
    app.router.add_put('/api/guilds/{guild_id}/tickets', api_update_tickets)
    app.router.add_put('/api/guilds/{guild_id}/welcome', api_update_welcome)
    app.router.add_put('/api/guilds/{guild_id}/logs', api_update_logs)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get('SERVER_MANAGEMENT_INTERNAL_PORT', 10001))
    site = web.TCPSite(runner, '127.0.0.1', port)
    await site.start()
    print(f'NEXUS Server Management module API listening on 127.0.0.1:{port}', flush=True)

async def _main():
    if not DISCORD_TOKEN:
        raise RuntimeError('Set DISCORD_TOKEN in the bot host environment before starting Mahoraga.')
    await start_keep_alive()
    while True:
        try:
            if getattr(bot.http, '_HTTPClient__session', None) and bot.http._HTTPClient__session.closed:
                bot.http._HTTPClient__session = aiohttp.ClientSession()
            await bot.start(DISCORD_TOKEN)
            break
        except discord.errors.HTTPException as e:
            if e.status == 429:
                print('Discord shared-IP 429 rate limit hit; retrying in 120s...', flush=True)
                await asyncio.sleep(120)
            else:
                raise
if __name__ == '__main__':
    asyncio.run(_main())