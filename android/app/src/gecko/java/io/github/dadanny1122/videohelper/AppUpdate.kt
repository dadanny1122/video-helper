package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.SharedPreferences
import android.net.Uri
import android.widget.Toast
import okhttp3.CookieJar
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * 問 GitHub 有哪些版本（P5-3）。只准連 api.github.com：不跟轉址、不帶 Cookie、不送 App 版本和手機型號，最多讀 256 KB。
 * tune 只給單元測試；安全設定在 tune 之後才套用，蓋不掉。
 */
class GithubApi(tune: OkHttpClient.Builder.() -> Unit = {}) {
    companion object { const val MAX = 256L * 1024 }

    private val client = OkHttpClient.Builder().callTimeout(20, TimeUnit.SECONDS).apply(tune)
        .followRedirects(false).followSslRedirects(false).cookieJar(CookieJar.NO_COOKIES).cache(null).build()

    fun get(url: String): String {
        val u = url.toHttpUrl()
        if (!u.isHttps || u.host != UpdateRules.HOST || u.port != 443) throw IOException("BAD_HOST")
        val rq = Request.Builder().url(u).header("User-Agent", "VideoHelper-Android").header("Accept", "application/vnd.github+json").build()
        client.newCall(rq).execute().use { r ->
            if (r.code != 200) throw IOException("HTTP_${r.code}")
            val s = r.body?.source() ?: throw IOException("NO_BODY")
            if (s.request(MAX + 1)) throw IOException("TOO_BIG")
            return s.buffer.readUtf8()
        }
    }
}

/** ⋮ →「關於、更新與隱私…」和新版提示（P5-3）。只提示、不下載也不安裝：按了才用手機的瀏覽器打開發布頁 */
class AppUpdate(private val a: Activity, private val prefs: SharedPreferences, private val open: (String) -> Unit) {
    companion object {
        const val PREF_AT = "app_update_at"
        const val PREF_SKIP = "app_update_skip"
        const val PREF_OFF = "app_update_off"
        const val PRIVACY = "https://dadanny1122.github.io/video-helper/android/privacy.html"
        const val MANUAL = "https://dadanny1122.github.io/video-helper/android/"
        @Volatile private var running = false
    }

    private fun on() = !prefs.getBoolean(PREF_OFF, false)

    /** 開 App 時：一天最多一次（有新版但還沒按按鈕的話，下次打開再問）；沒有新版、連不上都不打擾 */
    fun auto() { if (on() && UpdateRules.due(prefs.getLong(PREF_AT, 0), System.currentTimeMillis())) check(true) }

    private fun check(silent: Boolean) {
        if (running) return
        running = true
        if (!silent) toast("檢查中…")
        // 自己開執行緒：MainActivity 的 io 可能正在存一部很大的影片
        Thread {
            val r = try { UpdateRules.check(BuildConfig.VERSION_NAME, TestHooks.updateGet(a) ?: GithubApi()::get) } finally { running = false }
            Metrics.log("app-update", JSONObject().put("silent", silent).put("result", r.javaClass.simpleName))
            if (r is UpdateRules.Failed) NativeBridge.note("檢查新版失敗：${r.why}")
            a.runOnUiThread { show(r, silent) }
        }.start()
    }

    private fun show(r: UpdateRules.Result, silent: Boolean) {
        if (a.isFinishing || a.isDestroyed) return
        when (r) {
            is UpdateRules.Failed -> if (!silent) toast("查不到新版，請確認網路後再試（${r.why}）")
            UpdateRules.Latest -> { seen(); if (!silent) toast("✅ 目前是最新版 ${BuildConfig.VERSION_NAME}") }
            is UpdateRules.Newer -> {
                if (silent && DownloadConfirm.busy) return                          // 正在問要不要下載影片 → 下次開 App 再提示
                if (silent && prefs.getString(PREF_SKIP, "") == r.version) { seen(); return }
                // 按了按鈕才算看過：提示剛跳出來就滑掉 App 的話，下次打開再提示（2026-12-25 v0.1.2 實機：只出現 2 秒，使用者沒看到）
                AlertDialog.Builder(a).setTitle("有新版 v${r.version}")
                    .setMessage("目前是 v${BuildConfig.VERSION_NAME}。新版包含瀏覽器的安全修正，建議更新。\n\n" +
                        "會用手機的瀏覽器打開 GitHub 發布頁，下載 APK 後直接安裝，設定和下載清單都會保留。\n只從這個發布頁下載，別人傳給你的檔案不要裝。")
                    .setPositiveButton("打開下載頁") { _, _ -> seen(); browse(UpdateRules.page(r.version)) }
                    .setNeutralButton("略過這一版") { _, _ -> prefs.edit().putString(PREF_SKIP, r.version).apply(); seen() }
                    .setNegativeButton("稍後") { _, _ -> seen() }.show()
            }
        }
    }

    private fun seen() = prefs.edit().putLong(PREF_AT, System.currentTimeMillis()).apply()

    /** 用手機的瀏覽器：下載和安裝的步驟大家比較熟；沒有別的瀏覽器才用自己開。
     *  selector＝只挑「什麼網址都能開」的 App，不然裝了 GitHub App 會被它接走（P5-3 實測） */
    private fun browse(url: String) {
        val i = Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)
        i.selector = Intent(Intent.ACTION_VIEW, Uri.fromParts("https", "", null)).addCategory(Intent.CATEGORY_BROWSABLE)
        try { a.startActivity(i) }
        catch (e: ActivityNotFoundException) { open(url) }
    }

    fun about() {
        val items = arrayOf("檢查新版", "自動檢查新版：${if (on()) "開（一天最多一次）" else "關"}", "使用說明", "隱私說明", "這一版的更新內容")
        AlertDialog.Builder(a).setTitle("Video Helper ${BuildConfig.VERSION_NAME}\n瀏覽器核心 GeckoView ${BuildConfig.GECKOVIEW}")
            .setItems(items) { _, i ->
                when (i) {
                    0 -> check(false)
                    1 -> { val off = on(); prefs.edit().putBoolean(PREF_OFF, off).apply()
                        toast(if (off) "已關閉。記得自己偶爾按「檢查新版」，瀏覽器的安全修正要靠更新" else "已開啟自動檢查新版") }
                    2 -> open(MANUAL)
                    3 -> open(PRIVACY)
                    4 -> browse(UpdateRules.page(BuildConfig.VERSION_NAME.substringBefore('-')))
                }
            }.setNegativeButton("關閉", null).show()
    }

    private fun toast(s: String) = Toast.makeText(a, s, Toast.LENGTH_LONG).show()
}
