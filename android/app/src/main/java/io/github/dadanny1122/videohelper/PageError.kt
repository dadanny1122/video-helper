package io.github.dadanny1122.videohelper

/**
 * 網頁打不開時的說明頁（P6-2）。以前沒有處理，畫面只有一片空白。
 * 憑證有問題、沒有加密的網站：只說明，不提供「還是要進去」。頁面沒有程式碼，不連任何網站。
 */
object PageError {
    enum class Why(val title: String, val body: String) {
        HTTPS_ONLY("這個網站沒有加密連線", "它只有 http，同一個網路上的人看得到、也改得了你看的內容，所以先擋下來。"),
        CERT("這個網站的安全憑證有問題", "可能是網站設定錯了，也可能有人在中間偷看。請不要在這裡輸入任何資料。\n用公用 Wi-Fi 的話，換成行動網路再試一次。"),
        HARMFUL("這個網站被列為危險網站", "它在 Google 安全瀏覽的清單裡（釣魚、惡意程式），已經擋下來。"),
        HOST("找不到這個網站", "網址可能打錯了，或網站已經關閉。手機的「私人 DNS」、擋廣告 App 也可能把它擋掉。"),
        OFFLINE("手機沒有網路", "連上網路後，再試一次。"),
        TIMEOUT("網站太久沒有回應", "網站可能太忙，或網路不穩。等一下再試一次。"),
        NETWORK("連線中斷", "網路不穩，或網站拒絕連線。等一下再試一次。"),
        CRASH("這個網頁一直當掉", "短時間內當掉好幾次，先停下來，免得一直重來。"),
        OTHER("這個網頁打不開", "等一下再試一次；還是不行，請把錯誤代碼告訴作者。"),
    }

    /** 手機根本沒連上網路時，瀏覽器回報的可能是「連線中斷」「找不到網站」：直接說沒有網路，才知道要做什麼 */
    fun refine(why: Why, connected: Boolean): Why =
        if (!connected && (why == Why.NETWORK || why == Why.HOST || why == Why.TIMEOUT)) Why.OFFLINE else why

    fun esc(s: String) = buildString {
        s.forEach { append(when (it) { '&' -> "&amp;"; '<' -> "&lt;"; '>' -> "&gt;"; '"' -> "&quot;"; '\'' -> "&#39;"; else -> it }) }
    }

    /** 只顯示網站名稱；完整網址只放在「再試一次」的連結裡 */
    fun host(url: String): String = runCatching { java.net.URI(url).host }.getOrNull().orEmpty()

    fun html(why: Why, url: String, code: Int): String {
        val retry = url.startsWith("https://") || url.startsWith("http://")
        return "<!doctype html><html lang=\"zh-Hant\"><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">" +
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\"><title>${esc(why.title)}</title>" +
            "<style>body{background:#0f1420;color:#e8ecf4;font:16px/1.7 sans-serif;margin:0;padding:18vh 24px 24px}h1{font-size:22px;margin:0 0 6px}" +
            ".h{color:#8fa3c8;word-break:break-all}p{white-space:pre-line}a{display:inline-block;margin-top:14px;padding:10px 22px;border-radius:22px;" +
            "background:#3d6bff;color:#fff;text-decoration:none}small{display:block;margin-top:26px;color:#6f7f9f}</style>" +
            "<h1>${esc(why.title)}</h1><div class=\"h\">${esc(host(url))}</div><p>${esc(why.body)}</p>" +
            (if (retry) "<a href=\"${esc(url)}\">再試一次</a>" else "") + "<small>代碼 ${why.name}-$code</small></html>"
    }

    fun page(why: Why, url: String, code: Int = 0): String =
        "data:text/html;charset=utf-8;base64," + java.util.Base64.getEncoder().encodeToString(html(why, url, code).toByteArray())
}

/** 網頁程序當掉後要不要再開一次：windowMs 內當掉超過 max 次就停（P6-2） */
class CrashLoop(private val max: Int = 2, private val windowMs: Long = 60_000) {
    private val hits = ArrayDeque<Long>()

    /** 記一次；true＝太多次了，不要再重開 */
    fun hit(now: Long): Boolean {
        hits.addLast(now)
        while (hits.isNotEmpty() && now - hits.first() > windowMs) hits.removeFirst()
        return hits.size > max
    }

    fun reset() = hits.clear()
}
