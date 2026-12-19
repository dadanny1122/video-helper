package io.github.dadanny1122.videohelper

import android.app.Activity
import android.content.Context
import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject
import org.mozilla.geckoview.WebExtension
import org.mozilla.geckoview.WebExtensionController

/**
 * P2-8：模擬器 CI 的測試入口，只有 debug 版有（src/geckoDebug）。
 * release 版用的是 src/geckoRelease/TestHooks.kt（空殼：什麼都不做），所以給 Pixel 的 APK 裡沒有這段程式。
 * 用法見 .github/android_emulator_test.py（adb shell am start 帶 extra）。
 */
object TestHooks {
    const val ENABLED = true
    /** 只准從測試網站裝擴充（CI 的假網站經代理回 xpi）；不接受任意網址。P2-10：https 是正式路徑（測試 CA），http 只給 http 備案用 */
    private val INSTALL_PREFIXES = listOf("https://example.com/vh-test/", "http://example.com/vh-test/")

    /** GeckoView 讀 /data/local/tmp 的設定檔（CI 用它設代理，把網路導到假網站） */
    fun configFile(a: Activity): String? = "/data/local/tmp/${a.packageName}-geckoview-config.yaml"

    /** onCreate 一開始：vh.test.builtin=on/off → 內建版開關（之後 ensureBuiltIn 照這個值套用） */
    fun beforeStart(a: Activity, prefs: SharedPreferences, key: String) {
        when (a.intent?.getStringExtra("vh.test.builtin")) {
            "on" -> prefs.edit().putBoolean(key, true).commit()
            "off" -> prefs.edit().putBoolean(key, false).commit()
        }
    }

    /** 開第一頁前等 ext.ready 最多幾毫秒（模擬器慢，CI 傳 30000；預設跟 release 一樣 1000） */
    fun readyWaitMs(a: Activity): Long = (a.intent?.getLongExtra("vh.test.readyWaitMs", 1000L) ?: 1000L).coerceIn(0L, 60_000L)

    /** vh.test.install=網址 → 安裝擴充（一樣會跳權限確認，CI 用 uiautomator 按「安裝」）；完成後列出所有擴充狀態
     *  vh.test.listAt=0,5,15,25 → 啟動後這幾秒各列一次擴充清單（P2-10 uBO 診斷：分辨「清單記太早」和「真的不見」） */
    fun afterStart(a: Activity, ctl: WebExtensionController, wire: (WebExtension) -> Unit) {
        a.intent?.getStringExtra("vh.test.listAt")?.split(',')?.mapNotNull { it.trim().toLongOrNull() }?.filter { it in 0..120 }?.take(10)?.forEach { sec ->
            android.os.Handler(android.os.Looper.getMainLooper()).postDelayed({ listExtensions(ctl, sec) }, sec * 1000)
        }
        a.intent?.getStringExtra("vh.test.jobs")?.let { mode -> Thread { testJobs(a, mode) }.start() }
        a.intent?.getStringExtra("vh.test.bg")?.let { mode ->
            // 要在 Downloads.get 之前寫好（它只在第一次決定用哪個下載）
            if (mode == "start") a.getSharedPreferences(BG, Context.MODE_PRIVATE).edit().putBoolean("fake", true).commit()
            Thread { testBg(a, mode) }.start()
        }
        val url = a.intent?.getStringExtra("vh.test.install")
        if (url != null) {
            if (INSTALL_PREFIXES.none { url.startsWith(it) }) { Metrics.log("test-install", JSONObject().put("ok", false).put("error", "not allowed")); return }
            ctl.install(url).accept({ e ->
                e?.let(wire)
                Metrics.log("test-install", JSONObject().put("ok", e != null).put("id", e?.id ?: ""))
                listExtensions(ctl)
            }, { err -> Metrics.log("test-install", JSONObject().put("ok", false).put("error", err.toString().take(200))) })
        } else listExtensions(ctl)
    }

    /**
     * P3-1b：下載工作資料庫（真的 SQLite）。vh.test.jobs=seed 寫入假工作 → CI 強制停止 App → vh.test.jobs=check 讀回來。
     * 網址是假的，只用來確認「該留的有留、該清的從檔案裡消失」；紀錄只寫狀態和真假值。
     */
    private fun testJobs(a: Activity, mode: String) {
        val o = JSONObject().put("mode", mode)
        runCatching {
            val c = a.applicationContext
            val st = DownloadStore.get(c)
            fun id(n: Int) = n.toString(16).padStart(32, '0')
            fun dbHas(s: String) = c.noBackupFilesDir.listFiles().orEmpty()
                .filter { it.name.startsWith(SqliteJobTable.FILE) }.any { it.readBytes().toString(Charsets.ISO_8859_1).contains(s) }
            if (mode == "seed") {
                st.all().forEach { st.cancel(it.id) }
                (1..5).forEach { n ->
                    st.create(DownloadPolicy.Request(id(n), 0, "https://example.com/page$n", "https://example.com/v.mp4?k=vhsecret$n", "測試 $n.mp4", 9000, "example.com"), "test")
                    if (n < 5) st.move(id(n), JobState.RUNNING)
                }
                st.progress(id(1), 100, 9000, "\"e1\"", null)
                st.partFile(st.get(id(1))!!).apply { parentFile?.mkdirs(); writeBytes(ByteArray(5000)) }
                st.move(id(2), JobState.VERIFYING)
                st.move(id(3), JobState.PAUSED, StopReason.USER_PAUSED)
                st.move(id(4), JobState.VERIFYING); st.move(id(4), JobState.DONE)
                st.cancel(id(5))
            }
            o.put("states", st.all().joinToString(",") { it.id.trimStart('0') + ":" + it.state.code })
            val j = st.get(id(1))
            o.put("bytes", j?.bytes ?: -1).put("etag", j?.etag == "\"e1\"").put("total", j?.total ?: -1)
                .put("urlKept", j?.url?.endsWith("vhsecret1") == true && dbHas("vhsecret1"))
                .put("doneUrlGone", st.get(id(4))?.let { it.url == null && it.pageUrl == null } == true && !dbHas("vhsecret4"))
                .put("cancelUrlGone", !dbHas("vhsecret5"))
            if (mode == "check") {      // 同一個程序再拿一次（像重開畫面）：下載中的不可以被改成已中斷
                st.move(id(1), JobState.RUNNING)
                o.put("again", DownloadStore.get(c).get(id(1))?.state?.code ?: "")
            }
            o.put("ok", true)
        }.onFailure { o.put("ok", false).put("error", it.toString().take(200)) }
        Metrics.log("test-jobs", o)
    }

    // ---------- P3-3 背景下載：不連網的假下載，測系統排程、通知按鈕、砍程序後恢復 ----------
    private const val BG = "vhtest"
    private const val CHUNK = 64 * 1024
    private fun bgId(n: Int) = "b" + n.toString().padStart(31, '0')

    /** CI 開過背景測試才換成假的；記在檔案裡，因為程序被砍後是系統重新叫起來的，沒有 intent 可以看 */
    fun runner(c: Context): JobRunner? {
        if (!c.getSharedPreferences(BG, Context.MODE_PRIVATE).getBoolean("fake", false)) return null
        val st = DownloadStore.get(c)
        return run@{ id, ctl, onProgress ->
            val job = st.move(id, JobState.RUNNING) ?: return@run null
            val f = st.partFile(job).apply { parentFile?.mkdirs() }
            val total = job.total!!
            while (f.length() < total && ctl.stop == null) {
                f.appendBytes(ByteArray(CHUNK))
                st.progress(id, f.length(), total, null, null)
                onProgress(f.length(), total)
                Metrics.log("test-bg", JSONObject().put("ev", "progress").put("id", id.last().toString()).put("n", f.length() / CHUNK).put("pid", android.os.Process.myPid()))
                Thread.sleep(300)
            }
            val r = when (ctl.stop) {
                null -> Downloader.Result(JobState.VERIFYING)
                Downloader.Stop.PAUSE -> Downloader.Result(JobState.PAUSED, StopReason.USER_PAUSED)
                Downloader.Stop.SYSTEM -> Downloader.Result(JobState.INTERRUPTED, StopReason.SYSTEM_STOPPED)
                Downloader.Stop.CANCEL -> Downloader.Result(null)
            }
            if (r.state == null) st.cancel(id) else st.move(id, r.state, r.reason)
            Metrics.log("test-bg", JSONObject().put("ev", "end").put("id", id.last().toString()).put("state", r.state?.code ?: "removed"))
            r
        }
    }

    /** vh.test.bg=start：清空、排 4 個假工作（第 2 個很小，其他很大）；check：只回報狀態；off：清空、換回正式的下載 */
    private fun testBg(a: Activity, mode: String) {
        val o = JSONObject().put("ev", mode)
        runCatching {
            val c = a.applicationContext
            Thread.sleep(2000)                       // 畫面要先出來，系統才准排程
            val st = DownloadStore.get(c)
            if (mode != "check") st.all().forEach { st.cancel(it.id) }
            if (mode == "off") c.getSharedPreferences(BG, Context.MODE_PRIVATE).edit().clear().commit()
            val q = Downloads.get(c)
            if (mode == "start") o.put("scheduled", (1..4).all { n ->
                val size = CHUNK * (if (n == 2) 5L else 4000L)
                st.create(DownloadPolicy.Request(bgId(n), 0, "https://example.com/p", "https://example.com/v.mp4", "VHSECRETNAME$n.mp4", size, "example.com"), "test")
                q.start(bgId(n))
            })
            o.put("states", st.all().joinToString(",") { it.id.last() + ":" + it.state.code })
        }.onFailure { o.put("error", it.toString().take(200)) }
        Metrics.log("test-bg", o)
    }

    private fun listExtensions(ctl: WebExtensionController, at: Long = -1) {
        ctl.list().accept({ l ->
            val arr = JSONArray()
            l.orEmpty().forEach { e -> arr.put(JSONObject().put("id", e.id).put("enabled", e.metaData.enabled).put("builtIn", e.isBuiltIn).put("version", e.metaData.version)) }
            Metrics.log("test-ext-list", JSONObject().put("exts", arr).put("at", at))
        }, {})
    }
}
