package io.github.dadanny1122.videohelper

import android.app.Activity
import android.content.SharedPreferences
import org.mozilla.geckoview.WebExtension
import org.mozilla.geckoview.WebExtensionController

/** P2-8：release 版的空殼（測試入口只在 src/geckoDebug）。不讀 intent extra、不讀設定檔、不裝擴充。 */
object TestHooks {
    const val ENABLED = false
    fun configFile(a: Activity): String? = null
    fun beforeStart(a: Activity, prefs: SharedPreferences, key: String) {}
    fun readyWaitMs(a: Activity): Long = 1000L
    fun afterStart(a: Activity, ctl: WebExtensionController, wire: (WebExtension) -> Unit) {}
    fun onDownloadRequest(q: DownloadPolicy.Request) {}
    fun p3Menu(a: Activity) {}
}
