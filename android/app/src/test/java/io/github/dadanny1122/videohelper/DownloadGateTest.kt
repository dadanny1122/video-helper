package io.github.dadanny1122.videohelper

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** P2-5c：存檔關卡（docs/mobile/03 §4.4） */
class DownloadGateTest {
    private val sites = UrlGuard.Sites.fromJson(
        JSONObject(File(System.getProperty("user.dir"), "../../nexus/net/sites.json").canonicalFile.readText()).getJSONArray("sites"))
    private var clock = 1_800_000_000_000L
    private fun gate() = DownloadGate(sites) { clock }
    private var n = 0
    private fun req(url: String = "https://ev.phncdn.com/v/240P.mp4?h=1", page: String = "https://www.pornhub.com/view_video.php?viewkey=a", size: Long? = 86790356) =
        DownloadPolicy.Request("%032x".format(++n), 7, page, url, "影片.mp4", size, UrlGuard.hostOf(url))

    @Test fun exactMatchOnceOnly() {
        val g = gate(); val r = req(); g.approve(r)
        assertEquals(r, g.match(r.url))
        assertNull("只用一次", g.match(r.url))
    }
    @Test fun expiresAfter60s() {
        val g = gate(); val r = req(); g.approve(r)
        clock += DownloadGate.APPROVAL_MS + 1
        assertNull(g.match(r.url)); assertEquals(0, g.pending())
    }
    @Test fun redirectSameSiteSingleApproval() {
        val g = gate(); val r = req(); g.approve(r)
        assertEquals(r, g.match("https://cv.phncdn.com/other/240P.mp4"))
    }
    @Test fun redirectOtherSiteRejected() {
        val g = gate(); g.approve(req())
        assertNull(g.match("https://mp4-cdn77.xvideos-cdn.com/v.mp4"))
        assertNull(g.match("https://evil.com/x.mp4"))
        assertNull(g.match("blob:https://www.pornhub.com/123"))
        assertEquals("沒對上的不會被拿走", 1, g.pending())
    }
    @Test fun redirectAmbiguousWhenTwoApprovals() {
        val g = gate(); val a = req(); val b = req("https://ev.phncdn.com/v/480P.mp4"); g.approve(a); g.approve(b)
        assertNull("兩個都可能 → 不猜", g.match("https://cv.phncdn.com/x.mp4"))
        assertEquals(b, g.match(b.url))
    }
    @Test fun navigationFlagForUrlBar() {
        val g = gate(); val r = req(); g.approve(r)
        assertTrue(g.isDownloadNavigation(r.url))
        assertFalse(g.isDownloadNavigation("https://www.pornhub.com/view_video.php?viewkey=a"))
    }

    @Test fun preflight() {
        val g = gate(); val r = req()
        assertNull(g.preflight(r, 200, "video/mp4", 86790356))
        assertNull(g.preflight(r, 206, "Video/MP4; charset=x", null))
        assertNull(g.preflight(r, 200, "application/octet-stream", 86790356))
        assertEquals("HTTP_STATUS", g.preflight(r, 410, "video/mp4", 86790356))
        assertEquals("HTTP_STATUS", g.preflight(r, 302, "video/mp4", 86790356))
        assertEquals("BAD_TYPE", g.preflight(r, 200, "text/html", 86790356))
        assertEquals("BAD_TYPE", g.preflight(r, 200, null, 86790356))
        assertEquals("TOO_SMALL", g.preflight(r, 200, "video/mp4", 213))
        assertEquals("SIZE_MISMATCH", g.preflight(r, 200, "video/mp4", 86790355))
        assertNull("沒查到大小就不比", g.preflight(req(size = null), 200, "video/mp4", 5_000_000))
    }

    @Test fun fileNames() {
        assertEquals("a.mp4", DownloadGate.fileName("attachment; filename=\"a.mp4\"", "https://x/y"))
        assertEquals("a b.mp4", DownloadGate.fileName("attachment; filename=a b.mp4", "https://x/y"))
        assertEquals("影片.mp4", DownloadGate.fileName("attachment; filename=\"x.mp4\"; filename*=UTF-8''%E5%BD%B1%E7%89%87.mp4", "https://x/y"))
        assertEquals("240P.mp4", DownloadGate.fileName(null, "https://ev.phncdn.com/v/240P.mp4?ip=1.2.3.4"))
        assertEquals("_.._etc_passwd", DownloadGate.fileName("attachment; filename=\"/../etc/passwd\"", "https://x/"))
        assertEquals("a_b", DownloadGate.fileName("attachment; filename=\"a\nb\"", "https://x/"))
        assertEquals("download.bin", DownloadGate.fileName(null, "blob:https://www.pornhub.com/123"))
        assertEquals("download.bin", DownloadGate.fileName("attachment; filename=\"...\"", "https://x/"))
        assertEquals(120, DownloadGate.fileName("attachment; filename=\"" + "x".repeat(300) + "\"", "https://x/").length)
        // 文字方向控制字元可以讓「…apk」看起來像「…mp4」，一律換掉
        for (c in "\u061C\u200E\u200F\u202A\u202B\u202C\u202D\u202E\u2066\u2067\u2068\u2069") {
            val enc = java.net.URLEncoder.encode(c.toString(), "UTF-8")
            assertEquals("a_4pm.apk", DownloadGate.fileName("attachment; filename*=UTF-8''a${enc}4pm.apk", "https://x/y"))
            assertEquals("a_4pm.apk", DownloadGate.fileName(null, "https://x/a${enc}4pm.apk"))
        }
    }
    @Test fun sourceTextNeverFullUrl() {
        assertEquals("ev.phncdn.com", DownloadGate.sourceText("https://ev.phncdn.com/v/240P.mp4?ip=1.2.3.4"))
        assertEquals("網頁產生的檔案（www.pornhub.com）", DownloadGate.sourceText("blob:https://www.pornhub.com/abc"))
        assertEquals("網頁內嵌的資料", DownloadGate.sourceText("data:video/mp4;base64,AAAA"))
        assertEquals("ev.phncdn.com", DownloadGate.sourceText("https://user@ev.phncdn.com:443/x"))
        assertEquals("不明來源", DownloadGate.sourceText("weird"))
    }
    @Test fun sizes() {
        assertEquals("不知道", DownloadGate.sizeText(null))
        assertEquals("1 KB", DownloadGate.sizeText(1))
        assertEquals("82.8 MB", DownloadGate.sizeText(86790356))
        assertEquals("1.00 GB", DownloadGate.sizeText(1L shl 30))
    }
}
