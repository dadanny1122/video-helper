package io.github.dadanny1122.videohelper

import io.github.dadanny1122.videohelper.DownloadRow.Act
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** P3-5a：下載清單每一列的文字和按鈕 */
class DownloadRowTest {
    private fun job(s: JobState, r: StopReason = StopReason.NONE, id: String = "a", at: Long = 1, bytes: Long = 40L shl 20, total: Long? = 80L shl 20) =
        DownloadJob(id, "片名.mp4", "Pornhub", "https://u/?token=SECRET", "https://p/", s, r, bytes, total, null, null, at, at)
    private fun row(s: JobState, r: StopReason = StopReason.NONE) = DownloadRow.of(job(s, r))

    @Test fun textAndButtons() {
        assertEquals(DownloadRow("a", "片名.mp4", "下載中｜50%｜40 / 80 MB", 500, listOf(Act.PAUSE, Act.CANCEL)), row(JobState.RUNNING))
        assertEquals(listOf(Act.PAUSE, Act.CANCEL), row(JobState.QUEUED).actions)
        assertEquals(listOf(Act.CANCEL), row(JobState.VERIFYING).actions)
        assertEquals(listOf(Act.RESUME, Act.CANCEL), row(JobState.PAUSED, StopReason.USER_PAUSED).actions)
        assertEquals(listOf(Act.RESUME, Act.CANCEL), row(JobState.INTERRUPTED, StopReason.PROCESS_DIED).actions)
        assertEquals(listOf(Act.OPEN, Act.REMOVE), row(JobState.DONE).actions); assertNull(row(JobState.DONE).progress)
    }

    @Test fun failedButtonsMatchRules() {
        for (r in StopReason.entries.filter { it != StopReason.NONE }) {
            val acts = row(JobState.FAILED, r).actions
            assertEquals(r.code, r.retry && r != StopReason.URL_EXPIRED, Act.RETRY in acts)
            assertEquals(r.code, r == StopReason.URL_EXPIRED, Act.PAGE in acts)
            assertTrue(r.code, Act.REMOVE in acts)
            assertEquals(r.code, r == StopReason.NETWORK || r == StopReason.SERVER_REFUSED, Act.OLD in acts)      // 被安全檢查擋下的不能改走舊方式
        }
        assertEquals(listOf(Act.REMOVE), row(JobState.FAILED, StopReason.BLOCKED).actions)
    }

    @Test fun hlsHasNoOldWay() {               // P4-4：舊方式只會存到清單檔
        for (r in StopReason.entries.filter { it != StopReason.NONE }) {
            val acts = DownloadRow.of(job(JobState.FAILED, r).copy(url = "https://u/x.m3u8?token=SECRET")).actions
            assertFalse(r.code, Act.OLD in acts); assertEquals(r.code, r.retry && r != StopReason.URL_EXPIRED, Act.RETRY in acts)
        }
    }

    @Test fun everyButtonIsAllowedByTheRules() {           // 畫面上按得到的「繼續／重試」，規則一定准
        for (s in JobState.entries) for (r in StopReason.entries) {
            val j = job(s, r); val acts = DownloadRow.of(j).actions
            if (Act.RESUME in acts || Act.RETRY in acts) assertTrue("$s $r", JobRules.canMove(j, JobState.QUEUED))
        }
    }

    @Test fun order() {
        val l = DownloadRow.list(listOf(job(JobState.DONE, id = "舊", at = 1), job(JobState.QUEUED, id = "排1", at = 2), job(JobState.PAUSED, id = "新", at = 3),
            job(JobState.QUEUED, id = "排2", at = 4), job(JobState.RUNNING, id = "跑", at = 5)))
        assertEquals(listOf("跑", "排1", "排2", "新", "舊"), l.map { it.id })
    }

    @Test fun unknownSizeAndNoUrl() {
        val r = DownloadRow.of(job(JobState.RUNNING, total = null))
        assertNull(r.progress); assertEquals("下載中｜40 MB", r.status)
        for (s in JobState.entries) assertFalse(DownloadRow.of(job(s)).toString().contains("http"))
    }

    @Test fun longNameKeepsEnding() {          // P3-6：實機 1080p 那一列看不到「_1080p.mp4」
        val n = "seducing the plumber ft. Titus Low, msBreewc, DJ Sakura & Gresaids_1080p.mp4"
        val s = DownloadRow.shortName(n)
        assertTrue(s, s.endsWith("_1080p.mp4")); assertTrue(s.startsWith("seducing")); assertTrue(s.length <= 60); assertTrue("…" in s)
        assertEquals("短.mp4", DownloadRow.shortName("短.mp4"))
        val sixty = "a".repeat(56) + ".mp4"; assertEquals(sixty, DownloadRow.shortName(sixty))
    }
}
