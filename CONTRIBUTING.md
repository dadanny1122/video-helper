# 回報問題和貢獻程式（Contributing）

## 回報問題

- 一般問題、某個網站壞了：開 [GitHub Issue](https://github.com/dadanny1122/video-helper/issues)。網站壞了也可以按盾牌 →「🐞 回報網站壞了」。
- **安全漏洞不要公開細節**，照 [SECURITY.md](SECURITY.md) 第 6 節做。

## 送 PR

- 大一點的改動，先開 issue 討論再動手。
- 一個 PR 只做一件事。
- 改程式要附測試；新增主要功能一定要有自動測試，而且把改動拿掉時測試要失敗。
- 改了 `video-helper.user.js` 要同時升 `@version`（沒升的話，合併後 CI 會失敗）。
- 改了畫面文字要補英文翻譯。
- 要符合 [SECURITY.md](SECURITY.md) 寫的隱私和安全承諾（例如不蒐集使用者資料）。
- CI 全部通過才會合併。送出的內容以本專案的 [MIT 授權](LICENSE) 發布。

## 在自己電腦跑測試

| 改了什麼 | 指令 |
|---|---|
| 腳本 | `npm ci --ignore-scripts --prefix .github`，再跑 `node .github/security_test.js video-helper.user.js`（其他測試見 `.github/workflows/security.yml`） |
| 電腦版 | `python -I .github/link_test.py`、`python -I .github/updater_test.py`（其他見 `.github/workflows/build.yml`） |
| 畫面文字 | `python -I .github/i18n_check.py` |
| 節點（`nexus/`） | `ruff check nexus`、`pytest` |
| Android | 在 `android/` 跑 `gradle testGeckoDebugUnitTest`（需要的參數見 `.github/workflows/android.yml`） |
| GitHub Actions 流程檔 | `python .github/workflow_rules.py` |

## In English

Bug reports and pull requests are welcome, in English or Chinese. Please do not post security details publicly; see section 6 of [SECURITY.md](SECURITY.md). Pull requests need tests, must pass CI, and are released under the [MIT license](LICENSE).
