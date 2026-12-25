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
    const val CONFIG_FILE = "/data/local/tmp/${BuildConfig.APPLICATION_ID}-geckoview-config.yaml"

    /** P6-2：http 備案（網址是 http）和從假網站裝 uBO 要用 http；其他測試跟正式版一樣只用加密連線 */
    fun allowHttp(a: Activity) = a.intent?.dataString?.startsWith("http://") == true || a.intent?.getStringExtra("vh.test.install") != null

    /** onCreate 一開始：vh.test.builtin=on/off → 內建版開關（之後 ensureBuiltIn 照這個值套用） */
    fun beforeStart(a: Activity, prefs: SharedPreferences, key: String) {
        when (a.intent?.getStringExtra("vh.test.builtin")) {
            "on" -> prefs.edit().putBoolean(key, true).commit()
            "off" -> prefs.edit().putBoolean(key, false).commit()
        }
        if (a.intent?.getStringExtra("vh.test.update") != null && a.intent?.getStringExtra("vh.test.updateKeep") == null) prefs.edit().remove(AppUpdate.PREF_AT).commit()
    }

    /** P5-6：vh.test.crash=now 真的閃退（訊息裡放假網址）；check 重開後看紀錄，再清掉 */
    private fun testCrash(a: Activity, mode: String) {
        Thread.sleep(3000)
        val log = CrashLog.open(a)
        if (mode == "now") { log.clear(); throw IllegalStateException("https://example.com/VHSECRET", java.io.IOException("VHSECRET.mp4")) }
        val s = log.list().joinToString("\n"); val exits = ExitLog.list(a, 0)
        log.clear()
        Metrics.log("test-crash", JSONObject().put("n", s.split("App ").size - 1).put("where", s.contains("TestHooks.testCrash:")).put("cause", s.contains("原因：java.io.IOException"))
            .put("secret", (s + exits).contains("VHSECRET")).put("exit", exits.firstOrNull().orEmpty().substringAfter('｜')).put("cleared", log.list().isEmpty()))
    }

    /** P5-3：vh.test.update=版本號 → 假裝 GitHub 上最新是這一版。debug 版一律不連真的 GitHub（CI 結果不能靠外面的網路） */
    fun updateGet(a: Activity): ((String) -> String)? {
        val v = a.intent?.getStringExtra("vh.test.update")
        return { url ->
            if (v == null) throw java.io.IOException("TEST_OFF")
            if (url == UpdateRules.TAGS) "[{\"ref\":\"refs/tags/android-v$v\"}]"
            else "{\"tag_name\":\"android-v$v\",\"assets\":[{\"name\":\"VideoHelper-Android-$v.apk\"}]}"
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
        if (a.intent?.getStringExtra("vh.test.oldExt") != null) testOldExt(ctl)
        a.intent?.getStringExtra("vh.test.crash")?.let { mode -> Thread { testCrash(a, mode) }.start() }
        a.intent?.getStringExtra("vh.test.jobs")?.let { mode -> Thread { testJobs(a, mode) }.start() }
        a.intent?.getStringExtra("vh.test.bg")?.let { mode ->
            // 要在 Downloads.get 之前寫好（它只在第一次決定用哪個下載）
            if (mode == "start") a.getSharedPreferences(BG, Context.MODE_PRIVATE).edit().putBoolean("fake", true).commit()
            Thread { testBg(a, mode) }.start()
        }
        if (a.intent?.getStringExtra("vh.test.btn") != null) {
            a.getSharedPreferences(BG, Context.MODE_PRIVATE).edit().putBoolean("fake", true).commit()
            Thread { testButton(a) }.start()
        }
        // P7-1b：跳出真的確認畫面（假影片），CI 按「送到電腦」
        if (a.intent?.getStringExtra("vh.test.pcask") != null) Thread {
            Thread.sleep(2000)
            NativeBridge.askDownload(a, DownloadPolicy.Request("d".repeat(32), 0, "https://www.xvideos.com/video.abc123/x", "https://cdn77-vid.xvideos-cdn.com/a/v.mp4", "測試片_720p.mp4", 9_000_000, "cdn77-vid.xvideos-cdn.com"), "XVideos", true)
        }.start()
        a.intent?.getStringExtra("vh.test.save")?.let { mode -> Thread { testSave(a, mode) }.start() }
        a.intent?.getStringExtra("vh.test.net")?.let { mode ->
            val ca = a.intent?.getStringExtra("vh.test.netCa").orEmpty()
            Thread { testNet(a, mode, ca) }.start()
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
                null -> { st.move(id, JobState.VERIFYING); Downloader.Result(JobState.DONE) }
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

    // ---------- P3-4 驗證和存檔：真的 MediaStore、MediaExtractor；測試影片在 debug 版的 assets/vhtest ----------
    private fun saveId(n: Int) = "c" + n.toString().padStart(31, '0')

    /**
     * vh.test.save=run：1 正常、2 只有聲音、3 被截斷、4 存到一半、5 已公開但還沒記成完成（4、5 停在那裡，CI 接著強制停止）
     * after：重開後把 4、5 做完，確認各只有一個檔；最後清掉測試檔
     */
    private fun testSave(a: Activity, mode: String) {
        val o = JSONObject().put("mode", mode)
        runCatching {
            val c = a.applicationContext
            val cr = c.contentResolver
            val st = DownloadStore.get(c)
            val shelf = MediaShelf(c)
            val fin = Downloads.finisher(c, st)
            val col = android.provider.MediaStore.Downloads.EXTERNAL_CONTENT_URI
            fun asset(n: String) = c.assets.open("vhtest/$n").use { it.readBytes() }
            fun sha(b: ByteArray) = java.security.MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }
            /** 「下載」裡看得到的測試檔數（同名的 (1) 也算） */
            fun count(n: Int) = cr.query(col, arrayOf("_id"), "_display_name LIKE ? AND is_pending=0", arrayOf("vhsavetest$n%"), null)?.use { it.count } ?: -1
            fun ready(n: Int, d: ByteArray) {
                st.create(DownloadPolicy.Request(saveId(n), 0, "https://example.com/p", "https://example.com/v.mp4", "vhsavetest$n.mp4", null, "example.com"), "test")
                st.move(saveId(n), JobState.RUNNING); st.progress(saveId(n), 0, d.size.toLong(), null, null)
                st.partFile(st.get(saveId(n))!!).apply { parentFile?.mkdirs(); writeBytes(d) }
                st.move(saveId(n), JobState.VERIFYING)
            }
            fun finish(n: Int) = fin.finish(saveId(n), Downloader.Control()).let { "${it.state?.code}:${it.code}" }
            val video = asset("video.mp4")
            if (mode == "run") {
                hlsCheck(c, ::asset, o)                 // P4-3：不對就丟例外 → ok=false → CI 的 S5、S6 不會過
                st.all().forEach { st.cancel(it.id) }
                ready(1, video); o.put("r1", finish(1))
                val j = st.get(saveId(1))!!
                val back = cr.openInputStream(android.net.Uri.parse(j.savedUri))!!.use { it.readBytes() }
                o.put("same", back.contentEquals(video) && j.sha256 == sha(video)).put("partGone", !st.partFile(j).exists()).put("n1", count(1))
                ready(2, asset("audio.mp4")); o.put("r2", finish(2)).put("n2", count(2))
                ready(3, video.copyOf(video.size - 600)); o.put("r3", finish(3)).put("n3", count(3))
                ready(4, video)
                shelf.create("vhsavetest4.mp4").let { u -> shelf.open(u).use { it.write(video, 0, 100) }; st.saved(saveId(4), u, null) }
                ready(5, video)
                shelf.create("vhsavetest5.mp4").let { u -> shelf.open(u).use { it.write(video) }; st.saved(saveId(5), u, sha(video)); shelf.publish(u) }
                // 第 1 版資料庫（P3-1b～P3-3）升級後舊資料還在
                val f = java.io.File(c.cacheDir, "v1.db").apply { delete() }
                android.database.sqlite.SQLiteDatabase.openOrCreateDatabase(f, null).use { db ->
                    db.execSQL("CREATE TABLE jobs (id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, site TEXT NOT NULL, url TEXT, page_url TEXT, state TEXT NOT NULL, " +
                        "reason TEXT NOT NULL, bytes INTEGER NOT NULL, total INTEGER, etag TEXT, last_modified TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)")
                    db.execSQL("INSERT INTO jobs VALUES ('${saveId(9)}','old.mp4','s','https://u','https://p','paused','user_paused',5,9,NULL,NULL,1,2)")
                    db.version = 1
                }
                val t = SqliteJobTable(c, f)
                val old = t.get(saveId(9))
                o.put("upgrade", old?.name == "old.mp4" && old.bytes == 5L && old.savedUri == null && run { t.put(old.copy(savedUri = "u", sha256 = "s")); t.get(saveId(9))?.sha256 == "s" })
                // P5-5 退回舊程式：把資料庫改成「比較新的 App 留下的」，再用這一版打開
                fun reopen(version: Int, vararg sql: String): SqliteJobTable {
                    android.database.sqlite.SQLiteDatabase.openDatabase(f.path, null, android.database.sqlite.SQLiteDatabase.OPEN_READWRITE).use { db -> sql.forEach(db::execSQL); db.version = version }
                    return SqliteJobTable(c, f)
                }
                fun writes(x: SqliteJobTable) = x.get(saveId(9))?.let { j -> x.put(j.copy(bytes = j.bytes + 1)); x.get(saveId(9))?.bytes == j.bytes + 1 } == true
                o.put("down", writes(reopen(99, "ALTER TABLE jobs ADD COLUMN future TEXT")))                     // 多一個欄位：清單還在、還能寫
                o.put("upAgain", writes(reopen(1)))                                                              // 退回後再升級：欄位已經在，不能出錯
                val lost = reopen(99, "ALTER TABLE jobs ADD COLUMN must TEXT NOT NULL DEFAULT 'x'", "ALTER TABLE jobs RENAME COLUMN name TO title")
                o.put("rebuilt", lost.all().isEmpty() && run { lost.put(old!!); lost.get(saveId(9))?.name == "old.mp4" })      // 完全不能用：重建
            } else {
                for (n in 4..5) {
                    o.put("s$n", st.get(saveId(n))?.state?.code ?: "")
                    st.move(saveId(n), JobState.QUEUED); st.move(saveId(n), JobState.RUNNING); st.move(saveId(n), JobState.VERIFYING)
                    o.put("r$n", finish(n)).put("n$n", count(n))
                }
                st.all().forEach { j -> j.savedUri?.let { shelf.remove(it) }; st.cancel(j.id) }
                o.put("left", (1..5).sumOf { count(it) })
            }
            o.put("ok", true)
        }.onFailure { o.put("ok", false).put("error", it.toString().take(200)) }
        Metrics.log("test-save", o)
    }

    /**
     * P4-3：合成切片影片，再用 Android 自己的 MediaExtractor 讀、解出畫面。
     * 120 格一格都不能少、顯示時間不能重複、間隔平均（P4-0 用 MediaMuxer 合成時這三項都不對）。
     */
    private fun hlsCheck(c: Context, asset: (String) -> ByteArray, o: JSONObject) {
        val dir = java.io.File(c.cacheDir, "hlscheck").apply { deleteRecursively(); mkdirs() }
        fun f(n: String) = java.io.File(dir, n).apply { writeBytes(asset("hls/$n")) }
        for ((name, init, segs) in listOf(Triple("ts", null, listOf(f("ts0.ts"), f("ts1.ts"))), Triple("av1", f("avinit.mp4"), listOf(f("av0.m4s"), f("av1.m4s"))))) {
            val out = java.io.File(dir, "$name.mp4")
            HlsMerger.merge(init, segs, out)
            check(Mp4Check.problem(out) == null) { "$name mp4check" }
            val x = android.media.MediaExtractor()
            try {
                x.setDataSource(out.path)
                check(x.trackCount == 2) { "$name tracks ${x.trackCount}" }
                for (i in 0 until 2) {
                    val video = x.getTrackFormat(i).getString(android.media.MediaFormat.KEY_MIME)!!.startsWith("video/")
                    x.selectTrack(i); x.seekTo(0, android.media.MediaExtractor.SEEK_TO_PREVIOUS_SYNC)
                    val t = ArrayList<Long>()
                    while (x.sampleTrackIndex >= 0) { t += x.sampleTime; if (!x.advance()) break }
                    x.unselectTrack(i)
                    val gaps = t.sorted().zipWithNext { a, b -> b - a }.drop(1)
                    o.put("$name-${if (video) "v" else "a"}", "${t.size} ${gaps.minOrNull()}..${gaps.maxOrNull()} us")
                    check(if (video) t.size == 120 else t.size > 170) { "$name count ${t.size}" }
                    check(gaps.all { it in (if (video) 33_000L..34_000L else 22_000L..24_500L) }) { "$name gaps ${gaps.minOrNull()}..${gaps.maxOrNull()}" }
                }
            } finally { x.release() }
            // 解出中間和接近結尾的畫面。AV1 只記錄：不是每一版 Android 都有解碼器
            val m = android.media.MediaMetadataRetriever()
            val shown = runCatching { m.setDataSource(out.path); listOf(2_000_000L, 3_900_000L).count { m.getFrameAtTime(it, android.media.MediaMetadataRetriever.OPTION_CLOSEST) != null } }.getOrDefault(-1)
            m.release()
            o.put("$name-frames", shown)
            check(name == "av1" || shown == 2) { "$name frames $shown" }
        }
        dir.deleteRecursively()
        o.put("hls", true)
    }

    // ---------- P3-6b 真的連網下載：正式的 NetFetcher、Downloader、Finisher 對 CI 主機上的假影片網站 ----------
    private fun netId(n: Int) = "e" + n.toString().padStart(31, '0')
    private const val NET_PORT = 8889

    /**
     * 跟 JUnit 的 MockSite 同一招：DNS 回「公開 IP」、網址和憑證都是正式的樣子，只有最底層的 socket 改接到
     * 模擬器看到的主機（10.0.2.2）。正式版的檢查一個都沒關；cdn-private.* 故意查到內網 IP，看會不會擋。
     * 憑證只信 CI 這次現場產生的測試 CA（intent 帶進來），不信系統或使用者憑證。
     */
    private fun netFetcher(c: Context, caB64: String): NetFetcher {
        val cert = java.security.cert.CertificateFactory.getInstance("X.509")
            .generateCertificate(android.util.Base64.decode(caB64, android.util.Base64.DEFAULT).inputStream())
        val ks = java.security.KeyStore.getInstance(java.security.KeyStore.getDefaultType()).apply { load(null); setCertificateEntry("vh-ci", cert) }
        val tm = javax.net.ssl.TrustManagerFactory.getInstance(javax.net.ssl.TrustManagerFactory.getDefaultAlgorithm())
            .apply { init(ks) }.trustManagers.first() as javax.net.ssl.X509TrustManager
        val ssl = javax.net.ssl.SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), null) }
        val toHost = object : javax.net.SocketFactory() {
            override fun createSocket(): java.net.Socket = object : java.net.Socket() {
                override fun connect(endpoint: java.net.SocketAddress, timeout: Int) =
                    super.connect(java.net.InetSocketAddress("10.0.2.2", NET_PORT), timeout)
            }
            override fun createSocket(h: String, p: Int) = error("unused")
            override fun createSocket(h: String, p: Int, l: java.net.InetAddress, lp: Int) = error("unused")
            override fun createSocket(h: java.net.InetAddress, p: Int) = error("unused")
            override fun createSocket(h: java.net.InetAddress, p: Int, l: java.net.InetAddress, lp: Int) = error("unused")
        }
        return NetFetcher(NativeBridge.sites(c), "VH-CI",
            resolve = { h -> listOf(java.net.InetAddress.getByName(if (h.startsWith("cdn-private.")) "10.0.0.1" else "93.184.216.34")) },
            tune = { socketFactory(toHost); sslSocketFactory(ssl.socketFactory, tm) })
    }

    /**
     * vh.test.net=run：1 正常、2 中途斷線、3 錯誤頁、4 轉址到內網、5 轉址到別的網站、6 不支援續傳、7 檔案中途換了。
     * kill：8 慢慢下載，CI 在中途砍掉程序；after：重開後把 8 接著下載完，最後清掉測試檔。
     * 紀錄只寫結果代碼、SHA-256、檔案數，不寫網址
     */
    private fun testNet(a: Activity, mode: String, ca: String) {
        val o = JSONObject().put("mode", mode)
        runCatching {
            Thread.sleep(2000)
            val c = a.applicationContext
            val st = DownloadStore.get(c)
            val shelf = MediaShelf(c)
            val dl = Downloader(netFetcher(c, ca), st, { c.noBackupFilesDir.usableSpace }, listOf(300L, 600L, 1200L))
            val fin = Downloads.finisher(c, st)
            val col = android.provider.MediaStore.Downloads.EXTERNAL_CONTENT_URI
            fun count(n: Int) = c.contentResolver.query(col, arrayOf("_id"), "_display_name LIKE ? AND is_pending=0", arrayOf("vhnettest$n%"), null)?.use { it.count } ?: -1
            fun add(n: Int, case: String) = st.create(DownloadPolicy.Request(netId(n), 0, "https://www.pornhub.com/view_video.php?viewkey=vhnet",
                "https://ev.phncdn.com/vh-net/$case.mp4?token=VHSECRET", "vhnettest$n.mp4", null, "ev.phncdn.com"), "test")
            fun go(n: Int, onProgress: (Long, Long?) -> Unit = { _, _ -> }): String {
                var r = dl.run(netId(n), Downloader.Control(), onProgress) ?: return "none"
                if (r.state == JobState.VERIFYING) r = fin.finish(netId(n), Downloader.Control())
                return "${r.state?.code ?: "removed"}:${r.reason.code}:${r.code}"
            }
            fun report(n: Int, r: String) { o.put("r$n", r).put("sha$n", st.get(netId(n))?.sha256 ?: "").put("n$n", count(n)) }
            fun clean(ns: IntRange) = ns.forEach { n -> st.get(netId(n))?.let { j -> j.savedUri?.let { runCatching { shelf.remove(it) } }; st.cancel(j.id) } }
            when (mode) {
                "run" -> {
                    clean(1..8)
                    listOf("ok", "drop", "html", "redir-private", "redir-other", "norange", "etag").forEachIndexed { i, case ->
                        add(i + 1, case); report(i + 1, go(i + 1))
                    }
                    clean(1..7)
                    o.put("left", (1..7).sumOf { count(it) })
                }
                "kill" -> {
                    clean(1..8)
                    add(8, "slow")
                    Metrics.log("test-net", JSONObject().put("mode", "kill").put("ev", "start").put("pid", android.os.Process.myPid()))
                    o.put("r8", go(8) { b, _ -> Metrics.log("test-net", JSONObject().put("mode", "kill").put("ev", "progress").put("bytes", b)) })
                }
                else -> {
                    o.put("s8", st.get(netId(8))?.state?.code ?: "").put("have8", st.get(netId(8))?.let { st.partFile(it).length() } ?: -1)
                    report(8, go(8))
                    clean(1..8)
                    o.put("left", count(8))
                }
            }
            o.put("ok", true)
        }.onFailure { o.put("ok", false).put("error", it.toString().take(200)) }
        Metrics.log("test-net", o)
    }

    /** P3-5b：在確認畫面按了「下載」之後走哪條路（假下載，不連網） */
    private fun testButton(a: Activity) {
        val o = JSONObject()
        runCatching {
            Thread.sleep(2000)
            val st = DownloadStore.get(a)
            st.all().forEach { st.cancel(it.id) }
            fun id(n: Int) = "d" + n.toString().padStart(31, '0')
            /** 回 new（進了佇列而且開始）、old（登記給 GeckoView 下載）或 none */
            fun press(n: Int): String {
                val q = DownloadPolicy.Request(id(n), 0, "https://example.com/p", "https://example.com/v$n.mp4", "n$n.mp4", 4000L * CHUNK, "example.com")
                NativeBridge.confirmed(a, q, "test")
                repeat(50) {
                    if (NativeBridge.gate(a).match(q.url)?.id == q.id) return "old"
                    if (st.get(q.id)?.state.let { it == JobState.RUNNING || it == JobState.QUEUED }) return "new"
                    Thread.sleep(100)
                }
                return "none"
            }
            o.put("default", press(1))
            Downloads.setOld(a, true); o.put("setting", press(2)).put("settingJob", st.get(id(2)) != null); Downloads.setOld(a, false)
            Downloads.useOldOnce("other"); o.put("otherSite", press(3))
            Downloads.useOldOnce("test"); o.put("once", press(4)).put("after", press(5))
            (1..5).forEach { Downloads.cancel(a, id(it)) }
        }.onFailure { o.put("error", it.toString().take(200)) }
        Metrics.log("test-btn", o)
    }

    /** P5-1：假裝舊版 APK 留下了測試擴充（同一個 id）→ 用正式的清理函式移除，前後各列一次。等 3 秒：讓啟動時的清理先跑完 */
    private fun testOldExt(ctl: WebExtensionController) {
        val h = android.os.Handler(android.os.Looper.getMainLooper())
        fun look(ev: String, then: (List<WebExtension>) -> Unit = {}) {
            ctl.list().accept({ l ->
                Metrics.log("test-old-ext", JSONObject().put("ev", ev).put("n", l.orEmpty().count { it.id == "vh-probe@app" }).put("all", l.orEmpty().size))
                then(l.orEmpty())
            }, {})
        }
        h.postDelayed({
            ctl.ensureBuiltIn("resource://android/assets/vhtest/oldext/", "vh-probe@app").accept({
                look("before") { l -> BuiltIns.removeRetired(ctl, l); h.postDelayed({ look("after") }, 5000) }
            }, { err -> Metrics.log("test-old-ext", JSONObject().put("ev", "error").put("error", err.toString().take(200))) })
        }, 3000)
    }

    private fun listExtensions(ctl: WebExtensionController, at: Long = -1) {
        ctl.list().accept({ l ->
            val arr = JSONArray()
            l.orEmpty().forEach { e -> arr.put(JSONObject().put("id", e.id).put("enabled", e.metaData.enabled).put("builtIn", e.isBuiltIn).put("version", e.metaData.version)) }
            Metrics.log("test-ext-list", JSONObject().put("exts", arr).put("at", at))
        }, {})
    }
}
