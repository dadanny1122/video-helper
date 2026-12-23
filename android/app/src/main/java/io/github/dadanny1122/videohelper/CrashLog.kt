package io.github.dadanny1122.videohelper

import android.app.ActivityManager
import android.app.Application
import android.app.ApplicationExitInfo
import android.content.Context
import android.os.Build
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 當機紀錄（P5-6，docs/mobile/09 §6.17）：只存在手機裡，不會自動傳出去；使用者自己按「複製」才離開 App。
 * 只記錯誤種類和程式位置。**不記錯誤訊息和執行緒名稱**：訊息可能有網址、檔名，OkHttp 的執行緒名稱會帶網站。
 * 純 Kotlin，JUnit 直接測。
 */
class CrashLog(private val file: File) {
    companion object {
        const val KEEP = 5
        private const val SEP = "\n----\n"
        private const val FRAMES = 25

        fun of(e: Throwable, app: String, now: Long): String {
            val out = StringBuilder("${time(now)}｜App $app\n")
            var x: Throwable? = e
            for (i in 0 until 4) {                       // 最多往下找 4 層原因；原因繞回自己也會停
                val t = x ?: break
                out.append(if (i == 0) "" else "原因：").append(t.javaClass.name).append('\n')
                t.stackTrace.take(FRAMES).forEach { out.append("  ${it.className}.${it.methodName}:${it.lineNumber}\n") }
                x = t.cause
            }
            return out.toString().trimEnd()
        }

        fun time(t: Long): String = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(Date(t))
        fun open(c: Context) = CrashLog(File(c.noBackupFilesDir, "crash.txt"))
    }

    @Synchronized fun list(): List<String> = if (file.exists()) file.readText().split(SEP).filter { it.isNotBlank() } else emptyList()

    /** 新的在前，只留 [KEEP] 筆 */
    @Synchronized fun add(s: String) { file.writeText((listOf(s) + list()).take(KEEP).joinToString(SEP)) }
    @Synchronized fun clear() { file.delete() }
}

/** 系統記得的「上次為什麼結束」（Android 11 以上）：瀏覽器核心當機、沒有回應這種，App 自己接不到 */
object ExitLog {
    fun list(c: Context, after: Long): List<String> {
        if (Build.VERSION.SDK_INT < 30) return emptyList()
        val am = c.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
        return am.getHistoricalProcessExitReasons(c.packageName, 0, 30).filter { it.timestamp > after }.mapNotNull { x ->
            val main = x.processName == c.packageName
            val why = when (x.reason) {
                ApplicationExitInfo.REASON_CRASH -> "閃退"
                ApplicationExitInfo.REASON_CRASH_NATIVE -> "核心當機（訊號 ${x.status}）"
                ApplicationExitInfo.REASON_ANR -> "沒有回應"
                ApplicationExitInfo.REASON_INITIALIZATION_FAILURE -> "啟動失敗"
                ApplicationExitInfo.REASON_LOW_MEMORY -> if (main) "記憶體不夠，被系統關掉" else null       // 網頁程序被收掉很平常，不記
                else -> null
            } ?: return@mapNotNull null
            // 不放系統給的說明文字（description）：內容不固定，可能帶到別的資料
            "${CrashLog.time(x.timestamp)}｜$why｜${if (main) "App" else "網頁程序"}"
        }.take(10)
    }
}

/** 整個 App 最早執行的地方：背景下載沒有開畫面時當機也記得到。記完照樣交給系統處理 */
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        val before = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { t, e ->
            runCatching { CrashLog.open(this).add(CrashLog.of(e, BuildConfig.VERSION_NAME, System.currentTimeMillis())) }
            before?.uncaughtException(t, e)
        }
    }
}
