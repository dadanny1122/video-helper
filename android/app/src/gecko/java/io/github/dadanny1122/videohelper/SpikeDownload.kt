package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.content.ContentValues
import android.net.TrafficStats
import android.os.Build
import android.os.Bundle
import android.os.Debug
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import org.json.JSONArray
import org.json.JSONObject
import org.mozilla.geckoview.WebExtension
import org.mozilla.geckoview.WebResponse
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executor

/**
 * P2-5-0 下載路徑驗證（測試專用，不合併；docs/mobile/07）
 * 問題：讓 GeckoView 自己發出下載（帶網站 Cookie），App 在 onExternalResponse 接住、邊收邊寫，這條路能不能用？
 * - 只在選單「P2-5-0 下載測試…」按下後的 60 秒內、而且網域對得上時才接手；其他下載照原本的 saveDownload（不改正式流程）
 * - 先記 status、Content-Length、Content-Type、網域（不記完整網址），才開始讀資料
 * - 邊讀邊寫進 Download/VideoHelper（IS_PENDING），同時算 SHA-256、看檔頭、量記憶體和網路流量
 * - T4：讀到一半主動關掉資料流 → 看網路有沒有停、半成品有沒有刪乾淨
 * P2 正式功能做好後整個拿掉（跟 Spike 一起）。
 */
object SpikeDownload {
    private data class Test(val id: String, val title: String, val method: String, val quality: String, val addRef: Boolean, val abortAt: Long)
    // 方案 1（2026-12-10 使用者決定）：只用 M1（點連結、保留瀏覽器自己送的完整 Referer），M2 放棄；
    // 擴充對這一個回應補 Content-Disposition: attachment。T3 不另外補 Referer，只記 M1 送出的 Referer（跟 T2 同一次）
    private val TESTS = listOf(
        Test("T1", "T1 XVideos 最小 MP4｜M1＋attachment", "M1", "smallest", false, 0),
        Test("T2T3", "T2／T3 Pornhub 240p｜M1＋attachment（記 Referer、記憶體）", "M1", "240", false, 0),
        Test("T4-XV", "T4 XVideos 最小 MP4｜收 4MB 後中斷", "M1", "smallest", false, 4L shl 20),
        Test("T4-PH", "T4 Pornhub 240p｜收 20MB 後中斷", "M1", "240", false, 20L shl 20),
    )
    private var pageUrlNow: () -> String = { "" }

    private class Armed(val test: Test, val host: String, val until: Long, val rec: JSONObject)
    @Volatile private var armed: Armed? = null
    @Volatile private var current: JSONObject? = null           // 這一次測試的紀錄（App 端＋擴充端觀察）
    private var currentTest: Test? = null
    private val results = mutableListOf<JSONObject>()
    private var port: WebExtension.Port? = null
    private var activity: Activity? = null
    private val main = Handler(Looper.getMainLooper())

    private fun now() = System.currentTimeMillis()
    private fun hostOf(u: String) = runCatching { java.net.URI(u).host ?: "" }.getOrDefault("")
    private fun header(r: WebResponse, name: String) = r.headers.entries.firstOrNull { it.key.equals(name, true) }?.value

    // ---------- 跟 vh-spike 的 background 長連線 ----------
    fun accept(p: WebExtension.Port): Boolean {
        val s = p.sender
        if (s.webExtension.id != Spike.ID || !s.webExtension.isBuiltIn || s.environmentType != WebExtension.MessageSender.ENV_TYPE_EXTENSION) return false
        port = p
        p.setDelegate(object : WebExtension.PortDelegate {
            override fun onPortMessage(message: Any, port: WebExtension.Port) {
                val m = message as? JSONObject ?: return
                main.post { onExt(m) }
            }
            override fun onDisconnect(port: WebExtension.Port) { if (this@SpikeDownload.port === port) this@SpikeDownload.port = null }
        })
        return true
    }

    private fun onExt(m: JSONObject) {
        val rec = current ?: return
        if (m.optString("test") != rec.optString("test")) return
        when (m.optString("type")) {
            "dl.armed" -> {
                val t = currentTest ?: return
                rec.put("armed", JSONObject(m.toString()).apply { remove("type"); remove("test") })
                armed = Armed(t, m.optString("host"), now() + 60_000, rec)
            }
            "dl.obs" -> rec.optJSONArray("ext")?.put(JSONObject(m.toString()).apply { remove("type"); remove("test"); put("ms", now() - rec.optLong("t0")) })
            "dl.clicked" -> rec.put("clicked", JSONObject().put("ok", m.optBoolean("ok")).put("error", m.optString("error")).put("ms", now() - rec.optLong("t0")))
            "dl.err" -> { rec.put("error", m.optString("error")); finish(rec, "擴充端錯誤") }
        }
    }

    // ---------- 開始一個測試 ----------
    fun choose(a: Activity, pageUrl: () -> String, toast: (String) -> Unit) {
        AlertDialog.Builder(a).setTitle("P2-5-0 下載測試（先打開影片頁）")
            .setItems(TESTS.map { it.title }.toTypedArray()) { _, i -> start(a, TESTS[i], pageUrl, toast) }
            .setNegativeButton("關閉", null).show()
    }

    private fun start(a: Activity, t: Test, pageUrl: () -> String, toast: (String) -> Unit) {
        if (current != null) { toast("上一個測試還在跑"); return }
        val p = port ?: run { toast("vh-spike 還沒連上（等幾秒再試）"); return }
        activity = a
        pageUrlNow = pageUrl
        val url = pageUrl()
        val rec = JSONObject().put("test", t.id).put("title", t.title).put("t0", now()).put("startedAt", stamp())
            .put("pageHost", hostOf(url)).put("ext", JSONArray()).put("abortAt", t.abortAt)
        current = rec; currentTest = t
        p.postMessage(JSONObject().put("type", "dl.go").put("test", t.id).put("method", t.method).put("quality", t.quality)
            .put("addRef", t.addRef).put("url", url.take(2048)))
        toast("開始 ${t.id}…")
        // 45 秒還沒有 onExternalResponse → 記成「沒觸發」，順便記分頁現在在哪（是不是被導去直接播影片）
        main.postDelayed({
            if (current === rec && !rec.has("external")) {
                val now = pageUrl()
                rec.put("pageAfter", JSONObject().put("host", hostOf(now)).put("isMp4", now.substringBefore('?').endsWith(".mp4")))
                finish(rec, "45 秒內 onExternalResponse 沒觸發")
            }
        }, 45_000)
    }

    /** MainActivity.saveDownload → Spike.onDownload → 這裡；只接手「正在測、網域對得上」的那一個 */
    fun onExternal(r: WebResponse, io: Executor): Boolean {
        val ar = armed ?: return false
        if (now() > ar.until || hostOf(r.uri) != ar.host) return false
        armed = null
        val rec = ar.rec
        // 讀資料之前先記（題目要求的順序）
        val before = JSONObject().put("ms", now() - rec.optLong("t0")).put("status", r.statusCode).put("host", hostOf(r.uri))
            .put("redirected", r.redirected).put("contentLength", header(r, "Content-Length") ?: JSONObject.NULL)
            .put("contentType", header(r, "Content-Type") ?: JSONObject.NULL)
            .put("contentDisposition", if (header(r, "Content-Disposition") != null) "yes" else "no")
            .put("hasBody", r.body != null).put("headerNames", r.headers.keys.joinToString(",").take(400))
        rec.put("external", before)
        val a = activity ?: run { finish(rec, "沒有 Activity"); return true }
        io.execute { receive(a, r, ar.test, rec) }
        return true
    }

    private fun receive(a: Activity, r: WebResponse, t: Test, rec: JSONObject) {
        val body = r.body
        if (body == null) { finish(rec, "沒有資料流"); return }
        val uid = android.os.Process.myUid()
        val rx0 = TrafficStats.getUidRxBytes(uid)
        val heap0 = Runtime.getRuntime().let { it.totalMemory() - it.freeMemory() }
        val pss0 = Debug.getPss()
        val maxPss = java.util.concurrent.atomic.AtomicLong(pss0)
        val maxHeap = java.util.concurrent.atomic.AtomicLong(heap0)
        val reading = java.util.concurrent.atomic.AtomicBoolean(true)
        val sampler = Thread {
            while (reading.get()) {
                runCatching {
                    maxPss.accumulateAndGet(Debug.getPss()) { x, y -> maxOf(x, y) }
                    maxHeap.accumulateAndGet(Runtime.getRuntime().let { it.totalMemory() - it.freeMemory() }) { x, y -> maxOf(x, y) }
                }
                runCatching { Thread.sleep(500) }
            }
        }.apply { isDaemon = true; start() }

        val name = "vh-spike-${t.id}-" + SimpleDateFormat("HHmmss", Locale.US).format(Date()) + ".mp4"
        val cr = a.contentResolver
        var uri: android.net.Uri? = null
        val md = MessageDigest.getInstance("SHA-256")
        val head = ByteArray(12); var headN = 0
        var n = 0L; var aborted = false; var err: String? = null
        val t0 = now()
        try {
            val cv = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, name)
                put(MediaStore.Downloads.RELATIVE_PATH, "Download/VideoHelper")
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv)!!
            cr.openOutputStream(uri)!!.use { out ->
                val buf = ByteArray(256 * 1024)
                while (true) {
                    val k = body.read(buf)
                    if (k < 0) break
                    out.write(buf, 0, k); md.update(buf, 0, k)
                    if (headN < head.size) { val c = minOf(k, head.size - headN); System.arraycopy(buf, 0, head, headN, c); headN += c }
                    n += k
                    if (t.abortAt > 0 && n >= t.abortAt) { aborted = true; break }
                }
            }
        } catch (e: Exception) { err = e.javaClass.simpleName + ": " + (e.message ?: "").take(160) }
        val readMs = now() - t0
        runCatching { body.close() }                     // T4：主動關掉資料流（其他情況：讀完了才關）
        val rx1 = TrafficStats.getUidRxBytes(uid)
        reading.set(false); runCatching { sampler.join(1000) }

        val out = JSONObject().put("name", name).put("bytes", n).put("readMs", readMs)
            .put("mbps", if (readMs > 0) String.format(Locale.US, "%.2f", n * 8.0 / readMs / 1000) else "?")
            .put("headHex", head.take(headN).joinToString("") { "%02x".format(it) })
            .put("ftyp", headN >= 8 && String(head, 4, 4, Charsets.ISO_8859_1) == "ftyp")
            .put("aborted", aborted).put("error", err ?: JSONObject.NULL)
            .put("pssKbStart", pss0).put("pssKbMax", maxPss.get()).put("heapKbStart", heap0 / 1024).put("heapKbMax", maxHeap.get() / 1024)
            .put("uidRxDuring", if (rx0 >= 0 && rx1 >= 0) rx1 - rx0 else -1)
        if (!aborted && err == null) {
            out.put("sha256", md.digest().joinToString("") { "%02x".format(it) })
            runCatching { cr.update(uri!!, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null) }
                .onFailure { out.put("publishError", it.toString().take(160)) }
            out.put("mediaUri", uri.toString())
            rec.put("result", out)
            finish(rec, "完成")
            return
        }
        // 中斷或失敗：刪掉半成品，再看 10 秒網路流量有沒有停下來、資料夾裡有沒有留下 IS_PENDING
        val deleted = uri?.let { u -> runCatching { cr.delete(u, null, null) }.getOrElse { -1 } } ?: 0
        out.put("deletedRows", deleted)
        val after = JSONArray()
        var prev = TrafficStats.getUidRxBytes(uid)
        repeat(10) {
            Thread.sleep(1000)
            val x = TrafficStats.getUidRxBytes(uid)
            after.put(if (x >= 0 && prev >= 0) x - prev else -1); prev = x
        }
        out.put("uidRxPerSecAfterClose", after)
        out.put("pendingLeft", pendingInFolder(a))
        rec.put("result", out)
        finish(rec, if (aborted) "已中斷（測試）" else "失敗")
    }

    /** Download/VideoHelper 裡還有幾個 IS_PENDING=1（只看得到自己 App 建的；Android 11 以上才查得到 pending） */
    private fun pendingInFolder(a: Activity): Any {
        if (Build.VERSION.SDK_INT < 30) return "Android 11 以下查不到"
        return runCatching {
            val args = Bundle().apply {
                putInt(MediaStore.QUERY_ARG_MATCH_PENDING, MediaStore.MATCH_INCLUDE)
                putString(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION, "${MediaStore.Downloads.IS_PENDING}=1 AND ${MediaStore.Downloads.RELATIVE_PATH} LIKE ?")
                putStringArray(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, arrayOf("Download/VideoHelper%"))
            }
            a.contentResolver.query(MediaStore.Downloads.EXTERNAL_CONTENT_URI, arrayOf(MediaStore.Downloads.DISPLAY_NAME), args, null)
                ?.use { c -> JSONArray().also { arr -> while (c.moveToNext()) arr.put(c.getString(0)) } } ?: JSONArray()
        }.getOrElse { "查詢失敗：${it.javaClass.simpleName}" }
    }

    private fun finish(rec: JSONObject, verdict: String) {
        main.post {
            if (current !== rec) return@post
            rec.put("verdict", verdict).put("totalMs", now() - rec.optLong("t0"))
            // 原本的分頁有沒有留在影片頁（沒有被導去直接播 MP4）
            if (!rec.has("pageAfter")) {
                val u = runCatching { pageUrlNow() }.getOrDefault("")
                rec.put("pageAfter", JSONObject().put("host", hostOf(u)).put("isMp4", u.substringBefore('?').endsWith(".mp4"))
                    .put("stayedOnVideoPage", hostOf(u) == rec.optString("pageHost") && !u.substringBefore('?').endsWith(".mp4")))
            }
            synchronized(this) { results += rec }
            current = null; currentTest = null; armed = null
            Metrics.log("dlspike", JSONObject(rec.toString()))
            activity?.let { a -> android.widget.Toast.makeText(a, "${rec.optString("test")}：$verdict", android.widget.Toast.LENGTH_LONG).show() }
        }
    }

    // ---------- 結果 ----------
    private fun stamp() = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(Date())

    @Synchronized fun summary(): String {
        if (results.isEmpty()) return "還沒有結果。先打開影片頁，選單 →「P2-5-0 下載測試…」。"
        val sb = StringBuilder("P2-5-0 下載路徑驗證（測試專用）\n")
        for (r in results) {
            sb.append("\n■ ${r.optString("test")}：${r.optString("verdict")}（${r.optLong("totalMs") / 1000.0} 秒）\n")
            r.optJSONObject("armed")?.let { sb.append("  HEAD：${it.opt("headStatus")}｜${it.opt("headLen")} bytes｜${it.opt("headType")}｜${it.opt("host")} ${it.opt("label")}\n") }
            r.optJSONObject("external")?.let { sb.append("  onExternalResponse：status ${it.opt("status")}｜長度 ${it.opt("contentLength")}｜類型 ${it.opt("contentType")}｜${it.opt("host")}\n") }
            r.optJSONObject("result")?.let {
                sb.append("  收到 ${it.optLong("bytes")} bytes｜${it.opt("mbps")} Mbps｜ftyp ${it.optBoolean("ftyp")}｜PSS 最大 ${it.opt("pssKbMax")} KB\n")
                if (it.has("sha256")) sb.append("  SHA-256 ${it.optString("sha256")}\n")
                if (it.optBoolean("aborted")) sb.append("  中斷後每秒流量 ${it.opt("uidRxPerSecAfterClose")}｜刪除 ${it.opt("deletedRows")} 筆｜剩下 pending ${it.opt("pendingLeft")}\n")
            }
            r.optJSONArray("ext")?.let { a -> for (i in 0 until a.length()) a.optJSONObject(i)?.let { o -> sb.append("  擴充看到：${o.optString("what")} ${o.opt("reqType")} ${o.opt("status") ?: ""} ${o.opt("referer") ?: ""} ${o.opt("len") ?: ""}\n") } }
            r.optJSONObject("pageAfter")?.let { sb.append("  分頁現在：${it.opt("host")}（是 MP4：${it.opt("isMp4")}，留在影片頁：${it.opt("stayedOnVideoPage")}）\n") }
            if (r.has("error")) sb.append("  錯誤：${r.optString("error")}\n")
        }
        return sb.toString()
    }

    @Synchronized private fun raw() = JSONArray(results.map { JSONObject(it.toString()) })

    fun show(a: Activity, io: Executor, toast: (String) -> Unit) {
        val text = summary()
        AlertDialog.Builder(a).setTitle("P2-5-0 結果").setMessage(text)
            .setPositiveButton("複製") { _, _ ->
                (a.getSystemService(Activity.CLIPBOARD_SERVICE) as android.content.ClipboardManager)
                    .setPrimaryClip(android.content.ClipData.newPlainText("vh-p2-5-0", text + "\n\n" + raw().toString()))
                toast("已複製")
            }
            .setNeutralButton("存檔") { _, _ ->
                val name = "p2-5-0-" + SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date()) + ".json"
                val body = JSONObject().put("summary", text).put("raw", raw()).toString(2)
                io.execute {
                    runCatching {
                        val cv = ContentValues().apply {
                            put(MediaStore.Downloads.DISPLAY_NAME, name)
                            put(MediaStore.Downloads.RELATIVE_PATH, "Download/VideoHelper")
                        }
                        val uri = a.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv)!!
                        a.contentResolver.openOutputStream(uri)!!.use { it.write(body.toByteArray()) }
                    }.onSuccess { a.runOnUiThread { toast("✅ 已存：下載/VideoHelper/$name") } }
                        .onFailure { a.runOnUiThread { toast("❌ 存檔失敗：${it.message}") } }
                }
            }
            .setNegativeButton("關閉", null).show()
    }
}
