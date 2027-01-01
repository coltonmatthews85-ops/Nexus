import os
import contextvars
import logging
import re
import io
import base64
import ipaddress
import socket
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
from typing import Any
from concurrent.futures import ThreadPoolExecutor
import aiohttp
from aiohttp import web
import discord
from discord import app_commands
from bot import channel_privacy, features, move_history, reaction_roles
from PIL import Image, ImageDraw, ImageFile, ImageFont, ImageOps
from discord.ext import commands, tasks
import urllib.request
import urllib.parse
if not hasattr(discord.ui, 'DynamicItem'):
    raise RuntimeError('NEXUS requires discord.py >= 2.4. Update requirements.txt and redeploy.')
FIREBASE_URL = os.environ.get('FIREBASE_URL', '').strip().rstrip('/')
FIREBASE_SERVICE_ACCOUNT_JSON = os.environ.get('FIREBASE_SERVICE_ACCOUNT_JSON', '').strip()
BOT_OWNER_IDS = {1457242725400444988}
CONFIG_FILE = 'bot_config.json'
PROTECTED_MEMBER_IDS = {int(x) for x in os.getenv('PROTECTED_MEMBER_IDS', '').split(',') if x.strip().isdigit()}
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.voice_states = True
intents.moderation = True
bot = commands.Bot(command_prefix='&', intents=intents, help_command=None, activity=discord.Activity(type=discord.ActivityType.watching, name='Server Management | /help'))

_CONFIG_FILE_LOCK = threading.RLock()
_CLOUD_SAVE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix='nexus-cloud-save')
_FIREBASE_CREDENTIALS = None
_FIREBASE_AUTH_LOCK = threading.RLock()
_FIREBASE_SCOPES = [
    'https://www.googleapis.com/auth/userinfo.email',
    'https://www.googleapis.com/auth/firebase.database',
]

def _firebase_authorization_header() -> str:
    """Return a refreshed OAuth2 bearer token for the server-side Firebase connection."""
    global _FIREBASE_CREDENTIALS
    if not FIREBASE_SERVICE_ACCOUNT_JSON:
        raise RuntimeError(
            'FIREBASE_SERVICE_ACCOUNT_JSON is missing. Add the Firebase service-account '
            'JSON as a secret in the NEXUS Render environment.'
        )
    with _FIREBASE_AUTH_LOCK:
        if _FIREBASE_CREDENTIALS is None:
            try:
                from google.oauth2 import service_account
                info = json.loads(FIREBASE_SERVICE_ACCOUNT_JSON)
                _FIREBASE_CREDENTIALS = service_account.Credentials.from_service_account_info(
                    info, scopes=_FIREBASE_SCOPES
                )
            except Exception as exc:
                raise RuntimeError('FIREBASE_SERVICE_ACCOUNT_JSON is invalid or incomplete.') from exc
        if not _FIREBASE_CREDENTIALS.valid:
            from google.auth.transport.requests import Request
            _FIREBASE_CREDENTIALS.refresh(Request())
        if not _FIREBASE_CREDENTIALS.token:
            raise RuntimeError('Firebase did not issue an OAuth access token.')
        return f'Bearer {_FIREBASE_CREDENTIALS.token}'

def _firebase_endpoint() -> str:
    if not FIREBASE_URL:
        raise RuntimeError('FIREBASE_URL is not configured.')
    if not FIREBASE_URL.startswith('https://'):
        raise RuntimeError('FIREBASE_URL must use HTTPS.')
    return f'{FIREBASE_URL}/mahoraga.json'

_CLOUD_COMMITTED_SNAPSHOT: dict | None = None
_CLOUD_SNAPSHOT_LOCK = threading.RLock()


def _firebase_changed_paths(before: Any, after: Any, prefix: str = '') -> dict:
    """Build a Firebase multi-location PATCH containing only changed leaf values."""
    changes = {}
    if isinstance(before, dict) and isinstance(after, dict):
        for key in before.keys() | after.keys():
            path = f'{prefix}/{key}' if prefix else str(key)
            if key not in after:
                changes[path] = None
            elif key not in before:
                changes[path] = after[key]
            else:
                changes.update(_firebase_changed_paths(before[key], after[key], path))
    elif before != after:
        if prefix:
            changes[prefix] = after
    return changes


# Firebase rejects . $ # [ ] / and control characters in keys. Names typed by people
# (players, techniques, loot) are used as keys, so escape them only at the cloud boundary.
_FIREBASE_UNSAFE = re.compile(r'[.$#\[\]/\x00-\x1f\x7f]')
_FIREBASE_ESCAPED = re.compile(r'~(2E|24|23|5B|5D|2F|7F|[01][0-9A-F])~')


def _firebase_keys(value, transform):
    if isinstance(value, dict):
        return {transform(str(key)): _firebase_keys(item, transform) for key, item in value.items()}
    if isinstance(value, list):
        return [_firebase_keys(item, transform) for item in value]
    return value


def _encode_key(key: str) -> str:
    return _FIREBASE_UNSAFE.sub(lambda match: f'~{ord(match.group()):02X}~', key)


def _decode_key(key: str) -> str:
    return _FIREBASE_ESCAPED.sub(lambda match: chr(int(match.group(1), 16)), key)


def _cloud_push(snapshot: dict):
    """Persist only changed Firebase paths; the worker keeps writes ordered."""
    global _CLOUD_COMMITTED_SNAPSHOT
    if not FIREBASE_URL:
        return
    last_error = None
    for attempt in range(3):
        try:
            headers = {
                'Content-Type': 'application/json',
                'Authorization': _firebase_authorization_header(),
            }
            with _CLOUD_SNAPSHOT_LOCK:
                baseline = _CLOUD_COMMITTED_SNAPSHOT
                if baseline is None:
                    method = 'PUT'
                    payload = json.dumps(_firebase_keys(snapshot, _encode_key), ensure_ascii=False, allow_nan=False).encode('utf-8')
                else:
                    changes = _firebase_changed_paths(_firebase_keys(baseline, _encode_key), _firebase_keys(snapshot, _encode_key))
                    if not changes:
                        _CLOUD_COMMITTED_SNAPSHOT = copy.deepcopy(snapshot)
                        return
                    method = 'PATCH'
                    payload = json.dumps(changes, ensure_ascii=False, allow_nan=False).encode('utf-8')
                req = urllib.request.Request(
                    _firebase_endpoint(), data=payload, method=method, headers=headers
                )
                with urllib.request.urlopen(req, timeout=20) as resp:
                    _CLOUD_COMMITTED_SNAPSHOT = copy.deepcopy(snapshot)
                    print(
                        f'Firebase cloud save confirmed. HTTP {resp.status}. '
                        f'method={method} bytes={len(payload)}',
                        flush=True,
                    )
                    return
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    print(f'Firebase cloud save failed after retries: {last_error}', flush=True)
    if last_error is not None:
        raise last_error

def _cloud_load() -> dict | None:
    """Load the cloud snapshot. A configured-but-broken cloud connection is fatal."""
    global _CLOUD_COMMITTED_SNAPSHOT
    if not FIREBASE_URL:
        return None
    headers = {'Authorization': _firebase_authorization_header()}
    req = urllib.request.Request(_firebase_endpoint(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
            if payload is None:
                _CLOUD_COMMITTED_SNAPSHOT = None
                print('Firebase database is empty; checking for a one-time local migration.', flush=True)
                return None
            if not isinstance(payload, dict):
                raise RuntimeError('Firebase config data is not a JSON object; refusing to overwrite it.')
            payload = _firebase_keys(payload, _decode_key)
            _CLOUD_COMMITTED_SNAPSHOT = copy.deepcopy(payload)
            print('Firebase cloud config loaded successfully.', flush=True)
            return payload
    except Exception as exc:
        raise RuntimeError(
            'NEXUS could not read its configured Firebase database. Startup stopped to protect '
            'saved settings. Check FIREBASE_URL, FIREBASE_SERVICE_ACCOUNT_JSON, and Firebase access.'
        ) from exc

def default_guild_config() -> dict:
    return {
        # Modules are opt-in. No module slash commands are published until enabled on the NEXUS site.
        'enabled_modules': {'server_management': False, 'echo': False, 'archives': False, 'games': False, 'community': False},
        'echo': {
            'enabled': False,
            'identity': {'display_name': 'Echo', 'avatar_url': None},
            'starters': [
                {'id': 'help', 'label': 'General help', 'phrases': ['help', 'can i get help', 'need help', 'what can you do'], 'intent': 'help', 'response': '', 'enabled': True},
                {'id': 'commands', 'label': 'Command guide', 'phrases': ['commands', 'command list', 'slash commands', 'what commands'], 'intent': 'commands', 'response': '', 'enabled': True},
                {'id': 'rules', 'label': 'Server rules', 'phrases': ['rules', 'server rules', 'guidelines'], 'intent': 'rules', 'response': '', 'enabled': True},
                {'id': 'tickets', 'label': 'Ticket help', 'phrases': ['tickets', 'ticket', 'support ticket'], 'intent': 'tickets', 'response': '', 'enabled': True},
                {'id': 'staff', 'label': 'Staff information', 'phrases': ['staff', 'moderators', 'admins', 'admin team'], 'intent': 'staff', 'response': '', 'enabled': True},
                {'id': 'links', 'label': 'Useful links', 'phrases': ['links', 'website', 'invite link', 'social links'], 'intent': 'links', 'response': '', 'enabled': True},
            ],
            'listen_channel_ids': [], 'cooldown_seconds': 5,
        },
        'server_management_identity': {'display_name': 'Server Management', 'avatar_url': None},
        'verification': {'enabled': False, 'channel_id': None, 'verified_role_id': None, 'unverified_role_id': None, 'max_attempts': 3},
        'member_role_backups': {},
        'archives': {'identity': {'display_name': 'Archives', 'avatar_url': None}, 'archive_channel_id': None, 'retention_days': 0},
        'archive_library': {'conversations': [], 'quotes': []},
        'raid_battle_reports': [],
        'custom_recipes': {}, 'custom_titles': {}, 'custom_affixes': {},
        'honeypot_channel': None, 'log_channel': None, 'logging_enabled': True, 'welcome': None, 'jail': None,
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
        'moderation_notes': {},
        'bot_created_roles': [],
        'community_config': {'suggestion_channel_id': None},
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
            # Queue the immutable snapshot; the single worker compares it with
            # the last confirmed cloud version and sends only changed paths.
            return _CLOUD_SAVE_EXECUTOR.submit(_cloud_push, snapshot)
    return None

def load_config() -> dict:
    data = _cloud_load()
    # Only use the local file when Firebase is not configured or the database is
    # genuinely empty. Authentication/network failures raise above rather than
    # silently loading stale data and later overwriting the cloud snapshot.
    if data is None:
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
        'last_raid_ts', 'raid_settings',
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
    for module in bucket.get('owner_blocked_modules') or []:
        bucket['enabled_modules'][module] = False
    return bucket
BOT_OWNER_IDS = {1457242725400444988}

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
        await send_module_interaction(interaction, f'🔒 **Channel Bot Lock:** Only {roles_txt} can use NEXUS commands in this channel.', ephemeral=True)
        return False
    command = interaction.command
    if command:
        qualified_name = str(getattr(command, 'qualified_name', command.name)).strip().lower()
        path = [part for part in qualified_name.split() if part]
        locks = cfg.get('command_locks', {})
        lock_key = next((key for key in ('/'.join(path), ' '.join(path), path[0]) if locks.get(key)), None)
        locked_roles = locks.get(lock_key, []) if lock_key else []
        if locked_roles and (not any((r.id in locked_roles for r in interaction.user.roles))):
            roles_txt = ', '.join((f'<@&{rid}>' for rid in locked_roles))
            await send_module_interaction(interaction, f'🔒 **Command Locked:** Only members with {roles_txt} can use `/{lock_key}`. This also applies to admins.', ephemeral=True)
            return False
    allowed_roles: list[int] = cfg.get('allowed_bot_roles', [])
    if allowed_roles and (not any((r.id in allowed_roles for r in interaction.user.roles))):
        await send_module_interaction(interaction, '🔒 **Access Restricted:** Only the roles listed in `/lock` → server-wide bot roles may use **NEXUS** in this server.', ephemeral=True)
        return False
    if is_admin(interaction.user):
        return True
    return True
bot.tree.interaction_check = global_bot_access_check






def staff_roles_for(guild) -> list:
    """Roles NEXUS already treats as staff: named staff roles and Ticket Helper."""
    saved = guild.get_role((gcfg(guild.id).get('ticket_config') or {}).get('staff_role_id') or 0)
    named = [r for r in guild.roles if not r.is_default() and r.permissions.moderate_members and not r.managed]
    return list(dict.fromkeys([*named, *([saved] if saved else [])]))


def setup_error_hint(error: Exception) -> str:
    if isinstance(error, discord.Forbidden):
        return 'Discord denied this action. Check Manage Channels/Manage Roles and move the bot role above the roles it must manage.'
    if isinstance(error, discord.NotFound):
        return 'A selected channel or role no longer exists. Reopen `/setup` and choose it again.'
    if isinstance(error, discord.HTTPException):
        return f'Discord API error {error.code} (HTTP {error.status}). Check bot permissions and try again.'
    return f'{type(error).__name__}: {str(error)[:180]}'


_module_webhook_cache: dict[tuple[int, int, str], discord.Webhook] = {}
_module_webhook_identity_cache: dict[tuple[int, int, str], tuple[str, str | None]] = {}
_IMAGE_DECODE_LOCK = threading.RLock()

def _normalize_webhook_avatar(data: bytes) -> bytes:
    """Normalize static images and preserve GIF animation, tolerating truncated thumbnails."""
    # Some image proxy/CDN thumbnails (including Google encrypted-tbn links) can
    # omit a few trailing bytes. Pillow rejects those by default even when the
    # image payload is otherwise recoverable. Keep this setting scoped and
    # locked so it cannot leak into unrelated image processing.
    with _IMAGE_DECODE_LOCK:
        previous_truncated_setting = ImageFile.LOAD_TRUNCATED_IMAGES
        try:
            ImageFile.LOAD_TRUNCATED_IMAGES = True
            with Image.open(io.BytesIO(data)) as source:
                output = io.BytesIO()
                animated_gif = source.format == 'GIF' and getattr(source, 'is_animated', False)
                if animated_gif:
                    frame_count = min(getattr(source, 'n_frames', 1), 120)
                    frames = []
                    durations = []
                    for frame_index in range(frame_count):
                        source.seek(frame_index)
                        frame = source.convert('RGBA')
                        # Avatar images must fill the square. ImageOps.fit also
                        # upscales small uploads instead of leaving them tiny in a
                        # 1024px transparent canvas.
                        frame = ImageOps.fit(
                            frame, (1024, 1024),
                            method=Image.Resampling.LANCZOS,
                            centering=(0.5, 0.5),
                        )
                        frames.append(frame)
                        durations.append(max(20, int(source.info.get('duration', 100) or 100)))
                    if not frames:
                        raise ValueError('The GIF contains no frames.')
                    frames[0].save(
                        output,
                        format='GIF',
                        save_all=True,
                        append_images=frames[1:],
                        duration=durations,
                        loop=int(source.info.get('loop', 0) or 0),
                        disposal=2,
                        optimize=False,
                    )
                else:
                    image = ImageOps.exif_transpose(source).convert('RGBA')
                    # Fill the avatar square and upscale small files; the old
                    # thumbnail-plus-transparent-canvas path made small images
                    # appear tiny after Discord cropped the avatar.
                    image = ImageOps.fit(
                        image, (1024, 1024),
                        method=Image.Resampling.LANCZOS,
                        centering=(0.5, 0.5),
                    )
                    image.save(output, format='PNG', optimize=False, compress_level=3)
                normalized = output.getvalue()
                if not normalized or len(normalized) > 10 * 1024 * 1024:
                    raise ValueError('The normalized image exceeds Discord avatar size limits.')
                return normalized
        except Exception as exc:
            raise RuntimeError('NEXUS could not decode that image. Use a direct, publicly accessible PNG, JPG, or GIF image link; animated GIFs are supported.') from exc
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = previous_truncated_setting


def _validate_public_image_url(url: str) -> str:
    """Reject local/private network targets before NEXUS fetches an image URL."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise RuntimeError('Use a public HTTPS image link.')
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise RuntimeError('NEXUS could not find that image host.') from exc
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise RuntimeError('That image link points to a restricted network address.')
    return url


async def _download_webhook_avatar(url: str | None, *, png_only: bool = False) -> bytes | None:
    """Import an image from a public URL, follow safe redirects, and normalize it.

    png_only is used for Echo/Kogane profile links: validate the actual file
    signature rather than requiring a .png URL suffix, so PNG proxy thumbnails
    such as encrypted-tbn links remain usable.
    """
    if not url:
        return None
    current_url = url
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout, headers={
        'User-Agent': 'NEXUS-Discord-Bot/1.0 (+image import)',
        'Accept': 'image/png,image/jpeg,image/gif,image/webp,image/*;q=0.8,*/*;q=0.5',
    }, trust_env=False) as session:
        for redirect_count in range(6):
            current_url = _validate_public_image_url(current_url)
            async with session.get(current_url, allow_redirects=False) as response:
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.headers.get('Location')
                    if not location or redirect_count >= 5:
                        raise RuntimeError('The image host redirected too many times.')
                    current_url = urllib.parse.urljoin(current_url, location)
                    continue
                if response.status != 200:
                    raise RuntimeError(f'The image link returned HTTP {response.status}.')
                data = await response.content.read(8 * 1024 * 1024 + 1)
                if not data or len(data) > 8 * 1024 * 1024:
                    raise RuntimeError('The image must be smaller than 8 MB.')
                if png_only and not data.startswith(b'\x89PNG\r\n\x1a\n'):
                    raise RuntimeError('Echo profile links must point to a PNG image. You can also upload a PNG file directly.')
                return _normalize_webhook_avatar(data)
    raise RuntimeError('NEXUS could not follow the image link.');

async def send_module_message(channel: discord.abc.Messageable, *, persona: str = 'server_management', **kwargs):
    """Send with a per-server module identity; fall back to the real bot account if webhooks fail."""
    persona_key = str(persona or 'server_management').strip().casefold()
    persona_settings = {
        'server_management': ('server_management_identity', 'Server Management'),
        'archives': ('archives', 'Archives'),
        'games': ('games', 'Games'),
    }
    if persona_key not in persona_settings:
        raise ValueError(f'Unsupported NEXUS webhook persona: {persona_key}')
    config_key, default_name = persona_settings[persona_key]
    guild = getattr(channel, 'guild', None)
    thread = channel if isinstance(channel, discord.Thread) else None
    target = channel.parent if thread else channel
    if guild is None or not isinstance(target, discord.TextChannel):
        raise RuntimeError('Branded module messages require a server text channel or thread.')

    allowed_mentions = kwargs.pop('allowed_mentions', discord.AllowedMentions.none())
    delete_after = kwargs.pop('delete_after', None)

    async def fallback_send():
        sent_message = await channel.send(**kwargs, allowed_mentions=allowed_mentions)
        if delete_after:
            asyncio.create_task(sent_message.delete(delay=float(delete_after)))
        return sent_message

    guild_config = gcfg(guild.id)
    module_config = guild_config.get(config_key, {})
    identity = module_config if persona_key == 'server_management' else module_config.get('identity', {})
    configured_name = str(identity.get('display_name') or '').strip()[:80]
    avatar_url = identity.get('avatar_url') or None
    if (not configured_name and not avatar_url) or (configured_name == default_name and not avatar_url):
        return await fallback_send()

    username = configured_name or (bot.user.name if bot.user else 'NEXUS')
    webhook_name = f'NEXUS {default_name}'
    key = (guild.id, target.id, persona_key)
    webhook = _module_webhook_cache.get(key)
    if webhook is None:
        try:
            hooks = await target.webhooks()
            webhook = discord.utils.get(hooks, name=webhook_name)
            if webhook is None:
                webhook = await target.create_webhook(name=webhook_name, reason=f'NEXUS {default_name} custom identity')
            _module_webhook_cache[key] = webhook
        except discord.HTTPException as exc:
            print(
                f'{default_name} webhook unavailable; using NEXUS identity: guild={guild.id} '
                f'channel={target.id} error={type(exc).__name__}: {exc}',
                flush=True,
            )
            return await fallback_send()

    identity_key = (username, avatar_url)
    if _module_webhook_identity_cache.get(key) != identity_key:
        try:
            if isinstance(avatar_url, str) and avatar_url.startswith('data:image/') and ';base64,' in avatar_url:
                avatar_bytes = base64.b64decode(avatar_url.split(',', 1)[1], validate=True)
            elif isinstance(avatar_url, str) and avatar_url.startswith('https://'):
                avatar_bytes = await _download_webhook_avatar(avatar_url)
            elif bot.user:
                avatar_bytes = await bot.user.display_avatar.read()
            else:
                avatar_bytes = None
        except (RuntimeError, ValueError, discord.HTTPException) as exc:
            print(
                f'{default_name} webhook avatar could not be imported: guild={guild.id} '
                f'channel={target.id} error={type(exc).__name__}: {exc}',
                flush=True,
            )
            _module_webhook_identity_cache[key] = identity_key
        else:
            try:
                webhook = await webhook.edit(
                    name=webhook_name, avatar=avatar_bytes,
                    reason=f'Update NEXUS {default_name} webhook identity',
                )
                _module_webhook_cache[key] = webhook
                _module_webhook_identity_cache[key] = identity_key
            except discord.HTTPException as exc:
                print(
                    f'{default_name} webhook identity update failed; using NEXUS identity: guild={guild.id} '
                    f'channel={target.id} error={type(exc).__name__}: {exc}',
                    flush=True,
                )
                _module_webhook_cache.pop(key, None)
                _module_webhook_identity_cache.pop(key, None)
                return await fallback_send()

    try:
        send_options = {'wait': True, 'allowed_mentions': allowed_mentions}
        if thread is not None:
            send_options['thread'] = thread
        sent_message = await webhook.send(username=username, **kwargs, **send_options)
        if delete_after:
            asyncio.create_task(sent_message.delete(delay=float(delete_after)))
        return sent_message
    except discord.HTTPException as exc:
        _module_webhook_cache.pop(key, None)
        _module_webhook_identity_cache.pop(key, None)
        print(
            f'{default_name} webhook send failed; using NEXUS identity: guild={guild.id} '
            f'channel={target.id} error={type(exc).__name__}: {exc}',
            flush=True,
        )
        return await fallback_send()


async def send_module_interaction(interaction: discord.Interaction, *args, followup: bool=False, **kwargs):
    """Route public Server Management replies through its configured persona.

    Private/ephemeral UI feedback remains an interaction response; public replies
    are webhook messages so Discord displays the module's configured name/avatar.
    """
    # discord.InteractionResponse.send_message accepts content as its first
    # positional argument. Preserve that calling convention because command
    # callbacks throughout this module pass their response text positionally.
    if args:
        if len(args) > 1 or 'content' in kwargs:
            raise TypeError('Pass response content once, either positionally or by keyword.')
        kwargs['content'] = args[0]
    ephemeral = bool(kwargs.pop('ephemeral', False))
    response_done = interaction.response.is_done()
    if ephemeral:
        if response_done or followup:
            return await interaction.followup.send(**kwargs, ephemeral=True)
        return await interaction.response.send_message(**kwargs, ephemeral=True)

    # DMs and unsupported channel types cannot use a guild webhook.
    if interaction.guild is None or interaction.channel is None:
        if response_done or followup:
            return await interaction.followup.send(**kwargs)
        return await interaction.response.send_message(**kwargs)

    identity = gcfg(interaction.guild.id).get('server_management_identity', {})
    configured_name = str(identity.get('display_name') or '').strip()
    avatar_url = identity.get('avatar_url') or None
    use_native_identity = (not configured_name and not avatar_url) or (configured_name == 'Server Management' and not avatar_url)
    if use_native_identity:
        if response_done or followup:
            return await interaction.followup.send(**kwargs)
        return await interaction.response.send_message(**kwargs)
    if not response_done:
        await interaction.response.defer(ephemeral=True)
    try:
        sent = await send_module_message(interaction.channel, **kwargs)
        # Remove the temporary ephemeral defer so the user only sees the
        # branded Mahoraga webhook message, not a lingering NEXUS placeholder.
        try:
            await interaction.delete_original_response()
        except (discord.NotFound, discord.HTTPException):
            pass
        return sent
    except (discord.Forbidden, discord.HTTPException, RuntimeError) as exc:
        print(
            f'Server Management reply delivery failed: guild={interaction.guild.id} '
            f'channel={interaction.channel_id} error={type(exc).__name__}: {exc}',
            flush=True,
        )
        message = 'Mahoraga could not publish that response. Check Manage Webhooks and channel permissions.'
        if interaction.response.is_done():
            return await interaction.followup.send(message, ephemeral=True)
        return await interaction.response.send_message(message, ephemeral=True)


@bot.tree.error
async def server_management_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    """Never leave a failed slash command without a visible acknowledgement."""
    original = error
    if isinstance(error, app_commands.CommandInvokeError) and error.original is not None:
        original = error.original
    logging.getLogger("nexus.commands").error(
        "Slash command failed: command=%s guild=%s user=%s error=%s: %s",
        getattr(interaction.command, "qualified_name", "unknown"),
        interaction.guild_id,
        interaction.user.id,
        type(original).__name__,
        original,
        exc_info=(type(original), original, original.__traceback__),
    )
    if isinstance(error, app_commands.CheckFailure):
        message = str(error) or "You do not have permission to use this command."
    elif isinstance(original, discord.Forbidden):
        message = "Discord denied that action. Check NEXUS's channel permissions and role position."
    elif isinstance(original, discord.NotFound):
        message = "A required server item could not be found. Check the dashboard configuration and try again."
    else:
        message = "That command hit an unexpected error. The error has been logged so it can be fixed."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except (discord.NotFound, discord.HTTPException):
        logging.getLogger("nexus.commands").warning(
            "Could not deliver slash-command error response: command=%s guild=%s",
            getattr(interaction.command, "qualified_name", "unknown"),
            interaction.guild_id,
        )


# Set once a detailed entry is written, so the generic command entry isn't added on top.
logged_this_task = contextvars.ContextVar('nexus_logged', default=False)


async def send_mod_log(guild: discord.Guild, title: str, description: str, color: discord.Color=discord.Color.orange(), *fields, **kwargs):
    """Send one consistently formatted moderation/audit entry to the configured log channel."""
    if not guild:
        return
    cfg = gcfg(guild.id)
    if not cfg.get('logging_enabled', True):
        return
    log_id = cfg.get('log_channel')
    log_ch = guild.get_channel(log_id) if log_id else discord.utils.get(guild.text_channels, name='mod-logs')
    if not isinstance(log_ch, discord.TextChannel):
        return
    logged_this_task.set(True)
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
        await send_module_message(log_ch, content=content, embed=embed, allowed_mentions=discord.AllowedMentions(everyone=True, roles=True, users=False) if content else discord.AllowedMentions.none())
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

def _automod_settings_for(guild_id: int) -> dict:
    """Return this server's AutoMod settings, adding defaults to older configs."""
    return gcfg(guild_id).setdefault(
        'automod_settings',
        copy.deepcopy(default_guild_config()['automod_settings'])
    )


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
            await send_module_message(message.channel, content=notice, delete_after=8, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass
    if settings.get('log_actions', True):
        log_channel_id = settings.get('log_channel_id')
        log_channel = message.guild.get_channel(log_channel_id) if log_channel_id else None
        if log_channel and isinstance(log_channel, discord.TextChannel):
            try:
                await send_module_message(log_channel, embed=discord.Embed(title='🛡️ AutoMod Action', description=f'**Member:** {message.author.mention}\n**Channel:** {message.channel.mention}\n**Reason:** {reason}', color=discord.Color.orange()))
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
            await send_module_interaction(interaction, 'Only configured ticket staff or administrators can claim tickets.', ephemeral=True)
            return
        info = gcfg(interaction.guild.id).get('active_tickets', {}).get(str(interaction.channel.id))
        if not info or info.get('status') == 'closed':
            await send_module_interaction(interaction, 'This is not an open ticket.', ephemeral=True)
            return
        if info.get('claimed_by') and info['claimed_by'] != interaction.user.id:
            await send_module_interaction(interaction, 
                f"This ticket is already claimed by <@{info['claimed_by']}>.",
                ephemeral=True
            )
            return
        info['claimed_by'] = interaction.user.id
        save_config(config)
        await send_module_interaction(interaction, '🙋 You claimed this ticket.', ephemeral=True)
        await send_mod_log(interaction.guild, 'Ticket Claimed', f'**Ticket:** {interaction.channel.mention}\n**Staff:** {interaction.user.mention}', discord.Color.blurple())

    @discord.ui.button(label='Close Ticket', style=discord.ButtonStyle.danger, emoji='🔒', custom_id='ticket_close_btn')
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild, channel = interaction.guild, interaction.channel
        cfg = gcfg(guild.id)
        info = cfg.get('active_tickets', {}).get(str(channel.id))
        if not info:
            await send_module_interaction(interaction, 'This channel is not tracked as an active ticket.', ephemeral=True)
            return
        opener_id = info.get('opener_id') or info.get('creator_id')
        if not self._is_ticket_staff(interaction) and interaction.user.id != opener_id:
            await send_module_interaction(interaction, 'Only the ticket opener or configured staff can close this ticket.', ephemeral=True)
            return
        if info.get('status') == 'closed':
            await send_module_interaction(interaction, 'This ticket is already closed.', ephemeral=True)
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
        transcript_logged = False
        if log_channel:
            embed = discord.Embed(
                title='🎫 Ticket Archived',
                description=f"**Ticket:** `#{channel.name}`\n**Topic:** {info.get('topic', 'General Support')}\n**Opened by:** <@{opener_id}>\n**Claimed by:** {('<@' + str(info.get('claimed_by')) + '>') if info.get('claimed_by') else 'Unclaimed'}\n**Closed by:** {interaction.user.mention}",
                color=discord.Color.orange()
            )
            try:
                await send_module_message(log_channel, embed=embed, file=transcript_file)
                transcript_logged = True
            except (discord.Forbidden, discord.HTTPException) as exc:
                await send_module_interaction(interaction, followup=True, content=
                    f'Ticket is closed, but the transcript could not be logged ({type(exc).__name__}). The channel was kept so the transcript is not lost.',
                    ephemeral=True
                )
        if transcript_logged:
            # Send the private confirmation before deleting the channel that owns
            # this interaction; followups sent after deletion fail with Unknown Channel.
            await send_module_interaction(
                interaction, followup=True,
                content='🔒 Transcript logged successfully. This ticket is now closing.',
                ephemeral=True,
            )
            try:
                await channel.delete(reason='Ticket transcript successfully logged; auto-delete closed ticket')
            except (discord.Forbidden, discord.HTTPException) as exc:
                # Keep the closed-ticket record if deletion fails so staff can still
                # find and manage the channel instead of leaving an orphan behind.
                save_config(config)
                if not interaction.is_expired():
                    await send_module_interaction(
                        interaction, followup=True,
                        content=f'I could not delete the ticket channel ({type(exc).__name__}). The closed ticket remains tracked.',
                        ephemeral=True,
                    )
            else:
                cfg.get('active_tickets', {}).pop(str(channel.id), None)
                save_config(config)
        else:
            await send_module_interaction(interaction, followup=True, 
                content='Ticket closed, but no transcript channel is configured or available. The channel was kept so the conversation is not lost. Set a transcript/log channel to enable automatic deletion.',
                ephemeral=True
            )

    @discord.ui.button(label='Reopen Ticket', style=discord.ButtonStyle.success, emoji='🔓', custom_id='ticket_reopen_btn')
    async def reopen_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_ticket_staff(interaction):
            await send_module_interaction(interaction, 'Only configured ticket staff or administrators can reopen tickets.', ephemeral=True)
            return
        cfg = gcfg(interaction.guild.id)
        info = cfg.get('active_tickets', {}).get(str(interaction.channel.id))
        if not info or info.get('status') != 'closed':
            await send_module_interaction(interaction, 'This ticket is not archived.', ephemeral=True)
            return
        opener_id = info.get('opener_id') or info.get('creator_id')
        opener = interaction.guild.get_member(int(opener_id)) if opener_id else None
        try:
            if opener:
                await interaction.channel.set_permissions(opener, view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
            if interaction.channel.name.startswith('closed-'):
                await interaction.channel.edit(name=interaction.channel.name[7:], reason=f"Ticket reopened by {interaction.user}")
        except (discord.Forbidden, discord.HTTPException):
            await send_module_interaction(interaction, 'I could not restore the ticket permissions. Check Manage Channels.', ephemeral=True)
            return
        info['status'] = 'open'
        info['reopened_by'] = interaction.user.id
        info['reopened_at'] = int(time.time())
        save_config(config)
        await send_module_interaction(interaction, '🔓 Ticket reopened.', ephemeral=True)
        await send_mod_log(interaction.guild, 'Ticket Reopened', f'**Ticket:** {interaction.channel.mention}\n**Staff:** {interaction.user.mention}', discord.Color.blurple())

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
            await send_module_interaction(interaction, 'Run `/ticket_setup` yourself to use this wizard!', ephemeral=True)
            return
        self.wizard.staff_role = next(iter(self.values), None)
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class TicketCategorySelect(discord.ui.ChannelSelect):

    def __init__(self, wizard: 'TicketSetupWizardView'):
        super().__init__(placeholder='🔽 Optional: Pick an existing Category (or skip to auto-create hidden one)...', channel_types=[discord.ChannelType.category], min_values=0, max_values=1, row=1)
        self.wizard = wizard

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            await send_module_interaction(interaction, 'Run `/ticket_setup` yourself!', ephemeral=True)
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
            await send_module_interaction(interaction, 'Run `/ticket_setup` yourself!', ephemeral=True)
            return
        await interaction.response.send_modal(TicketWizardTopicsModal(self))

    @discord.ui.button(label='✏️ Edit Title & Text', style=discord.ButtonStyle.secondary, row=2)
    async def edit_text_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await send_module_interaction(interaction, 'Run `/ticket_setup` yourself!', ephemeral=True)
            return
        await interaction.response.send_modal(TicketWizardEmbedModal(self))

    @discord.ui.button(label='✅ Finish & Post Panel', style=discord.ButtonStyle.success, row=2)
    async def finish_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await send_module_interaction(interaction, 'Run `/ticket_setup` yourself!', ephemeral=True)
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
        panel_message = await send_module_message(self.panel_channel, embed=embed, view=TicketPanelView(self.topics))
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
    await send_module_interaction(interaction, embed=wizard.build_embed(), view=wizard, ephemeral=True)

@tickets_group.command(name='add', description='Give a member access to the ticket you are viewing.')
async def ticket_add(interaction: discord.Interaction, member: discord.Member):
    cfg = gcfg(interaction.guild.id)
    t_info = cfg.get('active_tickets', {}).get(str(interaction.channel.id))
    staff_rid = cfg.get('ticket_config', {}).get('staff_role_id')
    is_t_staff = is_admin(interaction.user) or interaction.user.guild_permissions.manage_channels or (staff_rid and any((r.id == staff_rid for r in interaction.user.roles)))
    if not t_info or not is_t_staff:
        await send_module_interaction(interaction, 'This command can only be used inside an active ticket by **Ticket Helpers** or **Admins**.', ephemeral=True)
        return
    overwrites = dict(interaction.channel.overwrites)
    overwrites[member] = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, read_message_history=True, attach_files=True
    )
    try:
        await interaction.channel.edit(overwrites=overwrites, reason=f'Ticket access granted by {interaction.user}')
    except discord.Forbidden:
        await send_module_interaction(interaction, "⚠️ I don't have **Manage Channels** permission to grant access to this ticket.", ephemeral=True)
        return
    await send_module_interaction(interaction, f'✅ Granted {member.mention} access to this ticket — they can now view and send messages.', ephemeral=True)

@tickets_group.command(name='remove', description='Remove a member from the ticket you are viewing.')
async def ticket_remove(interaction: discord.Interaction, member: discord.Member):
    cfg = gcfg(interaction.guild.id)
    ticket = cfg.get('active_tickets', {}).get(str(interaction.channel.id))
    staff_rid = cfg.get('ticket_config', {}).get('staff_role_id')
    is_staff = is_admin(interaction.user) or interaction.user.guild_permissions.manage_channels or (staff_rid and any(role.id == int(staff_rid) for role in interaction.user.roles))
    if not ticket or not is_staff:
        return await send_module_interaction(interaction, 'Use this inside an active ticket as a ticket staff member.', ephemeral=True)
    if member.id == int(ticket.get('opener_id') or ticket.get('creator_id') or 0):
        return await send_module_interaction(interaction, 'The ticket opener cannot be removed from their own ticket.', ephemeral=True)
    try:
        await interaction.channel.set_permissions(member, overwrite=None, reason=f'Ticket access removed by {interaction.user}')
    except discord.Forbidden:
        return await send_module_interaction(interaction, 'I need Manage Channels permission to update ticket access.', ephemeral=True)
    await send_module_interaction(interaction, f'Removed {member.mention} from this ticket.', ephemeral=True)
    await send_mod_log(interaction.guild, 'Ticket Access Removed', f'**Ticket:** {interaction.channel.mention}\n**Member:** {member.mention}\n**Staff:** {interaction.user.mention}', discord.Color.orange())

@tickets_group.command(name='rename', description='Rename the ticket channel you are viewing.')
async def ticket_rename(interaction: discord.Interaction, name: app_commands.Range[str, 2, 80]):
    cfg = gcfg(interaction.guild.id)
    ticket = cfg.get('active_tickets', {}).get(str(interaction.channel.id))
    staff_rid = cfg.get('ticket_config', {}).get('staff_role_id')
    is_staff = is_admin(interaction.user) or interaction.user.guild_permissions.manage_channels or (staff_rid and any(role.id == int(staff_rid) for role in interaction.user.roles))
    if not ticket or not is_staff:
        return await send_module_interaction(interaction, 'Use this inside an active ticket as a ticket staff member.', ephemeral=True)
    clean = re.sub(r'[^a-zA-Z0-9-]+', '-', name.strip().lower()).strip('-')[:90]
    if not clean:
        return await send_module_interaction(interaction, 'Choose a name containing letters or numbers.', ephemeral=True)
    try:
        await interaction.channel.edit(name=clean, reason=f'Ticket renamed by {interaction.user}')
    except discord.Forbidden:
        return await send_module_interaction(interaction, 'I need Manage Channels permission to rename this ticket.', ephemeral=True)
    await send_module_interaction(interaction, f'Ticket renamed to **{clean}**.', ephemeral=True)
    await send_mod_log(interaction.guild, 'Ticket Renamed', f'**New channel:** {interaction.channel.mention}\n**Staff:** {interaction.user.mention}', discord.Color.blurple())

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
                    await send_module_message(channel, embed=embed, allowed_mentions=discord.AllowedMentions.none())
                except (discord.Forbidden, discord.HTTPException) as exc:
                    print(f'Scheduled event delivery failed in {guild.id}: {exc}', flush=True)
            past = cfg.setdefault('past_events', [])
            past.insert(0, event)
            del past[50:]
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
            await send_module_interaction(interaction, 'Only the voice room owner can lock this VC!', ephemeral=True)
            return
        vc = interaction.user.voice.channel
        await vc.set_permissions(interaction.guild.default_role, connect=False)
        await send_module_interaction(interaction, '🔒 Voice channel locked.', ephemeral=True)

    @discord.ui.button(label='Unlock', style=discord.ButtonStyle.secondary, emoji='🔓', custom_id='tv_unlock')
    async def unlock_vc(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_vc_owner(interaction):
            await send_module_interaction(interaction, 'Only the voice room owner can unlock this VC!', ephemeral=True)
            return
        vc = interaction.user.voice.channel
        await vc.set_permissions(interaction.guild.default_role, connect=True)
        await send_module_interaction(interaction, '🔓 Voice channel unlocked.', ephemeral=True)

    @discord.ui.button(label='Limit 2', style=discord.ButtonStyle.secondary, emoji='👥', custom_id='tv_limit_2')
    async def limit_2(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_vc_owner(interaction):
            await send_module_interaction(interaction, 'Only the voice room owner can change this limit!', ephemeral=True)
            return
        await interaction.user.voice.channel.edit(user_limit=2)
        await send_module_interaction(interaction, 'User limit set to **2**.', ephemeral=True)

    @discord.ui.button(label='Unlimited', style=discord.ButtonStyle.secondary, emoji='♾️', custom_id='tv_limit_0')
    async def limit_0(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_vc_owner(interaction):
            await send_module_interaction(interaction, 'Only the voice room owner can change this limit!', ephemeral=True)
            return
        await interaction.user.voice.channel.edit(user_limit=0)
        await send_module_interaction(interaction, 'User limit removed.', ephemeral=True)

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
            await send_module_interaction(interaction, followup=True, content='The ticket system is currently disabled by server staff.', ephemeral=True)
            return
        max_active = max(1, min(10, int(t_cfg.get('max_active_per_user', 3))))
        open_count = sum(1 for ticket in cfg.get('active_tickets', {}).values()
                         if int(ticket.get('opener_id') or ticket.get('creator_id') or 0) == interaction.user.id
                         and ticket.get('status', 'open') == 'open')
        if open_count >= max_active:
            await send_module_interaction(interaction, followup=True, content=f'You already have {open_count} open tickets (limit: {max_active}). Please continue in an existing ticket or ask staff for help.', ephemeral=True)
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
        try:
            await send_module_message(ticket_ch, content=ping_txt, embed=embed, view=TicketControlView(), allowed_mentions=discord.AllowedMentions(users=True, roles=True))
        except Exception as exc:
            cfg.get('active_tickets', {}).pop(str(ticket_ch.id), None)
            if ticket_ch.id in cfg.get('bot_created_channels', []):
                cfg['bot_created_channels'].remove(ticket_ch.id)
            save_config(config)
            try:
                await ticket_ch.delete(reason='Ticket setup message could not be delivered')
            except (discord.Forbidden, discord.HTTPException):
                pass
            await send_module_interaction(interaction, followup=True, 
                content=f'I created the ticket channel but could not post its controls ({type(exc).__name__}). I cleaned up the channel where permissions allowed. Check Manage Webhooks and the configured profile-picture URL.',
                ephemeral=True
            )
            return
        await send_module_interaction(interaction, followup=True, content=f'✅ Ticket created: {ticket_ch.mention}', ephemeral=True)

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

def menu_role_ids(message) -> set[int]:
    ids = set()
    for row in getattr(message, 'components', []) or []:
        for child in getattr(row, 'children', []):
            match = re.match(r'maho_role(?:_one)?:(\d+)', getattr(child, 'custom_id', '') or '')
            if match:
                ids.add(int(match[1]))
    return ids


class DynamicRoleButton(discord.ui.DynamicItem[discord.ui.Button], template='maho_role(?P<one>_one)?:(?P<role_id>\\d+)(?::(?P<req_id>\\d+))?'):

    def __init__(self, role_id: int, label: str='Toggle Role', emoji: str | None=None, style: discord.ButtonStyle=discord.ButtonStyle.secondary, req_role_id: int | None=None, only_one: bool=False):
        kind = 'maho_role_one' if only_one else 'maho_role'
        cid = f'{kind}:{role_id}:{req_role_id}' if req_role_id else f'{kind}:{role_id}'
        self.only_one = only_one
        super().__init__(discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=cid))
        self.role_id = role_id
        self.req_role_id = req_role_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        req_raw = match.groupdict().get('req_id')
        return cls(role_id=int(match['role_id']), label=item.label or 'Toggle Role', emoji=item.emoji, style=item.style, req_role_id=int(req_raw) if req_raw else None,
                   only_one=bool(match['one']))

    async def callback(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member):
            return
        if self.req_role_id and (not any((r.id == self.req_role_id for r in interaction.user.roles))) and (not is_admin(interaction.user)):
            await send_module_interaction(interaction, f'🔒 You must have the <@&{self.req_role_id}> role to claim this!', ephemeral=True)
            return
        role = interaction.guild.get_role(self.role_id)
        if not role:
            await send_module_interaction(interaction, 'That role no longer exists.', ephemeral=True)
            return
        try:
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role, reason='Self-Role toggle')
                await send_module_interaction(interaction, f'➖ Removed {role.mention}.', ephemeral=True)
            elif reaction_roles.is_risky(role):
                await send_module_interaction(interaction, 'That role now has staff permissions, so it can no longer be self-assigned.', ephemeral=True)
            else:
                if self.only_one:
                    others = menu_role_ids(interaction.message) - {role.id}
                    held = [r for r in interaction.user.roles if r.id in others]
                    if held:
                        await interaction.user.remove_roles(*held, reason='Self-Role: one choice menu')
                await interaction.user.add_roles(role, reason='Self-Role toggle')
                await send_module_interaction(interaction, f'➕ Added {role.mention}.', ephemeral=True)
        except discord.Forbidden:
            await send_module_interaction(interaction, '⚠️ Drag **NEXUS** higher in **Server Settings → Roles** to assign this role!', ephemeral=True)

async def _health_check(request):
    return web.Response(text='NEXUS Bot is running!')

@bot.event
async def setup_hook():
    """Prepare persistent UI and schedulers without letting one optional feature
    prevent the Discord client from logging in and serving every other command.
    """
    print(f"NEXUS startup: discord.py={getattr(discord, '__version__', 'unknown')} python={__import__('sys').version.split()[0]} registered_commands={len(bot.tree.get_commands())}", flush=True)
    all_topics = []
    for g_data in config.get('guilds', {}).values():
        if not isinstance(g_data, dict):
            continue
        for topic in g_data.get('ticket_config', {}).get('topics', []):
            if topic not in all_topics:
                all_topics.append(topic)
    for view_factory in (TempVoiceControlView, TicketControlView, VerificationPanelView):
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

settings_group = app_commands.Group(name='settings', description='Configure the server and control command access.', guild_only=True)

@settings_group.command(name='status', description='View the server access settings currently in effect.')
@admin_or_owner_check()
async def settings_status(interaction: discord.Interaction):
    cfg = gcfg(interaction.guild.id)
    allowed = cfg.get('allowed_bot_roles', [])
    locks = cfg.get('command_locks', {})
    channels = cfg.get('channel_locks', {})
    embed = discord.Embed(title='NEXUS Access Settings', color=discord.Color.blurple())
    embed.add_field(name='Server-wide roles', value=', '.join(f'<@&{rid}>' for rid in allowed) if allowed else 'No server-wide role restriction', inline=False)
    embed.add_field(name='Command locks', value=str(sum(1 for value in locks.values() if value))+' active', inline=True)
    embed.add_field(name='Channel locks', value=str(sum(1 for value in channels.values() if value))+' active', inline=True)
    embed.set_footer(text='Change server-wide access on the NEXUS website. Use /settings lock for a specific command or channel.')
    await send_module_interaction(interaction, embed=embed, ephemeral=True)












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


@settings_group.command(name='lock', description='Manage command, channel, and role access locks.')
@app_commands.choices(action=[app_commands.Choice(name='Lock Command to Role', value='command_add'), app_commands.Choice(name='Remove Role from Command Lock', value='command_remove'), app_commands.Choice(name='Unlock Command', value='command_clear'), app_commands.Choice(name='List Command Locks', value='command_list'), app_commands.Choice(name='Allow Role to Use Bot Server-Wide', value='bot_add'), app_commands.Choice(name='Remove Server-Wide Bot Role', value='bot_remove'), app_commands.Choice(name='Clear Server-Wide Bot Lock', value='bot_clear'), app_commands.Choice(name='List Server-Wide Bot Roles', value='bot_list'), app_commands.Choice(name='Lock Channel to Roles', value='channel_set'), app_commands.Choice(name='Remove Role from Channel Lock', value='channel_remove'), app_commands.Choice(name='Unlock Channel', value='channel_clear'), app_commands.Choice(name='List Channel Locks', value='channel_list')])
@app_commands.autocomplete(command=_command_name_autocomplete)
@app_commands.describe(action='Choose which access rule to manage.', command='Slash command to lock (for command actions).', channel='Channel where only selected roles may use NEXUS (for channel actions).', role='Role to allow for the selected lock.')
async def lock_command(interaction: discord.Interaction, action: app_commands.Choice[str], command: str | None=None, channel: discord.abc.GuildChannel | None=None, role: discord.Role | None=None):
    if not is_server_owner_or_creator(interaction):
        await send_module_interaction(interaction, '🔒 Only the **Server Owner** or **Bot Creator** can manage `/lock`!', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    command_locks: dict[str, list[int]] = cfg.setdefault('command_locks', {})
    channel_locks: dict[str, list[int]] = cfg.setdefault('channel_locks', {})
    bot_roles: list[int] = cfg.setdefault('allowed_bot_roles', [])
    mode = action.value
    if mode == 'command_list':
        active = {k: v for k, v in command_locks.items() if v}
        lines = [f"• `/{name.replace('/', ' ')}` → {', '.join((f'<@&{rid}>' for rid in ids))}" for name, ids in active.items()]
        await send_module_interaction(interaction, embed=discord.Embed(title='🔒 Command Role Locks', description='\n'.join(lines) if lines else 'No command locks are active.', color=discord.Color.red()), ephemeral=True)
        return
    if mode == 'bot_list':
        await send_module_interaction(interaction, '🔒 **Server-wide allowed roles:** ' + (', '.join((f'<@&{rid}>' for rid in bot_roles)) if bot_roles else 'No global role restriction is active.'), ephemeral=True)
        return
    if mode == 'channel_list':
        lines = [f"• <#{cid}> → {', '.join((f'<@&{rid}>' for rid in ids))}" for cid, ids in channel_locks.items() if ids]
        await send_module_interaction(interaction, embed=discord.Embed(title='🔒 Channel Bot Locks', description='\n'.join(lines) if lines else 'No channel locks are active.', color=discord.Color.red()), ephemeral=True)
        return
    if mode.startswith('command_'):
        if not command:
            await send_module_interaction(interaction, 'Choose a slash command in the **command** field.', ephemeral=True)
            return
        key = '/'.join(command.strip().lstrip('/').lower().split())
        if mode == 'command_clear':
            command_locks.pop(key, None)
            save_config(config)
            await send_module_interaction(interaction, f'🔓 Removed the role lock from `/{key.replace("/", " ")}`.', ephemeral=True)
            return
        if not role:
            await send_module_interaction(interaction, 'Select a role for this command lock.', ephemeral=True)
            return
        ids = command_locks.setdefault(key, [])
        if mode == 'command_add':
            if role.id not in ids:
                ids.append(role.id)
            message = f'🔒 `/{key.replace("/", " ")}` now requires {role.mention}. This command lock applies even to admins.'
        else:
            if role.id in ids:
                ids.remove(role.id)
            if not ids:
                command_locks.pop(key, None)
            message = f'Removed {role.mention} from the `/{key.replace("/", " ")}` lock.'
        save_config(config)
        await send_module_interaction(interaction, message, ephemeral=True)
        return
    if mode.startswith('bot_'):
        if mode == 'bot_clear':
            cfg['allowed_bot_roles'] = []
            save_config(config)
            await send_module_interaction(interaction, '🔓 Server-wide bot role restriction cleared.', ephemeral=True)
            return
        if not role:
            await send_module_interaction(interaction, 'Select a role for the server-wide bot access rule.', ephemeral=True)
            return
        if mode == 'bot_add':
            if role.id not in bot_roles:
                bot_roles.append(role.id)
            message = f'🔒 {role.mention} can now use NEXUS server-wide.'
        else:
            if role.id in bot_roles:
                bot_roles.remove(role.id)
            message = f'Removed {role.mention} from the server-wide bot allowlist.'
        save_config(config)
        await send_module_interaction(interaction, message, ephemeral=True)
        return
    if mode.startswith('channel_'):
        if not channel:
            await send_module_interaction(interaction, 'Select a channel for this channel lock.', ephemeral=True)
            return
        cid = str(channel.id)
        if mode == 'channel_clear':
            channel_locks.pop(cid, None)
            save_config(config)
            await send_module_interaction(interaction, f'🔓 NEXUS channel lock removed from {channel.mention}.', ephemeral=True)
            return
        if not role:
            await send_module_interaction(interaction, 'Select a role allowed to use NEXUS in this channel.', ephemeral=True)
            return
        ids = channel_locks.setdefault(cid, [])
        if mode == 'channel_set':
            if role.id not in ids:
                ids.append(role.id)
            message = f"🔒 Only {', '.join((f'<@&{rid}>' for rid in ids))} can use NEXUS commands in {channel.mention}."
        else:
            if role.id in ids:
                ids.remove(role.id)
            if not ids:
                channel_locks.pop(cid, None)
            message = f'Removed {role.mention} from the NEXUS access lock in {channel.mention}.'
        save_config(config)
        await send_module_interaction(interaction, message, ephemeral=True)
        return

@app_commands.choices(action=[app_commands.Choice(name='Give role', value='add'), app_commands.Choice(name='Remove role', value='remove')])
@app_commands.checks.has_permissions(manage_roles=True)
async def roles_manage(interaction: discord.Interaction, action: app_commands.Choice[str], member: discord.Member, role: discord.Role, reason: str=''):
    if role.is_default() or role.managed:
        return await send_module_interaction(interaction, 'That role cannot be assigned manually.', ephemeral=True)
    if role >= interaction.guild.me.top_role:
        return await send_module_interaction(interaction, 'Move the NEXUS role above the selected role first.', ephemeral=True)
    if interaction.user.id != interaction.guild.owner_id and role >= interaction.user.top_role:
        return await send_module_interaction(interaction, 'You cannot manage a role at or above your highest role.', ephemeral=True)
    if member.id == interaction.guild.owner_id or (interaction.user.id != interaction.guild.owner_id and member.top_role >= interaction.user.top_role):
        return await send_module_interaction(interaction, 'You cannot manage roles for that member because of role hierarchy.', ephemeral=True)
    try:
        if action.value == 'add':
            if role in member.roles:
                return await send_module_interaction(interaction, f'{member.mention} already has {role.mention}.', ephemeral=True)
            await member.add_roles(role, reason=(reason or f'Role granted by {interaction.user}')[:450])
            result = f'Added {role.mention} to {member.mention}.'
        else:
            if role not in member.roles:
                return await send_module_interaction(interaction, f'{member.mention} does not have {role.mention}.', ephemeral=True)
            await member.remove_roles(role, reason=(reason or f'Role removed by {interaction.user}')[:450])
            result = f'Removed {role.mention} from {member.mention}.'
    except discord.Forbidden:
        return await send_module_interaction(interaction, 'I lack permission to manage that role.', ephemeral=True)
    await send_module_interaction(interaction, 'Role update complete: ' + result, ephemeral=True)
    await send_mod_log(interaction.guild, 'Member Role Updated', f'**Member:** {member.mention}\n**Role:** {role.mention}\n**Action:** {action.name}\n**By:** {interaction.user.mention}\n**Reason:** {reason or "Not provided"}', discord.Color.blurple())

async def roles_members(interaction: discord.Interaction, role: discord.Role):
    members = list(role.members)
    members.sort(key=lambda member: member.display_name.casefold())
    shown = members[:25]
    lines = [f'• {member.mention} — {discord.utils.escape_markdown(member.display_name)}' for member in shown]
    if len(members) > len(shown):
        lines.append(f'…and {len(members) - len(shown)} more.')
    embed = discord.Embed(title=f'Members with {role.name}', description='\n'.join(lines) if lines else 'No members currently have this role.', color=role.color if role.color.value else discord.Color.blurple())
    embed.set_footer(text=f'{len(members)} member(s) · Role ID: {role.id}')
    await send_module_interaction(interaction, embed=embed, ephemeral=True)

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
    await send_module_interaction(interaction, followup=True, content=f'✅ **Mass Role Complete!**\n• **Granted:** {grant_role.mention} to **`{added}`** member(s)\n• **Skipped:** Anyone with {grant_role.mention}' + (f', {exclude_role_1.mention}' if exclude_role_1 else '') + (f', or {exclude_role_2.mention}' if exclude_role_2 else '') + (f'\n• **Failed (Role Hierarchy):** `{failed}`' if failed else ''), ephemeral=True)

moderation_group = app_commands.Group(name='moderation', description='Moderation actions, warnings, and reports.', guild_only=True)

@moderation_group.command(name='warn', description='Give a member a warning.')
@app_commands.checks.has_permissions(moderate_members=True)
async def warn(interaction: discord.Interaction, member: discord.Member, reason: str='Rule violation'):
    if member.bot:
        await send_module_interaction(interaction, 'You cannot warn a bot.', ephemeral=True)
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
    await send_module_interaction(interaction, f"⚠️ {member.mention} {('received **Strike 5/5** and was **auto-muted for 5 minutes**' if auto_muted else f'warned (**Strike {strike_count}/5**)')}! | **Reason:** *{reason}*", ephemeral=True)
    await send_mod_log(interaction.guild, '⚠️ Member Warned', f'**Target:** {member.mention}\n**Mod:** {interaction.user.mention}\n**Strike:** `{strike_count}/5`', discord.Color.gold(), [('Reason', reason, False)])

@moderation_group.command(name='warnings', description='View a member’s current warning count and warning history.')
async def warnings(interaction: discord.Interaction, member: discord.Member | None=None):
    target = member or interaction.user
    warns = gcfg(interaction.guild.id)['warnings'].get(str(target.id), [])
    if not warns:
        await send_module_interaction(interaction, f'✅ **{target.display_name}** has **0/5** warnings.', ephemeral=True)
        return
    lines = [f"**#{i}.** {w['reason']} *(by <@{w['mod_id']}>)*" for i, w in enumerate(warns, start=1)]
    await send_module_interaction(interaction, embed=discord.Embed(title=f'⚠️ Warnings for {target.display_name} ({len(warns)}/5)', description='\n'.join(lines), color=discord.Color.gold()))

@moderation_group.command(name='ban', description='Ban a member from this server.')
@app_commands.checks.has_permissions(ban_members=True)
async def moderation_ban(interaction: discord.Interaction, member: discord.Member, reason: str='No reason provided', delete_days: app_commands.Range[int, 0, 7]=0):
    if member.bot or member.id == interaction.guild.owner_id or member.top_role >= interaction.user.top_role and interaction.user.id != interaction.guild.owner_id:
        return await send_module_interaction(interaction, 'You cannot ban that member because of their account or role hierarchy.', ephemeral=True)
    if member.top_role >= interaction.guild.me.top_role:
        return await send_module_interaction(interaction, 'I cannot ban that member. Move the NEXUS role above their highest role.', ephemeral=True)
    await member.ban(reason=f'{interaction.user}: {reason}', delete_message_seconds=int(delete_days)*86400)
    await send_module_interaction(interaction, f'🔨 Banned **{discord.utils.escape_markdown(member)}**. Reason: {discord.utils.escape_markdown(reason)}', ephemeral=True)
    await send_mod_log(interaction.guild, 'Member Banned', f'**Target:** {member} ({member.id})\n**Moderator:** {interaction.user.mention}', discord.Color.red(), [('Reason', reason, False)])

@moderation_group.command(name='unban', description='Unban a user by their Discord account.')
@app_commands.checks.has_permissions(ban_members=True)
async def moderation_unban(interaction: discord.Interaction, user: discord.User, reason: str='No reason provided'):
    try:
        await interaction.guild.unban(user, reason=f'{interaction.user}: {reason}')
    except discord.NotFound:
        return await send_module_interaction(interaction, 'That user is not currently banned.', ephemeral=True)
    await send_module_interaction(interaction, f'🔓 Unbanned **{discord.utils.escape_markdown(str(user))}**.', ephemeral=True)
    await send_mod_log(interaction.guild, 'Member Unbanned', f'**Target:** {user} ({user.id})\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}', discord.Color.green())

@moderation_group.command(name='kick', description='Remove a member from this server.')
@app_commands.checks.has_permissions(kick_members=True)
async def moderation_kick(interaction: discord.Interaction, member: discord.Member, reason: str='No reason provided'):
    if member.bot or member.id == interaction.guild.owner_id or member.top_role >= interaction.user.top_role and interaction.user.id != interaction.guild.owner_id:
        return await send_module_interaction(interaction, 'You cannot kick that member because of their account or role hierarchy.', ephemeral=True)
    if member.top_role >= interaction.guild.me.top_role:
        return await send_module_interaction(interaction, 'I cannot kick that member. Move the NEXUS role above their highest role.', ephemeral=True)
    await member.kick(reason=f'{interaction.user}: {reason}')
    await send_module_interaction(interaction, f'👢 Kicked **{discord.utils.escape_markdown(str(member))}**. Reason: {discord.utils.escape_markdown(reason)}', ephemeral=True)
    await send_mod_log(interaction.guild, 'Member Kicked', f'**Target:** {member} ({member.id})\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}', discord.Color.orange())

@moderation_group.command(name='mute', description='Timeout a member for a chosen duration.')
@app_commands.checks.has_permissions(moderate_members=True)
async def moderation_mute(interaction: discord.Interaction, member: discord.Member, duration: str='10m', reason: str='No reason provided'):
    delta = parse_duration(duration)
    if not delta or delta <= datetime.timedelta(0) or delta > datetime.timedelta(days=28):
        return await send_module_interaction(interaction, 'Use a duration like 30s, 10m, 2h, or 3d (maximum 28 days).', ephemeral=True)
    if member.bot or member.id == interaction.guild.owner_id or member.top_role >= interaction.user.top_role and interaction.user.id != interaction.guild.owner_id:
        return await send_module_interaction(interaction, 'You cannot timeout that member because of their account or role hierarchy.', ephemeral=True)
    if member.top_role >= interaction.guild.me.top_role:
        return await send_module_interaction(interaction, 'I cannot timeout that member. Move the NEXUS role above their highest role.', ephemeral=True)
    await member.timeout(delta, reason=f'{interaction.user}: {reason}')
    await send_module_interaction(interaction, f'🔇 Timed out {member.mention} for **{duration}**. Reason: {discord.utils.escape_markdown(reason)}', ephemeral=True)
    await send_mod_log(interaction.guild, 'Member Timed Out', f'**Target:** {member.mention}\n**Moderator:** {interaction.user.mention}\n**Duration:** {duration}\n**Reason:** {reason}', discord.Color.orange())

@moderation_group.command(name='unmute', description='Remove a member timeout.')
@app_commands.checks.has_permissions(moderate_members=True)
async def moderation_unmute(interaction: discord.Interaction, member: discord.Member, reason: str='No reason provided'):
    if member.is_timed_out():
        await member.timeout(None, reason=f'{interaction.user}: {reason}')
    await send_module_interaction(interaction, f'🔊 Removed timeout from {member.mention}.', ephemeral=True)
    await send_mod_log(interaction.guild, 'Timeout Removed', f'**Target:** {member.mention}\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}', discord.Color.green())

@moderation_group.command(name='purge', description='Bulk-delete recent messages in this channel.')
@app_commands.checks.has_permissions(manage_messages=True)
async def moderation_purge(interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100], member: discord.Member | None=None, contains: str | None=None):
    if not isinstance(interaction.channel, discord.TextChannel):
        return await send_module_interaction(interaction, 'Use this in a regular text channel.', ephemeral=True)
    if contains and len(contains) > 100:
        return await send_module_interaction(interaction, 'The text filter must be 100 characters or fewer.', ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    needle = contains.casefold() if contains else None
    def matches(message):
        if member and message.author.id != member.id:
            return False
        if needle and needle not in (message.content or '').casefold():
            return False
        return True
    try:
        deleted = await interaction.channel.purge(limit=int(amount), check=matches, bulk=True, reason=f'Purge by {interaction.user}')
    except discord.Forbidden:
        return await send_module_interaction(interaction, followup=True, content='I need Manage Messages permission in this channel.', ephemeral=True)
    filters = []
    if member:
        filters.append(f'Member: {member.mention}')
    if contains:
        filters.append(f'Text contains: {discord.utils.escape_markdown(contains)}')
    filter_summary = ', '.join(filters) if filters else 'None'
    await send_module_interaction(interaction, followup=True, content=f'🧹 Deleted **{len(deleted)}** recent message(s).' + (('\n' + '\n'.join(filters)) if filters else ''), ephemeral=True)
    await send_mod_log(interaction.guild, 'Messages Purged', f'**Moderator:** {interaction.user.mention}\n**Channel:** {interaction.channel.mention}\n**Deleted:** {len(deleted)}\n**Filters:** {filter_summary}')

@moderation_group.command(name='slowmode', description='Set or clear a channel slowmode.')
@app_commands.checks.has_permissions(manage_channels=True)
async def moderation_slowmode(interaction: discord.Interaction, seconds: app_commands.Range[int, 0, 21600], channel: discord.TextChannel | None=None):
    target = channel or interaction.channel
    if not isinstance(target, discord.TextChannel):
        return await send_module_interaction(interaction, 'Choose a regular text channel.', ephemeral=True)
    await target.edit(slowmode_delay=int(seconds), reason=f'Slowmode changed by {interaction.user}')
    await send_module_interaction(interaction, f'🐢 Slowmode for {target.mention} set to **{seconds} seconds**.', ephemeral=True)
    await send_mod_log(interaction.guild, 'Slowmode Updated', f'**Channel:** {target.mention}\n**Moderator:** {interaction.user.mention}\n**Delay:** {seconds}s')

@moderation_group.command(name='note', description='Add a private staff note to a member record.')
@app_commands.checks.has_permissions(moderate_members=True)
async def moderation_note(interaction: discord.Interaction, member: discord.Member, note: app_commands.Range[str, 3, 800]):
    cfg = gcfg(interaction.guild.id)
    records = cfg.setdefault('moderation_notes', {}).setdefault(str(member.id), [])
    records.append({'note': note.strip(), 'mod_id': interaction.user.id, 'ts': int(time.time())})
    del records[:-25]
    save_config(config)
    await send_module_interaction(interaction, f'📝 Saved a staff note for **{discord.utils.escape_markdown(member.display_name)}**. Notes are visible to moderators only.', ephemeral=True)
    await send_mod_log(interaction.guild, 'Staff Note Added', f'**Target:** {member.mention}\n**Moderator:** {interaction.user.mention}', discord.Color.blurple())

@moderation_group.command(name='history', description='View a member warning and staff-note history.')
@app_commands.checks.has_permissions(moderate_members=True)
async def moderation_history(interaction: discord.Interaction, member: discord.Member):
    cfg = gcfg(interaction.guild.id)
    warnings_list = cfg.setdefault('warnings', {}).get(str(member.id), [])
    notes_list = cfg.setdefault('moderation_notes', {}).get(str(member.id), [])
    embed = discord.Embed(title=f'Moderation history · {member}', color=discord.Color.blurple())
    warning_text = '\n'.join(f"• {discord.utils.escape_markdown(str(item.get('reason', 'No reason')))[:180]} — <t:{int(item.get('ts', 0))}:R>" for item in warnings_list[-10:]) or 'No active warnings.'
    note_text = '\n'.join(f"• {discord.utils.escape_markdown(str(item.get('note', '')))[:180]} — <@{item.get('mod_id', 0)}> · <t:{int(item.get('ts', 0))}:R>" for item in notes_list[-10:]) or 'No staff notes.'
    embed.add_field(name=f'Warnings ({len(warnings_list)})', value=warning_text[:1024], inline=False)
    embed.add_field(name=f'Staff notes ({len(notes_list)})', value=note_text[:1024], inline=False)
    await send_module_interaction(interaction, embed=embed, ephemeral=True)

@moderation_group.command(name='nickname', description='Change or clear a member nickname.')
@app_commands.checks.has_permissions(manage_nicknames=True)
async def moderation_nickname(interaction: discord.Interaction, member: discord.Member, nickname: str | None=None):
    if member.id == interaction.guild.owner_id or (member.top_role >= interaction.user.top_role and interaction.user.id != interaction.guild.owner_id):
        return await send_module_interaction(interaction, 'You cannot change that member nickname because of role hierarchy.', ephemeral=True)
    if member.top_role >= interaction.guild.me.top_role:
        return await send_module_interaction(interaction, 'Move the NEXUS role above that member first.', ephemeral=True)
    old_name = member.nick or member.name
    await member.edit(nick=nickname, reason=f'Nickname updated by {interaction.user}')
    new_name = nickname or member.name
    await send_module_interaction(interaction, f'✏️ Updated {member.mention} nickname: **{discord.utils.escape_markdown(old_name)}** → **{discord.utils.escape_markdown(new_name)}**', ephemeral=True)
    await send_mod_log(interaction.guild, 'Nickname Updated', f'**Member:** {member.mention}\n**Moderator:** {interaction.user.mention}\n**New nickname:** {new_name}', discord.Color.blurple())

@moderation_group.command(name='lock', description='Prevent @everyone from sending messages in a channel.')
@app_commands.checks.has_permissions(manage_channels=True)
async def moderation_lock(interaction: discord.Interaction, channel: discord.TextChannel | None=None, reason: str='Channel locked by staff'):
    target = channel or interaction.channel
    overwrite = target.overwrites_for(interaction.guild.default_role)
    overwrite.send_messages = False
    await target.set_permissions(interaction.guild.default_role, overwrite=overwrite, reason=f'{interaction.user}: {reason}')
    await send_module_interaction(interaction, f'🔒 Locked {target.mention} for @everyone. Staff permissions are unchanged.', ephemeral=True)
    await send_mod_log(interaction.guild, 'Channel Locked', f'**Channel:** {target.mention}\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}', discord.Color.orange())

@moderation_group.command(name='unlock', description='Allow @everyone to send messages in a channel.')
@app_commands.checks.has_permissions(manage_channels=True)
async def moderation_unlock(interaction: discord.Interaction, channel: discord.TextChannel | None=None, reason: str='Channel unlocked by staff'):
    target = channel or interaction.channel
    overwrite = target.overwrites_for(interaction.guild.default_role)
    overwrite.send_messages = None
    await target.set_permissions(interaction.guild.default_role, overwrite=overwrite, reason=f'{interaction.user}: {reason}')
    await send_module_interaction(interaction, f'🔓 Removed the @everyone send-message lock from {target.mention}. Other role and member overrides remain.', ephemeral=True)
    await send_mod_log(interaction.guild, 'Channel Unlocked', f'**Channel:** {target.mention}\n**Moderator:** {interaction.user.mention}\n**Reason:** {reason}', discord.Color.green())

@moderation_group.command(name='clear_warnings', description='Clear a member warning history.')
@app_commands.checks.has_permissions(moderate_members=True)
async def moderation_clear_warnings(interaction: discord.Interaction, member: discord.Member):
    cfg = gcfg(interaction.guild.id)
    removed = len(cfg.setdefault('warnings', {}).pop(str(member.id), []))
    save_config(config)
    await send_module_interaction(interaction, f'Cleared **{removed}** warning(s) for {member.mention}.', ephemeral=True)
    await send_mod_log(interaction.guild, 'Warnings Cleared', f'**Target:** {member.mention}\n**Moderator:** {interaction.user.mention}\n**Removed:** {removed}')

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
            return await send_module_interaction(interaction, f'Enter a whole number from **{self.minimum}** to **{self.maximum}**.', ephemeral=True)
        settings = _automod_settings_for(self.dashboard.guild_id)
        settings[self.key] = int(raw)
        save_config(config)
        await send_module_interaction(interaction, f"✅ Updated **{self.key.replace('_', ' ')}** to **{raw}**.", ephemeral=True)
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
            panel = AutoModExemptionView(self.dashboard.guild_id, interaction.user.id)
            return await send_module_interaction(interaction, 'Select roles, channels, and members. Applying a selection toggles its exemption status.', view=panel, ephemeral=True)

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
            await send_module_interaction(interaction, 'Only the person who opened this panel or a server manager can change AutoMod.', ephemeral=True)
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
        test_button = discord.ui.Button(label='Test sample', style=discord.ButtonStyle.primary, row=4)

        async def test_sample(interaction):
            await interaction.response.send_modal(AutoModTestModal())
        test_button.callback = test_sample
        self.add_item(test_button)
        blacklist = discord.ui.Button(label='Edit blacklist', style=discord.ButtonStyle.secondary, row=4)

        async def edit_blacklist(interaction):
            await interaction.response.send_modal(AutoModBlacklistModal(self.guild_id))
        blacklist.callback = edit_blacklist
        self.add_item(blacklist)
        close = discord.ui.Button(label='Close', style=discord.ButtonStyle.danger, row=4)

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
                val = 'Open exemption manager'
            embed.add_field(name=label, value=f'`{val}`', inline=True)
        embed.add_field(name='Blacklist', value=f"{len(gcfg(self.guild_id).get('blacklist_words', []))} blocked word(s) configured", inline=False)
        embed.set_footer(text=f'Page {self.page + 1} · Settings save immediately · Changes apply server-wide')
        return embed

class AutoModTestModal(discord.ui.Modal, title='Test AutoMod Rules'):
    sample = discord.ui.TextInput(label='Sample message (simulation only)', style=discord.TextStyle.paragraph, max_length=2000)

    async def on_submit(self, interaction: discord.Interaction):
        settings = _automod_settings_for(interaction.guild.id)
        content = str(self.sample.value)[:2000]
        hits = []
        if not settings.get('enabled', True):
            hits.append('AutoMod is currently disabled.')
        else:
            if settings.get('invite_links', True) and _INVITE_RE.search(content):
                hits.append('Discord invite link')
            if settings.get('all_links', False) and _URL_RE.search(content):
                hits.append('External link')
            if settings.get('mention_spam', True):
                count = len(re.findall(r'<@!?\d+>|<@&\d+>', content)) + (1 if '@everyone' in content or '@here' in content else 0)
                if count > int(settings.get('max_mentions', 5)) or '@everyone' in content or '@here' in content:
                    hits.append('Mention spam')
            letters = [char for char in content if char.isalpha()]
            if settings.get('excessive_caps', True) and len(letters) >= int(settings.get('caps_min_letters', 12)):
                if sum(char.isupper() for char in letters) / len(letters) * 100 >= int(settings.get('caps_percent', 80)):
                    hits.append('Excessive caps')
            emoji_count = len(_EMOJI_RE.findall(content)) + len(re.findall(r'<a?:[A-Za-z0-9_]+:\d+>', content))
            if settings.get('emoji_spam', True) and emoji_count > int(settings.get('emoji_limit', 12)):
                hits.append('Emoji spam')
            flagged = contains_blacklisted_word(interaction.guild.id, content) if settings.get('blacklist_enabled', True) else None
            if flagged:
                hits.append(f'Blacklisted word: {flagged}')
        result = '\n'.join(f'• {hit}' for hit in hits) if hits else 'No configured content rule would flag this sample. Flood/repeat rules need live message history to test.'
        await send_module_interaction(interaction, 'AutoMod test (simulation only):\n' + result, ephemeral=True)


class AutoModBlacklistModal(discord.ui.Modal, title='Edit AutoMod Blacklist'):
    words = discord.ui.TextInput(label='Blocked words (one per line)', style=discord.TextStyle.paragraph, required=False, max_length=4000)

    def __init__(self, guild_id: int):
        super().__init__()
        self.guild_id = guild_id
        self.words.default = '\n'.join(str(word) for word in gcfg(guild_id).get('blacklist_words', []))[:4000]

    async def on_submit(self, interaction: discord.Interaction):
        words = list(dict.fromkeys(line.strip().casefold()[:80] for line in str(self.words.value).splitlines() if line.strip()))[:100]
        gcfg(self.guild_id)['blacklist_words'] = words
        save_config(config)
        await send_module_interaction(interaction, f'Saved {len(words)} blocked word(s).', ephemeral=True)


class AutoModExemptionView(discord.ui.View):
    def __init__(self, guild_id: int, owner_id: int):
        super().__init__(timeout=300)
        self.guild_id, self.owner_id = guild_id, owner_id
        self.roles, self.channels, self.members = [], [], []
        self.add_item(AutoModExemptRoleSelect(self))
        self.add_item(AutoModExemptChannelSelect(self))
        self.add_item(AutoModExemptMemberSelect(self))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id and not (isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.manage_guild):
            await send_module_interaction(interaction, 'Only the panel opener or a server manager can change exemptions.', ephemeral=True)
            return False
        return True

    @discord.ui.button(label='Apply selected exemptions', style=discord.ButtonStyle.success, row=3)
    async def apply_exemptions(self, interaction: discord.Interaction, button: discord.ui.Button):
        settings = _automod_settings_for(self.guild_id)
        changes = []
        for field, selected, label in (('exempt_role_ids', self.roles, 'role'), ('exempt_channel_ids', self.channels, 'channel'), ('exempt_user_ids', self.members, 'member')):
            values = settings.setdefault(field, [])
            for item_id in selected:
                if item_id in values:
                    values.remove(item_id)
                    changes.append(f'Removed {label} ID {item_id}')
                else:
                    values.append(item_id)
                    changes.append(f'Added {label} ID {item_id}')
        if not changes:
            return await send_module_interaction(interaction, 'Select at least one role, channel, or member first.', ephemeral=True)
        save_config(config)
        await send_module_interaction(interaction, 'Exemptions updated:\n' + '\n'.join(changes), ephemeral=True)


class AutoModExemptRoleSelect(discord.ui.RoleSelect):
    def __init__(self, panel):
        self.panel = panel
        super().__init__(placeholder='Select roles to toggle as exempt…', min_values=0, max_values=25, row=0)

    async def callback(self, interaction: discord.Interaction):
        self.panel.roles = [role.id for role in self.values]
        await interaction.response.defer()


class AutoModExemptChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, panel):
        self.panel = panel
        super().__init__(placeholder='Select channels to toggle as exempt…', channel_types=[discord.ChannelType.text, discord.ChannelType.news], min_values=0, max_values=25, row=1)

    async def callback(self, interaction: discord.Interaction):
        self.panel.channels = [channel.id for channel in self.values]
        await interaction.response.defer()


class AutoModExemptMemberSelect(discord.ui.UserSelect):
    def __init__(self, panel):
        self.panel = panel
        super().__init__(placeholder='Select members to toggle as exempt…', min_values=0, max_values=25, row=2)

    async def callback(self, interaction: discord.Interaction):
        self.panel.members = [member.id for member in self.values]
        await interaction.response.defer()


@app_commands.command(name='automod', description='Open the complete AutoMod control panel.')
@app_commands.guild_only()
@admin_or_owner_check()
async def automod_control_panel(interaction: discord.Interaction):
    view = AutoModDashboardView(interaction.guild.id, interaction.user.id)
    await send_module_interaction(interaction, embed=view.make_embed(), view=view, ephemeral=True)


@moderation_group.command(name='report', description='Send a private report about a member or a server issue to staff.')
async def report(interaction: discord.Interaction, member: discord.Member, reason: str):
    await send_mod_log(
        interaction.guild,
        'Member Report Submitted',
        f'**Reported:** {member.mention}\n**By:** {interaction.user.mention}\n**Channel:** {interaction.channel.mention}',
        discord.Color.red(),
        [('Details', reason, False)],
        content='@here',
    )
    await send_module_interaction(interaction, 
        'Your report has been privately sent to the moderation team.',
        ephemeral=True,
    )


utility_group = app_commands.Group(name='utility', description='Everyday community utilities.', guild_only=True)

@utility_group.command(name='afk', description='Set an away message that appears when someone mentions you.')
async def afk(interaction: discord.Interaction, reason: str='AFK'):
    gcfg(interaction.guild.id)['afk_users'][str(interaction.user.id)] = {'reason': reason[:150], 'since': int(time.time())}
    save_config(config)

    # The public AFK notice belongs to Server Management, so publish it through
    # the module identity webhook instead of the main NEXUS interaction identity.
    await interaction.response.defer(ephemeral=True)
    try:
        await send_module_message(
            interaction.channel,
            content=f'💤 {interaction.user.mention} is now AFK: **{reason[:150]}**',
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except (discord.Forbidden, discord.HTTPException, RuntimeError) as exc:
        print(
            f'AFK notice delivery failed: guild={interaction.guild.id} '
            f'channel={interaction.channel_id} error={type(exc).__name__}: {exc}',
            flush=True,
        )
        await send_module_interaction(interaction, followup=True, 
            content='Your AFK status was saved, but Mahoraga could not post the public notice. '
            'Check the channel permissions and webhook permissions.',
            ephemeral=True,
        )
        return
    await send_module_interaction(interaction, followup=True, content='Your AFK status is set.', ephemeral=True)

@utility_group.command(name='avatar', description='Show a member avatar in full size.')
async def utility_avatar(interaction: discord.Interaction, member: discord.Member | None=None):
    target = member or interaction.user
    embed = discord.Embed(title=f'Avatar · {discord.utils.escape_markdown(target.display_name)}', color=discord.Color.blurple())
    embed.set_image(url=target.display_avatar.with_size(1024).url)
    await send_module_interaction(interaction, embed=embed, ephemeral=True)

@utility_group.command(name='serverinfo', description='Show useful information about this server.')
async def utility_serverinfo(interaction: discord.Interaction):
    guild = interaction.guild
    embed = discord.Embed(title=f'🏠 {guild.name}', color=discord.Color.blurple())
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.add_field(name='Owner', value=f'<@{guild.owner_id}>', inline=True)
    embed.add_field(name='Members', value=str(guild.member_count or 'Unknown'), inline=True)
    embed.add_field(name='Created', value=f'<t:{int(guild.created_at.timestamp())}:D>', inline=True)
    embed.add_field(name='Channels', value=str(len(guild.channels)), inline=True)
    embed.add_field(name='Roles', value=str(max(0, len(guild.roles)-1)), inline=True)
    embed.add_field(name='Boosts', value=f'{guild.premium_subscription_count or 0} · Level {guild.premium_tier}', inline=True)
    embed.set_footer(text=f'Server ID: {guild.id}')
    await send_module_interaction(interaction, embed=embed, ephemeral=True)

@utility_group.command(name='roleinfo', description='Show details about a server role.')
async def utility_roleinfo(interaction: discord.Interaction, role: discord.Role):
    embed = discord.Embed(title=f'🏷️ {role.name}', color=role.color if role.color.value else discord.Color.blurple())
    embed.add_field(name='Members', value=str(len(role.members)), inline=True)
    embed.add_field(name='Position', value=str(role.position), inline=True)
    embed.add_field(name='Mentionable', value='Yes' if role.mentionable else 'No', inline=True)
    embed.add_field(name='Hoisted', value='Yes' if role.hoist else 'No', inline=True)
    embed.add_field(name='Created', value=f'<t:{int(role.created_at.timestamp())}:D>', inline=True)
    embed.add_field(name='Permissions', value=', '.join(name.replace('_', ' ').title() for name, enabled in role.permissions if enabled)[:1024] or 'No special permissions', inline=False)
    embed.set_footer(text=f'Role ID: {role.id}')
    await send_module_interaction(interaction, embed=embed, ephemeral=True)

@utility_group.command(name='channelinfo', description='Show details about a server channel.')
async def utility_channelinfo(interaction: discord.Interaction, channel: discord.TextChannel | discord.VoiceChannel | None=None):
    target = channel or interaction.channel
    embed = discord.Embed(title=f'#{target.name}', color=discord.Color.blurple())
    embed.add_field(name='Type', value=str(target.type).replace('_', ' ').title(), inline=True)
    embed.add_field(name='Category', value=target.category.name if target.category else 'None', inline=True)
    embed.add_field(name='Created', value=f'<t:{int(target.created_at.timestamp())}:D>', inline=True)
    embed.add_field(name='NSFW', value='Yes' if getattr(target, 'nsfw', False) else 'No', inline=True)
    if isinstance(target, discord.TextChannel):
        embed.add_field(name='Slowmode', value=f'{target.slowmode_delay}s', inline=True)
        embed.add_field(name='Topic', value=target.topic or 'None', inline=False)
    embed.set_footer(text=f'Channel ID: {target.id}')
    await send_module_interaction(interaction, embed=embed, ephemeral=True)

@utility_group.command(name='userinfo', description='Show useful information about a server member.')
async def utility_userinfo(interaction: discord.Interaction, member: discord.Member | None=None):
    target = member or interaction.user
    embed = discord.Embed(title=f'👤 {target}', color=target.color if target.color.value else discord.Color.blurple())
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(name='Joined', value=f'<t:{int(target.joined_at.timestamp())}:R>' if target.joined_at else 'Unknown', inline=True)
    embed.add_field(name='Account created', value=f'<t:{int(target.created_at.timestamp())}:D>', inline=True)
    embed.add_field(name='Top role', value=target.top_role.mention, inline=True)
    role_names = [role.mention for role in reversed(target.roles) if not role.is_default()]
    embed.add_field(name=f'Roles ({len(role_names)})', value=' '.join(role_names)[:1024] or 'None', inline=False)
    embed.set_footer(text=f'User ID: {target.id}')
    await send_module_interaction(interaction, embed=embed, ephemeral=True)

events_group = app_commands.Group(name='events', description='Create and review scheduled server events.', guild_only=True)

@events_group.command(name='schedule', description='Schedule a server event and post its details.')
@app_commands.describe(
    title='Short name members will see for this event.',
    in_time='How long from now? Examples: 30m, 2h, or 1d.',
    description='Optional details shown with the event.',
    channel='Where the event announcement should be posted. Defaults to this channel.'
)
async def schedule_event(interaction: discord.Interaction, title: str, in_time: str, description: str='Join us!', channel: discord.TextChannel | None=None):
    title = str(title or '').strip()
    description = str(description or '').strip() or 'Join us!'
    delta = parse_duration(str(in_time or ''))
    if not title or len(title) > 80:
        return await send_module_interaction(interaction, 'Give the event a title between 1 and 80 characters.', ephemeral=True)
    if len(description) > 300:
        return await send_module_interaction(interaction, 'Event details must be 300 characters or fewer.', ephemeral=True)
    if not delta or delta < datetime.timedelta(minutes=1) or delta > datetime.timedelta(days=365):
        return await send_module_interaction(
            interaction,
            'Choose a start time from 1 minute to 365 days from now. Examples: `30m`, `2h`, or `1d`.',
            ephemeral=True
        )
    target_ch = channel or interaction.channel
    if not isinstance(target_ch, (discord.TextChannel, discord.Thread)) or target_ch.guild.id != interaction.guild.id:
        return await send_module_interaction(interaction, 'Choose a text channel in this server for the event announcement.', ephemeral=True)
    start_ts = int((datetime.datetime.now(datetime.timezone.utc) + delta).timestamp())
    embed = discord.Embed(
        title=f'📅 {title}',
        description=f'{description}\n\n**Starts:** <t:{start_ts}:F> (<t:{start_ts}:R>)',
        color=discord.Color.gold()
    )
    embed.add_field(name='Organized by', value=interaction.user.mention, inline=True)
    embed.add_field(name='Starts in', value=str(in_time).strip(), inline=True)
    sent = None
    try:
        sent = await send_module_message(target_ch, embed=embed)
    except (discord.Forbidden, discord.HTTPException, RuntimeError) as exc:
        # Preserve the event announcement when webhook branding is unavailable.
        try:
            sent = await target_ch.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            print(
                f'Scheduled event used the bot identity fallback: guild={interaction.guild.id} '
                f'channel={target_ch.id} reason={type(exc).__name__}: {exc}',
                flush=True
            )
        except (discord.Forbidden, discord.HTTPException) as send_exc:
            return await send_module_interaction(
                interaction,
                f'I could not post the event in {target_ch.mention}. Check that NEXUS can view the channel and send messages. ({type(send_exc).__name__})',
                ephemeral=True
            )
    event = {
        'guild_id': interaction.guild.id,
        'channel_id': target_ch.id,
        'message_id': sent.id,
        'host_id': interaction.user.id,
        'title': title,
        'description': description,
        'timestamp': start_ts,
    }
    events = gcfg(interaction.guild.id).setdefault('scheduled_events', [])
    events.append(event)
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            events.remove(event)
            save_config(config)
            try:
                await sent.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
            print(f'Scheduled event persistence failed: guild={interaction.guild.id} error={type(exc).__name__}: {exc}', flush=True)
            return await send_module_interaction(interaction, 'The announcement was posted, but NEXUS could not save the event. It has been removed where possible. Please try again.', ephemeral=True)
    await send_module_interaction(
        interaction,
        f'Your event **{discord.utils.escape_markdown(title)}** is scheduled and posted in {target_ch.mention}. It starts <t:{start_ts}:R>.',
        ephemeral=True
    )

@events_group.command(name='cancel', description='Cancel an upcoming scheduled server event.')
@app_commands.checks.has_permissions(manage_events=True)
async def cancel_event(interaction: discord.Interaction, title: str):
    cfg = gcfg(interaction.guild.id)
    events = cfg.setdefault('scheduled_events', [])
    match = next((event for event in events if str(event.get('title', '')).casefold() == title.strip().casefold()), None)
    if not match:
        return await send_module_interaction(interaction, 'I could not find an upcoming event with that exact title. Use events list to check titles.', ephemeral=True)
    events.remove(match)
    save_config(config)
    await send_module_interaction(interaction, f'🗑️ Cancelled **{discord.utils.escape_markdown(str(match.get("title", title)))}**.', ephemeral=True)

@events_group.command(name='list', description='See the upcoming events scheduled in this server.')
async def events(interaction: discord.Interaction):
    evs = gcfg(interaction.guild.id).get('scheduled_events', [])
    if not evs:
        await send_module_interaction(interaction, 'No upcoming events scheduled.', ephemeral=True)
        return
    lines = [f"• **{e['title']}** — <t:{e['timestamp']}:R> in <#{e['channel_id']}>" for e in sorted(evs, key=lambda x: x['timestamp'])]
    await send_module_interaction(interaction, embed=discord.Embed(title='📅 Upcoming Scheduled Events', description='\n'.join(lines), color=discord.Color.gold()))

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
            await send_module_interaction(interaction, 'Run `/role_button` yourself to use this wizard!', ephemeral=True)
            return
        self.wizard.selected_roles = [r for r in self.values if not r.is_default() and (not r.managed)]
        await interaction.response.edit_message(embed=self.wizard.build_embed(), view=self.wizard)

class RoleButtonReqRoleSelect(discord.ui.RoleSelect):

    def __init__(self, wizard: 'RoleButtonWizardView'):
        super().__init__(placeholder='🔽 Optional: Pick a REQUIRED role members must have to click...', min_values=0, max_values=1, row=1)
        self.wizard = wizard

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.wizard.author_id:
            await send_module_interaction(interaction, 'Run `/role_button` yourself!', ephemeral=True)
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
            await send_module_interaction(interaction, 'Run `/role_button` yourself!', ephemeral=True)
            return
        if not self.selected_roles:
            await send_module_interaction(interaction, 'Pick at least 1 role from the top dropdown first!', ephemeral=True)
            return
        await interaction.response.send_modal(RoleButtonLabelsModal(self))

    @discord.ui.button(label='✏️ Edit Title & Description', style=discord.ButtonStyle.secondary, row=2)
    async def edit_text_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await send_module_interaction(interaction, 'Run `/role_button` yourself!', ephemeral=True)
            return
        await interaction.response.send_modal(RoleButtonTextModal(self))

    @discord.ui.button(label='✅ Finish & Post Panel', style=discord.ButtonStyle.success, row=2)
    async def finish_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await send_module_interaction(interaction, 'Run `/role_button` yourself!', ephemeral=True)
            return
        if not self.selected_roles:
            await send_module_interaction(interaction, 'Pick at least 1 role from the dropdown before posting!', ephemeral=True)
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
        await send_module_message(self.target_channel, embed=embed, view=view)
        for item in self.children:
            item.disabled = True
        await interaction.edit_original_response(content=f'✅ **Role Panel Posted in {self.target_channel.mention}!**', embed=self.build_embed(), view=self)

@app_commands.checks.has_permissions(manage_roles=True)
async def role_button(interaction: discord.Interaction, channel: discord.TextChannel | None = None):
    await reaction_roles.open_builder(interaction, channel, DynamicRoleButton, send_module_message)

class MassRoleConfirmView(discord.ui.View):
    def __init__(self, guild: discord.Guild, role: discord.Role, owner_id: int):
        super().__init__(timeout=60)
        self.guild, self.role, self.owner_id = guild, role, owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await send_module_interaction(interaction, 'Only the administrator who started this operation can confirm it.', ephemeral=True)
            return False
        return True

    @discord.ui.button(label='Confirm mass grant', style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not (interaction.user.guild_permissions.manage_guild or interaction.user.id == self.guild.owner_id):
            return await send_module_interaction(interaction, 'Manage Server permission is required.', ephemeral=True)
        if self.role.is_default() or self.role.managed or self.role >= self.guild.me.top_role:
            return await send_module_interaction(interaction, 'NEXUS cannot assign that role. Check role hierarchy.', ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        added = failed = 0
        for member in self.guild.members:
            if member.bot or self.role in member.roles or member.id == self.guild.owner_id:
                continue
            if member.top_role >= interaction.user.top_role and interaction.user.id != self.guild.owner_id:
                continue
            try:
                await member.add_roles(self.role, reason=f'Mass role grant from NEXUS by {interaction.user}')
                added += 1
                await asyncio.sleep(0.25)
            except discord.HTTPException:
                failed += 1
        for item in self.children:
            item.disabled = True
        await interaction.edit_original_response(content=f'Mass role grant finished. Granted: {added}. Failed: {failed}.', view=self)


class RolesActionSelect(discord.ui.Select):
    def __init__(self, panel):
        self.panel = panel
        options = [
            discord.SelectOption(label='Give role to member', value='give', emoji='➕'),
            discord.SelectOption(label='Remove role from member', value='remove', emoji='➖'),
            discord.SelectOption(label='List members with role', value='members', emoji='👥'),
            discord.SelectOption(label='Mass grant role to eligible members', value='mass', emoji='📣'),
            discord.SelectOption(label='Add role to join auto-roles', value='auto_add', emoji='🆕'),
            discord.SelectOption(label='Remove role from join auto-roles', value='auto_remove', emoji='🧹'),
            discord.SelectOption(label='View join auto-roles', value='auto_list', emoji='📋'),
            discord.SelectOption(label='Create self-role panel', value='self_panel', emoji='🎭'),
        ]
        super().__init__(placeholder='Choose what you want to do…', min_values=1, max_values=1, options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        self.panel.action = self.values[0]
        await interaction.response.edit_message(embed=self.panel.make_embed(), view=self.panel)


class RolesTargetSelect(discord.ui.RoleSelect):
    def __init__(self, panel):
        self.panel = panel
        super().__init__(placeholder='Select the role to manage…', min_values=0, max_values=1, row=1)

    async def callback(self, interaction: discord.Interaction):
        self.panel.role = next(iter(self.values), None)
        await interaction.response.edit_message(embed=self.panel.make_embed(), view=self.panel)


class RolesMemberSelect(discord.ui.UserSelect):
    def __init__(self, panel):
        self.panel = panel
        super().__init__(placeholder='Select a member (for give/remove)…', min_values=0, max_values=1, row=2)

    async def callback(self, interaction: discord.Interaction):
        self.panel.member = next(iter(self.values), None)
        await interaction.response.edit_message(embed=self.panel.make_embed(), view=self.panel)


class RolesChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, panel):
        self.panel = panel
        super().__init__(placeholder='Select a text channel (for self-role panel)…', channel_types=[discord.ChannelType.text], min_values=0, max_values=1, row=3)

    async def callback(self, interaction: discord.Interaction):
        self.panel.channel = next(iter(self.values), None)
        await interaction.response.edit_message(embed=self.panel.make_embed(), view=self.panel)


class RolesControlView(discord.ui.View):
    def __init__(self, owner_id: int, guild: discord.Guild):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.guild = guild
        self.action = 'give'
        self.role = None
        self.member = None
        self.channel = None
        self.add_item(RolesActionSelect(self))
        self.add_item(RolesTargetSelect(self))
        self.add_item(RolesMemberSelect(self))
        self.add_item(RolesChannelSelect(self))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not isinstance(interaction.user, discord.Member) or not (
            interaction.user.guild_permissions.manage_roles or interaction.user.guild_permissions.manage_guild or interaction.user.id == interaction.guild.owner_id
        ):
            await send_module_interaction(interaction, 'Manage Roles or Manage Server permission is required to use this panel.', ephemeral=True)
            return False
        return True

    def make_embed(self):
        role = self.role.mention if self.role else 'Not selected'
        member = self.member.mention if self.member else 'Not selected'
        channel = self.channel.mention if self.channel else 'Not selected'
        labels = {
            'give': 'Give a role to a member',
            'remove': 'Remove a role from a member',
            'members': 'List everyone with a role',
            'mass': 'Mass grant role to eligible members',
            'auto_add': 'Add a role to automatic join roles',
            'auto_remove': 'Remove a role from automatic join roles',
            'auto_list': 'View automatic join roles',
            'self_panel': 'Build a self-assignable role panel',
        }
        embed = discord.Embed(title='🎭 NEXUS Role Control Panel', description='Choose an action, select the relevant role/member/channel, then press Apply. All changes are checked against Discord role hierarchy.', color=discord.Color.blurple())
        embed.add_field(name='Selected action', value=labels[self.action], inline=False)
        embed.add_field(name='Role', value=role, inline=True)
        embed.add_field(name='Member', value=member, inline=True)
        embed.add_field(name='Panel channel', value=channel, inline=True)
        embed.set_footer(text='Automatic join roles are assigned when a new member joins.')
        return embed

    @discord.ui.button(label='Apply', style=discord.ButtonStyle.success, row=4)
    async def apply(self, interaction: discord.Interaction, button: discord.ui.Button):
        action = self.action
        if action == 'auto_list':
            ids = gcfg(self.guild.id).get('auto_role_ids', [])
            roles = [self.guild.get_role(int(x)) for x in ids if str(x).isdigit()]
            roles = [role for role in roles if role]
            return await send_module_interaction(interaction, '**Automatic join roles**\n' + ('\n'.join(role.mention for role in roles) or 'None configured.'), ephemeral=True)
        if action == 'self_panel':
            if not isinstance(self.channel, discord.TextChannel):
                return await send_module_interaction(interaction, 'Select a text channel first.', ephemeral=True)
            wizard = RoleButtonWizardView(author_id=interaction.user.id, target_channel=self.channel)
            return await send_module_interaction(interaction, embed=wizard.build_embed(), view=wizard, ephemeral=True)
        if self.role is None:
            return await send_module_interaction(interaction, 'Select a role first.', ephemeral=True)
        role = self.role
        if action == 'mass':
            if not (interaction.user.guild_permissions.manage_guild or interaction.user.id == self.guild.owner_id):
                return await send_module_interaction(interaction, 'Manage Server permission is required for a mass role grant.', ephemeral=True)
            confirm = MassRoleConfirmView(self.guild, role, interaction.user.id)
            return await send_module_interaction(interaction, f'You are about to grant {role.mention} to every eligible non-bot member who does not already have it. Confirm to proceed.', view=confirm, ephemeral=True)
        if role.is_default() or role.managed or role >= self.guild.me.top_role:
            return await send_module_interaction(interaction, 'That role cannot be managed by NEXUS. Check its type and move it below the NEXUS role.', ephemeral=True)
        cfg = gcfg(self.guild.id)
        if action in {'auto_add', 'auto_remove'}:
            if not (interaction.user.guild_permissions.manage_guild or interaction.user.id == self.guild.owner_id):
                return await send_module_interaction(interaction, 'Manage Server permission is required to change automatic join roles.', ephemeral=True)
            ids = cfg.setdefault('auto_role_ids', [])
            if action == 'auto_add':
                if role.id not in ids:
                    ids.append(role.id)
                result = f'{role.mention} will be assigned to new members.'
            else:
                cfg['auto_role_ids'] = [int(x) for x in ids if str(x).isdigit() and int(x) != role.id]
                result = f'{role.mention} was removed from automatic join roles.'
            save_config(config)
            return await send_module_interaction(interaction, result, ephemeral=True)
        if action == 'members':
            members = sorted(role.members, key=lambda item: item.display_name.casefold())
            lines = [f'• {member.mention} — {discord.utils.escape_markdown(member.display_name)}' for member in members[:40]]
            if len(members) > 40:
                lines.append(f'…and {len(members) - 40} more.')
            embed = discord.Embed(title=f'Members with {role.name}', description='\n'.join(lines) or 'No members currently have this role.', color=role.color if role.color.value else discord.Color.blurple())
            embed.set_footer(text=f'{len(members)} member(s)')
            return await send_module_interaction(interaction, embed=embed, ephemeral=True)
        if self.member is None or not isinstance(self.member, discord.Member):
            return await send_module_interaction(interaction, 'Select a server member first.', ephemeral=True)
        member = self.guild.get_member(self.member.id)
        if member is None:
            return await send_module_interaction(interaction, 'That member is no longer in this server.', ephemeral=True)
        if role >= interaction.user.top_role and interaction.user.id != self.guild.owner_id:
            return await send_module_interaction(interaction, 'You cannot manage a role at or above your highest role.', ephemeral=True)
        if member.id == self.guild.owner_id or (interaction.user.id != self.guild.owner_id and member.top_role >= interaction.user.top_role):
            return await send_module_interaction(interaction, 'You cannot manage roles for that member because of role hierarchy.', ephemeral=True)
        try:
            if action == 'give':
                await member.add_roles(role, reason=f'Role granted from NEXUS panel by {interaction.user}')
                result = f'Added {role.mention} to {member.mention}.'
            else:
                await member.remove_roles(role, reason=f'Role removed from NEXUS panel by {interaction.user}')
                result = f'Removed {role.mention} from {member.mention}.'
        except discord.Forbidden:
            return await send_module_interaction(interaction, 'NEXUS lacks permission to manage that role.', ephemeral=True)
        await send_mod_log(self.guild, 'Member Role Updated', f'**Member:** {member.mention}\n**Role:** {role.mention}\n**Action:** {action}\n**By:** {interaction.user.mention}', discord.Color.blurple())
        await send_module_interaction(interaction, result, ephemeral=True)


@app_commands.command(name='roles', description='Open the complete role management control panel.')
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_roles=True)
async def roles_control_panel(interaction: discord.Interaction):
    view = RolesControlView(interaction.user.id, interaction.guild)
    await send_module_interaction(interaction, embed=view.make_embed(), view=view, ephemeral=True)


voice_group = app_commands.Group(name='voice', description='Configure temporary voice rooms.', guild_only=True)

@voice_group.command(name='status', description='Show the configured temporary voice room creator channel.')
async def tempvoice_status(interaction: discord.Interaction):
    hub_id = gcfg(interaction.guild.id).get('tempvoice_hub_id')
    hub = interaction.guild.get_channel(hub_id) if hub_id else None
    if isinstance(hub, discord.VoiceChannel):
        message = f'Temporary rooms are active. Members join {hub.mention} to create a private room.'
    else:
        message = 'Temporary rooms are not configured yet. Choose a room creator channel on the NEXUS website dashboard → Voice.'
    await send_module_interaction(interaction, message, ephemeral=True)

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

@security_group.command(name='status', description='Show anti-nuke alert configuration and protection status.')
async def antinuke_status(interaction: discord.Interaction):
    alert_id = gcfg(interaction.guild.id).get('antinuke_log_id')
    channel = interaction.guild.get_channel(alert_id) if alert_id else None
    if isinstance(channel, discord.TextChannel):
        message = f'🛡️ Security alert routing is configured for {channel.mention}. Manage the destination on the NEXUS website dashboard → Security.'
    else:
        message = 'Security alerts are not configured. Choose an alert channel on the NEXUS website dashboard → Security.'
    await send_module_interaction(interaction, message, ephemeral=True)

async def punish_nuker(guild: discord.Guild, offender: discord.Member, reason: str):
    if offender.id == guild.owner_id or offender.bot:
        return
    removable = [r for r in offender.roles if not r.is_default() and r.is_assignable()]
    try:
        if removable:
            await offender.remove_roles(*removable, reason=f'ANTI-NUKE: {reason}')
        action = 'Stripped all roles immediately.'
    except discord.Forbidden:
        action = 'Could not strip roles (drag NEXUS higher!).'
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
        await send_module_interaction(interaction, "You don't have permission to use **Jail member** in the Moderation Console.", ephemeral=True)
        return
    if member.bot or member.id == interaction.guild.owner_id:
        await send_module_interaction(interaction, 'That member cannot be jailed by this command.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    cfg = gcfg(guild.id)
    if not isinstance(cfg.get('jail'), dict):
        cfg['jail'] = {}
    j_cfg = cfg['jail']
    jailed_role = (guild.get_role(j_cfg['role_id']) if j_cfg.get('role_id') else None) or discord.utils.get(guild.roles, name='Jailed')
    if not jailed_role:
        jailed_role = await guild.create_role(name='Jailed', color=discord.Color.dark_grey(), reason='NEXUS jail role')
        track_created_role(guild.id, jailed_role.id)
    jail_channel = (guild.get_channel(j_cfg['jail_channel_id']) if j_cfg.get('jail_channel_id') else None) or discord.utils.get(guild.text_channels, name='jail-cell')
    if not jail_channel:
        jail_channel = await guild.create_text_channel('jail-cell', overwrites=channel_privacy.overwrites_for(guild, 'jail-cell', staff_roles_for(guild)), reason='NEXUS jail channel')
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
    await send_module_interaction(interaction, followup=True, content=f'🔒 **{member.mention} has been jailed** in {jail_channel.mention}. Their roles and Forum posts are preserved. Use **Release from jail** in the Moderation Console to restore their original channel access.' + (f"\n⚠️ I couldn't update these channels: {', '.join((discord.utils.escape_markdown(n) for n in failures[:8]))}." if failures else ''), ephemeral=True)
    await send_module_message(jail_channel, content=f'🔒 {member.mention}, you have been detained. **Reason:** {discord.utils.escape_markdown(reason)}', allowed_mentions=discord.AllowedMentions(users=True))
    jail_embed = discord.Embed(title='🔒 Member Jailed', description=f'**Member:** {member.mention} (`{member.id}`)\n**Moderator:** {interaction.user.mention} (`{interaction.user.id}`)\n**Reason:** {discord.utils.escape_markdown(reason)[:900]}', color=discord.Color.dark_grey(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    jail_embed.set_thumbnail(url=member.display_avatar.url)
    await _send_audit_log(guild, jail_embed)

@moderation_group.command(name='unjail', description='Release a jailed member and restore their original channel access.')
async def unjail(interaction: discord.Interaction, member: discord.Member):
    if not has_staff_access(interaction.user, 'jail'):
        await send_module_interaction(interaction, "You don't have permission to use **Release from jail** in the Moderation Console.", ephemeral=True)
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
    await send_module_interaction(interaction, followup=True, content=f'🔓 **{member.mention} has been released.** Their original channel permissions were restored ({restored_count} channel(s)).', ephemeral=True)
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

@bot.listen('on_socket_response')
async def nexus_trace_member_gateway(payload: dict):
    """Trace raw Discord member-add gateway packets before diagnosing welcome delivery."""
    if not isinstance(payload, dict) or payload.get('t') != 'GUILD_MEMBER_ADD':
        return
    data = payload.get('d') or {}
    guild_id = data.get('guild_id')
    user = data.get('user') or {}
    print(
        f"[WELCOME TRACE] Discord gateway sent GUILD_MEMBER_ADD: guild={guild_id} "
        f"member={user.get('id')} username={user.get('username')!r}",
        flush=True,
    )



_verification_challenges: dict[tuple[int, int], dict] = {}


class VerificationAnswerModal(discord.ui.Modal):
    def __init__(self, guild_id: int, member_id: int):
        super().__init__(title='Server verification', timeout=600)
        self.guild_id, self.member_id = guild_id, member_id
        self.answer = discord.ui.TextInput(label='Your answer', placeholder='Type your answer here…', max_length=500, required=True)
        self.add_item(self.answer)

    async def on_submit(self, interaction: discord.Interaction):
        key = (self.guild_id, self.member_id)
        state = _verification_challenges.get(key)
        if not state or state.get('expires_at', 0) < time.time():
            _verification_challenges.pop(key, None)
            await interaction.response.send_message('This verification expired. Press Verify on the server panel to try again.', ephemeral=True)
            return
        submitted = ' '.join(str(self.answer.value).casefold().split())
        accepted = {' '.join(str(value).casefold().split()) for value in state.get('accepted_answers', [])}
        if submitted not in accepted:
            state['attempts'] = int(state.get('attempts', 0)) + 1
            remaining = max(0, int(state.get('max_attempts', 3)) - state['attempts'])
            if remaining <= 0:
                _verification_challenges.pop(key, None)
                await interaction.response.send_message('You have used all verification attempts. Please contact a server moderator.', ephemeral=True)
                return
            await interaction.response.send_message(
                f'❌ That answer was not accepted. {remaining} attempt(s) remaining. Try again below.',
                view=VerificationQuestionView(self.guild_id, self.member_id), ephemeral=True,
            )
            return
        state['passed'] = True
        await interaction.response.send_message(
            '**Answer accepted!** Click Verify below to finish joining the server.',
            view=VerificationPassedView(self.guild_id, self.member_id), ephemeral=True,
        )


class VerificationQuestionView(discord.ui.View):
    def __init__(self, guild_id: int, member_id: int):
        super().__init__(timeout=600)
        self.guild_id, self.member_id = guild_id, member_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.member_id:
            await interaction.response.send_message('This verification belongs to another member.', ephemeral=True)
            return False
        return True

    @discord.ui.button(label='Answer question', style=discord.ButtonStyle.primary)
    async def answer_question(self, interaction: discord.Interaction, button: discord.ui.Button):
        state = _verification_challenges.get((self.guild_id, self.member_id))
        if not state or state.get('expires_at', 0) < time.time():
            _verification_challenges.pop((self.guild_id, self.member_id), None)
            await interaction.response.send_message('This verification expired. Press Verify on the server panel to try again.', ephemeral=True)
            return
        await interaction.response.send_modal(VerificationAnswerModal(self.guild_id, self.member_id))


class VerificationPanelView(discord.ui.View):
    """Persistent public entry point; each member answers privately."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label='Verify', style=discord.ButtonStyle.success, custom_id='nexus:verification:panel')
    async def begin(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message('Open this panel inside the server you are joining.', ephemeral=True)
            return
        guild = interaction.guild
        settings = gcfg(guild.id).get('verification', {})
        if not isinstance(settings, dict) or not settings.get('enabled'):
            await interaction.response.send_message('Verification is not currently enabled. Please contact a server moderator.', ephemeral=True)
            return
        verified_id, unverified_id = settings.get('verified_role_id'), settings.get('unverified_role_id')
        verified = guild.get_role(int(verified_id)) if str(verified_id or '').isdigit() else None
        unverified = guild.get_role(int(unverified_id)) if str(unverified_id or '').isdigit() else None
        member = interaction.user
        if verified and verified in member.roles:
            await interaction.response.send_message('You are already verified. You are all set!', ephemeral=True)
            return
        if not verified or not unverified or not unverified.is_assignable():
            await interaction.response.send_message('Verification is not configured correctly. Please contact a server moderator.', ephemeral=True)
            return
        questions = settings.get('questions', [])
        valid_questions = [q for q in questions if isinstance(q, dict) and str(q.get('prompt', '')).strip() and isinstance(q.get('answers'), list) and any(str(x).strip() for x in q.get('answers', []))]
        if not valid_questions:
            await interaction.response.send_message('Server verification has no question configured yet. Please contact a moderator.', ephemeral=True)
            return
        try:
            if unverified not in member.roles:
                await member.add_roles(unverified, reason='NEXUS verification started from the shared panel')
            question = random.choice(valid_questions)
            key = (guild.id, member.id)
            _verification_challenges[key] = {
                'accepted_answers': [str(x).strip() for x in question['answers'] if str(x).strip()],
                'attempts': 0, 'max_attempts': int(settings.get('max_attempts', 3)),
                'passed': False, 'expires_at': time.time() + 600,
            }
            await interaction.response.send_message(
                embed=discord.Embed(
                    title='Server verification question',
                    description=str(question['prompt']).strip() + '\n\nType your answer using the button below. Answers are private.',
                    color=discord.Color.from_str('#376794'),
                ),
                view=VerificationQuestionView(guild.id, member.id), ephemeral=True,
            )
            print(f'[VERIFICATION] Private question issued: guild={guild.id} member={member.id}', flush=True)
        except Exception as exc:
            print(f'[VERIFICATION] Could not start question: guild={guild.id} member={member.id} error={type(exc).__name__}: {exc}', flush=True)
            message = 'I could not start verification right now. Please try again or contact a server moderator.'
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)

class NicknameAnswerModal(discord.ui.Modal):
    def __init__(self, guild_id: int, member_id: int, prompt: str):
        super().__init__(title='Choose your server nickname', timeout=300)
        self.guild_id = guild_id
        self.member_id = member_id
        self.nickname = discord.ui.TextInput(
            label=(prompt[:45] or 'Preferred nickname'),
            placeholder='Enter the nickname you want to use',
            max_length=32,
            required=True,
        )
        self.add_item(self.nickname)

    async def on_submit(self, interaction: discord.Interaction):
        if not interaction.guild or interaction.guild.id != self.guild_id or interaction.user.id != self.member_id:
            await interaction.response.send_message('This nickname form is not for your account.', ephemeral=True)
            return
        nickname = str(self.nickname.value).strip()
        if not nickname:
            await interaction.response.send_message('Please enter a nickname.', ephemeral=True)
            return
        try:
            await interaction.user.edit(nick=nickname, reason='Member selected preferred nickname during NEXUS onboarding')
            await interaction.response.send_message(f'Your server nickname is now **{discord.utils.escape_markdown(nickname)}**.', ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message('Your account was verified, but NEXUS cannot change your nickname. A moderator may need to move the bot role higher.', ephemeral=True)
        except discord.HTTPException:
            await interaction.response.send_message('Your nickname could not be updated. Please try again or ask a moderator.', ephemeral=True)


class NicknamePromptView(discord.ui.View):
    def __init__(self, guild_id: int, member_id: int, prompt: str):
        super().__init__(timeout=600)
        self.guild_id = guild_id
        self.member_id = member_id
        self.prompt = prompt

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.member_id:
            await interaction.response.send_message('This onboarding prompt belongs to another member.', ephemeral=True)
            return False
        return True

    @discord.ui.button(label='Choose nickname', style=discord.ButtonStyle.primary)
    async def choose_nickname(self, interaction: discord.Interaction, button: discord.ui.Button):
        modal = NicknameAnswerModal(self.guild_id, self.member_id, self.prompt)
        await interaction.response.send_modal(modal)


class VerificationPassedView(discord.ui.View):
    def __init__(self, guild_id: int, member_id: int):
        super().__init__(timeout=600)
        self.guild_id = guild_id
        self.member_id = member_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.member_id:
            await interaction.response.send_message('This verification belongs to another member.', ephemeral=True)
            return False
        return True

    @discord.ui.button(label='Verify', style=discord.ButtonStyle.success, custom_id='nexus:verification:complete')
    async def verify(self, interaction: discord.Interaction, button: discord.ui.Button):
        key = (self.guild_id, self.member_id)
        state = _verification_challenges.get(key)
        if not state or not state.get('passed') or state.get('expires_at', 0) < time.time():
            await interaction.response.send_message('Answer the verification question first, then try Verify again.', ephemeral=True)
            return
        guild = bot.get_guild(self.guild_id)
        if guild is None:
            await interaction.response.send_message('I could not find this server. Please contact a moderator.', ephemeral=True)
            return
        # Acknowledge the component immediately. Role edits and cloud saves can
        # take longer than Discord's 3-second interaction deadline.
        await interaction.response.defer()
        try:
            member = guild.get_member(self.member_id) or await guild.fetch_member(self.member_id)
            cfg = gcfg(guild.id)
            settings = cfg.get('verification', {})
            verified_id = settings.get('verified_role_id')
            unverified_id = settings.get('unverified_role_id')
            verified_role = guild.get_role(int(verified_id)) if str(verified_id or '').isdigit() else None
            unverified_role = guild.get_role(int(unverified_id)) if str(unverified_id or '').isdigit() else None
            if not verified_role or not verified_role.is_assignable():
                raise RuntimeError('The verified role is missing or cannot be assigned by NEXUS.')
            add_roles = [verified_role]
            for raw_id in cfg.get('auto_role_ids', []):
                role = guild.get_role(int(raw_id)) if str(raw_id).isdigit() else None
                if role and role.is_assignable() and role not in member.roles and role not in add_roles:
                    add_roles.append(role)
            backup_map = cfg.setdefault('member_role_backups', {})
            backup = backup_map.get(str(member.id), {})
            saved_role_ids = backup.get('role_ids', []) if isinstance(backup, dict) else []
            restored_ids = set()
            unavailable_ids = []
            for raw_id in saved_role_ids:
                try:
                    role_id = int(raw_id)
                except (TypeError, ValueError):
                    continue
                role = guild.get_role(role_id)
                if role is None or role.is_default() or role.managed or role.id in {verified_role.id, unverified_role.id if unverified_role else 0}:
                    continue
                if role.is_assignable():
                    if role not in member.roles and role not in add_roles:
                        add_roles.append(role)
                    restored_ids.add(str(role.id))
                else:
                    unavailable_ids.append(str(role.id))
            await member.add_roles(*[role for role in add_roles if role not in member.roles], reason='NEXUS CAPTCHA verification completed; restore saved member roles')
            if unverified_role and unverified_role in member.roles:
                await member.remove_roles(unverified_role, reason='NEXUS CAPTCHA verification completed')
            if isinstance(backup, dict):
                if unavailable_ids:
                    backup['role_ids'] = unavailable_ids
                else:
                    backup_map.pop(str(member.id), None)
            cloud_save = save_config(config)
            if cloud_save is not None:
                await asyncio.wrap_future(cloud_save)
            _verification_challenges.pop(key, None)
            await interaction.edit_original_response(
                content=(f'**Verification complete.** Welcome to {guild.name}!\n\n{settings.get("nickname_prompt", "What would you like your server nickname to be?")}' if settings.get('nickname_enabled') else f'**Verification complete.** Welcome to {guild.name}!'),
                view=(NicknamePromptView(guild.id, member.id, str(settings.get('nickname_prompt') or 'What would you like your server nickname to be?')) if settings.get('nickname_enabled') else None),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            print(f'[VERIFICATION] Member verified: guild={guild.id} member={member.id}', flush=True)
        except Exception as exc:
            print(f'[VERIFICATION] Completion failed for guild={self.guild_id} member={self.member_id}: {type(exc).__name__}: {exc}', flush=True)
            if interaction.response.is_done():
                await interaction.followup.send('Verification could not be completed. Please contact a server moderator.', ephemeral=True)
            else:
                await interaction.response.send_message('Verification could not be completed. Please contact a server moderator.', ephemeral=True)


async def _sync_unverified_channel_access(guild: discord.Guild, settings: dict | None = None):
    """Apply and verify channel overwrites for the unverified role."""
    cfg = gcfg(guild.id)
    settings = settings if isinstance(settings, dict) else cfg.get('verification', {})
    welcome = cfg.get('welcome', {}) if isinstance(cfg.get('welcome'), dict) else {}
    raw_role_id = settings.get('unverified_role_id') if isinstance(settings, dict) else None
    role = guild.get_role(int(raw_role_id)) if str(raw_role_id or '').isdigit() else None
    if role is None:
        return {'updated': 0, 'warning': 'The unverified role is not configured.'}

    bot_member = guild.me
    if not bot_member or not bot_member.guild_permissions.manage_channels:
        return {'updated': 0, 'warning': 'NEXUS needs Manage Channels permission to edit channel overwrites.'}
    if settings.get('enabled') and role.permissions.administrator:
        return {'updated': 0, 'warning': 'The Unverified role has Administrator permission, which bypasses all channel restrictions. Remove Administrator from that role.'}

    snapshots = cfg.setdefault('verification_channel_overwrites', {})
    if not settings.get('enabled'):
        restored = 0
        failures = []
        for raw_channel_id, snapshot in list(snapshots.items()):
            channel = guild.get_channel(int(raw_channel_id)) if str(raw_channel_id).isdigit() else None
            if channel is None:
                continue
            try:
                if snapshot.get('was_none', False):
                    await channel.set_permissions(role, overwrite=None, reason='NEXUS verification disabled: restore original channel access')
                else:
                    allow = discord.Permissions(int(snapshot.get('allow', 0)))
                    deny = discord.Permissions(int(snapshot.get('deny', 0)))
                    await channel.set_permissions(role, overwrite=discord.PermissionOverwrite.from_pair(allow, deny), reason='NEXUS verification disabled: restore original channel access')
                restored += 1
            except (discord.Forbidden, discord.HTTPException) as exc:
                failures.append(f'{getattr(channel, "name", channel.id)}: {type(exc).__name__}')
                print(f'[VERIFICATION PERMS] Restore failed guild={guild.id} channel={channel.id} role={role.id}: {type(exc).__name__}: {exc}', flush=True)
        if not failures:
            cfg.pop('verification_channel_overwrites', None)
        warning = f'Could not restore {len(failures)} channel permission(s): ' + ', '.join(failures[:5]) if failures else None
        print(f'[VERIFICATION PERMS] Disabled guild={guild.id} role={role.id} restored={restored} failures={len(failures)}', flush=True)
        return {'updated': restored, 'warning': warning, 'failures': failures[:5]}

    allowed_ids = set()
    for raw_id in [settings.get('channel_id'), welcome.get('welcome_channel'), *(welcome.get('pinned_channels') or [])]:
        try:
            if raw_id not in (None, ''):
                allowed_ids.add(int(raw_id))
        except (TypeError, ValueError):
            continue

    # Keep the category visible only when it contains an approved channel.
    allowed_category_ids = {
        channel.category_id for channel in guild.text_channels
        if channel.id in allowed_ids and channel.category_id is not None
    }
    updated = 0
    failures = []
    for channel in guild.channels:
        snapshot_key = str(channel.id)
        if snapshot_key not in snapshots:
            previous = channel.overwrites_for(role)
            allow, deny = previous.pair()
            snapshots[snapshot_key] = {
                'was_none': role not in channel.overwrites,
                'allow': allow.value,
                'deny': deny.value,
            }

        is_allowed_text = isinstance(channel, discord.TextChannel) and channel.id in allowed_ids
        is_allowed_category = isinstance(channel, discord.CategoryChannel) and channel.id in allowed_category_ids
        overwrite = channel.overwrites_for(role)
        overwrite.view_channel = bool(is_allowed_text or is_allowed_category)
        if is_allowed_text:
            overwrite.read_message_history = True
            overwrite.send_messages = False
            overwrite.send_messages_in_threads = False
            overwrite.create_public_threads = False
            overwrite.create_private_threads = False
        try:
            await channel.set_permissions(
                role, overwrite=overwrite,
                reason='NEXUS verification: explicitly restrict unverified role to approved channels',
            )
            updated += 1
        except (discord.Forbidden, discord.HTTPException) as exc:
            failures.append(f'{getattr(channel, "name", channel.id)}: {type(exc).__name__}')
            print(f'[VERIFICATION PERMS] Apply failed guild={guild.id} channel={channel.id} role={role.id}: {type(exc).__name__}: {exc}', flush=True)

    warning = None
    if failures:
        warning = f'Updated {updated} channel(s), but {len(failures)} failed: ' + ', '.join(failures[:5])
    elif updated == 0:
        warning = 'No channels were found to update. Check that NEXUS can access this server’s channels.'
    print(
        f'[VERIFICATION PERMS] Applied guild={guild.id} role={role.id} '
        f'allowed_channels={sorted(allowed_ids)} updated={updated} failures={len(failures)}',
        flush=True,
    )
    return {'updated': updated, 'warning': warning, 'failures': failures[:5]}


async def _start_member_verification(member: discord.Member):
    cfg = gcfg(member.guild.id)
    settings = cfg.get('verification', {})
    if not isinstance(settings, dict) or not settings.get('enabled'):
        return
    guild = member.guild
    try:
        unverified_id = settings.get('unverified_role_id')
        verified_id = settings.get('verified_role_id')
        channel_id = settings.get('channel_id')
        unverified = guild.get_role(int(unverified_id)) if str(unverified_id or '').isdigit() else None
        verified = guild.get_role(int(verified_id)) if str(verified_id or '').isdigit() else None
        channel = guild.get_channel(int(channel_id)) if str(channel_id or '').isdigit() else None
        if not unverified or not verified or not isinstance(channel, discord.TextChannel):
            print(f'[VERIFICATION] Configuration incomplete for guild={guild.id}; member {member.id} was not processed.', flush=True)
            return
        if verified in member.roles:
            return
        if unverified not in member.roles:
            await member.add_roles(unverified, reason='NEXUS: awaiting CAPTCHA verification')
        print(f'[VERIFICATION] Member joined and is awaiting the shared panel: guild={guild.id} member={member.id} channel={channel.id}', flush=True)
    except discord.Forbidden:
        print(f'[VERIFICATION] Missing permissions while starting verification: guild={guild.id} member={member.id}', flush=True)
    except Exception as exc:
        print(f'[VERIFICATION] Could not start verification: guild={guild.id} member={member.id} error={type(exc).__name__}: {exc}', flush=True)


@bot.listen('on_member_join')
async def nexus_member_join_welcome(member: discord.Member):
    """Handle join roles and welcome delivery without replacing other gateway handlers."""
    guild = member.guild
    print(f'[WELCOME] Member join event received: guild={guild.id} member={member.id} username={member} members_intent={bot.intents.members}', flush=True)
    try:
        await _apply_join_roles(member)
    except Exception as role_exc:
        print(f'[ROLE RESTORE] Join role handling failed for {member.id} in {guild.id}: {type(role_exc).__name__}: {role_exc}', flush=True)
    try:
        await _start_member_verification(member)
    except Exception as verification_exc:
        print(f'[VERIFICATION] Join setup failed for {member.id} in {guild.id}: {type(verification_exc).__name__}: {verification_exc}', flush=True)

    try:
        cfg = gcfg(guild.id)
        w_cfg = cfg.get('welcome')
        if not isinstance(w_cfg, dict):
            print(f'[WELCOME] Skipped: no welcome configuration for guild={guild.id}.', flush=True)
            return
        channel_id = w_cfg.get('welcome_channel')
        if not w_cfg.get('enabled', True):
            print(f'[WELCOME] Skipped: welcome is disabled for guild={guild.id}.', flush=True)
            return
        if not channel_id:
            print(f'[WELCOME] Skipped: no welcome channel is saved for guild={guild.id}.', flush=True)
            return
        try:
            channel_id = int(channel_id)
        except (TypeError, ValueError):
            print(f'[WELCOME] Skipped: invalid saved channel ID for guild={guild.id}: {channel_id!r}.', flush=True)
            return
        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            print(f'[WELCOME] Skipped: saved channel {channel_id} is missing or is not a text channel in guild={guild.id}.', flush=True)
            return

        embed, image_file = await build_welcome_payload(member, guild, w_cfg)
        try:
            if image_file:
                await send_module_message(channel, content=member.mention, embed=embed, file=image_file, allowed_mentions=discord.AllowedMentions(users=True))
            else:
                await send_module_message(channel, content=member.mention, embed=embed, allowed_mentions=discord.AllowedMentions(users=True))
        except Exception as send_exc:
            # Custom module webhooks are optional. If identity/webhook delivery fails
            # for any reason, retry once using the bot's normal Discord identity.
            print(f'[WELCOME] Branded delivery failed in guild={guild.id} channel={channel.id}: {type(send_exc).__name__}: {send_exc}. Retrying as NEXUS.', flush=True)
            try:
                await channel.send(
                    content=member.mention,
                    embed=embed,
                    file=image_file if image_file else None,
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
                print(f'[WELCOME] Delivered using the normal NEXUS bot identity in guild={guild.id}.', flush=True)
            except Exception as fallback_exc:
                print(f'[WELCOME] Normal bot send also failed in guild={guild.id} channel={channel.id}: {type(fallback_exc).__name__}: {fallback_exc}', flush=True)
    except Exception as welcome_exc:
        print(f'[WELCOME] Join handler failed in guild={guild.id} member={member.id}: {type(welcome_exc).__name__}: {welcome_exc}', flush=True)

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
            await send_module_interaction(interaction, 'Welcome messages are not configured.', ephemeral=True)
            return
        cfg['welcome'] = None
        save_config(config)
        await send_module_interaction(interaction, 'Welcome messages have been disabled.', ephemeral=True)
        return
    if action == 'edit':
        if welcome_channel is None and (not w_cfg):
            await send_module_interaction(interaction, 'Choose a welcome channel to set up the welcome system.', ephemeral=True)
            return
        old = w_cfg or {}
        target = welcome_channel or interaction.guild.get_channel(old.get('welcome_channel'))
        if target is None:
            await send_module_interaction(interaction, 'The saved welcome channel no longer exists. Choose a new one.', ephemeral=True)
            return
        final_msg = message.replace('\n', '\n').strip() if message is not None else old.get('message', '**Hey {user}, welcome to {server}!**')
        if footer is None:
            final_footer = old.get('footer', 'Now we have **{count}** members')
        else:
            final_footer = '' if footer.strip().lower() == 'none' else footer.replace('\n', '\n').strip()
        new_color = hex_color.strip() if hex_color is not None else old.get('color')
        if new_color:
            try:
                _parse_hex_color(new_color)
            except Exception:
                await send_module_interaction(interaction, 'Invalid color. Use a hex value such as `#5865F2`.', ephemeral=True)
                return
        new_banner = banner_url.strip() if banner_url is not None else old.get('banner_url')
        if new_banner and (not re.match('^https?://', new_banner, re.I)):
            await send_module_interaction(interaction, 'The banner must be a direct `http://` or `https://` URL.', ephemeral=True)
            return
        cfg['welcome'] = {'welcome_channel': target.id, 'message': final_msg, 'footer': final_footer, 'pinned_channels': list(old.get('pinned_channels', [])), 'banner_url': new_banner, 'color': new_color, 'image_enabled': image_enabled if image_enabled is not None else old.get('image_enabled', True)}
        save_config(config)
        preview_embed, preview_file = await build_welcome_payload(interaction.user, interaction.guild, cfg['welcome'])
        await send_module_interaction(interaction, content=f'✅ Welcome card saved for {target.mention}. Preview:', embed=preview_embed, file=preview_file, ephemeral=True)
        return
    if not w_cfg:
        await send_module_interaction(interaction, 'Set up the welcome card first with `/welcome` → **Edit welcome card**.', ephemeral=True)
        return
    if action == 'add_channel':
        if pinned_channel is None:
            await send_module_interaction(interaction, 'Choose a helpful channel to add.', ephemeral=True)
            return
        pins = w_cfg.setdefault('pinned_channels', [])
        if pinned_channel.id not in pins:
            pins.append(pinned_channel.id)
        save_config(config)
        await send_module_interaction(interaction, content=f'Added {pinned_channel.mention} to the welcome card.', embed=build_welcome_embed(interaction.user, interaction.guild, w_cfg), ephemeral=True)
    elif action == 'remove_channel':
        if pinned_channel is None:
            await send_module_interaction(interaction, 'Choose the helpful channel to remove.', ephemeral=True)
            return
        pins = w_cfg.setdefault('pinned_channels', [])
        if pinned_channel.id not in pins:
            await send_module_interaction(interaction, 'That channel is not in the welcome card.', ephemeral=True)
            return
        pins.remove(pinned_channel.id)
        save_config(config)
        await send_module_interaction(interaction, content=f'Removed {pinned_channel.mention} from the welcome card.', embed=build_welcome_embed(interaction.user, interaction.guild, w_cfg), ephemeral=True)
    elif action == 'clear_channels':
        w_cfg['pinned_channels'] = []
        save_config(config)
        await send_module_interaction(interaction, 'Cleared all helpful channels from the welcome card.', embed=build_welcome_embed(interaction.user, interaction.guild, w_cfg), ephemeral=True)
    elif action == 'preview':
        preview_embed, preview_file = await build_welcome_payload(interaction.user, interaction.guild, w_cfg)
        await send_module_interaction(interaction, embed=preview_embed, file=preview_file, ephemeral=True)
    elif action == 'test':
        ch = interaction.guild.get_channel(w_cfg.get('welcome_channel'))
        if ch is None:
            await send_module_interaction(interaction, 'The saved welcome channel no longer exists. Edit the welcome card and choose another channel.', ephemeral=True)
            return
        try:
            preview_embed, preview_file = await build_welcome_payload(interaction.user, interaction.guild, w_cfg)
            if preview_file:
                await send_module_message(ch, content=interaction.user.mention, embed=preview_embed, file=preview_file)
            else:
                await send_module_message(ch, content=interaction.user.mention, embed=preview_embed)
        except discord.Forbidden:
            await send_module_interaction(interaction, 'I cannot send in the configured welcome channel. Check my channel permissions.', ephemeral=True)
            return
        await send_module_interaction(interaction, f'Test welcome sent in {ch.mention}.', ephemeral=True)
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
            await send_module_message(message.channel, content=f'👋 Welcome back {message.author.mention}, AFK removed!', delete_after=6, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException):
            pass
    for mentioned in message.mentions:
        info = cfg.get('afk_users', {}).get(str(mentioned.id))
        if mentioned.id != message.author.id and info:
            try:
                await send_module_message(message.channel, content=f"💤 **{mentioned.display_name}** is AFK: *{info.get('reason', 'AFK')}* (<t:{info.get('since', int(now))}:R>)", delete_after=10, allowed_mentions=discord.AllowedMentions.none())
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
    if not cfg.get('logging_enabled', True):
        return
    log_id = cfg.get('log_channel')
    log_ch = guild.get_channel(log_id) if log_id else discord.utils.get(guild.text_channels, name='mod-logs')
    if isinstance(log_ch, discord.TextChannel):
        try:
            if embed.title and (not embed.title.startswith('📋')):
                embed.title = f'📋 {embed.title}'[:256]
            await send_module_message(log_ch, embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

@bot.event
async def on_member_remove(member: discord.Member):
    if member.bot:
        return
    cfg = gcfg(member.guild.id)
    verification = cfg.get('verification', {})
    if isinstance(verification, dict) and verification.get('enabled'):
        unverified_id = str(verification.get('unverified_role_id') or '')
        verified_id = str(verification.get('verified_role_id') or '')
        saved_roles = [
            str(role.id) for role in member.roles
            if not role.is_default() and not role.managed
            and str(role.id) not in {unverified_id, verified_id}
        ]
        if saved_roles:
            cfg.setdefault('member_role_backups', {})[str(member.id)] = {
                'role_ids': saved_roles,
                'saved_at': int(time.time()),
            }
            cloud_save = save_config(config)
            if cloud_save is not None:
                try:
                    await asyncio.wrap_future(cloud_save)
                    print(f'[ROLE RESTORE] Saved {len(saved_roles)} role(s) for returning member {member.id} in guild {member.guild.id}.', flush=True)
                except Exception as exc:
                    print(f'[ROLE RESTORE] Could not persist roles for {member.id}: {type(exc).__name__}: {exc}', flush=True)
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
            await send_module_interaction(interaction, 'Only the person who opened this builder can navigate it.', ephemeral=True)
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
            await send_module_interaction(interaction, 'Pick a **📺 Channel slot** in Step 2 first!', ephemeral=True)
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
            await send_module_interaction(interaction, 'Pick a **🎭 Role slot** in Step 2 first!', ephemeral=True)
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
        return discord.Embed(title='⚙️ NEXUS Server Setup & Rebind Wizard', description=desc[:4000], color=discord.Color.blurple())

    @discord.ui.button(label='✅ Finish & Apply Setup', style=discord.ButtonStyle.success, row=4)
    async def finish_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            return
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        cfg = gcfg(guild.id)

        async def _get_or_make_role(skey: str, default_name: str, color: discord.Color=discord.Color.default(), mentionable: bool=False) -> discord.Role:
            if skey in self.role_binds and guild.get_role(self.role_binds[skey]):
                return guild.get_role(self.role_binds[skey])
            ex = discord.utils.get(guild.roles, name=default_name)
            if ex:
                return ex
            nr = await guild.create_role(name=default_name, color=color, mentionable=mentionable, reason='NEXUS /setup')
            track_created_role(guild.id, nr.id)
            return nr

        async def _get_or_make_ch(skey: str, default_name: str, ow: dict | None=None, cat: discord.CategoryChannel | None=None) -> discord.TextChannel:
            if skey in self.ch_binds and isinstance(guild.get_channel(self.ch_binds[skey]), discord.TextChannel):
                return guild.get_channel(self.ch_binds[skey])
            ex = discord.utils.get(guild.text_channels, name=default_name)
            if ex:
                await channel_privacy.lock_existing(ex, default_name)
                return ex
            nc = await guild.create_text_channel(default_name, category=cat, overwrites=ow or {}, reason='NEXUS /setup')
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
                    await send_module_message(tk_ch, embed=discord.Embed(title=t_cfg.get('title', '🎫 Support Tickets'), description=t_cfg.get('description', 'Select a category below.'), color=discord.Color.blurple()), view=t_view_cls(t_cfg.get('topics', ['General Support'])))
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
async def _restore_bot_application_nickname():
    # Undo the old module-identity feature's guild nickname edit.
    for guild in list(bot.guilds):
        member = guild.me
        identity = gcfg(guild.id).get('server_management_identity', {})
        configured_name = str(identity.get('display_name') or '').strip()
        if member and member.nick and configured_name and member.nick == configured_name:
            try:
                await member.edit(nick=None, reason='SERVER MANAGEMENT identity now uses webhooks only')
            except (discord.Forbidden, discord.HTTPException) as exc:
                print(f'[MODULE IDENTITY] Could not restore application nickname in {guild.id}: {type(exc).__name__}: {exc}', flush=True)

@bot.listen('on_ready')
async def _mahoraga_command_health_check():
    user = bot.user
    print(f"NEXUS management module connected: user={getattr(user, 'id', 'unknown')} guilds={len(bot.guilds)} latency_ms={(round(bot.latency * 1000) if bot.latency is not None else 'unknown')}", flush=True)


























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
        await send_module_message(ctx.channel, content=message, allowed_mentions=discord.AllowedMentions.none())
    except Exception as send_exc:
        print(f'Could not deliver prefix-command error response: {type(send_exc).__name__}: {send_exc}', flush=True)
_join_role_locks: dict[tuple[int, int], asyncio.Lock] = {}

async def _apply_join_roles(member: discord.Member):
    """Assign configured automatic roles to every new member."""
    cfg = gcfg(member.guild.id)
    verification = cfg.get('verification', {})
    if isinstance(verification, dict) and verification.get('enabled'):
        print(f'[AUTO ROLE] Deferred automatic roles for {member.id}: CAPTCHA verification is enabled.', flush=True)
        return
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

@app_commands.checks.has_permissions(manage_guild=True)
async def autorole_add(interaction: discord.Interaction, role: discord.Role):
    if interaction.guild is None:
        await send_module_interaction(interaction, 'Use this command inside a server.', ephemeral=True)
        return
    if role.is_default() or role.managed or (not role.is_assignable()) or (role.position >= interaction.guild.me.top_role.position):
        await send_module_interaction(interaction, 'I cannot assign that role. Move it below the NEXUS role and choose a normal server role.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    ids = cfg.setdefault('auto_role_ids', [])
    if role.id not in [int(x) for x in ids if str(x).isdigit()]:
        ids.append(role.id)
        save_config(config)
    await send_module_interaction(interaction, f'{role.mention} will be assigned automatically to new members.', ephemeral=True)

@app_commands.checks.has_permissions(manage_guild=True)
async def autorole_remove(interaction: discord.Interaction, role: discord.Role):
    if interaction.guild is None:
        await send_module_interaction(interaction, 'Use this command inside a server.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    cfg['auto_role_ids'] = [int(x) for x in cfg.get('auto_role_ids', []) if str(x).isdigit() and int(x) != role.id]
    save_config(config)
    await send_module_interaction(interaction, f'Removed {role.mention} from the new-member auto-role list.', ephemeral=True)

@app_commands.checks.has_permissions(manage_guild=True)
async def autorole_list(interaction: discord.Interaction):
    if interaction.guild is None:
        await send_module_interaction(interaction, 'Use this command inside a server.', ephemeral=True)
        return
    cfg = gcfg(interaction.guild.id)
    roles = [interaction.guild.get_role(int(x)) for x in cfg.get('auto_role_ids', []) if str(x).isdigit()]
    roles = [r for r in roles if r]
    await send_module_interaction(interaction, '**Automatic new-member roles:**\n' + ('\n'.join((r.mention for r in roles)) or 'None configured'), ephemeral=True)

logging_group = app_commands.Group(name='logging', description='Configure NEXUS moderation and server logs.', guild_only=True)
@logging_group.command(name='status', description='Show the configured server logging destination.')
@admin_or_owner_check()
async def logging_status(interaction: discord.Interaction):
    cfg = gcfg(interaction.guild.id)
    channel_id = cfg.get('log_channel')
    channel = interaction.guild.get_channel(int(channel_id)) if channel_id else None
    am_channel_id = cfg.get('automod_settings', {}).get('log_channel_id')
    am_channel = interaction.guild.get_channel(int(am_channel_id)) if am_channel_id else None
    await send_module_interaction(interaction, f"**Server logs:** {channel.mention if channel else 'Not configured'}\n**AutoMod logs:** {am_channel.mention if am_channel else 'Uses server log channel'}", ephemeral=True)

@logging_group.command(name='test', description='Send a test entry to the configured logging channel.')
@admin_or_owner_check()
async def logging_test(interaction: discord.Interaction):
    cfg = gcfg(interaction.guild.id)
    channel_id = cfg.get('log_channel')
    channel = interaction.guild.get_channel(int(channel_id)) if channel_id else None
    if not isinstance(channel, discord.TextChannel):
        return await send_module_interaction(interaction, 'Set the logging channel in the NEXUS website dashboard first.', ephemeral=True)
    try:
        await send_module_message(channel, embed=discord.Embed(title='NEXUS logging test', description=f'Log delivery is working. Requested by {interaction.user.mention}.', color=discord.Color.green(), timestamp=datetime.datetime.now(datetime.timezone.utc)))
    except (discord.Forbidden, discord.HTTPException) as exc:
        return await send_module_interaction(interaction, f'Could not send the test log: {exc}', ephemeral=True)
    await send_module_interaction(interaction, f'Test entry sent to {channel.mention}.', ephemeral=True)

@logging_group.command(name='setup', description='Choose or create the server moderation log channel.')
@admin_or_owner_check()
async def logging_setup(interaction: discord.Interaction, channel: discord.TextChannel | None=None):
    await interaction.response.defer(ephemeral=True)
    if channel is None:
        channel = discord.utils.get(interaction.guild.text_channels, name='mod-logs')
    try:
        if channel is None:
            channel = await interaction.guild.create_text_channel(
                'mod-logs', overwrites=channel_privacy.overwrites_for(interaction.guild, 'mod-logs', staff_roles_for(interaction.guild)), reason='NEXUS logging setup')
            track_created_channel(interaction.guild.id, channel.id)
        else:
            await channel_privacy.lock_existing(channel, 'mod-logs')
    except (discord.Forbidden, discord.HTTPException) as exc:
        return await send_module_interaction(interaction, followup=True, content=f'I could not make a private log channel: {setup_error_hint(exc)}', ephemeral=True)
    gcfg(interaction.guild.id)['log_channel'] = channel.id
    save_config(config)
    await send_module_interaction(interaction, followup=True, content=f'📋 Moderation logs will be sent to {channel.mention}.', ephemeral=True)

# Ticket setup is handled by the NEXUS website dashboard.
tickets_group.remove_command('setup')

# Logging destination setup is handled by the NEXUS website dashboard.
logging_group.remove_command('setup')

# Register the grouped module roots only after their child commands have
# been attached. Keeping the roots together also makes the per-guild command
# snapshot deterministic.

# Community tools: suggestions and lightweight reaction polls.
community_group = app_commands.Group(
    name='community',
    description='Suggestions, polls, and community participation tools.',
    guild_only=True
)


@community_group.command(name='suggest', description='Submit an idea for the server.')
async def community_suggest(interaction: discord.Interaction, idea: str):
    idea = idea.strip()
    if len(idea) < 8 or len(idea) > 1500:
        await send_module_interaction(interaction, 
            'Suggestions must be between 8 and 1,500 characters.',
            ephemeral=True
        )
        return
    cfg = gcfg(interaction.guild.id)
    community_cfg = cfg.setdefault('community_config', {})
    channel_id = community_cfg.get('suggestion_channel_id')
    channel = None
    if channel_id:
        try:
            channel = interaction.guild.get_channel(int(channel_id))
            if channel is None:
                channel = await interaction.guild.fetch_channel(int(channel_id))
        except (TypeError, ValueError, discord.NotFound, discord.Forbidden, discord.HTTPException):
            channel = None
    if not isinstance(channel, discord.TextChannel):
        await send_module_interaction(interaction, 
            'The suggestions channel is not configured or is no longer available. A server administrator should reselect it in the NEXUS dashboard and save.',
            ephemeral=True
        )
        return
    embed = discord.Embed(
        title='💡 Community Suggestion',
        description=idea,
        color=discord.Color.blurple(),
        timestamp=datetime.datetime.now(datetime.timezone.utc)
    )
    embed.set_author(
        name=f'Submitted by {interaction.user.display_name}',
        icon_url=interaction.user.display_avatar.url
    )
    embed.set_footer(text=f'NEXUS_SUGGESTION|{interaction.user.id}')
    await interaction.response.defer(ephemeral=True)
    try:
        message = await send_module_message(channel, embed=embed)
        await message.add_reaction('👍')
        await message.add_reaction('👎')
    except (discord.Forbidden, discord.HTTPException, RuntimeError) as exc:
        print(
            f'Community suggestion delivery failed: guild={interaction.guild.id} '
            f'channel={channel.id} error={type(exc).__name__}: {exc}',
            flush=True
        )
        await send_module_interaction(interaction, followup=True, 
            content='I could not publish that suggestion. Check my View Channel, Send Messages, Embed Links, and Add Reactions permissions.',
            ephemeral=True
        )
        return
    await send_module_interaction(interaction, followup=True, 
        content=f'✅ Your suggestion was posted in {channel.mention}.',
        ephemeral=True
    )


@community_group.command(name='poll', description='Create a simple reaction-voting poll.')
@app_commands.describe(
    question='What should members vote on?',
    options='Enter 2–5 choices separated with | (for example: Red | Blue | Green)'
)
async def community_poll(interaction: discord.Interaction, question: str, options: str):
    question = question.strip()
    choices = [part.strip() for part in options.split('|') if part.strip()]
    if not question or len(question) > 220:
        await send_module_interaction(interaction, 'The poll question must be 1–220 characters.', ephemeral=True)
        return
    if not 2 <= len(choices) <= 5 or any(len(choice) > 80 for choice in choices):
        await send_module_interaction(interaction, 
            'Provide 2–5 choices, separated with |. Each choice can be up to 80 characters.',
            ephemeral=True
        )
        return
    if len({choice.casefold() for choice in choices}) != len(choices):
        await send_module_interaction(interaction, 'Each poll choice must be different.', ephemeral=True)
        return
    number_emojis = ['1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣']
    embed = discord.Embed(
        title=f'📊 {question}',
        description='\n'.join(f'{number_emojis[index]}  {choice}' for index, choice in enumerate(choices)),
        color=discord.Color.blurple(),
        timestamp=datetime.datetime.now(datetime.timezone.utc)
    )
    embed.set_footer(text=f'Poll by {interaction.user.display_name} • React with one choice to vote')
    await interaction.response.defer(ephemeral=True)
    try:
        message = await send_module_message(interaction.channel, embed=embed)
        for emoji in number_emojis[:len(choices)]:
            await message.add_reaction(emoji)
    except (discord.Forbidden, discord.HTTPException, RuntimeError) as exc:
        print(
            f'Community poll delivery failed: guild={interaction.guild.id} '
            f'channel={interaction.channel_id} error={type(exc).__name__}: {exc}',
            flush=True
        )
        await send_module_interaction(interaction, followup=True, 
            content='I could not publish the poll. Check my Send Messages, Embed Links, and Add Reactions permissions.',
            ephemeral=True
        )
        return
    await send_module_interaction(interaction, followup=True, content=f'📊 Poll created in {interaction.channel.mention}.', ephemeral=True)


@community_group.command(name='announce', description='Publish a formatted announcement in a chosen channel.')
@app_commands.checks.has_permissions(manage_messages=True)
async def community_announce(interaction: discord.Interaction, channel: discord.TextChannel, title: app_commands.Range[str, 1, 180], message: app_commands.Range[str, 1, 1800], ping_everyone: bool=False):
    if ping_everyone and not interaction.user.guild_permissions.mention_everyone:
        return await send_module_interaction(interaction, 'You need the Mention Everyone permission to enable this ping.', ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    embed = discord.Embed(title=title, description=message, color=discord.Color.blurple(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    embed.set_footer(text=f'Posted by {interaction.user.display_name}')
    try:
        await send_module_message(channel, embed=embed, content='@everyone' if ping_everyone else None, allowed_mentions=discord.AllowedMentions(everyone=ping_everyone, roles=False, users=False))
    except (discord.Forbidden, discord.HTTPException) as exc:
        return await send_module_interaction(interaction, followup=True, content=f'Could not publish the announcement: {exc}', ephemeral=True)
    await send_module_interaction(interaction, followup=True, content=f'Announcement published in {channel.mention}.', ephemeral=True)

@community_group.command(name='review', description='Approve or decline a member suggestion.')
@app_commands.checks.has_permissions(manage_messages=True)
@app_commands.choices(action=[
    app_commands.Choice(name='Approve', value='approved'),
    app_commands.Choice(name='Decline', value='declined')
])
async def community_review(
    interaction: discord.Interaction,
    message_id: str,
    action: app_commands.Choice[str],
    note: str | None = None
):
    cfg = gcfg(interaction.guild.id)
    community_cfg = cfg.setdefault('community_config', {})
    channel_id = community_cfg.get('suggestion_channel_id')
    channel = None
    if channel_id:
        try:
            channel = interaction.guild.get_channel(int(channel_id))
            if channel is None:
                channel = await interaction.guild.fetch_channel(int(channel_id))
        except (TypeError, ValueError, discord.NotFound, discord.Forbidden, discord.HTTPException):
            channel = None
    if not isinstance(channel, discord.TextChannel):
        await send_module_interaction(interaction, 'The suggestions channel is not configured or is no longer available. Reselect it in the NEXUS dashboard and save.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        target_id = int(message_id)
        message = await channel.fetch_message(target_id)
    except (ValueError, discord.NotFound):
        await send_module_interaction(interaction, followup=True, content='I could not find that suggestion message in the configured channel.', ephemeral=True)
        return
    except discord.Forbidden:
        await send_module_interaction(interaction, followup=True, content='I need View Channel and Read Message History in the suggestion channel.', ephemeral=True)
        return
    if not message.embeds or not (message.embeds[0].footer.text or '').startswith('NEXUS_SUGGESTION|'):
        await send_module_interaction(interaction, followup=True, content='That message is not a NEXUS suggestion.', ephemeral=True)
        return
    embed = message.embeds[0].copy()
    embed.color = discord.Color.green() if action.value == 'approved' else discord.Color.red()
    embed.add_field(
        name='Staff decision',
        value=f'**{action.value.title()}**' + (f'\n{note[:500]}' if note else ''),
        inline=False
    )
    embed.set_footer(text=f'Reviewed by {interaction.user.display_name} • NEXUS')
    try:
        await message.edit(embed=embed)
    except discord.Forbidden:
        await send_module_interaction(interaction, followup=True, content='I need Manage Messages to update that suggestion.', ephemeral=True)
        return
    except discord.HTTPException:
        await send_module_interaction(interaction, followup=True, content='Discord could not update that suggestion. Try again shortly.', ephemeral=True)
        return
    await send_module_interaction(interaction, followup=True, 
        content=f'✅ Suggestion marked **{action.value}**.',
        ephemeral=True
    )




# Interactive command hubs: keep the Discord command list short while retaining
# the existing command callbacks and their permission checks.
_PANEL_FIELD_LABELS = {
    'in_time': 'Starts in',
    'channel': 'Post in channel',
    'role': 'Role',
    'member': 'Member',
    'user': 'Member',
    'reason': 'Reason',
    'duration': 'Duration',
    'title': 'Title',
    'description': 'Description',
    'message_id': 'Message ID',
    'note': 'Staff note',
}


class _GroupActionModal(discord.ui.Modal):
    def __init__(self, command, author_id: int, preset_values: dict | None = None):
        self.command = command
        self.author_id = author_id
        self.preset_values = dict(preset_values or {})
        self.inputs = {}
        super().__init__(title=(command.name.replace('_', ' ').title() + ' • NEXUS')[:45], timeout=300)
        entity_types = {
            discord.AppCommandOptionType.user,
            discord.AppCommandOptionType.role,
            discord.AppCommandOptionType.channel,
        }
        for parameter in command.parameters:
            if parameter.type in entity_types or parameter.name in self.preset_values:
                continue
            if len(self.inputs) >= 5:
                break
            label = _PANEL_FIELD_LABELS.get(parameter.name, parameter.name.replace('_', ' ').title())[:45]
            description = (parameter.description or f'Enter {label.lower()}.')[:100]
            required = bool(parameter.required)
            max_length = 4000 if parameter.type == discord.AppCommandOptionType.string else 100
            field = discord.ui.TextInput(
                label=label, placeholder=description, required=required,
                max_length=max_length, style=discord.TextStyle.paragraph
                if parameter.type == discord.AppCommandOptionType.string and max_length > 500
                else discord.TextStyle.short
            )
            self.inputs[parameter.name] = field
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            return await send_module_interaction(interaction, 'This panel belongs to another user. Run the command again to open your own.', ephemeral=True)
        text_parameters = [
            p for p in self.command.parameters
            if p.type not in {
                discord.AppCommandOptionType.user,
                discord.AppCommandOptionType.role,
                discord.AppCommandOptionType.channel,
            }
        ]
        if len(self.inputs) != len(text_parameters):
            return await send_module_interaction(interaction, 'This action has too many text inputs for the quick panel. Use the matching slash command directly.', ephemeral=True)
        values = dict(self.preset_values)
        try:
            for parameter in text_parameters:
                raw = str(self.inputs[parameter.name].value).strip()
                if not raw:
                    if parameter.required:
                        raise ValueError(f'{parameter.name.replace("_", " ").title()} is required.')
                    continue
                kind = parameter.type
                if kind == discord.AppCommandOptionType.string:
                    if parameter.choices:
                        choice = next((choice for choice in parameter.choices if raw.casefold() in {str(choice.name).casefold(), str(choice.value).casefold()}), None)
                        if choice is None:
                            allowed = ', '.join(choice.name for choice in parameter.choices)
                            raise ValueError(f'{parameter.name.replace("_", " ").title()}: choose one of {allowed}.')
                        values[parameter.name] = choice.value
                    else:
                        values[parameter.name] = raw
                elif kind == discord.AppCommandOptionType.integer:
                    try:
                        values[parameter.name] = int(raw)
                    except ValueError:
                        raise ValueError(f'{parameter.name.replace("_", " ").title()} must be a whole number.')
                elif kind == discord.AppCommandOptionType.number:
                    try:
                        values[parameter.name] = float(raw)
                    except ValueError:
                        raise ValueError(f'{parameter.name.replace("_", " ").title()} must be a number.')
                elif kind == discord.AppCommandOptionType.boolean:
                    if raw.casefold() not in {'true', 'false', 'yes', 'no', '1', '0'}:
                        raise ValueError(f'{parameter.name.replace("_", " ").title()} must be true or false.')
                    values[parameter.name] = raw.casefold() in {'true', 'yes', '1'}
                else:
                    values[parameter.name] = raw
        except (ValueError, TypeError, discord.NotFound, discord.HTTPException) as exc:
            return await send_module_interaction(interaction, f'Please check the values: {exc}', ephemeral=True)

        for check in self.command.checks:
            try:
                passed = await discord.utils.maybe_coroutine(check, interaction)
            except Exception:
                passed = False
            if not passed:
                return await send_module_interaction(interaction, 'You do not have permission to use this action.', ephemeral=True)
        try:
            await self.command.callback(interaction, **values)
        except discord.app_commands.AppCommandError as exc:
            if not interaction.response.is_done():
                await send_module_interaction(interaction, f'This action could not run: {exc}', ephemeral=True)
            else:
                await send_module_interaction(interaction, followup=True, content=f'This action could not run: {exc}', ephemeral=True)
        except Exception as exc:
            print(f'NEXUS panel action failed ({self.command.name}): {type(exc).__name__}: {exc}', flush=True)
            message = f'This action failed ({type(exc).__name__}). Check the server console logs for details.'
            if not interaction.response.is_done():
                await send_module_interaction(interaction, message, ephemeral=True)
            else:
                await send_module_interaction(interaction, followup=True, content=message, ephemeral=True)


class _GroupEntitySelectView(discord.ui.View):
    def __init__(self, command, author_id: int):
        super().__init__(timeout=300)
        self.command = command
        self.author_id = author_id
        self.selected_values = {}
        self.entity_parameters = [
            parameter for parameter in command.parameters
            if parameter.type in {
                discord.AppCommandOptionType.user,
                discord.AppCommandOptionType.role,
                discord.AppCommandOptionType.channel,
            }
        ]
        for parameter in self.entity_parameters:
            if len(self.children) >= 4:
                break
            placeholder = f'Select {parameter.name.replace("_", " ")}'[:150]
            minimum = 1 if parameter.required else 0
            if parameter.type == discord.AppCommandOptionType.role:
                control = discord.ui.RoleSelect(placeholder=placeholder, min_values=minimum, max_values=1)
            elif parameter.type == discord.AppCommandOptionType.channel:
                allowed_types = getattr(parameter, 'channel_types', None)
                select_kwargs = {'placeholder': placeholder, 'min_values': minimum, 'max_values': 1}
                if allowed_types:
                    select_kwargs['channel_types'] = allowed_types
                control = discord.ui.ChannelSelect(**select_kwargs)
            else:
                control = discord.ui.UserSelect(placeholder=placeholder, min_values=minimum, max_values=1)
            control.callback = self._make_select_callback(parameter.name, control)
            self.add_item(control)
        self.add_item(_GroupEntityContinueButton(self))

    def _make_select_callback(self, name, control):
        async def callback(interaction: discord.Interaction):
            values = getattr(control, 'values', [])
            if values:
                self.selected_values[name] = values[0]
            else:
                self.selected_values.pop(name, None)
            await interaction.response.defer(ephemeral=True)
        return callback

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await send_module_interaction(interaction, 'This action panel belongs to another user.', ephemeral=True)
            return False
        return True


class _GroupEntityContinueButton(discord.ui.Button):
    def __init__(self, parent: _GroupEntitySelectView):
        super().__init__(label='Continue', style=discord.ButtonStyle.primary)
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction):
        missing = [
            parameter.name.replace('_', ' ').title()
            for parameter in self.parent_view.entity_parameters
            if parameter.required and parameter.name not in self.parent_view.selected_values
        ]
        if missing:
            return await send_module_interaction(
                interaction,
                'Choose: ' + ', '.join(missing) + '.',
                ephemeral=True
            )
        if len(self.parent_view.entity_parameters) != len(self.parent_view.children) - 1:
            return await send_module_interaction(interaction, 'This action has too many channel, role, or member selectors for the quick panel. Use its slash command directly.', ephemeral=True)
        remaining = [
            p for p in self.parent_view.command.parameters
            if p.type not in {
                discord.AppCommandOptionType.user,
                discord.AppCommandOptionType.role,
                discord.AppCommandOptionType.channel,
            }
        ]
        if not remaining:
            for check in self.parent_view.command.checks:
                try:
                    passed = await discord.utils.maybe_coroutine(check, interaction)
                except Exception:
                    passed = False
                if not passed:
                    return await send_module_interaction(interaction, 'You do not have permission to use this action.', ephemeral=True)
            try:
                await self.parent_view.command.callback(interaction, **self.parent_view.selected_values)
            except Exception as exc:
                print(f'NEXUS panel action failed ({self.parent_view.command.name}): {type(exc).__name__}: {exc}', flush=True)
                message = f'This action failed ({type(exc).__name__}). Check the server console logs for details.'
                if not interaction.response.is_done():
                    await send_module_interaction(interaction, message, ephemeral=True)
                else:
                    await send_module_interaction(interaction, followup=True, content=message, ephemeral=True)
            return
        await interaction.response.send_modal(
            _GroupActionModal(
                self.parent_view.command,
                self.parent_view.author_id,
                self.parent_view.selected_values
            )
        )


async def _begin_group_action(interaction: discord.Interaction, command, author_id: int):
    entity_parameters = [
        parameter for parameter in command.parameters
        if parameter.type in {
            discord.AppCommandOptionType.user,
            discord.AppCommandOptionType.role,
            discord.AppCommandOptionType.channel,
        }
    ]
    if entity_parameters:
        return await interaction.response.send_message(
            'Choose the channel, role, or member below, then select **Continue** for the remaining details.',
            view=_GroupEntitySelectView(command, author_id),
            ephemeral=True
        )
    return await interaction.response.send_modal(_GroupActionModal(command, author_id))


class _GroupActionSelect(discord.ui.Select):
    def __init__(self, group, page: int = 0):
        self.group = group
        self.page = page
        # Setup belongs in the website dashboard; Discord panels expose actions only.
        actions = [cmd for cmd in group.commands if cmd.name != 'setup']
        self.pages = max(1, math.ceil(len(actions) / 25))
        subset = actions[page * 25:(page + 1) * 25]
        options = [
            discord.SelectOption(
                label=cmd.name.replace('_', ' ').title()[:100],
                value=cmd.name,
                description=(cmd.description or 'Open this action')[:100]
            ) for cmd in subset
        ]
        super().__init__(placeholder=f'Choose an action • Page {page + 1}/{self.pages}', min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        command = next((cmd for cmd in self.group.commands if cmd.name == self.values[0] and cmd.name != 'setup'), None)
        if command is None:
            return await send_module_interaction(interaction, 'That action is no longer available. Reopen the panel.', ephemeral=True)
        if len(command.parameters) == 0:
            for check in command.checks:
                passed = await discord.utils.maybe_coroutine(check, interaction)
                if not passed:
                    return await send_module_interaction(interaction, 'You do not have permission to use this action.', ephemeral=True)
            try:
                await command.callback(interaction)
            except Exception as exc:
                print(f'NEXUS panel action failed ({command.name}): {type(exc).__name__}: {exc}', flush=True)
                if not interaction.response.is_done():
                    await send_module_interaction(interaction, 'That action failed. Check the bot logs for details.', ephemeral=True)
                else:
                    await send_module_interaction(interaction, followup=True, content='That action failed. Check the bot logs for details.', ephemeral=True)
            return
        await _begin_group_action(interaction, command, interaction.user.id)


class _GroupPanelView(discord.ui.View):
    def __init__(self, group, owner_id: int):
        super().__init__(timeout=300)
        self.group = group
        self.owner_id = owner_id
        self.page = 0
        self.add_item(_GroupActionSelect(group, self.page))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await send_module_interaction(interaction, 'This control panel belongs to another user. Run the command again to open your own.', ephemeral=True)
            return False
        return True


async def _open_group_panel(interaction: discord.Interaction, group, title: str, description: str):
    embed = discord.Embed(title=f'✦ {title}', description=description, color=discord.Color.blurple())
    embed.set_footer(text='Select an action below • Configuration changes are permission-checked')
    await send_module_interaction(interaction, embed=embed, view=_GroupPanelView(group, interaction.user.id), ephemeral=True)


@app_commands.command(name='moderation', description='Open the moderation action panel.')
@app_commands.guild_only()
async def moderation_control_panel(interaction: discord.Interaction):
    await _open_group_panel(interaction, moderation_group, 'Moderation', 'Warnings, member actions, channel controls, staff notes, and reports.')

@app_commands.command(name='utility', description='Open the server utility panel.')
@app_commands.guild_only()
async def utility_control_panel(interaction: discord.Interaction):
    await _open_group_panel(interaction, utility_group, 'Utilities', 'Quick member, role, channel, and server information tools.')

@app_commands.command(name='community', description='Open the community tools panel.')
@app_commands.guild_only()
async def community_control_panel(interaction: discord.Interaction):
    await _open_group_panel(interaction, community_group, 'Community', 'Suggestions, polls, announcements, and staff review tools.')

@app_commands.command(name='events', description='Open the server events panel.')
@app_commands.guild_only()
async def events_control_panel(interaction: discord.Interaction):
    await _open_group_panel(interaction, events_group, 'Events', 'Schedule, review, and cancel server events.')

@app_commands.command(name='logging', description='Open the server logging panel.')
@app_commands.guild_only()
async def logging_control_panel(interaction: discord.Interaction):
    await _open_group_panel(interaction, logging_group, 'Logging', 'Check the configured destinations and send a test entry. Set destinations in the NEXUS website dashboard.')

@app_commands.command(name='tickets', description='Open the support ticket control panel.')
@app_commands.guild_only()
async def tickets_control_panel(interaction: discord.Interaction):
    await _open_group_panel(interaction, tickets_group, 'Tickets', 'Manage active tickets and staff access. Configure the ticket panel and its settings in the NEXUS website dashboard.')


class _WelcomeEditModal(discord.ui.Modal, title='Edit welcome card'):
    welcome_channel = discord.ui.TextInput(label='Welcome channel ID (optional)', required=False, max_length=25, placeholder='Leave blank to keep the current channel')
    message = discord.ui.TextInput(label='Greeting message (optional)', required=False, max_length=1000, style=discord.TextStyle.paragraph, placeholder='Supports {user}, {username}, {server}, {count}')
    footer = discord.ui.TextInput(label='Footer (optional)', required=False, max_length=200, placeholder="Enter none to hide the footer")
    banner_url = discord.ui.TextInput(label='Banner image URL (optional)', required=False, max_length=500)
    hex_color = discord.ui.TextInput(label='Embed color (optional)', required=False, max_length=7, placeholder='#5865F2')

    def __init__(self, owner_id: int):
        super().__init__(timeout=300)
        self.owner_id = owner_id

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            return await send_module_interaction(interaction, 'This panel belongs to another user.', ephemeral=True)
        channel = None
        raw_channel = self.welcome_channel.value.strip()
        if raw_channel:
            try:
                channel = interaction.guild.get_channel(int(re.sub(r'\D', '', raw_channel)))
            except (TypeError, ValueError):
                channel = None
            if not isinstance(channel, discord.TextChannel):
                return await send_module_interaction(interaction, 'Choose a valid text-channel ID.', ephemeral=True)
        await welcome_command.callback(interaction, 'edit', welcome_channel=channel,
            message=self.message.value or None, footer=self.footer.value or None,
            banner_url=self.banner_url.value or None, hex_color=self.hex_color.value or None)


class _WelcomeChannelModal(discord.ui.Modal):
    channel_id = discord.ui.TextInput(label='Channel ID', placeholder='Paste the channel ID', max_length=25)

    def __init__(self, owner_id: int, action: str):
        self.owner_id = owner_id
        self.action = action
        super().__init__(title='Add helpful channel' if action == 'add_channel' else 'Remove helpful channel', timeout=300)

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            return await send_module_interaction(interaction, 'This panel belongs to another user.', ephemeral=True)
        try:
            channel = interaction.guild.get_channel(int(re.sub(r'\D', '', self.channel_id.value)))
        except (TypeError, ValueError):
            channel = None
        if not isinstance(channel, discord.TextChannel):
            return await send_module_interaction(interaction, 'Choose a valid text-channel ID.', ephemeral=True)
        await welcome_command.callback(interaction, self.action, pinned_channel=channel)


class _WelcomeActionSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label='Edit welcome card', value='edit', description='Change the channel, greeting, banner, and color', emoji='🎨'),
            discord.SelectOption(label='Add helpful channel', value='add_channel', description='Add a channel link to the welcome card', emoji='➕'),
            discord.SelectOption(label='Remove helpful channel', value='remove_channel', description='Remove a channel link from the card', emoji='➖'),
            discord.SelectOption(label='Clear helpful channels', value='clear_channels', description='Remove every helpful channel link', emoji='🧹'),
            discord.SelectOption(label='Preview welcome card', value='preview', description='Preview the current design privately', emoji='👁️'),
            discord.SelectOption(label='Send test welcome', value='test', description='Send a test to the configured welcome channel', emoji='📨'),
            discord.SelectOption(label='Disable welcome messages', value='disable', description='Turn off welcome messages for this server', emoji='🚫'),
        ]
        super().__init__(placeholder='Choose what you want to manage…', min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        if not isinstance(view, _WelcomePanelView):
            return
        action = self.values[0]
        if action == 'edit':
            return await interaction.response.send_modal(_WelcomeEditModal(view.owner_id))
        if action in {'add_channel', 'remove_channel'}:
            return await interaction.response.send_modal(_WelcomeChannelModal(view.owner_id, action))
        await welcome_command.callback(interaction, action)


class _WelcomePanelView(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.add_item(_WelcomeActionSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await send_module_interaction(interaction, 'This control panel belongs to another user. Run /welcome again to open your own.', ephemeral=True)
            return False
        return True

    @discord.ui.button(label='Toggle generated welcome images', style=discord.ButtonStyle.secondary, emoji='🖼️', row=1)
    async def toggle_images(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = gcfg(interaction.guild.id)
        w_cfg = cfg.get('welcome') if isinstance(cfg.get('welcome'), dict) else None
        if not w_cfg:
            return await send_module_interaction(interaction, 'Set up the welcome card first using Edit welcome card.', ephemeral=True)
        w_cfg['image_enabled'] = not bool(w_cfg.get('image_enabled', True))
        save_config(config)
        state = 'enabled' if w_cfg['image_enabled'] else 'disabled'
        await send_module_interaction(interaction, f'Personalized welcome images are now **{state}**.', ephemeral=True)


@app_commands.command(name='welcome', description='Open the welcome system control panel.')
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
async def welcome_control_panel(interaction: discord.Interaction):
    cfg = gcfg(interaction.guild.id)
    welcome = cfg.get('welcome') if isinstance(cfg.get('welcome'), dict) else None
    channel = interaction.guild.get_channel(int(welcome.get('welcome_channel', 0))) if welcome else None
    embed = discord.Embed(title='✦ Welcome system', description='Manage the first impression new members get. Edit the card, add helpful channels, preview it, or send a test.', color=discord.Color.blurple())
    embed.add_field(name='Status', value='Enabled' if welcome else 'Not configured', inline=True)
    embed.add_field(name='Welcome channel', value=channel.mention if channel else 'Not set', inline=True)
    embed.add_field(name='Personalized images', value=('On' if welcome.get('image_enabled', True) else 'Off') if welcome else 'Not configured', inline=True)
    embed.set_footer(text='Choose an action below • Changes are saved to this server')
    await send_module_interaction(interaction, embed=embed, view=_WelcomePanelView(interaction.user.id), ephemeral=True)


# Publish compact panels for systems that benefit from a guided action menu.
# Utility and Community are command categories in the dashboard only: their
# Discord actions are published as direct slash commands (e.g. /afk, /suggest).
for _command in (moderation_control_panel, events_control_panel, logging_control_panel,
                 tickets_control_panel, welcome_control_panel, voice_group, security_group,
                 settings_group, automod_control_panel, roles_control_panel):
    bot.tree.add_command(_command)

for _group in (utility_group, community_group):
    for _child in _group.commands:
        _flat_command = copy.deepcopy(_child)
        _flat_command.parent = None
        bot.tree.add_command(_flat_command)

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
        _module_command_templates = [
            copy.deepcopy(command) for command in commands_to_register
            if command is not None
        ]
    # A missing optional module command must never prevent the bot/API from
    # starting. Keep only actual Discord app-command objects and deduplicate
    # by Discord's registration identity (command type + top-level name).
    # This is important for context menus, which may share names with slash
    # commands but are distinct command types.
    unique_templates = []
    seen_command_keys = set()
    for command in _module_command_templates:
        if command is None or not hasattr(command, 'name'):
            continue
        command_type = getattr(command, 'type', None)
        key = (str(command_type), str(command.name).casefold())
        if key in seen_command_keys:
            continue
        seen_command_keys.add(key)
        unique_templates.append(command)
    _module_command_templates = unique_templates
    names = [command.name for command in _module_command_templates]
    print(f'NEXUS module command registry: count={len(names)} commands={",".join(names)}', flush=True)


async def _server_management_command_check(interaction: discord.Interaction) -> bool:
    if interaction.guild_id is None:
        return False
    enabled = gcfg(interaction.guild_id).get('enabled_modules', {}).get('server_management', False)
    if not enabled:
        raise app_commands.CheckFailure('SERVER MANAGEMENT is disabled for this server. Enable it from the NEXUS website.')
    features.check(gcfg(interaction.guild_id), interaction)
    return True


async def _games_command_check(interaction: discord.Interaction) -> bool:
    if interaction.guild_id is None:
        return False
    enabled = gcfg(interaction.guild_id).get('enabled_modules', {}).get('games', False)
    if not enabled:
        raise app_commands.CheckFailure('GAMES is disabled for this server. Enable it from the NEXUS website.')
    features.check(gcfg(interaction.guild_id), interaction)
    return True


async def _archives_command_check(interaction: discord.Interaction) -> bool:
    if interaction.guild_id is None:
        return False
    enabled = gcfg(interaction.guild_id).get('enabled_modules', {}).get('archives', False)
    if not enabled:
        raise app_commands.CheckFailure('ARCHIVES is disabled for this server. Enable it from the NEXUS website.')
    return True


async def _community_command_check(interaction: discord.Interaction) -> bool:
    if interaction.guild_id is None:
        return False
    if not gcfg(interaction.guild_id).get('enabled_modules', {}).get('community', False):
        raise app_commands.CheckFailure('COMMUNITY is disabled for this server. Enable it from the NEXUS website.')
    features.check(gcfg(interaction.guild_id), interaction)
    return True


async def sync_guild_module_commands(guild: discord.Guild) -> int:
    # Publish each module's commands only when that module is enabled.
    started = time.monotonic()
    modules = gcfg(guild.id).get('enabled_modules', {})
    bot.tree.clear_commands(guild=guild)

    def add_module_check(target, check):
        if isinstance(target, app_commands.Group):
            for child in target.commands:
                add_module_check(child, check)
        elif hasattr(target, 'add_check'):
            target.add_check(check)

    hub = getattr(bot, '_nexus_hub', None)
    if hub is not None:
        # New compact command surface: /mod, /server, /community, /setup, /raid, /archive, /quote.
        module_checks = (
            ('server_management', _server_management_command_check),
            ('games', _games_command_check),
            ('archives', _archives_command_check),
            ('community', _community_command_check),
        )
        published_templates = 0
        for module_key, check in module_checks:
            if not modules.get(module_key, False):
                continue
            for template in hub.templates_for(module_key):
                if not features.command_on(gcfg(guild.id), template.name):
                    continue
                command = copy.deepcopy(template)
                add_module_check(command, check)
                bot.tree.add_command(command, guild=guild)
                published_templates += 1
    else:
        published_templates = len(_module_command_templates)
        for template in _module_command_templates:
            command_name = str(getattr(template, 'name', '')).casefold()
            if command_name in {'archive', 'quote', 'quote message'}:
                module_key, check = 'archives', _archives_command_check
            elif command_name in {'raid', 'raid-finder', 'raids', 'technique_builder', 'crate_builder', 'create_boss', 'boss_rewards', 'raid_spawn', 'raid_close', 'builder_clone', 'builder_audit'}:
                module_key, check = 'games', _games_command_check
            else:
                module_key, check = 'server_management', _server_management_command_check
            if not modules.get(module_key, False):
                continue
            command = copy.deepcopy(template)
            add_module_check(command, check)
            bot.tree.add_command(command, guild=guild)
    local_count = len(bot.tree.get_commands(guild=guild))
    print(
        f'NEXUS guild command sync starting: guild={guild.id} modules={modules} '
        f'templates={published_templates} local_commands={local_count}',
        flush=True,
    )
    synced = await bot.tree.sync(guild=guild)
    elapsed = round(time.monotonic() - started, 2)
    names = [command.name for command in synced]
    print(
        f'NEXUS guild command sync complete: guild={guild.id} modules={modules} '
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

def _archive_cover_thumbnail(value: Any) -> str | None:
    """Return a compact dashboard thumbnail instead of shipping full cover originals."""
    if not isinstance(value, str) or not value.startswith('data:image/') or ';base64,' not in value:
        return value if isinstance(value, str) and value.startswith('https://') else None
    try:
        raw = base64.b64decode(value.split(',', 1)[1], validate=True)
        with Image.open(io.BytesIO(raw)) as source:
            source.seek(0)
            image = ImageOps.exif_transpose(source).convert('RGB')
            image = ImageOps.fit(image, (120, 160), method=Image.Resampling.LANCZOS)
            output = io.BytesIO()
            image.save(output, format='JPEG', quality=48, optimize=True)
        return 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii')
    except Exception:
        return None



# Raid Workshop workspaces combine the original fine-grained builders into a
# smaller set of places people actually work. Storage keys are unchanged; the
# legacy per-builder access rules are still read so existing servers keep working.
RAID_WORKSPACES = {
    'movesets': ('techniques',),
    'abilities': ('abilities', 'synergies'),
    'crates': ('crates',),
    'bosses': ('bosses', 'enemies'),
    'recipes': ('recipes',),
    'weapons': ('items', 'weapons'),
    'accessories_titles': ('accessories', 'titles', 'progression'),
    'affixes': ('affixes',),
}
RAID_LEGACY_WORKSPACES = {
    'movesets': ('combat',), 'abilities': ('combat',),
    'crates': ('loot',), 'bosses': ('encounters',),
    'recipes': ('loot',), 'weapons': ('loot',),
    'accessories_titles': ('loot', 'progression'), 'affixes': ('progression',),
}
RAID_BUILDER_WORKSPACE = {
    builder: workspace
    for workspace, builders in RAID_WORKSPACES.items()
    for builder in builders
}
RAID_BUILDER_WORKSPACE.update({
    'movesets': 'movesets', 'techniques': 'movesets',
    'abilities': 'abilities', 'synergies': 'abilities',
    'crates': 'crates', 'bosses': 'bosses', 'enemies': 'bosses',
    'recipes': 'recipes', 'items': 'weapons', 'weapons': 'weapons',
    'accessories': 'accessories_titles', 'titles': 'accessories_titles',
    'progression': 'accessories_titles', 'affixes': 'affixes',
    'combat': 'movesets', 'loot': 'crates', 'encounters': 'bosses',
})
RAID_ADMIN_BUILDERS = {'rewards', 'manage', 'setup'}
RAID_BUILDER_KEYS = set(RAID_BUILDER_WORKSPACE) | set(RAID_WORKSPACES) | RAID_ADMIN_BUILDERS | {'simulator'}


def _raid_access_roles(access, workspace):
    """Collect the role IDs that may build in a workspace, including legacy rules."""
    ids = set()
    rule = access.get(workspace)
    if isinstance(rule, dict) and rule.get('mode') == 'roles':
        ids.update(str(x) for x in rule.get('role_ids', []) if str(x).isdigit())
        return ids
    if rule is not None:
        return ids
    legacy_keys = (*RAID_WORKSPACES.get(workspace, ()), *RAID_LEGACY_WORKSPACES.get(workspace, ()))
    for legacy in legacy_keys:
        legacy_rule = access.get(legacy)
        if isinstance(legacy_rule, dict) and legacy_rule.get('mode') == 'roles':
            ids.update(str(x) for x in legacy_rule.get('role_ids', []) if str(x).isdigit())
    return ids


async def api_builder_access(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
        user_id = int(payload.get('user_id', 0))
        key = str(payload.get('builder', ''))
    except Exception:
        raise web.HTTPBadRequest(text='Invalid builder authorization request.')
    if key not in RAID_BUILDER_KEYS or not user_id:
        raise web.HTTPBadRequest(text='Invalid builder authorization request.')
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        raise web.HTTPForbidden(text='You are not a member of this server.')
    games_enabled = bool(cfg.get('enabled_modules', {}).get('games', False))
    # Owners and Administrators must always be able to open Games setup, even while the module is
    # still off: this is the screen that turns it on.
    if member.guild_permissions.administrator or member.id == guild.owner_id:
        return web.json_response({
            'allowed': True, 'reason': 'administrator', 'role': 'admin', 'can_delete': True,
            'games_enabled': games_enabled, 'workspaces': list(RAID_WORKSPACES),
        })
    if not games_enabled:
        raise web.HTTPForbidden(text='Games is not enabled in this server yet. Ask the server owner or an Administrator to enable it.')
    # The simulator is read-only and available to any verified server member.
    if key == "simulator":
        return web.json_response({
            'allowed': True, 'reason': 'server_member', 'role': 'viewer',
            'can_delete': False, 'workspaces': [],
        })
    # Editing rewards and configuring raid settings is administrator-only.
    if key in RAID_ADMIN_BUILDERS:
        return web.json_response({'allowed': False, 'reason': 'administrator_only', 'role': None, 'can_delete': False, 'workspaces': []})
    raid = (cfg.get('games') or {}).get('raid_config') or {}
    workspace = RAID_BUILDER_WORKSPACE.get(key, key if key in RAID_WORKSPACES else '')
    if not workspace:
        return web.json_response({'allowed': False, 'reason': 'invalid_rule', 'role': None, 'can_delete': False, 'workspaces': []})
    # Raid Managers look after raid operations and its content, but never get
    # owner-level powers, server setup, rewards editing, or deletion.
    manager_ids = {str(x) for x in raid.get('raid_manager_role_ids', []) if str(x).isdigit()}
    if any(str(role.id) in manager_ids for role in member.roles):
        return web.json_response({
            'allowed': True, 'reason': 'raid_manager', 'role': 'manager', 'can_delete': False,
            'workspaces': list(RAID_WORKSPACES),
        })
    access = raid.get('builder_access') if isinstance(raid.get('builder_access'), dict) else {}
    role_ids = _raid_access_roles(access, workspace)
    allowed = any(str(role.id) in role_ids for role in member.roles)
    return web.json_response({
        'allowed': allowed, 'reason': 'role' if allowed else 'missing_role',
        'role': 'builder' if allowed else None, 'can_delete': False,
        'workspaces': [workspace] if allowed else [],
    })


def _guild_channel_options(guild: discord.Guild) -> list[dict]:
    """List every channel a selector could sensibly offer, including announcement channels."""
    options = []
    for channel in guild.channels:
        try:
            if isinstance(channel, discord.CategoryChannel):
                options.append({'id': str(channel.id), 'name': channel.name, 'type': 'category'})
            elif isinstance(channel, getattr(discord, 'StageChannel', ())) or isinstance(channel, discord.VoiceChannel):
                options.append({'id': str(channel.id), 'name': channel.name, 'type': 'voice'})
            elif isinstance(channel, getattr(discord, 'ForumChannel', ())):
                options.append({'id': str(channel.id), 'name': channel.name, 'type': 'forum'})
            elif isinstance(channel, discord.TextChannel):
                is_news = False
                try:
                    is_news = bool(channel.is_news())
                except Exception:
                    is_news = False
                options.append({
                    'id': str(channel.id), 'name': channel.name, 'type': 'text',
                    'kind': 'announcement' if is_news else 'text',
                })
        except Exception:
            continue
    order = {'text': 0, 'forum': 1, 'voice': 2, 'category': 3}
    options.sort(key=lambda item: (order.get(item['type'], 9), item['name'].casefold(), item['id']))
    return options


async def api_guild_config(request: web.Request):
    guild, cfg = await _api_guild(request)
    automod = copy.deepcopy(cfg.get('automod_settings', {}))
    bot_member = guild.me
    bot_perms = bot_member.guild_permissions if bot_member else discord.Permissions.none()
    permission_names = (
        'view_channel', 'send_messages', 'read_message_history',
        'manage_webhooks', 'manage_channels', 'manage_roles',
        'manage_messages', 'moderate_members', 'ban_members',
        'kick_members', 'manage_events', 'manage_guild',
    )
    bot_permissions = {
        name: bool(bot_perms.administrator or getattr(bot_perms, name, False))
        for name in permission_names
    }
    tickets = copy.deepcopy(cfg.get('ticket_config', {}))
    welcome_cfg = cfg.get('welcome') if isinstance(cfg.get('welcome'), dict) else {}
    return web.json_response({
        'guild': {'id': str(guild.id), 'name': guild.name},
        'bot_permissions': bot_permissions,
        'modules': copy.deepcopy(cfg.get('enabled_modules', {'server_management': False})),
        'features': features.listing(cfg),
        'echo': copy.deepcopy(cfg.get('echo', {})),
        'server_management_identity': copy.deepcopy(cfg.get('server_management_identity', {'display_name': 'Server Management', 'avatar_url': None})),
        'archives': copy.deepcopy(cfg.get('archives', {'identity': {'display_name': 'Archives', 'avatar_url': None}, 'archive_channel_id': None, 'retention_days': 0})),
        'games': copy.deepcopy(cfg.get('games', {'identity': {'display_name': 'Games', 'avatar_url': None}, 'raid_config': {'announcement_channel_id': None, 'announce_raid_openings': True}})),
        'raid_library': {'techniques': copy.deepcopy(cfg.get('custom_techniques', {})), 'crates': copy.deepcopy(cfg.get('custom_crates', {})), 'bosses': copy.deepcopy(cfg.get('custom_bosses', [])), 'accessories': copy.deepcopy(cfg.get('custom_accessories', {})), 'abilities': copy.deepcopy(cfg.get('custom_abilities', {})), 'synergies': copy.deepcopy(cfg.get('custom_synergies', {})), 'items': copy.deepcopy(cfg.get('custom_items', {})), 'enemies': copy.deepcopy(cfg.get('custom_enemies', {})), 'progression': copy.deepcopy(cfg.get('custom_progression', {})), 'recipes': copy.deepcopy(cfg.get('custom_recipes', {})), 'titles': copy.deepcopy(cfg.get('custom_titles', {})), 'affixes': copy.deepcopy(cfg.get('custom_affixes', {}))},
        # Keep dashboard config responses small. Book-cover originals remain in
        # storage; the Archives page receives compact thumbnails for its catalog.
        'archive_library': {
            'conversations': [
                {
                    **{k: copy.deepcopy(v) for k, v in record.items() if k not in {'messages', 'cover_image'}},
                    'cover_image': _archive_cover_thumbnail(record.get('cover_image')),
                    'message_count': len(record.get('messages', [])),
                }
                for record in cfg.get('archive_library', {}).get('conversations', [])[-40:]
            ],
            'quotes': copy.deepcopy(cfg.get('archive_library', {}).get('quotes', [])[-150:]),
        },
        'module_sync': copy.deepcopy(_module_sync_status.get(guild.id, {'state': 'idle'})),
        'automod': automod,
        'tickets': {
            **tickets,
            'enabled': tickets.get('enabled', True),
            'max_open_per_user': tickets.get('max_active_per_user', 3),
            'log_channel_id': tickets.get('transcript_channel_id') or tickets.get('log_channel_id'),
        },
        'welcome': {
            'enabled': bool(welcome_cfg.get('enabled', bool(welcome_cfg.get('welcome_channel')))),
            'channel_id': welcome_cfg.get('welcome_channel'),
            'message': welcome_cfg.get('message', 'Welcome {user} to {server}!'),
            'image_enabled': welcome_cfg.get('image_enabled', True),
            'banner_url': welcome_cfg.get('banner_url'),
            'pinned_channels': [str(channel_id) for channel_id in welcome_cfg.get('pinned_channels', []) if str(channel_id).isdigit()]
        },
        'logs': {'enabled': bool(cfg.get('logging_enabled', True)), 'channel_id': cfg.get('log_channel')},
        'blacklist_words': list(cfg.get('blacklist_words', [])),
        'channels': _guild_channel_options(guild),
        'roles': [
            {'id': str(role.id), 'name': role.name, 'position': role.position}
            for role in guild.roles if not role.is_default() and not role.managed
        ],
        'community': copy.deepcopy(cfg.get('community_config', {})),
        'voice': {'hub_channel_id': cfg.get('tempvoice_hub_id')},
        'security': {'alert_channel_id': cfg.get('antinuke_log_id'), 'enabled': bool(cfg.get('antinuke_log_id')), 'ban_message': (cfg.get('core_moderation', {}) or {}).get('ban_message', 'You have been banned from {server}.\nReason: {reason}')},
        'verification': copy.deepcopy(cfg.get('verification', {'enabled': False, 'channel_id': None, 'verified_role_id': None, 'unverified_role_id': None, 'max_attempts': 3})),
        'general': {'allowed_bot_roles': list(cfg.get('allowed_bot_roles', [])), 'command_locks': copy.deepcopy(cfg.get('command_locks', {})), 'channel_locks': copy.deepcopy(cfg.get('channel_locks', {}))},
        'roles_settings': {'auto_role_ids': list(cfg.get('auto_role_ids', []))},
        'active_tickets': sum(1 for t in cfg.get('active_tickets', {}).values() if t.get('status', 'open') == 'open')
    })

async def api_create_guild_resource(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    if not isinstance(payload, dict):
        raise web.HTTPBadRequest(text='Expected an object')
    resource_type = payload.get('type')
    field = payload.get('field')
    if resource_type not in {'role', 'category', 'channel', 'voice'}:
        raise web.HTTPBadRequest(text='Resource type must be role, category, or channel')
    # Names are based on the setting being configured, not a generic resource name.
    # Add new dashboard dropdown IDs here as additional modules are introduced.
    resource_names = {
        'am-log_channel_id': ('channel', 'automod-logs'),
        'am-exempt_role_ids': ('role', 'AutoMod Exempt'),
        'am-exempt_channel_ids': ('channel', 'automod-exempt'),
        'tk-panel_channel_id': ('channel', 'ticket-panel'),
        'tk-category_id': ('category', 'Tickets'),
        'tk-staff_role_id': ('role', 'Ticket Staff'),
        'tk-log_channel_id': ('channel', 'ticket-logs'),
        'wl-channel_id': ('channel', 'welcome'),
        'lg-channel_id': ('channel', 'logs'),
        'cm-suggestion_channel_id': ('channel', 'suggestions'),
        'sc-alert_channel_id': ('channel', 'security-logs'),
        'vc-hub_channel_id': ('voice', 'Create Voice'),
    }
    configured = resource_names.get(field)
    requested_name = payload.get('name')
    if requested_name is None and (not configured or configured[0] != resource_type):
        raise web.HTTPBadRequest(text='Unknown resource dropdown. NEXUS needs a purpose mapping for this field.')
    if requested_name is not None:
        if resource_type not in {'role', 'channel'} or not isinstance(requested_name, str):
            raise web.HTTPBadRequest(text='Custom creation supports roles and text channels only.')
        name = '-'.join(requested_name.strip().split()).lower()
        if not 2 <= len(name) <= 100:
            raise web.HTTPBadRequest(text='Give the new role or channel a name between 2 and 100 characters.')
    else:
        if not configured or configured[0] != resource_type:
            raise web.HTTPBadRequest(text='Unknown resource dropdown. NEXUS needs a purpose mapping for this field.')
        name = configured[1]
    try:
        if resource_type == 'role':
            existing = discord.utils.get(guild.roles, name=name)
            resource = existing or await guild.create_role(
                name=name, colour=discord.Colour.dark_grey(),
                reason=f'NEXUS dashboard: create {field}'
            )
            if not existing:
                track_created_role(guild.id, resource.id)
        elif resource_type == 'category':
            existing = discord.utils.get(guild.categories, name=name)
            private = str(field).startswith('tk-') or channel_privacy.is_private(name)
            rules = channel_privacy.overwrites_for(guild, 'staff', staff_roles_for(guild)) if private else {}
            resource = existing or await guild.create_category(
                name=name, overwrites=rules, reason=f'NEXUS dashboard: create {field}'
            )
            if not existing:
                track_created_channel(guild.id, resource.id)
        elif resource_type == 'voice':
            existing = discord.utils.get(guild.voice_channels, name=name)
            resource = existing or await guild.create_voice_channel(
                name=name, reason=f'NEXUS dashboard: create {field}'
            )
            if not existing:
                track_created_channel(guild.id, resource.id)
        else:
            existing = discord.utils.get(guild.text_channels, name=name)
            if existing:
                await channel_privacy.lock_existing(existing, name)
            resource = existing or await guild.create_text_channel(
                name=name, overwrites=channel_privacy.overwrites_for(guild, name, staff_roles_for(guild)),
                reason=f'NEXUS dashboard: create {field}'
            )
            if not existing:
                track_created_channel(guild.id, resource.id)
    except discord.Forbidden:
        permission = 'Manage Roles' if resource_type == 'role' else 'Manage Channels'
        raise web.HTTPForbidden(text=f'NEXUS needs {permission} permission and a suitable role position to create this resource')
    except discord.HTTPException as exc:
        raise web.HTTPBadRequest(text=f'Discord could not create this resource: {exc}')
    return web.json_response({
        'ok': True, 'type': resource_type,
        'resource': {'id': str(resource.id), 'name': resource.name}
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


async def _toggle_community(guild: discord.Guild, cfg: dict, enabled) -> web.Response:
    if not isinstance(enabled, bool):
        raise web.HTTPBadRequest(text='community must be true or false')
    if guild.id in _module_sync_tasks and not _module_sync_tasks[guild.id].done():
        raise web.HTTPConflict(text='A module command update is already in progress.')
    modules = cfg.setdefault('enabled_modules', {})
    previous = bool(modules.get('community', False))
    modules['community'] = enabled
    try:
        await _save_dashboard_config()
    except Exception:
        modules['community'] = previous
        raise

    async def finish():
        try:
            count = await sync_guild_module_commands(guild)
            _module_sync_status[guild.id] = {'state': 'complete', 'enabled': enabled, 'commands_synced': count, 'error': None}
        except Exception as exc:
            modules['community'] = previous
            save_config(config)
            _module_sync_status[guild.id] = {'state': 'failed', 'enabled': previous, 'commands_synced': None, 'error': str(exc)[:300]}

    _module_sync_status[guild.id] = {'state': 'pending', 'enabled': enabled, 'commands_synced': None, 'error': None}
    _module_sync_tasks[guild.id] = asyncio.create_task(finish())
    return web.json_response({'ok': True, 'modules': copy.deepcopy(modules), 'sync_pending': True})


async def _toggle_features(guild: discord.Guild, cfg: dict, changes) -> web.Response:
    if not isinstance(changes, dict) or not changes or any(
            key not in features.FEATURES or not isinstance(value, bool) for key, value in changes.items()):
        raise web.HTTPBadRequest(text='Choose a listed feature and true or false.')
    if changes.get('lockdown') is False and cfg.get('lockdown_active'):
        raise web.HTTPConflict(text='End the active lockdown before switching Lockdown off.')
    if guild.id in _module_sync_tasks and not _module_sync_tasks[guild.id].done():
        raise web.HTTPConflict(text='Discord commands are still updating. Try again in a moment.')
    previous = dict(cfg.get('features', {}))
    cfg['features'] = {**previous, **changes}
    try:
        await _save_dashboard_config()
    except Exception:
        cfg['features'] = previous
        raise

    async def publish():
        try:
            await sync_guild_module_commands(guild)
        except Exception as exc:
            print(f'NEXUS feature command sync failed for {guild.id}: {exc}', flush=True)

    _module_sync_tasks[guild.id] = asyncio.create_task(publish())
    return web.json_response({'ok': True, 'features': features.listing(cfg)})


async def api_update_modules(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    if isinstance(payload, dict) and set(payload) == {'community'}:
        return await _toggle_community(guild, cfg, payload['community'])
    if isinstance(payload, dict) and set(payload) == {'features'}:
        return await _toggle_features(guild, cfg, payload['features'])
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
    # Do not acknowledge the master toggle until its latest snapshot has reached Firebase.
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            modules['server_management'] = previous
            save_config(config)
            raise web.HTTPBadGateway(text=f'Could not persist SERVER MANAGEMENT settings: {type(exc).__name__}')
    print(f'NEXUS module toggle queued: guild={guild.id} enabled={enabled}', flush=True)
    task = asyncio.create_task(_finish_module_toggle(guild, enabled, previous))
    _module_sync_tasks[guild.id] = task
    return web.json_response({
        'ok': True, 'modules': copy.deepcopy(modules),
        'sync_pending': True, 'module_sync': copy.deepcopy(_module_sync_status[guild.id])
    })


async def _finish_archives_toggle(guild: discord.Guild, enabled: bool, previous: bool) -> None:
    try:
        count = await sync_guild_module_commands(guild)
        _module_sync_status[guild.id] = {'state': 'complete', 'enabled': enabled, 'commands_synced': count, 'error': None}
    except Exception as exc:
        print(f'ARCHIVES command sync failed: guild={guild.id} error={type(exc).__name__}: {exc}', flush=True)
        gcfg(guild.id).setdefault('enabled_modules', {})['archives'] = previous
        save_config(config)
        _module_sync_status[guild.id] = {'state': 'failed', 'enabled': previous, 'commands_synced': None, 'error': f'{type(exc).__name__}: {exc}'}
        try:
            await sync_guild_module_commands(guild)
        except Exception as restore_exc:
            print(f'ARCHIVES command restore failed: guild={guild.id} error={type(restore_exc).__name__}: {restore_exc}', flush=True)


async def api_update_archives(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    allowed = {'enabled', 'archive_channel_id', 'display_name', 'avatar_url', 'archive_id', 'cover_image'}
    if not isinstance(payload, dict) or set(payload) - allowed:
        raise web.HTTPBadRequest(text='Invalid Archives settings')
    current = cfg.setdefault('archives', {'identity': {'display_name': 'Archives', 'avatar_url': None}, 'archive_channel_id': None, 'retention_days': 0})
    # Conversation covers are saved against the named book in the server catalog.
    if 'archive_id' in payload:
        archive_id = str(payload.get('archive_id') or '').strip()
        library = cfg.setdefault('archive_library', {'conversations': [], 'quotes': []})
        book = next((item for item in library.setdefault('conversations', []) if item.get('id') == archive_id), None)
        if not book:
            raise web.HTTPNotFound(text='That conversation book could not be found.')
        cover = payload.get('cover_image')
        if cover in ('', None):
            book['cover_image'] = None
        elif isinstance(cover, str) and cover.startswith(('data:image/jpeg;base64,', 'data:image/png;base64,', 'data:image/webp;base64,')):
            try:
                raw = base64.b64decode(cover.split(',', 1)[1], validate=True)
                if not raw or len(raw) > 5 * 1024 * 1024:
                    raise ValueError('cover size')
                with Image.open(io.BytesIO(raw)) as source:
                    source.seek(0)
                    image = ImageOps.exif_transpose(source).convert('RGB')
                    image = ImageOps.fit(image, (480, 640), method=Image.Resampling.LANCZOS)
                    output = io.BytesIO()
                    image.save(output, format='JPEG', quality=82, optimize=True)
                    book['cover_image'] = 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii')
            except Exception:
                raise web.HTTPBadRequest(text='The book cover could not be processed. Try a PNG, JPG, or WEBP image.')
        else:
            raise web.HTTPBadRequest(text='Upload a supported book-cover image.')
        cloud_save = save_config(config)
        if cloud_save is not None:
            try:
                await asyncio.wrap_future(cloud_save)
            except Exception as exc:
                raise web.HTTPBadGateway(text=f'Could not persist the book cover: {type(exc).__name__}')
        return web.json_response({'ok': True, 'archive_id': archive_id, 'cover_image': book.get('cover_image')})
    enabled = payload.get('enabled', bool(cfg.get('enabled_modules', {}).get('archives', False)))
    if not isinstance(enabled, bool):
        raise web.HTTPBadRequest(text='enabled must be true or false')
    channel_id = payload.get('archive_channel_id', current.get('archive_channel_id'))
    if channel_id in ('', None):
        channel_id = None
    elif not str(channel_id).isdigit() or not isinstance(guild.get_channel(int(channel_id)), discord.TextChannel):
        raise web.HTTPBadRequest(text='Choose a text channel from this server for the archive destination')
    identity = copy.deepcopy(current.get('identity') or {})
    name = payload.get('display_name', identity.get('display_name', 'Archives'))
    avatar = payload.get('avatar_url', identity.get('avatar_url'))
    if not isinstance(name, str) or len(name.strip()) > 80:
        raise web.HTTPBadRequest(text='Archives display name must be 0–80 characters')
    name = name.strip() or 'Archives'
    if avatar in ('', None):
        avatar = None
    elif isinstance(avatar, str) and avatar.startswith(('data:image/jpeg;base64,', 'data:image/png;base64,', 'data:image/gif;base64,', 'data:image/webp;base64,')):
        try:
            stored_image = base64.b64decode(avatar.split(',', 1)[1], validate=True)
            if not stored_image or len(stored_image) > 5 * 1024 * 1024:
                raise ValueError('image size')
            normalized = _normalize_webhook_avatar(stored_image)
            mime = 'image/gif' if normalized.startswith((b'GIF87a', b'GIF89a')) else 'image/png'
            avatar = f'data:{mime};base64,' + base64.b64encode(normalized).decode('ascii')
        except Exception:
            raise web.HTTPBadRequest(text='The uploaded Archives profile picture is invalid. Choose another image.')
    elif not isinstance(avatar, str) or len(avatar) > 2000 or urllib.parse.urlparse(avatar).scheme != 'https' or not urllib.parse.urlparse(avatar).netloc:
        raise web.HTTPBadRequest(text='Avatar must be a public HTTPS image URL')
    else:
        try:
            imported = await _download_webhook_avatar(avatar)
        except RuntimeError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        if not imported:
            raise web.HTTPBadRequest(text='NEXUS could not import an image from that link.')
        mime = 'image/gif' if imported.startswith((b'GIF87a', b'GIF89a')) else 'image/png'
        avatar = f'data:{mime};base64,' + base64.b64encode(imported).decode('ascii')
    modules = cfg.setdefault('enabled_modules', {})
    previous = bool(modules.get('archives', False))
    if enabled != previous and guild.id in _module_sync_tasks and not _module_sync_tasks[guild.id].done():
        raise web.HTTPConflict(text='A module command update is already in progress.')
    cfg['archives'] = {'identity': {'display_name': name, 'avatar_url': avatar}, 'archive_channel_id': str(channel_id) if channel_id else None, 'retention_days': current.get('retention_days', 0)}
    modules['archives'] = enabled
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            modules['archives'] = previous
            raise web.HTTPBadGateway(text=f'Could not persist Archives settings: {type(exc).__name__}')
    if enabled != previous:
        _module_sync_status[guild.id] = {'state': 'pending', 'enabled': enabled, 'commands_synced': None, 'error': None}
        task = asyncio.create_task(_finish_archives_toggle(guild, enabled, previous))
        _module_sync_tasks[guild.id] = task
    return web.json_response({'ok': True, 'archives': copy.deepcopy(cfg['archives']), 'modules': copy.deepcopy(modules), 'module_sync': copy.deepcopy(_module_sync_status.get(guild.id, {'state': 'idle', 'enabled': enabled}))})


async def api_update_games(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    allowed = {'enabled', 'display_name', 'avatar_url', 'announcement_channel_id', 'announce_raid_openings', 'raid_manager_role_ids', 'builder_access', 'raid_channel_id', 'raid_settings', 'custom_techniques', 'custom_crates', 'custom_bosses', 'custom_accessories', 'custom_abilities', 'custom_synergies', 'custom_items', 'custom_enemies', 'custom_progression', 'custom_recipes', 'custom_titles', 'custom_affixes'}
    if not isinstance(payload, dict) or set(payload) - allowed:
        raise web.HTTPBadRequest(text='Invalid Games settings')
    current = copy.deepcopy(cfg.get('games') or {})
    identity = current.get('identity') if isinstance(current.get('identity'), dict) else {}
    raid = current.get('raid_config') if isinstance(current.get('raid_config'), dict) else {}
    enabled = payload.get('enabled', bool(cfg.setdefault('enabled_modules', {}).get('games', False)))
    if not isinstance(enabled, bool):
        raise web.HTTPBadRequest(text='Games enabled must be true or false')
    name = payload.get('display_name', identity.get('display_name', 'Games'))
    avatar = payload.get('avatar_url', identity.get('avatar_url'))
    if not isinstance(name, str) or len(name.strip()) > 80:
        raise web.HTTPBadRequest(text='Games display name must be 0–80 characters')
    name = name.strip() or 'Games'
    if avatar in ('', None):
        avatar = None
    elif isinstance(avatar, str) and avatar.startswith(('data:image/png;base64,', 'data:image/jpeg;base64,', 'data:image/gif;base64,', 'data:image/webp;base64,')):
        try:
            stored_image = base64.b64decode(avatar.split(',', 1)[1], validate=True)
            if not stored_image or len(stored_image) > 5 * 1024 * 1024:
                raise ValueError('image size')
            normalized = _normalize_webhook_avatar(stored_image)
            mime = 'image/gif' if normalized.startswith((b'GIF87a', b'GIF89a')) else 'image/png'
            avatar = f'data:{mime};base64,' + base64.b64encode(normalized).decode('ascii')
        except Exception:
            raise web.HTTPBadRequest(text='The uploaded Games profile picture is invalid. Choose a PNG, GIF, JPG, or WEBP image.')
    elif not isinstance(avatar, str) or len(avatar) > 2000 or urllib.parse.urlparse(avatar).scheme != 'https' or not urllib.parse.urlparse(avatar).netloc:
        raise web.HTTPBadRequest(text='Games avatar must be a public HTTPS image URL')
    else:
        try:
            imported = await _download_webhook_avatar(avatar)
        except RuntimeError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        if not imported:
            raise web.HTTPBadRequest(text='NEXUS could not import an image from that link.')
        mime = 'image/gif' if imported.startswith((b'GIF87a', b'GIF89a')) else 'image/png'
        avatar = f'data:{mime};base64,' + base64.b64encode(imported).decode('ascii')
    channel_id = payload.get('announcement_channel_id', raid.get('announcement_channel_id'))
    if channel_id in ('', None):
        channel_id = None
    elif not str(channel_id).isdigit() or not isinstance(guild.get_channel(int(channel_id)), discord.TextChannel):
        raise web.HTTPBadRequest(text='Choose a text channel from this server for raid announcements')
    announce = payload.get('announce_raid_openings', raid.get('announce_raid_openings', True))
    if not isinstance(announce, bool):
        raise web.HTTPBadRequest(text='Raid announcements must be true or false')
    if announce and channel_id and ('announcement_channel_id' in payload or 'announce_raid_openings' in payload):
        allowed_here = guild.get_channel(int(channel_id)).permissions_for(guild.me)
        if not (allowed_here.view_channel and allowed_here.send_messages):
            raise web.HTTPBadRequest(text='NEXUS needs View Channel and Send Messages in the announcement channel.')
    manager_roles = payload.get('raid_manager_role_ids', raid.get('raid_manager_role_ids', []))
    if not isinstance(manager_roles, list) or len(manager_roles) > 20:
        raise web.HTTPBadRequest(text='Choose up to 20 Raid Manager roles.')
    clean_manager_roles = []
    for raw_role_id in manager_roles:
        try:
            role_id = int(raw_role_id)
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text='A Raid Manager role selection is invalid.')
        role = guild.get_role(role_id)
        if not role or role.is_default() or role.managed:
            raise web.HTTPBadRequest(text='Every Raid Manager role must be an existing, assignable server role.')
        clean_manager_roles.append(str(role.id))
    clean_manager_roles = list(dict.fromkeys(clean_manager_roles))
    builder_access = payload.get('builder_access', raid.get('builder_access', {}))
    if not isinstance(builder_access, dict):
        raise web.HTTPBadRequest(text='Builder access settings must be an object.')
    clean_access = copy.deepcopy(raid.get('builder_access', {}))
    access_keys = ('movesets', 'abilities', 'crates', 'bosses', 'recipes', 'weapons', 'accessories_titles', 'affixes', 'techniques', 'accessories', 'synergies', 'items', 'enemies', 'progression', 'combat', 'loot', 'encounters', 'rewards', 'manage')
    for key in access_keys:
        rule = builder_access.get(key, clean_access.get(key, {'mode': 'roles', 'role_ids': []}))
        # Reward editing and raid management are never delegated to roles.
        if key in {'rewards', 'manage'}:
            clean_access[key] = {'mode': 'roles', 'role_ids': []}
            continue
        if not isinstance(rule, dict):
            raise web.HTTPBadRequest(text=f'Invalid access rule for {key}.')
        if rule.get('mode') != 'roles':
            raise web.HTTPBadRequest(text=f'{key} builder access must be restricted to selected roles.')
        role_ids = rule.get('role_ids', [])
        if not isinstance(role_ids, list) or len(role_ids) > 20:
            raise web.HTTPBadRequest(text=f'Choose up to 20 roles for {key}.')
        valid_ids = []
        for raw in role_ids:
            role = guild.get_role(int(raw)) if str(raw).isdigit() else None
            if not role or role.is_default() or role.managed:
                raise web.HTTPBadRequest(text=f'Invalid role selected for {key}.')
            valid_ids.append(str(role.id))
        clean_access[key] = {'mode': 'roles', 'role_ids': list(dict.fromkeys(valid_ids))}
        # Saving a merged workspace rule replaces any old per-builder rules for it.
        if key in RAID_WORKSPACES and key in builder_access:
            for legacy_key in RAID_WORKSPACES[key]:
                if legacy_key != key:
                    clean_access[legacy_key] = {'mode': 'roles', 'role_ids': []}
    raid_settings = payload.get('raid_settings', raid.get('raid_settings', {}))
    if not isinstance(raid_settings, dict):
        raise web.HTTPBadRequest(text='Raid settings must be an object.')
    clean_raid_settings = copy.deepcopy(raid.get('raid_settings', {}))
    for key, low, high in (('interval_minutes', 5, 10080), ('lobby_seconds', 15, 3600), ('max_players', 1, 25), ('duration_minutes', 2, 720)):
        if key in raid_settings:
            try:
                clean_raid_settings[key] = max(low, min(high, int(raid_settings[key])))
            except (TypeError, ValueError):
                raise web.HTTPBadRequest(text=f'{key} must be a number.')
    if 'auto_enabled' in raid_settings:
        if not isinstance(raid_settings['auto_enabled'], bool):
            raise web.HTTPBadRequest(text='Automatic raids must be true or false.')
        clean_raid_settings['auto_enabled'] = raid_settings['auto_enabled']
    raid_channel_id = payload.get('raid_channel_id', raid.get('raid_channel_id'))
    if raid_channel_id not in ('', None) and (not str(raid_channel_id).isdigit() or not isinstance(guild.get_channel(int(raid_channel_id)), discord.TextChannel)):
        raise web.HTTPBadRequest(text='Choose a valid raid activity text channel.')
    raid_channel_id = str(raid_channel_id) if raid_channel_id else None
    library_values = {}
    for field, key, expected in (('custom_techniques', 'custom_techniques', dict), ('custom_crates', 'custom_crates', dict), ('custom_bosses', 'custom_bosses', list), ('custom_accessories', 'custom_accessories', dict), ('custom_abilities', 'custom_abilities', dict), ('custom_synergies', 'custom_synergies', dict), ('custom_items', 'custom_items', dict), ('custom_enemies', 'custom_enemies', dict), ('custom_progression', 'custom_progression', dict), ('custom_recipes', 'custom_recipes', dict), ('custom_titles', 'custom_titles', dict), ('custom_affixes', 'custom_affixes', dict)):
        if field in payload:
            value = payload[field]
            if not isinstance(value, expected) or len(value) > 500:
                raise web.HTTPBadRequest(text=f'Invalid {field} builder data.')
            if field == 'custom_techniques':
                known = cfg.get('custom_techniques', {})
                if any(key not in known and not (isinstance(item, dict) and item.get('statement') and item.get('rules')) for key, item in value.items()):
                    raise web.HTTPBadRequest(text='A new technique needs a battle cry and a signature move.')
            if expected is dict:
                if any(not isinstance(item_key, str) or not item_key.strip() or len(item_key) > 80 or not isinstance(item_value, dict) for item_key, item_value in value.items()):
                    raise web.HTTPBadRequest(text=f'Every {field} entry must have a short name/ID and an object value.')
            else:
                if any(not isinstance(item, dict) for item in value):
                    raise web.HTTPBadRequest(text='Every custom boss entry must be an object.')
                for boss in value:
                    boss_name = boss.get('name')
                    if not isinstance(boss_name, str) or not boss_name.strip() or len(boss_name) > 80:
                        raise web.HTTPBadRequest(text='Every custom boss needs a name between 1 and 80 characters.')
            library_values[key] = value
    try:
        encoded_library = json.dumps(library_values, ensure_ascii=False, allow_nan=False).encode('utf-8')
    except (TypeError, ValueError):
        raise web.HTTPBadRequest(text='Builder data contains an invalid value.')
    if len(encoded_library) > 1024 * 1024:
        raise web.HTTPRequestEntityTooLarge(max_size=1024 * 1024, actual_size=len(encoded_library))
    modules = cfg.setdefault('enabled_modules', {})
    previous = bool(modules.get('games', False))
    if enabled != previous and guild.id in _module_sync_tasks and not _module_sync_tasks[guild.id].done():
        raise web.HTTPConflict(text='A module command update is already in progress.')
    cfg['games'] = {
        'identity': {'display_name': name, 'avatar_url': avatar},
        'raid_config': {'announcement_channel_id': str(channel_id) if channel_id else None, 'announce_raid_openings': announce, 'raid_manager_role_ids': clean_manager_roles, 'builder_access': clean_access, 'raid_settings': clean_raid_settings, 'raid_channel_id': raid_channel_id},
    }
    modules['games'] = enabled
    move_history.record(cfg)
    for key, value in library_values.items():
        cfg[key] = value
    move_history.record(cfg)
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            modules['games'] = previous
            raise web.HTTPBadGateway(text=f'Could not persist Games settings: {type(exc).__name__}')
    if enabled != previous:
        _module_sync_status[guild.id] = {'state': 'pending', 'enabled': enabled, 'commands_synced': None, 'error': None}
        async def finish_games_toggle():
            try:
                count = await sync_guild_module_commands(guild)
                _module_sync_status[guild.id] = {'state': 'complete', 'enabled': enabled, 'commands_synced': count, 'error': None}
            except Exception as exc:
                modules['games'] = previous
                save_config(config)
                _module_sync_status[guild.id] = {'state': 'error', 'enabled': previous, 'commands_synced': None, 'error': str(exc)[:300]}
        task = asyncio.create_task(finish_games_toggle())
        _module_sync_tasks[guild.id] = task
    return web.json_response({'ok': True, 'games': copy.deepcopy(cfg['games']), 'modules': copy.deepcopy(modules), 'module_sync': copy.deepcopy(_module_sync_status.get(guild.id, {'state': 'idle', 'enabled': enabled}))})


async def api_update_echo(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    if not isinstance(payload, dict):
        raise web.HTTPBadRequest(text='Expected an Echo settings object')
    current = copy.deepcopy(cfg.get('echo') or {})
    identity = current.get('identity') if isinstance(current.get('identity'), dict) else {}
    enabled = payload.get('enabled', current.get('enabled', False))
    name = payload.get('display_name', identity.get('display_name', 'Echo'))
    avatar = payload.get('avatar_url', identity.get('avatar_url'))
    starters = payload.get('starters', current.get('starters', []))
    channels = payload.get('listen_channel_ids', current.get('listen_channel_ids', []))
    cooldown = payload.get('cooldown_seconds', current.get('cooldown_seconds', 5))
    if not isinstance(enabled, bool):
        raise web.HTTPBadRequest(text='Echo enabled must be true or false')
    if not isinstance(name, str) or len(name.strip()) > 80:
        raise web.HTTPBadRequest(text='Echo display name must be 0–80 characters; leave it blank to use NEXUS')
    if avatar in ('', None):
        avatar = None
    elif isinstance(avatar, str) and avatar.startswith(('data:image/png;base64,', 'data:image/jpeg;base64,', 'data:image/gif;base64,')):
        try:
            stored_image = base64.b64decode(avatar.split(',', 1)[1], validate=True)
            if not stored_image or len(stored_image) > 8 * 1024 * 1024:
                raise ValueError('image size')
            normalized = _normalize_webhook_avatar(stored_image)
            mime = 'image/gif' if normalized.startswith((b'GIF87a', b'GIF89a')) else 'image/png'
            avatar = f'data:{mime};base64,' + base64.b64encode(normalized).decode('ascii')
        except Exception:
            raise web.HTTPBadRequest(text='The uploaded Echo image is invalid. Choose a PNG, GIF, or JPEG image.')
    elif not isinstance(avatar, str) or len(avatar) > 2000 or urllib.parse.urlparse(avatar).scheme != 'https' or not urllib.parse.urlparse(avatar).netloc:
        raise web.HTTPBadRequest(text='Echo avatar must be a public HTTPS image link')
    else:
        try:
            imported = await _download_webhook_avatar(avatar)
        except RuntimeError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        if not imported:
            raise web.HTTPBadRequest(text='NEXUS could not import an image from that link.')
        mime = 'image/gif' if imported.startswith((b'GIF87a', b'GIF89a')) else 'image/png'
        avatar = f'data:{mime};base64,' + base64.b64encode(imported).decode('ascii')
    if not isinstance(starters, list) or len(starters) > 30:
        raise web.HTTPBadRequest(text='Echo can have up to 30 starter triggers')
    clean_starters = []
    seen_ids = set()
    for starter in starters:
        if not isinstance(starter, dict):
            raise web.HTTPBadRequest(text='Every Echo starter must be an object')
        sid = str(starter.get('id', '')).strip()[:40]
        label = str(starter.get('label', '')).strip()[:80]
        phrases = starter.get('phrases', [])
        intent = str(starter.get('intent', 'custom')).strip()[:40]
        response = str(starter.get('response', '')).strip()
        active = starter.get('enabled', True)
        if not sid or sid in seen_ids or not label or not isinstance(phrases, list) or not phrases or len(phrases) > 12:
            raise web.HTTPBadRequest(text='Each starter needs a unique ID, label, and 1–12 phrases')
        if not isinstance(active, bool) or len(response) > 1800:
            raise web.HTTPBadRequest(text='Starter response must be under 1800 characters')
        clean_phrases = []
        for phrase in phrases:
            phrase = str(phrase).strip()
            if not phrase or len(phrase) > 100:
                raise web.HTTPBadRequest(text='Trigger phrases must be 1–100 characters')
            clean_phrases.append(phrase)
        seen_ids.add(sid)
        clean_starters.append({'id': sid, 'label': label, 'phrases': clean_phrases, 'intent': intent, 'response': response, 'enabled': active})
    if not isinstance(channels, list) or len(channels) > 100:
        raise web.HTTPBadRequest(text='Choose no more than 100 listening channels')
    clean_channels = []
    for raw_id in channels:
        try:
            channel_id = int(raw_id)
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text='Invalid listening channel')
        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            raise web.HTTPBadRequest(text='Every listening channel must be a text channel in this server')
        clean_channels.append(str(channel_id))
    try:
        cooldown = max(1, min(60, int(cooldown)))
    except (TypeError, ValueError):
        raise web.HTTPBadRequest(text='Cooldown must be between 1 and 60 seconds')
    cfg['echo'] = {
        'enabled': enabled,
        'identity': {'display_name': name.strip(), 'avatar_url': avatar},
        'starters': clean_starters,
        'listen_channel_ids': list(dict.fromkeys(clean_channels)),
        'cooldown_seconds': cooldown,
    }
    cfg.setdefault('enabled_modules', {})['echo'] = enabled
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            raise web.HTTPBadGateway(text=f'Could not persist Echo settings: {type(exc).__name__}')
    return web.json_response({'ok': True, 'echo': copy.deepcopy(cfg['echo'])})


async def api_update_identity(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    if not isinstance(payload, dict) or set(payload) - {'display_name', 'avatar_url'}:
        raise web.HTTPBadRequest(text='Expected display_name and/or avatar_url')
    current = cfg.get('server_management_identity', {'display_name': 'Server Management', 'avatar_url': None})
    name = payload.get('display_name', current.get('display_name', 'Server Management'))
    avatar_url = payload.get('avatar_url', current.get('avatar_url'))
    if not isinstance(name, str) or len(name.strip()) > 80:
        raise web.HTTPBadRequest(text='Display name must be 0–80 characters; leave it blank to use NEXUS')
    if avatar_url in ('', None):
        avatar_url = None
    elif isinstance(avatar_url, str) and avatar_url.startswith('data:image/png;base64,'):
        try:
            stored_image = base64.b64decode(avatar_url.split(',', 1)[1], validate=True)
            if not stored_image or len(stored_image) > 8 * 1024 * 1024:
                raise ValueError('image size')
        except Exception:
            raise web.HTTPBadRequest(text='The saved imported image is invalid. Import it again from a public image link.')
    elif not isinstance(avatar_url, str) or len(avatar_url) > 2000 or urllib.parse.urlparse(avatar_url).scheme != 'https' or not urllib.parse.urlparse(avatar_url).netloc:
        raise web.HTTPBadRequest(text='Paste a public HTTPS image link')
    else:
        try:
            imported = await _download_webhook_avatar(avatar_url)
        except RuntimeError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        if not imported:
            raise web.HTTPBadRequest(text='NEXUS could not import an image from that link.')
        # Store the normalized PNG in Firebase, not a fragile third-party thumbnail URL.
        avatar_url = 'data:image/png;base64,' + base64.b64encode(imported).decode('ascii')
    cfg['server_management_identity'] = {'display_name': name.strip(), 'avatar_url': avatar_url}
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            raise web.HTTPBadGateway(text=f'Could not persist module identity: {type(exc).__name__}')
    return web.json_response({'ok': True, 'server_management_identity': cfg['server_management_identity']})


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
            if value not in {'delete', 'delete_warn', 'warn'}:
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
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            raise web.HTTPBadGateway(text=f'Could not persist AutoMod settings: {type(exc).__name__}')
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
            if value == '__create_staff_role__':
                existing = discord.utils.get(guild.roles, name='Staff')
                if existing:
                    staff_role = existing
                else:
                    try:
                        staff_role = await guild.create_role(
                            name='Staff',
                            colour=discord.Colour.dark_grey(),
                            reason='NEXUS dashboard: create generic staff role'
                        )
                    except (discord.Forbidden, discord.HTTPException) as exc:
                        raise web.HTTPForbidden(text=f'Could not create the Staff role. Check Manage Roles and role hierarchy: {type(exc).__name__}')
                    track_created_role(guild.id, staff_role.id)
                current[key] = staff_role.id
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
    # Persist the requested enabled/disabled state before attempting Discord panel edits.
    initial_cloud_save = save_config(config)
    if initial_cloud_save is not None:
        try:
            await asyncio.wrap_future(initial_cloud_save)
        except Exception as exc:
            raise web.HTTPBadGateway(text=f'Could not persist ticket state: {type(exc).__name__}')
    # Refreshing the Discord panel is a side effect, not the settings save itself.
    # Persist the requested settings first; a missing Manage Webhooks permission must
    # not make the dashboard report that the settings were lost.
    panel_warning = None
    panel_id = current.get('panel_channel_id')
    if panel_id:
        retry_after = int(current.get('_panel_retry_after', 0) or 0)
        if retry_after > int(time.time()):
            wait_minutes = max(1, (retry_after - int(time.time()) + 59) // 60)
            panel_warning = (
                'Ticket settings were saved. Discord rate limiting is still active; '
                f'NEXUS will not retry the panel refresh for about {wait_minutes} more minutes. '
                'Your existing panel was left in place.'
            )
        else:
            panel_channel = guild.get_channel(int(panel_id))
            if not isinstance(panel_channel, discord.TextChannel):
                panel_warning = 'Ticket settings were saved, but the selected panel channel is no longer available.'
            else:
                message_id = current.get('panel_message_id')
                panel_message = None
                if message_id:
                    try:
                        panel_message = await panel_channel.fetch_message(int(message_id))
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        panel_message = None
                try:
                    if not current.get('enabled', True):
                        sent = await send_module_message(panel_channel, content='Ticket support is currently disabled.')
                    else:
                        panel_embed = discord.Embed(
                            title=current.get('title', '🎫 Support Tickets'),
                            description=current.get('description', 'Choose a support category to open a private ticket.'),
                            color=discord.Color.blurple()
                        )
                        panel_view = TicketPanelView(current.get('topics', ['General Support']))
                        sent = await send_module_message(panel_channel, embed=panel_embed, view=panel_view)
                    # Replace the previous panel only after the new message was posted.
                    if panel_message:
                        try:
                            await panel_message.delete()
                        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                            pass
                    current['panel_message_id'] = sent.id
                    current.pop('_panel_retry_after', None)
                    current.pop('_panel_rate_limit_count', None)
                except (discord.Forbidden, discord.HTTPException, RuntimeError) as exc:
                    if isinstance(exc, discord.HTTPException) and getattr(exc, 'status', None) == 429:
                        retry_count = min(6, int(current.get('_panel_rate_limit_count', 0)) + 1)
                        cooldown_seconds = min(3600, 900 * (2 ** (retry_count - 1)))
                        current['_panel_rate_limit_count'] = retry_count
                        current['_panel_retry_after'] = int(time.time() + cooldown_seconds)
                        panel_warning = (
                            'Ticket settings were saved. Discord is temporarily rate-limiting NEXUS, '
                            f'so panel refresh is paused for about {max(1, cooldown_seconds // 60)} minutes. '
                            'Your existing panel was left in place. Do not keep retrying.'
                        )
                    else:
                        detail = str(exc).strip()
                        detail = detail[:180] if detail else type(exc).__name__
                        panel_warning = (
                            'Ticket settings were saved, but NEXUS could not refresh the panel. '
                            f'Error: {type(exc).__name__}: {detail}. '
                            'Your existing panel was left in place.'
                        )
                    print(
                        f'Ticket panel refresh failed: guild={guild.id} channel={panel_channel.id} '
                        f'error={type(exc).__name__}: {exc}',
                        flush=True,
                    )
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            raise web.HTTPBadGateway(text=f'Could not persist ticket settings: {type(exc).__name__}')
    result = {'ok': True, 'tickets': current}
    if panel_warning:
        result['warning'] = panel_warning
    return web.json_response(result)

async def api_update_welcome(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    current = cfg.get('welcome') if isinstance(cfg.get('welcome'), dict) else {}
    enabled = payload.get('enabled', current.get('enabled', True))
    if not isinstance(enabled, bool):
        raise web.HTTPBadRequest(text='enabled must be true or false')
    channel_id = payload.get('channel_id', current.get('welcome_channel'))
    if channel_id in (None, ''):
        channel_id = None
    else:
        try: channel_id = int(channel_id)
        except (TypeError, ValueError): raise web.HTTPBadRequest(text='Invalid welcome channel')
        if not isinstance(guild.get_channel(channel_id), discord.TextChannel):
            raise web.HTTPBadRequest(text='Welcome channel must be a text channel in this server')
    message = payload.get('message', current.get('message', 'Welcome {user} to {server}!'))
    if not isinstance(message, str) or len(message) > 1500:
        raise web.HTTPBadRequest(text='Welcome message must be up to 1500 characters')
    image_enabled = payload.get('image_enabled', current.get('image_enabled', True))
    if not isinstance(image_enabled, bool):
        raise web.HTTPBadRequest(text='image_enabled must be true or false')
    banner_url = payload.get('banner_url', current.get('banner_url'))
    if banner_url in ('', None):
        banner_url = None
    elif not isinstance(banner_url, str) or len(banner_url) > 1000 or urllib.parse.urlparse(banner_url).scheme not in {'http', 'https'} or not urllib.parse.urlparse(banner_url).netloc:
        raise web.HTTPBadRequest(text='Custom image must be a valid http or https image URL')
    pinned_channels = payload.get('pinned_channels', current.get('pinned_channels', []))
    if not isinstance(pinned_channels, list) or len(pinned_channels) > 10:
        raise web.HTTPBadRequest(text='Choose up to 10 helpful text channels')
    normalized_pins = []
    for raw_id in pinned_channels:
        try:
            pinned_id = int(raw_id)
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text='Invalid helpful channel')
        if not isinstance(guild.get_channel(pinned_id), discord.TextChannel):
            raise web.HTTPBadRequest(text='Helpful channels must be text channels in this server')
        if pinned_id not in normalized_pins:
            normalized_pins.append(pinned_id)
    current.update({'enabled': enabled, 'welcome_channel': channel_id, 'message': message, 'image_enabled': image_enabled, 'banner_url': banner_url, 'pinned_channels': normalized_pins})
    cfg['welcome'] = current
    permission_sync = None
    verification = cfg.get('verification', {})
    if isinstance(verification, dict) and verification.get('enabled'):
        permission_sync = await _sync_unverified_channel_access(guild, verification)
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            raise web.HTTPBadGateway(text=f'Could not persist welcome settings: {type(exc).__name__}')
    response = {'ok': True}
    if permission_sync and permission_sync.get('warning'):
        response['warning'] = permission_sync['warning']
    elif permission_sync:
        response['permissions_updated'] = permission_sync['updated']
    return web.json_response(response)

async def api_update_logs(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    enabled = payload.get('enabled', cfg.get('logging_enabled', True))
    if not isinstance(enabled, bool):
        raise web.HTTPBadRequest(text='enabled must be true or false')
    cfg['logging_enabled'] = enabled
    channel_id = payload.get('channel_id', cfg.get('log_channel'))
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
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            raise web.HTTPBadGateway(text=f'Could not persist logging settings: {type(exc).__name__}')
    return web.json_response({'ok': True})


async def _save_dashboard_config():
    cloud_save = save_config(config)
    if cloud_save is not None:
        try:
            await asyncio.wrap_future(cloud_save)
        except Exception as exc:
            raise web.HTTPBadGateway(text=f'Could not persist settings: {type(exc).__name__}')

async def _finish_community_module_sync(guild: discord.Guild, changed: dict[str, bool], previous: dict[str, bool]) -> None:
    try:
        count = await sync_guild_module_commands(guild)
        _module_sync_status[guild.id] = {'state': 'complete', 'enabled': True, 'commands_synced': count, 'error': None}
    except Exception as exc:
        print(f'NEXUS community module command sync failed: guild={guild.id} error={type(exc).__name__}: {exc}', flush=True)
        for module, enabled in previous.items():
            gcfg(guild.id).setdefault('enabled_modules', {})[module] = enabled
        save_config(config)
        _module_sync_status[guild.id] = {'state': 'failed', 'enabled': False, 'commands_synced': None, 'error': f'{type(exc).__name__}: {exc}'}
        try:
            await sync_guild_module_commands(guild)
        except Exception as restore_exc:
            print(f'NEXUS community module command restore failed: guild={guild.id} error={type(restore_exc).__name__}: {restore_exc}', flush=True)



async def api_update_community(request: web.Request):
    guild, cfg = await _api_guild(request)
    payload = await request.json()
    if not isinstance(payload, dict) or set(payload) - {'suggestion_channel_id'}:
        raise web.HTTPBadRequest(text='Choose a valid Community setting.')
    value = payload.get('suggestion_channel_id')
    if value in (None, ''):
        cfg.setdefault('community_config', {})['suggestion_channel_id'] = None
    else:
        try: channel_id = int(value)
        except (TypeError, ValueError): raise web.HTTPBadRequest(text='Choose a valid suggestion channel.')
        if not isinstance(guild.get_channel(channel_id), discord.TextChannel):
            raise web.HTTPBadRequest(text='Suggestion channel must be a text channel in this server.')
        cfg.setdefault('community_config', {})['suggestion_channel_id'] = channel_id
    await _save_dashboard_config()
    return web.json_response({'ok': True, 'community': cfg['community_config']})

async def api_update_voice(request: web.Request):
    guild, cfg = await _api_guild(request)
    payload = await request.json()
    if not isinstance(payload, dict) or set(payload) - {'hub_channel_id'}:
        raise web.HTTPBadRequest(text='Choose a valid Voice setting.')
    value = payload.get('hub_channel_id')
    if value in (None, ''):
        cfg['tempvoice_hub_id'] = None
    else:
        try: channel_id = int(value)
        except (TypeError, ValueError): raise web.HTTPBadRequest(text='Choose a valid voice channel.')
        if not isinstance(guild.get_channel(channel_id), discord.VoiceChannel):
            raise web.HTTPBadRequest(text='The room creator must be a voice channel in this server.')
        cfg['tempvoice_hub_id'] = channel_id
    await _save_dashboard_config()
    return web.json_response({'ok': True, 'voice': {'hub_channel_id': cfg.get('tempvoice_hub_id')}})

async def _ensure_verification_panel(guild: discord.Guild, settings: dict):
    """Create or refresh the public verification panel in its configured channel."""
    raw_channel_id = settings.get('channel_id')
    channel = guild.get_channel(int(raw_channel_id)) if str(raw_channel_id or '').isdigit() else None
    if not isinstance(channel, discord.TextChannel):
        return {'posted': False, 'warning': 'Choose an available text channel for the verification panel.'}

    embed = discord.Embed(
        title='Verify to access the server',
        description='Welcome! Press the **Verify** button below and answer the private verification question to unlock the server.',
        color=discord.Color.from_str('#376794'),
    )
    embed.set_footer(text='NEXUS Server Verification')
    message = None
    raw_message_id = settings.get('panel_message_id')
    if str(raw_message_id or '').isdigit():
        try:
            message = await channel.fetch_message(int(raw_message_id))
        except discord.NotFound:
            message = None
        except (discord.Forbidden, discord.HTTPException) as exc:
            print(
                f'[VERIFICATION PANEL] Existing panel lookup failed guild={guild.id} '
                f'channel={channel.id}: {type(exc).__name__}: {exc}',
                flush=True,
            )
            return {'posted': False, 'warning': 'NEXUS could not access the existing verification panel. Check its channel permissions.'}

    try:
        if message is not None:
            await message.edit(content=None, embed=embed, view=VerificationPanelView())
            panel_message = message
            action = 'refreshed'
        else:
            panel_message = await send_module_message(channel, embed=embed, view=VerificationPanelView())
            action = 'posted'
        settings['panel_message_id'] = panel_message.id
        print(
            f'[VERIFICATION PANEL] {action.capitalize()} guild={guild.id} '
            f'channel={channel.id} message={panel_message.id}',
            flush=True,
        )
        return {'posted': True, 'warning': None, 'message_id': panel_message.id}
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(
            f'[VERIFICATION PANEL] Could not publish guild={guild.id} '
            f'channel={channel.id}: {type(exc).__name__}: {exc}',
            flush=True,
        )
        return {'posted': False, 'warning': 'Verification settings were saved, but NEXUS could not post the panel. Check Send Messages and Embed Links permissions.'}


async def api_update_verification(request: web.Request):
    guild, cfg = await _api_guild(request)
    try:
        payload = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text='Expected JSON')
    allowed = {'enabled', 'channel_id', 'verified_role_id', 'unverified_role_id', 'max_attempts', 'questions', 'nickname_enabled', 'nickname_prompt'}
    if not isinstance(payload, dict) or set(payload) - allowed:
        raise web.HTTPBadRequest(text='Choose valid verification settings.')
    current = cfg.setdefault('verification', {'enabled': False, 'channel_id': None, 'verified_role_id': None, 'unverified_role_id': None, 'max_attempts': 3})
    enabled = payload.get('enabled', current.get('enabled', False))
    if not isinstance(enabled, bool):
        raise web.HTTPBadRequest(text='Verification enabled must be true or false.')
    channel_raw = payload.get('channel_id', current.get('channel_id'))
    verified_raw = payload.get('verified_role_id', current.get('verified_role_id'))
    unverified_raw = payload.get('unverified_role_id', current.get('unverified_role_id'))
    channel = None
    verified = None
    unverified = None
    if channel_raw not in (None, ''):
        try: channel = guild.get_channel(int(channel_raw))
        except (TypeError, ValueError): channel = None
        if not isinstance(channel, discord.TextChannel):
            raise web.HTTPBadRequest(text='Choose a text channel from this server.')
    for raw, label in ((verified_raw, 'verified'), (unverified_raw, 'unverified')):
        role = None
        if raw not in (None, ''):
            try: role = guild.get_role(int(raw))
            except (TypeError, ValueError): role = None
        if label == 'verified': verified = role
        else: unverified = role
        if raw not in (None, '') and (role is None or role.is_default() or role.managed):
            raise web.HTTPBadRequest(text=f'Choose a valid {label} role from this server.')
    if verified and unverified and verified.id == unverified.id:
        raise web.HTTPBadRequest(text='Verified and unverified roles must be different.')
    bot_member = guild.me
    if enabled:
        if not channel or not verified or not unverified:
            raise web.HTTPBadRequest(text='Choose a verification channel, verified role, and unverified role before enabling verification.')
        if not bot_member or not bot_member.guild_permissions.manage_roles:
            raise web.HTTPForbidden(text='NEXUS needs Manage Roles permission to run verification.')
        if not verified.is_assignable() or not unverified.is_assignable() or verified.position >= bot_member.top_role.position or unverified.position >= bot_member.top_role.position:
            raise web.HTTPBadRequest(text='Move both verification roles below the NEXUS bot role.')
    attempts = payload.get('max_attempts', current.get('max_attempts', 3))
    if isinstance(attempts, bool) or not isinstance(attempts, int) or not 1 <= attempts <= 5:
        raise web.HTTPBadRequest(text='Answer attempts must be between 1 and 5.')
    questions = payload.get('questions', current.get('questions', []))
    if not isinstance(questions, list):
        raise web.HTTPBadRequest(text='Verification questions must be a list.')
    normalized_questions = []
    for item in questions:
        if not isinstance(item, dict):
            raise web.HTTPBadRequest(text='Each verification question must include a prompt and accepted answers.')
        prompt = item.get('prompt', '')
        answers = item.get('answers', [])
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt.strip()) > 500:
            raise web.HTTPBadRequest(text='Each question must contain 1–500 characters.')
        if not isinstance(answers, list) or not answers or any(not isinstance(x, str) or not x.strip() or len(x.strip()) > 500 for x in answers):
            raise web.HTTPBadRequest(text='Add at least one valid accepted answer to every question.')
        cleaned = list(dict.fromkeys(x.strip() for x in answers))
        normalized_questions.append({'prompt': prompt.strip(), 'answers': cleaned})
    if enabled and not normalized_questions:
        raise web.HTTPBadRequest(text='Add at least one question and accepted answer before enabling verification.')
    nickname_enabled = payload.get('nickname_enabled', current.get('nickname_enabled', False))
    nickname_prompt = payload.get('nickname_prompt', current.get('nickname_prompt', 'What would you like your server nickname to be?'))
    if not isinstance(nickname_enabled, bool) or not isinstance(nickname_prompt, str) or len(nickname_prompt.strip()) > 100:
        raise web.HTTPBadRequest(text='Choose a valid nickname onboarding prompt.')
    current.update({'enabled': enabled, 'channel_id': channel.id if channel else None, 'verified_role_id': verified.id if verified else None, 'unverified_role_id': unverified.id if unverified else None, 'max_attempts': attempts, 'questions': normalized_questions, 'nickname_enabled': nickname_enabled, 'nickname_prompt': nickname_prompt.strip() or 'What would you like your server nickname to be?'})
    cfg['verification'] = current
    permission_sync = None
    if enabled and not bot_member.guild_permissions.manage_channels:
        raise web.HTTPForbidden(text='NEXUS also needs Manage Channels permission to restrict unverified channel access.')
    if enabled or cfg.get('verification_channel_overwrites'):
        permission_sync = await _sync_unverified_channel_access(guild, current)
    panel_result = await _ensure_verification_panel(guild, current) if enabled else {'posted': False, 'warning': None}
    cloud_save = save_config(config)
    if cloud_save is not None:
        try: await asyncio.wrap_future(cloud_save)
        except Exception as exc: raise web.HTTPBadGateway(text=f'Could not persist verification settings: {type(exc).__name__}')
    response = {'ok': True, 'verification': copy.deepcopy(current)}
    if permission_sync and permission_sync.get('warning'):
        response['warning'] = permission_sync['warning']
    elif permission_sync:
        response['permissions_updated'] = permission_sync['updated']
    if panel_result.get('warning'):
        response['panel_warning'] = panel_result['warning']
    response['panel_posted'] = bool(panel_result.get('posted'))
    return web.json_response(response)


async def api_update_security(request: web.Request):
    guild, cfg = await _api_guild(request)
    payload = await request.json()
    if not isinstance(payload, dict) or set(payload) - {'alert_channel_id', 'ban_message'}:
        raise web.HTTPBadRequest(text='Choose a valid Security setting.')
    value = payload.get('alert_channel_id')
    if value in (None, ''):
        cfg['antinuke_log_id'] = None
    else:
        try: channel_id = int(value)
        except (TypeError, ValueError): raise web.HTTPBadRequest(text='Choose a valid alert channel.')
        if not isinstance(guild.get_channel(channel_id), discord.TextChannel):
            raise web.HTTPBadRequest(text='Security alerts must go to a text channel in this server.')
        cfg['antinuke_log_id'] = channel_id
    if 'ban_message' in payload:
        message = payload.get('ban_message')
        if not isinstance(message, str) or len(message) > 1900:
            raise web.HTTPBadRequest(text='Ban messages must be 1900 characters or fewer.')
        cfg.setdefault('core_moderation', {})['ban_message'] = message.strip() or 'You have been banned from {server}.\nReason: {reason}'
    await _save_dashboard_config()
    return web.json_response({'ok': True, 'security': {'alert_channel_id': cfg.get('antinuke_log_id'), 'enabled': bool(cfg.get('antinuke_log_id')), 'ban_message': cfg.get('core_moderation', {}).get('ban_message', '')}})


async def api_update_roles_settings(request: web.Request):
    guild, cfg = await _api_guild(request)
    payload = await request.json()
    if not isinstance(payload, dict) or set(payload) - {'auto_role_ids'}:
        raise web.HTTPBadRequest(text='Choose valid role settings.')
    raw_roles = payload.get('auto_role_ids', [])
    if not isinstance(raw_roles, list) or len(raw_roles) > 20:
        raise web.HTTPBadRequest(text='Choose up to 20 automatic roles.')
    clean = []
    for raw in raw_roles:
        try: role_id = int(raw)
        except (TypeError, ValueError): raise web.HTTPBadRequest(text='An automatic role selection is invalid.')
        role = guild.get_role(role_id)
        if not role or role.is_default() or role.managed or not role.is_assignable() or role.position >= guild.me.top_role.position:
            raise web.HTTPBadRequest(text='Every automatic role must be assignable by NEXUS and below its role.')
        clean.append(role_id)
    cfg['auto_role_ids'] = list(dict.fromkeys(clean))
    await _save_dashboard_config()
    return web.json_response({'ok': True, 'roles_settings': {'auto_role_ids': cfg['auto_role_ids']}})


async def api_update_general_settings(request: web.Request):
    guild, cfg = await _api_guild(request)
    payload = await request.json()
    if not isinstance(payload, dict) or set(payload) - {'allowed_bot_roles'}:
        raise web.HTTPBadRequest(text='Choose valid access settings.')
    raw_roles = payload.get('allowed_bot_roles', [])
    if not isinstance(raw_roles, list) or len(raw_roles) > 50:
        raise web.HTTPBadRequest(text='Choose up to 50 allowed roles.')
    clean = []
    for raw in raw_roles:
        try: role_id = int(raw)
        except (TypeError, ValueError): raise web.HTTPBadRequest(text='An allowed role selection is invalid.')
        role = guild.get_role(role_id)
        if not role or role.is_default() or role.managed:
            raise web.HTTPBadRequest(text='Every allowed role must belong to this server.')
        clean.append(role_id)
    cfg['allowed_bot_roles'] = list(dict.fromkeys(clean))
    await _save_dashboard_config()
    return web.json_response({'ok': True, 'general': {'allowed_bot_roles': cfg['allowed_bot_roles']}})

async def start_internal_api():
    app = web.Application(client_max_size=2 * 1024 * 1024)
    app.router.add_get('/', lambda _: web.Response(text='Server Management online'))
    app.router.add_get('/api/guilds/{guild_id}/config', api_guild_config)
    app.router.add_post('/api/guilds/{guild_id}/builder-access', api_builder_access)
    app.router.add_get('/api/guilds/{guild_id}/resources', api_guild_resources)
    app.router.add_post('/api/guilds/{guild_id}/resources', api_create_guild_resource)
    app.router.add_put('/api/guilds/{guild_id}/modules', api_update_modules)
    app.router.add_put('/api/guilds/{guild_id}/echo', api_update_echo)
    app.router.add_put('/api/guilds/{guild_id}/archives', api_update_archives)
    app.router.add_put('/api/guilds/{guild_id}/games', api_update_games)
    app.router.add_put('/api/guilds/{guild_id}/identity', api_update_identity)
    app.router.add_put('/api/guilds/{guild_id}/automod', api_update_automod)
    app.router.add_put('/api/guilds/{guild_id}/tickets', api_update_tickets)
    app.router.add_put('/api/guilds/{guild_id}/welcome', api_update_welcome)
    app.router.add_put('/api/guilds/{guild_id}/logs', api_update_logs)
    app.router.add_put('/api/guilds/{guild_id}/community', api_update_community)
    app.router.add_put('/api/guilds/{guild_id}/voice', api_update_voice)
    app.router.add_put('/api/guilds/{guild_id}/security', api_update_security)
    app.router.add_put('/api/guilds/{guild_id}/verification', api_update_verification)
    app.router.add_put('/api/guilds/{guild_id}/roles_settings', api_update_roles_settings)
    app.router.add_put('/api/guilds/{guild_id}/general', api_update_general_settings)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get('SERVER_MANAGEMENT_INTERNAL_PORT', 10001))
    site = web.TCPSite(runner, '127.0.0.1', port)
    await site.start()
    print(f'NEXUS Server Management module API listening on 127.0.0.1:{port}', flush=True)
