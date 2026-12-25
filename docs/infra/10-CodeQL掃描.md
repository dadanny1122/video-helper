# 10 CodeQL 掃描（P6-4 的第一部分）

- 狀態：2026-12-25 寫好。只新增 `.github/workflows/codeql.yml` 和這份文件，沒有改現有的 workflow、發布流程和程式。
- P6-4 的另外兩項（影片解析的亂數測試、OWASP MASVS 自評）不在這裡。

## 1. 這是什麼

GitHub 官方的程式碼掃描：順著資料的流向，找「外面來的內容沒檢查就拿去執行、拼成網頁、開檔案」這類寫法。結果在 repo 的 **Security → Code scanning**，只有擁有者看得到清單。

| 掃什麼 | 怎麼掃 | 什麼時候 |
|---|---|---|
| JavaScript（腳本、新介面、網頁） | 不用編譯 | PR、合併到 main、每週一 |
| Python（電腦版、Nexus、工具） | 不用編譯 | 同上 |
| GitHub Actions（workflow） | 不用編譯 | 同上 |
| Kotlin（Android App） | 要真的編譯（官方規定） | PR 有改到 `android/` 才掃；合併到 main、每週一都掃 |

- 只改 `.md`、圖片的 PR 不跑。
- 測試程式不掃：裡面本來就有假網址、舊加密設定、攻擊模擬。清單在 `codeql.yml` 的 `paths-ignore`。
- 用官方預設的規則（誤報比較少），沒有開 `security-extended`：試跑多出來的幾乎都是同一種誤報。

## 2. 會不會擋住合併

**不會。** 沒有設成必過檢查。有「高」以上的新問題時，PR 會出現紅色的 `Code scanning results / CodeQL`，那是提醒。先用一陣子、確定誤報不多，再決定要不要設成必過。

## 3. 權限怎麼分

| 工作 | 做什麼 | 權限 |
|---|---|---|
| changes | 看有沒有改到 Android | 唯讀 |
| scan、kotlin | 掃描；kotlin 會執行 Gradle | 唯讀 |
| upload | 把結果交給 GitHub，只用 `gh`，不跑別人的 action | 只能寫掃描結果 |

官方範例是全部放在同一個工作。這裡拆開，因為 `workflow_rules.py` 的 R1、R3 規定：有寫入權限的工作不能打包，也不能用 `actions/*` 以外的 action。

代價：結果檔會先放在 Actions 的 artifact，**留 1 天，這段時間登入 GitHub 的人都能下載**。repo 和 CodeQL 都是公開的，別人自己也掃得出一樣的結果，所以沒有多洩漏什麼。

別人 fork 來的 PR、Dependabot 的 PR 拿不到寫入權限：照樣掃，但不上傳。

## 4. 以後要注意

- **升 Kotlin 之前先確認 CodeQL 支援**：現在是 Kotlin 2.4.21，CodeQL 2.27.7 支援到 2.4.2x。先升的話，kotlin 這個工作會失敗（不會擋合併，但等於沒掃）。支援表：https://codeql.github.com/docs/codeql-overview/supported-languages-and-frameworks/
- CodeQL 的版本跟著 action 走（`tools: linked`），Dependabot 每月會提小版本更新。
- 不要在 Settings 打開 CodeQL 的「Default setup」：跟這個 workflow 只能二選一。
- 誤報：在 Code scanning 那一項按 Dismiss，選原因。不要為了變綠去改 `paths-ignore`。
