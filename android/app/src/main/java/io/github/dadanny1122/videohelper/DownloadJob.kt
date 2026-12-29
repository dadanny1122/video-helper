package io.github.dadanny1122.videohelper

/**
 * 下載工作的資料與狀態規則（P3-1b，docs/mobile/09 §4、§6.2）。
 * 取消不是狀態：取消就刪掉整筆紀錄和 .part（[DownloadStore.cancel]）。
 * 純 Kotlin、不碰 Android API，JUnit 直接測。
 */
enum class JobState(val code: String) {
    QUEUED("queued"), RUNNING("running"), VERIFYING("verifying"), DONE("done"),
    PAUSED("paused"), INTERRUPTED("interrupted"), FAILED("failed");

    companion object { fun of(code: String): JobState? = entries.firstOrNull { it.code == code } }
}

/**
 * 停止原因（只有代碼，不含網址，可以寫進安全紀錄）。
 * retry＝使用者可以重試；fallback＝可以改走方案 C（GeckoView 下載）。
 * 被安全檢查擋下的兩個都不行：改走方案 C 等於繞過檢查（09 §6.2）。
 * 例外 [PRIVATE_IP]：一樣擋、一樣不能改走方案 C，但可以重試（多半是換了網路，重試時會重新檢查）。
 */
enum class StopReason(val code: String, val retry: Boolean, val fallback: Boolean) {
    NONE("", true, false),
    PROCESS_DIED("process_died", true, false),        // App 被系統或使用者終止，沒收到通知（10 §3.4 C3、C4）
    USER_PAUSED("user_paused", true, false),
    SYSTEM_STOPPED("system_stopped", true, false),
    NETWORK("network", true, true),
    SERVER_REFUSED("server_refused", true, true),
    URL_EXPIRED("url_expired", true, false),          // 要回網頁重新取得網址
    NO_SPACE("no_space", true, false),
    VERIFY_FAILED("verify_failed", true, false),      // 下載完但影片是壞的：重試會從頭下載
    SAVE_FAILED("save_failed", true, false),          // 影片沒問題，但存不進「下載」：重試不用重新下載
    BLOCKED("blocked", false, false),                 // 不允許的網域、轉址到內網 IP
    PRIVATE_IP("private_ip", true, false),            // DNS 查到非公開 IP（VPN、擋廣告 DNS、Wi-Fi 登入頁）：不連，但留著已下載的
    FAKE_FILE("fake_file", false, false),             // 內容不是影片
    CANT_PLAY("cant_play", false, false),             // 這支手機沒有這種影片的解碼器（多半是 AV1），下載了也不能看（P4-4）
    UNSUPPORTED("unsupported", false, false);         // 切片影片有加密、直播、缺片段等，不下載（P4-2）

    companion object { fun of(code: String): StopReason? = entries.firstOrNull { it.code == code } }
}

data class DownloadJob(
    val id: String,
    val name: String,
    val site: String,
    /** 完整網址（含簽章參數）：只暫存，完成就清成 null；不可以寫進任何紀錄 */
    val url: String?,
    val pageUrl: String?,
    val state: JobState,
    val reason: StopReason,
    val bytes: Long,
    val total: Long?,
    val etag: String?,
    val lastModified: String?,
    val createdAt: Long,
    val updatedAt: Long,
    /** 存到「下載/VideoHelper」的位置和檔案指紋（P3-4） */
    val savedUri: String? = null,
    val sha256: String? = null,
) {
    /** 檔名由 id（32 個十六進位字元）決定，不另外存，網頁給的名字碰不到路徑 */
    val partName: String get() = "$id.part"
    /** 切片影片的片段放在這個資料夾，合成 .part 之後就刪掉（P4-2） */
    val hlsName: String get() = "$id.hls"
    /** 切片影片（完成後網址會清掉，就不再是） */
    val hls: Boolean get() = Hls.isList(url)

    /** data class 預設的 toString 會印出網址 → 只印安全的欄位 */
    override fun toString() = "DownloadJob(${id.take(8)} ${state.code} ${reason.code} $bytes/${total ?: "?"})"
}

object JobRules {
    const val KEEP_MS = 7 * 24 * 3600_000L            // 停下來的和完成的，紀錄保留 7 天
    private val ID = Regex("[0-9a-f]{32}")
    fun idOk(id: String) = ID.matches(id)

    private val NEXT: Map<JobState, Set<JobState>> = mapOf(
        JobState.QUEUED to setOf(JobState.RUNNING, JobState.PAUSED, JobState.FAILED, JobState.INTERRUPTED),   // INTERRUPTED：系統的背景工作不在了
        JobState.RUNNING to setOf(JobState.VERIFYING, JobState.PAUSED, JobState.INTERRUPTED, JobState.FAILED),
        JobState.VERIFYING to setOf(JobState.DONE, JobState.INTERRUPTED, JobState.FAILED),
        JobState.PAUSED to setOf(JobState.QUEUED),
        JobState.INTERRUPTED to setOf(JobState.QUEUED, JobState.RUNNING),   // RUNNING：系統自己重新執行工作
        JobState.FAILED to setOf(JobState.QUEUED),
        JobState.DONE to emptySet(),
    )

    fun canMove(job: DownloadJob, to: JobState): Boolean =
        to in NEXT.getValue(job.state) && (job.state != JobState.FAILED || job.reason.retry)

    /** 換狀態；不合理的跳轉回 null。完成時清掉兩個網址 */
    fun move(job: DownloadJob, to: JobState, reason: StopReason, now: Long): DownloadJob? {
        if (!canMove(job, to)) return null
        val stopped = to == JobState.PAUSED || to == JobState.INTERRUPTED || to == JobState.FAILED
        if (stopped != (reason != StopReason.NONE)) return null      // 停下來一定要有原因；其他狀態不能有
        val n = job.copy(state = to, reason = reason, updatedAt = now)
        return if (to == JobState.DONE) n.copy(url = null, pageUrl = null) else n
    }

    /** 程序重新啟動時：還寫著「下載中／驗證中」的，其實已經停了。已下載量以 .part 實際大小為準；不用改就回 null */
    fun recover(job: DownloadJob, partSize: Long, now: Long): DownloadJob? =
        if (job.state != JobState.RUNNING && job.state != JobState.VERIFYING) null
        else move(job, JobState.INTERRUPTED, StopReason.PROCESS_DIED, now)?.copy(bytes = partSize)

    /** 暫停、完成也算（使用者決定，2026-12-20）；清掉完成的紀錄不會動到已存好的影片 */
    private val ENDED = setOf(JobState.FAILED, JobState.INTERRUPTED, JobState.PAUSED, JobState.DONE)
    fun expired(job: DownloadJob, now: Long): Boolean =
        job.state in ENDED && now - job.updatedAt > KEEP_MS
}
