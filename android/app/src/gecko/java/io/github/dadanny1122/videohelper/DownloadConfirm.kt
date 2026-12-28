package io.github.dadanny1122.videohelper

import android.app.Activity
import android.app.AlertDialog
import android.content.DialogInterface

/** 同意了就放寬權限的確認框用這個顯示：按鈕被別的 App 蓋住時不收點擊 */
fun AlertDialog.Builder.showGuarded(): AlertDialog = show().also {
    it.getButton(DialogInterface.BUTTON_POSITIVE)?.filterTouchesWhenObscured = true
}

/**
 * 原生下載確認畫面（P2-5c，docs/mobile/03 §4.2 第 10 條、Q2）：每次下載都要使用者在這裡按「下載」。
 * 網頁畫不出這個畫面，也點不到它：
 * - 出現後 0.8 秒內「下載」按不下去（防止網頁算好時間讓使用者剛好點到）
 * - 按鈕設 filterTouchesWhenObscured（被別的 App 蓋住時不收點擊）
 * 一次只開一個；開著的時候新的 download.request 回 BUSY。
 */
object DownloadConfirm {
    /** P2 收尾 F2：螢幕關掉或切走時下載會中斷（P2-10 實機：YouPorn、YouJizz 第一次都這樣失敗）；背景下載是 P3 */
    const val KEEP_NOTE = "下載完成前請把 App 留在畫面上（下載時螢幕會保持亮著）；切到別的 App 或關掉螢幕可能會中斷"

    const val BACKGROUND_NOTE = "會在背景下載，可以關螢幕或切到別的 App。進度看 ⋮ →「下載清單…」"

    @Volatile var busy = false
        private set

    /** other＝第三個按鈕（例如「送到電腦」）；按了它就不會呼叫 onDone */
    fun ask(a: Activity, title: String, lines: List<String>, other: Pair<String, () -> Unit>? = null, onDone: (Boolean) -> Unit) {
        if (a.isFinishing || a.isDestroyed) { onDone(false); return }
        busy = true
        var done = false
        fun finish(ok: Boolean) { if (done) return; done = true; busy = false; onDone(ok) }
        val d = AlertDialog.Builder(a)
            .setTitle(title)
            .setMessage(lines.joinToString("\n"))
            .setPositiveButton("下載") { _, _ -> finish(true) }
            .setNegativeButton("取消") { _, _ -> finish(false) }
            .apply { other?.let { (label, f) -> setNeutralButton(label) { _, _ -> if (!done) { done = true; busy = false; f() } } } }
            .setOnCancelListener { finish(false) }
            .setOnDismissListener { finish(false) }      // 被系統關掉（例如 Activity 結束）也算取消
            .create()
        d.setCanceledOnTouchOutside(false)
        d.setOnShowListener {
            listOf(DialogInterface.BUTTON_POSITIVE, DialogInterface.BUTTON_NEUTRAL).mapNotNull { d.getButton(it) }.forEach { ok ->
                ok.filterTouchesWhenObscured = true
                ok.isEnabled = false
                ok.postDelayed({ ok.isEnabled = true }, 800)
            }
        }
        d.show()
    }
}
