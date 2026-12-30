# -*- coding: utf-8 -*-

# Importing Section 1
import os
import sys
import json
import time
import datetime
import logging
import asyncio
import httpx
import telebot
import tabulate
import shutil
import html
import tempfile
import threading

# Importing Section 2
from pathlib import Path
from pytz import timezone
from pytz.exceptions import UnknownTimeZoneError
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
from logging.handlers import TimedRotatingFileHandler
from telebot import apihelper
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)

# LOADING BAR CONFIG
PBAR = Progress(
    TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
    BarColumn(),
    MofNCompleteColumn(),
    TextColumn("•"),
    TimeElapsedColumn(),
    TextColumn("•"),
    TimeRemainingColumn(),
)

ROOT_DIR = Path(__file__).parent.parent
scrwidth, _ = shutil.get_terminal_size()


def _load_dotenv(env_path=None):
  if env_path is None:
    env_path = ROOT_DIR / ".env"
  if not os.path.exists(env_path):
    return
  with open(env_path, "r", encoding="utf-8") as env_file:
    for raw_line in env_file:
      line = raw_line.strip()
      if not line or line.startswith("#") or "=" not in line:
        continue
      key, value = line.split("=", 1)
      key = key.strip()
      value = value.strip()
      if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1]
      if key:
        os.environ.setdefault(key, value)


_load_dotenv()

# THREAD-SAFE & ATOMIC JSON I/O
CONFIG_LOCK = threading.RLock()
_FILE_LOCKS_GUARD = threading.Lock()
_FILE_LOCKS = {}


def get_file_lock(filepath):
  key = os.path.abspath(str(filepath))
  with _FILE_LOCKS_GUARD:
    if key not in _FILE_LOCKS:
      _FILE_LOCKS[key] = threading.RLock()
    return _FILE_LOCKS[key]


def atomic_write_json(filepath, data):
  filepath = str(filepath)
  parent = os.path.dirname(os.path.abspath(filepath))
  os.makedirs(parent, exist_ok=True)
  tmp_path = None
  with get_file_lock(filepath):
    try:
      with tempfile.NamedTemporaryFile(
          mode="w",
          encoding="utf-8",
          dir=parent,
          delete=False,
          suffix=".tmp",
      ) as tmp:
        tmp_path = tmp.name
        json.dump(data, tmp, indent=2)
        tmp.flush()
        os.fsync(tmp.fileno())
      os.replace(tmp_path, filepath)
      tmp_path = None
    finally:
      if tmp_path and os.path.exists(tmp_path):
        try:
          os.remove(tmp_path)
        except OSError:
          pass


def load_json_file(filepath, default=None):
  filepath = str(filepath)
  with get_file_lock(filepath):
    if not os.path.exists(filepath):
      if default is not None:
        return default
      raise FileNotFoundError(filepath)
    with open(filepath, "r", encoding="utf-8") as f:
      return json.load(f)


# DATABASE CONFIG
configdir = f"{ROOT_DIR}/database/config.json"


def configfile(configname=configdir):
  with CONFIG_LOCK:
    with open(configname, "r", encoding="utf-8") as cfg_file:
      return json.load(cfg_file)


def update_config(mutator, configname=configdir):
  with CONFIG_LOCK:
    cfg = configfile(configname)
    mutator(cfg)
    atomic_write_json(configname, cfg)
    if os.path.abspath(str(configname)) == os.path.abspath(str(configdir)):
      config.clear()
      config.update(cfg)
    return cfg


config = configfile()

# PATH CONFIG
apidir       = config['Path']['api']
databasebdir = config['Path']['database']
logdir       = config['Path']['log']
downloaddir  = config['Path']['download']
telegramdir  = config['Path']['telegram']
tempdir      = config['Path']['temp']
nogilocalmsg = f"{ROOT_DIR}/database/messagelocalnogi.json"
sakulocalmsg = f"{ROOT_DIR}/database/messagelocalsaku.json"
hinalocalmsg = f"{ROOT_DIR}/database/messagelocalhina.json"

# SUBSPATH CONFIG
groupsdir      = config['SubsPath']['groups']
membersdir     = config['SubsPath']['members']
thumbnaildir   = config['SubsPath']['thumbnail']
phone_imagedir = config['SubsPath']['phone_image']
nogidir        = config['SubsPath']['nogizaka46']
sakudir        = config['SubsPath']['sakurazaka46']
hinadir        = config['SubsPath']['hinatazaka46']

# Ensure required runtime directories exist before configuring logging
os.makedirs(f"{ROOT_DIR}{logdir}", exist_ok=True)
os.makedirs(f"{ROOT_DIR}{tempdir}", exist_ok=True)

# Logging Section
logging.basicConfig(
  level    = logging.INFO,
  format   = "%(asctime)s - %(levelname)s - %(message)s",
  handlers = [
        logging.handlers.TimedRotatingFileHandler(
          filename    = f"{ROOT_DIR}{logdir}/logging.log",
          when        = 'midnight',
          backupCount = 7,
          encoding    = 'utf-8',
          delay       = 0,
        ),
        logging.StreamHandler(sys.stdout)
    ]
)

# KEY-VALUE CONFIG
nullvalue = ("", [], None, 0, False)

# GROUPS LIST CONFIG
sakamichigroups = ['nogizaka46', 'sakurazaka46', 'hinatazaka46']
groups          = config['Databases']['groups']
members         = config['Databases']['members']
thumbnail       = config['Databases']['thumbnail']
phone_image     = config['Databases']['phone_image']


# TIMEZONE CONFIG
def get_timezone():
  tz_name = configfile()['Timezone']['TZ']
  try:
    return timezone(tz_name)
  except UnknownTimeZoneError:
    return timezone('Asia/Jakarta')


def get_now_tz():
  return datetime.datetime.now(get_timezone())


def get_yesterday_tz():
  return get_now_tz() - datetime.timedelta(days=1)


NOW = datetime.datetime.now()
UTC = datetime.datetime.now(timezone('UTC'))
WIB = get_now_tz()
YST = get_yesterday_tz()

# LOGGING PHRASE CONFIG
refreshtokenundefined  = 'Maaf, harap memasukkan refresh token %%% terlebih dahulu'
refreshtokendenied     = 'Maaf, sepertinya refresh token %%% yang anda masukkan salah'
refreshtokenupdated    = 'Refresh token %grup% berhasil diupdate!'
accesstokenundefined   = 'Maaf, akses token %%% kosong, harap update akses token terlebih dahulu!'
accesstokenupdated     = 'Berhasil mengupdate akses token %%%'
accesstokenadded       = 'Menambahkan akses token %%% ke headers...'
accesstokenvalid       = 'Akses token %%% valid!'
accesstokenexpired     = 'Ups, sepertinya akses token %%% salah atau sudah tidak berlaku'
gmlistundefined        = 'Database list %%%0 %%% kosong, harap update terlebih dahulu!'
pleaseupdategmlist     = 'Harap mengupdate list %%%0 %%% terlebih dahulu!'
gmlistdbupdated        = 'Berhasil mengupdate list %%%0 %%%'
downloadsuccess        = 'File %%% berhasil diunduh di direktori %dir%'
downloadsuccessv2      = 'File %file% berhasil diunduh!'
alreadydownloaded      = 'File %%% telah diunduh!'
foldercreated          = 'Folder %%% berhasil dibuat!'
subscriptionupdated    = 'Daftar member %%% yang disubscribe berhasil diupdate!'
teleserviceupdated     = 'Database service telegram %group% diupdate'
wrongmembername        = 'Ups, sepertinya nama member yang anda masukkan di bawah ini salah!'


# BASIC FUNCTION CONFIG
def create_notexist_dir(dirpath, logger=True):
  if not os.path.exists(dirpath):
    os.makedirs(dirpath)
    if logger:
      logging.info(foldercreated.replace('%%%', dirpath))
      return


def memidformatter(memid, groupname):
  if isinstance(memid, str):
    cfg = configfile()
    for group in cfg['Sakamichi_App'][groupname][groups]:
      for subslist in cfg['Sakamichi_App'][groupname]['subscribed_members']:
        if memid == group['name'].replace(' ', '') and memid == subslist['name'].replace(' ', ''):
          return group['id']
  elif isinstance(memid, int):
    return str(memid)


def dateformatter(date):
  if isinstance(date, str):
    date = datetime.datetime.strptime(date.replace('.', '-').replace(' ', '-'), '%Y-%m-%d').date()
  return date


def remove_indent(longtext):
  lines = longtext.split('\n')
  lines = [line.strip() for line in lines]
  result = '\n'.join(lines)
  return result


def browser_errlog(value):
  try:
    body = value.json()
  except Exception:
    body = value.text[:500]
  logging.error(remove_indent(f"\n \
  {'=' * scrwidth}\n \
  {value.status_code}\n \
  {value.url}\n \
  {body}\n \
  {'=' * scrwidth}"))


def date_list(fromdate, todate):
  fromdate = datetime.datetime.strptime(fromdate, "%Y-%m-%d")
  enddate = datetime.datetime.strptime(todate, "%Y-%m-%d")
  daterange = [fromdate + datetime.timedelta(days=i) for i in range(0, (enddate - fromdate).days + 1)]
  datestr = [d.strftime('%Y-%m-%d') for d in daterange]
  return datestr


# TELEGRAM CONFIG
def _parse_int_env(name, fallback):
  raw = os.environ.get(name)
  if raw is None or raw.strip() == "":
    return fallback
  try:
    return int(raw.strip())
  except ValueError:
    return fallback


def get_servicemode():
  return os.environ.get("TELEGRAM_SERVICE_MODE") or configfile()['Telegram_Config']['servicemode']


def teletoken():
  cfg_tg = configfile()['Telegram_Config']
  mode = get_servicemode()
  if mode == 'debug':
    return os.environ.get("TELEGRAM_DEBUG_TOKEN") or cfg_tg['botdebugtoken']
  return os.environ.get("TELEGRAM_BOT_TOKEN") or cfg_tg['botfinaltoken']


def telechatid():
  cfg_tg = configfile()['Telegram_Config']
  mode = get_servicemode()
  if mode == 'debug':
    return _parse_int_env("TELEGRAM_DEBUG_GROUP", cfg_tg['botdebuggroup'])
  return _parse_int_env("TELEGRAM_FINAL_GROUP", cfg_tg['botfinalgroup'])


def get_ownerid():
  return _parse_int_env("TELEGRAM_OWNER_ID", configfile()['Telegram_Config']['ownerid'])


def get_prefix():
  env_prefix = os.environ.get("TELEGRAM_PREFIX")
  if env_prefix is not None and env_prefix != "":
    return env_prefix
  return configfile()['Telegram_Config'].get('prefix', '〇〇')


service       = config['Telegram_Config']['service']
servicemode   = get_servicemode()
botdebugtoken = os.environ.get("TELEGRAM_DEBUG_TOKEN") or config['Telegram_Config']['botdebugtoken']
botdebuggroup = _parse_int_env("TELEGRAM_DEBUG_GROUP", config['Telegram_Config']['botdebuggroup'])
botfinaltoken = os.environ.get("TELEGRAM_BOT_TOKEN") or config['Telegram_Config']['botfinaltoken']
botfinalgroup = _parse_int_env("TELEGRAM_FINAL_GROUP", config['Telegram_Config']['botfinalgroup'])
ownerid       = get_ownerid()
prefix        = get_prefix()

tabulate.PRESERVE_WHITESPACE = True


def telemessagelogger(message):
  from_id = getattr(getattr(message, 'from_user', None), 'id', '-')
  from_un = getattr(getattr(message, 'from_user', None), 'username', '-')
  logging.info(remove_indent(f"\n \
  {'=' * scrwidth}\n \
  - ID Pengirim : {from_id}\n \
  - UN Pengirim : {from_un}\n \
  - ID Chat     : {message.chat.id}\n \
  - Tipe Chat   : {message.chat.type}\n \
  - Pesan       : {message.text}\n \
  {'=' * scrwidth}"))
  return


def telecalllogger(call):
  from_user = getattr(call, 'from_user', None)
  from_id = getattr(from_user, 'id', '-')
  from_un = getattr(from_user, 'username', '-')
  msg = getattr(call, 'message', None)
  chat_id = msg.chat.id if msg and getattr(msg, 'chat', None) else '-'
  chat_type = msg.chat.type if msg and getattr(msg, 'chat', None) else '-'
  logging.info(remove_indent(f"\n \
  {'=' * scrwidth}\n \
  - ID Pengirim : {from_id}\n \
  - UN Pengirim : {from_un}\n \
  - ID Chat     : {chat_id}\n \
  - Tipe Chat   : {chat_type}\n \
  - Call Key    : {call.data}\n \
  {'=' * scrwidth}"))
  return


def report_message(message):
  from_user = getattr(message, 'from_user', None)
  from_id = html.escape(str(getattr(from_user, 'id', '-')))
  from_un = html.escape(str(getattr(from_user, 'username', '-')))
  chat_id = html.escape(str(message.chat.id))
  chat_type = html.escape(str(message.chat.type))
  msg_text = html.escape(str(message.text or ''))
  body = remove_indent(f"""==============================
  WARNING! Intruders detected!
  ==============================
  - ID Pengirim : {from_id}
  - UN Pengirim : {from_un}
  - ID Chat     : {chat_id}
  - Tipe Chat   : {chat_type}
  - Pesan       : {msg_text}
  ==============================""")
  return f"<pre>{body}</pre>"


def telegroupservicetoggler(group):
  def _mutate(cfg):
    cfg['Sakamichi_App'][group]['telegram_services']['services'] = not cfg['Sakamichi_App'][group]['telegram_services']['services']
  update_config(_mutate)


def telememberservicetoggler(calltext, group):
  memid = int(calltext.split('-')[1])

  def _mutate(cfg):
    for member in cfg['Sakamichi_App'][group]['telegram_services']['members']:
      if member['id'] == memid:
        member['service'] = not member['service']
        break
  update_config(_mutate)


def grouplister(group, appendto):
  cfg = configfile()
  services = cfg['Sakamichi_App'][group]['telegram_services']['services']
  if not services:
    return
  for memberlist in cfg['Sakamichi_App'][group]['telegram_services']['members']:
    if memberlist.get('service') is True:
      appendto.append(memberlist['id'])


def update_refresh_token(grup, refreshtoken):
  def _mutate(cfg):
    cfg['Sakamichi_App'][grup]['refresh_token'] = refreshtoken
  update_config(_mutate)
  logging.info(refreshtokenupdated.replace('%grup%', grup))


def get_subsinfo(group):
  cfg = configfile()
  sublists = [
      [
          realmember['id'],
          realmember['subscription'].get('end_at', 'None').split('T')[0].replace('-', '') if member['service'] else '',
          realmember['name']
      ]
      for realmember in cfg['Sakamichi_App'][group]['subscribed_members']
      for member in cfg['Sakamichi_App'][group]['telegram_services']['members']
      if member['id'] == realmember['id'] and member['service']
  ]
  if sublists:
    return tabulate.tabulate(
        sublists,
        headers=["ID", "Exp", "Member"],
        colalign=("center", "center", "left"),
        disable_numparse=True,
        maxcolwidths=[2, 10, 11],
        tablefmt="rst",
    )
  else:
    return "Maaf, layanan tidak tersedia!"


# TELEGRAM MESSAGE PHRASE CONFIG (HTML)
replystart = (
    "Halo %user%!\n"
    "Perkenalkan, bot ini bernama Miyumiyuland_bot. "
    "Bot ini didesain untuk menyinkronisasikan pesan "
    "dari tiga aplikasi Sakamichi Mobile Message ke telegram. "
    "Pembuat bot ini bermaksud agar memudahkan pengguna "
    "untuk mengarsipkan pesan dari ketiga aplikasi tersebut."
)

preventintruders = (
    "Mohon maaf, anda tidak diperkenankan untuk menjalankan perintah ini."
)

configmessages = (
    "<pre>=============================\n"
    "         KONFIGURASI         \n"
    "=============================\n"
    "Harap pilih salah satu menu\n"
    "dibawah ini.\n"
    "- Update database\n"
    "Opsi untuk mengupdate list\n"
    "member langganan kalian.\n"
    "- Service toggle\n"
    "Opsi untuk mengaktifkan atau\n"
    "menonaktifkan layanan.</pre>"
)

selectgm = (
    "<pre>=============================\n"
    "         KONFIGURASI         \n"
    "=============================\n"
    "Pilih layanan yang ingin\n"
    "diaktifkan atau\n"
    "dinonaktifkan.</pre>"
)

syncstarted = "Sinkronisasi dimulai ! 🫡"

syncstopped = "Sinkronisasi telah dihentikan ! 🫡"

incorrectsubsinfo = (
    "Maaf, command yang anda masukkan salah. "
    "Harap masukkan nama grup (nogizaka46, sakurazaka46, hinatazaka46).\n"
    "Contoh :\n"
    "/subsinfo nogizaka46"
)

incorrectsendpast = (
    "Maaf, command yang anda masukkan salah. "
    "Harap masukkan nama grup (nogizaka46, sakurazaka46, hinatazaka46) "
    "dan diikuti oleh nama member tanpa spasi!\n"
    "Contoh :\n"
    "/sendpastmessage nogizaka46 柴田柚菜"
)

aboutmessage = (
    "<b>MENGENAI BOT</b>\n"
    "<pre>Nama   : Miyumiyuland_bot\n"
    "Versi  : 2.1.0</pre>\n\n"
    "<b>CHANGELOG</b>\n"
    "- Perbaikan keamanan akses callback dan .env\n"
    "- Perbaikan stabilitas sync, timezone, dan atomic JSON\n"
    "- Perbaikan pengiriman media dan HTML formatting"
)
