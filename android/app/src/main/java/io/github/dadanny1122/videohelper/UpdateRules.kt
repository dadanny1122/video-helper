package io.github.dadanny1122.videohelper

import org.json.JSONArray
import org.json.JSONObject

/**
 * P5-3 新版提示的規則（docs/mobile/09 §6.14）。純 Kotlin，JUnit 直接測。
 * 只問 GitHub「Android 版有哪些版本號」，有比較新的才再問那一版是不是真的發布了。
 * 電腦版也用同一個發布頁，Android 版都標成預覽版 → 不能用 releases/latest。
 * 打開的網址由版本號自己組，不用伺服器回的網址。
 */
object UpdateRules {
    private const val REPO = "dadanny1122/video-helper"
    private const val TAG = "android-v"
    const val HOST = "api.github.com"
    const val TAGS = "https://$HOST/repos/$REPO/git/matching-refs/tags/$TAG"
    const val DAY_MS = 24 * 3600_000L
    private val VERSION = Regex("(0|[1-9]\\d{0,3})\\.(\\d|[1-9]\\d)\\.(\\d|[1-9]\\d)")

    sealed interface Result
    data object Latest : Result
    data class Newer(val version: String) : Result
    data class Failed(val why: String) : Result

    fun releaseApi(v: String) = "https://$HOST/repos/$REPO/releases/tags/$TAG$v"
    fun page(v: String) = "https://github.com/$REPO/releases/tag/$TAG$v"

    /** X.Y.Z → 可以比大小的數字（跟 build.gradle.kts 的版本碼同一條規則）；格式不對回 null */
    fun code(v: String): Int? = VERSION.matchEntire(v)?.destructured?.let { (a, b, c) -> a.toInt() * 10000 + b.toInt() * 100 + c.toInt() }

    /** get：給網址、回內容，失敗丟例外。測試版的 0.1.1-dev 當成 0.1.1 */
    fun check(current: String, get: (String) -> String): Result = try {
        val now = code(current.substringBefore('-')) ?: throw IllegalStateException("version")
        val refs = JSONArray(get(TAGS))
        val newer = (0 until refs.length()).mapNotNull { refs.optJSONObject(it)?.optString("ref")?.takeIf { r -> r.startsWith("refs/tags/$TAG") }?.removePrefix("refs/tags/$TAG") }
            .mapNotNull { v -> code(v)?.let { v to it } }.filter { it.second > now }.sortedByDescending { it.second }
        // 版本號在、但發布被收回（或附件還沒傳完）的跳過，最多看 3 個
        newer.take(3).firstOrNull { published(it.first, get) }?.let { Newer(it.first) } ?: Latest
    } catch (e: Exception) { Failed(e.message?.takeIf { it.matches(Regex("[A-Z_0-9]{1,30}")) } ?: e.javaClass.simpleName.take(40)) }

    private fun published(v: String, get: (String) -> String): Boolean {
        // 收回的版本（改成草稿或刪掉發布），GitHub 對外回 404 → 當成沒有這一版；其他錯誤照樣往外丟
        val r = JSONObject(try { get(releaseApi(v)) } catch (e: java.io.IOException) { if (e.message == "HTTP_404") return false; throw e })
        val files = r.optJSONArray("assets") ?: return false
        return r.optString("tag_name") == TAG + v && !r.optBoolean("draft") &&
            (0 until files.length()).any { files.optJSONObject(it)?.optString("name") == "VideoHelper-Android-$v.apk" }
    }

    /** 自動檢查一天最多一次；手機時間往回調也不會卡住不檢查 */
    fun due(last: Long, now: Long) = now - last !in 0 until DAY_MS
}
