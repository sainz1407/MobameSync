# -*- coding: utf-8 -*-

# Importing Section
import sys
import os
import time
import logging
import re
import html
import uuid
from functools import wraps
from pathlib import Path
from threading import Lock, Event, Thread
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
  sys.path.insert(0, str(PROJECT_ROOT))

import httpx
import requests
from pydub import AudioSegment
from telebot.apihelper import ApiTelegramException
from database.config import *
import main

# GLOBAL CONFIG SECTION
apihelper.SESSION_TIME_TO_LIVE = 5 * 60
mobamebot = telebot.TeleBot(teletoken())

SYNC_INTERVAL_SECONDS = 10
TELEGRAM_MAX_TEXT_LEN = 4096
TELEGRAM_MAX_CAPTION_LEN = 1024
TELEGRAM_MAX_URL_VIDEO_BYTES = 18_000_000
TELEGRAM_MAX_UPLOAD_BYTES = 50 * 1024 * 1024

syncstate = False
auto_scheduler_enabled = True
_auto_stopped_by_scheduler = False

sync_lock = Lock()
sync_stop_event = Event()
_sync_thread = None
_send_lock = Lock()


# Suppress only noisy transient TeleBot polling exit warnings while keeping ERROR/CRITICAL visible
class _TeleBotNoiseFilter(logging.Filter):
  _NOISY_SUBSTRINGS = (
      "Infinity polling: polling exited",
      "Break infinity polling",
  )

  def filter(self, record):
    if record.levelno >= logging.ERROR:
      return True
    msg = record.getMessage()
    return not any(s in msg for s in self._NOISY_SUBSTRINGS)


_telebot_noise_filter = _TeleBotNoiseFilter()
for _logger_name in ("TeleBot", "telebot"):
  logging.getLogger(_logger_name).addFilter(_telebot_noise_filter)


# HELPER FUNCTIONS
def _safe_delete_message(chat_id, message_id):
  if message_id is None:
    return
  try:
    mobamebot.delete_message(chat_id=chat_id, message_id=message_id)
  except Exception as e:
    logging.debug(f"Could not delete message {message_id} in chat {chat_id}: {e}")


def _schedule_delete(chat_id, message_ids, delay=3):
  if isinstance(message_ids, int):
    message_ids = [message_ids]

  def _worker():
    time.sleep(delay)
    for mid in message_ids:
      _safe_delete_message(chat_id, mid)

  Thread(target=_worker, daemon=True).start()


def _send_temp_notice(chat_id, text, user_message_id=None, delay=3, parse_mode=None):
  if user_message_id is not None:
    _safe_delete_message(chat_id, user_message_id)
  kwargs = {"chat_id": chat_id, "text": text}
  if parse_mode:
    kwargs["parse_mode"] = parse_mode
  msg = mobamebot.send_message(**kwargs)
  _schedule_delete(chat_id, [msg.message_id], delay=delay)
  return msg


def _safe_edit_message(chat_id, message_id, text, parse_mode="HTML", reply_markup=None):
  try:
    return mobamebot.edit_message_text(
        chat_id=chat_id,
        message_id=message_id,
        text=text,
        parse_mode=parse_mode,
        reply_markup=reply_markup,
    )
  except ApiTelegramException as e:
    if "message is not modified" in str(e).lower():
      return None
    raise


def _handle_intruder(message):
  _send_temp_notice(
      message.chat.id,
      preventintruders,
      user_message_id=message.message_id,
      delay=3,
      parse_mode="HTML",
  )
  try:
    mobamebot.send_message(get_ownerid(), text=report_message(message), parse_mode="HTML")
  except Exception as e:
    logging.error(f"Failed to send intruder report: {e}")
  telemessagelogger(message)


def owner_only(func):
  @wraps(func)
  def wrapper(message, *args, **kwargs):
    owner_id = get_ownerid()
    from_user = getattr(message, "from_user", None)
    if from_user is not None and from_user.id == owner_id and message.chat.id == owner_id:
      return func(message, *args, **kwargs)
    _handle_intruder(message)
    return None
  return wrapper


def _format_text(raw_text, member_tag, owner_prefix):
  replaced = re.sub(r'[%％]{1,}', owner_prefix, raw_text)
  return f"{replaced}\n\n#{member_tag}"


def _split_text(text, max_len=TELEGRAM_MAX_TEXT_LEN):
  if len(text) <= max_len:
    return [text]
  chunks = []
  remaining = text
  while len(remaining) > max_len:
    split_at = remaining.rfind('\n', 0, max_len)
    if split_at <= 0:
      split_at = max_len
    chunks.append(remaining[:split_at])
    remaining = remaining[split_at:].lstrip('\n')
  if remaining:
    chunks.append(remaining)
  return chunks


def _record_sent_message(localmsgdb, msg_id):
  with get_file_lock(localmsgdb):
    localmsgid = load_json_file(localmsgdb, default=[])
    if msg_id not in localmsgid:
      localmsgid.append(msg_id)
      atomic_write_json(localmsgdb, localmsgid)


def _allowed_chat_ids():
  raw_ids = [get_ownerid(), telechatid(), botdebuggroup, botfinalgroup]
  return {cid for cid in raw_ids if cid not in ("", None)}


def _is_in_scheduler_window():
  hour = get_now_tz().hour
  return hour >= 23 or hour < 4


# BACKGROUND SYNC & SCHEDULER
def _start_sync_background(source="manual"):
  global syncstate, _auto_stopped_by_scheduler, _sync_thread
  with sync_lock:
    if syncstate and _sync_thread is not None and _sync_thread.is_alive():
      return False
    syncstate = True
    sync_stop_event.clear()
    if source == "manual":
      _auto_stopped_by_scheduler = False

    def _runner():
      global syncstate
      logging.info(f"Sync loop started (source={source}) at {get_now_tz().strftime('%Y-%m-%d %H:%M:%S')}")
      try:
        while not sync_stop_event.is_set():
          try:
            syncer()
            sync_stop_event.wait(SYNC_INTERVAL_SECONDS)
          except Exception as e:
            logging.error(f"Error di loop sinkronisasi: {e}")
            sync_stop_event.wait(30)
      finally:
        with sync_lock:
          syncstate = False
        logging.info("Sync loop exited.")

    _sync_thread = Thread(target=_runner, daemon=True)
    _sync_thread.start()
    return True


def _stop_sync_background(by_scheduler=False):
  global syncstate, _auto_stopped_by_scheduler
  with sync_lock:
    if not syncstate:
      if not by_scheduler:
        _auto_stopped_by_scheduler = False
      return False
    syncstate = False
    sync_stop_event.set()
    _auto_stopped_by_scheduler = by_scheduler
    logging.info(f"Stop sync requested (by_scheduler={by_scheduler}).")
    return True


def _auto_sync_scheduler():
  while True:
    try:
      if not auto_scheduler_enabled:
        time.sleep(30)
        continue
      in_window = _is_in_scheduler_window()
      if in_window and syncstate:
        _stop_sync_background(by_scheduler=True)
      elif not in_window and _auto_stopped_by_scheduler and not syncstate:
        _start_sync_background(source="scheduler")
    except Exception as e:
      logging.error(f"Scheduler error: {e}")
    time.sleep(30)


# Jalankan scheduler di background
Thread(target=_auto_sync_scheduler, daemon=True).start()


# MESSAGE SENDER & RECORDER (UNIFIED, ORDERED, ATOMIC)
def message_sender_and_recorder(grup, servermsgdb, localmsgdb):
  def _send_with_retry(send_func, label, max_attempt=6):
    for attempt in range(1, max_attempt + 1):
      try:
        send_func()
        time.sleep(1.0)
        return True
      except ApiTelegramException as e:
        if getattr(e, "error_code", None) == 429:
          m = re.search(r'retry after (\d+)', str(e))
          wait = int(m.group(1)) if m else 30
          logging.warning(f"{label} rate limit, wait {wait}s (attempt {attempt}/{max_attempt})")
          time.sleep(wait + 1)
          continue
        logging.error(f"{label} Telegram API error: {e}")
        return False
      except Exception as e:
        logging.error(f"{label} unexpected send error: {e} (attempt {attempt}/{max_attempt})")
        time.sleep(2)
    logging.error(f"{label} gagal dikirim setelah {max_attempt} percobaan")
    return False

  def _send_text_chunks(text, label):
    for chunk in _split_text(text, TELEGRAM_MAX_TEXT_LEN):
      ok = _send_with_retry(
          lambda c=chunk: mobamebot.send_message(
              chat_id=telechatid(),
              text=c,
              disable_web_page_preview=True,
          ),
          label,
      )
      if not ok:
        return False
    return True

  with _send_lock:
    cfg = configfile()
    membersdb = cfg['Sakamichi_App'][grup]['telegram_services']['members']
    members_by_id = {m['id']: m for m in membersdb}
    owner_prefix = get_prefix()
    localmsgid_set = set(load_json_file(localmsgdb, default=[]))
    chat_id = telechatid()

    for servermessage in servermsgdb:
      msg_id = servermessage.get('id')
      if servermessage.get('state') != 'published' or msg_id in localmsgid_set:
        continue

      memberdb = members_by_id.get(servermessage.get('group_id'))
      if memberdb is None:
        logging.warning(f"Member dengan group_id={servermessage.get('group_id')} tidak ditemukan di service {grup}")
        continue

      member_tag = memberdb['name'].replace(' ', '')
      msg_type = servermessage.get('type')
      has_text = bool(servermessage.get('text'))
      message_sent = False

      try:
        # Text messages
        if msg_type == 'text':
          full_text = _format_text(servermessage.get('text', ''), member_tag, owner_prefix)
          message_sent = _send_text_chunks(full_text, f"[{grup}] text #{member_tag}")

        # Picture messages
        elif msg_type == 'picture':
          if has_text:
            full_text = _format_text(servermessage['text'], member_tag, owner_prefix)
            if len(full_text) <= TELEGRAM_MAX_CAPTION_LEN:
              message_sent = _send_with_retry(
                  lambda cap=full_text, url=servermessage['file']: mobamebot.send_photo(
                      chat_id=chat_id,
                      photo=url,
                      caption=cap,
                  ),
                  f"[{grup}] photo-with-text #{member_tag}",
              )
            else:
              photo_ok = _send_with_retry(
                  lambda tag=member_tag, url=servermessage['file']: mobamebot.send_photo(
                      chat_id=chat_id,
                      photo=url,
                      caption=f"#{tag}",
                  ),
                  f"[{grup}] photo #{member_tag}",
              )
              if photo_ok:
                message_sent = _send_text_chunks(full_text, f"[{grup}] photo-text #{member_tag}")
          else:
            message_sent = _send_with_retry(
                lambda tag=member_tag, url=servermessage['file']: mobamebot.send_photo(
                    chat_id=chat_id,
                    photo=url,
                    caption=f"#{tag}",
                ),
                f"[{grup}] photo #{member_tag}",
            )

        # Voice messages
        elif msg_type == 'voice':
          m4a_path = ''
          mp3_path = ''
          try:
            parsed_url = urlparse(servermessage['file'])
            filename = os.path.basename(parsed_url.path) or f"voice_{msg_id}.m4a"
            m4a_path = str(Path(f"{ROOT_DIR}{tempdir}") / filename)
            mp3_candidate = str(Path(m4a_path).with_suffix('.mp3'))
            mp3_path = mp3_candidate if mp3_candidate != m4a_path else m4a_path + '.mp3'
            os.makedirs(os.path.dirname(m4a_path), exist_ok=True)

            response = httpx.get(servermessage['file'], timeout=30, follow_redirects=True)
            if response.status_code != 200 or not response.content:
              logging.error(f"Failed to download voice file: HTTP {response.status_code}")
              continue
            with open(m4a_path, 'wb') as f:
              f.write(response.content)

            AudioSegment.from_file(m4a_path).export(mp3_path, format="mp3")

            if has_text:
              full_text = _format_text(servermessage['text'], member_tag, owner_prefix)
              caption = full_text if len(full_text) <= TELEGRAM_MAX_CAPTION_LEN else f"#{member_tag}"
              extra_text = full_text if len(full_text) > TELEGRAM_MAX_CAPTION_LEN else None
            else:
              caption = f"#{member_tag}"
              extra_text = None

            def _send_audio_file():
              with open(mp3_path, 'rb') as audio:
                mobamebot.send_audio(chat_id=chat_id, audio=audio, caption=caption)

            audio_ok = _send_with_retry(_send_audio_file, f"[{grup}] voice #{member_tag}")
            if audio_ok and extra_text:
              message_sent = _send_text_chunks(extra_text, f"[{grup}] voice-text #{member_tag}")
            else:
              message_sent = audio_ok
          except Exception as e:
            logging.error(f"Error processing voice message: {e}")
          finally:
            for path in (m4a_path, mp3_path):
              if path and os.path.exists(path):
                try:
                  os.remove(path)
                except OSError:
                  pass

        # Video messages
        elif msg_type == 'video':
          videopath = ''
          try:
            file_url = servermessage['file']
            content_length = 0
            try:
              head_resp = httpx.head(file_url, timeout=30, follow_redirects=True)
              content_length = int(head_resp.headers.get('content-length', 0) or 0)
            except Exception as head_err:
              logging.warning(f"[{grup}] HEAD video gagal ({head_err}), fallback ke stream download.")

            if has_text:
              full_text = _format_text(servermessage['text'], member_tag, owner_prefix)
              caption = full_text if len(full_text) <= TELEGRAM_MAX_CAPTION_LEN else f"#{member_tag}"
              extra_text = full_text if len(full_text) > TELEGRAM_MAX_CAPTION_LEN else None
            else:
              caption = f"#{member_tag}"
              extra_text = None

            if 0 < content_length <= TELEGRAM_MAX_URL_VIDEO_BYTES:
              vid_ok = _send_with_retry(
                  lambda url=file_url, cap=caption: mobamebot.send_video(
                      chat_id=chat_id,
                      video=url,
                      caption=cap,
                  ),
                  f"[{grup}] video #{member_tag}",
              )
            else:
              parsed_url = urlparse(file_url)
              filename = os.path.basename(parsed_url.path) or f"video_{msg_id}.mp4"
              videopath = str(Path(f"{ROOT_DIR}{tempdir}") / filename)
              os.makedirs(os.path.dirname(videopath), exist_ok=True)

              with httpx.stream("GET", file_url, timeout=httpx.Timeout(120.0), follow_redirects=True) as resp:
                if resp.status_code != 200:
                  logging.error(f"Failed to stream-download video file: HTTP {resp.status_code}")
                  continue
                with open(videopath, 'wb') as tempvid:
                  for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                    tempvid.write(chunk)

              file_size = os.path.getsize(videopath)
              if file_size > TELEGRAM_MAX_UPLOAD_BYTES:
                logging.error(
                    f"[{grup}] Video ID {msg_id} ({file_size / (1024 * 1024):.1f} MB) melebihi batas upload Bot API (50 MB). Dilewati."
                )
                message_sent = True
                vid_ok = False
                extra_text = None
              else:
                def _send_large_video():
                  with open(videopath, 'rb') as videofile:
                    mobamebot.send_video(
                        chat_id=chat_id,
                        video=videofile,
                        caption=caption,
                        timeout=120,
                    )

                vid_ok = _send_with_retry(_send_large_video, f"[{grup}] large-video #{member_tag}")

            if not message_sent:
              if vid_ok and extra_text:
                message_sent = _send_text_chunks(extra_text, f"[{grup}] video-text #{member_tag}")
              else:
                message_sent = vid_ok
          except Exception as e:
            logging.error(f"Error processing video message: {e}")
          finally:
            if videopath and os.path.exists(videopath):
              try:
                os.remove(videopath)
              except OSError:
                pass

        else:
          logging.warning(f"[{grup}] Unknown message type '{msg_type}' for ID {msg_id}; marking as processed.")
          message_sent = True

      except Exception as e:
        logging.error(f"Error processing {msg_type} message: {e}")
        message_sent = False

      if message_sent:
        _record_sent_message(localmsgdb, msg_id)
        localmsgid_set.add(msg_id)
      else:
        logging.warning(f"Message ID {msg_id} belum berhasil dikirim, akan dicoba lagi di sync berikutnya")


def syncer():
  group_targets = [
      ('nogizaka46', main.Nogizaka, nogilocalmsg),
      ('sakurazaka46', main.Sakurazaka, sakulocalmsg),
      ('hinatazaka46', main.Hinatazaka, hinalocalmsg),
  ]
  for group_name, client_obj, local_db in group_targets:
    active_members = []
    grouplister(group_name, active_members)
    if not active_members:
      continue
    try:
      messages = client_obj.stream_timelines(active_members)
      message_sender_and_recorder(group_name, messages, local_db)
    except Exception as e:
      logging.error(f"syncer({group_name}) error: {e}")
      time.sleep(5)


# INLINE KEYBOARD BUILDERS (NATIVE pyTelegramBotAPI)
def _build_inline_keyboard(items, items_in_row=3, extra_rows=None):
  markup = InlineKeyboardMarkup()
  for i in range(0, len(items), items_in_row):
    row = [
        InlineKeyboardButton(text=item["text"], callback_data=item["callback_data"])
        for item in items[i:i + items_in_row]
    ]
    markup.row(*row)
  if extra_rows:
    for row_items in extra_rows:
      row = [
          InlineKeyboardButton(text=item["text"], callback_data=item["callback_data"])
          for item in row_items
      ]
      markup.row(*row)
  return markup


def configkeyboard():
  return _build_inline_keyboard(
      items=[
          {"text": "Group Toggle", "callback_data": "grouptoggleservice"},
          {"text": "Member Toggle", "callback_data": "membertoggleservice"},
      ],
      items_in_row=2,
      extra_rows=[
          [{"text": "Update Database", "callback_data": "updatedb"}],
          [{"text": "Batal", "callback_data": "cancel"}],
      ],
  )


def grouptogglepagekeyboardgenerator():
  cfg = configfile()
  grouplists = []
  for group in sakamichigroups:
    isservice = cfg['Sakamichi_App'][group]['telegram_services']['services']
    kanjiname = cfg['Sakamichi_App'][group]['telegram_services']['kanjiname']
    grouplists.append({
        "text": f"✓ {kanjiname}" if isservice else kanjiname,
        "callback_data": f"{kanjiname}toggle",
    })
  return _build_inline_keyboard(
      items=grouplists,
      items_in_row=3,
      extra_rows=[[
          {"text": "Kembali", "callback_data": "backtoconfig"},
          {"text": "Batal", "callback_data": "cancel"},
      ]],
  )


def membertogglepagekeyboardgenerator():
  cfg = configfile()
  grouplists = []
  for group in sakamichigroups:
    isservice = cfg['Sakamichi_App'][group]['telegram_services']['services']
    kanjiname = cfg['Sakamichi_App'][group]['telegram_services']['kanjiname']
    if isservice:
      grouplists.append({
          "text": f"{kanjiname}",
          "callback_data": f"{kanjiname}enter",
      })
  return _build_inline_keyboard(
      items=grouplists,
      items_in_row=3,
      extra_rows=[[
          {"text": "Kembali", "callback_data": "backtoconfig"},
          {"text": "Batal", "callback_data": "cancel"},
      ]],
  )


def membertogglepage2keyboardgenerator(group):
  cfg = configfile()
  memberlists = []
  for member in cfg['Sakamichi_App'][group]['telegram_services']['members']:
    memberid = member['id']
    kanjiname = member['name'].replace(' ', '')
    isservice = member['service']
    memberlists.append({
        "text": f"✓ {kanjiname}" if isservice else kanjiname,
        "callback_data": f"{group}-{memberid}",
    })
  return _build_inline_keyboard(
      items=memberlists,
      items_in_row=3,
      extra_rows=[[
          {"text": "Kembali", "callback_data": "membertoggleservice"},
          {"text": "Batal", "callback_data": "cancel"},
      ]],
  )


# MESSAGE HANDLER SECTION
@mobamebot.message_handler(commands=["start"])
def bot_start(message):
  if message.chat.type == 'private':
    display_name = message.from_user.username or message.from_user.first_name or "User"
    text = replystart.replace('%user%', html.escape(display_name))
    mobamebot.send_message(message.chat.id, text=text, parse_mode='HTML')
  else:
    mobamebot.reply_to(message, text=replystart.replace(' %user%', ''), parse_mode='HTML')
  telemessagelogger(message)


@mobamebot.message_handler(commands=["tentang"])
def bot_about(message):
  if message.chat.type == 'private':
    mobamebot.send_message(message.chat.id, text=aboutmessage, parse_mode='HTML', disable_web_page_preview=True)
  else:
    mobamebot.reply_to(message, text=aboutmessage, parse_mode='HTML')
  telemessagelogger(message)


@mobamebot.message_handler(commands=["konfigurasi"])
@owner_only
def bot_config(message):
  mobamebot.send_message(message.chat.id, text=configmessages, parse_mode="HTML", reply_markup=configkeyboard())
  telemessagelogger(message)


@mobamebot.message_handler(commands=["startsync"])
@owner_only
def startsynchronize(message):
  started = _start_sync_background(source="manual")
  if not started:
    _send_temp_notice(message.chat.id, "Sinkronisasi sudah berjalan!", user_message_id=message.message_id, delay=3)
  else:
    now_str = get_now_tz().strftime('%Y-%m-%d %H:%M:%S')
    logging.info(f"✨ Sinkronisasi dimulai pada {now_str}")
    logging.info(f"Interval sinkronisasi diset ke {SYNC_INTERVAL_SECONDS} detik")
    notice = syncstarted
    if auto_scheduler_enabled and _is_in_scheduler_window():
      notice += "\n(Catatan: saat ini sedang dalam jendela auto-stop 23:00–04:00, scheduler dapat menghentikan sync otomatis.)"
    _send_temp_notice(message.chat.id, notice, user_message_id=message.message_id, delay=3)
  telemessagelogger(message)


@mobamebot.message_handler(commands=["stopsync"])
@owner_only
def stopsynchronize(message):
  stopped = _stop_sync_background(by_scheduler=False)
  now_str = get_now_tz().strftime('%Y-%m-%d %H:%M:%S')
  if stopped:
    logging.info(f"Sinkronisasi dihentikan pada {now_str}")
    _send_temp_notice(message.chat.id, syncstopped, user_message_id=message.message_id, delay=3)
  else:
    _send_temp_notice(message.chat.id, "Sinkronisasi memang sedang berhenti.", user_message_id=message.message_id, delay=3)
  telemessagelogger(message)


@mobamebot.message_handler(commands=['updatetoken'])
@owner_only
def update_token_func(message):
  # Delete command message immediately because it contains a refresh token
  _safe_delete_message(message.chat.id, message.message_id)
  textsplit = (message.text or '').split()
  if syncstate:
    _send_temp_notice(message.chat.id, "Harap mematikan sinkronisasi terlebih dahulu!", delay=3)
  elif len(textsplit) != 3:
    _send_temp_notice(message.chat.id, "Format command salah! Gunakan: /updatetoken <grup> <refresh_token>", delay=4)
  elif textsplit[1] not in sakamichigroups:
    _send_temp_notice(message.chat.id, "Format nama grup yang anda masukkan salah!", delay=3)
  else:
    grupname = textsplit[1]
    reftoken = textsplit[2]
    try:
      parsed_uuid = uuid.UUID(reftoken)
      is_valid_uuid = (len(reftoken) == 36 and str(parsed_uuid) == reftoken.lower())
    except ValueError:
      is_valid_uuid = False

    if not is_valid_uuid:
      _send_temp_notice(message.chat.id, "Format refresh token anda salah!", delay=3)
    else:
      update_refresh_token(grupname, reftoken)
      _send_temp_notice(message.chat.id, refreshtokenupdated.replace('%grup%', grupname), delay=3)
  logging.info(f"/updatetoken invoked by owner {message.from_user.id} (token redacted).")


@mobamebot.message_handler(commands=['subsinfo'])
def get_sub_info(message):
  if message.chat.id in (get_ownerid(), telechatid()):
    textsplit = (message.text or '').split()
    if len(textsplit) == 2 and textsplit[1] in sakamichigroups:
      table_text = html.escape(get_subsinfo(textsplit[1]))
      mobamebot.send_message(message.chat.id, text=f"<pre>{table_text}</pre>", parse_mode="HTML")
    else:
      _send_temp_notice(message.chat.id, incorrectsubsinfo, user_message_id=message.message_id, delay=5)
    telemessagelogger(message)
  else:
    _handle_intruder(message)


@mobamebot.message_handler(commands=['sendpastmessage'])
@owner_only
def send_pastmessages(message):
  textsplit = (message.text or '').split()
  if syncstate:
    _send_temp_notice(message.chat.id, "Harap mematikan sinkronisasi terlebih dahulu!", user_message_id=message.message_id, delay=3)
    telemessagelogger(message)
    return

  if len(textsplit) != 3:
    _send_temp_notice(message.chat.id, incorrectsendpast, user_message_id=message.message_id, delay=5)
    telemessagelogger(message)
    return

  group_name, member_name = textsplit[1], textsplit[2]
  if group_name not in sakamichigroups:
    _send_temp_notice(message.chat.id, "Maaf, nama grup yang anda masukkan salah!", user_message_id=message.message_id, delay=3)
    telemessagelogger(message)
    return

  cfg = configfile()
  valid_members = [m['name'].replace(' ', '') for m in cfg['Sakamichi_App'][group_name]['telegram_services']['members']]
  if member_name not in valid_members:
    _send_temp_notice(message.chat.id, "Maaf, nama member yang anda masukkan tidak tersedia!", user_message_id=message.message_id, delay=3)
    telemessagelogger(message)
    return

  status_msg = mobamebot.send_message(message.chat.id, text="Perintah sedang diproses...")

  def _run_past():
    group_map = {
        'nogizaka46': (main.Nogizaka, nogilocalmsg),
        'sakurazaka46': (main.Sakurazaka, sakulocalmsg),
        'hinatazaka46': (main.Hinatazaka, hinalocalmsg),
    }
    client_obj, local_db = group_map[group_name]
    try:
      messages = client_obj.past_messages_streamer([member_name])
      message_sender_and_recorder(group_name, messages, local_db)
      _safe_edit_message(message.chat.id, status_msg.message_id, f"Selesai memproses past message {html.escape(member_name)}.", parse_mode="HTML")
    except Exception as e:
      logging.error(f"Error sendpastmessage({group_name}, {member_name}): {e}")
      _safe_edit_message(message.chat.id, status_msg.message_id, f"Gagal memproses past message: {html.escape(str(e))}", parse_mode="HTML")
    _schedule_delete(message.chat.id, [status_msg.message_id], delay=5)

  Thread(target=_run_past, daemon=True).start()
  telemessagelogger(message)


@mobamebot.message_handler(commands=['ceksyncstate'])
@owner_only
def check_syncstate(message):
  sync_text = "berjalan" if syncstate else "berhenti"
  sched_text = "AKTIF" if auto_scheduler_enabled else "NONAKTIF"
  status_text = f"Sinkronisasi: {sync_text}\nAuto scheduler: {sched_text}"
  _send_temp_notice(message.chat.id, status_text, user_message_id=message.message_id, delay=3)
  telemessagelogger(message)


@mobamebot.message_handler(commands=['autoscheduler'])
@owner_only
def autoscheduler_control(message):
  global auto_scheduler_enabled
  textsplit = (message.text or '').split()
  if len(textsplit) == 1 or textsplit[1].lower() == 'status':
    status_text = f"Auto scheduler {'AKTIF' if auto_scheduler_enabled else 'NONAKTIF'}"
  elif textsplit[1].lower() == 'off':
    auto_scheduler_enabled = False
    logging.info("Auto scheduler dinonaktifkan manual oleh owner.")
    status_text = "Auto scheduler dinonaktifkan. Sinkronisasi sekarang full manual."
  elif textsplit[1].lower() == 'on':
    auto_scheduler_enabled = True
    logging.info("Auto scheduler diaktifkan manual oleh owner.")
    status_text = "Auto scheduler diaktifkan."
  else:
    status_text = "Format: /autoscheduler [on|off|status]"
  _send_temp_notice(message.chat.id, status_text, user_message_id=message.message_id, delay=3)
  telemessagelogger(message)


@mobamebot.message_handler(commands=['sendlog'])
@owner_only
def send_today_log(message):
  log_path = f"{ROOT_DIR}{logdir}/logging.log"
  if not os.path.exists(log_path) or os.path.getsize(log_path) == 0:
    _send_temp_notice(message.chat.id, "File log belum tersedia atau masih kosong.", user_message_id=message.message_id, delay=3)
  else:
    with open(log_path, "rb") as log_file:
      mobamebot.send_document(message.chat.id, document=log_file)
  telemessagelogger(message)


@mobamebot.message_handler()
def capture_unwanted(message):
  if message.chat.id not in _allowed_chat_ids():
    _handle_intruder(message)


# CALLBACK HANDLER SECTION
@mobamebot.callback_query_handler(func=lambda call: True)
def callback_option(call):
  from_user = getattr(call, "from_user", None)
  if not from_user or from_user.id != get_ownerid():
    try:
      mobamebot.answer_callback_query(call.id, "Anda tidak diizinkan.", show_alert=True)
    except Exception:
      pass
    telecalllogger(call)
    return

  try:
    mobamebot.answer_callback_query(call.id)
  except Exception:
    pass

  chat_id = call.message.chat.id
  message_id = call.message.message_id
  data = call.data

  if data == 'cancel':
    _safe_delete_message(chat_id, message_id)
  elif data == 'backtoconfig':
    _safe_edit_message(chat_id, message_id, configmessages, parse_mode="HTML", reply_markup=configkeyboard())
  elif data == 'updatedb':
    _safe_edit_message(chat_id, message_id, "Sedang mengupdate database...", parse_mode="HTML")

    def _run_update_db():
      results = []
      for label, client_obj in (
          ("乃木坂46", main.Nogizaka),
          ("櫻坂46", main.Sakurazaka),
          ("日向坂46", main.Hinatazaka),
      ):
        ok = client_obj.teleservice_updater()
        results.append(f"- {label}: {'ok' if ok else 'gagal'}")
      summary = "<b>Hasil Update Database</b>\n" + "\n".join(results)
      _safe_edit_message(chat_id, message_id, summary, parse_mode="HTML")
      time.sleep(2)
      _safe_edit_message(chat_id, message_id, configmessages, parse_mode="HTML", reply_markup=configkeyboard())

    Thread(target=_run_update_db, daemon=True).start()
  elif data == 'grouptoggleservice':
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=grouptogglepagekeyboardgenerator())
  elif data == 'membertoggleservice':
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=membertogglepagekeyboardgenerator())
  elif data == '乃木坂46toggle':
    telegroupservicetoggler('nogizaka46')
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=grouptogglepagekeyboardgenerator())
  elif data == '櫻坂46toggle':
    telegroupservicetoggler('sakurazaka46')
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=grouptogglepagekeyboardgenerator())
  elif data == '日向坂46toggle':
    telegroupservicetoggler('hinatazaka46')
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=grouptogglepagekeyboardgenerator())
  elif data == '乃木坂46enter':
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=membertogglepage2keyboardgenerator('nogizaka46'))
  elif data == '櫻坂46enter':
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=membertogglepage2keyboardgenerator('sakurazaka46'))
  elif data == '日向坂46enter':
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=membertogglepage2keyboardgenerator('hinatazaka46'))
  elif data.startswith("nogizaka46-"):
    telememberservicetoggler(data, 'nogizaka46')
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=membertogglepage2keyboardgenerator('nogizaka46'))
  elif data.startswith("sakurazaka46-"):
    telememberservicetoggler(data, 'sakurazaka46')
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=membertogglepage2keyboardgenerator('sakurazaka46'))
  elif data.startswith("hinatazaka46-"):
    telememberservicetoggler(data, 'hinatazaka46')
    _safe_edit_message(chat_id, message_id, selectgm, parse_mode="HTML", reply_markup=membertogglepage2keyboardgenerator('hinatazaka46'))

  telecalllogger(call)


if __name__ == "__main__":
  logging.info(f"✨ Bot started at {get_now_tz()}")
  _retry_delay = 5
  while True:
    started_at = time.monotonic()
    try:
      mobamebot.infinity_polling(timeout=10, long_polling_timeout=5)
      break
    except KeyboardInterrupt:
      logging.info("Bot stopped manually.")
      break
    except requests.exceptions.ConnectionError as ce:
      if time.monotonic() - started_at >= 60:
        _retry_delay = 5
      logging.warning(f"Koneksi terputus: {ce}. Retry dalam {_retry_delay}s...")
      time.sleep(_retry_delay)
      _retry_delay = min(_retry_delay * 2, 60)
    except Exception as e:
      if time.monotonic() - started_at >= 60:
        _retry_delay = 5
      logging.warning(f"Polling error: {e}. Retry dalam {_retry_delay}s...")
      time.sleep(_retry_delay)
      _retry_delay = min(_retry_delay * 2, 60)

# AVAILABLE COMMAND
# start - Mulai Bot
# subsinfo - Informasi layanan Aktif
# tentang - Mengenai Bot dan Developer
# konfigurasi - (Khusus Owner) Aktifkan atau matikan layanan
# ceksyncstate - (Khusus Owner) Cek status sinkronisasi
# startsync - (Khusus Owner) Mulai sinkronisasi pesan
# stopsync - (Khusus Owner) Hentikan sinkronisasi pesan
# updatetoken - (Khusus Owner) Update refresh token
# sendpastmessage - (Khusus Owner) Bagikan pesan member yang baru disubscribe
# autoscheduler - (Khusus Owner) Kontrol auto scheduler (on/off/status)
# sendlog - (Khusus Owner) Download file .log
