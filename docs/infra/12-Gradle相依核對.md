# 12 Gradle 相依核對（P6-2b）

- 狀態：2026-12-26 清單放進來了（`android/gradle/verification-metadata.xml`，388 個套件、686 個檔案，在 GitHub 上產生）。沒有這個檔，Gradle 就不核對。
- 放進來之前核對過：設定沒有放鬆；沒有不固定的版本；okhttp、okio 跟 `deps.lock.json` 一樣；會包進 App 的 55 個檔案，SHA-256 跟 PR #111 那次打包的紀錄全部一樣。PR 上的 `gradle-verify` 還會不用快取、重新下載再比一次。
- 這時發現並修好：Gradle 對 GeckoView 記的是 `.aar` 和 `.module`，沒有 `.pom`。原本的 `check` 硬要找 `.pom`，會一直失敗；每週更新也因此不會提醒「GeckoView 用的套件換了版本」。假的測試清單以前多寫了 `.pom`，所以沒測出來，已改成跟真的一樣。

## 1. 擋什麼

打包 Android 時，Gradle 會從網路下載幾百個檔案（編譯工具、外掛、程式庫）。以前只核對 okhttp、okio 兩個；其他的只要官方倉庫或中途被換掉，就會直接執行。

現在每個檔案的 SHA-256 都寫在清單裡，由 Gradle 自己核對：

- 內容跟清單不一樣 → 停止打包
- 清單裡沒有的 → 停止打包
- 測試打包（`android.yml`）和正式發布（`android-release.yml`）都會核對，**那兩個流程不用改**

擋不了的：第一次寫進清單時就已經有問題的檔案；Gradle 本身（由 `setup-gradle` 下載）；Android SDK。

## 2. 誰在管

| 東西 | 做什麼 |
|---|---|
| Gradle | 每次打包都核對 |
| `gradle-verify.yml` | PR 改到版本或清單時跑：確認清單沒有不見、沒有被改鬆；不用快取，重新下載全部再比一次；故意改錯一個 SHA-256，確認打包真的會停。只有讀取權限 |
| `.github/gradle_verify.py` | 上面用的工具，也負責 GeckoView 換版本 |

`gradle-verify` 不是必過檢查，但清單不對時，`build` 和必過的 `emulator` 也會失敗。

## 3. 更新套件時怎麼辦

**每週的 GeckoView 更新（自動）**：`android_update.py apply` 會從 Mozilla 下載手機用和模擬器用的兩份，算出 SHA-256，只換清單裡那幾筆，跟版本號放在同一個 commit。你照舊按核准、等 CI、合併。

**GeckoView 連它用的套件也換了版本**（大版本比較可能）：PR 說明會多一行 ⚠，`build` 可能停在「Dependency verification failed」。做法跟下面一樣。

**自己改 okhttp、Kotlin、AGP 等版本：**

1. 改版本號，推上去、開 PR
2. `gradle-verify` 會失敗，並附上重算的清單（artifact「gradle-verification-metadata」）
3. 看紀錄：只有「缺少」→ 正常，把那個檔放到 `android/gradle/verification-metadata.xml`，再 commit
4. 出現「**SHA-256 不一樣**」→ 同一個版本的內容變了，**不要更新清單**，先查原因

- 清單只收 SHA-256，不准寫 `trusted-artifacts`、`also-trust`，也不准在 workflow 或 `gradle.properties` 關掉核對，`gradle_verify.py check` 會擋。
- 清單是在 Linux 上產生的。在 Windows 用 Android Studio 打包會多下載 Windows 版的工具，會被擋下來，這是正常的。
- `android/deps.lock.json` 照舊保留，`check` 會確認兩邊一樣。

## 4. 測過什麼

雲端環境連不到 Google、Maven、Mozilla 的套件倉庫，所以用**真的 Gradle 9.9.3＋假的套件倉庫**測：

| 情況 | 結果 |
|---|---|
| 改錯清單裡一個 SHA-256 | 停止打包 |
| 套件內容被換（快取裡已有、全新的機器各一次） | 停止打包 |
| GeckoView 換版本，清單沒更新 | 停止打包 |
| 跑每週更新的步驟，再打包 | 通過，只改到 GeckoView 那幾筆 |
| 新版 GeckoView 的內容被換 | 停止打包 |

真的 App 要等 GitHub 上的 `gradle-verify`、`build`、`emulator`。
