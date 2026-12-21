package io.github.dadanny1122.videohelper

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** P3-3：排隊、跟系統排程核對、系統叫停後繼續、通知文字。真的系統排程由模擬器測試涵蓋 */
class DownloadQueueTest {
    private class MemTable : JobTable {
        val m = LinkedHashMap<String, DownloadJob>()
        override fun all() = synchronized(m) { m.values.toList() }
        override fun get(id: String) = synchronized(m) { m[id] }
        override fun put(job: DownloadJob) { synchronized(m) { m[job.id] = job } }
        override fun delete(id: String) { synchronized(m) { m.remove(id) } }
    }

    private val dir: File = Files.createTempDirectory("vhq").toFile()
    private val store = DownloadStore(MemTable(), dir)
    private var scheduled = 0
    private var allow = true
    private var pending = true
    private val ran = ArrayList<String>()
    private var during: (String, Downloader.Control) -> Unit = { _, _ -> }       // 每個工作執行中要做的事

    /** 假的下載：被叫停就照 Downloader 的規則結束，不然就完成 */
    private val q: DownloadQueue = DownloadQueue(store, { id, ctl, onProgress ->
        if (store.move(id, JobState.RUNNING) == null) null else {
            synchronized(ran) { ran += id.takeLast(1) }
            onProgress(1, 2)
            during(id, ctl)
            val r = when (ctl.stop) {
                null -> Downloader.Result(JobState.VERIFYING)
                Downloader.Stop.PAUSE -> Downloader.Result(JobState.PAUSED, StopReason.USER_PAUSED)
                Downloader.Stop.SYSTEM -> Downloader.Result(JobState.INTERRUPTED, StopReason.SYSTEM_STOPPED)
                Downloader.Stop.CANCEL -> Downloader.Result(null)
            }
            if (r.state == null) store.cancel(id) else store.move(id, r.state, r.reason)
            r
        }
    }, { pending }) { scheduled++; allow }

    private fun id(n: Int) = n.toString().padStart(32, '0')
    private fun add(vararg n: Int) = n.forEach { store.create(DownloadPolicy.Request(id(it), 1, "https://p/", "https://u/", "n", 9, "h"), "s")!! }
    private fun state(n: Int) = store.get(id(n))?.state
    private fun drain(s: DownloadQueue.Session = DownloadQueue.Session()) = q.drain(s, { _, _, _, _ -> }, { _, _ -> })

    @After fun clean() { dir.deleteRecursively() }

    @Test fun oneByOneInOrder() {
        add(1, 2, 3); drain()
        assertEquals(listOf("1", "2", "3"), ran); (1..3).forEach { assertEquals(JobState.VERIFYING, state(it)) }
    }

    @Test fun addedWhileRunningNeedsNoNewSchedule() {
        add(1); assertTrue(q.start(id(1))); assertEquals(1, scheduled)
        during = { i, _ -> if (i == id(1)) { add(2); assertTrue(q.start(id(2))) } }
        drain()
        assertEquals(listOf("1", "2"), ran); assertEquals(1, scheduled)
        add(3); q.start(id(3)); assertEquals(2, scheduled)                     // 上一次已經結束 → 要重新排
    }

    @Test fun neverLosesJobAddedAtTheEnd() {
        repeat(300) { n ->                                                      // 迴圈剛好要結束時加進來：不是被這次做完，就是有重新排程
            store.all().forEach { store.cancel(it.id) }; add(1); scheduled = 0; ran.clear()
            val go = CountDownLatch(1)
            val t = thread { go.await(); if (n % 2 == 0) Thread.yield(); add(2); q.start(id(2)) }
            during = { _, _ -> go.countDown() }
            drain(); t.join()
            assertTrue("第 $n 次", state(2) == JobState.VERIFYING || scheduled == 1)
        }
    }

    @Test fun scheduleRefusedMarksInterrupted() {
        allow = false; add(1)
        assertFalse(q.start(id(1))); assertEquals(JobState.INTERRUPTED, state(1))
        allow = true; assertTrue(q.resume(id(1))); assertEquals(JobState.QUEUED, state(1))
    }

    @Test fun systemStopRequeuesWhenItWillRunAgain() {
        add(1, 2)
        val s = DownloadQueue.Session(); during = { _, _ -> s.stop(again = true) }
        drain(s)
        assertEquals(listOf("1"), ran); assertEquals(JobState.QUEUED, state(1)); assertEquals(JobState.QUEUED, state(2))
        during = { _, _ -> }; drain()
        assertEquals(listOf("1", "1", "2"), ran)
    }

    @Test fun systemStopWithoutRerunStaysInterrupted() {
        add(1)
        val s = DownloadQueue.Session(); during = { _, _ -> s.stop(again = false) }
        drain(s); assertEquals(JobState.INTERRUPTED, state(1))
    }

    @Test fun stoppedBeforeItBegins() {
        add(1); drain(DownloadQueue.Session().apply { stop(true) })
        assertTrue(ran.isEmpty()); assertEquals(JobState.QUEUED, state(1))
        assertTrue(q.start(id(1))); assertEquals(0, scheduled)                 // 系統會自己再執行，不用重排
        pending = false; assertTrue(q.start(id(1))); assertEquals(1, scheduled)   // 系統那邊沒有了才重排
    }

    /** PR #64 的 B3：連續加好幾個時，第一次還沒開始就又排了一次，把剛要開始的換掉 */
    @Test fun addedBeforeDrainStartsSchedulesOnlyOnce() {
        add(1, 2, 3); (1..3).forEach { assertTrue(q.start(id(it))) }
        assertEquals(1, scheduled); drain(); assertEquals(listOf("1", "2", "3"), ran)
    }

    @Test fun pauseAndCancelActiveOrWaiting() {
        add(1, 2, 3, 4)
        assertTrue(q.pause(id(2)) && q.cancel(id(3)))                           // 沒在下載：當場完成
        during = { i, _ -> assertFalse(if (i == id(1)) q.pause(i) else q.cancel(i)) }   // 下載中：等它停下來才算
        drain()
        assertEquals(listOf("1", "4"), ran)
        assertEquals(JobState.PAUSED, state(1)); assertEquals(JobState.PAUSED, state(2)); assertNull(state(3)); assertNull(state(4))
    }

    @Test fun reconcileWhenSystemJobStillThere() {
        add(1, 2); store.move(id(1), JobState.RUNNING); store.recover()
        pending = true; q.reconcile(store.cutAtStart)
        assertEquals(JobState.QUEUED, state(1)); assertEquals(JobState.QUEUED, state(2))
    }

    @Test fun reconcileAfterForceStop() {
        add(1, 2, 3); store.move(id(1), JobState.RUNNING); q.pause(id(3)); store.recover()
        pending = false; q.reconcile(store.cutAtStart)
        assertEquals(JobState.INTERRUPTED, state(1)); assertEquals(JobState.INTERRUPTED, state(2)); assertEquals(JobState.PAUSED, state(3))
    }

    @Test fun oldInterruptedNotRestartedByItself() {
        add(1); store.move(id(1), JobState.INTERRUPTED, StopReason.PROCESS_DIED); store.recover()
        pending = true; q.reconcile(store.cutAtStart); add(2); drain()
        assertEquals(listOf("2"), ran)
    }

    @Test fun blockedCannotResume() {
        add(1); store.move(id(1), JobState.FAILED, StopReason.BLOCKED)
        assertFalse(q.resume(id(1))); assertEquals(0, scheduled)
    }

    @Test(timeout = 10_000) fun brokenRunnerDoesNotLoopForever() {
        add(1, 2); during = { i, _ -> if (i == id(1)) { store.move(i, JobState.INTERRUPTED, StopReason.NETWORK); store.move(i, JobState.QUEUED); error("壞掉") } }
        drain(); assertEquals(listOf("1", "2"), ran)
    }

    @Test fun pageTextForEveryResult() {
        assertEquals("", TransferText.page(Downloader.Result(JobState.DONE)))
        assertEquals("已取消", TransferText.page(Downloader.Result(null)))
        assertEquals("網站拒絕下載（可以到「下載清單」處理）", TransferText.page(Downloader.Result(JobState.FAILED, StopReason.SERVER_REFUSED, "HTTP_403")))
        for (s in JobState.entries.filter { it != JobState.DONE }) assertTrue(TransferText.page(Downloader.Result(s, StopReason.NETWORK)).isNotEmpty())
        assertTrue(TransferText.page(null).isNotEmpty())
    }

    @Test fun notificationTextHasNoName() {
        assertEquals("45%｜40 / 88 MB｜還有 2 部排隊", TransferText.line(40L shl 20, 88L shl 20, 2))
        assertEquals("3 MB", TransferText.line(3L shl 20, null, 0))
    }
}
