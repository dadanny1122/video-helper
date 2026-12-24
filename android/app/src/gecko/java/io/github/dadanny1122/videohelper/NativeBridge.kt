package io.github.dadanny1122.videohelper

import android.app.Activity
import android.content.Context
import org.json.JSONObject
import org.mozilla.geckoview.GeckoResult
import org.mozilla.geckoview.WebExtension

/**
 * Android 原生端的守門員（docs/mobile/01 §7、03 §4）
 * 1. 只有登記在 BuiltIns 的內建擴充拿得到（setMessageDelegate 只設在它們身上；外部擴充、網頁都沒有 Native Messaging）
 *    而且要真的是內建（isBuiltIn）——同 id 的外部擴充不算
 * 2. 只收 background（ENV_TYPE_EXTENSION），內容腳本直接送一律拒絕
 * 3. 每個擴充各自的動作白名單＋參數檢查；其他全部拒絕並記錄（SecurityLog：200 筆、不記網址和檔名）
 * P2-5b：download.request 照 03 §4.2 檢查（DownloadPolicy＋UrlGuard）。
 * P2-5c：通過後跳原生確認畫面（DownloadConfirm）；按「下載」才在 DownloadGate 登記放行，存檔由 MainActivity 把關。
 * P3-5b：按「下載」後預設改由 App 自己在背景下載（Downloads）；Android 13 以下、使用者選舊方式時才走上面那條。
 *        PoC 的 download.start（自報 trusted、寫死網域）移除。
 */
object NativeBridge {
    const val APP = "videohelper"
    val log = SecurityLog()
    /** 舊方式存不了切片影片 → 腳本看到這個代碼就改在網頁裡下載（Android 13 以下、使用者選舊方式） */
    private const val HLS_OLD = "HLS_OLD"

    /** 網站清單：APK 內 assets/videohelper/config.json 的 xhr.sites（打包時從 nexus/net/sites.json 產生，跟擴充同一份） */
    @Volatile private var sites: UrlGuard.Sites? = null
    @Volatile private var policy: DownloadPolicy? = null
    @Volatile private var gate: DownloadGate? = null
    private fun load(a: Context) = synchronized(this) {
        if (sites == null) {
            val s = UrlGuard.Sites.fromJson(JSONObject(a.assets.open("videohelper/config.json").bufferedReader().use { it.readText() })
                .getJSONObject("xhr").getJSONArray("sites"))
            policy = DownloadPolicy(s); gate = DownloadGate(s); sites = s
        }
    }
    private fun policy(a: Activity): DownloadPolicy { load(a); return policy!! }
    /** 背景下載用（沒有畫面也能讀） */
    fun sites(c: Context): UrlGuard.Sites { load(c); return sites!! }
    fun gate(a: Activity): DownloadGate { load(a); return gate!! }
    /** 還沒載入就當沒有（網址列判斷用，不為了它去讀檔） */
    fun gateOrNull(): DownloadGate? = gate

    /** 使用者在確認畫面的決定、存檔結果 → background（P2-5d 轉給發出請求的分頁） */
    private fun tell(type: String, id: String, ok: Boolean, why: String = "", bytes: Long = -1) =
        VhPort.send(JSONObject().put("type", type).put("id", id).put("ok", ok).put("why", why).put("bytes", bytes))
    fun decided(id: String, ok: Boolean) = tell("download.decision", id, ok)
    fun saved(id: String, ok: Boolean, why: String, bytes: Long) = tell("download.done", id, ok, why, bytes)
    /** P3-5b 背景下載的結果：網頁上的面板直接顯示 text */
    fun finished(id: String, r: Downloader.Result?) = VhPort.send(JSONObject().put("type", "download.done").put("id", id)
        .put("ok", r?.state == JobState.DONE).put("why", r?.code ?: "").put("text", TransferText.page(r)))

    /** 使用者在原生確認畫面按了「下載」：走背景下載，或照舊交給 GeckoView（方案 C） */
    fun confirmed(a: Activity, q: DownloadPolicy.Request, site: String) {
        val background = Downloads.background(a, site, take = true, hls = q.hls)
        if (!background && q.hls) { saved(q.id, false, HLS_OLD, 0); return }      // 確認畫面開著時改了設定
        if (!background) { gate(a).approve(q); decided(q.id, true); return }
        VhPort.send(JSONObject().put("type", "download.native").put("id", q.id))
        Thread {
            val ok = runCatching { Downloads.add(a, q, site) }.getOrDefault(false)
            log.add(BuiltIns.VIDEO_HELPER.id, "download.background", ok, if (ok) "開始" else "沒辦法開始", q.host)
            if (ok) a.runOnUiThread { Downloads.askNotification(a) } else finished(q.id, null)
        }.start()
    }

    /** 原生確認畫面：下載到手機、取消，或（配對過電腦的話）交給電腦 */
    fun askDownload(a: Activity, q: DownloadPolicy.Request, site: String, background: Boolean) = a.runOnUiThread {
        val size = DownloadGate.sizeText(q.size).let { if (q.hls && q.size != null) "約 $it" else it }
        val pc = PcHome.paired(a)?.let {
            "送到電腦" to {
                log.add(BuiltIns.VIDEO_HELPER.id, "download.confirm", true, "使用者按送到電腦", q.host)
                decided(q.id, false)                          // 手機不下載：網頁上的面板顯示「已取消」，結果由 App 的提示說明
                val (title, height) = PcProto.titleOf(q.name)
                PcHome.send(a, q.pageUrl, q.url, height, title)
            }
        }
        DownloadConfirm.ask(a, "要下載這部影片嗎？", listOf(
            "網站：$site", "檔名：${q.name}", "大小：$size" + (if (q.hls) "（切片影片，下載完會合成 MP4）" else ""), "影片伺服器：${q.host}", "存到：下載/VideoHelper", "",
            if (background) DownloadConfirm.BACKGROUND_NOTE else DownloadConfirm.KEEP_NOTE,
        ), pc) { ok ->
            log.add(BuiltIns.VIDEO_HELPER.id, "download.confirm", ok, if (ok) "使用者按下載" else "使用者取消", q.host)
            if (ok) confirmed(a, q, site) else decided(q.id, false)
        }
    }

    fun progress(id: String, bytes: Long, total: Long) =
        VhPort.send(JSONObject().put("type", "download.progress").put("id", id).put("bytes", bytes).put("total", total))

    fun delegate(a: Activity) = object : WebExtension.MessageDelegate {
        override fun onConnect(port: WebExtension.Port) {
            val ok = VhPort.accept(port)
            log.add(port.sender.webExtension.id, "port", ok, if (ok) "長連線（腳本選單）" else "長連線不收")
            if (!ok) port.disconnect()
        }
        override fun onMessage(nativeApp: String, message: Any, sender: WebExtension.MessageSender): GeckoResult<Any>? {
            // 回覆一律用 JSON 文字：Pixel 實測直接回 JSONObject，擴充那邊收到「An unexpected error occurred」
            val ext = sender.webExtension.id
            val action = ((message as? JSONObject)?.optString("action") ?: "").take(40)
            return try {
                val r = check(a, nativeApp, message, sender)
                log.add(ext, action, r.ok, r.why, r.host)
                Metrics.log("bridge", JSONObject().put("ok", r.ok).put("action", action).put("why", r.why).put("env", sender.environmentType))
                GeckoResult.fromValue(r.reply.toString())
            } catch (e: Exception) {
                log.add(ext, action, false, "原生端出錯：${e.javaClass.simpleName}")
                GeckoResult.fromValue(JSONObject().put("ok", false).put("error", "native").toString())
            }
        }
    }

    private class R(val ok: Boolean, val why: String, val reply: JSONObject, val host: String = "")

    private fun check(a: Activity, app: String, message: Any, s: WebExtension.MessageSender): R {
        fun no(why: String, host: String = "") = R(false, why, JSONObject().put("ok", false).put("error", why), host)
        if (app != APP) return no("nativeApp 不對")
        val ext = BuiltIns.byId(s.webExtension.id) ?: return no("不是登記的內建擴充")
        if (!s.webExtension.isBuiltIn) return no("同 id 但不是內建擴充")
        if (s.environmentType != WebExtension.MessageSender.ENV_TYPE_EXTENSION) return no("不是 background（內容腳本不能直接叫原生）")
        val m = message as? JSONObject ?: return no("格式不是物件")
        val action = m.optString("action")
        if (action !in ext.actions) return no("這個擴充不能用這個動作")
        return when (action) {
            "clipboard.set" -> {
                // 只收純文字、16KB 以內、每分鐘 30 次（background 也有同樣限制；這裡再擋一次）
                val text = m.opt("text") as? String ?: return no("剪貼簿內容不是文字")
                if (text.length > 16384) return no("剪貼簿內容太長")
                if (!clipRate()) return no("剪貼簿太頻繁")
                a.runOnUiThread {
                    (a.getSystemService(Activity.CLIPBOARD_SERVICE) as android.content.ClipboardManager)
                        .setPrimaryClip(android.content.ClipData.newPlainText("Video Helper", text))
                }
                R(true, "clipboard.set ${text.length} 字", JSONObject().put("ok", true))   // 不記內容
            }
            "ext.ready" -> {
                VhReady.mark(m)
                R(true, "ext.ready", JSONObject().put("ok", true))
            }
            "download.request" -> {
                if (DownloadConfirm.busy) return no("BUSY")             // 一次只開一個確認畫面
                val r = policy(a).check(m)
                val q = r.req
                if (!r.ok || q == null) return no(r.code)
                // 原生確認畫面：使用者按「下載」才登記放行（60 秒內、只用一次）；結果用長連線告訴 background
                val site = sites?.siteOfPage(UrlGuard.hostOf(q.pageUrl))?.name ?: q.host
                val background = Downloads.background(a, site, take = false, hls = q.hls)
                if (q.hls && !background) return no(HLS_OLD, q.host)
                askDownload(a, q, site, background)
                R(true, "等確認", JSONObject().put("ok", true).put("pending", true).put("id", q.id), q.host)
            }
            else -> no("沒有實作的動作")
        }
    }

    private val clipTimes = ArrayDeque<Long>()
    @Synchronized private fun clipRate(): Boolean {
        val now = System.currentTimeMillis()
        while (clipTimes.isNotEmpty() && now - clipTimes.first() > 60_000) clipTimes.removeFirst()
        if (clipTimes.size >= 30) return false
        clipTimes.addLast(now)
        return true
    }

    /** App 自己的紀錄（不算接受／拒絕），例如腳本選單找不到的原因；網址會被換成 <網址> */
    fun note(text: String) = log.add("", "note", null, text)

    fun summary() = log.text()
}
