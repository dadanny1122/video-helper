package io.github.dadanny1122.videohelper

/** 執行一個工作直到停下來（正式版是 [Downloader.run]） */
typealias JobRunner = (id: String, ctl: Downloader.Control, onProgress: (Long, Long?) -> Unit) -> Downloader.Result?

/**
 * 下載排隊（P3-3，docs/mobile/09 §6.4）：一次下載一個，照建立的順序。
 * 整個佇列共用一個系統背景工作：工作開始時 [drain] 一個接一個做完；執行中再加新的，同一個迴圈會接著做，不用重新排程。
 * 不碰 Android API，JUnit 直接測；schedule＝請系統排一個背景工作，排不進去回 false；pending＝系統那邊的工作還在。
 */
class DownloadQueue(private val store: DownloadStore, private val runner: JobRunner, private val pending: () -> Boolean, private val schedule: () -> Boolean) {

    /** 系統背景工作的一次執行（onStartJob → onStopJob） */
    class Session {
        private var ctl: Downloader.Control? = null
        @Volatile var stopped = false
            private set
        @Volatile var again = false
            private set
        @Volatile var finished = false

        /** again＝系統之後會自己再執行一次 */
        @Synchronized fun stop(again: Boolean) { stopped = true; this.again = again; ctl?.stop(Downloader.Stop.SYSTEM) }
        @Synchronized internal fun attach(c: Downloader.Control?) { ctl = c; if (stopped) c?.stop(Downloader.Stop.SYSTEM) }
    }

    private var session: Session? = null
    /** 已經請系統排了、但 [drain] 還沒開始。這時不能再排一次：同編號的會把剛要開始的那個換掉，變成兩次執行搶同一個下載 */
    private var requested = false
    private var activeId: String? = null
    private var active: Downloader.Control? = null

    /**
     * 程序啟動後做一次，把資料庫跟系統排程對起來。cut＝這次啟動才發現中斷的工作。
     * - 還在（記憶體不足被砍）：系統會再執行，中斷的排回去，自動接著下載
     * - 不在（強制停止、使用者從系統按停止）：排隊中的也不會再跑了，標成「已中斷，可重試」
     */
    fun reconcile(cut: List<String>) {
        val there = pending()
        synchronized(this) { requested = there }
        if (there) cut.forEach { store.move(it, JobState.QUEUED) }
        else store.all().filter { it.state == JobState.QUEUED }.forEach { store.move(it.id, JobState.INTERRUPTED, StopReason.PROCESS_DIED) }
    }

    /** 開始一個「等待」中的工作；系統不給排就標成已中斷，回 false */
    fun start(id: String): Boolean {
        if (kick()) return true
        store.move(id, JobState.INTERRUPTED, StopReason.SYSTEM_STOPPED)
        return false
    }

    @Synchronized private fun kick(): Boolean =
        session?.stopped == false || (requested && pending()) || schedule().also { requested = it }

    /** 繼續或重試；不能重試的回 false */
    fun resume(id: String): Boolean = store.move(id, JobState.QUEUED) != null && start(id)

    /** 回 true＝當場就處理完（沒有在下載）；正在下載的要等它停下來，結果走 drain 的 onEnd */
    @Synchronized
    fun pause(id: String): Boolean {
        if (id == activeId) { active?.stop(Downloader.Stop.PAUSE); return false }
        return store.move(id, JobState.PAUSED, StopReason.USER_PAUSED) != null
    }

    @Synchronized
    fun cancel(id: String): Boolean {
        if (id == activeId) { active?.stop(Downloader.Stop.CANCEL); return false }
        return store.cancel(id)
    }

    /** 在背景執行緒跑：佇列空了或被系統叫停才回來 */
    fun drain(s: Session, onProgress: (id: String, bytes: Long, total: Long?, waiting: Int) -> Unit, onEnd: (String, Downloader.Result?) -> Unit) {
        val broken = HashSet<String>()           // 跑不起來的不要一直重試
        synchronized(this) { session = s; requested = false }
        while (true) {
            val ctl = Downloader.Control()
            val id = synchronized(this) {
                val n = if (s.stopped) null else waiting().firstOrNull { it !in broken }
                // 「沒有下一個」和「結束」要在同一把鎖裡，免得剛好這時加進來的工作沒人做
                if (n == null) { session = null; requested = s.stopped && s.again; return }
                activeId = n; active = ctl
                n
            }
            s.attach(ctl)
            val r = try {
                runner(id, ctl) { b, t -> onProgress(id, b, t, waiting().size) }
            } catch (e: Exception) { null } finally {
                s.attach(null)
                synchronized(this) { activeId = null; active = null }
            }
            if (r == null) broken += id
            if (r?.reason == StopReason.SYSTEM_STOPPED && s.again) store.move(id, JobState.QUEUED)
            onEnd(id, r)
        }
    }

    private fun waiting(): List<String> = store.all().filter { it.state == JobState.QUEUED }.map { it.id }
}

/** 通知上的文字。只有進度和數量，**不放片名、網站**（使用者決定，2026-12-20；鎖定畫面也看得到通知） */
object TransferText {
    const val TITLE = "下載中"
    fun line(bytes: Long, total: Long?, waiting: Int): String = listOfNotNull(
        if (total != null && total > 0) "${bytes * 100 / total}%" else null,
        if (total != null) "${mb(bytes)} / ${mb(total)} MB" else "${mb(bytes)} MB",
        if (waiting > 0) "還有 $waiting 部排隊" else null,
    ).joinToString("｜")
    private fun mb(n: Long) = n / 1_048_576

    /** 網頁上的下載面板要顯示的結果（完成就不用字） */
    fun page(r: Downloader.Result?): String = when {
        r == null -> "下載沒有開始，請到「下載清單」看看"
        r.state == null -> "已取消"
        r.state == JobState.DONE -> ""
        r.state == JobState.PAUSED -> "已暫停，可以到「下載清單」繼續"
        r.reason == StopReason.CANT_PLAY || r.reason == StopReason.UNSUPPORTED -> when (r.code) {      // 重試沒用，不用叫人去清單
            "HLS_ENCRYPTED" -> "這部影片有加密，不能下載"
            "HLS_SEPARATE_AUDIO" -> "這個畫質的聲音另外放，還不支援，請選別的畫質"
            else -> DownloadRow.why(r.reason)
        }
        r.state == JobState.FAILED -> "${DownloadRow.why(r.reason)}（可以到「下載清單」處理）"
        else -> "已中斷，可以到「下載清單」繼續"
    }
}
