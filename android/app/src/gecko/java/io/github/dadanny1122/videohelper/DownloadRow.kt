package io.github.dadanny1122.videohelper

/** 下載清單一列要顯示的字和按鈕（P3-5a）。不碰 Android API，JUnit 直接測 */
data class DownloadRow(val id: String, val name: String, val status: String, /** 0～1000；null＝不顯示進度條 */ val progress: Int?, val actions: List<Act>) {
    enum class Act(val label: String) {
        PAUSE("暫停"), RESUME("繼續"), RETRY("重試"), OLD("改用舊方式"), PAGE("回到網頁"), OPEN("打開"), CANCEL("取消"), REMOVE("清除")
    }

    companion object {
        fun of(j: DownloadJob): DownloadRow {
            val line = TransferText.line(j.bytes, j.total, 0)
            val status = when (j.state) {
                JobState.QUEUED -> "等待中"
                JobState.RUNNING -> "下載中｜$line"
                JobState.VERIFYING -> "檢查並存檔中"
                JobState.PAUSED -> "已暫停｜$line"
                JobState.INTERRUPTED -> "已中斷，可以繼續｜$line"
                JobState.FAILED -> "失敗：${why(j.reason)}"
                JobState.DONE -> "完成｜${DownloadGate.sizeText(j.total ?: j.bytes)}"
            }
            val acts = when (j.state) {
                JobState.QUEUED, JobState.RUNNING -> listOf(Act.PAUSE, Act.CANCEL)
                JobState.VERIFYING -> listOf(Act.CANCEL)
                JobState.PAUSED, JobState.INTERRUPTED -> listOf(Act.RESUME, Act.CANCEL)
                // 網址過期：重試也沒用，要回網頁重新按 ⬇
                JobState.FAILED -> listOfNotNull(if (j.reason == StopReason.URL_EXPIRED) Act.PAGE else if (j.reason.retry) Act.RETRY else null,
                    if (j.reason.fallback && !j.hls) Act.OLD else null, Act.REMOVE)
                JobState.DONE -> listOf(Act.OPEN, Act.REMOVE)
            }
            val bar = j.state != JobState.DONE && j.state != JobState.FAILED
            return DownloadRow(j.id, j.name, status, if (bar && (j.total ?: 0) > 0) (j.bytes * 1000 / j.total!!).toInt() else null, acts)
        }

        /** 正在做的在最上面，接著是排隊的（照順序），其他新的在前 */
        fun list(jobs: List<DownloadJob>): List<DownloadRow> {
            fun rank(j: DownloadJob) = when (j.state) { JobState.RUNNING, JobState.VERIFYING -> 0; JobState.QUEUED -> 1; else -> 2 }
            return jobs.sortedWith(compareBy<DownloadJob> { rank(it) }.thenBy { if (rank(it) == 2) -it.createdAt else it.createdAt }).map(::of)
        }

        /** 清單上顯示的檔名：太長時去掉中間，保留結尾（畫質和副檔名，例如「_1080p.mp4」）。點檔名看完整的 */
        fun shortName(n: String, max: Int = 60): String =
            if (n.length <= max) n else n.take(max - 25).trimEnd() + "…" + n.takeLast(24)

        fun why(r: StopReason) = when (r) {
            StopReason.NETWORK -> "網路連不上"
            StopReason.SERVER_REFUSED -> "網站拒絕下載"
            StopReason.URL_EXPIRED -> "影片網址過期，請回網頁重新按下載"
            StopReason.NO_SPACE -> "手機空間不夠"
            StopReason.VERIFY_FAILED -> "下載的影片是壞的，重試會從頭下載"
            StopReason.SAVE_FAILED -> "存不進「下載」資料夾"
            StopReason.BLOCKED -> "被安全檢查擋下"
            StopReason.PRIVATE_IP -> "安全檢查擋下：影片網址指到內部位址（常見原因：VPN、擋廣告 DNS、Wi-Fi 登入頁）。換好網路後按重試，會接著下載"
            StopReason.FAKE_FILE -> "網站給的不是影片"
            StopReason.CANT_PLAY -> "這支手機播不了這種影片（例如 AV1 編碼），所以不下載"
            StopReason.UNSUPPORTED -> "這種影片不支援下載"
            StopReason.NONE, StopReason.PROCESS_DIED, StopReason.USER_PAUSED, StopReason.SYSTEM_STOPPED -> "已停止"
        }
    }
}
