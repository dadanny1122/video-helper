package io.github.dadanny1122.videohelper

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PageErrorTest {
    private fun decode(s: String) = String(java.util.Base64.getDecoder().decode(s.substringAfter("base64,")))

    @Test fun showsHostOnlyAndRetryLink() {
        val h = decode(PageError.page(PageError.Why.HOST, "https://www.example.com/v?a=1&b=2", 7))
        assertTrue(h.contains(">www.example.com<"))
        assertTrue(h.contains("href=\"https://www.example.com/v?a=1&amp;b=2\""))
        assertTrue(h.contains("代碼 HOST-7"))
        assertEquals("網址只能出現在連結裡", 1, h.split("/v?a=1").size - 1)
    }

    @Test fun urlCannotInjectHtml() {
        val h = decode(PageError.page(PageError.Why.OTHER, "https://e.com/\"><script>alert(1)</script>'"))
        assertFalse(h.contains("<script"))
        assertTrue(h.contains("&quot;&gt;&lt;script&gt;"))
        assertTrue(h.contains("default-src 'none'"))
    }

    @Test fun otherSchemesHaveNoLink() {
        for (u in listOf("javascript:alert(1)", "data:text/html,x", "file:///sdcard/a", "intent://x", ""))
            assertFalse(u, decode(PageError.page(PageError.Why.OTHER, u)).contains("<a "))
    }

    @Test fun badCertificateOffersNoBypass() {
        for (w in listOf(PageError.Why.CERT, PageError.Why.HTTPS_ONLY, PageError.Why.HARMFUL)) {
            val h = decode(PageError.page(w, "https://e.com/"))
            assertFalse(h.contains("addCertException") || h.contains("reloadWithHttpsOnlyException") || h.contains("<button"))
        }
    }

    @Test fun crashLoopStopsAfterTwoInAMinute() {
        val c = CrashLoop()
        assertFalse(c.hit(0)); assertFalse(c.hit(10_000)); assertTrue(c.hit(20_000))
        assertFalse("隔久了重新算", c.hit(200_000))
        c.hit(201_000); c.reset()
        assertFalse(c.hit(202_000))
    }

    @Test
    fun saysOfflineOnlyWhenThePhoneHasNoNetwork() {
        for (w in listOf(PageError.Why.NETWORK, PageError.Why.HOST, PageError.Why.TIMEOUT)) {
            assertEquals(PageError.Why.OFFLINE, PageError.refine(w, false))
            assertEquals(w, PageError.refine(w, true))
        }
        for (w in listOf(PageError.Why.CERT, PageError.Why.HTTPS_ONLY, PageError.Why.HARMFUL)) assertEquals(w, PageError.refine(w, false))
    }
}
