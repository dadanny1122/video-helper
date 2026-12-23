package io.github.dadanny1122.videohelper

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** P5-6：當機紀錄不能帶出網址、檔名；只留最近幾筆 */
class CrashLogTest {
    @Test fun messagesAndThreadNamesNeverRecorded() {
        val e = IllegalStateException("https://ev.phncdn.com/v.mp4?token=SECRET", java.io.IOException("影片 SECRET.mp4"))
        var s = ""
        Thread({ s = CrashLog.of(e, "0.1.2", 0) }, "OkHttp ev.phncdn.com").apply { start(); join() }
        assertTrue(s.contains("java.lang.IllegalStateException\n")); assertTrue(s.contains("原因：java.io.IOException\n"))
        assertTrue(s.contains("CrashLogTest.messagesAndThreadNamesNeverRecorded:")); assertTrue(s.contains("App 0.1.2"))
        for (x in listOf("SECRET", "phncdn", "http", "OkHttp")) assertFalse(x, s.contains(x))
    }

    @Test fun longOrCircularCausesStop() {
        val a = RuntimeException("a"); val b = RuntimeException("b", a); a.initCause(b)
        assertEquals(3, CrashLog.of(a, "1", 0).split("原因：").size - 1)
        val deep = RuntimeException().apply { stackTrace = Array(5000) { StackTraceElement("a.B", "c", "B.kt", it) } }
        assertTrue(CrashLog.of(deep, "1", 0).lines().size < 40)
    }

    @Test fun keepsNewestAndClears() {
        val f = File.createTempFile("crash", ".txt").apply { delete() }
        val log = CrashLog(f)
        assertEquals(emptyList<String>(), log.list())
        for (i in 1..8) log.add("第 $i 筆\n  a.B.c:1")
        assertEquals((8 downTo 4).map { "第 $it 筆\n  a.B.c:1" }, log.list())
        log.clear(); assertFalse(f.exists()); assertEquals(emptyList<String>(), log.list())
    }
}
