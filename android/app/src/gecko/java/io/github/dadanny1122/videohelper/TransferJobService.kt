package io.github.dadanny1122.videohelper

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import org.mozilla.geckoview.GeckoSession
import java.util.concurrent.Executors

/**
 * 背景下載的進入點（P3-3）。Android 14 以上用「使用者發起的資料傳輸」（UIDT）；10～13 不支援，維持方案 C 前景下載（09 D3）。
 * 內建版的 ⬇ 按鈕從 P3-5b 起走這裡。排程時 App 要在畫面上，不然系統會拒絕。
 */
object Downloads {
    const val JOB_ID = 4000
    /** 使用者選擇一律用舊方式（⋮ → 進階） */
    const val PREF_OLD = "dl_old"
    private const val PREF_ASKED = "dl_note_asked"
    private const val ONCE_MS = 10 * 60_000L
    @Volatile private var queue: DownloadQueue? = null
    /** 清單按了「改用舊方式」：這個網站下一次下載走舊方式，10 分鐘內有效、只用一次 */
    @Volatile private var oldOnce: Pair<String, Long>? = null

    private fun prefs(c: Context) = c.getSharedPreferences("vh", Context.MODE_PRIVATE)
    fun alwaysOld(c: Context) = Build.VERSION.SDK_INT < 34 || prefs(c).getBoolean(PREF_OLD, false)
    fun setOld(c: Context, on: Boolean) = prefs(c).edit().putBoolean(PREF_OLD, on).apply()
    fun useOldOnce(site: String) { oldOnce = site to System.currentTimeMillis() }

    /** 這次下載要不要走新方式；take＝真的要開始了（用掉「下一次走舊方式」）。切片影片沒有舊方式（只會存到清單檔） */
    fun background(c: Context, site: String, take: Boolean, hls: Boolean = false): Boolean {
        if (alwaysOld(c)) return false
        if (hls) return true
        val once = oldOnce?.let { it.first == site && System.currentTimeMillis() - it.second < ONCE_MS } == true
        if (once && take) oldOnce = null
        return !once
    }

    /** 使用者已經按了「下載」→ 加進佇列並開始；沒辦法開始回 false（可能已經在清單裡，標成已中斷） */
    fun add(c: Context, q: DownloadPolicy.Request, site: String): Boolean {
        val d = get(c)
        return DownloadStore.get(c).create(q, site) != null && d.start(q.id)
    }

    fun pause(c: Context, id: String) { if (get(c).pause(id)) NativeBridge.finished(id, Downloader.Result(JobState.PAUSED, StopReason.USER_PAUSED)) }
    fun cancel(c: Context, id: String) { if (get(c).cancel(id)) NativeBridge.finished(id, Downloader.Result(null)) }

    /** 第一次背景下載時問一次通知權限；不給也能下載，進度看清單 */
    fun askNotification(a: android.app.Activity) {
        if (Build.VERSION.SDK_INT < 33 || prefs(a).getBoolean(PREF_ASKED, false)) return
        val p = android.Manifest.permission.POST_NOTIFICATIONS
        if (a.checkSelfPermission(p) == android.content.pm.PackageManager.PERMISSION_GRANTED) return
        prefs(a).edit().putBoolean(PREF_ASKED, true).apply()
        a.requestPermissions(arrayOf(p), 34)
    }


    /** 整個程序共用一個；第一次會讀資料庫並跟系統排程核對，不要在主執行緒呼叫 */
    fun get(c: Context): DownloadQueue = queue ?: synchronized(this) {
        queue ?: run {
            val app = c.applicationContext
            val store = DownloadStore.get(app)
            DownloadQueue(store, TestHooks.runner(app) ?: thenFinish(runner(app, store), finisher(app, store)),
                pending = { app.getSystemService(JobScheduler::class.java).getPendingJob(JOB_ID) != null }) { schedule(app, store) }.also {
                it.reconcile(store.cutAtStart)
                queue = it
            }
        }
    }

    private fun runner(c: Context, store: DownloadStore): JobRunner {
        val net = NetFetcher(NativeBridge.sites(c), GeckoSession.getDefaultUserAgent())
        val free = { c.noBackupFilesDir.usableSpace }
        val d = Downloader(net, store, free)
        val h = HlsDownloader(net, store, free, canPlay = ::canPlay)
        return { id, ctl, onProgress -> if (store.get(id)?.hls == true) h.run(id, ctl, onProgress) else d.run(id, ctl, onProgress) }
    }

    /** 手機有沒有這種影片的解碼器（軟體的也算）；查不到就當作可以 */
    private fun canPlay(mime: String): Boolean = runCatching {
        android.media.MediaCodecList(android.media.MediaCodecList.REGULAR_CODECS).codecInfos.any { !it.isEncoder && it.supportedTypes.any { t -> t.equals(mime, ignoreCase = true) } }
    }.getOrDefault(true)

    fun finisher(c: Context, store: DownloadStore) = Finisher(store, MediaShelf(c), { c.noBackupFilesDir.usableSpace }, MediaShelf::probe)

    private fun schedule(c: Context, store: DownloadStore): Boolean {
        if (Build.VERSION.SDK_INT < 34) return false
        val left = store.all().filter { it.state == JobState.QUEUED }.sumOf { j -> j.total?.let { (it - j.bytes).coerceAtLeast(0) } ?: (50L shl 20) }
        val info = JobInfo.Builder(JOB_ID, ComponentName(c, TransferJobService::class.java))
            .setUserInitiated(true)
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)          // 行動網路也下載（使用者決定，2026-12-20）
            .setEstimatedNetworkBytes(left, 0)
            .build()
        return runCatching { c.getSystemService(JobScheduler::class.java).schedule(info) == JobScheduler.RESULT_SUCCESS }.getOrDefault(false)
    }
}

class TransferJobService : JobService() {
    companion object {
        private const val CHANNEL = "download"
        private const val NOTE_ID = 4001
        private val io = Executors.newSingleThreadExecutor()       // 新的一次要等舊的收尾完才開始，不會同時跑兩個
        private fun log(text: String) = NativeBridge.log.add("", "download.background", null, text)

        // 只在主執行緒用。系統可能換一個 Service 物件來執行，所以放在共用的地方
        private var session: DownloadQueue.Session? = null
        private var replaced = 0
    }

    override fun onStartJob(p: JobParameters): Boolean {
        val s = DownloadQueue.Session()
        // 同編號的工作被換掉時，新的可能比舊的「停止」通知還早到：先停舊的，那個通知之後來了不要停到新的
        session?.let { old -> if (!old.stopped && !old.finished) { old.stop(again = true); replaced++ } }
        session = s
        Metrics.log("bg-start", org.json.JSONObject().put("replaced", replaced))
        note(p, build("準備中", null, 0, null))                     // 開始後幾秒內一定要有通知，不然系統會停掉工作
        io.execute {
            var last = 0L
            runCatching {
                Downloads.get(this).drain(s, onProgress = { id, bytes, total, waiting ->
                    val t = System.currentTimeMillis()
                    if (!s.stopped && t - last >= 1000) { last = t; note(p, build(TransferText.line(bytes, total, waiting), id, bytes, total)); NativeBridge.progress(id, bytes, total ?: -1) }
                }, onEnd = { id, r ->
                    // 系統叫停、之後會自己繼續的不算結束
                    if (!(r?.reason == StopReason.SYSTEM_STOPPED && s.again)) NativeBridge.finished(id, r)
                    log("結束：${r?.state?.code ?: "removed"} ${r?.reason?.code.orEmpty()} ${r?.code.orEmpty()}".trim())
                })
            }.onFailure { log("背景下載出錯：${it.javaClass.simpleName}") }
            s.finished = true
            if (!s.stopped) jobFinished(p, false)
        }
        return true
    }

    /** 系統叫停（沒網路、太久、太熱…）。使用者從系統按「停止」或強制停止時，程序直接被砍，不會走到這裡（10 §3.4） */
    override fun onStopJob(p: JobParameters): Boolean {
        val why = if (Build.VERSION.SDK_INT >= 31) p.stopReason else 0
        // App 自己從不取消背景工作，所以「被 App 取消」只會是被新的一次換掉：下載排回去給新的接著做
        val swapped = why == JobParameters.STOP_REASON_CANCELLED_BY_APP
        if (swapped && replaced > 0) { replaced--; return false }
        val again = !swapped && why != JobParameters.STOP_REASON_USER
        session?.stop(again || swapped)
        log("系統停止：原因 $why${if (again) "，之後自動繼續" else ""}")
        Metrics.log("bg-stop", org.json.JSONObject().put("reason", why).put("again", again))
        return again
    }

    private fun note(p: JobParameters, n: Notification) {
        if (Build.VERSION.SDK_INT >= 34) runCatching { setNotification(p, NOTE_ID, n, JOB_END_NOTIFICATION_POLICY_REMOVE) }
    }

    private fun build(text: String, id: String?, bytes: Long, total: Long?): Notification {
        getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel(CHANNEL, "下載進度", NotificationManager.IMPORTANCE_LOW))
        val b = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_download)
            .setContentTitle(TransferText.TITLE).setContentText(text)
            .setOngoing(true).setOnlyAlertOnce(true)
        if (total != null && total > 0) b.setProgress(1000, (bytes * 1000 / total).toInt(), false) else b.setProgress(0, 0, true)
        packageManager.getLaunchIntentForPackage(packageName)?.let {
            b.setContentIntent(PendingIntent.getActivity(this, 0, it, PendingIntent.FLAG_IMMUTABLE))
        }
        if (id != null) {
            b.addAction(TransferActionReceiver.button(this, TransferActionReceiver.PAUSE, "暫停", id))
            b.addAction(TransferActionReceiver.button(this, TransferActionReceiver.CANCEL, "取消", id))
        }
        return b.build()
    }
}

/** 通知上的按鈕。工作編號放在 data，所以每個工作的按鈕各自獨立，舊通知不會按到新的工作 */
class TransferActionReceiver : BroadcastReceiver() {
    companion object {
        const val PAUSE = "pause"
        const val CANCEL = "cancel"
        fun button(c: Context, action: String, label: String, id: String): Notification.Action {
            val i = Intent(c, TransferActionReceiver::class.java).setAction(action).setData(Uri.parse("vhjob:$id"))
            return Notification.Action.Builder(null, label, PendingIntent.getBroadcast(c, 0, i, PendingIntent.FLAG_IMMUTABLE)).build()
        }
    }

    override fun onReceive(c: Context, i: Intent) {
        val id = i.data?.schemeSpecificPart ?: return
        if (!JobRules.idOk(id)) return
        NativeBridge.log.add("", "download.notify", null, "按「${if (i.action == PAUSE) "暫停" else "取消"}」｜${id.take(8)}")
        val done = goAsync()
        Thread {
            runCatching {
                when (i.action) {
                    PAUSE -> Downloads.pause(c, id)
                    CANCEL -> Downloads.cancel(c, id)
                }
            }
            done.finish()
        }.start()
    }
}
