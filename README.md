<div align="center">
  <h1><strong>MobameSync</strong></h1>
  
  坂道シリーズモバメダウンローダ＆テレグラム同期ツール
  
</div>

![demo](https://github.com/hashinami46/MobameSync/blob/84e7808cc87ec4bebf25d88998ca0e073e6ffd02/demo.gif)

## 説明

このアプリは [colmsg](https://github.com/proshunsuke/colmsg) に触発されています。
坂道グループシリーズ（乃木坂46・櫻坂46・日向坂46）のモバメ（モバイルメール）から
メッセージを取得し、テレグラムのグループ/チャットにリアルタイム同期できるツールです。

## 特徴

* ✅ rootは必要ではありません
* ✅ Python3をサポートするすべての端末で実行できます
* ✅ テキスト・写真・音声・動画の全メディアに対応
* ✅ テレグラムへのリアルタイム自動同期（バックグラウンド）
* ✅ 自動スケジューラ（23:00〜04:00は自動停止・再開）
* ✅ メッセージキューによるレートリミット対策
* ✅ Telegram 429エラー時の自動リトライ（最大6回）
* ✅ 音声メッセージの自動変換（m4a → mp3）
* ✅ 大容量動画の自動ダウンロード＆アップロード（18MB超）
* ✅ オーナー名の自動置換（`%`/`％`の混在パターンに対応）
* ✅ メッセージ重複防止（ローカルDB管理）
* ✅ インラインキーボードによるインタラクティブ設定UI
* ✅ 非同期ダウンロード（httpx + asyncio）
* ✅ 日次ローテーションログ（30日間保持）

## 前提条件

1. **Python3とpipをインストール**
   ```bash
   apt install python3 python3-pip python3-virtualenv
   ```

2. **リポジトリをクローンして仮想環境を作成**
   ```bash
   git clone https://github.com/hashinami46/MobameSync.git
   cd MobameSync
   virtualenv venv
   source venv/bin/activate
   ```

3. **依存ライブラリをインストール**
   ```bash 
   pip install -r requirements.txt
   ```
   依存パッケージ: `httpx`, `asyncio`, `keyboa`, `tabulate[widechars]`, `pyTelegramBotAPI`, `pytz`, `rich`, `pydub`

4. **`database/config.json`にリフレッシュトークンを設定**
   ```json
   "nogizaka46": {
       "refresh_token": "<YOUR REFRESH TOKEN HERE>",
       "access_token": ""
   }
   ```
   リフレッシュトークンの取得方法は[こちら](https://github.com/proshunsuke/colmsg/blob/main/doc/how_to_get_refresh_token.md)をご覧ください。

5. **テレグラム同期を使う場合は`database/config.json`を編集**

   事前に [BotFather](https://t.me/BotFather) でBotを作成してください。
   ```json
   "Telegram_Config": {
     "service": true,
     "servicemode": "prod", 
     "botdebugtoken": "", 
     "botfinaltoken": "<YOUR BOT TOKEN>",
     "ownerid": 123456789,
     "botdebuggroup": "",
     "botfinalgroup": -100123456789,
     "prefix": "\u3007\u3007"
   }
   ```

### Telegram設定項目

| 項目 | 型 | 既定値 | 説明 |
|---|---|---|---|
| `service` | boolean | `true` | テレグラムサービスの有効/無効 |
| `servicemode` | string | `"prod"` | `prod`（本番）または`debug`（デバッグ） |
| `botdebugtoken` | string | `""` | デバッグ用Botトークン |
| `botfinaltoken` | string | - | 本番用Botトークン |
| `ownerid` | integer | - | 管理者のTelegram ID |
| `botdebuggroup` | integer | `""` | デバッグ用チャットID |
| `botfinalgroup` | integer | - | 本番用チャットID |
| `prefix` | string | `"〇〇"` | メッセージ内のプレースホルダー |

## 使い方（CLI）

### データベースの更新（初回必須）
```bash
python3 mobame.py -s update -g nogizaka46
```

### メッセージのダウンロード
```bash
# 特定メンバーの特定日
python3 mobame.py -s dl -g 乃木坂46 -m 池田瑛紗 -d 2023-03-08

# 複数メンバー
python3 mobame.py -s dl -g 乃木坂46 -m 池田瑛紗 川崎桜 -d 2023-03-08

# 日付範囲でダウンロード
python3 mobame.py -s dllist -g 乃木坂46 -m 池田瑛紗 -fd 2023-03-01 -td 2023-03-10
```

### 購読情報の確認
```bash
python3 mobame.py -s check -g 乃木坂46
```

### CLIコマンド一覧

| サービス (`-s`) | 説明 |
|---|---|
| `update` / `updatesubslist` | APIからグループ・メンバーリストを取得しDBを更新 |
| `check` / `checksubslist` | 購読中メンバーの一覧・有効期限を表示 |
| `download` / `dl` | 指定メンバー・日付のメッセージをダウンロード |
| `downloadlist` / `dllist` | 日付範囲でメッセージをダウンロード |

### CLIオプション

| オプション | 説明 |
|---|---|
| `-g`, `--group` | グループ名（`nogizaka46` / `乃木坂46` / `sakurazaka46` / `櫻坂46` / `hinatazaka46` / `日向坂46`） |
| `-m`, `--member` | メンバー名（漢字、スペースなし、複数指定可） |
| `-d`, `--date` | 日付（`YYYY-MM-DD`形式、複数指定可。既定値:今日） |
| `-fd`, `--fromdate` | 開始日（`dllist`用） |
| `-td`, `--todate` | 終了日（`dllist`用） |

## テレグラムBot同期

### 起動方法
```bash
python3 telegram/telegrambot.py
```

### Botコマンド一覧

BotFatherで以下のコマンドを登録してください。

| コマンド | アクセス | 説明 |
|---|---|---|
| `/start` | 全員 | Botの紹介メッセージ |
| `/tentang` | 全員 | Botと開発者の情報 |
| `/subsinfo` | 全員 | アクティブ購読情報の表示 |
| `/konfigurasi` | 所有者のみ | インラインキーボードで設定変更（グループ/メンバーのトグル） |
| `/startsync` | 所有者のみ | メッセージ同期を開始 |
| `/stopsync` | 所有者のみ | メッセージ同期を停止 |
| `/ceksyncstate` | 所有者のみ | 同期ステータスの確認 |
| `/updatetoken` | 所有者のみ | リフレッシュトークンの更新（UUID形式を検証） |
| `/sendpastmessage` | 所有者のみ | 過去メッセージの送信 |
| `/autoscheduler` | 所有者のみ | 自動スケジューラのON/OFF/ステータス確認 |
| `/sendlog` | 所有者のみ | ログファイルのダウンロード |

### 同期の仕組み

1. `syncer()`が**10秒間隔**でループ実行
2. 有効化されたグループ/メンバーごとにAPIからタイムラインを非同期取得
3. 新規メッセージをタイプ別に処理：
   - **テキスト** → メッセージキューに追加（1秒間隔で送信）
   - **写真** → `send_photo`でリトライ付き送信
   - **音声** → m4a→mp3変換後に`send_audio`で送信
   - **動画** → 18MB以下はURL送信、超過はダウンロード→アップロード
4. 送信済みメッセージIDをローカルJSONに記録して重複防止
5. オーナー名プレースホルダー（`%`/`％`の任意の組み合わせ）を自動置換

### 自動スケジューラ

- **23:00〜04:00**の間は自動的に同期を停止
- **04:00**以降に自動再開
- `/autoscheduler on|off|status`で制御可能
- 30秒間隔でスケジュールをチェック

### レートリミット対策

- テレグラムのメッセージ送信はキューベースのワーカースレッドで管理
- メッセージ間に1秒のインターバルを設定
- 429エラー時は`retry after`ヘッダーを解析して自動待機（最大6回リトライ）
- APIアクセストークンの自動リフレッシュ（401エラー時）

## プロジェクト構成

```
MobameSync/
├── main.py                  # コアロジック（API通信・トークン管理・メッセージ取得）
├── mobame.py                # CLIエントリーポイント
├── requirements.txt         # 依存パッケージ
├── api/
│   └── sakamichiapi.py      # APIエンドポイント・HTTPヘッダー定義
├── database/
│   ├── config.py            # 共通設定・ユーティリティ・ログ設定
│   ├── config.json          # メイン設定ファイル
│   ├── messagelocalnogi.json  # 乃木坂46送信済みメッセージDB
│   ├── messagelocalsaku.json  # 櫻坂46送信済みメッセージDB
│   └── messagelocalhina.json  # 日向坂46送信済みメッセージDB
├── telegram/
│   ├── telegrambot.py       # テレグラムBot本体
│   └── config.json          # テレグラムサービス設定
├── log/                     # ログファイル格納ディレクトリ
└── temp/                    # 一時ファイル格納ディレクトリ
```

## ライセンス

このアプリケーションはオープンソースで提供されており、現状のままで提供されています。
作者は、このアプリケーションによって発生したあらゆる損害について責任を負いません。
また、このアプリケーションを使用することによって、利用者が任意のリスクを負うことに同意するものとします。

このアプリケーションは MIT ライセンスで提供されています。

## 注意事項

アプリの利用規約 第8条（禁止事項）に以下の項目があるため注意してください。
- (16) 当社が指定するアクセス方法以外の手段で本サービスにアクセスし、またはアクセスを試みる行為
- (17) 自動化された手段（クローラおよび類似の技術を含む）を用いて本サービスにアクセスし、またはアクセスを試みる行為
  