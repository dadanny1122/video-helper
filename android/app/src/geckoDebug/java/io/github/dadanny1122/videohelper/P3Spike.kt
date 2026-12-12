package io.github.dadanny1122.videohelper

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager
import android.media.MediaExtractor
import android.media.MediaFormat
import android.os.Build
import android.os.PersistableBundle
import android.os.PowerManager
import android.os.Process
import okhttp3.Dns
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.RandomAccessFile
import java.net.InetAddress
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * P3-0 驗證（docs/mobile/09 §4，只在 debug 版、不合併）：
 * ① App 自己下載（OkHttp、不帶 Cookie）在各網站能不能成功；Referer 三種送法比較
 * ② 前景下載＋Range 續傳＋完成驗證（ftyp／moov、MediaExtractor、SHA-256）
 * ③ UIDT（JobScheduler 使用者發起的資料傳輸）在 Pixel：關螢幕、滑掉 App、工作管理員停止、強制停止
 * ④ 通知權限被拒時 UIDT 能不能跑
 * 結果一行一筆寫在 App 私有資料夾 p3spike/results.jsonl（不含 Cookie；網址只記主機和路徑，不記查詢參數）。
 */
object P3Spike {
    @Volatile var last: DownloadPolicy.Request? = null
    @Volatile private var lastAt = 0L
    private const val JOB_ID = 3030
    private const val CH = "p3spike"
    private val cancelFg = AtomicBoolean(false)

    fun onRequest(q: DownloadPolicy.Request) { last = q; lastAt = System.currentTimeMillis() }

    private fun dir(c: Context) = File(c.filesDir, "p3spike").apply { mkdirs() }
    private fun part(c: Context, id: String) = File(dir(c), "$id.part")
    private fun safeUrl(u: String) = runCatching { java.net.URI(u).let { "${it.host}${it.path}" } }.getOrDefault("?")

    @Synchronized fun record(c: Context, kind: String, o: JSONObject) {
        o.put("kind", kind).put("t", System.currentTimeMillis()).put("pid", Process.myPid())
        File(dir(c), "results.jsonl").appendText(o.toString() + "\n")
        Metrics.log("p3spike-$kind", JSONObject(o.toString()))
    }

    private fun ua(): String = runCatching { org.mozilla.geckoview.GeckoSession.getDefaultUserAgent() }.getOrNull()
        ?: "Mozilla/5.0 (Android 17; Mobile; rv:146.0) Gecko/146.0 Firefox/146.0"

    /** 每次查 DNS 都記下來，標出不是公開 IP 的（P3-2 要擋的就是這種） */
    private fun client(dnsLog: JSONArray) = OkHttpClient.Builder()
        .followRedirects(false).followSslRedirects(false)
        .connectTimeout(20, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS)
        .dns(object : Dns {
            override fun lookup(hostname: String): List<InetAddress> {
                val r = Dns.SYSTEM.lookup(hostname)
                dnsLog.put(JSONObject().put("host", hostname).put("ips", JSONArray(r.map { it.hostAddress }))
                    .put("allPublic", r.all { UrlGuard.ipIsPublic(it.hostAddress ?: "") })))
                return r
            }
        }).build()

    /** 自己處理轉址（最多 5 次），每一跳記狀態碼和主機 */
    private fun fetch(cl: OkHttpClient, url: String, headers: Map<String, String>, hops: JSONArray): Response {
        var u = url
        repeat(6) {
            val rb = Request.Builder().url(u).header("User-Agent", ua())
            headers.forEach { (k, v) -> rb.header(k, v) }
            val r = cl.newCall(rb.build()).execute()
            hops.put(JSONObject().put("status", r.code).put("host", r.request.url.host))
            val loc = r.header("Location")
            if (r.code in 300..399 && loc != null) { r.close(); u = r.request.url.resolve(loc)?.toString() ?: return r } else return r
        }
        error("too many redirects")
    }

    private fun origin(page: String) = runCatching { java.net.URI(page).let { "${it.scheme}://${it.host}/" } }.getOrDefault("")

    /** ① 探測：Range 0-1023，三種 Referer，都不帶 Cookie */
    fun probe(c: Context, q: DownloadPolicy.Request): JSONObject {
        val out = JSONObject().put("site", UrlGuard.hostOf(q.pageUrl)).put("media", safeUrl(q.url)).put("ageSec", (System.currentTimeMillis() - lastAt) / 1000)
        val variants = linkedMapOf("A referer=origin" to origin(q.pageUrl), "B referer=fullpage" to q.pageUrl, "C no-referer" to "")
        val arr = JSONArray()
        for ((name, ref) in variants) {
            val dns = JSONArray(); val hops = JSONArray()
            val o = JSONObject().put("variant", name)
            try {
                val h = mutableMapOf("Range" to "bytes=0-1023")
                if (ref.isNotEmpty()) h["Referer"] = ref
                fetch(client(dns), q.url, h, hops).use { r ->
                    val b = r.body?.bytes() ?: ByteArray(0)
                    o.put("status", r.code).put("type", r.header("Content-Type") ?: "").put("contentRange", r.header("Content-Range") ?: "")
                        .put("len", r.header("Content-Length") ?: "").put("acceptRanges", r.header("Accept-Ranges") ?: "")
                        .put("etag", r.header("ETag") != null).put("bytes", b.size)
                        .put("ftyp", b.size >= 8 && String(b, 4, 4, Charsets.ISO_8859_1) == "ftyp")
                        .put("ok", (r.code == 206 || r.code == 200) && (r.header("Content-Type")?.startsWith("video/") == true || (b.size >= 8 && String(b, 4, 4, Charsets.ISO_8859_1) == "ftyp")))
                }
            } catch (e: Exception) { o.put("ok", false).put("error", "${e.javaClass.simpleName}: ${e.message}".take(200)) }
            arr.put(o.put("hops", hops).put("dns", dns))
        }
        out.put("variants", arr)
        record(c, "probe", out)
        return out
    }

    /** ②③ 共用：下載到 .part；已有 .part 就用 Range 續傳；testResumeAt > 0 時收到那麼多就先斷開，再續傳一次 */
    fun download(c: Context, q: DownloadPolicy.Request, cancelled: AtomicBoolean, testResumeAt: Long = 0, onProgress: (Long, Long) -> Unit = { _, _ -> }): JSONObject {
        val f = part(c, q.id)
        val o = JSONObject().put("site", UrlGuard.hostOf(q.pageUrl)).put("media", safeUrl(q.url)).put("startAt", f.length())
        val t0 = System.currentTimeMillis()
        var total = -1L
        var validator: String? = null
        val rounds = JSONArray()
        try {
            var round = 0
            while (round < 4) {
                round++
                val have = f.length()
                val dns = JSONArray(); val hops = JSONArray()
                val h = mutableMapOf("Referer" to origin(q.pageUrl))
                if (have > 0) { h["Range"] = "bytes=$have-"; validator?.let { h["If-Range"] = it } }
                val ro = JSONObject().put("round", round).put("from", have)
                fetch(client(dns), q.url, h, hops).use { r ->
                    ro.put("status", r.code).put("hops", hops).put("dns", dns)
                    if (validator == null) validator = r.header("ETag") ?: r.header("Last-Modified")
                    val cr = r.header("Content-Range")
                    if (cr != null) total = cr.substringAfter('/').toLongOrNull() ?: total
                    else if (r.code == 200) total = r.body?.contentLength() ?: -1
                    val append = r.code == 206 && have > 0
                    if (r.code == 200 && have > 0) ro.put("restarted", true)                    // 伺服器不接受續傳：從頭
                    if (r.code !in listOf(200, 206)) { ro.put("error", "HTTP ${r.code}"); rounds.put(ro); o.put("rounds", rounds); o.put("ok", false); record(c, "download", o); return o }
                    RandomAccessFile(f, "rw").use { raf ->
                        if (!append) raf.setLength(0)
                        raf.seek(raf.length())
                        val input = r.body!!.byteStream()
                        val buf = ByteArray(256 * 1024)
                        var lastP = 0L
                        while (true) {
                            if (cancelled.get()) { ro.put("cancelled", true); rounds.put(ro); o.put("rounds", rounds).put("ok", false).put("bytes", f.length()); record(c, "download", o); return o }
                            val k = input.read(buf); if (k < 0) break
                            raf.write(buf, 0, k)
                            val now = System.currentTimeMillis()
                            if (now - lastP > 1000) { lastP = now; onProgress(raf.length(), total) }
                            if (testResumeAt > 0 && round == 1 && raf.length() >= testResumeAt) { ro.put("cutAt", raf.length()); break }
                        }
                    }
                }
                rounds.put(ro)
                if (total > 0 && f.length() >= total) break
                if (total <= 0 && !(testResumeAt > 0 && round == 1)) break
            }
            o.put("rounds", rounds).put("bytes", f.length()).put("total", total).put("ms", System.currentTimeMillis() - t0)
            o.put("verify", verify(f, total))
            o.put("ok", o.getJSONObject("verify").optBoolean("ok"))
        } catch (e: Exception) {
            o.put("rounds", rounds).put("ok", false).put("bytes", f.length()).put("error", "${e.javaClass.simpleName}: ${e.message}".take(200))
        }
        record(c, "download", o)
        return o
    }

    /** 完成驗證：大小、ftyp、moov、MediaExtractor（影像軌、時長）、SHA-256；驗完刪掉 .part（只是實驗） */
    private fun verify(f: File, total: Long): JSONObject {
        val v = JSONObject().put("size", f.length()).put("sizeMatches", total <= 0 || f.length() == total)
        val md = MessageDigest.getInstance("SHA-256")
        var head = ByteArray(0)
        var moov = false
        val tail = ByteArray(3)
        f.inputStream().use { s ->
            val buf = ByteArray(1 shl 20)
            var prev = ByteArray(0)
            while (true) {
                val k = s.read(buf); if (k < 0) break
                md.update(buf, 0, k)
                if (head.isEmpty()) head = buf.copyOf(minOf(k, 16))
                if (!moov) {
                    val chunk = prev + buf.copyOf(k)
                    if (String(chunk, Charsets.ISO_8859_1).contains("moov")) moov = true
                    prev = buf.copyOfRange(maxOf(0, k - 3), k)
                }
            }
        }
        v.put("ftyp", head.size >= 8 && String(head, 4, 4, Charsets.ISO_8859_1) == "ftyp").put("moov", moov)
        v.put("sha256", md.digest().joinToString("") { "%02x".format(it) })
        runCatching {
            val ex = MediaExtractor(); ex.setDataSource(f.absolutePath)
            var video = false; var dur = 0L
            val mimes = JSONArray()
            for (i in 0 until ex.trackCount) {
                val fm = ex.getTrackFormat(i); val mime = fm.getString(MediaFormat.KEY_MIME) ?: ""
                mimes.put(mime); if (mime.startsWith("video/")) video = true
                if (fm.containsKey(MediaFormat.KEY_DURATION)) dur = maxOf(dur, fm.getLong(MediaFormat.KEY_DURATION))
            }
            ex.release()
            v.put("tracks", mimes).put("hasVideo", video).put("durationSec", dur / 1_000_000.0)
        }.onFailure { v.put("extractorError", it.toString().take(200)) }
        v.put("ok", v.optBoolean("sizeMatches") && v.optBoolean("ftyp") && v.optBoolean("moov") && v.optBoolean("hasVideo") && v.optDouble("durationSec", 0.0) > 0)
        f.delete()
        return v
    }

    // ---------- ③ UIDT ----------
    fun channel(c: Context) {
        c.getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CH, "P3-0 背景下載（驗證）", NotificationManager.IMPORTANCE_LOW))
    }

    fun notif(c: Context, text: String, done: Long = 0, total: Long = 0): Notification {
        channel(c)
        val b = Notification.Builder(c, CH).setSmallIcon(android.R.drawable.stat_sys_download)
            .setContentTitle("P3-0 背景下載（驗證）").setContentText(text).setOngoing(true)
        if (total > 0) b.setProgress(1000, (done * 1000 / total).toInt(), false)
        return b.build()
    }

    fun schedule(a: Activity, q: DownloadPolicy.Request): String {
        if (Build.VERSION.SDK_INT < 34) return "要 Android 14 以上"
        val extras = PersistableBundle().apply {
            putString("id", q.id); putString("pageUrl", q.pageUrl); putString("url", q.url); putString("name", q.name)
            putString("host", q.host); putLong("size", q.size ?: -1); putLong("tabId", q.tabId)
        }
        val info = JobInfo.Builder(JOB_ID, ComponentName(a, P3SpikeJob::class.java))
            .setUserInitiated(true)
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
            .setEstimatedNetworkBytes(q.size ?: 50_000_000L, 0)
            .setExtras(extras).build()
        val r = a.getSystemService(JobScheduler::class.java).schedule(info)
        record(a, "uidt-schedule", JSONObject().put("result", r).put("notifGranted", notifGranted(a)).put("site", UrlGuard.hostOf(q.pageUrl)))
        return if (r == JobScheduler.RESULT_SUCCESS) "已排程（背景下載開始）" else "排程失敗：$r"
    }

    fun cancelJob(c: Context) { c.getSystemService(JobScheduler::class.java).cancel(JOB_ID); record(c, "uidt-cancel-by-app", JSONObject()) }

    fun notifGranted(c: Context) = Build.VERSION.SDK_INT < 33 || c.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    fun fromExtras(e: PersistableBundle) = DownloadPolicy.Request(e.getString("id") ?: "x", e.getLong("tabId"), e.getString("pageUrl") ?: "",
        e.getString("url") ?: "", e.getString("name") ?: "", e.getLong("size").takeIf { it > 0 }, e.getString("host") ?: "")

    fun state(c: Context) = JSONObject()
        .put("screenOn", c.getSystemService(PowerManager::class.java).isInteractive)
        .put("notifGranted", notifGranted(c))

    // ---------- 選單 ----------
    fun menu(a: Activity) {
        val q = last
        val head = if (q == null) "還沒有下載請求（先在影片頁按 ⬇ 選畫質，確認畫面可以按取消）"
            else "最近的請求：${UrlGuard.hostOf(q.pageUrl)}｜${q.name.take(30)}｜${(System.currentTimeMillis() - lastAt) / 1000} 秒前"
        val items = arrayOf(head, "① 探測（不帶 Cookie，三種 Referer）", "② App 前景下載（含續傳測試）", "② 停止前景下載",
            "③ 背景下載（UIDT）開始", "③ 背景下載：由 App 取消", "④ 通知權限：${if (notifGranted(a)) "已允許" else "未允許"}（點這裡要求）",
            "結果：看並複製 JSON", "清除結果和暫存檔")
        AlertDialog.Builder(a).setTitle("P3-0 驗證（debug）").setItems(items) { _, i ->
            fun need(f: (DownloadPolicy.Request) -> Unit) { val r = last; if (r == null) toast(a, "先在影片頁按 ⬇ 選畫質") else f(r) }
            when (i) {
                1 -> need { r -> Thread { val o = probe(a, r); a.runOnUiThread { show(a, "探測結果", o.toString(1)) } }.start() }
                2 -> need { r -> cancelFg.set(false); toast(a, "前景下載開始（先收 2 MB 斷開，再續傳）")
                    Thread { val o = download(a, r, cancelFg, testResumeAt = 2L shl 20); a.runOnUiThread { show(a, "前景下載結果", o.toString(1)) } }.start() }
                3 -> { cancelFg.set(true); toast(a, "已要求停止") }
                4 -> need { r -> toast(a, schedule(a, r)) }
                5 -> { cancelJob(a); toast(a, "已取消背景工作") }
                6 -> if (Build.VERSION.SDK_INT >= 33) a.requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 33)
                7 -> { val t = File(dir(a), "results.jsonl").takeIf { it.exists() }?.readText() ?: "(沒有結果)"
                    a.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("p3spike", t))
                    show(a, "結果（已複製，${t.lines().count { it.isNotBlank() }} 筆）", t.takeLast(6000)) }
                8 -> { dir(a).listFiles()?.forEach { it.delete() }; toast(a, "已清除") }
            }
        }.setNegativeButton("關閉", null).show()
    }

    private fun show(a: Activity, title: String, text: String) =
        AlertDialog.Builder(a).setTitle(title).setMessage(text.take(8000)).setPositiveButton("關閉", null).show()

    private fun toast(a: Activity, s: String) = a.runOnUiThread { android.widget.Toast.makeText(a, s, android.widget.Toast.LENGTH_LONG).show() }
}

/** ③ UIDT 工作：下載最近的請求；記開始、每 30 秒進度、停止原因、完成 */
class P3SpikeJob : JobService() {
    @Volatile private var cancelled = AtomicBoolean(false)

    override fun onStartJob(p: JobParameters): Boolean {
        val q = P3Spike.fromExtras(p.extras)
        if (Build.VERSION.SDK_INT >= 34) setNotification(p, 3031, P3Spike.notif(this, "開始下載…"), JOB_END_NOTIFICATION_POLICY_REMOVE)
        P3Spike.record(this, "uidt-start", P3Spike.state(this).put("site", UrlGuard.hostOf(q.pageUrl)).put("userInitiated", Build.VERSION.SDK_INT >= 34 && p.isUserInitiatedJob))
        cancelled = AtomicBoolean(false)
        Thread {
            var lastLog = 0L
            val o = P3Spike.download(this, q, cancelled) { done, total ->
                val now = System.currentTimeMillis()
                if (Build.VERSION.SDK_INT >= 34) runCatching {
                    setNotification(p, 3031, P3Spike.notif(this, "${done / 1_048_576} / ${if (total > 0) total / 1_048_576 else "?"} MB", done, total), JOB_END_NOTIFICATION_POLICY_REMOVE)
                }
                if (now - lastLog > 30_000) { lastLog = now; P3Spike.record(this, "uidt-progress", P3Spike.state(this).put("bytes", done).put("total", total)) }
            }
            P3Spike.record(this, "uidt-end", P3Spike.state(this).put("ok", o.optBoolean("ok")).put("cancelled", cancelled.get()))
            if (!cancelled.get()) jobFinished(p, false)
        }.start()
        return true
    }

    override fun onStopJob(p: JobParameters): Boolean {
        cancelled.set(true)
        val reason = if (Build.VERSION.SDK_INT >= 31) p.stopReason else -1
        P3Spike.record(this, "uidt-stop", P3Spike.state(this).put("stopReason", reason))
        return true          // 要系統重排：測「被停掉後會不會自己接著下載」
    }
}
