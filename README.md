# メンテナンスページ作成ツール

## 何が、いつ動くか

このフォルダにある Python スクリプトは、**人がコマンドを実行したときだけ**動きます。CSV の保存時にも、DNS の切り替え時にも、自動では動きません。

**上司への途中報告は、手元でサンプル CSV から複数サイトの2ファイルを作り、表示内容を確認できた段階で行います。** テスト用サーバーの準備と実機確認は、その報告の後です。

通常時の流れは次のとおりです。

1. 会社情報を CSV で更新する。
2. 作成ツールを実行し、各サイト用の `index.html` と `.htaccess` を作る。
3. 内容を確認し、各サイト専用のメンテナンスサーバーへ、そのサイトの2ファイルを配置する。
4. 緊急時にはインフラチームが DNS を切り替える。その時点ではファイルを生成しない。

将来、CSV の更新時に自動生成したければ CI などを追加できます。現状は手動実行です。

## ツールを置く場所

この `maintenance` フォルダが**作成ツール**です。実行に必要なのは `generate_maintenance.py` と CSV、配置もこのツールから行うなら `deploy_maintenance.py` です。`index-kari.html` は参考資料です。今は作業担当者のPCで試し、運用開始時は社内の管理用リポジトリなど、担当者が共有できる場所に置きます。インフラチームのPCや各メンテナンスサーバーに、このフォルダを丸ごと置く必要はありません。

メンテナンスサーバーには、担当サイトの生成済み `index.html` と `.htaccess` の2ファイルだけを置きます。1サイトにつき1台のサーバーという前提です。サーバーのOSやWebサーバーは未定です。

## 手元で生成を試す

`cliants-sample.csv` はサンプルデータです。実在するドメイン名が書かれていても、表示テスト用として扱い、そのドメインのサーバーへ配置しないでください。

ターミナルでこのフォルダへ移動して実行します。

```sh
cd '/Users/Shared/🟡/app/maintenance'
python3 generate_maintenance.py --csv cliants-sample.csv --output sample-output
```

`sample-output/` の下に CSV の10件分のディレクトリができ、各ディレクトリに2ファイルができれば生成成功です。`index.html` をブラウザで開き、会社名と連絡先を確認できます。ブラウザでファイルを直接開くだけでは HTTP 503 の確認はできません。

本番用の会社情報が揃ったら `clients.example.csv` を `clients.csv` にコピーして記入し、次を実行します。

```sh
python3 generate_maintenance.py --csv clients.csv --output dist
```

CSV の列は `directory,company_name,domains,contact_email,contact_phone,message` です。`message` に文章を入力すると、その会社の `index.html` のメンテナンス案内文に反映されます。空欄なら従来の案内文を表示します。改行を入れる場合は CSV のセル内で改行し、セル全体を `"` で囲んでください。HTML タグは文字として表示されます。従来の5列の CSV もそのまま読み込めます。`domains` に複数のドメインを指定するときは `|` で区切ります。連絡先はメールか電話の少なくとも一方が必要です。`directory` は英小文字、数字、`_`、`-` を使用できます。

## サーバーに配置する

各サイトのメンテナンスサーバーの接続先が決まった後に実行します。次は `sample-company` だけを配置する**確認表示**の例です。

```sh
python3 deploy_maintenance.py --source dist --directory sample-company --remote 'deploy@maintenance-server:/srv/maintenance-page'
```

表示された変更が正しければ `--apply` を付けて実行します。`--apply` では配置先の余分なファイルも削除するため、**そのサイト専用の配置先**を指定してください。接続先、SSH 権限、配置先のパスはインフラチームから確認します。サイトごとに `--directory` と `--remote` を変えて実行します。

## 「動いた」の確認

1. 手元で複数社分を生成でき、内容が会社ごとに正しい。
2. 各サイト専用のテストサーバーへ2ファイルを配置できる。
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

メンテナンス画面を通常のページとして扱わせないため、`.htaccess` は `/index.html` を含む通常の URL に HTTP 503 を返す設計です。`noindex` は元サイトのページが検索結果から削除されるおそれがあるため付けていません。`robots.txt` は 503 にせず、未配置なら 404 にします。静的なHTMLとインラインCSSだけを使います。

Google は短期間の停止に 503 を案内する一方、503 が数日以上続くと既存ページが検索結果から落ちる可能性も示しています。長期停止は別途判断が必要です。参考：[Google Search Central「Temporarily Pause or Disable Website」](https://developers.google.com/search/docs/crawling-indexing/pause-online-business)、[Google「robots.txt の解釈」](https://developers.google.com/crawling/docs/robots-txt/robots-txt-spec)。
