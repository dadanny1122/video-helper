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
        if (a.intent?.getStringExtra("vh.test.btn") != null) {
            a.getSharedPreferences(BG, Context.MODE_PRIVATE).edit().putBoolean("fake", true).commit()
            Thread { testButton(a) }.start()
        }
        a.intent?.getStringExtra("vh.test.save")?.let { mode -> Thread { testSave(a, mode) }.start() }
        a.intent?.getStringExtra("vh.test.hls")?.let { which -> Thread { testHls(a, which) }.start() }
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

    // ---------- P4-0 驗證（spike，不合併）：Android 內建的 MediaExtractor＋MediaMuxer 能不能把切片合成 MP4 ----------
    /**
     * vh.test.hls=編號：讀 hls/<編號>/manifest.json（電腦上 spike/p4-0/hls_probe.py 抓的樣本，adb push 進來），
     * 每個軌道的片段接成一條（TS 直接接；fMP4 是開頭＋各段），用 MediaExtractor 讀、MediaMuxer 合成一個 MP4，
     * 時間以最早的一個樣本為 0。合成後再讀一次：軌道、時長、跳到中間、MP4 結構；存到「下載/VideoHelper」給人看能不能播、能不能拖。
     */
    private fun testHls(a: Activity, which: String) {
        val o = JSONObject().put("which", which)
        val t0 = System.currentTimeMillis()
        runCatching {
            val c = a.applicationContext
            val dir = listOfNotNull(c.getExternalFilesDir(null), c.filesDir).map { java.io.File(it, "hls/$which") }.first { java.io.File(it, "manifest.json").exists() }
            val man = JSONObject(java.io.File(dir, "manifest.json").readText())
            o.put("site", man.optString("site"))
            fun list(t: String) = man.optJSONArray(t)?.let { arr -> (0 until arr.length()).map { arr.getJSONObject(it) } } ?: emptyList()
            val tmp = java.io.File(c.cacheDir, "hls-$which").apply { deleteRecursively(); mkdirs() }

            // 每一段單獨讀不讀得懂（TS 可以單獨讀；fMP4 要接上開頭）
            val per = org.json.JSONArray()
            val init = list("video").firstOrNull { it.optBoolean("init") }?.let { java.io.File(dir, it.getString("file")).readBytes() }
            list("video").filter { !it.optBoolean("init") }.take(2).forEach { s ->
                val f = java.io.File(tmp, "one-" + s.getString("file")).apply { writeBytes((init ?: ByteArray(0)) + java.io.File(dir, s.getString("file")).readBytes()) }
                per.put(runCatching { tracks(f).toString() }.getOrElse { "ERR ${it.javaClass.simpleName}: ${it.message?.take(80)}" })
            }
            o.put("perSegment", per)

            // 一個軌道的片段接成一個檔
            fun joined(t: String): java.io.File? {
                val files = list(t)
                if (files.isEmpty()) return null
                val ext = if (files.any { it.optString("kind") == "ts" }) "ts" else if (files.any { it.optString("kind") == "adts" }) "aac" else "mp4"
                val out = java.io.File(tmp, "$t-all.$ext")
                out.outputStream().use { os -> files.forEach { f -> java.io.File(dir, f.getString("file")).inputStream().use { it.copyTo(os) } } }
                return out
            }
            val sources = listOfNotNull(joined("video"), joined("audio"))
            val expectUs = (list("video").sumOf { it.optDouble("dur", 0.0) } * 1_000_000).toLong()
            o.put("sources", org.json.JSONArray(sources.map { s -> JSONObject().put("file", s.name).put("tracks", runCatching { tracks(s) }.getOrElse { org.json.JSONArray().put("ERR ${it.javaClass.simpleName}: ${it.message?.take(80)}") }) }))

            // 合成
            val outFile = java.io.File(tmp, "out.mp4")
            val mux = android.media.MediaMuxer(outFile.path, android.media.MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
            val exs = sources.map { android.media.MediaExtractor().apply { setDataSource(it.path) } }
            val map = HashMap<Pair<Int, Int>, Int>()
            val aacTracks = HashSet<Int>()
            var csdMade = false
            var bufSize = 4 shl 20
            exs.forEachIndexed { e, x ->
                for (i in 0 until x.trackCount) {
                    val fmt = x.getTrackFormat(i)
                    val mime = fmt.getString(android.media.MediaFormat.KEY_MIME).orEmpty()
                    if (!mime.startsWith("video/") && !mime.startsWith("audio/")) continue
                    if (map.values.isNotEmpty() && map.keys.any { (pe, pi) -> exs[pe].getTrackFormat(pi).getString(android.media.MediaFormat.KEY_MIME)?.substringBefore('/') == mime.substringBefore('/') }) continue   // 每種只要一軌
                    x.selectTrack(i)
                    if (mime == "audio/mp4a-latm" && !fmt.containsKey("csd-0")) adtsCsd(sources[e], i)?.let { fmt.setByteBuffer("csd-0", it); csdMade = true }
                    if (fmt.containsKey(android.media.MediaFormat.KEY_MAX_INPUT_SIZE)) bufSize = maxOf(bufSize, fmt.getInteger(android.media.MediaFormat.KEY_MAX_INPUT_SIZE))
                    map[e to i] = mux.addTrack(fmt)
                    if (mime == "audio/mp4a-latm") aacTracks += map.getValue(e to i)
                }
            }
            o.put("muxTracks", map.size).put("csdMade", csdMade)
            var adts = 0          // 拆出來的 AAC 片段數
            var adtsBad = 0       // 有 ADTS 標頭但拆不乾淨的包數（應該是 0）
            var lastAudio = -1L
            mux.start()
            val buf = java.nio.ByteBuffer.allocateDirect(bufSize)
            val info = android.media.MediaCodec.BufferInfo()
            val base = exs.filter { it.sampleTrackIndex >= 0 }.minOf { it.sampleTime }
            var samples = 0
            var negative = 0
            while (true) {
                // 兩個來源（影像、聲音）照時間交錯寫
                val x = exs.withIndex().filter { it.value.sampleTrackIndex >= 0 }.minByOrNull { it.value.sampleTime } ?: break
                val ex = x.value
                val track = map[x.index to ex.sampleTrackIndex] ?: run { ex.advance(); continue }
                val n = ex.readSampleData(buf, 0)
                if (n < 0) break
                var pts = ex.sampleTime - base
                if (pts < 0) { negative++; pts = 0 }
                val flags = if (ex.sampleFlags and android.media.MediaExtractor.SAMPLE_FLAG_SYNC != 0) android.media.MediaCodec.BUFFER_FLAG_KEY_FRAME else 0
                // 第 2 輪實測：TS 拿出來的一包聲音有約 10 個 AAC 片段，只拿掉第一個標頭 → 聲音像倍速。拆成一格一個片段，時間各加 1024/取樣率
                val split = if (track in aacTracks) HlsSpike.splitAdts(buf, n) else null
                if (split != null) {
                    if (!split.ok) adtsBad++
                    split.frames.forEachIndexed { k, f ->
                        val at = maxOf(pts + k * 1024L * 1_000_000 / split.rate, lastAudio + 1)
                        info.set(f.off, f.len, at, flags)
                        mux.writeSampleData(track, buf, info)
                        lastAudio = at
                        samples++; adts++
                    }
                    ex.advance()
                    continue
                }
                info.set(0, n, pts, flags)
                mux.writeSampleData(track, buf, info)
                samples++
                ex.advance()
            }
            mux.stop(); mux.release(); exs.forEach { it.release() }
            o.put("aacFrames", adts).put("adtsBad", adtsBad)
            o.put("samples", samples).put("negativePts", negative).put("baseUs", base).put("muxMs", System.currentTimeMillis() - t0)

            // 合成後檢查
            o.put("out", tracks(outFile)).put("outBytes", outFile.length()).put("mp4check", Mp4Check.problem(outFile) ?: "ok")
            val ox = android.media.MediaExtractor().apply { setDataSource(outFile.path) }
            val durUs = (0 until ox.trackCount).maxOf { ox.getTrackFormat(it).let { f -> if (f.containsKey(android.media.MediaFormat.KEY_DURATION)) f.getLong(android.media.MediaFormat.KEY_DURATION) else 0L } }
            (0 until ox.trackCount).forEach { ox.selectTrack(it) }
            ox.seekTo(durUs / 2, android.media.MediaExtractor.SEEK_TO_PREVIOUS_SYNC)
            val at = ox.sampleTime
            ox.release()
            o.put("durUs", durUs).put("expectUs", expectUs).put("diffMs", (durUs - expectUs) / 1000).put("seekHalfUs", at)
                .put("seekOk", at in 0..durUs)
            val probe = MediaShelf.probe(outFile)
            o.put("probe", "${probe.width}x${probe.height} ${probe.durationUs / 1000} ms video=${probe.video}")

            // 存到「下載」給人看
            val shelf = MediaShelf(c)
            val uri = shelf.create("vhhls_$which.mp4")
            shelf.open(uri).use { os -> outFile.inputStream().use { it.copyTo(os) } }
            shelf.publish(uri); shelf.done(uri)
            o.put("saved", true)
            // 有 B 畫格：再存一份改過解碼時間的（檔名多一個 f），兩個給人比較拖時間軸
            val fix = HlsSpike.evenDecodeTimes(outFile)
            o.put("dtsFix", fix ?: "no-bframes")
            if (fix?.startsWith("ok") == true) {
                o.put("fixedOut", tracks(outFile)).put("fixedCheck", Mp4Check.problem(outFile) ?: "ok")
                val uri2 = shelf.create("vhhls_${which}f.mp4")
                shelf.open(uri2).use { os -> outFile.inputStream().use { it.copyTo(os) } }
                shelf.publish(uri2); shelf.done(uri2)
                o.put("savedFixed", true)
            }
            tmp.deleteRecursively()
            o.put("ok", true)
        }.onFailure { o.put("ok", false).put("error", "${it.javaClass.simpleName}: ${it.message?.take(200)}") }
        o.put("ms", System.currentTimeMillis() - t0)
        Metrics.log("test-hls", o)
    }

    /** 軌道沒有 csd-0 時，從第一格的 ADTS 標頭做出 AudioSpecificConfig（2 bytes） */
    private fun adtsCsd(f: java.io.File, track: Int): java.nio.ByteBuffer? {
        val x = android.media.MediaExtractor()
        try {
            x.setDataSource(f.path); x.selectTrack(track)
            val b = java.nio.ByteBuffer.allocate(1 shl 16)
            if (x.readSampleData(b, 0) < 7) return null
            val h = ByteArray(4).also { b.get(it) }
            if (h[0].toInt() and 0xFF != 0xFF || h[1].toInt() and 0xF0 != 0xF0) return null
            val obj = (h[2].toInt() shr 6 and 3) + 1
            val sr = h[2].toInt() shr 2 and 0xF
            val ch = (h[2].toInt() and 1 shl 2) or (h[3].toInt() shr 6 and 3)
            val v = (obj shl 11) or (sr shl 7) or (ch shl 3)
            return java.nio.ByteBuffer.wrap(byteArrayOf((v shr 8).toByte(), v.toByte()))
        } finally { x.release() }
    }

    /** 一個檔裡的軌道：類型、大小、取樣率、時長、第一個樣本的時間 */
    private fun tracks(f: java.io.File): org.json.JSONArray {
        val x = android.media.MediaExtractor()
        try {
            x.setDataSource(f.path)
            val arr = org.json.JSONArray()
            for (i in 0 until x.trackCount) {
                val m = x.getTrackFormat(i)
                fun has(k: String) = m.containsKey(k)
                x.selectTrack(i)
                arr.put(JSONObject().put("mime", m.getString(android.media.MediaFormat.KEY_MIME))
                    .put("size", if (has(android.media.MediaFormat.KEY_WIDTH)) "${m.getInteger(android.media.MediaFormat.KEY_WIDTH)}x${m.getInteger(android.media.MediaFormat.KEY_HEIGHT)}" else "")
                    .put("rate", if (has(android.media.MediaFormat.KEY_SAMPLE_RATE)) m.getInteger(android.media.MediaFormat.KEY_SAMPLE_RATE) else 0)
                    .put("ch", if (has(android.media.MediaFormat.KEY_CHANNEL_COUNT)) m.getInteger(android.media.MediaFormat.KEY_CHANNEL_COUNT) else 0)
                    .put("durMs", if (has(android.media.MediaFormat.KEY_DURATION)) m.getLong(android.media.MediaFormat.KEY_DURATION) / 1000 else -1)
                    .put("csd", has("csd-0")))
            }
            for (i in 0 until x.trackCount) {
                x.seekTo(0, android.media.MediaExtractor.SEEK_TO_PREVIOUS_SYNC)
            }
            arr.put(JSONObject().put("firstUs", x.sampleTime))
            return arr
        } finally { x.release() }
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

    private fun listExtensions(ctl: WebExtensionController, at: Long = -1) {
        ctl.list().accept({ l ->
            val arr = JSONArray()
            l.orEmpty().forEach { e -> arr.put(JSONObject().put("id", e.id).put("enabled", e.metaData.enabled).put("builtIn", e.isBuiltIn).put("version", e.metaData.version)) }
            Metrics.log("test-ext-list", JSONObject().put("exts", arr).put("at", at))
        }, {})
    }
}
