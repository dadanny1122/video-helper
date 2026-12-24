package io.github.dadanny1122.videohelper

import android.app.Activity
import android.content.Context
import android.content.SharedPreferences
import org.mozilla.geckoview.WebExtension
import org.mozilla.geckoview.WebExtensionController

/** P2-8：release 版的空殼（測試入口只在 src/geckoDebug）。不讀 intent extra、不讀設定檔、不裝擴充、不開遠端除錯。 */
object TestHooks {
    const val ENABLED = false
    /** 空字串＝GeckoView 完全不讀設定檔 */
    const val CONFIG_FILE = ""
    fun allowHttp(a: Activity) = false
    fun beforeStart(a: Activity, prefs: SharedPreferences, key: String) {}
    fun readyWaitMs(a: Activity): Long = 1000L
    fun runner(c: Context): JobRunner? = null
    fun updateGet(a: Activity): ((String) -> String)? = null
    fun afterStart(a: Activity, ctl: WebExtensionController, wire: (WebExtension) -> Unit) {}
}
