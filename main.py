# -*- coding: utf-8 -*-

# Importing Section
from database.config import *
from api.sakamichiapi import *

# Global Variable Section
nogitodaymessages = []
nogipastmessages  = []
nogicustmessages  = []
sakutodaymessages = []
sakupastmessages  = []
sakucustmessages  = []
hinatodaymessages = []
hinapastmessages  = []
hinacustmessages  = []

resultokdl = []
resultnokdl = []


def _safe_response_body(browser):
  try:
    return browser.json()
  except Exception:
    return browser.text[:500]


# MAIN PROGRAM
class Main:
  def __init__(self, apihost, headers, accesstoken, refreshtoken, plainreftoken, groups):
    self.apihost       = apihost
    self.headers       = headers
    self.refreshtoken  = refreshtoken
    self.accesstoken   = accesstoken
    self.plainreftoken = plainreftoken
    self.groups        = groups

  def _refresh_payload_from_config(self):
    cfg = configfile()
    plain_refresh_token = cfg['Sakamichi_App'][self.groups]['refresh_token']
    return plain_refresh_token, {"refresh_token": plain_refresh_token}

  def _today_messages_buffer(self):
    if self.groups == 'nogizaka46':
      return nogitodaymessages
    if self.groups == 'sakurazaka46':
      return sakutodaymessages
    if self.groups == 'hinatazaka46':
      return hinatodaymessages
    return []

  def _past_messages_buffer(self):
    if self.groups == 'nogizaka46':
      return nogipastmessages
    if self.groups == 'sakurazaka46':
      return sakupastmessages
    if self.groups == 'hinatazaka46':
      return hinapastmessages
    return []

  def _cust_messages_buffer(self):
    if self.groups == 'nogizaka46':
      return nogicustmessages
    if self.groups == 'sakurazaka46':
      return sakucustmessages
    if self.groups == 'hinatazaka46':
      return hinacustmessages
    return []

  def update_access_token_in_JSON(self):
    if self.groups not in sakamichigroups:
      return 'stop'
    self.plainreftoken, self.refreshtoken = self._refresh_payload_from_config()
    if self.plainreftoken in nullvalue:
      logging.error(refreshtokenundefined.replace('%%%', self.groups))
      return 'stop'
    try:
      browser = httpx.post(
          url=SecurePrefix + self.apihost + ApiVersion + UpdateTokenPath,
          headers=dict(self.headers),
          json=self.refreshtoken,
          timeout=30,
      )
    except httpx.RequestError as e:
      logging.error(f"[{self.groups}] Network error updating access token: {e}")
      return 'stop'

    if browser.status_code == 200:
      browserJSON = browser.json()
      new_token = browserJSON['access_token']

      def _mutate(cfg):
        cfg['Sakamichi_App'][self.groups]['access_token'] = new_token

      update_config(_mutate)
      logging.info(accesstokenupdated.replace('%%%', self.groups))
      return 'ok'
    elif browser.status_code == 400:
      logging.error(refreshtokendenied.replace('%%%', self.groups))
      logging.error(remove_indent(f"\n \
      {'=' * scrwidth}\n \
      {browser.url}\n \
      {browser.status_code}\n \
      {_safe_response_body(browser)}\n \
      {'=' * scrwidth}"))
      return 'stop'
    else:
      browser_errlog(browser)
      return 'stop'

  def update_access_token_in_headers(self, logger=True):
    if self.groups in sakamichigroups:
      try:
        cfg = configfile()
        token = cfg['Sakamichi_App'][self.groups]['access_token']
        if token not in nullvalue:
          self.headers['Authorization'] = 'Bearer ' + token
          if logger:
            logging.info(accesstokenadded.replace('%%%', self.groups))
          return
        else:
          logging.error(accesstokenundefined.replace('%%%', self.groups))
      except Exception as e:
        logging.error(f'Failed to add access token to headers ({self.groups}): {e}')

  def check_access_token(self):
    cfg = configfile()
    if cfg['Sakamichi_App'][self.groups]['access_token'] in nullvalue:
      logging.error(accesstokenundefined.replace('%%%', self.groups))
      return False
    self.update_access_token_in_headers()
    try:
      browser = httpx.get(
          url=SecurePrefix + self.apihost + ApiVersion + GroupsPath,
          headers=dict(self.headers),
          timeout=30,
      )
    except httpx.RequestError as e:
      logging.error(f"[{self.groups}] Network error checking access token: {e}")
      return False

    if browser.status_code != 200:
      logging.error(accesstokenexpired.replace('%%%', self.groups))
      logging.error(remove_indent(f"\n \
      {'=' * scrwidth}\n \
      {browser.url}\n \
      {browser.status_code}\n \
      {_safe_response_body(browser)}\n \
      {'=' * scrwidth}"))
      return False
    logging.info(accesstokenvalid.replace('%%%', self.groups))
    return True

  def get_groups_or_members_lists(self, choice, xchoice, logger=True, max_retries=2):
    url = SecurePrefix + self.apihost + ApiVersion + choice
    for attempt in range(1, max_retries + 2):
      self.update_access_token_in_headers(logger=False)
      try:
        browser = httpx.get(url=url, headers=dict(self.headers), timeout=30)
      except httpx.RequestError as e:
        logging.warning(f"[{self.groups}] Network error fetching {xchoice} (attempt {attempt}/{max_retries + 1}): {e}")
        if attempt <= max_retries:
          time.sleep(2)
          continue
        return False

      if browser.status_code == 200:
        browserjson = browser.json()

        def _mutate(cfg):
          cfg['Sakamichi_App'][self.groups][xchoice] = browserjson

        update_config(_mutate)
        logging.info(gmlistdbupdated.replace('%%%0', xchoice).replace('%%%', self.groups))
        return True

      if logger:
        logging.info(accesstokenexpired.replace('%%%', self.groups))
        logging.error(remove_indent(f"\n \
        {'=' * scrwidth}\n \
        {browser.status_code}\n \
        {browser.url}\n \
        {browser.headers}\n \
        {_safe_response_body(browser)}\n \
        {'=' * scrwidth}"))

      if attempt > max_retries:
        return False

      refresh_result = self.update_access_token_in_JSON()
      if refresh_result != 'ok':
        logging.error(f"[{self.groups}] Unable to refresh token; stopping fetch for {xchoice}.")
        return False
    return False

  def get_subscribed_members(self):
    ok = self.get_groups_or_members_lists(GroupsPath, groups)
    if not ok:
      logging.warning(f"[{self.groups}] Failed to update groups list; skipping subscribed_members update.")
      return False

    def _mutate(cfg):
      subslists = [sublist for sublist in cfg['Sakamichi_App'][self.groups][groups] if 'subscription' in sublist]
      cfg['Sakamichi_App'][self.groups]['subscribed_members'] = subslists

    update_config(_mutate)
    logging.info(subscriptionupdated.replace('%%%', self.groups))
    return True

  def download_thumbnail_or_phoneimage_from_groups_or_members(self, tpchoice, gmchoice, dldir=downloaddir):
    async def download(urls, checkdir):
      async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
        tasks = []
        folderpath = f"{ROOT_DIR}{dldir}/{self.groups}/{gmchoice}/{tpchoice}"
        checkdir(folderpath)
        for url in urls:
          filename = os.path.basename(url)
          if not os.path.exists(f"{folderpath}/{filename}"):
            tasks.append(asyncio.create_task(client.get(url)))
          else:
            logging.info(alreadydownloaded.replace('%%%', filename))
        if tasks:
          downloaders = await asyncio.gather(*tasks)
          for response in downloaders:
            with open(f'{folderpath}/{os.path.basename(response.url.path)}', 'wb') as file:
              file.write(response.content)
            logging.info(downloadsuccess.replace('%%%', os.path.basename(response.url.path)).replace('%dir%', folderpath))

    cfg = configfile()
    urls = []
    for links in cfg['Sakamichi_App'][self.groups][gmchoice]:
      if tpchoice in links and links[tpchoice] not in nullvalue:
        urls.append(links[tpchoice])
    asyncio.run(download(urls, create_notexist_dir))

  def past_messages_streamer(self, memlist):
    async def url_streamer(client, url, tempmessages, retries=5):
      for attempt in range(1, retries + 1):
        try:
          await asyncio.to_thread(self.update_access_token_in_headers, False)
          browser = await client.get(url, headers=dict(self.headers))
        except (httpx.ReadError, httpx.RequestError) as e:
          logging.warning(f"[{self.groups}] Past msg network error attempt {attempt}/{retries}: {e}")
          await asyncio.sleep(2)
          continue

        if browser.status_code == 200:
          messages = browser.json().get('messages', [])
          for message in messages:
            if not any(message['id'] == tempmessage['id'] for tempmessage in tempmessages):
              tempmessages.append(message)
          return True
        elif browser.status_code == 401:
          logging.error(remove_indent(f"\n \
          {'=' * scrwidth}\n \
          {browser.status_code}\n \
          {browser.url}\n \
          {_safe_response_body(browser)}\n \
          {'=' * scrwidth}"))
          refresh_result = await asyncio.to_thread(self.update_access_token_in_JSON)
          if refresh_result == 'stop':
            logging.error(f"[{self.groups}] Refresh token invalid. Stop retry for {url.split('?')[0]}")
            return False
        elif browser.status_code == 400:
          logging.error(remove_indent(f"\n \
          {'=' * scrwidth}\n \
          {browser.status_code}\n \
          {browser.url}\n \
          {_safe_response_body(browser)}\n \
          {'=' * scrwidth}"))
          logging.error(remove_indent("\nCHECK YOUR REFRESH TOKEN!"))
          return False
        elif browser.status_code == 404:
          logging.warning(f"[{self.groups}] 404 past messages not found for {url.split('?')[0]}.")
          return False
        elif browser.status_code == 429:
          wait_seconds = min(300, 5 * attempt)
          logging.warning(f"[{self.groups}] 429 past messages attempt {attempt}/{retries}. Waiting {wait_seconds}s")
          await asyncio.sleep(wait_seconds)
          await asyncio.to_thread(self.update_access_token_in_JSON)
        else:
          browser_errlog(browser)
          logging.warning(f"[{self.groups}] Unexpected status {browser.status_code} on attempt {attempt}/{retries}")
          await asyncio.sleep(1)
      logging.error(f"[{self.groups}] Max retries reached for {url.split('?')[0]}")
      return False

    async def url_creator():
      urls = []
      links = [f"{SecurePrefix}{self.apihost}{ApiVersion}{GroupsPath}/{memidformatter(mem, self.groups)}{PastMessagesPath}" for mem in memlist]
      for link in links:
        realmemid = link.split('?')[0].split('/')[-2]
        if realmemid != 'None':
          urls.append(link)
      return urls

    async def executor(tempmessages):
      tempmessages.clear()
      urls = await url_creator()
      async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:
        for url in urls:
          await url_streamer(client, url, tempmessages)
      return list(tempmessages)

    return asyncio.run(executor(self._past_messages_buffer()))

  def stream_timelines(self, memlist, datelist=None):
    if datelist is None:
      datelist = [get_yesterday_tz()]

    async def url_streamer(client, url, tempmessages, retries=5):
      for attempt in range(1, retries + 1):
        try:
          await asyncio.to_thread(self.update_access_token_in_headers, False)
          browser = await client.get(url, headers=dict(self.headers))

          if browser.status_code == 200:
            messages = browser.json().get('messages', [])
            before_count = len(tempmessages)
            for message in messages:
              if not any(message['id'] == tempmessage['id'] for tempmessage in tempmessages):
                tempmessages.append(message)
            added_count = len(tempmessages) - before_count
            if added_count > 0:
              logging.info(f"[{self.groups}] Added {added_count} timeline message(s) from {url.split('?')[0]}")
            return True

          if browser.status_code == 401:
            logging.warning(f"[{self.groups}] 401 on attempt {attempt}/{retries}. Refreshing token...")
            refresh_result = await asyncio.to_thread(self.update_access_token_in_JSON)
            if refresh_result == 'stop':
              logging.error(f"[{self.groups}] Refresh token invalid. Stop retry for {url.split('?')[0]}")
              return False
          elif browser.status_code == 404:
            logging.warning(f"[{self.groups}] 404 timeline not found for {url.split('?')[0]}. Skipping this member.")
            return False
          elif browser.status_code == 429:
            wait_seconds = min(300, 5 * attempt)
            logging.warning(f"[{self.groups}] 429 on attempt {attempt}/{retries}. Waiting {wait_seconds}s")
            await asyncio.sleep(wait_seconds)
          elif browser.status_code == 400:
            browser_errlog(browser)
            logging.error(remove_indent("\nCHECK YOUR REFRESH TOKEN!"))
            return False
          else:
            browser_errlog(browser)
            logging.warning(f"[{self.groups}] Unexpected status {browser.status_code} on attempt {attempt}/{retries}")

          await asyncio.sleep(1)
        except (httpx.ReadError, httpx.RequestError) as e:
          logging.warning(f"[{self.groups}] Network error attempt {attempt}/{retries}: {e}")
          await asyncio.sleep(2)
        except Exception as e:
          logging.error(f"[{self.groups}] Unexpected url_streamer error for {url.split('?')[0]}: {e}")
          return False

      logging.error(f"[{self.groups}] Max retries reached for {url.split('?')[0]}")
      return False

    async def url_creator():
      urls = []
      links = [
          f"{SecurePrefix}{self.apihost}{ApiVersion}{GroupsPath}/{memidformatter(mem, self.groups)}{TimelinePath}?updated_from={dateformatter(date).strftime('%Y-%m-%d' + 'T00:00:00Z').replace(':', '%3A')}&order=asc&count=100"
          for mem in memlist for date in datelist
      ]
      for link in links:
        realmemid = link.split('?')[0].split('/')[-2]
        if realmemid != 'None':
          urls.append(link)
      return urls

    async def executor(tempmessages):
      tempmessages.clear()
      urls = await url_creator()
      async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:
        for url in urls:
          await url_streamer(client, url, tempmessages)
      return list(tempmessages)

    return asyncio.run(executor(self._today_messages_buffer()))

  def custmessage_lister(self, memlist, datelist, logger=False, mode="terminal"):
    async def url_streamer(client, url, tempmessages, retries=5):
      for attempt in range(1, retries + 1):
        try:
          await asyncio.to_thread(self.update_access_token_in_headers, False)
          browser = await client.get(url, headers=dict(self.headers))
        except (httpx.ReadError, httpx.RequestError) as e:
          if logger:
            logging.warning(f"[{self.groups}] Network error in custmessage_lister attempt {attempt}/{retries}: {e}")
          await asyncio.sleep(2)
          continue

        if browser.status_code == 200:
          messages = browser.json().get('messages', [])
          if messages:
            for message in messages:
              if not any(message['id'] == tempmessage['id'] for tempmessage in tempmessages):
                tempmessages.append(message)
          return True
        elif browser.status_code == 401:
          if logger:
            browser_errlog(browser)
          refresh_result = await asyncio.to_thread(self.update_access_token_in_JSON)
          if refresh_result == 'stop':
            return False
        elif browser.status_code == 400:
          if logger:
            browser_errlog(browser)
          return False
        elif browser.status_code == 429:
          if logger:
            browser_errlog(browser)
          wait_seconds = min(300, 5 * attempt)
          await asyncio.sleep(wait_seconds)
          await asyncio.to_thread(self.update_access_token_in_JSON)
        else:
          if logger:
            browser_errlog(browser)
          await asyncio.sleep(1)
      return False

    async def url_creator():
      urls = []
      wrongmembernamelist = []
      wrongmembernamelist.clear()
      for mem in memlist:
        links = [
            f"{SecurePrefix}{self.apihost}{ApiVersion}{GroupsPath}/{memidformatter(mem, self.groups)}{TimelinePath}?updated_from={dateformatter(date).strftime('%Y-%m-%d' + 'T00:00:00Z').replace(':', '%3A')}&order=asc"
            for date in datelist
        ]
        for link in links:
          realmemid = link.split('?')[0].split('/')[-2]
          if realmemid != 'None':
            urls.append(link)
          else:
            if mem.replace(' ', '') not in wrongmembernamelist:
              wrongmembernamelist.append(mem.replace(' ', ''))
      if wrongmembernamelist:
        if mode == 'terminal':
          print(wrongmembername)
          for x in wrongmembernamelist:
            print(f" - {x}")
          print('=' * scrwidth)
        elif mode == 'telegram':
          pass
      return urls

    async def executor(tempmessages):
      tempmessages.clear()
      urls = await url_creator()
      async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:
        for url in urls:
          await url_streamer(client, url, tempmessages)
      return list(tempmessages)

    return asyncio.run(executor(self._cust_messages_buffer()))

  def custmessage_downloader(self, memlist, datelist, dlpath=f'{downloaddir}', logger=True, mode="telegram"):
    async def download(client, url, folder, filename):
      browser = await client.get(url)
      if browser.status_code == 200:
        with open(os.path.join(folder, filename), 'wb') as file:
          file.write(browser.content)

    async def checker(client, membername, url, date):
      folder = f"{ROOT_DIR}{dlpath}/{self.groups}/{membername}/{date}/"
      filename = os.path.basename(urlparse(url).path)
      filepath = os.path.join(folder, filename)
      create_notexist_dir(folder, logger=False)
      if not os.path.exists(filepath):
        await download(client, url, folder, filename)
        resultokdl.append('ok')
      else:
        resultnokdl.append('nok')

    async def tasker(custmessages):
      await asyncio.to_thread(self.custmessage_lister, memlist, datelist, logger, mode)
      cfg = configfile()
      tasks = []
      async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
        for messages in custmessages:
          for members_item in cfg['Sakamichi_App'][self.groups]['subscribed_members']:
            if messages['group_id'] == members_item['id'] and messages['type'] != 'text':
              url = messages['file']
              date = messages['updated_at'].split('T')[0].replace('-', '.')
              membername = members_item['name'].replace(' ', '')
              tasks.append(checker(client, membername, url, date))
        if tasks:
          with PBAR as progress:
            for task in progress.track(tasks):
              await task

    asyncio.run(tasker(self._cust_messages_buffer()))

  def teleservice_updater(self):
    try:
      ok = self.get_subscribed_members()
      if not ok:
        logging.warning(f"[{self.groups}] Skipping telegram_services update because subscribed_members fetch failed.")
        return False

      def _mutate(cfg):
        existing = {
            m['id']: m.get('service', True)
            for m in cfg['Sakamichi_App'][self.groups]['telegram_services'].get('members', [])
        }
        servicelists = []
        seen_ids = set()
        for subslist in cfg['Sakamichi_App'][self.groups]['subscribed_members']:
          sub_id = subslist['id']
          if sub_id in seen_ids:
            continue
          seen_ids.add(sub_id)
          servicelists.append({
              "id": sub_id,
              "name": subslist['name'],
              "service": existing.get(sub_id, True),
          })
        cfg['Sakamichi_App'][self.groups]['telegram_services']['members'] = servicelists

      update_config(_mutate)
      logging.info(teleserviceupdated.replace('%group%', self.groups))
      return True
    except Exception as e:
      logging.error(f"[{self.groups}] teleservice_updater error: {e}")
      return False


Nogizaka   = Main(nogiApi, NogiPlainHeaders, NogiAccessToken, NogiRefreshToken, NogiPlainRefToken, 'nogizaka46')
Sakurazaka = Main(sakuApi, SakuPlainHeaders, SakuAccessToken, SakuRefreshToken, SakuPlainRefToken, 'sakurazaka46')
Hinatazaka = Main(hinaApi, HinaPlainHeaders, HinaAccessToken, HinaRefreshToken, HinaPlainRefToken, 'hinatazaka46')
