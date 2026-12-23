package io.github.dadanny1122.videohelper

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** P2-5b：download.request 原生端檢查（docs/mobile/03 §4.2） */
class DownloadPolicyTest {
    private val sites = UrlGuard.Sites.fromJson(
        JSONObject(File(System.getProperty("user.dir"), "../../nexus/net/sites.json").canonicalFile.readText()).getJSONArray("sites"))
    private var clock = 1_800_000_000_000L
    private fun policy() = DownloadPolicy(sites) { clock }
    private var n = 0
    private fun nextId() = "%032x".format(++n)

    private fun req(vararg over: Pair<String, Any?>, drop: String? = null): JSONObject {
        val m = JSONObject().put("action", "download.request").put("id", nextId()).put("tabId", 7).put("frameId", 0)
            .put("pageUrl", "https://www.pornhub.com/view_video.php?viewkey=abc").put("url", "https://ev.phncdn.com/videos/240P.mp4?hash=x")
            .put("name", "影片 240p.mp4").put("size", 86790356).put("ts", clock)
        drop?.let { m.remove(it) }
        for ((k, v) in over) m.put(k, v ?: JSONObject.NULL)
        return m
    }
    private fun code(p: DownloadPolicy, m: JSONObject) = p.check(m).code

    @Test fun okRequest() {
        val r = policy().check(req())
        assertTrue(r.ok); assertEquals("OK", r.code)
        assertEquals("ev.phncdn.com", r.req!!.host); assertEquals(7L, r.req!!.tabId); assertEquals(86790356L, r.req!!.size)
    }
    @Test fun sizeIsOptional() = assertNull(policy().check(req(drop = "size")).req!!.size)
    @Test fun xvideosOk() = assertTrue(policy().check(req("pageUrl" to "https://www.xvideos.com/video1/x",
        "url" to "https://mp4-cdn77.xvideos-cdn.com/v/mp4_low.mp4")).ok)
    @Test fun doubleNumbersAccepted() = assertTrue(policy().check(req("tabId" to 7.0, "frameId" to 0.0, "ts" to clock.toDouble())).ok)

    /** P4-4：切片影片用同一套檢查，種類只看網址（網頁不能自己說） */
    @Test fun hlsFromAddress() {
        val hls = "https://hls-cdn77.xvideos-cdn.com/v/hls-1080p.m3u8?e=1"
        val r = policy().check(req("pageUrl" to "https://www.xvideos.com/video1/x", "url" to hls)).req!!
        assertTrue(r.hls); assertFalse(policy().check(req()).req!!.hls)
        assertEquals("NET_OTHER_SITE", code(policy(), req("url" to hls)))
        assertEquals("BAD_FIELDS", code(policy(), req("kind" to "hls")))
    }

    @Test fun extraFieldRejected() {
        assertEquals("BAD_FIELDS", code(policy(), req("referer" to "https://www.pornhub.com/")))
        assertEquals("BAD_FIELDS", code(policy(), req("trusted" to true)))
    }
    @Test fun missingFieldRejected() {
        for (k in DownloadPolicy.REQUIRED) assertEquals(k, "BAD_FIELDS", code(policy(), req(drop = k)))
    }
    @Test fun wrongActionRejected() = assertEquals("BAD_FIELDS", code(policy(), req("action" to "download.start")))

    @Test fun badId() {
        for (id in listOf("abc", "G".repeat(32), "0".repeat(31), "0".repeat(33), "A".repeat(32)))
            assertEquals(id, "BAD_ID", code(policy(), req("id" to id)))
        assertEquals("BAD_ID", code(policy(), req("id" to 123)))
    }
    @Test fun badTab() {
        for (t in listOf<Any?>(-1, 1.5, "7", null)) assertEquals("$t", "BAD_TAB", code(policy(), req("tabId" to t)))
    }
    @Test fun onlyTopFrame() {
        assertEquals("NOT_TOP_FRAME", code(policy(), req("frameId" to 3)))
        assertEquals("NOT_TOP_FRAME", code(policy(), req("frameId" to "0")))
    }
    @Test fun timestampSkew() {
        assertTrue(policy().check(req("ts" to clock - 59_000)).ok)
        assertEquals("STALE", code(policy(), req("ts" to clock - 61_000)))
        assertEquals("STALE", code(policy(), req("ts" to clock + 61_000)))
        assertEquals("BAD_TS", code(policy(), req("ts" to "now")))
    }

    @Test fun urlRules() {
        val p = policy()
        assertEquals("NET_SCHEME", code(p, req("url" to "http://ev.phncdn.com/x.mp4")))
        assertEquals("NET_IP_LITERAL", code(p, req("url" to "https://127.0.0.1/x.mp4")))
        assertEquals("NET_HOST", code(p, req("url" to "https://evil.com/x.mp4")))
        assertEquals("NET_USERINFO", code(p, req("url" to "https://a@ev.phncdn.com/x.mp4")))
        assertEquals("NET_BAD_URL", code(p, req("url" to "https://ev.phncdn.com/" + "a".repeat(2100))))
        assertEquals("BAD_URL", code(p, req("url" to 5)))
    }
    @Test fun mediaMustBelongToTabSite() {
        assertEquals("NET_OTHER_SITE", code(policy(), req("url" to "https://mp4-cdn77.xvideos-cdn.com/v.mp4")))
        assertEquals("NET_PAGE_NOT_SITE", code(policy(), req("pageUrl" to "https://missav.com/x")))
        assertEquals("NET_PAGE_NOT_SITE", code(policy(), req("pageUrl" to "https://ev.phncdn.com/x")))
    }

    @Test fun nameRules() {
        for (bad in listOf("", " a.mp4", "a.mp4 ", ".hidden", "a/b.mp4", "a\\b.mp4", "a:b", "a*b", "a?b", "a\"b", "a<b", "a>b", "a|b", "a\nb", "a\u0000b", "x".repeat(121)))
            assertEquals(bad, "BAD_NAME", code(policy(), req("name" to bad)))
        assertEquals("BAD_NAME", code(policy(), req("name" to 1)))
        assertTrue(policy().check(req("name" to "x".repeat(120))).ok)
        assertTrue(policy().check(req("name" to "中文 標題 (720p) ★.mp4")).ok)
    }
    @Test fun sizeRules() {
        for (bad in listOf<Any?>(-1, 1.5, "100", DownloadPolicy.MAX_SIZE + 1, null))
            assertEquals("$bad", "BAD_SIZE", code(policy(), req("size" to bad)))
        assertTrue(policy().check(req("size" to 0)).ok)
        assertTrue(policy().check(req("size" to DownloadPolicy.MAX_SIZE)).ok)
    }

    @Test fun replayRejectedFor10Minutes() {
        val p = policy()
        val m = req()
        assertTrue(p.check(m).ok)
        assertEquals("REPLAY", p.check(JSONObject(m.toString())).code)
        clock += DownloadPolicy.REPLAY_MS + 1
        assertTrue(p.check(JSONObject(m.toString()).put("ts", clock)).ok)
    }
    @Test fun rejectedRequestDoesNotBurnId() {
        val p = policy()
        val m = req("name" to "a/b")
        assertFalse(p.check(m).ok)
        assertTrue(p.check(JSONObject(m.toString()).put("name", "ok.mp4")).ok)
    }

    @Test fun rateLimitPerTab() {
        val p = policy()
        repeat(5) { assertTrue(p.check(req()).ok) }
        assertEquals("RATE", code(p, req()))
        assertTrue("別的分頁不受影響", p.check(req("tabId" to 8)).ok)
        clock += 60_000
        assertTrue(p.check(req("ts" to clock)).ok)
    }

    @Test fun wholeNumbers() {
        assertEquals(3L, DownloadPolicy.whole(3)); assertEquals(3L, DownloadPolicy.whole(3.0))
        assertNull(DownloadPolicy.whole(3.5)); assertNull(DownloadPolicy.whole("3")); assertNull(DownloadPolicy.whole(Double.POSITIVE_INFINITY))
    }

    // ---------- P3-6：網頁標題裡的 HTML 字元碼 ----------
    @Test fun htmlEntitiesInName() {
        val c = DownloadPolicy::cleanName
        assertEquals("compañerita_480p.mp4", c("compa&ntilde;erita_480p.mp4"))                 // 實機 XVideos
        assertEquals("Café Ñandú Über ç.mp4", c("Caf&eacute; &Ntilde;and&uacute; &Uuml;ber &ccedil;.mp4"))
        assertEquals("A & B 'c' “d”.mp4", c("A &amp; B &#39;c&#x27; &ldquo;d&rdquo;.mp4"))
        assertEquals("&ntilde;.mp4", c("&amp;ntilde;.mp4"))                                     // 只換一層
        assertEquals("a &bogus; &#xZZ; &qtilde;.mp4", c("a &bogus; &#xZZ; &qtilde;.mp4"))        // 認不得的照原樣
        assertEquals("a b.mp4", c("a&nbsp;b.mp4"))
    }

    @Test fun decodedNameStaysSafe() {
        val c = DownloadPolicy::cleanName
        assertEquals("a_b_c_.mp4", c("a&#47;b&lt;c&gt;.mp4"))                                     // 換出來的 / < > 不能留
        assertEquals("a&#0;&#10;b.mp4", c("a&#0;&#10;b.mp4"))                                     // 控制字元的碼不換
        assertEquals("x.mp4", c("&#46;&#46;&#47;x.mp4").trimStart('_'))                           // 不能變成 ../
        assertFalse(c("&#46;&#46;&#47;x.mp4").startsWith("."))
        assertEquals("abc.mp4", c("abc\u202E.mp4"))                                              // 方向控制字元拿掉
        assertEquals("evilfdp.exe", c("evil&#8238;fdp.exe"))
        for (raw in listOf("&#55296;.mp4", "&#x110000;.mp4", "&#128;.mp4")) assertEquals(raw, c(raw))   // 不合法的碼不換
        val long = "&eacute;".repeat(40) + ".mp4"
        assertTrue(DownloadPolicy.nameOk(c(long)))
    }

    @Test fun requestNameIsCleaned() {
        val r = policy().check(req("name" to "compa&ntilde;erita 240p.mp4"))
        assertTrue(r.ok); assertEquals("compañerita 240p.mp4", r.req!!.name)
    }
}
