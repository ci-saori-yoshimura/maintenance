# メンテナンスページ作成ツール

## 何が、いつ動くか

このフォルダにある Python スクリプトは、**人がコマンドを実行したときだけ**動きます。CSV の保存時にも、DNS の切り替え時にも、自動では動きません。

**上司への途中報告は、手元で CSV から生成物を作り、表示内容を確認できた段階で行います。** テスト用サーバーの準備と実機確認は、その報告の後です。

通常時の流れは次のとおりです。

1. 会社情報を CSV で更新する。
2. 作成ツールを実行し、各サイト用の `index.html` と `.htaccess` を作る。ロゴがあれば `index.html` に埋め込む。
3. 内容を確認し、各サイト専用のメンテナンスサーバーへ、そのサイトの生成済みファイルを配置する。
4. 緊急時にはインフラチームが DNS を切り替える。その時点ではファイルを生成しない。

将来、CSV の更新時に自動生成したければ CI などを追加できます。現状は手動実行です。

## ツールを置く場所

この `maintenance` フォルダが**作成ツール**です。実行に必要なのは `generate_maintenance.py` と CSV、配置もこのツールから行うなら `deploy_maintenance.py` です。`index-kari.html` は参考資料です。今は作業担当者のPCで試し、運用開始時は社内の管理用リポジトリなど、担当者が共有できる場所に置きます。インフラチームのPCや各メンテナンスサーバーに、このフォルダを丸ごと置く必要はありません。

メンテナンスサーバーには、担当サイトの生成済み `index.html` と `.htaccess` だけを置きます。1サイトにつき1台のサーバーという前提です。サーバーのOSやWebサーバーは未定です。

## 作成手順

1. このフォルダの `clients.example.csv` を `clients.csv` にコピーし、会社ごとの行を記入する。まず見本の1社だけで試す場合は、コピーせず `clients.example.csv` を指定してよい。
2. ロゴが必要なら `assets/<directory>/logo.png` などに、独自HTMLが必要なら `custom-html/<directory>/index.html` に元ファイルを置く。`<directory>` はCSVの `directory` 列と一致させる。
3. このフォルダで生成コマンドを実行する。CSVの保存だけでは生成されない。
4. 指定した出力先の `<directory>/index.html` を開いて、サイト名・文言・ロゴ・連絡先・作業日時を確認する。出力先は再生成のたびに置き換わるので、手で編集しない。既存の出力先は置き換える前に `backups/<出力先名>/` へ日時付きで保存され、保存に失敗した場合は置き換えを中止する。

このフォルダ直下の見本CSVを使う確認コマンドです。

```sh
python3 generate_maintenance.py --csv clients.example.csv --output sample-output
```

本番用の `clients.csv` を記入した後は、次を実行します。

```sh
python3 generate_maintenance.py --csv clients.csv --output dist
```

再生成でバックアップを作った場合は `Backup: ...` と保存先を表示します。バックアップは自動削除しないため、空き容量を確認し、不要になったものは内容を確認してから整理してください。バックアップは生成先の外にあり、配置対象には含まれません。

### サイト名とロゴの取得

会社の CSV を用意した後、必要に応じて次のコマンドで各サイトからサイト名とロゴ候補を取得できます。Python の標準ライブラリだけを使用します。

```sh
python3 fetch_site_info.py --csv clients.csv
```

`--csv` の既定値はこのスクリプトと同じフォルダの `clients.csv` です。`--report` の既定値は CSV と同じフォルダの `fetched-info.csv`、`--timeout` は1リクエストあたり15秒、`--delay` はリクエスト間1秒です。`--directory sample-company --directory other-company` のように繰り返すと対象を限定できます。CSV の先頭ドメインから HTTPS を試し、ページを開けなければ HTTP を試します。ページを開けない、またはロゴが見つからない場合は次のドメインへ進みます。待ち時間はサイトへの負荷を抑え、タイムアウトは応答待ちで処理が止まり続けるのを防ぎます。アクセス時の User-Agent はツール名のみで、個人や会社の情報は含めません。

文字コードは HTTP ヘッダー、HTML の `<meta charset>`、UTF-8、Shift_JIS の順に試します。サイト名は `og:site_name`、JSON-LD の会社名、JSON-LD のサイト名、`application-name`、`<head>` 内の `<title>` の順で選びます。JSON-LD はページ内に記載された検索エンジン向けの情報です。ロゴは JSON-LD の `logo`、「logo」「ロゴ」を含む画像、`apple-touch-icon`、`og:image` の順に、最大5件の画像を試します。画像自身の属性に「logo」「ロゴ」があれば3点、祖先要素にあれば2点、`<header>` の中なら1点を加え、画像同士の順番を決めます。

取得した画像は CSV と同じフォルダの `assets/<directory>/logo.<拡張子>` に保存します。既存ロゴがある会社と `custom-html/<directory>/index.html` がある会社はスキップし、既存ファイルは上書きしません。画像の先頭データから PNG・JPEG・GIF・WebP を判定し、保存後に生成ツールと同じ上限1 MiB・形式一致の検証を行います。SVG・ICO は保存せず、次の候補を試します。検証に失敗した画像と、そのために作った空フォルダは削除します。

確認用の `fetched-info.csv` には `directory,company_name,fetched_site_name,name_source,page_title,page_url,logo_status,logo_file,logo_source,logo_url,notes` の列を出力します。`directory` と `company_name` は会社の CSV の `directory` と `site_name` の値です。`fetched_site_name` と `name_source` には推測したサイト名と取得元、`page_title` と `page_url` にはページのタイトルと転送後に開いた URL を記録します。`logo_file`、`logo_source`、`logo_url` は保存先、画像候補の種類、転送後の画像 URL です。`logo_status` は `saved`、`not found`、`site not reachable`、`skipped: existing logo`、`skipped: custom HTML` のいずれかで、取得失敗やスキップの理由は `notes` に記録します。スキップした会社の取得情報は空欄にしますが、既存ロゴの保存先は `logo_file` に表示します。会社の CSV は書き換えません。確認用一覧は実行のたびに指定対象の結果で更新されます。

`page_title` は `<head>` 内の `<title>` を優先します。これがない場合は、`og:site_name`、JSON-LD の会社名、JSON-LD のサイト名、`application-name` の順で最初に見つかった値を代わりに記録します。いずれもなければ空欄です。

サイト名とロゴは公開サイトの HTML から推測するため、別ページの名前やアイコンが選ばれる場合があります。JavaScript で描画するサイトでは取得できないこともあります。生成前に `fetched-info.csv` と保存した画像を目視で確認し、採用するサイト名を会社の CSV に記入してください。ロゴが適切でなければ画像を確認して差し替えてください。

### 表示の優先順位

1. `custom-html/<directory>/index.html` があれば、それをそのまま出力する。CSVのサイト名・見出し・本文・連絡先・作業日時や、`assets` のロゴは表示に使わない。
2. 独自HTMLがなければ標準ページを生成する。CSVの `heading` や `message` に入力があれば、その箇所だけ差し替える。
3. `heading` と `message` が空欄なら標準文言のまま表示する。

標準ページでは、ロゴがあれば上部に表示し、サイト名の行は表示しない。ロゴの高さは最大80pxで、縦横比を保ち、横幅は枠内に収める。ロゴがなければ、入力されたサイト名を表示する。メール・電話・FAXのいずれかがあれば本文の下に【お問い合わせ先】を、`work_schedule` に入力があれば【作業日時】を追加する。ロゴだけでは、この2項目は追加しない。独自HTMLにはこれらの追加処理をしない。

会社名（サイト名）は CSV の `site_name` 列で設定します。CSV では `domains` 列だけが必須です。利用できる列名は `directory,site_name,domains,contact_email,contact_phone,message,heading,contact_fax,work_schedule` で、順序は自由です。列名の前後の空白は無視します。任意の列を省略すると、その列は空欄として扱います。未知・重複・空欄の列名はエラーになります。`site_name` を省略または空欄にすると、標準ページではサイト名の行を出力せず、タイトルは「メンテナンス中」、ロゴの代替テキストは空欄になります。サイト名を入力した場合、タイトルは「メンテナンス中 | サイト名」、ロゴの代替テキストは「サイト名のロゴ」になります。`heading` はページの見出し、`message` は本文です。入力した欄だけ従来の文言を置き換え、空欄なら従来の文言を表示します。`contact_email`、`contact_phone`、`contact_fax` のいずれかに入力すると【お問い合わせ先】を、`work_schedule` に入力すると【作業日時】を本文の下に表示します。ロゴだけではこれらの欄は追加しません。改行を入れる場合は CSV のセル内で改行し、セル全体を `"` で囲んでください。HTML タグは文字として表示されます。5列・6列・7列の CSV も、列名が上記の仕様に合っていれば読み込めます。旧 `company_name` 列は `site_name` に変更してください。`domains` に複数のドメインを指定するときは `|` で区切り、ドメイン名だけを入力してください。末尾の `/` は取り除いて扱います。パスを含む値と日本語などの非 ASCII 文字を含むドメインはエラーになります。`directory` に値があればその値を使用し、空欄なら先頭のドメインを小文字にして `.` を `-` に置き換えた名前を作ります。`directory` は最大200文字で、英小文字、数字、`_`、`-` を使用できます。自動生成した名前が長すぎる場合や他社と重複する場合はエラーになるため、その行の `directory` を手入力してください。

標準ページの `message` では、`http://` または `https://` で始まる URL と半角 `@` のメールアドレスを自動でリンクにします。URL は日本語などの非 ASCII 文字、末尾の `.,:;!?`、対応する開きカッコのない `)`・`]` の手前までをリンクにします。`www.example.com` のように `http(s)://` がない文字列や、全角 `＠` のアドレスはリンクにしません。リンク以外の文字と HTML タグは、従来どおり文字として表示します。`heading` と `work_schedule` は自動リンク化の対象外です。

本文中のメールアドレスは、半角 `@` の後ろが英数字・ハイフンを使ったドメイン名の形式で、ドットで区切られた部分が2つ以上ある場合にリンク化します。各部分の先頭・末尾にハイフンは使えません。CSV の `domains` に書かれたドメインとの一致や、DNS・メールの到達先は確認しません。

生成後、本文にドメイン名らしい文字列があるのに URL の先頭に `http(s)://` がない場合、メールアドレスらしい文字列に全角 `＠` がある場合、半角 `@` の後ろが上記のドメイン形式に合わない場合、または `http(s)://` の後ろにリンク先がない場合は、英語で `Warning: CSV row ...` と表示します。警告には CSV の行番号・`directory`・対象文字列・確認方法を記載します。警告があっても本文は修正せず、生成は成功として終了します。独自 HTML の会社、見出し、作業日時は警告の対象外です。

### ロゴと独自HTML

CSV と同じフォルダにある `assets` と `custom-html` の中に、CSV の `directory` と同じ名前の会社フォルダを作ります。CSV にファイルパスを書く必要はありません。

```text
assets/sample-company/logo.png         → dist/sample-company/index.html に埋め込む
custom-html/other-company/index.html   → dist/other-company/index.html
```

ロゴのファイル名は `logo.png`、`logo.jpg`、`logo.jpeg`、`logo.gif`、`logo.webp` のいずれかです。1社につき画像は1枚で、上限は1 MiB（1,048,576バイト）です。同じ会社に複数の画像を置いた場合や、CSV にない `directory` のフォルダ、拡張子と画像の基本的な形式が一致しない場合は、生成時にエラーにします。ロゴは画像の種類に応じた data URI として `index.html` に埋め込まれ、出力先に画像ファイルは作られません。ロゴを置かない会社は従来どおりです。

`custom-html/<directory>/index.html` があれば、そのファイルをそのままコピーします。その会社の CSV のサイト名・連絡先・`message`・`heading`・`work_schedule` はページに差し込まず、未入力でも構いません。ドメインと `directory` は管理用に必要です。独自HTMLは画像やCSSを別ファイルに依存しない、単体で表示できる内容にしてください。独自HTMLの会社には `assets` のロゴを埋め込みません。

元画像と独自HTMLは生成時に読み込むため、CSVだけを別の場所へ移して実行する場合は `assets` と `custom-html` も同じ場所へ移します。`sample-output` や `dist` は生成結果であり、ここに画像などを追加しても次回の生成時に消えます。元ファイルを更新して再生成してください。配置ツールは、生成結果に想定外のファイルがある場合は同期を止めます。

独自HTMLは内容をそのまま公開するため、受け取った人がリンク、フォーム、スクリプト、外部通信先と表示内容を公開前に確認してください。生成ツールは独自HTMLの構文や安全性を判定しません。HTMLをコピーできても、外部ファイルへの依存や表示崩れがないことは別途確認が必要です。

## サーバーに配置する

各サイトのメンテナンスサーバーの接続先が決まった後に実行します。次は `sample-company` だけを配置する**確認表示**の例です。`--csv` は生成時に使用した会社情報のCSVを指定します。

```sh
python3 deploy_maintenance.py --csv clients.example.csv --source sample-output --directory sample-company --remote 'deploy@maintenance-server:/srv/maintenance/sample.example.com'
```

指定した `--remote` の最後のフォルダ名が、その会社のCSVの `domains` のいずれかと一致しない場合は、転送前にエラーで止まります。複数ドメインを持つ会社は、必要なドメインのフォルダごとに配置します。この照合はフォルダ名の誤入力を防ぐもので、接続先サーバー自体の正しさまでは確認できません。接続先、SSH 権限、配置先の親フォルダはインフラチームから確認してください。

表示された変更が正しければ `--apply` を付けて実行します。通常の `--apply` は既存ファイルを更新しますが、配置先にだけあるファイルは削除しません。以前の仕様で配置した `assets` フォルダなどを消す場合は、確認表示で `--allow-delete` を付けて削除予定を確認し、実際の転送でも `--apply --allow-delete` を付けます。削除を使う場合は**そのサイト専用の配置先**を指定してください。サーバー上で上書きされる旧ファイルのバックアップは、このツールでは作りません。

## 「動いた」の確認

1. 手元で複数社分を生成でき、内容が会社ごとに正しい。
2. 各サイト専用のテストサーバーへ生成済みファイルを配置できる。ロゴがある場合は画像が表示される。
3. DNS はまだ変えずに、そのサイトのドメインでテストサーバーへアクセスし、トップページと深い URL の両方が **HTTP 503** と正しいメンテナンス画面を返す。`/index.html` も HTTP 503、`/robots.txt` は HTTP 404 になることを確認する。
4. HTTPS の証明書エラーがないこと、インフラチームが DNS の切り替えと復旧を確認できること。

サーバーIPが `203.0.113.10` の場合の確認例です。IPとドメインは実際の値に置き換えます。

```sh
curl --resolve sample.example.com:443:203.0.113.10 -i https://sample.example.com/
curl --resolve sample.example.com:443:203.0.113.10 -i https://sample.example.com/old/page
curl --resolve sample.example.com:443:203.0.113.10 -i https://sample.example.com/index.html
curl --resolve sample.example.com:443:203.0.113.10 -I https://sample.example.com/robots.txt
```

## インフラチームに確認すること

- DNS で各クライアントのドメインを**そのサイト専用サーバー**へ向ける方法、切り替え時間、復旧方法。
- 各サーバーの HTTPS 証明書と配置先のパス。
- Apache を使うなら `mod_rewrite`、`AllowOverride FileInfo`、`DirectoryIndex index.html` の設定。.htaccess が使えないサーバーなら、同じ HTTP 503 応答をサーバー設定側で実現する。
- 一時停止が長引く場合の検索影響と復旧方針。
- 可能なら HTTP 503 に `Retry-After` ヘッダーを付ける方法。

## Google 検索について

メンテナンス画面を通常のページとして扱わせないため、`.htaccess` は `/index.html` を含む通常の URL に HTTP 503 を返す設計です。ロゴは HTML に埋め込むため、ロゴのURLへの例外ルールはありません。`noindex` は元サイトのページが検索結果から削除されるおそれがあるため付けていません。`robots.txt` は 503 にせず、未配置なら 404 にします。通常の生成ページは静的なHTMLとインラインCSSだけを使います。

Google は短期間の停止に 503 を案内する一方、503 が数日以上続くと既存ページが検索結果から落ちる可能性も示しています。長期停止は別途判断が必要です。参考：[Google Search Central「Temporarily Pause or Disable Website」](https://developers.google.com/search/docs/crawling-indexing/pause-online-business)、[Google「robots.txt の解釈」](https://developers.google.com/crawling/docs/robots-txt/robots-txt-spec)。
