package io.github.dadanny1122.videohelper

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** P2-5b：安全紀錄（docs/mobile/03 §4.2 第 12 條） */
class SecurityLogTest {
    @Test fun ringKeeps200Newest() {
        val l = SecurityLog()
        repeat(250) { l.add("video-helper@app", "download.request", it % 2 == 0, "r$it") }
        assertEquals(200, l.entries().size)
        assertEquals("r249", l.entries().first().reason)
        assertEquals(125, l.accepted); assertEquals(125, l.rejected)
    }

    @Test fun neverStoresUrls() {
        val l = SecurityLog()
        l.add("x", "note", null, "診斷 https://www.pornhub.com/view_video.php?viewkey=SECRET&ip=1.2.3.4 完")
        l.add("x", "download.request", true, "等確認", host = "https://ev.phncdn.com/x.mp4?ip=1.2.3.4")
        val all = l.text() + l.toJson().toString()
        assertFalse(all.contains("SECRET")); assertFalse(all.contains("viewkey")); assertFalse(all.contains("1.2.3.4"))
        assertTrue(all.contains("<網址>"))
        assertEquals("", l.entries().first().host)     // 不是網域就不記
    }

    @Test fun hostOnlyDomain() {
        val l = SecurityLog()
        l.add("x", "download.request", true, "等確認", host = "EV.PHNCDN.COM")
        assertEquals("ev.phncdn.com", l.entries().first().host)
    }

    @Test fun controlCharsAndLengthCut() {
        val l = SecurityLog()
        l.add("a\nb".repeat(50), "act\u0000ion", false, "x".repeat(500))
        val e = l.entries().first()
        assertFalse(e.ext.contains('\n')); assertEquals(60, e.ext.length); assertEquals("action", e.action); assertEquals(120, e.reason.length)
    }

    @Test fun notesDoNotCount() {
        val l = SecurityLog()
        l.add("", "note", null, "長連線斷了")
        assertEquals(0, l.accepted + l.rejected)
        assertTrue(l.text().contains("ℹ"))
    }

    @Test fun clearResets() {
        val l = SecurityLog()
        l.add("x", "ping", true, "ping"); l.clear()
        assertEquals(0, l.entries().size); assertEquals(0, l.accepted)
    }
}
